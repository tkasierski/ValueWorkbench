"""Altman Z-score and Beneish M-score, per fiscal year, with plain-English readouts.

Both are screens, not verdicts: they tell you where to look harder.

Altman Z (bankruptcy risk). Which version depends on the business (SEC SIC code):
  Manufacturers (SIC 2000-3999), original 1968 model:
    Z = 1.2 X1 + 1.4 X2 + 3.3 X3 + 0.6 X4 + 1.0 X5
    X1 = working capital / total assets       X2 = retained earnings / total assets
    X3 = EBIT / total assets                  X4 = market value of equity / total liabilities
    X5 = sales / total assets
    Zones: above 2.99 safe, 1.81-2.99 grey, below 1.81 distress.
  Other non-financial companies, Z'' (1995, no sales term, book equity):
    Z'' = 6.56 X1 + 3.26 X2 + 6.72 X3 + 1.05 X4'   with X4' = book equity / total liabilities
    Zones: above 2.6 safe, 1.1-2.6 grey, below 1.1 distress.
  Banks, insurers and other financials (SIC 6000-6999): not meaningful, not shown.

Beneish M (earnings manipulation), 8-variable model, year t vs t-1:
    M = -4.84 + 0.920 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI
        - 0.172 SGAI + 4.679 TATA - 0.327 LVGI
  Above -1.78 = the profile of companies later caught manipulating (Beneish 1999).
  Some use -2.22 as a stricter cutoff; both are shown.
  Variables use current assets + net PP&E for "hard" assets (long-term securities aren't
  mapped), total debt for leverage, and net income for TATA.
"""
from __future__ import annotations

from ..edgar.statements import StatementSet

FINANCIAL = "financial"
MANUFACTURER = "manufacturer"
OTHER = "other"

ALTMAN_DOC = {
    "x1": "Working capital / total assets: short-term liquidity cushion.",
    "x2": "Retained earnings / total assets: how much of the asset base was funded by past profits.",
    "x3": "EBIT / total assets: operating earning power of the assets.",
    "x4": "Equity / total liabilities: how far assets can fall before liabilities exceed them.",
    "x5": "Sales / total assets: asset turnover.",
}

BENEISH_DOC = {
    "DSRI": ("Days' sales in receivables index", "Above 1: receivables grew faster than sales (possible revenue "
             "pulled forward or looser credit)."),
    "GMI": ("Gross margin index", "Above 1: gross margin shrank, which raises the pressure to flatter results."),
    "AQI": ("Asset quality index", "Above 1: more costs parked in soft assets (intangibles, other) instead of expensed."),
    "SGI": ("Sales growth index", "Fast growth isn't manipulation, but it raises the pressure to keep it up."),
    "DEPI": ("Depreciation index", "Above 1: depreciation slowed relative to PP&E (longer lives assumed?)."),
    "SGAI": ("SG&A index", "Above 1: SG&A grew faster than sales (efficiency slipping)."),
    "TATA": ("Total accruals / total assets", "Positive and large: earnings not backed by cash."),
    "LVGI": ("Leverage index", "Above 1: leverage rose (debt covenants create incentives)."),
}
BENEISH_W = {"DSRI": 0.920, "GMI": 0.528, "AQI": 0.404, "SGI": 0.892, "DEPI": 0.115, "SGAI": -0.172,
             "TATA": 4.679, "LVGI": -0.327}
BENEISH_CONST = -4.84
BENEISH_CUT, BENEISH_STRICT = -1.78, -2.22


def model_for(sic) -> str:
    try:
        code = int(sic)
    except (TypeError, ValueError):
        return OTHER
    if 6000 <= code <= 6999:
        return FINANCIAL
    if 2000 <= code <= 3999:
        return MANUFACTURER
    return OTHER


def _fy(st: StatementSet) -> list[str]:
    return [p.label for p in st.periods if p.kind == "FY"]


def _v(st, key, lab):
    return st.value(key, lab)


