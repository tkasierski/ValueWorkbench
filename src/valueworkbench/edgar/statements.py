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
LOOKBACK_YEARS = 1   # extra fiscal years loaded but not shown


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
    label: str = ""   # the filing's own label (face-statement rows)
    via: str = "SEC companyfacts"  # how the value was matched to this line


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
    # Older fiscal years loaded in the background but not shown, so the first shown year still
    # gets averages, growth, beginning-of-year returns and a full 10-year CAGR.
    lookback: list[Period] = field(default_factory=list)

    def fy_labels(self, include_lookback: bool = True) -> list[str]:
        fys = [p.label for p in self.periods if p.kind == "FY"]
        return [p.label for p in self.lookback] + fys if include_lookback else fys

    def prior_fy(self, label: str) -> str | None:
        """The fiscal year before `label` (may be a hidden lookback year). None for LTM."""
        fys = self.fy_labels()
        i = fys.index(label) if label in fys else -1
        return fys[i - 1] if i > 0 else None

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


def _filed_src(role: str, r) -> Source:
    return Source(role=role, tag=r["concept"], form=str(r["form"]), accn=str(r["accn"]), filed=str(r["filed"]),
                  start=None, end=str(r["end"]), val=float(r["value"]), label=str(r["label"]),
                  via=str(r["map_source"]))


def _filed_annual(filed: pd.DataFrame | None, item: LineItem) -> dict[pd.Timestamp, tuple[float, Source]]:
    if filed is None or filed.empty:
        return {}
    from .mapping import pick
    m = pick(filed[filed["form"].astype(str).str.startswith("10-K")], item.key)
    m = m[m["ptype"] == ("I" if item.kind == INSTANT else "FY")]
    return {pd.Timestamp(r["end"]): (float(r["value"]), _filed_src("FY", r)) for _, r in m.iterrows()}


def _filed_quarter(filed: pd.DataFrame | None, item: LineItem, q_end: pd.Timestamp):
    """(current, prior-year) as (value, Source) pairs from the latest 10-Q's face statements."""
    if filed is None or filed.empty:
        return None, None
    from .mapping import pick
    q = filed[filed["form"].astype(str).str.startswith("10-Q")]
    m = pick(q, item.key)
    if m.empty:
        return None, None
    ends = pd.to_datetime(m["end"])
    if item.kind == INSTANT:
        wanted = ["I"]
    elif item.key == "DilutedShares":
        wanted = ["Q"]
    else:  # year-to-date; a first-quarter 10-Q only has the quarter
        wanted = ["YTD"] if (m["ptype"] == "YTD").any() else ["Q"]
    m = m[m["ptype"].isin(wanted)]
    ends = pd.to_datetime(m["end"])
    cur = m[ends == q_end]
    py = m[((q_end - ends).dt.days - 365).abs() <= 10]
    role_cur = "BAL" if item.kind == INSTANT else ("Q" if item.key == "DilutedShares" else "YTD")
    role_py = "BAL_PY" if item.kind == INSTANT else ("Q" if item.key == "DilutedShares" else "YTD_PY")
    c = (float(cur.iloc[0]["value"]), _filed_src(role_cur, cur.iloc[0])) if not cur.empty else None
    p = (float(py.iloc[0]["value"]), _filed_src(role_py, py.iloc[0])) if not py.empty else None
    return c, p


def _differs(a: float, b: float, tol: float = 0.005) -> bool:
    return abs(a - b) > tol * max(abs(a), abs(b), 1.0)


