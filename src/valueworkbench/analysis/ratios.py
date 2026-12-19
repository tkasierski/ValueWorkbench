"""RATIOS tab: common-size statements, growth, and the ratio set from your Guideline_Pull workbook.

Common size
  Vertical: income statement and cash flow lines / revenue; balance sheet lines / total assets.
  Horizontal: each line's change vs the prior period (YoY). LTM is compared with the
  fiscal year a year earlier only for duration lines (LTM vs last FY overlaps, so blank).
  CAGRs over 3, 5 and 10 fiscal years for every line (blank from a negative or zero base).

Ratios (per period). Where the workbook's formula was off, the standard one is used:
  Tax burden = NI / pre-tax income (workbook: NI / (EBIT + interest)).
  Interest burden = pre-tax income / EBIT (workbook: (EBIT + interest) / EBIT, which is above 1).
  Residual income margin = (NI - ke x beginning equity) / revenue (workbook: NI x ke / revenue).
  ROIC = NOPAT / beginning invested capital (workbook used FCFF over capital).
  Pre-tax income falls back to EBIT - interest expense when the pre-tax line isn't filed.
  Average asset life = gross PP&E / D&A (workbook: total assets / D&A).
  Defensive interval = (cash + short-term investments + receivables) / daily cash operating
  expenses, where cash opex = revenue - EBIT - D&A.
Valuation ratios use the as-traded price at each period end (current price for LTM).
"""
from __future__ import annotations

import math

from ..edgar.statements import StatementSet
from ..edgar.taxonomy import BALANCE_SHEET, CASH_FLOW, DERIVED, INCOME_STATEMENT, INSTANT
from .fundamentals import cagr

STATEMENT_ROOTS = {"Income statement": INCOME_STATEMENT, "Balance sheet": BALANCE_SHEET,
                   "Cash flow": CASH_FLOW}
VIEWS = ["$mm", "Common size", "YoY growth"]
NO_COMMON = {"DilutedEPS", "DilutedShares", "SharesOutstanding"}


def _walk(roots, depth=0):
    for r in roots:
        yield r, depth
        yield from _walk(r.children, depth + 1)


def statement_view(st: StatementSet, statement: str, view: str) -> dict:
    """{'columns': [period labels], 'rows': [{key,label,depth,unit,values:[...], cagr3, cagr5, cagr10}],
    'base': 'Revenue' or 'Total assets' or None}. Values are raw $, fractions, or None."""
    roots = STATEMENT_ROOTS[statement]
    if statement == "Cash flow":
        roots = roots + [d for d in DERIVED if d.key in ("FCF", "TotalCapex")]
    if statement == "Balance sheet":
        roots = roots + [d for d in DERIVED if d.key == "TotalDebt"]
    labels = [p.label for p in st.periods]
    fys = st.fy_labels()
    base_key = "Assets" if statement == "Balance sheet" else "Revenue"
    rows = []
    for item, depth in _walk(roots):
        raw = [st.value(item.key, lab) for lab in labels]
        if all(v is None for v in raw):
            continue
        if view == "Common size":
            if item.key in NO_COMMON:
                vals = [None] * len(raw)
            else:
                vals = [v / b if v is not None and b else None
                        for v, b in zip(raw, (st.value(base_key, lab) for lab in labels))]
        elif view == "YoY growth":
            vals = []
            for i, (p, v) in enumerate(zip(st.periods, raw)):
                if p.kind == "LTM":
                    prev = None
                    if item.kind == INSTANT:
                        part = (st.ltm_parts.get(item.key) or {}).get("BAL_PY")
                        prev = part.shown if part is not None else None
                    else:
                        fy = (st.ltm_parts.get(item.key) or {})
                        if all(k in fy and fy[k].shown is not None for k in ("FY", "YTD", "YTD_PY")):
                            # LTM a year ago isn't stored; compare YTD with prior YTD instead.
                            v, prev = fy["YTD"].shown, fy["YTD_PY"].shown
                else:
                    prior = st.prior_fy(p.label)
                    prev = st.value(item.key, prior) if prior else None
                vals.append(v / prev - 1 if v is not None and prev not in (None, 0) and prev > 0 else None)
        else:
            vals = raw
        last = st.value(item.key, fys[-1]) if fys else None
        back = lambda n: st.value(item.key, fys[-1 - n]) if len(fys) > n else None
        rows.append({"key": item.key, "label": item.label, "depth": depth, "unit": item.unit, "values": vals,
                     "cagr3": cagr(last, back(3), 3), "cagr5": cagr(last, back(5), 5),
                     "cagr10": cagr(last, back(10), 10)})
    return {"columns": labels, "rows": rows,
            "base": None if view != "Common size" else ("Total assets" if base_key == "Assets" else "Revenue")}


