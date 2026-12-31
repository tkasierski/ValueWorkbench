"""EIA (Energy Information Administration): oil, gas, fuel and electricity prices and volumes.

API v2: api.eia.gov/v2/... with a free api_key. A series is read through the /v2/seriesid/<id> route,
which translates the familiar v1 series IDs (PET.RWTC.D = WTI spot, daily). There is no text search, so
search covers a bundled list of popular series, the live list of EIA's data areas (routes, to show
where to look), and any series ID you type.
"""
from __future__ import annotations

import re

from .base import Client, Hit, NeedKey, Series, SourceError, matches, now_iso, number, period_date
from .catalog import EIA as POPULAR, search_catalog

BASE = "https://api.eia.gov/v2/"
ID = re.compile(r"^[A-Z0-9_]+\.[A-Z0-9_\-\.]+$", re.I)
FREQ = {"D": "Daily", "W": "Weekly", "M": "Monthly", "Q": "Quarterly", "A": "Annual"}


class Eia(Client):
    name = "EIA"
    key_name = "EIA API key"
    signup = "EIA Open Data: Register page on eia.gov/opendata"
    needs_key = True

    def __init__(self, key: str = "", session=None):
        super().__init__(key, session)
        self._routes: list[dict] | None = None

    def _get(self, path, **params):
        self.need_key()
        j = self.http.call("GET", BASE + path, params=params, secret={"api_key": self.key})
        if isinstance(j, dict) and j.get("error"):
            raise SourceError(f"EIA: {str(j['error'])[:200]}")
        return (j or {}).get("response") or {}

    def search(self, query: str) -> list[Hit]:
        hits = search_catalog(POPULAR, "eia", query)
        q = query.strip()
        if ID.match(q) and not any(h.id == q.upper() for h in hits):
            hits.insert(0, Hit("eia", q.upper(), f"Series ID {q.upper()}", "", FREQ.get(q[-1:].upper(), ""),
                               "Fetched by ID."))
        if q and self.key:
            try:
                if self._routes is None:
                    self._routes = self._get("").get("routes") or []
                for r in self._routes:
                    if matches(q, r.get("id", ""), r.get("name", ""), r.get("description", "")):
                        hits.append(Hit("eia", "route:" + r.get("id", ""), f"Data area: {r.get('name', '')}", "", "",
                                        (r.get("description") or "")[:400] + " Browse it in EIA's API browser for "
                                        "a series ID, then type the ID here.", kind="route"))
            except SourceError:
                pass
        return hits

    def fetch(self, sid: str) -> Series:
        sid = sid.strip().upper()
        if sid.startswith("ROUTE:"):
            raise SourceError("EIA: that is a data area, not a series. Type a series ID such as PET.RWTC.D.")
        try:
            res = self._get(f"seriesid/{sid}", **{"sort[0][column]": "period", "sort[0][direction]": "desc",
                                                   "length": 5000})
        except NeedKey as e:
            raise NeedKey(str(e)) from None
        data = res.get("data") or []
        obs = sorted((d, v) for r in data if (d := period_date(r.get("period", "")))
                     and (v := number(r.get("value"))) is not None)
        if not obs:
            raise SourceError(f"EIA: no data for {sid}.")
        r0 = data[0]
        known = next((c for c in POPULAR if c[0] == sid), None)
        title = r0.get("series-description") or (known[1] if known else sid)
        units = r0.get("units") or (known[2] if known else "")
        freq = (known[3] if known else "") or FREQ.get(sid[-1:], res.get("frequency", ""))
        return Series("eia", sid, title, units, freq, str(res.get("description") or "")[:600], obs, now_iso())
