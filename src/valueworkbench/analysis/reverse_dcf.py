"""REVERSE DCF: what the price says the market expects. Multi-stage, anchored on consensus.

Not a Gordon backsolve: one perpetuity formula on today's cash flow hides everything. Here the
near years are pinned to consensus and the price is used to solve for ONE thing you pick,
holding the rest at what you set:

  Stage 1  yrs 1-2   consensus: yr 1 revenue = NTM consensus, yr 2 grows at next FY / current FY.
                     NOPAT = consensus EPS x shares + after-tax interest on today's debt.
  Stage 2  H years   revenue grows at g2, NOPAT margin held at m2 (default: consensus yr-2 margin).
                     This is the competitive advantage period: the years excess growth lasts.
  Stage 3  5 years   growth fades in a straight line from g2 to terminal g.
  Terminal           NOPAT x (1 - g / terminal ROIC) / (WACC - g). Terminal ROIC defaults to WACC:
                     after the advantage period, growth creates no value (the market-implied CAP view).
                     When solving for terminal growth it defaults to your Model's terminal ROIC instead,
                     since at ROIC = WACC terminal growth is worth nothing either way.
  Reinvestment       change in revenue / sales-to-capital (from your Model) in stages 1-3.
Discounted at the Model's WACC; equity = EV - debt + cash, same bridge as the Model.

Solve for (pick one): H (implied advantage period, years), g2 (implied growth), m2 (implied
margin), or terminal g. Each is found by bisection: the value is monotonic in each of them.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

FADE_YEARS = 5
TARGETS = {"H": "Advantage period (years)", "g2": "Stage 2 revenue growth", "m2": "Stage 2 NOPAT margin",
           "g_term": "Terminal growth"}
BOUNDS = {"H": (0.0, 60.0), "g2": (-0.20, 0.60), "m2": (-0.10, 0.80), "g_term": (-0.03, 0.08)}


@dataclass
class RdcfInputs:
    target: str = "H"
    H: float = 10.0
    g2: float | None = None          # None = consensus yr-2 growth
    m2: float | None = None          # None = consensus yr-2 NOPAT margin
    g_term: float = 0.03
    roic_term: float | None = None   # None = WACC (no value from growth after the CAP)
    sc: float | None = None          # None = Model's yrs 1-5 sales-to-capital

    def body(self) -> dict:
        return asdict(self)

    @classmethod
    def from_body(cls, b: dict | None) -> "RdcfInputs":
        b = b or {}
        return cls(**{k: v for k, v in b.items() if k in cls.__dataclass_fields__})


def anchors(model_result, md, ntm_w) -> dict:
    """Base numbers from the Model (LTM, WACC, bridge) and consensus (yrs 1-2)."""
    h = model_result.history
    ltm = next((r for r in h if r["kind"] == "LTM"), h[-1])
    cap, val = model_result.capital, model_result.valuation
    act = {d.key: d.active for d in model_result.drivers}
    shares = ltm["shares"]
    a = {"ltm_label": ltm["label"], "revenue0": ltm["revenue"], "nopat0": ltm["nopat"], "ic0": ltm["ic"],
         "debt": ltm["debt"], "cash": ltm["cash"], "shares": shares, "wacc": cap["wacc"],
         "kd_after": cap["kd_after"], "sc": act.get("sc_y1_5"), "price": val.get("price"),
         "model_vps": val.get("value_per_share"), "model_g25": act.get("growth_y2_5"),
         "model_margin": act.get("margin_target"), "marginal_tax": cap["marginal_tax"],
         "model_g_term": act.get("terminal_growth"), "model_roic_term": act.get("terminal_roic"), "notes": []}
    cur, nxt = (md.current_fy, md.next_fy) if md else (None, None)
    w = ntm_w
    ati = (ltm["debt"] or 0) * cap["kd_after"]
    if cur and nxt and cur.revenue and nxt.revenue and cur.eps is not None and nxt.eps is not None and w is not None and shares:
        rev1 = w * cur.revenue + (1 - w) * nxt.revenue
        eps1 = w * cur.eps + (1 - w) * nxt.eps
        g_yr2 = nxt.revenue / cur.revenue - 1
        rev2 = rev1 * (1 + g_yr2)
        # yr-2 EPS: next FY EPS grown by the same blend step, so yr 2 stays twelve months past yr 1
        eps_step = (nxt.eps / cur.eps) if cur.eps and cur.eps > 0 and nxt.eps > 0 else 1 + g_yr2
        eps2 = eps1 * eps_step
        a.update(source="consensus", rev1=rev1, rev2=rev2, g1=rev1 / ltm["revenue"] - 1, g2_cons=g_yr2,
                 nopat1=eps1 * shares + ati, nopat2=eps2 * shares + ati, eps1=eps1, eps2=eps2,
                 analysts=cur.analysts)
    else:
        f = model_result.forecast
        a.update(source="model", rev1=f[0]["revenue"], rev2=f[1]["revenue"], g1=f[0]["growth"], g2_cons=f[1]["growth"],
                 nopat1=f[0]["nopat"], nopat2=f[1]["nopat"], eps1=None, eps2=None, analysts=None)
        a["notes"].append("No consensus estimates: years 1-2 come from your Model instead.")
    a["m2_cons"] = a["nopat2"] / a["rev2"] if a["rev2"] else None
    if a["price"] and shares:
        a["mcap"] = a["price"] * shares
        a["ev_target"] = a["mcap"] + (a["debt"] or 0) - (a["cash"] or 0)
    else:
        a["mcap"] = a["ev_target"] = None
        a["notes"].append("No price: nothing to reverse-engineer.")
    return a


def _resolved(a: dict, inp: RdcfInputs) -> dict:
    roic = inp.roic_term
    if roic is None:
        # Solving for terminal growth only means something if growth earns more than WACC after the CAP.
        roic = (a.get("model_roic_term") or a["wacc"]) if inp.target == "g_term" else a["wacc"]
    return {"H": inp.H, "g2": a["g2_cons"] if inp.g2 is None else inp.g2,
            "m2": a["m2_cons"] if inp.m2 is None else inp.m2, "g_term": inp.g_term,
            "roic_term": roic,
            "sc": a["sc"] if inp.sc is None else inp.sc}


def project(a: dict, p: dict) -> dict:
    """Value for one parameter set. H is whole years here; solve() interpolates between them."""
    wacc, sc = a["wacc"], p["sc"]
    rows = []
    prev_rev, df, pv = a["revenue0"], 1.0, 0.0

    def add(stage, rev, nopat):
        nonlocal prev_rev, df, pv
        reinv = (rev - prev_rev) / sc if sc else 0.0
        fcff = nopat - reinv
        df /= (1 + wacc)
        pv += fcff * df
        rows.append({"t": len(rows) + 1, "stage": stage, "revenue": rev, "growth": rev / prev_rev - 1 if prev_rev else None,
                     "nopat": nopat, "margin": nopat / rev if rev else None, "reinvest": reinv, "fcff": fcff,
                     "df": df, "pv": fcff * df})
        prev_rev = rev

    add("1 consensus", a["rev1"], a["nopat1"])
    add("1 consensus", a["rev2"], a["nopat2"])
    for _ in range(int(round(p["H"]))):
        rev = prev_rev * (1 + p["g2"])
        add("2 advantage", rev, rev * p["m2"])
    for k in range(1, FADE_YEARS + 1):
        g = p["g2"] - (p["g2"] - p["g_term"]) * k / FADE_YEARS
        rev = prev_rev * (1 + g)
        add("3 fade", rev, rev * p["m2"])
    g = p["g_term"]
    nopat_T = prev_rev * (1 + g) * p["m2"]
    ok = wacc > g and p["roic_term"] > 0
    tv = nopat_T * (1 - g / p["roic_term"]) / (wacc - g) if ok else math.nan
    ev = pv + tv * df
    eq = ev - (a["debt"] or 0) + (a["cash"] or 0)
    return {"rows": rows, "pv_explicit": pv, "tv": tv, "pv_tv": tv * df, "ev": ev, "equity": eq,
            "vps": eq / a["shares"] if a["shares"] else None, "tv_pct": (tv * df / ev) if ev else None, "ok": ok}


def solve(a: dict, inp: RdcfInputs, tol: float = 1e-7) -> dict:
    """{'value': implied value of the target, 'params', 'projection', 'status'}"""
    p = _resolved(a, inp)
    tgt = inp.target
    if a.get("ev_target") is None or None in (p["g2"], p["m2"], p["sc"]):
        return {"value": None, "params": p, "projection": None, "status": "Missing inputs (price, consensus or "
                "sales-to-capital)."}
    lo, hi = BOUNDS[tgt]
    if tgt == "g_term":
        hi = min(hi, a["wacc"] - 0.002)

    def f(x):
        if tgt == "H":     # whole years, straight-line between them
            lo_h = math.floor(x)
            e0 = project(a, dict(p, H=lo_h))["ev"]
            e1 = project(a, dict(p, H=lo_h + 1))["ev"] if x > lo_h else e0
            return e0 + (e1 - e0) * (x - lo_h) - a["ev_target"]
        return project(a, dict(p, **{tgt: x}))["ev"] - a["ev_target"]

    flo, fhi = f(lo), f(hi)
    if any(math.isnan(v) for v in (flo, fhi)):
        return {"value": None, "params": p, "projection": None, "status": "Terminal value undefined (WACC <= g)."}
    if flo > 0 and fhi > 0:
        x, status = lo, f"Even {TARGETS[tgt].lower()} at its floor ({_show(tgt, lo)}) gives more than the price: " \
                        "the market is pricing in less than the near years already deliver."
    elif flo < 0 and fhi < 0:
        x, status = hi, f"Even {TARGETS[tgt].lower()} at its cap ({_show(tgt, hi)}) can't reach the price."
    else:
        for _ in range(200):
            mid = (lo + hi) / 2
            if (f(mid) > 0) == (fhi > 0):
                hi = mid
            else:
                lo = mid
            if hi - lo < tol:
                break
        x, status = (lo + hi) / 2, "ok"
    q = dict(p, **{tgt: x})
    return {"value": x, "params": q, "projection": project(a, q), "status": status}


def _show(tgt, x):
    return f"{x:.1f} yrs" if tgt == "H" else f"{x:.1%}"


def grid(a: dict, inp: RdcfInputs, hs=(0, 5, 10, 15, 20, 25), gs=None) -> dict:
    """Value per share for advantage period (rows) x stage-2 growth (cols), other inputs as set."""
    p = _resolved(a, inp)
    if None in (p["g2"], p["m2"], p["sc"]):
        return {"hs": [], "gs": [], "vps": []}
    base = p["g2"]
    gs = gs or sorted({round(base + d, 4) for d in (-0.04, -0.02, 0.0, 0.02, 0.04)})
    vps = [[project(a, dict(p, H=h, g2=g))["vps"] for g in gs] for h in hs]
    return {"hs": list(hs), "gs": gs, "vps": vps}


def history_context(model_result) -> dict:
    """His company's own record, to judge whether the implied numbers are plausible."""
    fys = [r for r in model_result.history if r["kind"] == "FY" and r["revenue"]]
    out = {}
    for n in (3, 5, 10):
        if len(fys) > n:
            out[f"rev_cagr_{n}"] = (fys[-1]["revenue"] / fys[-1 - n]["revenue"]) ** (1 / n) - 1
    m = [r["nopat"] / r["revenue"] for r in fys[-5:] if r.get("nopat") is not None]
    out["nopat_margin_5y"] = sum(m) / len(m) if m else None
    out["nopat_margin_max"] = max(m) if m else None
    return out
