"""FRED (St. Louis Fed): 800k+ US and international series, with a real search.

API: api.stlouisfed.org/fred/  series/search, series, series/observations (file_type=json).
Search needs the free FRED API key. Without one, a series you already know (or pinned) is still
fetched from FRED's public graph CSV, which needs no key.
"""
from __future__ import annotations

from .base import Client, Hit, NeedKey, Series, SourceError, now_iso, number

API = "https://api.stlouisfed.org/fred/"
CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"


class Fred(Client):
    name = "FRED"
    key_name = "FRED API key"
    signup = "St. Louis Fed: sign in at FRED, then My Account > API Keys"
    needs_key = True

    def _get(self, path, **params):
        self.need_key()
        j = self.http.call("GET", API + path, params=dict(params, file_type="json"), secret={"api_key": self.key})
        if isinstance(j, dict) and j.get("error_message"):
            raise SourceError(f"FRED: {j['error_message'][:200]}")
        return j

    @staticmethod
    def _hit(s: dict) -> Hit:
        sa = s.get("seasonal_adjustment_short") or ""
        units = s.get("units") or ""
        return Hit("fred", s.get("id", ""), s.get("title", ""), units + (f" ({sa})" if sa and sa not in units else ""),
                   s.get("frequency", ""), (s.get("notes") or "").strip()[:600])

    def search(self, query: str) -> list[Hit]:
        q = query.strip()
        if not q:
            return []
        j = self._get("series/search", search_text=q, limit=60, order_by="popularity", sort_order="desc")
        return [self._hit(s) for s in j.get("seriess", [])]

    def fetch(self, sid: str) -> Series:
        sid = sid.strip().upper()
        if not self.key:
            return self._fetch_csv(sid)
        meta = (self._get("series", series_id=sid).get("seriess") or [{}])[0]
        obs = self._get("series/observations", series_id=sid).get("observations", [])
        h = self._hit(meta) if meta else Hit("fred", sid, sid)
        rows = [(o["date"], v) for o in obs if (v := number(o.get("value"))) is not None]
        return Series("fred", sid, h.title or sid, h.units, h.frequency, h.notes, rows, now_iso())

    def _fetch_csv(self, sid: str) -> Series:
        try:
            text = self.http.call("GET", CSV, params={"id": sid}, want="text")
        except NeedKey:
            raise NeedKey(f"FRED: add a free {self.key_name} in Settings ({self.signup}).") from None
        lines = [ln.split(",") for ln in text.strip().splitlines()]
        if not lines or len(lines[0]) < 2:
            raise SourceError(f"FRED: no data for {sid}.")
        rows = [(a.strip(), v) for a, b, *_ in lines[1:] if (v := number(b)) is not None]
        if not rows:
            raise SourceError(f"FRED: no data for {sid}.")
        return Series("fred", sid, sid, "", "", "Fetched without a key (FRED graph CSV).", rows, now_iso())
