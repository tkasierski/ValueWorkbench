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

import dataclasses

import pandas as pd

from . import ifrs as ifrsmod
from .fiscal import fiscal_year, fiscal_years, same_year
from .taxonomy import DURATION, INSTANT, LineItem, STATEMENTS, all_items, by_key

ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS = 340, 380
LOOKBACK_YEARS = 1   # extra fiscal years loaded but not shown


@dataclass(frozen=True)
class Basis:
    """Which facts a company's statements are built from.

    US filers: us-gaap tags from 10-K / 10-Q, in USD (unchanged). Foreign private issuers file 20-F or
    40-F; their tags are ifrs-full (IFRS filers, edgar/ifrs.py) or us-gaap, in their own reporting
    currency, with no 10-Q (LTM = last fiscal year unless a 6-K carries XBRL)."""
    accounting: str = "US GAAP"           # "US GAAP" or "IFRS"
    taxonomy: str = "us-gaap"
    annual_forms: tuple = ("10-K",)
    quarter_forms: tuple = ("10-Q",)
    currency: str = "USD"

    @property
    def is_ifrs(self) -> bool:
        return self.accounting == "IFRS"

    @property
    def foreign(self) -> bool:
        return self.annual_forms != ("10-K",)

    def unit(self, unit: str) -> str:
        """Our line units are written in USD; a filer reporting in GBP reads GBP, GBP/shares."""
        return unit.replace("USD", self.currency) if self.currency != "USD" else unit

    def tags(self, item: LineItem) -> list[str]:
        return ifrsmod.ifrs_tags(item.key) if self.is_ifrs else list(item.tags)


GAAP = Basis()


def detect_basis(facts: pd.DataFrame | None) -> Basis:
    """US GAAP 10-K filer (the usual case), else a 20-F / 40-F filer in IFRS or US GAAP."""
    if facts is None or facts.empty:
        return GAAP
    form = facts["form"].fillna("").astype(str)
    gaap = facts["taxonomy"] == "us-gaap"
    if (gaap & form.str.startswith(("10-K", "10-Q"))).any():
        return GAAP
    fpi = form.str.startswith(ifrsmod.FPI_ANNUAL_FORMS)
    if (gaap & fpi).any():
        cur = ifrsmod.reporting_currency(facts, "us-gaap", ifrsmod.FPI_ANNUAL_FORMS,
                                         ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                                          "NetIncomeLoss", "Assets"])
        return Basis("US GAAP", "us-gaap", ifrsmod.FPI_ANNUAL_FORMS, ("6-K",), cur)
    ifrs = facts["taxonomy"] == ifrsmod.IFRS
    if ifrs.any():
        cur = ifrsmod.reporting_currency(facts, ifrsmod.IFRS, ifrsmod.ANNUAL_FORMS)
        return Basis("IFRS", ifrsmod.IFRS, ifrsmod.ANNUAL_FORMS, ("6-K",), cur)
    return GAAP


def prepare(facts: pd.DataFrame | None) -> tuple[pd.DataFrame | None, Basis]:
    """(facts ready for our line items, basis). IFRS working-capital adjustments are filed as the cash
    effect; our lines are filed as the increase, so those tags are negated here, once."""
    basis = detect_basis(facts)
    if basis.is_ifrs:
        facts = facts.copy()
        m = (facts["taxonomy"] == ifrsmod.IFRS) & facts["tag"].isin(ifrsmod.NEGATE)
        facts.loc[m, "val"] = -facts.loc[m, "val"]
    return facts, basis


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
    # Disclosed rates (weighted-average interest on debt), latest 10-K: {"lt": (rate, end), "st": (rate, end)}
    debt_rates: dict = field(default_factory=dict)
    # How the figures were built: "US GAAP" or "IFRS", reporting currency, annual form (10-K, 20-F, 40-F),
    # ordinary shares per ADR when share figures were put on an ADR basis, and plain notes for 20-F filers.
    accounting: str = "US GAAP"
    currency: str = "USD"
    annual_form: str = "10-K"
    adr_ratio: float | None = None
    basis_notes: list = field(default_factory=list)

    @property
    def is_ifrs(self) -> bool:
        return self.accounting == "IFRS"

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


