"""Where the market P/E history comes from, and how it keeps itself current. Nothing here is ever pulled by hand.

S&P 500    Robert Shiller's monthly index level and trailing GAAP earnings, from the public-domain copy at
           github.com/datasets/s-and-p-500 (refreshed there on the 1st of each month). Read at most once a day.
Russell    No free source publishes a history, so it's built from SEC filings (analysis/index_pe.py): what the
           iShares Russell 2000 ETF (IWM) held each quarter (Form N-PORT, earlier N-Q) and every holding's reported
           earnings. 2016 onward ships with the app (data/index_pe.csv.gz, scripts/build_index_pe.py). When the fund
           files a new quarter, about two months after it ends, the app works that quarter out itself from SEC.
           The same is done for the S&P 500 (iShares IVV) as a check on the method, and to stand in if Shiller's
           data ever stops being updated.
Prices     SPY and IWM closes from Yahoo, as traded.

Everything is cached under <data folder>/market/index, so the page works offline with the last copy.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from importlib import resources
from pathlib import Path

from .analysis import index_pe as X
from .config import data_dir

SHILLER_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv"
FUNDS = {"r2k": {"series": "S000004344", "etf": "IWM", "name": "Russell 2000"},
         "sp": {"series": "S000004310", "etf": "SPY", "name": "S&P 500"}}
FILINGS_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}&type=NPORT-P&dateb=&owner=include"
               "&count=10&output=atom")
FRAME_URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/{unit}/{period}.json"
NPORT = "{http://www.sec.gov/edgar/nport}"
DAY = 86400
SEC_EVERY = 3 * DAY          # how often to look for a new fund filing
SETTLED = 110                # days after a quarter ends by which nearly all its 10-Ks are in
MIN_COVERAGE = 0.88          # share of the fund's value that must have usable earnings
STALE_EPS_DAYS = 290         # Shiller's last earnings older than this: use the SEC-built S&P figure instead
FIELDS = ("fund", "quarter", "priced", "pe_all", "pe_profit", "loss_weight", "coverage", "companies")


def offline() -> bool:
    return bool(os.environ.get("VALUEWORKBENCH_OFFLINE"))


def folder() -> Path:
    p = data_dir() / "market" / "index"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _fresh(path: Path, seconds: float) -> bool:
    return path.exists() and time.time() - path.stat().st_mtime < seconds


def _write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _shipped(name: str) -> list[dict]:
    raw = resources.files("valueworkbench").joinpath("data", name).read_bytes()
    return list(csv.DictReader(io.StringIO(gzip.decompress(raw).decode("utf-8"))))


# ----- S&P 500 (Shiller) -----

def parse_shiller(text: str) -> list[dict]:
    num = lambda s: float(s) if s not in (None, "") and float(s) > 0 else None
    rows = [{"date": r["Date"], "price": num(r["SP500"]), "eps": num(r["Earnings"])}
            for r in csv.DictReader(io.StringIO(text)) if r.get("Date", "") >= "2010"]
    if len(rows) < 120 or not any(r["eps"] for r in rows):
        raise ValueError("the S&P 500 file is not in the expected format")
    return rows


def shiller() -> list[dict]:
    path = folder() / "shiller.csv"
    if not offline() and not _fresh(path, DAY):
        try:
            import requests
            r = requests.get(SHILLER_URL, timeout=30)
            r.raise_for_status()
            parse_shiller(r.text)                 # only keep a copy that reads properly
            _write(path, r.text)
        except Exception:  # noqa: BLE001 - keep the last good copy
            pass
    return parse_shiller(path.read_text(encoding="utf-8")) if path.exists() else []


# ----- fund prices -----

def fund_prices(etf: str) -> dict[str, float]:
    """10+ years of closes, split-adjusted but not dividend-adjusted."""
    path = folder() / f"{etf}.json"
    if not offline() and not _fresh(path, DAY / 2):
        try:
            import yfinance as yf
            h = yf.Ticker(etf).history(period="max", interval="1d", auto_adjust=False)
            c = {i.date().isoformat(): round(float(x), 4) for i, x in h["Close"].dropna().items() if i.year >= 2015}
            if len(c) > 250:
                _write(path, json.dumps(c))
        except Exception:  # noqa: BLE001
            pass
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# ----- index earnings from SEC filings -----

def _snap(r: dict) -> dict:
    f = lambda k: float(r[k]) if r.get(k) not in (None, "") else None
    return {"fund": r["fund"], "quarter": r["quarter"], "priced": r["priced"], "pe_all": f("pe_all"),
            "pe_profit": f("pe_profit"), "loss_weight": f("loss_weight"), "coverage": f("coverage"),
            "companies": int(float(r["companies"])), "computed": r.get("computed", "")}


def _local() -> dict[str, dict]:
    path = folder() / "sec_snapshots.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        return {}


def snapshots(fund: str) -> list[dict]:
    """Shipped history plus the quarters this copy of the app has worked out since."""
    rows = {r["quarter"]: _snap(r) for r in _shipped("index_pe.csv.gz") if r["fund"] == fund}
    rows.update({s["quarter"]: s for s in _local().values() if s["fund"] == fund})
    return [rows[q] for q in sorted(rows)]


def parse_nport(content: bytes) -> tuple[str, list[dict]]:
    """(holdings date, common stocks held) from a fund's Form N-PORT."""
    root = ET.fromstring(content)
    out = []
    for h in root.iter(f"{NPORT}invstOrSec"):
        g = lambda t: h.findtext(NPORT + t) or ""
        if g("assetCat") == "EC" and g("units") == "NS":
            isin = h.find(f".//{NPORT}isin")       # CUSIP says "N/A" for companies based abroad
            out.append({"name": g("name"), "title": g("title"), "cusip": g("cusip"),
                        "isin": isin.get("value", "") if isin is not None else "",
                        "shares": float(g("balance") or 0), "value": float(g("valUSD") or 0)})
    return root.findtext(f".//{NPORT}repPdDate"), out


