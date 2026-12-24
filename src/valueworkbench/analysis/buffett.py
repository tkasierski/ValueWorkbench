"""Buffett Style: owner earnings and what they're worth.

Mirrors the 'Buffett Style' tab of first_pass_model.xlsx, with one deliberate
change you asked for: maintenance capex = total capex (incl. cash acquisitions)
minus estimated growth capex. The old tab treated all reported capex as
maintenance. Both methods are shown so you can compare.

Per year:
  Net income
  - nonrecurring gains (your input, default 0)
  + cash effect of working-capital changes
  + D&A
  - additional working-capital requirements (your input, default 0)
  = "Buffett's operating cash flow"
  - maintenance capex
  = owner earnings

Growth capex (asset-intensity method, the template's guide):
  asset intensity = net PP&E (+ operating-lease ROU assets if chosen) / sales
  growth capex    = recent average intensity x change in sales
  maintenance     = total capex - growth capex, floored at 0 (flagged when it floors)
Alternatives shown alongside: D&A as maintenance, and reported PP&E capex only.

Valuation (in-place, normalized):
  normalized OE = average owner earnings over the window (default: last 5 FY + LTM)
  value/share   = OE x (1 + g) / (r - g) / diluted shares
  r is the risk-free rate (your assumption cell; change it any time)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..edgar.statements import StatementSet

MAINT_METHODS = {
    "asset_intensity": "Total capex - growth capex (asset intensity)",
    "da": "D&A as maintenance capex",
    "reported_ppe": "Reported PP&E capex only (old template)",
}


@dataclass
class BuffettAssumptions:
    discount_rate: float = 0.05        # risk-free rate, per your template; edit freely
    growth: float = 0.025              # inflationary growth
    required_mos: float = 0.20
    window: int = 6                    # periods averaged for normalized OE (incl. LTM)
    intensity_window: int = 7          # periods averaged for asset intensity (incl. LTM)
    include_rou_in_assets: bool = True  # template's PP&E included lease ROU assets
    maint_method: str = "asset_intensity"
    downside_haircut: float = 0.25
    price: float | None = None
    # Per-period inputs keyed by period label, e.g. {"FY2023": 12.5e6}
    nonrecurring: dict[str, float] = field(default_factory=dict)
    extra_wc: dict[str, float] = field(default_factory=dict)
    growth_capex_override: dict[str, float] = field(default_factory=dict)
    oe_override: dict[str, float] = field(default_factory=dict)   # your own owner-earnings figure
    maint_override: dict[str, float] = field(default_factory=dict)  # your own maintenance capex by period
    # Which owner earnings go into the perpetuity: "average" (last N periods), "min10" (lowest of
    # the last 10 fiscal years) or "yours" (oe_yours, $)
    oe_basis: str = "average"
    oe_yours: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "BuffettAssumptions":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


@dataclass
class YearRow:
    period: str
    sales: float | None
    sales_growth: float | None
    net_income: float | None
    nonrecurring: float
    wc_cash_effect: float | None
    da: float | None
    extra_wc: float
    buffett_ocf: float | None
    capex_ppe: float | None
    acquisitions: float | None
    total_capex: float | None
    asset_base: float | None
    asset_intensity: float | None
    growth_capex: float | None
    maint_capex: float | None
    maint_alt: dict[str, float | None]
    owner_earnings: float | None
    flags: list[str] = field(default_factory=list)
    oe_growth: float | None = None          # vs the prior fiscal year (LTM: vs last FY)
    oe_computed: float | None = None        # before your override


@dataclass
class BuffettResult:
    rows: list[YearRow]
    normalized_oe: float | None
    window_periods: list[str]
    avg_intensity: float | None
    shares: float | None
    value_per_share: float | None
    price: float | None
    margin_of_safety: float | None
    buy_price: float | None
    upside: float | None
    pvgo_pct_price: float | None
    pvgo_pct_buy: float | None
    oe_yield_price: float | None
    expected_return_price: float | None
    downside: list[tuple[str, float | None, float | None, str]]
    sensitivity: dict  # {"rates": [...], "growths": [...], "values": [[...]]}
    notes: list[str]
    oe_history: dict = field(default_factory=dict)   # {3/5/7/10: {"avg", "cagr", "n"}} over fiscal years


def _v(st: StatementSet, key: str, period: str):
    return st.value(key, period)


def _sub(a, b):
    return None if a is None or b is None else a - b


def compute(st: StatementSet, a: BuffettAssumptions) -> BuffettResult:
    periods = [p.label for p in st.periods]
    notes: list[str] = []
    rows: list[YearRow] = []

    # Asset intensity per period, then the recent average.
    intens = {}
    for p in periods:
        sales = _v(st, "Revenue", p)
        ppe = _v(st, "NetPPE", p)
        rou = _v(st, "OperatingLeaseROU", p) if a.include_rou_in_assets else 0.0
        base = None if ppe is None else ppe + (rou or 0.0)
        intens[p] = (base, (base / sales) if (base is not None and sales) else None)
    recent = [intens[p][1] for p in periods[-a.intensity_window:] if intens[p][1] is not None]
    avg_int = sum(recent) / len(recent) if recent else None
    if avg_int is None:
        notes.append("No net PP&E filed, so growth capex can't be estimated from asset intensity.")

    prior = st.prior_fy(periods[0]) if periods else None
    prev_sales = _v(st, "Revenue", prior) if prior else None
    last_fy = None
    for i, p in enumerate(periods):
        sales = _v(st, "Revenue", p)
        # LTM change in sales is measured against the last fiscal year
        base_prev = prev_sales
        growth = (sales / base_prev - 1) if (sales is not None and base_prev) else None
        ni = _v(st, "NetIncome", p)
        nonrec = a.nonrecurring.get(p, 0.0)
        wc = _v(st, "WCCashEffect", p)
        da = _v(st, "DA", p)
        extra = a.extra_wc.get(p, 0.0)
        bocf = None if ni is None or da is None else ni - nonrec + (wc or 0.0) + da - extra
        capex = _v(st, "Capex", p)
        acq = _v(st, "Acquisitions", p)
        total = None if capex is None else capex + (acq or 0.0)
        base, inten = intens[p]
        flags = []
        if wc is None and ni is not None:
            flags.append("No working-capital change lines mapped; treated as 0.")

        if p in a.growth_capex_override:
            gcap = a.growth_capex_override[p]
            flags.append("Growth capex is your input.")
        elif avg_int is not None and sales is not None and base_prev is not None:
            gcap = avg_int * (sales - base_prev)
        else:
            gcap = None

        alt = {
            "asset_intensity": None if total is None or gcap is None else max(total - max(gcap, 0.0), 0.0),
            "da": da,
            "reported_ppe": capex,
        }
        if total is not None and gcap is not None and gcap > total:
            flags.append(f"Estimated growth capex ({gcap / 1e6:,.1f}mm) exceeds total capex "
                         f"({total / 1e6:,.1f}mm); maintenance floored at 0. Growth may be acquired or leased.")
        maint = alt.get(a.maint_method)
        if p in a.maint_override:
            maint = a.maint_override[p]
            flags.append("Maintenance capex is your figure.")
        oe = None if bocf is None or maint is None else bocf - maint
        computed = oe
        if p in a.oe_override:
            oe = a.oe_override[p]
            flags.append("Owner earnings are your figure.")
        prev_oe = next((x.owner_earnings for x in reversed(rows) if x.period == last_fy), None) if rows else None
        oe_g = (oe / prev_oe - 1) if (oe is not None and prev_oe and prev_oe > 0) else None
        rows.append(YearRow(p, sales, growth, ni, nonrec, wc, da, extra, bocf, capex, acq, total, base, inten,
                            gcap, maint, alt, oe, flags, oe_g, computed))
        if st.periods[i].kind == "FY":
            prev_sales = sales
            last_fy = p

    fy_oe = [x.owner_earnings for x, per in zip(rows, st.periods) if per.kind == "FY"]
    oe_hist = {}
    for n in (3, 5, 7, 10):
        if len(fy_oe) >= n:
            span = fy_oe[-n:]
            got = [v for v in span if v is not None]
            first, last_v = span[0], span[-1]
            cagr = ((last_v / first) ** (1 / (n - 1)) - 1) if (first and last_v and first > 0 and last_v > 0) else None
            sm = None   # smoothed: 3-year average at each end (lumpy owner earnings), centres n-3 years apart
            if n >= 5:
                a3, b3 = span[:3], span[-3:]
                if all(v is not None for v in a3 + b3):
                    fa, lb = sum(a3) / 3, sum(b3) / 3
                    sm = (lb / fa) ** (1 / (n - 3)) - 1 if fa > 0 and lb > 0 else None
            why = "" if cagr is not None else ("start or end year is zero or negative" if first is not None and
                                               last_v is not None else "a year is missing")
            oe_hist[n] = {"avg": sum(got) / len(got) if got else None, "cagr": cagr, "cagr_smooth": sm,
                          "n": len(got), "why": why}
    window = [r for r in rows[-a.window:] if r.owner_earnings is not None]
    norm = sum(r.owner_earnings for r in window) / len(window) if window else None
    if a.oe_basis == "average" and len(window) < a.window:
        notes.append(f"Normalized owner earnings use {len(window)} of {a.window} periods (others missing).")
    if a.oe_basis == "min10":
        fy_rows = [x for x, per in zip(rows, st.periods) if per.kind == "FY"][-10:]
        got = [x for x in fy_rows if x.owner_earnings is not None]
        if got:
            low = min(got, key=lambda x: x.owner_earnings)
            norm, window = low.owner_earnings, [low]
            notes.append(f"Perpetuity uses the lowest owner earnings of the last {len(fy_rows)} fiscal years "
                         f"({low.period}).")
        else:
            norm, window = None, []
    elif a.oe_basis == "yours":
        norm, window = a.oe_yours, []
        if a.oe_yours is None:
            notes.append("Type your owner-earnings figure for the perpetuity.")

    last = periods[-1] if periods else None
    shares = _v(st, "DilutedShares", last) if last else None
    r, g = a.discount_rate, a.growth
    price = a.price

    def value(oe, rate, gr):
        if oe is None or not shares or rate <= gr:
            return None
        return oe * (1 + gr) / (rate - gr) / shares

    iv = value(norm, r, g)
    if r <= g:
        notes.append("Discount rate must exceed growth.")
    mos = (1 - price / iv) if (iv and price) else None
    buy = iv * (1 - a.required_mos) if iv else None
    upside = (iv - price) / price if (iv and price) else None
    no_growth = (norm / r / shares) if (norm is not None and shares and r > 0) else None
    pvgo_p = (1 - no_growth / price) if (no_growth is not None and price) else None
    pvgo_b = (1 - no_growth / buy) if (no_growth is not None and buy) else None
    oe_yield = (norm * (1 + g) / (price * shares)) if (norm is not None and price and shares) else None
    exp_ret = (oe_yield + g) if oe_yield is not None else None

    h = a.downside_haircut
    cut = None if norm is None else norm * (1 - h)
    downside = []
    for name, val, desc in [
        # Same as the template: no (1 + g) step-up in the downside cases.
        ('"Pretty bad"', (cut / (r - g) / shares) if (cut is not None and shares and r > g) else None,
         f"{h:.0%} hit to normalized earnings, inflationary growth"),
        ('"Something breaks"', value(cut, r, 0.0), f"{h:.0%} hit to normalized earnings, no growth"),
        ('"Nightmare"', value(cut, r + g, 0.0) if cut is not None else None,
         f"{h:.0%} hit to normalized earnings, terminal inflationary decline"),
    ]:
        loss = (val - price) / price if (val is not None and price) else None
        downside.append((name, val, loss, desc))

    rates = [round(r + d, 6) for d in (-0.005, -0.0025, 0.0, 0.0025, 0.005)]
    growths = [round(g + d, 6) for d in (-0.005, -0.0025, 0.0, 0.0025, 0.005)]
    grid = [[value(norm, rr, gg) for gg in growths] for rr in rates]

    return BuffettResult(rows, norm, [x.period for x in window], avg_int, shares, iv, price, mos, buy, upside,
                         pvgo_p, pvgo_b, oe_yield, exp_ret, downside,
                         {"rates": rates, "growths": growths, "values": grid}, notes, oe_hist)
