"""BLS (Bureau of Labor Statistics): CPI, PPI, employment, wages, productivity.

API: Public Data API v2, POST api.bls.gov/publicAPI/v2/timeseries/data/ with a JSON body
{"seriesid": [...], "startyear", "endyear", "registrationkey", "catalog"}.
There is no search API, so search runs over a bundled list of popular series and also accepts a
series ID you found on the BLS site (Data Finder). The key is optional: without it BLS allows
25 requests a day and 10 years; with the free registration key, 500 a day, 20 years and titles.
"""
from __future__ import annotations

import re

from .base import Client, Hit, Series, SourceError, now_iso, number, years_back
from .catalog import BLS as POPULAR, search_catalog

URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
ID = re.compile(r"^[A-Z]{2}[A-Z0-9]{5,24}$")


def period_iso(year: str, period: str) -> str | None:
    """M01..M12 months, Q01..Q04 quarters, S01/S02 halves, A01 annual. M13 (annual average) is skipped."""
    p = period.upper()
    if p.startswith("M") and p[1:].isdigit() and 1 <= int(p[1:]) <= 12:
        return f"{year}-{int(p[1:]):02d}-01"
    if p.startswith("Q") and p[1:].isdigit() and 1 <= int(p[1:]) <= 4:
        return f"{year}-{(int(p[1:]) - 1) * 3 + 1:02d}-01"
    if p in ("S01", "S02"):
        return f"{year}-{'01' if p == 'S01' else '07'}-01"
    if p == "A01":
        return f"{year}-01-01"
    return None


class Bls(Client):
    name = "BLS"
    key_name = "BLS registration key (optional; raises the daily limit)"
    signup = "BLS Public Data API: Registration page on bls.gov"
    needs_key = "optional"

    def search(self, query: str) -> list[Hit]:
        hits = search_catalog(POPULAR, "bls", query)
        q = query.strip().upper()
        if ID.match(q) and not any(h.id == q for h in hits):
            hits.insert(0, Hit("bls", q, f"Series ID {q} (from the BLS site)", "", "", "Fetched by ID."))
        return hits

    def fetch(self, sid: str) -> Series:
        sid = sid.strip().upper()
        years = years_back(20 if self.key else 10)
        body = {"seriesid": [sid], "startyear": str(years[0]), "endyear": str(years[-1])}
        if self.key:
            body["catalog"] = True
        j = self.http.call("POST", URL, json_body=body, secret={"registrationkey": self.key})
        if j.get("status") != "REQUEST_SUCCEEDED":
            msg = " ".join(str(m) for m in j.get("message") or [])[:240]
            raise SourceError(f"BLS: {msg or j.get('status') or 'request failed'}")
        series = (j.get("Results") or {}).get("series") or []
        if not series or not series[0].get("data"):
            msg = " ".join(str(m) for m in j.get("message") or [])[:240]
            raise SourceError(f"BLS: no data for {sid}. {msg}".strip())
        s = series[0]
        rows = sorted((d, v) for r in s["data"]
                      if (d := period_iso(r.get("year", ""), r.get("period", ""))) and (v := number(r.get("value"))) is not None)
        cat = s.get("catalog") or {}
        known = next((c for c in POPULAR if c[0] == sid), None)
        title = cat.get("series_title") or (known[1] if known else sid)
        units = known[2] if known else ""
        freq = known[3] if known else _guess_freq(s["data"])
        notes = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in cat.items() if k != "series_title" and v)[:600]
        return Series("bls", sid, title, units, freq, notes, rows, now_iso())


def _guess_freq(data) -> str:
    p = (data[0].get("period") or "") if data else ""
    return {"M": "Monthly", "Q": "Quarterly", "S": "Semiannual", "A": "Annual"}.get(p[:1], "")
