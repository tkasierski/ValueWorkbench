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

Implied value per share = peer multiple (median by default; mean or 25th / 75th percentile) x the
subject's figure on the basis you choose (LTM by default; NTM consensus, last FY, 3- or 5-year average
or your own normalized figure); for EV multiples, minus net debt (total debt - cash - short-term
investments), divided by diluted shares. Net debt and shares are always the latest (LTM) balance sheet.

IFRS peers (20-F / 40-F filers such as Rentokil, RTO)
  They load from their ifrs-full tags (edgar/ifrs.py) and are flagged: different accounting (IFRS 16
  leases sit below EBITDA), LTM = last fiscal year (no 10-Q), one reporting currency (other-currency
  years left blank), shares per ADR. By default they are left out of every peer statistic (mean,
  median, percentiles, CV, the trend median and the implied values) but still shown, so US GAAP and
  IFRS numbers aren't blindly mixed; CompsSet.exclude_ifrs turns that off. Price multiples are left
  blank for a company reporting in a currency other than USD (the price is in USD).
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


def accounting(st: StatementSet | None) -> str:
    return getattr(st, "accounting", "US GAAP") or "US GAAP"


def currency(st: StatementSet | None) -> str:
    return getattr(st, "currency", "USD") or "USD"


def is_ifrs(st: StatementSet | None) -> bool:
    return accounting(st) == "IFRS"


def priced_in_usd(st: StatementSet | None) -> bool:
    """Prices are in USD (Yahoo, US listings): price x shares only means something for USD statements."""
    return currency(st) == "USD"


def left_out(peer: StatementSet | None, subject: StatementSet | None = None, exclude: bool = True) -> bool:
    """True when this peer is kept out of the peer statistics: its accounting (IFRS vs US GAAP) differs
    from the subject's and the 'leave out' setting is on. With no subject, IFRS peers are left out."""
    if not exclude or peer is None:
        return False
    return accounting(peer) != (accounting(subject) if subject is not None else "US GAAP")


def basis_tip(st: StatementSet | None) -> str:
    """Tooltip for a flagged (IFRS / 20-F) company: how its figures were built and why they differ."""
    if st is None:
        return ""
    notes = list(getattr(st, "basis_notes", []) or [])
    if not notes and accounting(st) == "US GAAP" and getattr(st, "annual_form", "10-K") == "10-K":
        return ""
    return "\n".join(notes)


def peer_row(st: StatementSet, price: float | None, beta: float | None = None) -> dict:
    lab = _ltm(st)
    r = {"period": lab, "accounting": accounting(st), "currency": currency(st)}
    if lab is None:
        return r
    b = base_metrics(st, lab)
    if not priced_in_usd(st):
        price = None     # a USD price over GBP / EUR statements would be a currency error, not a multiple
        r["note"] = f"Statements in {currency(st)}; the price is in USD, so price multiples are left blank."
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


def peer_stats(rows: list[dict], keys, keep=None) -> dict:
    """{key: stats()} over the peer rows; keep(row) -> bool picks the rows that count (default all)."""
    use = [r for r in rows if keep is None or keep(r)]
    return {k: stats([r.get(k) for r in use]) for k in keys}


def stats(values) -> dict:
    vals = [v for v in values if v is not None]
    out = {"n": len(vals), "mean": None, "median": None, "high": None, "low": None, "cv": None,
           "p25": None, "p75": None}
    if not vals:
        return out
    out.update(mean=statistics.fmean(vals), median=statistics.median(vals), high=max(vals), low=min(vals),
               p25=_pct(vals, 0.25), p75=_pct(vals, 0.75))
    if len(vals) > 1 and out["mean"]:
        out["cv"] = statistics.stdev(vals) / abs(out["mean"])
    return out


def cv_word(cv) -> str:
    if cv is None:
        return ""
    return "tight" if cv < 0.25 else ("moderate" if cv < 0.5 else "wide")


# What the multiples are applied to (the subject's figure). Net debt and diluted shares always come from
# the latest balance sheet (LTM), whatever the basis, because that is what a buyer of the shares gets today.
BASES = [("ltm", "LTM"), ("ntm", "NTM (consensus)"), ("fy", "Last fiscal year"), ("avg3", "Average last 3 FY"),
         ("avg5", "Average last 5 FY"), ("norm", "Normalized (yours)")]
BASIS_NAMES = dict(BASES)
BASIS_SHORT = {"ltm": "LTM", "ntm": "NTM", "fy": "Last FY", "avg3": "3Y avg", "avg5": "5Y avg", "norm": "Yours"}
# Which peer statistic is applied
PEER_STATS = [("median", "Median"), ("mean", "Mean"), ("p25", "25th pct"), ("p75", "75th pct")]
NTM_METRICS = {"Revenue", "NetIncome"}    # consensus has revenue and EPS only


