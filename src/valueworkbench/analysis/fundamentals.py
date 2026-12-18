"""Headline fundamentals for the Overview: levels, growth, and owner-earnings ROIC.

Growth uses fiscal years (latest FY vs 1, 3 and 5 years earlier) so the periods match;
LTM is shown as the level. A CAGR from a negative or zero base is not meaningful and is
left blank.

Owner-earnings ROIC = (owner earnings + after-tax interest) / invested capital, where
invested capital = equity + total debt - cash - short-term investments (latest balance
sheet). Adding back after-tax interest makes it the return on all capital, so a levered
company isn't flattered. Owner earnings come from the Buffett Style tab, using your
assumptions there.
"""
from __future__ import annotations

from ..edgar.statements import StatementSet

LINES = [("Revenue", "Revenue"), ("Net income", "NetIncome"), ("Diluted EPS", "DilutedEPS"),
         ("Free cash flow", "FCF"), ("FCF / share", None)]


def _fy_labels(st: StatementSet) -> list[str]:
    return [p.label for p in st.periods if p.kind == "FY"]


def _ltm_label(st: StatementSet) -> str | None:
    return next((p.label for p in st.periods if p.kind == "LTM"), None)


def _val(st: StatementSet, key: str | None, period: str | None):
    if period is None:
        return None
    if key is None:  # FCF per diluted share
        f, sh = st.value("FCF", period), st.value("DilutedShares", period)
        return f / sh if f is not None and sh else None
    return st.value(key, period)


def cagr(end, start, years: int):
    if end is None or start is None or start <= 0 or end <= 0 or years <= 0:
        return None
    return (end / start) ** (1 / years) - 1


def growth_table(st: StatementSet) -> list[dict]:
    fys = _fy_labels(st)
    ltm = _ltm_label(st) or (fys[-1] if fys else None)
    rows = []
    for label, key in LINES:
        last = _val(st, key, fys[-1]) if fys else None
        back = lambda n: _val(st, key, fys[-1 - n]) if len(fys) > n else None
        prev = back(1)
        yoy = (last / prev - 1) if last is not None and prev not in (None, 0) and prev > 0 else None
        rows.append({
            "label": label, "per_share": key in ("DilutedEPS", None),
            "ltm": _val(st, key, ltm), "fy": last,
            "yoy": yoy, "cagr3": cagr(last, back(3), 3), "cagr5": cagr(last, back(5), 5),
        })
    return rows


def invested_capital(st: StatementSet, period: str):
    eq = st.value("Equity", period)
    if eq is None:
        return None
    return eq + (st.value("TotalDebt", period) or 0) - (st.value("Cash", period) or 0) \
        - (st.value("STInvestments", period) or 0)


def after_tax_interest(st: StatementSet, period: str):
    i = st.value("InterestExpense", period)
    if not i:
        return 0.0
    pre, tax = st.value("PretaxIncome", period), st.value("IncomeTax", period)
    rate = tax / pre if pre and tax is not None and pre > 0 else 0.21
    rate = min(max(rate, 0.0), 0.5)
    return abs(i) * (1 - rate)


def oe_roic(st: StatementSet, buffett) -> dict:
    """{'ltm', 'normalized', 'ic', 'ltm_oe', 'norm_oe'}; None where inputs are missing."""
    out = {"ltm": None, "normalized": None, "ic": None, "ltm_oe": None, "norm_oe": None,
           "oe_fy": {}, "roic_fy": {}}
    ltm = _ltm_label(st) or (st.periods[-1].label if st.periods else None)
    if buffett is None or ltm is None:
        return out
    ic = invested_capital(st, ltm)
    row = next((r for r in buffett.rows if r.period == ltm), None)
    out["ic"], out["norm_oe"] = ic, buffett.normalized_oe
    out["ltm_oe"] = row.owner_earnings if row else None
    for r in buffett.rows:
        if r.period == ltm or r.owner_earnings is None:
            continue
        out["oe_fy"][r.period] = r.owner_earnings
        fic = invested_capital(st, r.period)
        if fic and fic > 0:
            out["roic_fy"][r.period] = (r.owner_earnings + after_tax_interest(st, r.period)) / fic
    if ic and ic > 0:
        ati = after_tax_interest(st, ltm)
        if out["ltm_oe"] is not None:
            out["ltm"] = (out["ltm_oe"] + ati) / ic
        if out["norm_oe"] is not None:
            out["normalized"] = (out["norm_oe"] + ati) / ic
    return out
