"""Time series for the metric chart: every statement line, ratio and return metric by period.

Pure data, no Qt. The chart window (ui/metric_chart.py) picks series from `catalog(...)`,
plots them over `period_labels(...)` and shows `stats(...)` under the chart.

Series ids are stable strings so a saved selection survives reloads:
  line:<LineItem key>     statement lines (edgar.taxonomy.STATEMENTS)
  ratio:<ratio key>       analysis.ratios.compute
  ret:<history key>       analysis.returns.history (the MOAT tab's returns table)
  oe:<field>              Buffett Style owner-earnings rows

kind is the display unit, the same letters as ui.grid.fmt: % fraction, $ dollars (shown $mm),
sh share counts (shown mm), x multiple, d days, y years, n plain number (EPS).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..edgar.statements import StatementSet
from ..edgar.taxonomy import STATEMENTS

GROUPS = ["Returns", "Ratios", "Statement lines", "Owner earnings"]
WINDOWS = (3, 5, 10)
# kinds that grow (a CAGR means something); ratios and spreads do not.
CAGR_KINDS = {"$", "sh", "n"}

RETURNS = [
    ("ROIC (NOPAT / beginning IC)", "roic", "%", False),
    ("WACC (Model)", "wacc", "%", False),
    ("ROIC - WACC", "roic_spread", "%", True),
    ("ROE on beginning equity", "roe_begin", "%", False),
    ("ROE = margin x turnover x multiplier", "roe", "%", False),
    ("Cost of equity (Model)", "ke", "%", False),
    ("ROE - cost of equity", "roe_spread", "%", True),
    ("Residual income ($mm)", "ri", "$", True),
    ("ROIC on owner earnings (Buffett Style)", "oe_roic", "%", False),
    ("Net margin (NI / revenue)", "net_margin", "%", False),
    ("Asset turnover (rev / avg assets)", "asset_turnover", "x", False),
    ("Equity multiplier (avg assets / avg equity)", "equity_multiplier", "x", False),
]
OWNER = [
    ("Owner earnings", "owner_earnings", "$"),
    ("Owner earnings growth", "oe_growth", "%"),
    ("Buffett operating cash flow", "buffett_ocf", "$"),
    ("Maintenance capex", "maint_capex", "$"),
    ("Growth capex", "growth_capex", "$"),
    ("Asset intensity", "asset_intensity", "%"),
]
SPREAD_RATIOS = {"roic_wacc", "ri_margin"}
# Short names people type or see elsewhere in the app.
ALIASES = {"roic - wacc": "ret:roic_spread", "roic wacc spread": "ret:roic_spread", "roic": "ret:roic",
           "wacc": "ret:wacc", "roe": "ret:roe_begin", "ke": "ret:ke", "cost of equity": "ret:ke",
           "roe - ke": "ret:roe_spread", "roe - cost of equity": "ret:roe_spread"}


@dataclass
class Series:
    id: str
    group: str
    label: str
    kind: str
    values: dict[str, float | None] = field(default_factory=dict)
    spread: bool = False       # draw a zero line

    @property
    def family(self) -> str:
        """Series that share a chart: percentages, $mm, and one panel per other unit."""
        return self.kind


def _clean(v):
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _line_kind(unit: str) -> str:
    return {"USD": "$", "shares": "sh"}.get(unit, "n")


def catalog(st: StatementSet | None, model=None, market_caps: dict | None = None,
            roic_fy: dict | None = None, buffett=None) -> list[Series]:
    """Every chartable series for one company, in display order (Returns, Ratios, lines, OE)."""
    if st is None:
        return []
    from . import ratios, returns
    labels = [p.label for p in st.periods]
    out: list[Series] = []

    hist = returns.history(st, model, roic_fy)
    for label, key, kind, spread in RETURNS:
        out.append(Series(f"ret:{key}", "Returns", label, kind,
                          {h["label"]: _clean(h.get(key)) for h in hist}, spread))

    cap = getattr(model, "capital", None) or {}
    data = ratios.compute(st, market_caps or {}, cap.get("ke"), cap.get("wacc"))
    seen = set()
    for g, label, key, kind in ratios.RATIOS:
        if key in seen:
            continue
        seen.add(key)
        out.append(Series(f"ratio:{key}", "Ratios", label, kind,
                          {lab: _clean(data.get(lab, {}).get(key)) for lab in labels}, key in SPREAD_RATIOS))

    for stmt, roots in STATEMENTS.items():
        for root in roots:
            for item in root.walk():
                vals = {lab: _clean(st.value(item.key, lab)) for lab in labels}
                kind = _line_kind(item.unit)
                spread = item.key in ("NetIncome", "FCF", "WCCashEffect", "EBIT", "PretaxIncome")
                out.append(Series(f"line:{item.key}", "Statement lines", f"{item.label}", kind, vals, spread))

    if buffett is not None and getattr(buffett, "rows", None):
        for label, attr, kind in OWNER:
            vals = {r.period: _clean(getattr(r, attr, None)) for r in buffett.rows}
            out.append(Series(f"oe:{attr}", "Owner earnings", label, kind, vals))
    return out


def has_data(s: Series) -> bool:
    return any(v is not None for v in s.values.values())


def period_labels(st: StatementSet | None, include_ltm: bool = False) -> list[str]:
    if st is None:
        return []
    return [p.label for p in st.periods if p.kind == "FY" or (include_ltm and p.kind == "LTM")]


def _norm(text: str) -> str:
    t = (text or "").replace("−", "-").replace("–", "-").replace("—", "-").lower().strip()
    return " ".join(t.split())


def find(series: list[Series], text: str) -> Series | None:
    """The series whose label matches a table row's text (case/space/dash-insensitive).
    Exact label first, then an alias, then a label that starts with the row text."""
    want = _norm(text)
    if not want:
        return None
    by_id = {s.id: s for s in series}
    for s in series:
        if _norm(s.label) == want:
            return s
    if want in ALIASES and ALIASES[want] in by_id:
        return by_id[ALIASES[want]]
    stripped = want.split(" (")[0]
    for s in series:
        if _norm(s.label).split(" (")[0] == stripped:
            return s
    return None


def _fy(values: dict, labels: list[str]) -> list[tuple[str, float | None]]:
    return [(lab, values.get(lab)) for lab in labels if str(lab).startswith("FY")]


def stats(s: Series, labels: list[str], windows=WINDOWS) -> dict:
    """{'avg3','avg5','avg10','cagr3','cagr5','cagr10'} over the last N fiscal years in `labels`
    (LTM ignored). Averages need every one of the N years; a CAGR needs both ends positive and
    only for growing quantities (dollars, shares, per-share), else None."""
    fy = _fy(s.values, labels)
    out = {}
    for n in windows:
        last = [v for _, v in fy[-n:]]
        ok = len(last) == n and all(v is not None for v in last)
        out[f"avg{n}"] = sum(last) / n if ok else None
        c = None
        if s.kind in CAGR_KINDS and len(fy) > n:
            end, start = fy[-1][1], fy[-1 - n][1]
            if end is not None and start is not None and end > 0 and start > 0:
                c = (end / start) ** (1 / n) - 1
        out[f"cagr{n}"] = c
    return out


def fmt(v, kind: str) -> str:
    if v is None:
        return ""
    if kind == "%":
        return f"{v * 100:,.1f}%"
    if kind in ("$", "sh"):
        m = v / 1e6
        return f"({abs(m):,.1f})" if m < 0 else f"{m:,.1f}"
    if kind == "x":
        return f"{v:,.2f}x"
    if kind in ("d",):
        return f"{v:,.0f}"
    if kind == "y":
        return f"{v:,.1f}"
    return f"{v:,.2f}"


UNIT_NAME = {"%": "%", "$": "$mm", "sh": "mm shares", "x": "x", "d": "days", "y": "years", "n": "per share / number"}


def table_rows(series: list[Series], labels: list[str]) -> tuple[list[str], list[list[str]]]:
    """Header + one row per series: label, unit, each period, then 3/5/10Y avg and CAGR."""
    head = ["Series", "Unit"] + labels + [f"{n}Y avg" for n in WINDOWS] + [f"{n}Y CAGR" for n in WINDOWS]
    rows = []
    for s in series:
        st = stats(s, labels)
        rows.append([s.label, UNIT_NAME.get(s.kind, s.kind)] + [fmt(s.values.get(lab), s.kind) for lab in labels]
                    + [fmt(st[f"avg{n}"], s.kind) for n in WINDOWS]
                    + [fmt(st[f"cagr{n}"], "%") for n in WINDOWS])
    return head, rows


def to_tsv(series: list[Series], labels: list[str]) -> str:
    head, rows = table_rows(series, labels)
    return "\n".join("\t".join(r) for r in [head] + rows)