def ntm_figures(st: StatementSet, md, today=None) -> dict:
    """NTM revenue and net income (NTM EPS x LTM diluted shares) from consensus; {} without estimates."""
    from ..market import ntm, ntm_weight
    if md is None or not st.periods:
        return {}
    w = ntm_weight(getattr(md, "current_fy_end", None), today)
    cur, nxt = getattr(md, "current_fy", None), getattr(md, "next_fy", None)
    if cur is None or nxt is None:
        return {}
    out = {}
    rev = ntm(cur.revenue, nxt.revenue, w)
    if rev is not None:
        out["Revenue"] = rev
    eps = ntm(cur.eps, nxt.eps, w)
    sh = _shares(st, _ltm(st))
    if eps is not None and sh:
        out["NetIncome"] = eps * sh
    return out


def basis_figures(st: StatementSet, md=None, normalized: dict | None = None, today=None) -> dict:
    """{basis: {statement key: value or None}} for every basis. normalized: {statement key: your figure}."""
    keys = {mk for mk, _ev in IMPLIED.values()}
    lab = _ltm(st)
    if lab is None:
        return {b: {} for b, _ in BASES}
    out = {"ltm": {k: base_metrics(st, lab).get(k) for k in keys}}
    fys = st.fy_labels()
    per_fy = [base_metrics(st, f) for f in fys]
    out["fy"] = {k: per_fy[-1].get(k) for k in keys} if per_fy else {k: None for k in keys}
    for b, n in (("avg3", 3), ("avg5", 5)):
        row = {}
        for k in keys:
            vals = [m.get(k) for m in per_fy[-n:]]
            row[k] = statistics.fmean(vals) if len(vals) == n and all(v is not None for v in vals) else None
        out[b] = row
    nt = ntm_figures(st, md, today)
    out["ntm"] = {k: nt.get(k) for k in keys}
    out["norm"] = {k: (normalized or {}).get(k) for k in keys}
    return out


def basis_note(basis: str, metric_key: str, figures: dict) -> str:
    """Why a figure is missing for a basis (empty when it isn't)."""
    if figures.get(basis, {}).get(metric_key) is not None:
        return ""
    if basis == "ntm":
        return ("No NTM figure: consensus covers revenue and EPS only" if metric_key not in NTM_METRICS
                else "No consensus estimate loaded")
    if basis in ("avg3", "avg5"):
        return f"Needs {basis[-1]} fiscal years with this figure"
    if basis == "norm":
        return "Type your normalized figure"
    return "Not in the filings"


def implied(subject: StatementSet, multiples: dict, price: float | None = None, basis: str = "ltm",
            overrides: dict | None = None, normalized: dict | None = None, md=None,
            figures: dict | None = None) -> list[dict]:
    """multiples: {multiple key: value (e.g. the median)} -> implied price per share for each.

    basis: what each multiple is applied to (see BASES), overrides: {multiple key: basis} for single rows,
    normalized: {multiple key: your figure, raw $}. md: market data, for NTM. Each row carries the
    figure used, its basis, EV (EV multiples), equity value, net debt, shares and per-share value."""
    lab = _ltm(subject)
    if lab is None:
        return []
    b = base_metrics(subject, lab)
    norm = {IMPLIED[k][0]: v for k, v in (normalized or {}).items() if k in IMPLIED and v is not None}
    figs = figures if figures is not None else basis_figures(subject, md, norm)
    out = []
    for key, mult in multiples.items():
        if key not in IMPLIED:
            continue
        metric_key, is_ev = IMPLIED[key]
        bs = (overrides or {}).get(key) or basis
        metric = figs.get(bs, {}).get(metric_key)
        row = {"key": key, "multiple": mult, "metric": metric, "basis": bs, "is_ev": is_ev,
               "net_debt": b["net_debt"], "shares": b["shares"], "ev": None, "equity": None,
               "per_share": None, "upside": None, "note": basis_note(bs, metric_key, figs)}
        if mult is None:
            row["note"] = row["note"] or "No peer multiple"
        elif metric is not None and metric <= 0:
            row["note"] = "Figure is zero or negative: a multiple of it means nothing"
        elif metric is not None and not b["shares"]:
            row["note"] = "No diluted share count"
        if mult is None or metric is None or metric <= 0 or not b["shares"]:
            out.append(row)
            continue
        value = mult * metric
        equity = value - b["net_debt"] if is_ev else value
        ps = equity / b["shares"]
        row.update(ev=value if is_ev else None, equity=equity, per_share=ps,
                   upside=ps / price - 1 if price else None)
        out.append(row)
    return out


