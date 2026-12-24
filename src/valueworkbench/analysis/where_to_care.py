"""WHERE TO CARE: how big a change on each line it takes to move EPS by your materiality (5%).

Spec: docs/specs/where-to-care-spec.md. Fixes vs the template: tax rate and margin come from
the filings (3y averages) instead of hard-coded 21% / 15%; the volume threshold uses the
incremental margin (extra revenue earns more than the average margin because fixed costs
don't grow); the base is NTM consensus EPS by default; opex / tax / interest rows added;
payout-driven figures are blanked (with the reason) when retention is outside 0-100%.

  post-tax threshold  = EPS base x materiality x shares
  pre-tax threshold   = post-tax / (1 - tax)
  pricing             = pre-tax threshold (price falls straight to profit)
  volume              = pre-tax threshold / incremental margin
  operating costs     = pre-tax threshold
  tax rate            = materiality x (1 - tax), in rate points
  share count         = shares x (1 - 1 / (1 + materiality))
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..edgar.statements import StatementSet

EPS_MODES = {"ntm": "NTM consensus", "ltm": "LTM GAAP", "own": "My own number"}


@dataclass
class WtcInputs:
    eps_mode: str = "ntm"
    own_eps: float | None = None
    materiality: float = 0.05
    tax_rate: float | None = None        # None = suggested
    shares: float | None = None          # None = suggested
    incr_margin: float | None = None     # None = suggested
    use_avg_margin: bool = False
    note: str = ""
    gate: dict = field(default_factory=dict)   # your "too hard?" answers (see GATE_EDGES); never locks anything

    def body(self) -> dict:
        return asdict(self)

    @classmethod
    def from_body(cls, body: dict | None) -> "WtcInputs":
        body = body or {}
        return cls(**{k: v for k, v in body.items() if k in cls.__dataclass_fields__})


GATE_UNDERSTAND = [("", "Not answered"), ("yes", "Yes"), ("unsure", "Not sure"), ("no", "No")]
GATE_EDGES = [("forecast", "Forecast: my critical factors beat the Street's view"),
              ("horizon", "Time horizon: I can wait longer than the market"),
              ("price", "Price: it's cheap for what it is")]


def gate_summary(gate: dict | None) -> str:
    """One line for Summary / Overview: your own answers, restated."""
    g = gate or {}
    if g.get("too_hard"):
        return "Too hard" + (f": {g['too_hard_why'].strip()}" if (g.get("too_hard_why") or "").strip() else "")
    u = dict(GATE_UNDERSTAND).get(g.get("understand") or "", "Not answered")
    edges = [k for k, _ in GATE_EDGES if k in (g.get("edges") or [])]
    names = {"forecast": "forecast", "horizon": "time horizon", "price": "price"}
    e = ", ".join(names[k] for k in edges) or "none named yet"
    return f"Understand it 10 years out: {u}. Edge: {e}."


@dataclass
class WtcResult:
    guides: dict                  # suggested values and history shown beside the inputs
    active: dict                  # eps, tax, shares, margin, materiality, price
    rows: list[dict]              # line, zone, threshold, unit, pct, pct_of, formula
    expectations: dict
    notes: list[str] = field(default_factory=list)


def _ltm(st):
    return next((p.label for p in st.periods if p.kind == "LTM"), st.periods[-1].label if st.periods else None)


def _clip(x, lo, hi):
    return None if x is None else min(max(x, lo), hi)


def guides(st: StatementSet, md=None) -> dict:
    from .. import market
    fys = st.fy_labels()
    ltm = _ltm(st)
    v = st.value
    rates = []
    for lab in fys[-5:]:
        pre, tax = v("PretaxIncome", lab), v("IncomeTax", lab)
        rates.append((lab, tax / pre if pre and tax is not None and pre > 0 else None))
    last3 = [r for _, r in rates[-3:] if r is not None]
    tax3 = sum(last3) / len(last3) if last3 else None

    incr = []
    for i in range(max(1, len(fys) - 5), len(fys)):
        a, b = fys[i - 1], fys[i]
        de, dr = _sub(v("EBIT", b), v("EBIT", a)), _sub(v("Revenue", b), v("Revenue", a))
        incr.append((b, de / dr if de is not None and dr else None))
    incr3 = None
    if len(fys) > 3:
        de = _sub(v("EBIT", fys[-1]), v("EBIT", fys[-4]))
        dr = _sub(v("Revenue", fys[-1]), v("Revenue", fys[-4]))
        incr3 = _clip(de / dr, 0.0, 1.0) if de is not None and dr and dr > 0 else None
    rev, ebit = v("Revenue", ltm), v("EBIT", ltm)
    avg_margin = ebit / rev if rev and ebit is not None else None

    ntm_eps = None
    if md is not None and md.current_fy and md.next_fy:
        ntm_eps = market.ntm(md.current_fy.eps, md.next_fy.eps, market.ntm_weight(md.current_fy_end))
    return {"tax_history": rates, "tax3": tax3, "incr_history": incr, "incr3": incr3, "avg_margin": avg_margin,
            "eps": {"ntm": ntm_eps, "ltm": v("DilutedEPS", ltm)},
            "shares": v("DilutedShares", ltm), "price": md.price if md is not None else None,
            "revenue": rev, "opex": rev - ebit if rev is not None and ebit is not None else None, "ltm": ltm}


def _sub(a, b):
    return a - b if a is not None and b is not None else None


def compute(st: StatementSet, inputs: WtcInputs, md=None, segments=None, ke: float | None = None) -> WtcResult:
    g = guides(st, md)
    notes = []
    eps = inputs.own_eps if inputs.eps_mode == "own" else g["eps"].get(inputs.eps_mode)
    if eps is None and inputs.eps_mode == "ntm":
        eps = g["eps"]["ltm"]
        if eps is not None:
            notes.append("No consensus EPS yet (market data not loaded); using LTM GAAP EPS.")
    tax = inputs.tax_rate if inputs.tax_rate is not None else (g["tax3"] if g["tax3"] is not None else 0.21)
    shares = inputs.shares or g["shares"]
    margin = g["avg_margin"] if inputs.use_avg_margin else (
        inputs.incr_margin if inputs.incr_margin is not None else g["incr3"])
    if margin is None:
        margin = g["avg_margin"]
        if not inputs.use_avg_margin and margin is not None:
            notes.append("Incremental margin isn't meaningful (revenue fell or EBIT moved the other way); "
                         "using the average EBIT margin for the volume line.")
    m = inputs.materiality
    active = {"eps": eps, "tax": tax, "shares": shares, "margin": margin, "materiality": m, "price": g["price"]}
    rows = []
    if not eps or not shares or eps <= 0:
        notes.append("EPS base must be positive to size thresholds.")
        return WtcResult(g, active, rows, expectations(st, g, eps, ke), notes)

    post = eps * m * shares
    pre = post / (1 - tax)
    active.update(post=post, pre=pre, base_pre=eps * shares / (1 - tax))
    rev, opex = g["revenue"], g["opex"]
    mm = lambda x: f"${x / 1e6:,.1f}M"
    base = f"EPS {eps:,.2f} x {m:.0%} x {shares / 1e6:,.1f}M sh = {mm(post)} after tax; / (1 - {tax:.1%}) = {mm(pre)} pre-tax"

    def row(line, zone, thr, unit, pct=None, pct_of="", formula=""):
        rows.append({"line": line, "zone": zone, "threshold": thr, "unit": unit, "pct": pct, "pct_of": pct_of,
                     "formula": formula})

    row("Revenue: pricing", "P", pre, "$", pre / rev if rev else None, "of revenue (= price change)",
        base + ". Price falls straight to profit.")
    vol = pre / margin if margin else None
    row("Revenue: volume", "V", vol, "$", vol / rev if vol and rev else None, "of revenue",
        base + (f"; / {'average' if inputs.use_avg_margin else 'incremental'} margin {margin:.1%} = {mm(vol)}"
                if vol else ""))
    row("Operating costs", "OC", pre, "$", pre / opex if opex else None, "of operating costs", base)
    row("Interest / other income", "O", pre, "$", None, "", base)
    row("Tax rate", "O", m * (1 - tax), "pts", None, "",
        f"NI = pre-tax x (1 - t), so a {m:.0%} EPS move needs t to change by {m:.0%} x (1 - {tax:.1%}) "
        f"= {m * (1 - tax) * 100:.2f} points")
    sh = shares * (1 - 1 / (1 + m))
    price = g["price"]
    row("Share count", "O", sh, "shares", sh / shares, "of shares",
        f"{shares / 1e6:,.1f}M - NI / (EPS x {1 + m:.2f}) = {sh / 1e6:,.1f}M shares"
        + (f" (~{mm(sh * price)} of buybacks at ${price:,.2f})" if price else ""))
    for name, seg_rev in segment_revenue(segments, st):
        row(f"Segment: {name}", "V", vol, "$", vol / seg_rev if vol and seg_rev else None,
            f"of {name} revenue", f"volume threshold {mm(vol)} / segment revenue {mm(seg_rev)} (latest 10-K)"
            if vol else "")
    return WtcResult(g, active, rows, expectations(st, g, eps, ke), notes)


def segment_revenue(segments, st) -> list[tuple[str, float]]:
    """Latest fiscal year's revenue by reported business segment (Segments tab data)."""
    if segments is None or getattr(segments, "empty", True):
        return []
    try:
        from ..edgar import segments as S
        axis = "segment" if "segment" in S.axes_present(segments) else None
        if axis is None or "Revenue" not in S.metrics_for(segments, axis):
            return []
        t = S.view_table(segments, axis, "Revenue", "$mm", 1, st)["table"]
    except Exception:
        return []
    skip = {"Sum of these lines", "Reported total", "Difference (corporate, eliminations, other)"}
    col = t.columns[-1]
    out = []
    for name in t.index:
        val = t.loc[name, col]
        if name not in skip and not str(name).startswith(" ") and val is not None and val == val and val > 0:
            out.append((str(name), float(val)))
    return out if len(out) > 1 else []


