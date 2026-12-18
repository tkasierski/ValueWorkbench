"""Returns on capital, historically: the quantitative side of a moat.

Moved out of the forecast on purpose: these describe what the business has earned, not
what it will. Sustained returns well above the cost of capital are evidence of a moat;
the qualitative work on the Moat tab says whether they can last.

Per period:
  3-stage DuPont on average balances (prior + current period-end / 2; LTM uses the balance
  a year before the LTM date): net margin x asset turnover x equity multiplier = ROE
  ROE on beginning equity vs cost of equity, and residual income NI - ke x beginning equity
  ROIC = NOPAT / beginning invested capital (as in the Model), vs WACC
  Owner-earnings ROIC (from Buffett Style)
"""
from __future__ import annotations

from ..edgar.statements import StatementSet


def _prior_balance(st: StatementSet, key: str, labels: list[str], i: int):
    p = st.periods[i]
    if p.kind == "LTM":
        part = (st.ltm_parts.get(key) or {}).get("BAL_PY")
        if part is not None and part.shown is not None:
            return part.shown
    return st.value(key, labels[i - 1]) if i > 0 else None


def history(st: StatementSet, model=None, roic_fy: dict | None = None) -> list[dict]:
    labels = [p.label for p in st.periods]
    ke = model.capital["ke"] if model else None
    wacc = model.capital["wacc"] if model else None
    mh = {h["label"]: h for h in (model.history if model else [])}
    out = []
    for i, lab in enumerate(labels):
        ni, rev = st.value("NetIncome", lab), st.value("Revenue", lab)
        a, e = st.value("Assets", lab), st.value("Equity", lab)
        pa, pe = _prior_balance(st, "Assets", labels, i), _prior_balance(st, "Equity", labels, i)
        avg_a = (a + pa) / 2 if a and pa else None
        avg_e = (e + pe) / 2 if e and pe and e > 0 and pe > 0 else None
        r = {"label": lab}
        r["net_margin"] = ni / rev if ni is not None and rev else None
        r["asset_turnover"] = rev / avg_a if rev and avg_a else None
        r["equity_multiplier"] = avg_a / avg_e if avg_a and avg_e else None
        parts = (r["net_margin"], r["asset_turnover"], r["equity_multiplier"])
        r["roe"] = parts[0] * parts[1] * parts[2] if all(x is not None for x in parts) else None
        r["roe_begin"] = ni / pe if ni is not None and pe and pe > 0 else None
        r["ke"] = ke
        r["ri"] = ni - ke * pe if ke is not None and ni is not None and pe and pe > 0 else None
        r["roe_spread"] = r["roe_begin"] - ke if r["roe_begin"] is not None and ke is not None else None
        r["roic"] = mh.get(lab, {}).get("roic")
        r["wacc"] = wacc
        r["roic_spread"] = r["roic"] - wacc if r["roic"] is not None and wacc is not None else None
        r["oe_roic"] = (roic_fy or {}).get(lab)
        out.append(r)
    return out
