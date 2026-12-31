"""Census Bureau economic indicators (EITS): retail sales (MARTS), factory orders (M3), housing starts, ...

API: api.census.gov/data/timeseries/eits/<program>?get=cell_value,time_slot_id,error_data,...
     &for=us:*&time=from+YYYY&category_code=..&data_type_code=..&seasonally_adj=yes|no
The reply is a JSON table whose first row is the header. A series ID here is
"program:category_code:data_type_code:SA|NSA", e.g. marts:44X72:SM:SA (retail and food services).
Search covers a bundled list of popular indicators plus, live, the category list each program
publishes (variables/category_code.json). Searching works without a key; downloading a series needs a free Census API key (the API refuses without one).
"""
from __future__ import annotations

import re

from .base import Client, Hit, NeedKey, Series, SourceError, matches, now_iso, number, period_date, years_back
from .catalog import CENSUS as POPULAR, search_catalog

BASE = "https://api.census.gov/data/timeseries/eits/"
# program -> (default data type, what it measures, units) for categories found by the live search
PROGRAMS = {"marts": ("SM", "Advance retail sales", "Millions of dollars"),
            "m3": ("NO", "Manufacturers' new orders", "Millions of dollars")}
ID = re.compile(r"^([a-z0-9]+):([A-Za-z0-9_]+):([A-Za-z0-9_]+)(?::(SA|NSA))?$", re.I)


def parse_id(sid: str):
    m = ID.match(sid.strip())
    if not m:
        raise SourceError("Census: an ID looks like program:category:data type:SA, e.g. marts:44X72:SM:SA.")
    prog, cat, dt, sa = m.groups()
    return prog.lower(), cat.upper(), dt.upper(), (sa or "SA").upper()


class Census(Client):
    name = "Census"
    key_name = "Census API key"
    signup = "Census Data API: Request a Key page on census.gov"
    needs_key = "fetch"      # search works without one; the EITS download refuses requests without a key

    def __init__(self, key: str = "", session=None):
        super().__init__(key, session)
        self._cats: dict[str, dict] = {}

    def _call(self, url, params):
        try:
            return self.http.call("GET", url, params=params, secret={"key": self.key})
        except NeedKey:
            raise NeedKey(f"Census: add a free {self.key_name} in Settings ({self.signup}).") from None
        except SourceError as e:
            if not self.key and "unexpected reply" in str(e):     # Census answers HTML when it wants a key
                raise NeedKey(f"Census: add a free {self.key_name} in Settings ({self.signup}).") from None
            raise

    def categories(self, prog: str) -> dict:
        if prog not in self._cats:
            j = self._call(f"{BASE}{prog}/variables/category_code.json", {})
            self._cats[prog] = ((j.get("values") or {}).get("item") or {}) if isinstance(j, dict) else {}
        return self._cats[prog]

    def search(self, query: str) -> list[Hit]:
        hits = search_catalog(POPULAR, "census", query)
        seen = {h.id for h in hits}
        q = query.strip()
        if ID.match(q) and q.count(":") >= 2:
            sid = ":".join(parse_id(q))
            if sid not in seen:
                hits.insert(0, Hit("census", sid, f"Series ID {sid}", "", "Monthly", "Fetched by ID."))
                seen.add(sid)
        if not q:
            return hits
        errors = []
        for prog, (dt, what, units) in PROGRAMS.items():
            try:
                cats = self.categories(prog)
            except SourceError as e:
                errors.append(e)
                continue
            for code, label in cats.items():
                sid = f"{prog}:{code}:{dt}:SA"
                if sid not in seen and matches(q, label, code, what):
                    hits.append(Hit("census", sid, f"{what}: {label}", units, "Monthly", f"{prog.upper()} category {code}."))
                    seen.add(sid)
        if not hits and errors:
            raise errors[0]
        return hits

    def fetch(self, sid: str) -> Series:
        self.need_key(fetching=True)
        prog, cat, dt, sa = parse_id(sid)
        sid = f"{prog}:{cat}:{dt}:{sa}"
        params = {"get": "cell_value,time_slot_id,error_data,category_code,data_type_code,seasonally_adj",
                  "for": "us:*", "time": f"from {years_back(16)[0]}",
                  "category_code": cat, "data_type_code": dt, "seasonally_adj": "yes" if sa == "SA" else "no"}
        j = self._call(BASE + prog, params)
        if not isinstance(j, list) or len(j) < 2:
            raise SourceError(f"Census: no data for {sid}.")
        head = [h.lower() for h in j[0]]
        col = {h: i for i, h in enumerate(head)}
        rows = {}
        for r in j[1:]:
            if "error_data" in col and str(r[col["error_data"]]).lower() == "yes":
                continue          # the sampling-error row, not the estimate
            d = period_date(r[col["time"]]) if "time" in col else None
            v = number(r[col["cell_value"]])
            if d and v is not None:
                rows[d] = v
        if not rows:
            raise SourceError(f"Census: no data for {sid}.")
        known = next((c for c in POPULAR if c[0] == sid), None)
        title = known[1] if known else f"{PROGRAMS.get(prog, ('', prog.upper(), ''))[1]}: {self._label(prog, cat)}"
        units = known[2] if known else PROGRAMS.get(prog, ("", "", ""))[2]
        return Series("census", sid, title, units, "Monthly", f"EITS {prog.upper()}, {cat}, {dt}, {sa}.",
                      sorted(rows.items()), now_iso())

    def _label(self, prog, cat):
        try:
            return self.categories(prog).get(cat, cat)
        except SourceError:
            return cat
