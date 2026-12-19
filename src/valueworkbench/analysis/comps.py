"""COMPS tab: guideline public companies and comparable transactions.

Guideline public companies
  Each company you research has its own peer list (saved with that company). Each peer's
  numbers come from its SEC filings (companyfacts) and Yahoo price, built the same way as
  the subject's, so the comparison is like for like. Peers aren't added to your NAMES list.
  For each multiple the table shows mean, median, high, low and the coefficient of
  variation (standard deviation / mean). A low CV means the peers agree on how the market
  prices that metric, so the multiple is a more reliable basis for value; a high CV
  (roughly above 0.5) means the median hides a wide spread.
  History: any metric by fiscal year for every peer, with each peer's own CV over time.

Comparable transactions
  Entered by you (deal databases are paid; you know which deals matter). The app only
  computes multiples, the same stats and the implied value for the subject.

Implied value per share = median multiple x subject metric; for EV multiples, minus net
debt (total debt - cash - short-term investments), divided by diluted shares.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from ..edgar.statements import StatementSet
from . import ratios
from .fundamentals import cagr

# (label, key, kind, is_multiple)
PEER_METRICS = [
    ("Market cap ($mm)", "mcap", "$", False),
    ("EV ($mm)", "ev", "$", False),
    ("EV / revenue", "ev_rev", "x", True),
    ("EV / EBITDA", "ev_ebitda", "x", True),
    ("EV / EBIT", "ev_ebit", "x", True),
    ("EV / FCFF", "ev_fcff", "x", True),
    ("P / E", "pe", "x", True),
    ("P / book", "pb", "x", True),
    ("P / FCF", "pfcf", "x", True),
    ("Dividend yield", "div_yield", "%", False),
    ("Gross margin", "gross_margin", "%", False),
    ("EBIT margin", "ebit_margin", "%", False),
    ("Net margin", "net_margin", "%", False),
    ("ROE", "roe", "%", False),
    ("ROIC", "roic", "%", False),
    ("Debt / equity", "de", "x", False),
    ("Net debt / EBITDA", "nd_ebitda", "x", False),
    ("Revenue growth (last FY)", "rev_yoy", "%", False),
    ("Revenue CAGR 3Y", "rev_cagr3", "%", False),
    ("Revenue CAGR 5Y", "rev_cagr5", "%", False),
    ("EPS CAGR 3Y", "eps_cagr3", "%", False),
    ("EPS CAGR 5Y", "eps_cagr5", "%", False),
    ("Beta (5Y monthly vs S&P)", "beta", "n", False),
]
MULTIPLE_KEYS = [m[1] for m in PEER_METRICS if m[3]]

# Metrics available by fiscal year for the History panel.
HISTORY_METRICS = [
    ("EV / revenue", "ev_rev", "x"), ("EV / EBITDA", "ev_ebitda", "x"), ("EV / EBIT", "ev_ebit", "x"),
    ("EV / FCFF", "ev_fcff", "x"), ("P / E", "pe", "x"), ("P / book", "pb", "x"), ("P / FCF", "pfcf", "x"), ("Gross margin", "gross_margin", "%"), ("EBIT margin", "ebit_margin", "%"),
    ("Net margin", "net_margin", "%"), ("ROE", "roe", "%"), ("ROIC", "roic", "%"),
    ("Revenue growth", "rev_yoy", "%"), ("EPS growth", "eps_yoy", "%"), ("Revenue ($mm)", "revenue", "$"),
    ("EBITDA margin", "ebitda_margin", "%"), ("Net debt / EBITDA", "nd_ebitda", "x"), ("Debt / equity", "de", "x"),
    ("FCF / net income", "fcf_ni", "x"), ("Capex % revenue", "capex_rev", "%"),
]
# Metrics where a lower number is the better position (used only for wording, never for a score).
LOWER_IS_BETTER = {"nd_ebitda", "de", "capex_rev"}

# What a multiple is applied to, for implied values: (subject statement key, is_ev)
IMPLIED = {
    "ev_rev": ("Revenue", True), "ev_ebitda": ("EBITDA", True), "ev_ebit": ("EBIT", True),
    "ev_fcff": ("FCFF", True), "pe": ("NetIncome", False), "pb": ("Equity", False), "pfcf": ("FCF", False),
}


def _ltm(st: StatementSet) -> str | None:
    if not st.periods:
        return None
    return next((p.label for p in st.periods if p.kind == "LTM"), st.periods[-1].label)


def _shares(st: StatementSet, lab: str):
    return st.value("DilutedShares", lab) or st.value("SharesOutstanding", lab)


def base_metrics(st: StatementSet, lab: str) -> dict:
    """The flow and balance values the multiples are applied to."""
    v = lambda k: st.value(k, lab)
    ebit, da = v("EBIT"), v("DA")
    cfo, capex = v("CFO"), v("Capex")
    fcf = cfo - capex if cfo is not None and capex is not None else None
    intx = abs(v("InterestExpense") or 0)
    pre, tax = v("PretaxIncome"), v("IncomeTax")
    rate = min(max(tax / pre, 0.0), 0.5) if pre and tax is not None and pre > 0 else 0.21
    return {"Revenue": v("Revenue"), "EBIT": ebit, "EBITDA": ebit + da if ebit is not None and da is not None else None,
            "NetIncome": v("NetIncome"), "Equity": v("Equity"), "FCF": fcf,
            "FCFF": fcf + intx * (1 - rate) if fcf is not None else None,
            "net_debt": (v("TotalDebt") or 0) - (v("Cash") or 0) - (v("STInvestments") or 0),
            "shares": _shares(st, lab)}


def peer_row(st: StatementSet, price: float | None, beta: float | None = None) -> dict:
    lab = _ltm(st)
    r = {"period": lab}
    if lab is None:
        return r
    b = base_metrics(st, lab)
    mcap = price * b["shares"] if price and b["shares"] else None
    rat = ratios.compute(st, {lab: mcap} if mcap else {})[lab]
    r.update({k: rat.get(k) for k in ("ev_rev", "ev_ebitda", "ev_ebit", "ev_fcff", "pe", "gross_margin",
                                      "ebit_margin", "net_margin", "roe", "roic", "de", "nd_ebitda")})
    r["mcap"] = mcap
    r["ev"] = mcap + b["net_debt"] if mcap is not None else None
    eq, fcf = b["Equity"], b["FCF"]
    r["pb"] = mcap / eq if mcap and eq and eq > 0 else None
    r["pfcf"] = mcap / fcf if mcap and fcf and fcf > 0 else None
    div = st.value("Dividends", lab)
    r["div_yield"] = div / mcap if mcap and div is not None else None
    fys = st.fy_labels()
    g = lambda k, n: st.value(k, fys[-1 - n]) if len(fys) > n else None
    rev, eps = g("Revenue", 0), g("DilutedEPS", 0)
    r["rev_yoy"] = rev / g("Revenue", 1) - 1 if rev and g("Revenue", 1) and g("Revenue", 1) > 0 else None
    r["rev_cagr3"], r["rev_cagr5"] = cagr(rev, g("Revenue", 3), 3), cagr(rev, g("Revenue", 5), 5)
    r["eps_cagr3"], r["eps_cagr5"] = cagr(eps, g("DilutedEPS", 3), 3), cagr(eps, g("DilutedEPS", 5), 5)
    r["beta"] = beta
    return r


def stats(values) -> dict:
    vals = [v for v in values if v is not None]
    out = {"n": len(vals), "mean": None, "median": None, "high": None, "low": None, "cv": None}
    if not vals:
        return out
    out.update(mean=statistics.fmean(vals), median=statistics.median(vals), high=max(vals), low=min(vals))
    if len(vals) > 1 and out["mean"]:
        out["cv"] = statistics.stdev(vals) / abs(out["mean"])
    return out


def cv_word(cv) -> str:
    if cv is None:
        return ""
    return "tight" if cv < 0.25 else ("moderate" if cv < 0.5 else "wide")


def implied(subject: StatementSet, multiples: dict, price: float | None = None) -> list[dict]:
    """multiples: {multiple key: value (e.g. the median)} -> implied price per share for each."""
    lab = _ltm(subject)
    if lab is None:
        return []
    b = base_metrics(subject, lab)
    out = []
    for key, mult in multiples.items():
        if key not in IMPLIED or mult is None:
            continue
        metric_key, is_ev = IMPLIED[key]
        metric = b.get(metric_key)
        if metric is None or metric <= 0 or not b["shares"]:
            out.append({"key": key, "multiple": mult, "metric": metric, "per_share": None, "upside": None})
            continue
        value = mult * metric
        equity = value - b["net_debt"] if is_ev else value
        ps = equity / b["shares"]
        out.append({"key": key, "multiple": mult, "metric": metric, "per_share": ps,
                    "upside": ps / price - 1 if price else None})
    return out


def history(st: StatementSet, md=None, years: int = 10) -> dict:
    """{fiscal-year label: {metric key: value}} for the History panel."""
    from .scores import market_caps
    caps = market_caps(st, md) if md is not None else {}
    rat = ratios.compute(st, caps)
    fys = [p.label for p in st.periods if p.kind == "FY"][-years:]
    out = {}
    for i, lab in enumerate(fys):
        r = dict(rat.get(lab, {}))
        prev = st.prior_fy(lab)
        for k, sk in (("rev_yoy", "Revenue"), ("eps_yoy", "DilutedEPS")):
            cur, pv = st.value(sk, lab), st.value(sk, prev) if prev else None
            r[k] = cur / pv - 1 if cur is not None and pv and pv > 0 else None
        r["revenue"] = st.value("Revenue", lab)
        out[lab] = r
    return out


def _pct(vals, q):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def trends(subject: dict, peers: dict[str, dict], key: str, years: int = 10) -> dict:
    """Subject vs the peer group by fiscal year for one metric.

    subject / peers: history() output ({label: {key: value}}). Returns
    {'rows': [{year, subject, median, p25, p75, low, high, n, rank, gap}], 'summary': {...}}.
    rank = subject's position from the top (1 = highest) among subject + peers that year.
    gap = subject - median (percentage points for % metrics)."""
    by = lambda h: {fiscal_year(lab): v.get(key) for lab, v in h.items()}
    s = by(subject)
    p = {t: by(h) for t, h in peers.items()}
    # only years the subject reported and enough peers did too (a year-end only one early filer has reached
    # would otherwise drag the median around)
    need = min(2, len(p))
    ys = [y for y in sorted(s) if s[y] is not None and sum(1 for h in p.values() if h.get(y) is not None) >= need]
    ys = ys[-years:]
    rows = []
    for y in ys:
        vals = [h[y] for h in p.values() if h.get(y) is not None]
        sv = s.get(y)
        med = statistics.median(vals) if vals else None
        rank = 1 + sum(1 for v in vals if v > sv) if sv is not None and vals else None
        rows.append({"year": y, "subject": sv, "median": med, "p25": _pct(vals, 0.25), "p75": _pct(vals, 0.75),
                     "low": min(vals) if vals else None, "high": max(vals) if vals else None, "n": len(vals),
                     "rank": rank, "of": len(vals) + 1 if sv is not None else None,
                     "gap": sv - med if sv is not None and med is not None else None})
    gaps = [r for r in rows if r["gap"] is not None]
    summ = {"years": len(gaps)}
    if gaps:
        better = (lambda g: g < 0) if key in LOWER_IS_BETTER else (lambda g: g > 0)
        summ.update(first=gaps[0], last=gaps[-1], better_years=sum(1 for r in gaps if better(r["gap"])),
                    lower_is_better=key in LOWER_IS_BETTER)
        d = gaps[-1]["gap"] - gaps[0]["gap"]
        summ["change"] = d
        summ["direction"] = ("gaining ground" if better(d) else "losing ground") if len(gaps) > 1 and d else "flat"
        meds = [r["median"] for r in rows if r["median"] is not None]
        summ["peer_change"] = meds[-1] - meds[0] if len(meds) > 1 else None
    return {"rows": rows, "summary": summ}


def fiscal_year(label: str) -> str:
    """'FY2024' -> '2024', so peers with different year-ends line up by fiscal year."""
    return label[2:] if label.startswith("FY") else label


# ---------------- comparable transactions ----------------

TXN_FIELDS = [("date", "Date"), ("target", "Target"), ("acquirer", "Acquirer"), ("ev", "EV ($mm)"),
              ("revenue", "Revenue ($mm)"), ("ebitda", "EBITDA ($mm)"), ("ebit", "EBIT ($mm)"),
              ("note", "Notes / source")]
TXN_MULTIPLES = [("EV / revenue", "ev_rev", "revenue"), ("EV / EBITDA", "ev_ebitda", "ebitda"),
                 ("EV / EBIT", "ev_ebit", "ebit")]


def _num(x):
    if x in (None, ""):
        return None
    try:
        return float(str(x).replace(",", "").replace("$", ""))
    except ValueError:
        return None


def txn_multiples(t: dict) -> dict:
    ev = _num(t.get("ev"))
    out = {}
    for _, key, base in TXN_MULTIPLES:
        b = _num(t.get(base))
        out[key] = ev / b if ev is not None and b and b > 0 else None
    return out


@dataclass
class CompsSet:
    """Saved per subject company (store analysis 'comps')."""
    peers: list[str] = field(default_factory=list)
    transactions: list[dict] = field(default_factory=list)

    def body(self) -> dict:
        return {"peers": list(self.peers), "transactions": [dict(t) for t in self.transactions]}

    @classmethod
    def from_body(cls, body: dict | None) -> "CompsSet":
        body = body or {}
        return cls([str(p).upper() for p in body.get("peers", [])], [dict(t) for t in body.get("transactions", [])])