def _tag_rows(facts: pd.DataFrame, tag: str, unit: str, basis: Basis = GAAP) -> pd.DataFrame:
    return facts[(facts["taxonomy"] == basis.taxonomy) & (facts["tag"] == tag) & (facts["unit"] == basis.unit(unit))
                 & facts["end"].notna() & facts["val"].notna()]


def _is_form(series: pd.Series, prefix) -> pd.Series:
    """prefix: one form ("10-K") or a tuple of them; amendments (10-K/A, 20-F/A) count."""
    if isinstance(prefix, (tuple, list)) and not prefix:
        return pd.Series(False, index=series.index)
    return series.fillna("").astype(str).str.startswith(tuple(prefix) if isinstance(prefix, list) else prefix)


def annual_values(facts: pd.DataFrame, item: LineItem, basis: Basis = GAAP) -> dict[pd.Timestamp, tuple[float, Source]]:
    out: dict[pd.Timestamp, tuple[float, Source]] = {}
    for tag in basis.tags(item):  # priority order: first tag with a value for that end wins
        t = _tag_rows(facts, tag, item.unit, basis)
        t = t[_is_form(t["form"], basis.annual_forms)]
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


def _restate_for_splits(facts: pd.DataFrame, item: LineItem, merged: dict, basis: Basis = GAAP) -> None:
    """Later 10-Ks restate share counts and per-share figures for a split, but years that were never
    refiled keep the old basis (AAPL FY2017 diluted shares 5.25bn next to 20bn in FY2018). Put every
    year on today's basis, using the split seen in the restatements."""
    events = []
    for tag in basis.tags(item):
        t = _tag_rows(facts, tag, item.unit, basis)
        t = t[_is_form(t["form"], basis.annual_forms)]
        t = t[t["days"].isna()] if item.kind == INSTANT else t[t["days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
        if not t.empty:
            events += [e for e in _split_events(t) if e not in events]
    if not events:
        return
    for end, (val, src) in list(merged.items()):
        try:
            filed = pd.Timestamp(str(src.filed)[:10])
        except Exception:
            continue
        m = 1.0
        for when, r in events:
            if filed < when and end < when:
                m *= r
        if m != 1.0:
            note = f"{m:g}:1 split" if m > 1 else f"1:{1 / m:g} reverse split"
            src = dataclasses.replace(src, label=f"{src.label or src.tag} (put on today's basis for a {note})")
            merged[end] = (val * m if item.unit == "shares" else val / m, src)


SPLIT_RATIOS = (2, 3, 4, 5, 7, 8, 10, 15, 20, 1.5, 1.25, 4 / 3, 5 / 3, 2.5)


def _split_events(t: pd.DataFrame) -> list[tuple[pd.Timestamp, float]]:
    """Stock splits seen as restatements: a refiling that moves the same periods' figures by a split
    ratio. Only counted when at least two different years move by the same ratio in the same filing
    (one year moving is usually an ordinary restatement). Returns [(filed date, share-count multiplier)]."""
    per_share = str(t["unit"].iloc[0]).endswith("/shares")
    seen: dict[tuple[str, float], set] = {}
    when: dict[tuple[str, float], pd.Timestamp] = {}
    for end, g in t.sort_values("filed").groupby("end"):
        vals = [(f, a, v) for f, a, v in g[["filed", "accn", "val"]].values.tolist() if v]
        for (_f0, _a0, v0), (f1, a1, v1) in zip(vals, vals[1:]):
            m = v0 / v1 if per_share else v1 / v0      # shares multiplier
            if m <= 0:
                continue
            big = m if m >= 1 else 1 / m
            hit = next((r for r in SPLIT_RATIOS if abs(big - r) < 0.01 * r), None)
            if hit is None:
                continue
            k = (str(a1), round(hit if m >= 1 else 1 / hit, 6))
            seen.setdefault(k, set()).add(end)
            when[k] = f1
    events: list[tuple[pd.Timestamp, float]] = []
    for k, ends in seen.items():
        if len(ends) >= 2 and not any(abs((w - when[k]).days) < 200 and abs(x - k[1]) < 1e-6 for w, x in events):
            events.append((when[k], k[1]))
    return events


def latest_quarter_end(facts: pd.DataFrame, items: list[LineItem], basis: Basis = GAAP) -> pd.Timestamp | None:
    tags = {t for i in items for t in basis.tags(i)}
    q = facts[(facts["taxonomy"] == basis.taxonomy) & facts["tag"].isin(tags)
              & _is_form(facts["form"], basis.quarter_forms)]
    return None if q.empty else q["end"].max()


def quarter_values(facts: pd.DataFrame, item: LineItem, q_end: pd.Timestamp, basis: Basis = GAAP):
    """(current row, prior-year row or None) at the latest 10-Q date, for the first tag that has one."""
    shortest = item.key == "DilutedShares"
    for tag in basis.tags(item):
        t = _tag_rows(facts, tag, item.unit, basis)
        t = t[_is_form(t["form"], basis.quarter_forms)]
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
          include_leases_in_debt: bool = False, filed: pd.DataFrame | None = None,
          adr_ratio: float | None = None) -> StatementSet:
    """Rebuild statements. `filed` (optional) is mapping.map_rows() output from the filings themselves;
    where it has a value it wins (it is what the company printed), and companyfacts fills the gaps.

    20-F / 40-F filers (IFRS or US GAAP) are read from their own taxonomy and reporting currency (see
    Basis). adr_ratio: ordinary shares per ADR, when the price you'll use is the ADR's; share counts are
    divided and per-share figures multiplied by it, so price x shares is the market cap."""
    facts, basis = prepare(facts)
    items = [i for i in all_items() if i.tags]
    annual: dict[str, dict] = {}
    conflicts: dict[tuple[str, pd.Timestamp], str] = {}
    adr = adr_ratio if adr_ratio and adr_ratio > 0 and abs(adr_ratio - 1) > 1e-9 else None
    for i in items:
        merged = dict(annual_values(facts, i, basis)) if facts is not None and not facts.empty else {}
        for end, (val, src) in _filed_annual(filed, i).items():
            if end in merged and src.via != "your mapping" and i.key not in _sum_keys() and _differs(merged[end][0], val):
                conflicts[(i.key, end)] = (f"Face statement shows {val:,.0f}; SEC companyfacts tag "
                                           f"{merged[end][1].tag} shows {merged[end][0]:,.0f}.")
            merged[end] = (val, src)
        if i.unit in ("shares", "USD/shares") and facts is not None and not facts.empty:
            _restate_for_splits(facts, i, merged, basis)
        if adr and i.unit in ("shares", "USD/shares"):
            m = 1 / adr if i.unit == "shares" else adr
            note = f"per ADR: 1 ADR = {adr:g} ordinary shares"
            merged = {e: (v * m, dataclasses.replace(s, label=f"{s.label or s.tag} ({note})"))
                      for e, (v, s) in merged.items()}
        annual[i.key] = merged

    fy_ends: set[pd.Timestamp] = set()
    for key in ("Revenue", "NetIncome", "Assets"):
        fy_ends = set(annual.get(key, {}))
        if fy_ends:
            break
    # One year filed under two dates a few days apart: keep the better-filled date, and use the other's
    # figures only where it has none (each Source keeps the date it was filed under).
    strays = same_year({e: sum(e in v for v in annual.values()) for e in fy_ends})
    for vals in annual.values():
        for stray, end in strays.items():
            if stray in vals:
                vals.setdefault(end, vals[stray])
    fy_ends -= set(strays)
    all_ends = sorted(fy_ends)[-(years + LOOKBACK_YEARS):]
    fy_ends_sorted = all_ends[-years:]
    last_fy_end = fy_ends_sorted[-1] if fy_ends_sorted else None

    fy_of = fiscal_years(all_ends)
    lookback = [Period(f"FY{fy_of[e]}", "FY", e, fy_of[e]) for e in all_ends[:-years] if e not in fy_ends_sorted]
    periods = [Period(f"FY{fy_of[e]}", "FY", e, fy_of[e]) for e in fy_ends_sorted]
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
        qe = latest_quarter_end(facts, items, basis)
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
                    fc, fp = quarter_values(facts, i, q_end, basis)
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
            why = ("LTM equals the latest fiscal year: 20-F / 40-F filers file no 10-Q (6-K interim reports "
                   "carry no XBRL)." if basis.foreign else "LTM equals the latest fiscal year (no newer 10-Q).")
            for i in items:
                src = cells[(i.key, f"FY{fy_of[last_fy_end]}")]
                cells[(i.key, ltm.label)] = Cell(src.value, list(src.sources),
                                                 warnings=[why] if src.value is not None else [])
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

    if basis.foreign:
        _fill_ifrs_totals(facts, basis, lookback + periods, cells)
    _fill_totals(lookback + periods, cells)
    rates = _debt_rates(facts) if facts is not None and not facts.empty else {}
    for p in lookback + periods:
        # A combined "change in operating capital" line already includes the detail lines (KO files
        # the combined line on the face, the detail in notes): use it alone, never both.
        oc = cells.get(("ChgOperatingCapital", p.label))
        if oc is not None and oc.value is not None and ("WCCashEffect", p.label) in cells:
            cells[("WCCashEffect", p.label)] = Cell(-oc.value, [], derived_from=["ChgOperatingCapital"])
    _flag_stopped(items, periods, cells)
    out = StatementSet(cik, name, periods, cells, ltm_parts, ltm_end, last_fy_end, lookback)
    out.debt_rates = rates
    out.accounting, out.currency, out.annual_form = basis.accounting, basis.currency, basis.annual_forms[0]
    out.adr_ratio = adr
    if basis.foreign:
        out.basis_notes = _foreign_notes(facts, basis, out, adr)
    return out


def _fill_ifrs_totals(facts, basis: Basis, periods, cells) -> None:
    """IFRS balance sheets often have no total assets / total liabilities line (Rentokil files current and
    non-current only): add them up. Intangibles ex. goodwill from 'intangible assets and goodwill'."""
    for total, parts in (("Assets", ("CurrentAssets", "NoncurrentAssets")),
                         ("Liabilities", ("CurrentLiabilities", "NoncurrentLiabilities"))):
        for p in periods:
            c = cells.get((total, p.label))
            vals = [cells.get((k, p.label)) for k in parts]
            if c is None or c.value is not None or any(v is None or v.value is None for v in vals):
                continue
            cells[(total, p.label)] = Cell(sum(v.value for v in vals), [], derived_from=list(parts),
                                           warnings=["Not filed as one line; current + non-current."])
    if basis.is_ifrs and facts is not None and not facts.empty:
        both = annual_values(facts, LineItem("_IntangiblesAndGoodwill", "", ["IntangibleAssetsAndGoodwill"], INSTANT),
                             dataclasses.replace(basis, accounting="US GAAP"))
        for p in periods:
            c, g = cells.get(("Intangibles", p.label)), cells.get(("Goodwill", p.label))
            hit = both.get(p.end)
            if c is None or c.value is not None or g is None or g.value is None or hit is None:
                continue
            cells[("Intangibles", p.label)] = Cell(hit[0] - g.value, [hit[1]], derived_from=["Goodwill"],
                                                   warnings=["Intangible assets and goodwill (filed) - goodwill."])


def _foreign_notes(facts, basis: Basis, st: StatementSet, adr) -> list[str]:
    """Plain notes on how a 20-F / 40-F filer's statements were built (shown in tooltips)."""
    notes = [f"{basis.accounting} filer ({basis.annual_forms[0]}); figures in {basis.currency} as filed."]
    # years filed only in another currency are left blank, never converted or mixed
    shown = {p.end for p in st.lookback + st.periods if p.kind == "FY"}
    other: dict[str, set] = {}
    rev_tags = basis.tags(by_key()["Revenue"]) + basis.tags(by_key()["NetIncome"])
    t = facts[(facts["taxonomy"] == basis.taxonomy) & facts["tag"].isin(rev_tags)
              & _is_form(facts["form"], basis.annual_forms) & facts["days"].between(ANNUAL_MIN_DAYS, ANNUAL_MAX_DAYS)]
    for unit, g in t.groupby("unit"):
        if unit == basis.currency:
            continue
        missing = sorted({fiscal_year(e) for e in g["end"] if e not in shown})
        if missing:
            other[str(unit)] = set(missing)
    for unit, ys in other.items():
        yl = sorted(ys)
        span = f"FY{yl[0]}" + (f"-FY{yl[-1]}" if len(yl) > 1 else "")
        notes.append(f"{span} filed only in {unit}: left blank rather than converted or mixed with {basis.currency}.")
    if st.periods and st.periods[-1].kind == "LTM" and st.ltm_end == st.last_fy_end:
        notes.append("LTM = last fiscal year (no 10-Q; 6-K interim reports carry no XBRL).")
    if adr:
        notes.append(f"Share counts and per-share figures are per ADR (1 ADR = {adr:g} ordinary shares), to match "
                     "the ADR price.")
    if basis.is_ifrs:
        notes.append(ifrsmod.LEASE_NOTE)
    return notes


def _fill_totals(periods, cells) -> None:
    """Most companies don't file a non-current subtotal; work it out so the tree adds up."""
    for key, total, part, _how in (("NoncurrentAssets", "Assets", "CurrentAssets", "total assets - current assets"),
                                  ("NoncurrentLiabilities", "Liabilities", "CurrentLiabilities",
                                   "total liabilities - current liabilities")):
        for p in periods:
            c = cells.get((key, p.label))
            t, q = cells.get((total, p.label)), cells.get((part, p.label))
            if c is None or c.value is not None or t is None or q is None or t.value is None or q.value is None:
                continue
            cells[(key, p.label)] = Cell(t.value - q.value, [], derived_from=[total, part],
                                         warnings=[])  # derived_from shows how


def _flag_stopped(items, periods, cells) -> None:
    """A line reported for years that then goes blank was usually folded into another line by the
    company (AAPL stopped breaking out interest expense after FY2023). Say so on the blank cells."""
    fys = [p.label for p in periods if p.kind == "FY"]
    for i in items:
        vals = [cells.get((i.key, f)) for f in fys]
        have = [k for k, c in enumerate(vals) if c is not None and c.value is not None]
        if len(have) < 2 or have[-1] == len(fys) - 1:
            continue
        last = fys[have[-1]]
        msg = (f"Not reported separately after {last}: the company stopped filing this line "
               "(usually folded into a broader line). Map it from the filing if it's in a note.")
        for f in fys[have[-1] + 1:] + [p.label for p in periods if p.kind == "LTM"]:
            c = cells.get((i.key, f))
            if c is not None and c.value is None and msg not in c.warnings:
                c.warnings.append(msg)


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
    facts, basis = prepare(facts)
    for key in keys or [i.key for i in all_items() if i.tags]:
        item = keyed[key]
        for end, (val, _) in sorted(annual_values(facts, item, basis).items()):
            rows.append((key, "FY", fiscal_year(end), end, val))
        for role, cell in statements.ltm_parts.get(key, {}).items():
            end = pd.Timestamp(cell.sources[0].end)
            rows.append((key, role, end.year, end, cell.value))
    return pd.DataFrame(rows, columns=["LineItem", "Period", "FY", "end", "Value"])


def _sum_keys() -> set:
    from .mapping import SUM_KEYS
    return SUM_KEYS


RATE_TAGS = {"lt": ["LongTermDebtWeightedAverageInterestRate", "LongtermDebtWeightedAverageInterestRate",
                    "DebtWeightedAverageInterestRate"],
             "st": ["ShortTermDebtWeightedAverageInterestRate", "ShortTermDebtWeightedAverageInterestRate1",
                    "CommercialPaperWeightedAverageInterestRate"]}


def _debt_rates(facts: pd.DataFrame) -> dict:
    """Weighted-average interest rates the company discloses on its debt (latest 10-K)."""
    out = {}
    tenk = facts[_is_form(facts["form"], "10-K") & facts["val"].notna() & facts["end"].notna()]
    for k, tags in RATE_TAGS.items():
        for tag in tags:
            t = tenk[(tenk["tag"] == tag) & (tenk["taxonomy"] == "us-gaap")]
            if not t.empty:
                r = t.sort_values(["end", "filed"]).iloc[-1]
                if 0 < float(r["val"]) < 0.5:
                    out[k] = (float(r["val"]), pd.Timestamp(r["end"]), tag)
                    break
    return out
