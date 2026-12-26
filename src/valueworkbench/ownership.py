"""OWNERSHIP: insider Form 4 trades, 5%+ holders (Schedule 13D/G), institutions, and managers you watch.

All from SEC except the top-10 institutions list (Yahoo, which compiles it from 13Fs):
  * Form 4 / 4/A   raw XML of each filing in the company's index (cached per accession)
  * 13D / 13G      XML since 2025 (holder, shares, % of class); older ones are listed as links
  * watched managers  their latest two 13F-HR information tables, matched on this company's CUSIP
                      (from a 13D/G) or, failing that, its name

What the app summarises is mechanical: open-market buys (code P) and sales (S), net by person,
10b5-1 plan flags, and cluster buying (3+ insiders buying within 90 days). Grants, option exercises,
tax withholding and gifts are listed but never counted as conviction.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

from .config import data_dir
from .library import SecDocs

CODES = {"P": "Open-market buy", "S": "Open-market sale", "A": "Grant / award", "M": "Option exercise",
         "F": "Tax withholding", "G": "Gift", "D": "Disposed to issuer", "C": "Conversion", "X": "Option exercise",
         "J": "Other", "W": "Will / inheritance", "I": "Discretionary", "V": "Voluntary report"}
CLUSTER_DAYS, CLUSTER_N = 90, 3
FORM4 = ("4", "4/A")
DG = ("SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G",
      "SCHEDULE 13G/A")


def _strip_ns(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _t(el, path, default=""):
    x = el.find(path)
    return (x.text or "").strip() if x is not None and x.text else default


def _f(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def raw_url(filing: dict) -> str:
    """The filing's own XML (the index points at the XSL-rendered copy)."""
    base = filing["url"].rsplit("/", 1)[0]
    if "/xsl" in filing["url"]:
        base = filing["url"].split("/xsl")[0]
    return f"{base}/{(filing.get('doc') or '').split('/')[-1]}"