def expectations(st: StatementSet, g: dict, eps, ke) -> dict:
    """Market-expectations panel. Payout from cash flows (3y), not typed in."""
    fys = st.fy_labels()[-3:]
    paid = ni = 0.0
    n = 0
    for lab in fys:
        x = st.value("NetIncome", lab)
        if x is None:
            continue
        paid += (st.value("Dividends", lab) or 0) + (st.value("Buybacks", lab) or 0)
        ni += x
        n += 1
    payout = paid / ni if n and ni > 0 else None
    roes = []
    for lab in fys:
        prior = st.prior_fy(lab)
        e0 = st.value("Equity", prior) if prior else None
        x = st.value("NetIncome", lab)
        if x is not None and e0 and e0 > 0:
            roes.append(x / e0)
    roe = sum(roes) / len(roes) if roes else None
    price = g.get("price")
    fwd_pe = price / eps if price and eps and eps > 0 else None
    out = {"payout": payout, "ke": ke, "fwd_pe": fwd_pe, "roe": roe, "implied_g": None,
           "intrinsic_g": None, "justified_pe": None, "why_blank": ""}
    if payout is not None and ke is not None and fwd_pe:
        out["implied_g"] = ke - payout / fwd_pe
    if payout is None:
        out["why_blank"] = "Payout needs positive net income."
    elif not 0 <= 1 - payout <= 1:
        out["why_blank"] = (f"Payout is {payout:.1%} of net income (dividends + buybacks), so retention is "
                            f"{1 - payout:.1%}. Growth from retention and a justified P/E aren't meaningful; "
                            f"buybacks above earnings are being funded with debt or cash.")
    elif roe is not None:
        out["intrinsic_g"] = roe * (1 - payout)
        if ke is not None and ke > out["intrinsic_g"]:
            out["justified_pe"] = payout / (ke - out["intrinsic_g"])  # forward P/E
        elif ke is not None:
            out["why_blank"] = "Intrinsic growth is at or above the cost of equity, so the justified P/E has no finite value."
    return out