def _quarter_label(d: date, back: int) -> str:
    k = d.year * 4 + (d.month - 1) // 3 - back
    return f"CY{k // 4}Q{k % 4 + 1}"


def frames(get, quarter: str, progress=None) -> dict:
    """{cik: {tag: {(start, end): value}}}: every SEC filer's figures needed for the four quarters to `quarter`.
    get(url) -> bytes, raising when SEC has nothing there."""
    q = X._d(quarter)
    years = [f"CY{q.year - i}" for i in range(3)]
    quarters = [_quarter_label(q, i) for i in range(8)]
    jobs = [(t, "USD", p) for t in X.NI_TAGS for p in years + quarters]
    jobs += [(t, "shares", p) for t in X.SHARE_TAGS for p in quarters[:3] + years[:2]]
    out: dict = {}
    missing = 0
    for i, (tag, unit, period) in enumerate(jobs):
        if progress:
            progress(f"Updating index earnings from SEC ({i + 1}/{len(jobs)})")
        try:
            rows = json.loads(get(FRAME_URL.format(tag=tag, unit=unit, period=period)))["data"]
        except Exception as e:  # noqa: BLE001
            if "no data" not in str(e):           # a period nobody has filed yet is normal; anything else isn't
                raise
            missing += 1
            continue
        for r in rows:
            out.setdefault(r["cik"], {}).setdefault(tag, {})[(r["start"], r["end"])] = r["val"]
    if missing > len(jobs) / 2:
        raise RuntimeError("SEC returned too little data")
    return out


def assign_ciks(holdings: list[dict], known: dict[str, list[int]], names: X.NameIndex, earnings: dict, quarter: str):
    """Fill in each holding's SEC company number: by ISIN when we've seen it, else by name. When a name fits
    several filers (a company and its predecessor), the one with the most recent earnings wins."""
    for h in holdings:
        c = set(known.get(h.get("isin") or None, ())) | set(names.find(h["name"]))
        c = c or set(names.find(h.get("title") or h["name"]))
        ok = [(ni[0], -x) for x in c if x in earnings and (ni := X.net_income(earnings[x], quarter))]
        h["cik"] = -max(ok)[1] if ok else None
    return holdings


def plausible(new: dict | None, previous: dict | None) -> bool:
    if not new or not new["pe_profit"] or new["coverage"] < MIN_COVERAGE:
        return False
    return not previous or 0.5 < new["pe_profit"] / previous["pe_profit"] < 2


