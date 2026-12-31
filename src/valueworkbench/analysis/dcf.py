"""MODEL: driver-based 10-year forecast and FCFF DCF, rolled forward from LTM.

Mirrors the 'Model' tab of first_pass_model.xlsx (verified against its cached values).
Historical diagnostics (DuPont, ROE vs cost of equity) live on the Moat tab instead;
residual income appears here only as a cross-check on the same forecast.

Every driver has three cells, as in the template:
  Suggested  computed from history (or a default)
  Override   your number; blank means "use suggested"
  Active     what the model uses

Forecast, year t = 1..10 from the LTM date:
  revenue      Growth method: yr 1 growth, yrs 2-5 growth, then a straight fade to terminal
               growth by yr 10.  TAM method: TAM x (1+TAM growth)^t x market share, with share
               moving straight from today's to your yr-10 target.
  op. margin   from yr-1 margin to target margin by the year you choose, flat after; any single
               year you type yourself replaces that year only
  tax rate     yrs 1-5 effective rate, then fades to the marginal rate by yr 10
  reinvestment change in revenue / sales-to-capital (yrs 1-5 and 6-10 ratios)
  FCFF         NOPAT - reinvestment;  invested capital rolls forward by reinvestment
  terminal     revenue grows at g; reinvestment = NOPAT x g / terminal ROIC
Discounting at WACC (CAPM cost of equity, after-tax cost of debt, market-value weights).

Three-stage option (Morningstar-style fade), an add-on to the same forecast:
  stage 1      years 1-10 above, unchanged
  stage 2      N fade years: NOPAT grows at g2; the return on new capital moves in a straight
               line from its start to its end value; reinvestment = NOPAT x g2 / that return
  stage 3      new investment earns exactly WACC, so growth adds no value:
               value at the end of stage 2 = next year's NOPAT / WACC
  The fade length suggestion comes from your moat score (wide 20, narrow 10, below narrow 3 years).

Residual income cross-check (same forecast, discounted at the cost of equity):
  net income   NOPAT - after-tax interest on today's debt
  book equity  grows by each year's reinvestment (debt held flat, so equity funds it)
  RI           net income - cost of equity x beginning book equity
  value        today's book equity + PV of RI + PV of terminal RI / (ke - g)
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date

from ..edgar.fiscal import fiscal_year
from ..edgar.statements import StatementSet

# driver key -> (label, kind) ; kind: "%", "x", "$", "yr", "text"
DRIVERS = {
    "method": ("Revenue method (Growth / TAM)", "text"),
    "growth_y1": ("Yr 1 revenue growth", "%"),
    "growth_y2_5": ("Yrs 2-5 revenue growth", "%"),
    "tam": ("Current TAM ($mm)", "$"),
    "tam_growth": ("TAM growth (CAGR)", "%"),
    "target_share": ("Target market share (yr 10)", "%"),
    "margin_y1": ("Yr 1 operating margin", "%"),
    "margin_target": ("Target operating margin", "%"),
    "margin_year": ("Year target margin is reached", "yr"),
    "tax_y1_5": ("Effective tax rate (yrs 1-5)", "%"),
    "sc_y1_5": ("Sales-to-capital (yrs 1-5)", "x"),
    "sc_y6_10": ("Sales-to-capital (yrs 6-10)", "x"),
    "terminal_growth": ("Terminal growth", "%"),
    "terminal_roic": ("Terminal ROIC (two-stage)", "%"),
    "share_change": ("Diluted shares, change per year", "%"),
    "other_income": ("Other income after tax ($mm/yr, EPS only)", "$"),
    "fade_years": ("Stage 2: fade length (years)", "yr"),
    "fade_growth": ("Stage 2: NOPAT growth", "%"),
    "ronic_start": ("Stage 2: return on new capital, start", "%"),
    "ronic_end": ("Stage 2: return on new capital, end", "%"),
}
MAX_FADE = 30
STAGE2_KEYS = ("fade_years", "fade_growth", "ronic_start", "ronic_end")


def fade_suggestion(moat_score: float | None) -> tuple[int, str]:
    """Fade length from your moat score (bands as on the Moat tab: 70+ wide, 50+ narrow)."""
    if moat_score is None:
        return 10, "moat not scored yet: narrow-moat default (score it on the Moat tab to tie this in)"
    if moat_score >= 70:
        return 20, f"your moat score {moat_score:.0f} (wide): 20 years"
    if moat_score >= 50:
        return 10, f"your moat score {moat_score:.0f} (narrow): 10 years"
    return 3, f"your moat score {moat_score:.0f} (below narrow): 3 years"
CAPITAL = {
    "rfr": ("Risk-free rate (10Y UST)", "%"),
    "erp": ("Equity risk premium", "%"),
    "beta": ("Levered beta", "x"),
    "extra_premium": ("Add'l premium (size / country)", "%"),
    "cost_of_debt": ("Pre-tax cost of debt", "%"),
    "marginal_tax": ("Marginal tax rate", "%"),
}


@dataclass
class ModelAssumptions:
    price: float | None = None
    rfr: float = 0.05
    erp: float = 0.055
    beta: float | None = None             # None: use the 5y beta vs the S&P 500 when known
    extra_premium: float = 0.0
    cost_of_debt: float | None = None     # None: the company's own rate (see cost_of_debt_suggestion)
    kd_yours: bool = False                # True once you type your own pre-tax cost of debt
    marginal_tax: float = 0.21
    overrides: dict = field(default_factory=dict)   # driver key -> value (blank = suggested)
    margin_by_year: dict = field(default_factory=dict)  # "t" -> your operating margin for that year only
    shares_by_year: dict = field(default_factory=dict)  # "t" -> your % change in diluted shares that year only
    stages: int = 2                       # 2: Gordon terminal value; 3: fade then no-value-added perpetuity
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ModelAssumptions":
        a = cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})
        if not a.kd_yours:          # older saves stored the old 6% placeholder: use the company's rate
            a.cost_of_debt = None
        return a


DEFAULT_KD = 0.06


def cost_of_debt_suggestion(st: StatementSet) -> tuple[float | None, str]:
    """Pre-tax cost of debt from the company's own numbers.

    1. The weighted-average interest rates it discloses (10-K), weighted by long-term and
       short-term debt outstanding.
    2. Otherwise interest expense / average total debt over the last fiscal year.
    """
    fys = [p.label for p in st.periods if p.kind == "FY"]
    if not fys:
        return None, ""
    fy = fys[-1]
    v = lambda k, p=fy: st.value(k, p) or 0.0
    lt_amt, st_amt = v("LTDebt") + v("CurrentDebt"), v("ShortTermBorrowings")
    rates = getattr(st, "debt_rates", {}) or {}
    fresh = {k: r for k, r in rates.items()
             if st.last_fy_end is None or abs((r[1] - st.last_fy_end).days) < 400}
    if fresh:
        parts = []
        if "lt" in fresh and lt_amt > 0:
            parts.append((fresh["lt"][0], lt_amt, "long-term"))
        if "st" in fresh and st_amt > 0:
            parts.append((fresh["st"][0], st_amt, "short-term"))
        if not parts:   # a rate but no matching balance: use it as is
            k = "lt" if "lt" in fresh else "st"
            parts = [(fresh[k][0], 1.0, "long-term" if k == "lt" else "short-term")]
        tot = sum(w for _r, w, _n in parts)
        rate = sum(r * w for r, w, _n in parts) / tot
        detail = ", ".join(f"{n} {r:.2%}" + (f" on ${w / 1e6:,.0f}mm" if w > 1 else "") for r, w, n in parts)
        return rate, f"Weighted-average interest rate the company discloses ({fy} 10-K): {detail}."
    ie = st.value("InterestExpense", fy)
    prev = st.prior_fy(fy)
    d1, d0 = st.value("TotalDebt", fy), st.value("TotalDebt", prev) if prev else None
    avg = ((d1 or 0) + (d0 if d0 is not None else d1 or 0)) / 2
    if ie and avg > 0 and 0.003 < abs(ie) / avg < 0.25:
        return abs(ie) / avg, (f"Interest expense / average debt, {fy} (${abs(ie) / 1e6:,.0f}mm on "
                               f"${avg / 1e6:,.0f}mm). The company doesn't disclose a weighted-average rate.")
    return None, ("No disclosed rate and no usable interest expense"
                  + (" (not reported separately)" if ie is None else "") + f"; using {DEFAULT_KD:.0%}. Type your own.")


@dataclass
class Driver:
    key: str
    label: str
    kind: str
    suggested: object
    override: object
    active: object
    why: str = ""


@dataclass
class ModelResult:
    drivers: list[Driver]
    capital: dict            # rfr, erp, beta, beta_source, ke, kd_after, weight_debt, wacc
    history: list[dict]      # per historical period: label, revenue, growth, margin, ebit, tax_rate, nopat, ic, sc, reinvest, fcff, roic
    forecast: list[dict]     # per year 1..10 then terminal
    valuation: dict
    ri: dict
    notes: list[str]


HIST_KEYS = ("Revenue", "EBIT", "PretaxIncome", "IncomeTax", "NetIncome", "DA", "Capex", "TotalDebt",
             "Equity", "DilutedShares", "Assets")


def _hist(st: StatementSet) -> list[dict]:
    rows = []
    prev = None
    shown = {p.label for p in st.periods}
    for p in list(st.lookback) + list(st.periods):
        v = {k: st.value(k, p.label) for k in HIST_KEYS}
        cash = (st.value("Cash", p.label) or 0) + (st.value("STInvestments", p.label) or 0)
        rev, ebit = v["Revenue"], v["EBIT"]
        r = {"label": p.label, "kind": p.kind, "end": p.end.date(), "revenue": rev, "ebit": ebit, "cash": cash,
             "debt": v["TotalDebt"] or 0.0, "equity": v["Equity"], "shares": v["DilutedShares"],
             "net_income": v["NetIncome"], "assets": v["Assets"]}
        r["margin"] = ebit / rev if rev and ebit is not None else None
        r["tax_rate"] = (v["IncomeTax"] / v["PretaxIncome"]) if v["PretaxIncome"] and v["IncomeTax"] is not None else None
        r["nopat"] = ebit * (1 - (r["tax_rate"] or 0)) if ebit is not None and rev else None
        r["ic"] = (r["debt"] + v["Equity"] - cash) if v["Equity"] is not None and rev else None
        r["sc"] = rev / r["ic"] if rev and r["ic"] else None
        r["growth"] = (rev / prev["revenue"] - 1) if prev and prev["revenue"] and rev else None
        r["reinvest"] = (r["ic"] - prev["ic"]) if prev and prev.get("ic") is not None and r["ic"] is not None else None
        r["fcff"] = (r["nopat"] - r["reinvest"]) if r["nopat"] is not None and r["reinvest"] is not None else None
        r["roic"] = (r["nopat"] / prev["ic"]) if prev and prev.get("ic") and r["nopat"] is not None else None
        if p.label in shown:
            rows.append(r)
        prev = r
    return rows


def _active(over, sugg):
    return sugg if over is None or over == "" else over


def compute(st: StatementSet, a: ModelAssumptions, beta_hint: float | None = None,
            years: int = 10, moat_score: float | None = None) -> ModelResult:
    notes: list[str] = []
    hist = _hist(st)
    ltm = next((h for h in hist if h["kind"] == "LTM"), hist[-1])
    fys = [h for h in hist if h["kind"] == "FY"]
    last_fy = fys[-1]
    o = a.overrides or {}

    # ----- cost of capital -----
    beta = a.beta if a.beta is not None else beta_hint
    beta_src = "your input" if a.beta is not None else ("5y monthly vs S&P 500" if beta_hint is not None else "none")
    if beta is None:
        beta = 1.0
        beta_src = "default 1.0 (no price history)"
    ke = a.rfr + beta * a.erp + a.extra_premium
    kd_sugg, kd_why = cost_of_debt_suggestion(st)
    if a.kd_yours and a.cost_of_debt is not None:
        kd_pre, kd_src = a.cost_of_debt, "your input"
    else:
        kd_pre, kd_src = (kd_sugg if kd_sugg is not None else DEFAULT_KD), kd_why
    kd = kd_pre * (1 - a.marginal_tax)
    shares = ltm["shares"]
    mcap = a.price * shares if a.price and shares else None
    wd = ltm["debt"] / (ltm["debt"] + mcap) if mcap else 0.0
    wacc = ke * (1 - wd) + kd * wd
    capital = {"rfr": a.rfr, "erp": a.erp, "beta": beta, "beta_source": beta_src, "extra_premium": a.extra_premium,
               "cost_of_debt": kd_pre, "kd_source": kd_src, "kd_suggested": kd_sugg, "kd_why": kd_why,
               "marginal_tax": a.marginal_tax, "ke": ke, "kd_after": kd,
               "weight_debt": wd, "wacc": wacc, "market_cap": mcap}

    # ----- suggestions (as in the template) -----
    months = max(round((ltm["end"] - last_fy["end"]).days / 30.4375), 0) if ltm is not last_fy else 0
    if months <= 0 or not ltm["revenue"] or not last_fy["revenue"] or ltm["revenue"] == last_fy["revenue"]:
        s_g1 = last_fy["growth"]
    else:
        s_g1 = (ltm["revenue"] / last_fy["revenue"]) ** (12 / months) - 1
    g_term = _active(o.get("terminal_growth"), 0.03)
    g1 = _active(o.get("growth_y1"), s_g1)
    s_g25 = (g1 + g_term) / 2 if g1 is not None else None
    s_m1 = ltm["margin"]
    recent_m = [h["margin"] for h in fys[-3:] if h["margin"] is not None]
    s_mt = max(ltm["margin"], sum(recent_m) / len(recent_m)) if recent_m and ltm["margin"] is not None else ltm["margin"]
    s_tax = a.marginal_tax if ltm["tax_rate"] is None else max(0.0, min(ltm["tax_rate"], a.marginal_tax))
    sc_hist = [h["sc"] for h in hist[-6:] if h["sc"] is not None and h["ic"] and h["ic"] > 0]
    s_sc = sum(sc_hist) / len(sc_hist) if sc_hist else None
    sc15 = _active(o.get("sc_y1_5"), s_sc)

    spec = [
        ("method", "growth", "Growth unless you have a TAM view"),
        ("growth_y1", s_g1, "LTM vs last FY, annualized"),
        ("growth_y2_5", s_g25, "halfway between yr-1 and terminal growth"),
        ("tam", None, "your estimate"),
        ("tam_growth", None, "your estimate"),
        ("target_share", None, "your estimate"),
        ("margin_y1", s_m1, "LTM operating margin"),
        ("margin_target", s_mt, "higher of LTM and the last 3 FY average"),
        ("margin_year", 5, "default"),
        ("tax_y1_5", s_tax, "LTM effective rate, capped at the marginal rate"),
        ("sc_y1_5", s_sc, "average of the last 6 periods (revenue / invested capital)"),
        ("sc_y6_10", sc15, "same as yrs 1-5"),
        ("terminal_growth", 0.03, "default; keep at or below long-run nominal GDP"),
        ("terminal_roic", 0.40, "default; a moat says how far above WACC this can stay"),
        ("share_change", _share_trend(fys, ltm), "diluted share count, change per year over the last 3 FY "
                                                  "to LTM (buybacks show as negative); per-share rows only"),
        ("other_income", _other_income(ltm, kd), "LTM net income minus (NOPAT - after-tax interest): equity-method "
                                                 "income, interest income, minorities etc., held flat; EPS only, "
                                                 "not in the DCF"),
    ]
    drivers, act = [], {}
    for key, sugg, why in spec:
        label, kind = DRIVERS[key]
        ov = o.get(key)
        act[key] = _active(ov, sugg)
        drivers.append(Driver(key, label, kind, sugg, ov, act[key], why))
    method = str(act["method"] or "growth").lower()

    # ----- forecast -----
    T = years
    tam_ok = method == "tam" and act["tam"] and act["target_share"] is not None and act["tam_growth"] is not None
    if method == "tam" and not tam_ok:
        notes.append("TAM method needs current TAM, TAM growth and target share; using the Growth method.")
    cur_share = (ltm["revenue"] / (act["tam"] * 1e6)) if tam_ok else None
    fc, prev_rev, prev_ic = [], ltm["revenue"], ltm["ic"]
    df = 1.0
    for t in range(1, T + 1):
        if tam_ok:
            tam_t = act["tam"] * 1e6 * (1 + act["tam_growth"]) ** t
            share = cur_share + (act["target_share"] - cur_share) * t / T
            rev = tam_t * share
            g = rev / prev_rev - 1
        else:
            g = act["growth_y1"] if t == 1 else act["growth_y2_5"] if t <= 5 else \
                act["growth_y2_5"] - (act["growth_y2_5"] - g_term) * (t - 5) / 5
            rev = prev_rev * (1 + g)
        my = int(act["margin_year"] or 5)
        m = act["margin_target"] if t >= my else act["margin_y1"] + (act["margin_target"] - act["margin_y1"]) * (t - 1) / max(my - 1, 1)
        m_yours = (a.margin_by_year or {}).get(str(t))
        if m_yours is not None:
            m = m_yours
        tax = act["tax_y1_5"] if t <= 5 else act["tax_y1_5"] + (a.marginal_tax - act["tax_y1_5"]) * (t - 5) / 5
        ebit = rev * m
        nopat = ebit * (1 - tax)
        sc = act["sc_y1_5"] if t <= 5 else act["sc_y6_10"]
        reinv = (rev - prev_rev) / sc if sc else 0.0
        fcff = nopat - reinv
        ic = (prev_ic or 0) + reinv
        roic = nopat / prev_ic if prev_ic else None
        df = df / (1 + wacc)
        fc.append({"t": t, "label": f"Yr {t}", "end": _add_years(ltm["end"], t), "revenue": rev, "growth": g,
                   "margin": m, "ebit": ebit, "tax_rate": tax, "nopat": nopat, "sc": sc, "reinvest": reinv,
                   "fcff": fcff, "ic": ic, "roic": roic, "df": df, "pv": fcff * df})
        prev_rev, prev_ic = rev, ic
    _per_share(fc, ltm, act.get("share_change") or 0.0, kd, (act.get("other_income") or 0.0) * 1e6,
               a.shares_by_year or {}, a.price)
    short = [r["label"] for r in fc if r.get("buyback_short")]
    if short:
        notes.append("Share count falls faster than free cash flow to equity can pay for (at today's price, grown with "
                     "EPS) in " + ", ".join(short) + ": that EPS lift isn't funded.")

    # terminal year
    rev_T = prev_rev * (1 + g_term)
    ebit_T = rev_T * act["margin_target"]
    nopat_T = ebit_T * (1 - a.marginal_tax)
    reinv_T = nopat_T * g_term / act["terminal_roic"] if act["terminal_roic"] else 0.0
    fcff_T = nopat_T - reinv_T
    fc.append({"t": None, "label": "Terminal", "end": None, "revenue": rev_T, "growth": g_term,
               "margin": act["margin_target"], "ebit": ebit_T, "tax_rate": a.marginal_tax, "nopat": nopat_T,
               "sc": None, "reinvest": reinv_T, "fcff": fcff_T, "ic": None, "roic": act["terminal_roic"],
               "df": None, "pv": None})

    # ----- valuation -----
    ok = wacc > g_term
    pv_fcff = sum(r["pv"] for r in fc[:-1])
    tv = fcff_T / (wacc - g_term) if ok else math.nan
    pv_tv = tv * df
    ev = pv_fcff + pv_tv
    equity = ev - ltm["debt"] + ltm["cash"]
    vps = equity / shares if shares else None
    val = {"pv_fcff": pv_fcff, "tv": tv, "pv_tv": pv_tv, "ev": ev, "debt": ltm["debt"], "cash": ltm["cash"],
           "equity": equity, "shares": shares, "value_per_share": vps, "price": a.price,
           "upside": (vps / a.price - 1) if vps and a.price else None,
           "tv_pct_ev": pv_tv / ev if ev else None,
           "ev_ltm_rev": ev / ltm["revenue"] if ltm["revenue"] else None,
           "ev_ltm_ebit": ev / ltm["ebit"] if ltm["ebit"] else None,
           "wacc_gt_g": ok, "ltm_label": ltm["label"],
           "rev_cagr_10": (fc[T - 1]["revenue"] / ltm["revenue"]) ** (1 / T) - 1 if ltm["revenue"] else None}
    if not ok:
        notes.append("WACC is at or below terminal growth: the terminal value is meaningless.")

    # ----- three-stage (fade) -----
    yr10 = fc[T - 1]
    s_fade, why_fade = fade_suggestion(moat_score)
    s_rs = yr10["roic"] if yr10["roic"] is not None else act["terminal_roic"]
    spec2 = [("fade_years", s_fade, why_fade),
             ("fade_growth", yr10["growth"], "your yr-10 revenue growth, so the fade starts where the forecast ends"),
             ("ronic_start", s_rs, "your yr-10 ROIC on beginning invested capital"),
             ("ronic_end", wacc, "WACC: by the end of the fade new capital earns its cost, as in stage 3")]
    for key, sugg, why in spec2:
        label, kind = DRIVERS[key]
        ov = o.get(key)
        act[key] = _active(ov, sugg)
        drivers.append(Driver(key, label, kind, sugg, ov, act[key], why))
    val["two_stage_vps"] = vps
    val["stages"] = 3 if a.stages == 3 else 2
    three = _three_stage(fc[T - 1], df, act, wacc, a.marginal_tax, g_term, ltm, shares, a.price, pv_fcff, notes)
    val["three"] = three
    if val["stages"] == 3 and three.get("value_per_share") is not None:
        for k in ("ev", "equity", "value_per_share", "upside"):
            val[k] = three[k]
        val["tv_pct_ev"] = three["pct_beyond"]
        val["ev_ltm_rev"] = three["ev"] / ltm["revenue"] if ltm["revenue"] else None
        val["ev_ltm_ebit"] = three["ev"] / ltm["ebit"] if ltm["ebit"] else None

    # ----- residual income cross-check -----
    ri = {"value_per_share": None, "rows": [], "bv0": ltm["equity"], "ke": ke}
    if ltm["equity"] and ltm["equity"] > 0 and ke > g_term:
        ati = ltm["debt"] * kd
        bv, dfe, pv_sum = ltm["equity"], 1.0, 0.0
        for r in fc[:-1]:
            ni = r["nopat"] - ati
            ri_t = ni - ke * bv
            dfe /= (1 + ke)
            pv_sum += ri_t * dfe
            ri["rows"].append({"label": r["label"], "net_income": ni, "bv_begin": bv, "roe": ni / bv if bv else None,
                               "ri": ri_t, "pv": ri_t * dfe})
            bv += r["reinvest"]
        ni_T = nopat_T - ati
        ri_T = ni_T - ke * bv
        tv_ri = ri_T / (ke - g_term)
        val_eq = ltm["equity"] + pv_sum + tv_ri * dfe
        ri.update(pv_ri=pv_sum, tv=tv_ri, pv_tv=tv_ri * dfe, equity=val_eq,
                  value_per_share=val_eq / shares if shares else None)
    else:
        notes.append("Residual income cross-check needs positive book equity and ke above terminal growth.")
    return ModelResult(drivers, capital, hist, fc, val, ri, notes)


def _share_trend(fys: list[dict], ltm: dict) -> float | None:
    past = [h for h in fys[-4:] if h.get("shares")]
    if not past or not ltm.get("shares") or past[0] is ltm:
        return 0.0
    yrs = max((ltm["end"] - past[0]["end"]).days / 365.25, 0.5)
    ch = (ltm["shares"] / past[0]["shares"]) ** (1 / yrs) - 1
    return max(min(ch, 0.10), -0.10)


def _other_income(ltm: dict, kd_after: float) -> float | None:
    if ltm.get("net_income") is None or ltm.get("nopat") is None:
        return 0.0
    return round((ltm["net_income"] - (ltm["nopat"] - (ltm.get("debt") or 0.0) * kd_after)) / 1e6, 1)


def _per_share(fc: list[dict], ltm: dict, share_change: float, kd_after: float, other: float = 0.0,
               by_year: dict | None = None, price: float | None = None):
    """Your forecast on a per-share basis, for comparing with consensus:
    net income = NOPAT - after-tax interest on today's debt (debt held flat, as in the residual income check)
                 + other income after tax (your driver; LTM's non-operating items by default)
    EPS        = net income / diluted shares (shares move by your share-change driver)
    CFPS       = (FCFF - after-tax interest) / shares   (free cash flow to equity, debt held flat)
    BVPS       = (today's book equity + cumulative reinvestment) / shares"""
    ati = (ltm.get("debt") or 0.0) * kd_after
    sh, bv = ltm.get("shares"), ltm.get("equity")
    eps0 = (ltm["net_income"] / sh) if sh and ltm.get("net_income") else None
    for r in fc:
        ch = (by_year or {}).get(str(r["t"]))
        ch = share_change if ch is None else ch
        prev_sh = sh
        sh = sh * (1 + ch) if sh else None
        ni = r["nopat"] - ati + other
        if bv is not None:
            bv = bv + r["reinvest"]
        eps = ni / sh if sh else None
        fcfe = r["fcff"] - ati + other
        cost = None
        if price and prev_sh and sh and sh < prev_sh:     # price path: today's price grown with EPS
            px = price * (eps / eps0) if eps and eps0 and eps0 > 0 and eps > 0 else price
            cost = (prev_sh - sh) * px
        r.update(net_income=ni, shares=sh, share_change=ch, eps=eps, fcfe=fcfe,
                 cfps=(r["fcff"] - ati) / sh if sh else None, bvps=bv / sh if sh and bv is not None else None,
                 buyback_cost=cost, buyback_short=bool(cost is not None and cost > max(fcfe, 0.0)))


def fiscal_years(result: "ModelResult", last_fy_label: str, last_fy_end: date, n: int = 5) -> list[dict]:
    """Your model years restated as fiscal years, so they line up with consensus (quoted per FY).
    Model year t runs (LTM end + t-1, LTM end + t]. A fiscal year ending d years after the LTM date takes
    (1 - d) of the model year before it and d of the one it ends in (flows; per-share book value at the end)."""
    ltm = next((h for h in result.history if h["kind"] == "LTM"), result.history[-1])
    fc = [r for r in result.forecast if r.get("t")]
    lt_end = ltm["end"]
    base_year = int(last_fy_label[2:]) if last_fy_label[2:].isdigit() else fiscal_year(last_fy_end)
    fye = last_fy_end
    k = 0
    while fye <= lt_end:
        fye = _add_years(fye, 1)
        k += 1
    d = (fye - lt_end).days / 365.25
    d = min(max(d, 1e-6), 1.0)
    sh0 = ltm.get("shares")
    m0 = {"revenue": ltm.get("revenue"), "ebit": ltm.get("ebit"),
          "eps": (ltm.get("net_income") / sh0) if ltm.get("net_income") is not None and sh0 else None,
          "cfps": None, "bvps": (ltm.get("equity") / sh0) if ltm.get("equity") and sh0 else None}
    if ltm.get("fcff") is not None and sh0:     # LTM free cash flow to equity, same basis as the forecast
        ati = (ltm.get("debt") or 0.0) * (result.capital.get("kd_after") or 0.0)
        m0["cfps"] = (ltm["fcff"] - ati) / sh0
    out = []
    for i in range(n):
        t = i + 1          # FY i+1 ends d + i years after LTM: (1-d) of model year i, d of model year i+1
        if t > len(fc):
            break
        prev = m0 if i == 0 else fc[i - 1]
        cur = fc[t - 1]
        row = {"label": f"FY{base_year + k + i}", "end": _add_years(fye, i), "weight_in_year": d}
        for key in ("revenue", "ebit", "eps", "cfps"):
            a_, b_ = prev.get(key), cur.get(key)
            row[key] = None if b_ is None or (a_ is None and d < 0.999) else (b_ if d >= 0.999 else (1 - d) * a_ + d * b_)
        a_, b_ = prev.get("bvps"), cur.get("bvps")
        row["bvps"] = None if b_ is None else (b_ if a_ is None else a_ + (b_ - a_) * d)
        out.append(row)
    return out


def consensus_vs(mine: list[dict], cons: dict, materiality: float = 0.05) -> list[dict]:
    """% difference of your FY figures from consensus; `flag` when it's at or past your materiality."""
    rows = []
    for r in mine:
        c = cons.get(r["label"]) or {}
        row = {"label": r["label"]}
        for key in ("revenue", "eps", "cfps", "bvps"):
            y, cv = r.get(key), c.get(key)
            diff = (y / cv - 1) if y is not None and cv not in (None, 0) and cv > 0 else None
            row[key] = {"yours": y, "consensus": cv, "diff": diff,
                        "flag": diff is not None and abs(diff) >= materiality}
        rows.append(row)
    return rows


def _three_stage(yr10: dict, df10: float, act: dict, wacc: float, mtax: float, g_term: float, ltm: dict,
                 shares, price, pv1: float, notes: list[str]) -> dict:
    n = min(max(int(act.get("fade_years") or 0), 0), MAX_FADE)
    g2 = act.get("fade_growth") or 0.0
    rs, re_ = act.get("ronic_start"), act.get("ronic_end")
    if rs is None:
        rs = wacc
    if re_ is None:
        re_ = wacc
    rows, rev, df, pv2 = [], yr10["revenue"], df10, 0.0
    nopat = yr10["nopat"]
    clipped = False
    for k in range(1, n + 1):
        rev = rev * (1 + g2)
        nopat = rev * act["margin_target"] * (1 - mtax)
        ronic = rs + (re_ - rs) * k / n
        if ronic <= 0.01:
            ronic, clipped = 0.01, True
        reinv = nopat * g2 / ronic
        fcff = nopat - reinv
        df = df / (1 + wacc)
        pv2 += fcff * df
        rows.append({"label": f"Yr {10 + k}", "revenue": rev, "growth": g2, "nopat": nopat, "ronic": ronic,
                     "reinvest": reinv, "fcff": fcff, "df": df, "pv": fcff * df})
    if clipped:
        notes.append("Stage 2: return on new capital floored at 1% (at or below zero, any growth needs infinite capital).")
    if n == 0:   # straight to stage 3 from yr 10, at the marginal tax rate and target margin
        nopat = yr10["revenue"] * act["margin_target"] * (1 - mtax)
    nopat_next = nopat * (1 + g_term)
    out = {"years": n, "rows": rows, "pv1": pv1, "pv2": pv2, "nopat_next": nopat_next, "ev": None,
           "equity": None, "value_per_share": None, "upside": None, "pct_beyond": None}
    if wacc <= 0:
        return out
    tv3 = nopat_next / wacc
    pv3 = tv3 * df
    ev = pv1 + pv2 + pv3
    equity = ev - ltm["debt"] + ltm["cash"]
    vps = equity / shares if shares else None
    out.update(tv3=tv3, pv3=pv3, ev=ev, equity=equity, value_per_share=vps,
               upside=(vps / price - 1) if vps and price else None,
               pct={1: pv1 / ev, 2: pv2 / ev, 3: pv3 / ev} if ev else None,
               pct_beyond=(pv2 + pv3) / ev if ev else None)
    return out


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # Feb 29
        return d.replace(year=d.year + n, day=28)
