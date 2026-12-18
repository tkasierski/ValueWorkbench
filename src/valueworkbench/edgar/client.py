"""Thin client for SEC's free XBRL APIs, with an on-disk cache.

Endpoints:
- https://www.sec.gov/files/company_tickers.json   (ticker -> CIK)
- https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json

Every raw download is saved with its fetch time so a later session can tell
exactly which data a number came from.
"""
from __future__ import annotations

import hashlib
import json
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
        r = raw.get("filings", {}).get("recent", {})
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
        path.write_text(json.dumps(out), encoding="utf-8")
        return out