def build(facts: pd.DataFrame, cik: str = "", name: str = "", years: int = 10,
          include_leases_in_debt: bool = False, filed: pd.DataFrame | None = None) -> StatementSet:
    """Rebuild statements. `filed` (optional) is mapping.map_rows() output from the filings themselves;
    where it has a value it wins (it is what the company printed), and companyfacts fills the gaps."""
    items = [i for i in all_items() if i.tags]
    annual: dict[str, dict] = {}
    conflicts: dict[tuple[str, pd.Timestamp], str] = {}
    for i in items:
        merged = dict(annual_values(facts, i)) if facts is not None and not facts.empty else {}
        for end, (val, src) in _filed_annual(filed, i).items():
            if end in merged and src.via != "your mapping" and _differs(merged[end][0], val):
                conflicts[(i.key, end)] = (f"Face statement shows {val:,.0f}; SEC companyfacts tag "
                                           f"{merged[end][1].tag} shows {merged[end][0]:,.0f}.")
            merged[end] = (val, src)
        annual[i.key] = merged

    fy_ends: set[pd.Timestamp] = set()
    for key in ("Revenue", "NetIncome", "Assets"):
        fy_ends = set(annual.get(key, {}))
        if fy_ends:
            break
    all_ends = sorted(fy_ends)[-(years + LOOKBACK_YEARS):]
    fy_ends_sorted = all_ends[-years:]
    last_fy_end = fy_ends_sorted[-1] if fy_ends_sorted else None

    lookback = [Period(f"FY{e.year}", "FY", e, e.year) for e in all_ends[:-years] if e not in fy_ends_sorted]
    periods = [Period(f"FY{e.year}", "FY", e, e.year) for e in fy_ends_sorted]
    cells: dict[tuple[str, str], Cell] = {}
    for i in items:
        for p in lookback + periods:
            hit = annual[i.key].get(p.end)
            cell = Cell(hit[0], [hit[1]]) if hit else Cell(None)
            if (i.key, p.end) in conflicts:
                cell.warnings.append(conflicts[(i.key, p.end)])
            cells[(i.key, p.label)] = cell

    # ----- LTM -----
    q_ends = []
    if facts is not None and not facts.empty:
        qe = latest_quarter_end(facts, items)
        if qe is not None:
            q_ends.append(qe)
    if filed is not None and not filed.empty:
        fq = filed[filed["form"].astype(str).str.startswith("10-Q") & filed["ptype"].isin(["YTD", "Q", "I"])]
        if not fq.empty:
            q_ends.append(pd.to_datetime(fq["end"]).max())
    q_end = max(q_ends) if q_ends else None

    ltm_parts: dict[str, dict[str, Cell]] = {}
    ltm_end = None
    if last_fy_end is not None:
        if q_end is not None and q_end > last_fy_end:
            ltm_end = q_end
            ltm = Period(f"LTM {q_end:%b-%Y}", "LTM", q_end, q_end.year)
            for i in items:
                cur, py = _filed_quarter(filed, i, q_end)
                if (cur is None or py is None) and facts is not None and not facts.empty:
                    fc, fp = quarter_values(facts, i, q_end)
                    role_c = "BAL" if i.kind == INSTANT else ("Q" if i.key == "DilutedShares" else "YTD")
                    role_p = "BAL_PY" if i.kind == INSTANT else ("Q" if i.key == "DilutedShares" else "YTD_PY")
                    if cur is None and fc is not None:
                        cur = (float(fc["val"]), _src(role_c, fc))
                    if py is None and fp is not None:
                        py = (float(fp["val"]), _src(role_p, fp))
                parts: dict[str, Cell] = {}
                if i.kind == INSTANT or i.key == "DilutedShares":
                    k_cur, k_py = ("BAL", "BAL_PY") if i.kind == INSTANT else ("YTD", "YTD_PY")
                    if cur is not None:
                        parts[k_cur] = Cell(cur[0], [cur[1]])
                    if py is not None:
                        parts[k_py] = Cell(py[0], [py[1]])
                    cell = parts.get(k_cur, Cell(None))
                else:
                    fy = annual[i.key].get(last_fy_end)
                    if cur is not None:
                        parts["YTD"] = Cell(cur[0], [cur[1]])
                    if py is not None:
                        parts["YTD_PY"] = Cell(py[0], [py[1]])
                    if fy and cur is not None and py is not None:
                        cell = Cell(fy[0] + cur[0] - py[0], [fy[1], cur[1], py[1]])
                        start = cur[1].start
                        if start and abs((pd.Timestamp(start) - last_fy_end).days - 1) > 7:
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
                                                 warnings=["LTM equals the latest fiscal year (no newer 10-Q)."]
                                                 if src.value is not None else [])
        periods.append(ltm)

    # ----- EBIT fallback -----
    # Some companies don't print an operating-income subtotal (ROL before 2019). Rebuild it as
    # pre-tax income + interest expense and say so, rather than leaving every return blank.
    for p in lookback + periods:
        e = cells.get(("EBIT", p.label))
        pre = cells.get(("PretaxIncome", p.label))
        if e is not None and e.shown is None and pre is not None and pre.shown is not None:
            intx = cells.get(("InterestExpense", p.label))
            iv = abs(intx.shown) if intx is not None and intx.shown is not None else 0.0
            e.value = pre.shown + iv
            e.derived_from = ["PretaxIncome", "InterestExpense"]
            e.warnings.append("No operating income line filed; EBIT = pre-tax income + interest expense "
                              "(includes any other income/expense).")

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
                for p in lookback + periods:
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

    return StatementSet(cik, name, periods, cells, ltm_parts, ltm_end, last_fy_end, lookback)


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
