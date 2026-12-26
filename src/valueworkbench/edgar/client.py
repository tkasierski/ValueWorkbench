"""Thin client for SEC's free XBRL APIs, with an on-disk cache.

Endpoints:
- https://www.sec.gov/files/company_tickers.json   (ticker -> CIK)
- https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json

Every raw download is saved with its fetch time so a later session can tell
exactly which data a number came from.
"""
from __future__ import annotations

import hashlib
import html as htmlmod
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import requests

from ..config import data_dir

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"


class EdgarError(RuntimeError):
    pass


def normalize_cik(cik: str | int) -> str:
    digits = "".join(ch for ch in str(cik) if ch.isdigit())
    if not digits:
        raise EdgarError(f"Not a CIK: {cik!r}")
    return digits.zfill(10)


@dataclass
class RawFacts:
    cik: str
    payload: dict
    fetched_at: str  # ISO-8601 UTC
    url: str
    sha256: str
    from_cache: bool


class EdgarClient:
    def __init__(self, user_agent: str, cache_dir: Path | None = None, session: requests.Session | None = None):
        if not user_agent or "@" not in user_agent:
            raise EdgarError(
                "SEC requires a User-Agent with your name and email, e.g. 'Jane Doe jane@example.com'. "
                "Set it in Settings."
            )
        self.user_agent = user_agent
        self.cache_dir = cache_dir or (data_dir() / "cache" / "edgar")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session = session or requests.Session()
        self._last_call = 0.0

    # SEC's fair-access limit is 10 requests/second; stay well under it.
    def _get(self, url: str) -> bytes:
        wait = 0.2 - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        resp = self.session.get(url, headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}, timeout=30)
        self._last_call = time.monotonic()
        if resp.status_code == 404:
            raise EdgarError(f"SEC has no data at {url}")
        resp.raise_for_status()
        return resp.content

    def ticker_map(self, max_age_days: float = 7) -> dict[str, dict]:
        path = self.cache_dir / "company_tickers.json"
        if path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400:
            raw = json.loads(path.read_text(encoding="utf-8"))
        else:
            content = self._get(TICKERS_URL)
            path.write_bytes(content)
            raw = json.loads(content)
        return {
            str(v["ticker"]).upper(): {"cik": normalize_cik(v["cik_str"]), "name": v.get("title", "")}
            for v in raw.values()
        }

    def lookup(self, ticker_or_cik: str) -> tuple[str, str, str]:
        """Return (cik, ticker, name) for a ticker or a CIK."""
        text = ticker_or_cik.strip().upper()
        if text.isdigit():
            cik = normalize_cik(text)
            for t, v in self.ticker_map().items():
                if v["cik"] == cik:
                    return cik, t, v["name"]
            return cik, "", ""
        # SEC lists class shares with a dash (BRK-B); Morningstar uses a dot (BRK.B).
        tm = self.ticker_map()
        for candidate in (text, text.replace(".", "-"), text.replace("-", ".")):
            if candidate in tm:
                return tm[candidate]["cik"], candidate, tm[candidate]["name"]
        raise EdgarError(f"Ticker {text} not found in SEC's ticker list")

    def company_facts(self, cik: str | int, refresh: bool = False) -> RawFacts:
        cik = normalize_cik(cik)
        url = FACTS_URL.format(cik=cik)
        body_path = self.cache_dir / f"CIK{cik}.json"
        meta_path = self.cache_dir / f"CIK{cik}.meta.json"
        if body_path.exists() and meta_path.exists() and not refresh:
            content = body_path.read_bytes()
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return RawFacts(cik, json.loads(content), meta["fetched_at"], url, meta["sha256"], True)
        content = self._get(url)
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        sha = hashlib.sha256(content).hexdigest()
        body_path.write_bytes(content)
        meta_path.write_text(json.dumps({"fetched_at": fetched_at, "sha256": sha, "url": url}), encoding="utf-8")
        return RawFacts(cik, json.loads(content), fetched_at, url, sha, False)

    def profile(self, cik: str | int, max_age_days: float = 30) -> dict:
        """SIC code and description from SEC submissions (cached; only the small profile is kept)."""
        cik = normalize_cik(cik)
        path = self.cache_dir / f"CIK{cik}.profile.json"
        if path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400:
            return json.loads(path.read_text(encoding="utf-8"))
        raw = json.loads(self._get(SUBMISSIONS_URL.format(cik=cik)))
        prof = {k: raw.get(k) for k in ("sic", "sicDescription", "fiscalYearEnd", "stateOfIncorporation",
                                        "category", "exchanges")}
        path.write_text(json.dumps(prof), encoding="utf-8")
        return prof

    def filings(self, cik: str | int, max_age_days: float = 0.5) -> list[dict]:
        """Recent filings (about the last 1,000) from SEC submissions, newest first:
        form, filed, report, accn, items (8-K item codes), doc (primary document), desc, url, index."""
        cik = normalize_cik(cik)
        path = self.cache_dir / f"CIK{cik}.filings.json"
        if path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400:
            return json.loads(path.read_text(encoding="utf-8"))
        raw = json.loads(self._get(SUBMISSIONS_URL.format(cik=cik)))
        prof = {k: raw.get(k) for k in ("sic", "sicDescription", "fiscalYearEnd", "stateOfIncorporation",
                                        "category", "exchanges")}
        (self.cache_dir / f"CIK{cik}.profile.json").write_text(json.dumps(prof), encoding="utf-8")
        out = self._filing_rows(cik, raw.get("filings", {}).get("recent", {}))
        path.write_text(json.dumps(out), encoding="utf-8")
        return out

    def older_filings(self, cik: str | int, pages: int = 5) -> list[dict]:
        """Filings before the last 1,000 or so, which SEC keeps on separate pages, newest first. Not cached."""
        cik = normalize_cik(cik)
        raw = json.loads(self._get(SUBMISSIONS_URL.format(cik=cik)))
        out = []
        for page in (raw.get("filings", {}).get("files") or [])[:pages]:
            out += self._filing_rows(cik, json.loads(self._get(SUBMISSIONS_URL.rsplit("/", 1)[0] + "/" + page["name"])))
        return out

    @staticmethod
    def _filing_rows(cik: str, r: dict) -> list[dict]:
        out = []
        n = len(r.get("form", []))
        cik_int = int(cik)
        for i in range(n):
            accn = r["accessionNumber"][i]
            folder = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accn.replace('-', '')}"
            doc = r.get("primaryDocument", [""] * n)[i]
            out.append({"form": r["form"][i], "filed": r["filingDate"][i], "report": r.get("reportDate", [""] * n)[i],
                        "accn": accn, "items": r.get("items", [""] * n)[i] or "", "doc": doc,
                        "desc": r.get("primaryDocDescription", [""] * n)[i] or "",
                        "url": f"{folder}/{doc}" if doc else f"{folder}/", "index": f"{folder}/{accn}-index.htm"})
        return out

    def adr_info(self, cik: str | int, max_age_days: float = 90, max_bytes: int = 4_000_000) -> dict:
        """ADR ratio from the cover page of the latest 20-F / 40-F (cached). {"ratio": None} when the filer has
        no ADRs or the cover doesn't say. Reads only the start of the document (the cover)."""
        cik = normalize_cik(cik)
        path = self.cache_dir / f"CIK{cik}.adr.json"
        if path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400:
            return json.loads(path.read_text(encoding="utf-8"))
        out: dict = {"ratio": None}
        annual = [f for f in self.filings(cik) if str(f.get("form", "")).split("/")[0] in ("20-F", "40-F")
                  and f.get("doc")]
        if annual:
            f = annual[0]
            out.update(form=f["form"], filed=f["filed"], url=f["url"])
            hit = None
            try:
                wait = 0.2 - (time.monotonic() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
                with self.session.get(f["url"], headers={"User-Agent": self.user_agent}, timeout=60, stream=True) as r:
                    self._last_call = time.monotonic()
                    r.raise_for_status()
                    buf = b""
                    for chunk in r.iter_content(256_000):
                        buf += chunk
                        hit = parse_adr_cover(buf.decode("utf-8", "ignore")) if b"epositary" in buf else None
                        if hit or len(buf) >= max_bytes:
                            break
                if hit:
                    out.update(hit)
            except Exception as e:  # noqa: BLE001 - a missing ratio is flagged, not fatal
                out["error"] = str(e)
                return out           # don't cache a failed read
        path.write_text(json.dumps(out), encoding="utf-8")
        return out


# ----- ADRs (20-F / 40-F filers) -----

_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
              "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "twenty-five": 25, "thirty": 30,
              "forty": 40, "fifty": 50, "hundred": 100, "one hundred": 100}