def _liabilities(st, lab):
    tl = _v(st, "Liabilities", lab)
    if tl is None:
        a, e = _v(st, "Assets", lab), _v(st, "Equity", lab)
        if a is not None and e is not None:
            tl = a - e
    return tl


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def altman(st: StatementSet, sic=None, market_caps: dict | None = None) -> list[dict]:
    """One row per FY (plus LTM if present). market_caps: {period label: market value of equity}."""
    kind = model_for(sic)
    out = []
    if kind == FINANCIAL:
        return out
    for p in st.periods:
        lab = p.label
        ta = _v(st, "Assets", lab)
        if not ta:
            continue
        ca, cl = _v(st, "CurrentAssets", lab), _v(st, "CurrentLiabilities", lab)
        re, ebit, sales = _v(st, "RetainedEarnings", lab), _v(st, "EBIT", lab), _v(st, "Revenue", lab)
        tl = _liabilities(st, lab)
        x1 = _div(ca - cl, ta) if ca is not None and cl is not None else None
        x2, x3, x5 = _div(re, ta), _div(ebit, ta), _div(sales, ta)
        r = {"label": lab, "model": kind, "x1": x1, "x2": x2, "x3": x3, "x5": x5, "missing": []}
        if kind == MANUFACTURER:
            mve = (market_caps or {}).get(lab)
            r["x4"] = _div(mve, tl)
            terms = [(1.2, x1, "x1"), (1.4, x2, "x2"), (3.3, x3, "x3"), (0.6, r["x4"], "x4"), (1.0, x5, "x5")]
        else:
            r["x4"] = _div(_v(st, "Equity", lab), tl)
            terms = [(6.56, x1, "x1"), (3.26, x2, "x2"), (6.72, x3, "x3"), (1.05, r["x4"], "x4")]
        r["missing"] = [n for _, x, n in terms if x is None]
        r["z"] = sum(w * x for w, x, _ in terms) if not r["missing"] else None
        r["zone"] = zone(r["z"], kind)
        out.append(r)
    return out


def zone(z, kind) -> str | None:
    if z is None:
        return None
    safe, distress = (2.99, 1.81) if kind == MANUFACTURER else (2.6, 1.1)
    return "safe" if z > safe else ("distress" if z < distress else "grey")


def altman_text(row: dict | None, sic_desc: str = "") -> str:
    if row is None:
        return ("Altman Z isn't meaningful for banks, insurers and other financials (their balance sheets are "
                "mostly financial assets and liabilities), so it isn't shown.")
    which = ("Original Z (manufacturer)" if row["model"] == MANUFACTURER
             else "Z'' for non-manufacturers (uses book equity, no sales term)")
    if row["z"] is None:
        return f"{which}: can't compute; missing {', '.join(row['missing'])}."
    words = {
        "safe": "comfortably in the safe zone. Bankruptcy risk from the balance sheet looks low.",
        "grey": "in the grey zone. Not alarming on its own; check debt maturities, coverage and cash flow.",
        "distress": "in the distress zone. Companies with scores like this have failed at elevated rates; "
                    "a moat claim needs to explain why this one won't.",
    }[row["zone"]]
    note = ""
    if row["model"] != MANUFACTURER and row.get("x2") is not None and row["x2"] < 0:
        note = " Retained earnings are negative, often from big buybacks or past write-offs; read X2 with that in mind."
    elif row.get("x2") is not None and row["x2"] < 0:
        note = " Retained earnings are negative; if that's from buybacks rather than losses, the score understates strength."
    return f"{which} {row['z']:.2f}: {words}{note}"


