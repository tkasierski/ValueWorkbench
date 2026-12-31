"""BEA (Bureau of Economic Analysis): NIPA tables (GDP, PCE by product, corporate profits, ...).

API: apps.bea.gov/api/data?UserID=..&method=GetParameterValues&datasetname=NIPA&ParameterName=TableName
     and method=GetData&datasetname=NIPA&TableName=T10101&Frequency=Q&Year=..  (ResultFormat=JSON)
Needs the free BEA UserID. Search runs over the live list of NIPA tables; a table has many lines, so
you pick the line when you pin it. A series ID here is "NIPA:<table>:<line>:<A|Q|M>", e.g. NIPA:T10101:1:Q.
"""
from __future__ import annotations

import re

from .base import Client, Hit, Series, SourceError, matches, now_iso, number, period_date, years_back

URL = "https://apps.bea.gov/api/data"
ID = re.compile(r"^NIPA:([A-Z0-9]+):(\d+):([AQM])$", re.I)
FREQ = {"A": "Annual", "Q": "Quarterly", "M": "Monthly"}


class Bea(Client):
    name = "BEA"
    key_name = "BEA UserID"
    signup = "BEA API: Sign Up page on apps.bea.gov"
    needs_key = True

    def __init__(self, key: str = "", session=None):
        super().__init__(key, session)
        self._tables: list[dict] | None = None

    def _get(self, **params):
        self.need_key()
        j = self.http.call("GET", URL, params=dict(params, ResultFormat="JSON"), secret={"UserID": self.key})
        api = (j or {}).get("BEAAPI") or {}
        res = api.get("Results") or {}
        if isinstance(res, list):
            res = res[0] if res else {}
        err = api.get("Error") or res.get("Error")
        if err:
            if isinstance(err, list):
                err = err[0]
            desc = err.get("APIErrorDescription") or err.get("ErrorDetail", {}).get("Description") or "error"
            raise SourceError(f"BEA: {str(desc)[:200]}")
        return res

    def tables(self) -> list[dict]:
        if self._tables is None:
            res = self._get(method="GetParameterValues", datasetname="NIPA", ParameterName="TableName")
            self._tables = res.get("ParamValue") or []
        return self._tables

    def search(self, query: str) -> list[Hit]:
        q = query.strip()
        m = ID.match(q)
        if m:
            t, line, f = m.group(1).upper(), m.group(2), m.group(3).upper()
            return [Hit("bea", f"NIPA:{t}:{line}:{f}", f"NIPA {t} line {line}", "", FREQ[f], "Fetched by ID.")]
        if not q:
            return []
        out = []
        for t in self.tables():
            name, desc = t.get("TableName", ""), t.get("Description", "")
            if matches(q, name, desc):
                out.append(Hit("bea", f"NIPA:{name}", desc, "", "", "NIPA table: pick a line to pin.", kind="table"))
        return out[:80]

    def _data(self, table: str, freq: str, years) -> list[dict]:
        res = self._get(method="GetData", datasetname="NIPA", TableName=table, Frequency=freq,
                        Year=",".join(str(y) for y in years) if years else "X")
        return res.get("Data") or []

    def lines(self, table_id: str) -> tuple[str, list[tuple[str, str]]]:
        """Lines of a table for the picker: (frequency used, [(line number, description)])."""
        table = table_id.split(":")[-1].upper()
        for f in ("Q", "A", "M"):
            try:
                rows = self._data(table, f, years_back(2))
            except SourceError:
                continue
            seen, out = set(), []
            for r in rows:
                ln = str(r.get("LineNumber", ""))
                if ln and ln not in seen:
                    seen.add(ln)
                    out.append((ln, r.get("LineDescription", "")))
            if out:
                return f, sorted(out, key=lambda x: int(x[0]) if x[0].isdigit() else 0)
        raise SourceError(f"BEA: no lines found for {table}.")

    def fetch(self, sid: str) -> Series:
        m = ID.match(sid.strip())
        if not m:
            raise SourceError("BEA: an ID looks like NIPA:T10101:1:Q (table, line, A/Q/M).")
        table, line, f = m.group(1).upper(), m.group(2), m.group(3).upper()
        rows = [r for r in self._data(table, f, None) if str(r.get("LineNumber")) == line]
        obs = sorted((d, v) for r in rows if (d := period_date(r.get("TimePeriod", "")))
                     and (v := number(r.get("DataValue"))) is not None)
        if not obs:
            raise SourceError(f"BEA: no data for {table} line {line}.")
        r0 = rows[0]
        mult = number(r0.get("UNIT_MULT"))
        unit = r0.get("CL_UNIT") or ""
        scale = {3: "Thousands of ", 6: "Millions of ", 9: "Billions of "}.get(int(mult) if mult else 0, "")
        metric = str(r0.get("METRIC_NAME") or "")
        if unit.lower() == "level" and metric:
            unit = metric                     # "Level" + "Current Dollars" -> "Millions of current dollars"
        units = (scale + unit.lower() if scale and unit else unit) or metric
        title = f"{r0.get('LineDescription', '')} ({table} line {line})"
        name = next((t.get("Description", "") for t in (self._tables or []) if t.get("TableName") == table), "")
        return Series("bea", f"NIPA:{table}:{line}:{f}", title, units, FREQ[f],
                      (name + ". " if name else "") + str(r0.get("METRIC_NAME") or ""), obs, now_iso())