# ---------------- ratios ----------------

# (group, label, key, kind) kind: % fraction, x multiple, d days, y years, n plain number
RATIOS = [
    ("Valuation", "P/E", "pe", "x"),
    ("Valuation", "EV / revenue", "ev_rev", "x"),
    ("Valuation", "EV / EBIT", "ev_ebit", "x"),
    ("Valuation", "EV / EBITDA", "ev_ebitda", "x"),
    ("Valuation", "EV / FCFF", "ev_fcff", "x"),
    ("Valuation", "P / book", "pb", "x"),
    ("Valuation", "P / FCF", "pfcf", "x"),
    ("Valuation", "Implied forward P/E (sustainable growth)", "fwd_pe", "x"),
    ("Valuation", "PEG (P/E / sustainable growth)", "peg", "n"),
    ("Valuation", "ROIC (%) / P/E", "roic_pe", "n"),
    ("Profitability", "Gross margin", "gross_margin", "%"),
    ("Profitability", "EBIT margin", "ebit_margin", "%"),
    ("Profitability", "EBITDA margin", "ebitda_margin", "%"),
    ("Profitability", "Net margin", "net_margin", "%"),
    ("Profitability", "Residual income margin", "ri_margin", "%"),
    ("Earnings quality", "CFO / net income", "cfo_ni", "x"),
    ("Earnings quality", "Accruals / avg. assets", "accruals", "%"),
    ("Earnings quality", "FCF / net income", "fcf_ni", "x"),
    ("Efficiency", "Days sales outstanding", "dso", "d"),
    ("Efficiency", "Days inventory on hand", "dio", "d"),
    ("Efficiency", "Days payables outstanding", "dpo", "d"),
    ("Efficiency", "Cash conversion cycle", "ccc", "d"),
    ("Efficiency", "Receivables turnover", "ar_turn", "x"),
    ("Efficiency", "Inventory turnover", "inv_turn", "x"),
    ("Efficiency", "Payables turnover", "ap_turn", "x"),
    ("Efficiency", "Working capital % revenue", "wc_rev", "%"),
    ("Efficiency", "Capex % revenue", "capex_rev", "%"),
    ("Efficiency", "D&A % revenue", "da_rev", "%"),
    ("Efficiency", "Capex / D&A", "capex_da", "x"),
    ("Efficiency", "Average asset life (gross PP&E / D&A)", "asset_life", "y"),
    ("Liquidity & solvency", "Current ratio", "current", "x"),
    ("Liquidity & solvency", "Quick ratio", "quick", "x"),
    ("Liquidity & solvency", "Debt / equity", "de", "x"),
    ("Liquidity & solvency", "Net debt / EBITDA", "nd_ebitda", "x"),
    ("Liquidity & solvency", "Interest coverage (EBIT / interest)", "coverage", "x"),
    ("Liquidity & solvency", "Defensive interval", "defensive", "d"),
    ("5-stage DuPont", "Tax burden (NI / EBT)", "tax_burden", "x"),
    ("5-stage DuPont", "Interest burden (EBT / EBIT)", "int_burden", "x"),
    ("5-stage DuPont", "EBIT margin", "ebit_margin", "%"),
    ("5-stage DuPont", "Asset turnover (rev / avg. assets)", "asset_turn", "x"),
    ("5-stage DuPont", "Equity multiplier (avg. assets / avg. equity)", "eq_mult", "x"),
    ("5-stage DuPont", "ROE (product)", "roe", "%"),
    ("Returns & payout", "ROA (NI / avg. assets)", "roa", "%"),
    ("Returns & payout", "ROIC (NOPAT / beginning IC)", "roic", "%"),
    ("Returns & payout", "ROIC - WACC", "roic_wacc", "%"),
    ("Returns & payout", "Dividend payout (dividends / NI)", "payout", "%"),
    ("Returns & payout", "Total payout (dividends + buybacks) / NI", "total_payout", "%"),
    ("Returns & payout", "Sustainable growth (ROE x retention)", "sgr", "%"),
]