_FRACTIONS = {"half": 2, "third": 3, "quarter": 4, "fourth": 4, "fifth": 5, "sixth": 6, "eighth": 8, "tenth": 10,
              "twentieth": 20, "fiftieth": 50, "hundredth": 100}
_ADS = re.compile(r"American\s+Depositary\s+Shares?\s*,?\s*(?:\(\s*\w+\s*\)\s*,?\s*)?each\s+representing\s+"
                  r"(?P<qty>[\w\-\s.]+?)\s+(?:of\s+(?:one|an?)\s+)?(?:ordinary|common|class\s+\w+\s+ordinary|"
                  r"class\s+\w+\s+common)?\s*shares?\b", re.I)


def _qty(text: str) -> float | None:
    """'five' -> 5, '5' -> 5, 'one-fifth' -> 0.2, 'one half' -> 0.5."""
    q = re.sub(r"\s+", " ", text.strip().lower())
    try:
        return float(q.replace(",", ""))
    except ValueError:
        pass
    if q in _NUM_WORDS:
        return float(_NUM_WORDS[q])
    m = re.match(r"(one|two|three|a)[\s-](\w+?)s?$", q)
    if m and m.group(2) in _FRACTIONS:
        n = 1 if m.group(1) in ("one", "a") else _NUM_WORDS[m.group(1)]
        return n / _FRACTIONS[m.group(2)]
    return None


def parse_adr_cover(text: str) -> dict | None:
    """Ordinary shares per ADR from a 20-F cover ("American Depositary Shares, each representing five
    ordinary shares ... RTO New York Stock Exchange"). {"ratio", "symbol", "text"} or None."""
    plain = htmlmod.unescape(re.sub(r"<[^>]+>", " ", text)).replace("\u200b", " ")
    plain = re.sub(r"\s+", " ", plain)
    m = _ADS.search(plain)
    if not m:
        return None
    ratio = _qty(m.group("qty"))
    if ratio is None or ratio <= 0:
        return None
    tail = plain[m.end():m.end() + 160]
    sym = re.search(r"\b([A-Z][A-Z.\-]{0,6})\s+(?:The\s+)?(?:New York Stock Exchange|NYSE|Nasdaq|NASDAQ)", tail)
    return {"ratio": ratio, "symbol": sym.group(1) if sym else None,
            "text": plain[m.start():m.end() + 60].strip()}