def blended(rows: list[dict], excluded=()) -> dict:
    """Median and average of the positive per-share values of the rows not excluded."""
    vals = [r["per_share"] for r in rows if r["key"] not in excluded and r.get("per_share") and r["per_share"] > 0]
    return {"n": len(vals), "median": statistics.median(vals) if vals else None,
            "mean": statistics.fmean(vals) if vals else None}


LTM = "LTM"


def history(st: StatementSet, md=None, years: int = 10, ltm: bool = False, price: float | None = None) -> dict:
    """{fiscal-year label: {metric key: value}} for the History panel.

    ltm=True adds an "LTM" entry last: the latest twelve months at the current price (price, else md.price),
    as on the guideline table. It carries "_period" (its label) and "_end" (ISO date). When no quarter has
    been filed since the last 10-K, LTM is that fiscal year, at today's price."""
    from .scores import market_caps
    caps = market_caps(st, md) if md is not None and priced_in_usd(st) else {}
    rat = ratios.compute(st, caps)
    fys = [p.label for p in st.periods if p.kind == "FY"][-years:]
    out = _history_fy(st, rat, fys)
    if ltm:
        lt = ltm_metrics(st, price if price is not None else getattr(md, "price", None))
        if lt:
            out[LTM] = lt
    return out


def ltm_metrics(st: StatementSet, price: float | None) -> dict:
    """The History metrics for the LTM period, multiples at the current price."""
    lab = _ltm(st)
    if lab is None:
        return {}
    if not priced_in_usd(st):
        price = None
    sh = st.value("SharesOutstanding", lab) or st.value("DilutedShares", lab)
    caps = {lab: price * sh} if price and sh else {}
    r = dict(ratios.compute(st, caps).get(lab, {}))
    per = next(p for p in st.periods if p.label == lab)
    if per.kind == "FY":
        r.update(_history_fy(st, {lab: r}, [lab])[lab])
    else:
        r["rev_yoy"] = r["eps_yoy"] = None     # needs the prior year's LTM, which the filings don't give
        r["revenue"] = st.value("Revenue", lab)
    r["_period"], r["_end"] = lab, per.end.date().isoformat()
    return r


def _history_fy(st: StatementSet, rat: dict, fys: list[str]) -> dict:
    out = {}
    for lab in fys:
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
    # How the implied value is set: basis (see BASES), peer statistic, per-multiple basis overrides,
    # your normalized figures ($mm, by multiple key) and multiples left out of the blend
    # (peer keys, or "deal:<key>" for transaction rows).
    basis: str = "ltm"
    stat: str = "median"
    overrides: dict = field(default_factory=dict)
    normalized: dict = field(default_factory=dict)
    excluded: list[str] = field(default_factory=list)
    # Leave peers whose accounting differs from the subject's (IFRS vs US GAAP) out of the peer stats and
    # implied values. On by default; saved in the body only when you turn it off ("ifrs_in_stats").
    exclude_ifrs: bool = True

    def body(self) -> dict:
        b = {"peers": list(self.peers), "transactions": [dict(t) for t in self.transactions]}
        if not self.exclude_ifrs:
            b["ifrs_in_stats"] = True
        imp = {"basis": self.basis, "stat": self.stat, "overrides": dict(self.overrides),
               "normalized": dict(self.normalized), "excluded": list(self.excluded)}
        if imp != CompsSet().implied_settings():
            b["implied"] = imp
        return b

    def implied_settings(self) -> dict:
        return {"basis": self.basis, "stat": self.stat, "overrides": dict(self.overrides),
                "normalized": dict(self.normalized), "excluded": list(self.excluded)}

    def normalized_raw(self) -> dict:
        """Your normalized figures in raw dollars (they're typed and saved in $mm)."""
        return {k: v * 1e6 for k, v in self.normalized.items() if isinstance(v, (int, float))}

    @classmethod
    def from_body(cls, body: dict | None) -> "CompsSet":
        body = body or {}
        imp = body.get("implied") or {}
        bases, stats_ = dict(BASES), dict(PEER_STATS)
        return cls([str(p).upper() for p in body.get("peers", [])], [dict(t) for t in body.get("transactions", [])],
                   imp.get("basis") if imp.get("basis") in bases else "ltm",
                   imp.get("stat") if imp.get("stat") in stats_ else "median",
                   {k: v for k, v in (imp.get("overrides") or {}).items() if k in IMPLIED and v in bases},
                   {k: float(v) for k, v in (imp.get("normalized") or {}).items()
                    if k in IMPLIED and isinstance(v, (int, float)) and not isinstance(v, bool)},
                   [str(k) for k in imp.get("excluded") or []],
                   not bool(body.get("ifrs_in_stats", False)))
