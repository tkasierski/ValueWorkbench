"""Rebuild fiscal-year and LTM statements from flattened XBRL facts.

Rules (kept identical to the Excel Power Query so results match the template):

Annual values
  * Only 10-K family forms. Duration facts must span 340-380 days; balance-sheet
    facts are instants.
  * For each period end, the most recently filed value wins (picks up restatements).
  * Across a line's candidate tags, the first tag with a value for that period wins.

LTM (last twelve months)
  * The latest 10-Q period end across all mapped tags sets the LTM date.
  * Duration lines: LTM = last fiscal year + current YTD - prior-year YTD.
    Diluted shares use the latest quarter instead (shares don't add up).
  * Balance-sheet lines: the value at the latest 10-Q date.
  * If the latest 10-K is as recent as the latest 10-Q, LTM = that fiscal year.

Every value keeps the facts it came from (tag, form, accession number, filed date)
so any number in the app can be traced back to the filing.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .taxonomy import DURATION, INSTANT, LineItem, STATEMENTS, all_items, by_key

ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS = 340, 380


@dataclass(frozen=True)
class Source:
    role: str          # "FY", "YTD", "YTD_PY", "BAL", "BAL_PY", "Q"
    tag: str
    form: str
    accn: str
    filed: str
    start: str | None
    end: str
    val: float


@dataclass
class Cell:
    value: float | None
    sources: list[Source] = field(default_factory=list)
    derived_from: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    override: float | None = None  # set by the user; shown instead of value

    @property
    def shown(self) -> float | None:
        return self.override if self.override is not None else self.value


@dataclass(frozen=True)
class Period:
    label: str            # "FY2024" or "LTM Sep-2026"
    kind: str             # "FY" or "LTM"
    end: pd.Timestamp
    fiscal_year: int


@dataclass
class StatementSet:
    cik: str
    name: str
    periods: list[Period]
    cells: dict[tuple[str, str], Cell]
    ltm_parts: dict[str, dict[str, Cell]]  # line key -> {"FY","YTD","YTD_PY"} or {"BAL","BAL_PY"}
    ltm_end: pd.Timestamp | None
    last_fy_end: pd.Timestamp | None

    def value(self, key: str, period_label: str) -> float | None:
        cell = self.cells.get((key, period_label))
        return cell.shown if cell else None

    def table(self, shown: bool = True) -> pd.DataFrame:
        """Line items as rows, periods as columns (raw units)."""
        rows = {}
        for item in all_items():
            rows[item.key] = [
                (self.cells[(item.key, p.label)].shown if shown else self.cells[(item.key, p.label)].value)
                if (item.key, p.label) in self.cells else None
                for p in self.periods
            ]
        return pd.DataFrame.from_dict(rows, orient="index", columns=[p.label for p in self.periods])


def _src(role: str, row) -> Source:
    return Source(
        role=role, tag=row["tag"], form=str(row["form"]), accn=str(row["accn"]),
        filed=row["filed"].date().isoformat() if pd.notna(row["filed"]) else "",
        start=row["start"].date().isoformat() if pd.notna(row["start"]) else None,
        end=row["end"].date().isoformat(), val=float(row["val"]),
    )


def _tag_rows(facts: pd.DataFrame, tag: str, unit: str) -> pd.DataFrame:
    return facts[(facts["taxonomy"] == "us-gaap") & (facts["tag"] == tag) & (facts["unit"] == unit)
                 & facts["end"].notna() & facts["val"].notna()]


def _is_form(series: pd.Series, prefix: str) -> pd.Series:
    return series.fillna("").astype(str).str.startswith(prefix)


def annual_values(facts: pd.DataFrame, item: LineItem) -> dict[pd.Timestamp, tuple[float, Source]]:
    out: dict[pd.Timestamp, tuple[float, Source]] = {}
    for tag in item.tags:  # priority order: first tag with a value for that end wins
        t = _tag_rows(facts, tag, item.unit)
        t = t[_is_form(t["form"], "10-K")]
        if item.kind == INSTANT:
            t = t[t["days"].isna()]
        else:
            t = t[t["days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
        if t.empty:
            continue
        latest = t.sort_values("filed", ascending=False).groupby("end", sort=False).head(1)
        for _, row in latest.iterrows():
            if row["end"] not in out:
                out[row["end"]] = (float(row["val"]), _src("FY", row))
    return out


def latest_quarter_end(facts: pd.DataFrame, items: list[LineItem]) -> pd.Timestamp | None:
    tags = {t for i in items for t in i.tags}
    q = facts[(facts["taxonomy"] == "us-gaap") & facts["tag"].isin(tags) & _is_form(facts["form"], "10-Q")]
    return None if q.empty else q["end"].max()


def quarter_values(facts: pd.DataFrame, item: LineItem, q_end: pd.Timestamp):
    """(current row, prior-year row or None) at the latest 10-Q date, for the first tag that has one."""
    shortest = item.key == "DilutedShares"
    for tag in item.tags:
        t = _tag_rows(facts, tag, item.unit)
        t = t[_is_form(t["form"], "10-Q")]
        cur = t[t["end"] == q_end]
        if cur.empty:
            continue
        cur = cur.sort_values(["days", "filed"], ascending=[shortest, False], na_position="last")
        top = cur.iloc[0]
        gap = (q_end - t["end"]).dt.days
        if pd.isna(top["days"]):
            py = t[((gap - 365).abs() <= 10) & t["days"].isna()]
        else:
            py = t[((gap - 365).abs() <= 10) & t["days"].notna() & ((t["days"] - top["days"]).abs() <= 10)]
        py_row = py.sort_values("filed", ascending=False).iloc[0] if not py.empty else None
        return top, py_row
    return None, None


def build(facts: pd.DataFrame, cik: str = "", name: str = "", years: int = 10,
          include_leases_in_debt: bool = False) -> StatementSet:
    items = [i for i in all_items() if i.tags]
    annual = {i.key: annual_values(facts, i) for i in items}

    # Fiscal years come from revenue first (most reliable), else any income line, else assets.
    fy_ends: set[pd.Timestamp] = set()
    for key in ("Revenue", "NetIncome", "Assets"):
        fy_ends = set(annual.get(key, {}))
        if fy_ends:
            break
    fy_ends_sorted = sorted(fy_ends)[-years:]
    last_fy_end = fy_ends_sorted[-1] if fy_ends_sorted else None

    periods = [Period(f"FY{e.year}", "FY", e, e.year) for e in fy_ends_sorted]
    cells: dict[tuple[str, str], Cell] = {}
    for i in items:
        for p in periods:
            hit = annual[i.key].get(p.end)
            cells[(i.key, p.label)] = Cell(hit[0], [hit[1]]) if hit else Cell(None)

    # ----- LTM -----
    q_end = latest_quarter_end(facts, items)
    ltm_parts: dict[str, dict[str, Cell]] = {}
    ltm_end = None
    if last_fy_end is not None:
        if q_end is not None and q_end > last_fy_end:
            ltm_end = q_end
            ltm = Period(f"LTM {q_end:%b-%Y}", "LTM", q_end, q_end.year)
            for i in items:
                cur, py = quarter_values(facts, i, q_end)
                parts: dict[str, Cell] = {}
                if i.kind == INSTANT:
                    if cur is not None:
                        parts["BAL"] = Cell(float(cur["val"]), [_src("BAL", cur)])
                        if py is not None:
                            parts["BAL_PY"] = Cell(float(py["val"]), [_src("BAL_PY", py)])
                    cell = parts.get("BAL", Cell(None))
                elif i.key == "DilutedShares":
                    if cur is not None:
                        parts["YTD"] = Cell(float(cur["val"]), [_src("Q", cur)])
                        if py is not None:
                            parts["YTD_PY"] = Cell(float(py["val"]), [_src("Q", py)])
                    cell = parts.get("YTD", Cell(None))
                else:
                    fy = annual[i.key].get(last_fy_end)
                    if cur is not None:
                        parts["YTD"] = Cell(float(cur["val"]), [_src("YTD", cur)])
                    if py is not None:
                        parts["YTD_PY"] = Cell(float(py["val"]), [_src("YTD_PY", py)])
                    if fy and cur is not None and py is not None:
                        cell = Cell(fy[0] + float(cur["val"]) - float(py["val"]),
                                    [fy[1], _src("YTD", cur), _src("YTD_PY", py)])
                        if cur["start"] is not None and pd.notna(cur["start"]):
                            if abs((cur["start"] - last_fy_end).days - 1) > 7:
                                cell.warnings.append("YTD period does not start right after the last fiscal year end.")
                    elif fy is None and cur is None:
                        cell = Cell(None)  # not filed at all; nothing to warn about
                    elif cur is None:
                        cell = Cell(None, warnings=["No value in the latest 10-Q; LTM left blank (see FY)."])
                    else:
                        missing = [n for n, v in (("last FY", fy), ("prior-year YTD", py)) if v is None]
                        cell = Cell(None, warnings=["LTM needs FY + YTD - prior YTD; missing " + ", ".join(missing) + "."])
                ltm_parts[i.key] = parts
                cells[(i.key, ltm.label)] = cell
        else:
            ltm_end = last_fy_end
            ltm = Period(f"LTM {last_fy_end:%b-%Y}", "LTM", last_fy_end, last_fy_end.year)
            for i in items:
                src = cells[(i.key, f"FY{last_fy_end.year}")]
                cells[(i.key, ltm.label)] = Cell(src.value, list(src.sources),
                                                 warnings=["LTM equals the latest fiscal year (no newer 10-Q)."])
        periods.append(ltm)

    # ----- Derived lines -----
    keyed = by_key()
    for roots in STATEMENTS.values():
        for root in roots:
            for d in root.walk():
                if not d.formula:
                    continue
                terms = list(d.formula)
                if d.key == "TotalDebt" and include_leases_in_debt:
                    terms += [(1, "OperatingLeasesCurrent"), (1, "OperatingLeasesNoncurrent")]
                for p in periods:
                    vals = [(s, k, cells.get((k, p.label), Cell(None)).shown) for s, k in terms]
                    present = [(s, k, v) for s, k, v in vals if v is not None]
                    lacking = [k for k in d.required if cells.get((k, p.label), Cell(None)).shown is None]
                    if lacking:
                        cells[(d.key, p.label)] = Cell(None, derived_from=[k for _, k in terms],
                                                       warnings=["Not filed: " + ", ".join(keyed[k].label for k in lacking)])
                        continue
                    if not present:
                        cells[(d.key, p.label)] = Cell(None, derived_from=[k for _, k in terms])
                        continue
                    missing = [keyed[k].label for _, k, v in vals if v is None]
                    cell = Cell(sum(s * v for s, _, v in present), derived_from=[k for _, k in terms])
                    if missing:
                        cell.warnings.append("Treated as zero (not filed): " + ", ".join(missing))
                    cells[(d.key, p.label)] = cell

    return StatementSet(cik, name, periods, cells, ltm_parts, ltm_end, last_fy_end)


# Line keys the Excel template's EDGAR tab reads from EDGAR_Raw.
TEMPLATE_KEYS = [
    "Revenue", "EBIT", "PretaxIncome", "IncomeTax", "NetIncome", "DA", "Capex", "Cash", "STInvestments",
    "LTDebt", "CurrentDebt", "ShortTermBorrowings", "OperatingLeases", "OperatingLeasesCurrent",
    "OperatingLeasesNoncurrent", "Equity", "Assets", "DilutedShares",
]


def to_edgar_raw(facts: pd.DataFrame, statements: StatementSet, keys: list[str] | None = None) -> pd.DataFrame:
    """Rows in the template's EDGAR_Raw layout: LineItem | Period | FY | end | Value.

    Includes every annual value filed (not just the window shown), like the Power Query.
    """
    keyed = by_key()
    rows = []
    for key in keys or [i.key for i in all_items() if i.tags]:
        item = keyed[key]
        for end, (val, _) in sorted(annual_values(facts, item).items()):
            rows.append((key, "FY", end.year, end, val))
        for role, cell in statements.ltm_parts.get(key, {}).items():
            end = pd.Timestamp(cell.sources[0].end)
            rows.append((key, role, end.year, end, cell.value))
    return pd.DataFrame(rows, columns=["LineItem", "Period", "FY", "end", "Value"])