def beneish(st: StatementSet) -> list[dict]:
    fys = st.fy_labels()
    out = []
    for i in range(1, len(fys)):
        t, p = fys[i], fys[i - 1]
        g = lambda k, lab: _v(st, k, lab)

        def gm(lab):
            rev = g("Revenue", lab)
            gp = g("GrossProfit", lab)
            if gp is None and rev is not None and g("CostOfRevenue", lab) is not None:
                gp = rev - g("CostOfRevenue", lab)
            return _div(gp, rev)

        def soft(lab):
            ta, ca, ppe = g("Assets", lab), g("CurrentAssets", lab), g("NetPPE", lab)
            if None in (ta, ca, ppe) or not ta:
                return None
            return 1 - (ca + ppe) / ta

        def deprate(lab):
            d, ppe = g("DA", lab), g("NetPPE", lab)
            return _div(d, d + ppe) if d is not None and ppe is not None else None

        def lev(lab):
            cl, ltd, ta = g("CurrentLiabilities", lab), g("LTDebt", lab), g("Assets", lab)
            if cl is None or not ta:
                return None
            return (cl + (ltd or 0)) / ta

        rev_t, rev_p = g("Revenue", t), g("Revenue", p)
        c = {}
        c["DSRI"] = _div(_div(g("Receivables", t), rev_t), _div(g("Receivables", p), rev_p))
        c["GMI"] = _div(gm(p), gm(t))
        c["AQI"] = _div(soft(t), soft(p))
        c["SGI"] = _div(rev_t, rev_p)
        c["DEPI"] = _div(deprate(p), deprate(t))
        c["SGAI"] = _div(_div(g("SGA", t), rev_t), _div(g("SGA", p), rev_p))
        ni, cfo, ta = g("NetIncome", t), g("CFO", t), g("Assets", t)
        c["TATA"] = _div(ni - cfo, ta) if ni is not None and cfo is not None else None
        c["LVGI"] = _div(lev(t), lev(p))
        missing = [k for k, v in c.items() if v is None]
        # Missing inputs default to the neutral value (1, or 0 for TATA) so one unmapped line
        # doesn't blank the score; they are listed so you know which are assumed.
        used = {k: (v if v is not None else (0.0 if k == "TATA" else 1.0)) for k, v in c.items()}
        core_missing = [k for k in ("DSRI", "SGI", "TATA") if c[k] is None]
        m = None if core_missing else BENEISH_CONST + sum(BENEISH_W[k] * used[k] for k in used)
        out.append({"label": t, "components": c, "missing": missing, "m": m,
                    "flag": None if m is None else ("likely" if m > BENEISH_CUT else
                                                    ("watch" if m > BENEISH_STRICT else "unlikely"))})
    return out


def beneish_text(row: dict | None, sic=None) -> str:
    if model_for(sic) == FINANCIAL:
        return ("Beneish M was built on non-financial companies; for banks and insurers the inputs (receivables, "
                "gross margin, PP&E) don't mean the same thing, so it isn't shown.")
    if row is None:
        return "Beneish M needs two fiscal years of statements."
    if row["m"] is None:
        return "Beneish M: can't compute; receivables, revenue or cash flow is missing."
    words = {
        "likely": f"above {BENEISH_CUT}: this looks like the profile of past manipulators. Not proof; find which "
                  "components drive it and read those notes in the 10-K.",
        "watch": f"between {BENEISH_STRICT} and {BENEISH_CUT}: clean by the usual cutoff but not by the stricter one. "
                 "Worth a look at the biggest components.",
        "unlikely": f"below {BENEISH_STRICT}: nothing in the accounts resembles the manipulator profile.",
    }[row["flag"]]
    drivers = sorted(((BENEISH_W[k] * (v - (0 if k == "TATA" else 1)), k) for k, v in row["components"].items()
                      if v is not None), reverse=True)
    top = [k for score, k in drivers[:2] if score > 0.05]
    extra = f" Biggest push up: {', '.join(BENEISH_DOC[k][0] for k in top)}." if top else ""
    assumed = f" Assumed neutral (not mapped): {', '.join(row['missing'])}." if row["missing"] else ""
    return f"M-score {row['m']:.2f}, {words}{extra}{assumed}"


def market_caps(st: StatementSet, md) -> dict:
    """Market value of equity per period: as-traded price at the period end x shares then.
    LTM uses the current price. Needs the Overview's market data; empty without it."""
    from datetime import date
    from ..market import price_at
    out = {}
    if md is None:
        return out
    latest = None
    for p in reversed(st.periods):
        latest = st.value("SharesOutstanding", p.label) or st.value("DilutedShares", p.label)
        if latest:
            break
    for p in st.periods:
        sh = st.value("SharesOutstanding", p.label) or st.value("DilutedShares", p.label)
        if not sh:
            continue
        px = md.price if p.kind == "LTM" and md.price else price_at(md, p.end.date(), sh, latest)
        if px:
            out[p.label] = px * sh
    return out