def parse_form4(xml_text: str, filing: dict | None = None) -> list[dict]:
    try:
        root = _strip_ns(ET.fromstring(xml_text))
    except ET.ParseError:
        return []
    owners = []
    for ro in root.findall("reportingOwner"):
        rel = ro.find("reportingOwnerRelationship")
        role = []
        if rel is not None:
            if _t(rel, "isOfficer") in ("1", "true"):
                role.append(_t(rel, "officerTitle") or "Officer")
            if _t(rel, "isDirector") in ("1", "true"):
                role.append("Director")
            if _t(rel, "isTenPercentOwner") in ("1", "true"):
                role.append("10% owner")
            if _t(rel, "isOther") in ("1", "true"):
                role.append(_t(rel, "otherText") or "Other")
        owners.append((_t(ro, "reportingOwnerId/rptOwnerName"), _t(ro, "reportingOwnerId/rptOwnerCik"), ", ".join(role)))
    if not owners:
        return []
    notes = " ".join((fn.text or "") for fn in root.iter("footnote")).lower()
    plan = _t(root, "aff10b5One") in ("1", "true") or "10b5-1" in notes
    out = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _t(tx, "transactionCoding/transactionCode")
        sh = _f(_t(tx, "transactionAmounts/transactionShares/value"))
        px = _f(_t(tx, "transactionAmounts/transactionPricePerShare/value"))
        ad = _t(tx, "transactionAmounts/transactionAcquiredDisposedCode/value")
        name, cik, role = owners[0]
        out.append({"owner": name, "owner_cik": cik, "role": role, "date": _t(tx, "transactionDate/value")[:10],
                    "code": code, "what": CODES.get(code, code), "shares": sh, "price": px, "ad": ad,
                    "value": (sh or 0) * (px or 0) if sh and px else None,
                    "after": _f(_t(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")),
                    "direct": _t(tx, "ownershipNature/directOrIndirectOwnership/value"), "plan": plan,
                    "joint": len(owners) > 1, "url": (filing or {}).get("index", ""),
                    "filed": (filing or {}).get("filed", "")})
    return out


def parse_13dg(xml_text: str, filing: dict | None = None) -> dict:
    """{'cusip', 'holders': [{name, shares, pct}], 'form', 'filed', 'url'}"""
    out = {"cusip": "", "holders": [], "form": (filing or {}).get("form", ""), "filed": (filing or {}).get("filed", ""),
           "url": (filing or {}).get("index", "")}
    try:
        root = _strip_ns(ET.fromstring(xml_text))
    except ET.ParseError:
        return out
    out["cusip"] = _t(root, ".//issuerCusipNumber")
    persons = root.findall(".//reportingPersonInfo") or root.findall(".//coverPageHeaderReportingPersonDetails")
    for p in persons:
        shares = _f(_t(p, "aggregateAmountOwned") or _t(p, "reportingPersonBeneficiallyOwnedAggregateNumberOfShares"))
        pct = _f(_t(p, "percentOfClass") or _t(p, "classPercent"))
        out["holders"].append({"name": _t(p, "reportingPersonName"), "shares": shares,
                               "pct": pct / 100 if pct is not None else None})
    return out


def parse_13f(xml_text: str) -> list[dict]:
    try:
        root = _strip_ns(ET.fromstring(xml_text))
    except ET.ParseError:
        return []
    rows = []
    for it in root.iter("infoTable"):
        rows.append({"name": _t(it, "nameOfIssuer"), "cusip": _t(it, "cusip").upper(), "value": _f(_t(it, "value")),
                     "shares": _f(_t(it, "shrsOrPrnAmt/sshPrnamt")), "type": _t(it, "shrsOrPrnAmt/sshPrnamtType"),
                     "put_call": _t(it, "putCall")})
    return rows


def _norm_name(s: str) -> str:
    s = re.sub(r"\b(inc|corp|corporation|co|company|ltd|plc|holdings?|group|the|class [a-z]|cl [a-z]|com)\b\.?", " ",
               (s or "").lower())
    return re.sub(r"[^a-z0-9]", "", s)


def position(rows: list[dict], cusip: str, name: str) -> dict | None:
    """Sum a manager's common-share lines for this company (several lines per discretion/manager)."""
    hit = [r for r in rows if not r["put_call"] and ((cusip and r["cusip"][:6] == cusip[:6].upper()) or
                                                      (not cusip and _norm_name(r["name"]) == _norm_name(name)))]
    if not hit:
        return None
    return {"shares": sum(r["shares"] or 0 for r in hit), "value": sum(r["value"] or 0 for r in hit),
            "issuer": hit[0]["name"]}


# ---------- summaries ----------
def dedupe_joint(txns: list[dict]) -> list[dict]:
    """Related filers (a trust and the company it controls, say) each file a Form 4 for the same trade.
    Same date, code, shares and price -> one trade, with the other filers listed."""
    seen: dict = {}
    out = []
    for t in sorted(txns, key=lambda t: (t["date"], t["owner"])):
        k = (t["date"], t["code"], t["shares"], t["price"], t["ad"])
        if t["shares"] and k in seen:
            o = seen[k]
            if t["owner"] != o["owner"] and t["owner"] not in o["also"]:
                o["also"].append(t["owner"])
            continue
        t = dict(t, also=[])
        seen[k] = t
        out.append(t)
    return out


def summarise(txns: list[dict], today: date | None = None) -> dict:
    today = today or date.today()
    txns = dedupe_joint(txns)
    y1 = (today - timedelta(days=365)).isoformat()
    buys = [t for t in txns if t["code"] == "P"]
    sells = [t for t in txns if t["code"] == "S"]
    people: dict = {}
    for t in txns:
        if t["date"] < y1 or t["code"] not in ("P", "S"):
            continue
        p = people.setdefault(t["owner"], {"owner": t["owner"], "role": t["role"], "bought": 0.0, "sold": 0.0,
                                           "sold_plan": 0.0, "after": None, "last": ""})
        v = t["value"] or 0.0
        if t["code"] == "P":
            p["bought"] += v
        else:
            p["sold"] += v
            if t["plan"]:
                p["sold_plan"] += v
        if t["date"] >= p["last"]:
            p["last"], p["after"] = t["date"], t["after"]
    clusters = []
    bdates = sorted(buys, key=lambda t: t["date"])
    for i, t in enumerate(bdates):
        end = (date.fromisoformat(t["date"]) + timedelta(days=CLUSTER_DAYS)).isoformat()
        who = {b["owner"] for b in bdates[i:] if b["date"] <= end}
        if len(who) >= CLUSTER_N and not any(c["start"] <= t["date"] <= c["end"] for c in clusters):
            clusters.append({"start": t["date"], "end": end, "people": sorted(who)})
    b12 = [t for t in buys if t["date"] >= y1]
    s12 = [t for t in sells if t["date"] >= y1]
    return {"txns": sorted(txns, key=lambda t: t["date"], reverse=True),
            "buys": sorted(buys, key=lambda t: t["date"], reverse=True),
            "people": sorted(people.values(), key=lambda p: -(p["bought"] - p["sold"])),
            "clusters": clusters,
            "buy_value_12m": sum(t["value"] or 0 for t in b12), "buyers_12m": len({t["owner"] for t in b12}),
            "sell_value_12m": sum(t["value"] or 0 for t in s12),
            "sell_plan_12m": sum(t["value"] or 0 for t in s12 if t["plan"]),
            "sellers_12m": len({t["owner"] for t in s12})}


# ---------- fetching ----------
class _RateLimiter:
    """At most `rate` request starts per second, shared by every thread (SEC fair access: 10/s in total)."""

    def __init__(self, rate: float):
        self.interval = 1.0 / rate
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self):
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self.interval
        if slot > now:
            time.sleep(slot - now)


SEC_RATE = 8.0          # requests / second across all OwnershipClient threads (SEC allows 10)
WORKERS = 8             # concurrent Form 4 downloads
_LIMITER = _RateLimiter(SEC_RATE)


class OwnershipClient(SecDocs):
    workers = WORKERS

    def __init__(self, user_agent: str, session=None):
        super().__init__(user_agent, session)
        self._own_session = session is None
        self._local = threading.local()

    def _session(self):
        if not self._own_session or threading.current_thread() is threading.main_thread():
            return self.session
        s = getattr(self._local, "session", None)
        if s is None:                     # requests.Session isn't thread-safe: one per worker thread
            import requests
            s = self._local.session = requests.Session()
        return s

    def _get(self, url: str) -> bytes:
        for attempt in range(3):
            _LIMITER.wait()
            r = self._session().get(url, headers={"User-Agent": self.ua, "Accept-Encoding": "gzip, deflate"},
                                    timeout=30)
            if r.status_code in (429, 503) and attempt < 2:
                time.sleep(1.0 + attempt)
                continue
            r.raise_for_status()
            return r.content
        raise RuntimeError("unreachable")

    @staticmethod
    def _path(key: str):
        return data_dir() / "cache" / "edgar" / "own" / f"{key}.xml"

    def _cached(self, key: str, url: str) -> str:
        path = self._path(key)
        if path.exists():
            return path.read_text(encoding="utf-8", errors="ignore")
        txt = self._get(url).decode("utf-8", errors="ignore")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(txt, encoding="utf-8")        # write then rename: a half-written file is never "cached"
        os.replace(tmp, path)
        return txt

    def insider_txns(self, filings: list[dict], years: int = 2, progress=None,
                     cache_only: bool = False, partial=None) -> tuple[list[dict], list[str], int]:
        """(transactions, errors, filings not yet downloaded). cache_only skips the network.

        Saved filings are read from disk; missing ones are downloaded concurrently (shared SEC rate limit).
        progress(i, n) reports filings done; partial(transactions so far) is called every batch of downloads
        so a caller can show results while the rest arrive."""
        since = (date.today() - timedelta(days=365 * years)).isoformat()
        todo = [f for f in filings or [] if f["form"] in FORM4 and f["filed"] >= since]
        missing = [f for f in todo if not self._path(f"f4-{f['accn']}").exists()]
        if cache_only:
            todo = [f for f in todo if f not in missing]
            missing_n = len(missing)
        else:
            missing_n = 0
        results: dict[int, list[dict]] = {}
        errors: dict[int, str] = {}
        n = len(todo)
        lock = threading.Lock()

        def one(i, f):
            try:
                rows = parse_form4(self._cached(f"f4-{f['accn']}", raw_url(f)), f)
                with lock:
                    results[i] = rows
            except Exception as e:  # noqa: BLE001
                with lock:
                    errors[i] = f"{f['accn']}: {type(e).__name__}"

        def collect():                  # in filing-index order, whatever order downloads finished in
            with lock:
                return [t for i in sorted(results) for t in results[i]]

        net = {id(f) for f in missing} if not cache_only else set()
        local = [(i, f) for i, f in enumerate(todo) if id(f) not in net]
        remote = [(i, f) for i, f in enumerate(todo) if id(f) in net]
        done = 0
        for i, f in local:
            if progress:
                progress(done, n)
            one(i, f)
            done += 1
        if remote:
            if partial and results:
                partial(collect())
            batch = max(10, len(remote) // 10)
            with ThreadPoolExecutor(max_workers=max(1, min(self.workers, len(remote)))) as ex:
                futs = [ex.submit(one, i, f) for i, f in remote]
                for k, _fut in enumerate(as_completed(futs), 1):
                    if progress:
                        progress(done, n)
                    done += 1
                    if partial and k % batch == 0 and k < len(remote):
                        partial(collect())
        return collect(), [e for _i, e in sorted(errors.items())], missing_n

    def big_holders(self, filings: list[dict], years: int = 3, cache_only: bool = False) -> list[dict]:
        """Latest 13D/G per filer (XML ones parsed; older HTML ones listed with a link)."""
        since = (date.today() - timedelta(days=365 * years)).isoformat()
        out = []
        for f in filings or []:
            if f["form"] not in DG or f["filed"] < since:
                continue
            if f.get("doc", "").endswith(".xml") and (not cache_only or self._path(f"dg-{f['accn']}").exists()):
                try:
                    out.append(parse_13dg(self._cached(f"dg-{f['accn']}", raw_url(f)), f))
                except Exception:  # noqa: BLE001
                    out.append({"cusip": "", "holders": [], "form": f["form"], "filed": f["filed"], "url": f["index"]})
            else:
                out.append({"cusip": "", "holders": [], "form": f["form"], "filed": f["filed"], "url": f["index"]})
        return out

    def manager(self, cik: str) -> dict:
        """{'name', 'filings': [(report_date, accn, filed)] latest two 13F-HR}"""
        c = str(int(cik)).zfill(10)
        path = data_dir() / "cache" / "edgar" / "own" / f"mgr-{c}.json"
        import time
        if path.exists() and time.time() - path.stat().st_mtime < 86400:
            return json.loads(path.read_text(encoding="utf-8"))
        raw = json.loads(self._get(f"https://data.sec.gov/submissions/CIK{c}.json"))
        r = raw.get("filings", {}).get("recent", {})
        fl = [(r["reportDate"][i], r["accessionNumber"][i], r["filingDate"][i]) for i, f in enumerate(r.get("form", []))
              if f in ("13F-HR", "13F-HR/A")]
        latest: dict = {}
        for rep, accn, filed in fl:            # newest first; keep one per quarter
            latest.setdefault(rep, (rep, accn, filed))
        out = {"cik": c, "name": raw.get("name", ""), "filings": sorted(latest.values(), reverse=True)[:2]}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out), encoding="utf-8")
        return out

    def info_table(self, cik: str, accn: str) -> list[dict]:
        base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}"
        idx = json.loads(self._cached(f"idx13f-{accn}", base + "/index.json"))
        names = [x["name"] for x in idx.get("directory", {}).get("item", [])
                 if x["name"].endswith(".xml") and x["name"] != "primary_doc.xml"]
        if not names:
            return []
        return parse_13f(self._cached(f"13f-{accn}", f"{base}/{names[0]}"))

    def watched(self, ciks: list[str], cusip: str, name: str) -> list[dict]:
        out = []
        for cik in ciks:
            try:
                m = self.manager(cik)
                pos = []
                for rep, accn, filed in m["filings"]:
                    pos.append((rep, filed, position(self.info_table(cik, accn), cusip, name)))
                cur = pos[0] if pos else (None, None, None)
                prev = pos[1] if len(pos) > 1 else (None, None, None)
                cs, ps = (cur[2] or {}).get("shares"), (prev[2] or {}).get("shares")
                change = ("new" if cs and not ps else "exited" if ps and not cs else
                          (cs / ps - 1) if cs and ps else None)
                out.append({"cik": cik, "manager": m["name"], "quarter": cur[0], "filed": cur[1], "shares": cs,
                            "value": (cur[2] or {}).get("value"), "prev_shares": ps, "change": change})
            except Exception as e:  # noqa: BLE001
                out.append({"cik": cik, "manager": f"CIK {cik}", "error": type(e).__name__})
        return out


def institutions(ticker: str) -> dict:
    """Yahoo's top institutional holders and the insider / institution split."""
    import yfinance as yf
    t = yf.Ticker(ticker)
    out = {"top": [], "split": {}}
    mh = t.major_holders
    if mh is not None and len(mh):
        col = mh.columns[0]
        out["split"] = {str(k): float(v) for k, v in mh[col].items()}
    ih = t.institutional_holders
    if ih is not None:
        for _, r in ih.iterrows():
            out["top"].append({"holder": str(r.get("Holder", "")), "date": str(r.get("Date Reported", ""))[:10],
                               "pct": _f(r.get("pctHeld")) or None,       # Yahoo sends 0 when it doesn't know
                               "shares": _f(r.get("Shares")), "value": _f(r.get("Value")),
                               "change": _f(r.get("pctChange"))})
    return out