def update_from_sec(client, today: date | None = None, progress=None) -> list[str]:
    """Work out any quarter the funds have filed since our latest. Returns problems (empty when all is well)."""
    today = today or date.today()
    stamp = folder() / "sec_checked"
    if offline() or _fresh(stamp, SEC_EVERY):
        return []
    problems, local, loaded = [], _local(), {}
    known = names = None
    for fund, meta in FUNDS.items():
        have = {s["quarter"]: s for s in snapshots(fund)}
        latest = max(have) if have else ""
        try:
            feed = client._get(FILINGS_URL.format(series=meta["series"])).decode("utf-8", "ignore")
            urls = list(dict.fromkeys(re.findall(r"<filing-href>([^<]*)</filing-href>", feed)))
            for url in reversed(urls[:3]):        # oldest first, so each is checked against the one before
                filed = re.search(r"<filing-date>([\d-]+)</filing-date>(?:(?!<filing-date>).)*?" + re.escape(url), feed, re.S)
                if filed and latest and filed.group(1) <= latest:
                    continue
                q = _nport_date(client, url)
                old = have.get(q)
                settled = (X._d(q) if q else today).toordinal() + SETTLED
                redo = old and old.get("computed") and X._d(old["computed"]).toordinal() < settled <= today.toordinal()
                if not q or q < latest or (old and not redo):
                    continue
                if known is None:
                    known = {}
                    for r in _shipped("index_isins.csv.gz"):
                        known.setdefault(r["isin"], []).append(int(r["cik"]))
                    names = X.NameIndex((v["name"], v["cik"]) for v in client.ticker_map().values())
                if q not in loaded:
                    loaded[q] = frames(client._get, q, progress)
                _, held = parse_nport(client._get(url.rsplit("/", 1)[0] + "/primary_doc.xml"))
                snap = X.aggregate(assign_ciks(held, known, names, loaded[q], q), loaded[q], q)
                before = [have[k] for k in sorted(have) if k < q]
                if not plausible(snap, before[-1] if before else None):
                    problems.append(f"The new {meta['name']} quarter ({q}) didn't pass the sanity checks, so it was left out.")
                    continue
                snap.update(fund=fund, priced=q, computed=today.isoformat())
                local[f"{fund}:{q}"] = have[q] = snap
                latest = max(latest, q)
                _write(folder() / "sec_snapshots.json", json.dumps(local))
        except Exception as e:  # noqa: BLE001 - keep what we have, try again next time
            problems.append(f"Couldn't check SEC for new {meta['name']} earnings ({e}).")
    if not problems:
        _write(stamp, today.isoformat())
    return problems


def _nport_date(client, url: str) -> str:
    """Quarter end a filing covers, from its index page (the filing itself is 2 MB)."""
    page = client._get(url).decode("utf-8", "ignore")
    m = re.search(r"Period of Report</div>\s*<div class=\"info\">([\d-]+)", page)
    return m.group(1) if m else ""


# ----- put together -----

def load(client=None, progress=None) -> dict:
    """Everything the P/E VS MARKET page needs about the market, refreshed if due."""
    problems = update_from_sec(client, progress=progress) if client is not None else []
    with ThreadPoolExecutor(3) as pool:
        rows, spy, iwm = pool.submit(shiller), pool.submit(fund_prices, "SPY"), pool.submit(fund_prices, "IWM")
        out = {"shiller": rows.result(), "SPY": spy.result(), "IWM": iwm.result()}
    return dict(out, sp=snapshots("sp"), r2k=snapshots("r2k"), problems=problems)


def index_history(src: dict, when: list[date]) -> dict:
    """Monthly P/E for each index: {"sp", "r2k", "r2k_all"} plus where the S&P figure came from."""
    sp = X.shiller_series(src["shiller"], src["SPY"], when) if src["shiller"] else {d.isoformat(): None for d in when}
    last_eps = max((r["date"] for r in src["shiller"] if r["eps"]), default="")
    stale = not last_eps or (when[-1] - X._d(last_eps)).days > STALE_EPS_DAYS
    source = "Shiller"
    if stale:
        own = X.index_series(src["sp"], src["SPY"], when, "pe_all")
        for k, v in own.items():
            if v is not None and (sp.get(k) is None or k[:7] > last_eps[:7]):
                sp[k] = v
        source = "SEC filings (Shiller's data is behind)"
    return {"sp": sp, "r2k": X.index_series(src["r2k"], src["IWM"], when, "pe_profit"),
            "r2k_all": X.index_series(src["r2k"], src["IWM"], when, "pe_all"), "sp_source": source,
            "sp_eps_through": last_eps[:7]}