def _d(a, b):
    if a is None or b is None or b == 0:
        return None
    r = a / b
    return None if math.isnan(r) or math.isinf(r) else r


def _avg(st, key, labels, i):
    from .returns import _prior_balance
    cur, prev = st.value(key, labels[i]), _prior_balance(st, key, labels, i)
    if cur is None:
        return None
    return (cur + prev) / 2 if prev is not None else cur


def _tax_rate(pre, tax):
    rate = tax / pre if pre and tax is not None and pre > 0 else 0.21
    return min(max(rate, 0.0), 0.5)


def compute(st: StatementSet, market_caps: dict | None = None, ke: float | None = None,
            wacc: float | None = None) -> dict:
    """{period label: {ratio key: value}}."""
    from .returns import _prior_balance
    labels = [p.label for p in st.periods]
    caps = market_caps or {}
    out = {}
    for i, lab in enumerate(labels):
        v = lambda k: st.value(k, lab)
        rev, cogs, gp = v("Revenue"), v("CostOfRevenue"), v("GrossProfit")
        if gp is None and rev is not None and cogs is not None:
            gp = rev - cogs
        if cogs is None and rev is not None and gp is not None:
            cogs = rev - gp
        ni, ebit, da, intx = v("NetIncome"), v("EBIT"), v("DA"), v("InterestExpense")
        intx = abs(intx) if intx is not None else None
        pre = v("PretaxIncome")
        if pre is None and ebit is not None:
            pre = ebit - (intx or 0)
        ebitda = ebit + da if ebit is not None and da is not None else None
        cfo, capex = v("CFO"), v("Capex")
        fcf = cfo - capex if cfo is not None and capex is not None else None
        rate = _tax_rate(pre, v("IncomeTax"))
        fcff = fcf + (intx or 0) * (1 - rate) if fcf is not None else None
        cash = (v("Cash") or 0) + (v("STInvestments") or 0)
        debt = v("TotalDebt")
        eq = v("Equity")
        ar, inv, ap = _avg(st, "Receivables", labels, i), _avg(st, "Inventory", labels, i), \
            _avg(st, "AccountsPayable", labels, i)
        avg_a = _avg(st, "Assets", labels, i)
        avg_e = _avg(st, "Equity", labels, i)
        ca, cl = v("CurrentAssets"), v("CurrentLiabilities")
        r = {}
        r["gross_margin"] = _d(gp, rev)
        r["ebit_margin"] = _d(ebit, rev)
        r["ebitda_margin"] = _d(ebitda, rev)
        r["net_margin"] = _d(ni, rev)
        pe_begin = _prior_balance(st, "Equity", labels, i)
        r["ri_margin"] = _d(ni - ke * pe_begin, rev) if ke is not None and ni is not None and pe_begin else None
        r["cfo_ni"] = _d(cfo, ni) if ni and ni > 0 else None
        r["fcf_ni"] = _d(fcf, ni) if ni and ni > 0 else None
        r["accruals"] = _d(ni - cfo, avg_a) if ni is not None and cfo is not None else None
        r["ar_turn"] = _d(rev, ar)
        r["inv_turn"] = _d(cogs, inv)
        r["ap_turn"] = _d(cogs, ap)
        r["dso"] = _d(365, r["ar_turn"])
        r["dio"] = _d(365, r["inv_turn"])
        r["dpo"] = _d(365, r["ap_turn"])
        r["ccc"] = (r["dso"] or 0) + (r["dio"] or 0) - (r["dpo"] or 0) if r["dso"] is not None else None
        r["wc_rev"] = _d(ca - cl, rev) if ca is not None and cl is not None else None
        r["capex_rev"] = _d(capex, rev)
        r["da_rev"] = _d(da, rev)
        r["capex_da"] = _d(capex, da)
        r["asset_life"] = _d(v("GrossPPE"), da)
        r["current"] = _d(ca, cl)
        quick = cash + (v("Receivables") or 0) if v("Cash") is not None else None
        r["quick"] = _d(quick, cl)
        r["de"] = _d(debt, eq) if eq and eq > 0 else None
        r["nd_ebitda"] = _d((debt or 0) - cash, ebitda) if ebitda and ebitda > 0 else None
        r["coverage"] = _d(ebit, intx) if intx else None
        opex_cash = rev - ebit - (da or 0) if rev is not None and ebit is not None else None
        r["defensive"] = _d(cash + (v("Receivables") or 0), opex_cash / 365) if opex_cash and opex_cash > 0 else None
        r["tax_burden"] = _d(ni, pre) if pre and pre > 0 else None
        r["int_burden"] = _d(pre, ebit) if ebit and ebit > 0 else None
        r["asset_turn"] = _d(rev, avg_a)
        r["eq_mult"] = _d(avg_a, avg_e) if avg_e and avg_e > 0 else None
        parts = [r["tax_burden"], r["int_burden"], r["ebit_margin"], r["asset_turn"], r["eq_mult"]]
        r["roe"] = math.prod(parts) if all(p is not None for p in parts) else None
        r["roa"] = _d(ni, avg_a)
        e0 = _prior_balance(st, "Equity", labels, i)
        ic0 = None
        if e0 is not None:
            ic0 = e0 + sum(sg * (_prior_balance(st, k, labels, i) or 0)
                           for sg, k in ((1, "TotalDebt"), (-1, "Cash"), (-1, "STInvestments")))
        nopat = ebit * (1 - rate) if ebit is not None else None
        r["roic"] = _d(nopat, ic0) if ic0 and ic0 > 0 else None
        r["roic_wacc"] = r["roic"] - wacc if r["roic"] is not None and wacc is not None else None
        div, bb = v("Dividends"), v("Buybacks")
        r["payout"] = _d(div or 0, ni) if ni and ni > 0 and div is not None else None
        r["total_payout"] = _d((div or 0) + (bb or 0), ni) if ni and ni > 0 and (div is not None or bb is not None) else None
        roe_simple = r["roe"] if r["roe"] is not None else _d(ni, avg_e)
        r["sgr"] = roe_simple * (1 - r["payout"]) if roe_simple is not None and r["payout"] is not None else None
        mcap = caps.get(lab)
        ev = mcap + (debt or 0) - cash if mcap is not None else None
        r["pe"] = _d(mcap, ni) if mcap and ni and ni > 0 else None
        r["ev_rev"] = _d(ev, rev)
        r["ev_ebit"] = _d(ev, ebit) if ebit and ebit > 0 else None
        r["ev_ebitda"] = _d(ev, ebitda) if ebitda and ebitda > 0 else None
        r["ev_fcff"] = _d(ev, fcff) if fcff and fcff > 0 else None
        eq, fcf = v("Equity"), v("FCF")
        r["pb"] = _d(mcap, eq) if mcap and eq and eq > 0 else None
        r["pfcf"] = _d(mcap, fcf) if mcap and fcf and fcf > 0 else None
        g = r["sgr"]
        r["fwd_pe"] = r["pe"] / (1 + g) if r["pe"] is not None and g is not None and g > -1 else None
        r["peg"] = r["pe"] / (g * 100) if r["pe"] is not None and g and g > 0 else None
        r["roic_pe"] = r["roic"] / r["pe"] * 100 if r["roic"] is not None and r["pe"] else None
        out[lab] = r
    return out


AVG_WINDOWS = (3, 5, 10)


def averages(data: dict, key: str, windows=AVG_WINDOWS) -> dict[int, float | None]:
    """Simple average of a ratio over the last N fiscal years (LTM excluded). Blank unless all N years exist."""
    fy = [lab for lab in data if str(lab).startswith("FY")]
    out = {}
    for n in windows:
        vals = [data[lab].get(key) for lab in fy[-n:]]
        ok = len(vals) == n and all(v is not None for v in vals)
        out[n] = sum(vals) / n if ok else None
    return out
