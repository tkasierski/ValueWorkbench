"""MANAGEMENT tab: the record, computed; the judgment, yours. Spec: docs/specs/management-tab-spec.md.

Also the "capital allocation track record" from the backlog (merged here).

Computed from filings:
  where the cash went (CFO vs maintenance / growth capex, M&A, buybacks, dividends, debt change)
  acquisition scorecard (M&A spend vs later impairments; goodwill as % of assets)
  buyback quality (average price paid vs that year's trading range)
  stock comp materiality and net dilution (gross shares issued vs bought back)
  recurring "one-time" charges (restructuring, impairments)
  8-K flags: executive departures (5.02), auditor changes (4.01), non-reliance / restatements (4.02),
  late filings (NT 10-K / NT 10-Q)
Named-executive pay is typed in from the proxy (the Summary Compensation Table isn't XBRL-tagged).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from ..edgar.statements import StatementSet

# Your grades (0-5 each, or not graded), grouped into pillars for the summary score. The first four keys are
# the original four grades, so old saved assessments load unchanged. Akre: integrity, talent, owner orientation;
# Klarman: alignment, honesty, capital allocation skill.
PILLARS = [("capital_alloc", "Capital allocation", 30), ("candor_comm", "Candor & communication", 20),
           ("alignment_pay", "Alignment & pay", 20), ("execution", "Operating execution", 15),
           ("integrity", "Integrity", 15)]
CRITERIA = [  # (key, pillar, label, what to look at)
    ("capital", "capital_alloc", "Capital allocation skill",
     "Reinvestment and M&A record: incremental ROIC, impairments vs what was paid."),
    ("payout", "capital_alloc", "Buybacks and dividends discipline",
     "Buy back below value, not at highs; dividends sized to the business."),
    ("prudence", "capital_alloc", "Balance-sheet prudence",
     "Leverage kept where a bad year can't force their hand."),
    ("candor", "candor_comm", "Honesty and candor",
     "Letters and calls: own mistakes, give bad news plainly. Salesperson or partner?"),
    ("guidance", "candor_comm", "Promises kept / guidance record",
     "What they said ~5 years ago vs what happened. Sandbag, hit, or overpromise?"),
    ("alignment", "alignment_pay", "Alignment through pay",
     "Pay metrics (per-share value, ROIC) vs EPS / adjusted EBITDA; materiality vs NI and FCF."),
    ("owner", "alignment_pay", "Owner orientation",
     "Insider ownership, founder mindset, governance that treats minority owners fairly."),
    ("dilution", "alignment_pay", "Stock comp and dilution restraint",
     "Net share count; how much of the buyback just offsets comp."),
    ("operating", "execution", "Operating execution",
     "Margins, share and returns vs peers; do they hit their own plans?"),
    ("talent", "execution", "Talent and succession depth",
     "Bench strength, CFO turnover, culture."),
    ("integrity_grade", "integrity", "Integrity and character",
     "Related-party dealings, promotional behaviour, how they treat staff, customers, regulators."),
    ("accounting", "integrity", "Accounting conservatism",
     "GAAP vs their 'adjusted' metric, recurring 'one-time' charges, restatements, auditor changes."),
]
GRADES = [(k, label) for k, _p, label, _h in CRITERIA]
PILLAR_OF = {k: p for k, p, _l, _h in CRITERIA}
CONF = ["High", "Medium", "Low"]
BANDS = [(85, "Exceptional"), (70, "Good"), (50, "Average"), (30, "Weak"), (0, "Poor")]
ITEM_FLAGS = {"5.02": "Director / officer departure or appointment", "4.01": "Auditor change",
              "4.02": "Non-reliance on past financials (restatement)", "2.06": "Material impairment",
              "2.05": "Exit / restructuring costs", "2.01": "Acquisition or disposition completed"}
NEO_FIELDS = [("year", "Year"), ("name", "Executive"), ("salary", "Salary"), ("bonus", "Bonus"),
              ("stock", "Stock awards"), ("options", "Option awards"), ("nonequity", "Non-equity incentive"),
              ("pension", "Pension change"), ("other", "All other"), ("total", "Total")]
GOV_FIELDS = [("insider_pct", "Insider ownership (% of shares)"), ("founder", "Founder-led / tenure"),
              ("dual_class", "Dual-class shares?"), ("staggered", "Staggered board?"),
              ("independence", "Board independence"), ("related", "Related-party transactions"),
              ("say_on_pay", "Say-on-pay support (latest %)"), ("metrics", "Bonus / LTIP metrics"),
              ("adjusted", "Own 'adjusted' metric vs GAAP"), ("policies", "Clawback / ownership guidelines / hedging ban")]


def blank() -> dict:
    return {"grades": {k: {"grade": None, "note": "", "conf": "Medium"} for k, _ in GRADES}, "verdict": "", "neo": [],
            "gov": {k: "" for k, _ in GOV_FIELDS}, "candor_log": "", "guidance_log": "",
            "weights": {p: w for p, _l, w in PILLARS}, "red_flag": {"on": False, "note": ""}}


def normalize(body: dict | None) -> dict:
    out = blank()
    for k, v in (body or {}).items():
        if k == "grades":
            for g, d in (v or {}).items():
                if g in out["grades"]:
                    out["grades"][g].update(d or {})
        elif k in ("gov", "weights", "red_flag"):
            out[k].update(v or {})
        elif k in out:
            out[k] = v
    return out


def _v(st, k, lab):
    return st.value(k, lab)


def cash_uses(st: StatementSet, buffett=None, years: int = 10) -> list[dict]:
    """Per fiscal year. Maintenance / growth capex come from Buffett Style when available."""
    maint = {}
    if buffett is not None:
        for r in buffett.rows:
            if r.maint_capex is not None and r.total_capex is not None:
                # Your Buffett Style rule: maintenance comes out of total capex INCLUDING acquisitions.
                maint[r.period] = (r.maint_capex, max(r.total_capex - r.maint_capex, 0.0))
    out = []
    for lab in st.fy_labels(include_lookback=False)[-years:]:
        prior = st.prior_fy(lab)
        d0, d1 = (_v(st, "TotalDebt", prior) if prior else None), _v(st, "TotalDebt", lab)
        capex = _v(st, "Capex", lab)
        m, g = maint.get(lab, (None, None))
        out.append({"label": lab, "cfo": _v(st, "CFO", lab), "capex": capex, "maint": m, "growth": g,
                    "acq": _v(st, "Acquisitions", lab) or 0.0, "buybacks": _v(st, "Buybacks", lab) or 0.0,
                    "dividends": _v(st, "Dividends", lab) or 0.0,
                    "debt_change": (d1 or 0.0) - (d0 or 0.0) if d0 is not None or d1 is not None else None})
    return out


def acquisitions(st: StatementSet) -> dict:
    fys = st.fy_labels(include_lookback=False)
    spend = sum(_v(st, "Acquisitions", l) or 0 for l in fys)
    imp = sum((_v(st, "GoodwillImpairment", l) or 0) + (_v(st, "IntangibleImpairment", l) or 0) for l in fys)
    gw = [(l, _v(st, "Goodwill", l) / _v(st, "Assets", l) if _v(st, "Goodwill", l) is not None and _v(st, "Assets", l)
           else None) for l in fys]
    return {"spend": spend, "impairments": imp, "impaired_pct": imp / spend if spend else None,
            "goodwill_pct": gw, "years": len(fys)}


def _year_prices(md, start: date, end: date):
    """(as traded, split-adjusted) daily closes for the fiscal year, only when the price history covers the
    whole year (it is 10 years long, so the oldest fiscal year is usually only partly covered)."""
    if md is None or not md.raw_daily:
        return None
    days = sorted(d for d in md.raw_daily if start.isoformat() < d <= end.isoformat())
    if not days or date.fromisoformat(days[0]) > start + timedelta(days=20) \
            or date.fromisoformat(days[-1]) < end - timedelta(days=12):
        return None

    def factor(d):
        f = 1.0
        for sd, ratio in (md.splits or {}).items():
            if sd > d and ratio:
                f *= ratio
        return f
    # Yahoo's closes are already split-adjusted (today's basis); as traded = adjusted x later splits
    adj = [md.raw_daily[d] for d in days]
    raw = [md.raw_daily[d] * factor(d) for d in days]
    return raw, adj


# The tagged count can't be the shares bought if it implies a price this far outside the year's range.
IMPLAUSIBLE_HI, IMPLAUSIBLE_LO = 1.3, 0.7


def buyback_quality(st: StatementSet, md=None) -> list[dict]:
    """Average price paid = $ spent / shares repurchased, vs that fiscal year's trading range.
    The range is put on the same share basis as the reported count (later 10-Ks restate for splits).

    Some companies tag a different count under the repurchase tags (ZTS's TreasuryStockSharesAcquired is about
    a quarter of the shares it bought: $300mm / 1.7mm = $175 a share in a $40-54 year). When the implied price
    is far outside the range in most years that can be checked, the count is treated as unreliable for every
    year: shares are then estimated at the year's average price and no average price paid is shown."""
    out = []
    for p in [p for p in st.periods if p.kind == "FY"]:
        spent, n = _v(st, "Buybacks", p.label), _v(st, "SharesRepurchased", p.label)
        if not spent or not n or n <= 0:
            continue
        paid = spent / n
        lo = hi = avg = None
        basis = ""
        start = date(p.end.year - 1, p.end.month, min(p.end.day, 28))
        px = _year_prices(md, start, p.end.date())
        if px:
            raw, adj = px
            mid = lambda xs: (min(xs) + max(xs)) / 2
            use = adj if abs(math.log(paid / mid(adj))) < abs(math.log(paid / mid(raw))) else raw
            basis = "split-adjusted" if use is adj and adj != raw else "as traded"
            lo, hi, avg = min(use), max(use), sum(use) / len(use)
        elif md is not None and md.raw_daily:
            basis = f"price history starts {min(md.raw_daily)}: no full-year range"
        ok = None if hi is None else IMPLAUSIBLE_LO * lo <= paid <= IMPLAUSIBLE_HI * hi
        out.append({"label": p.label, "spent": spent, "shares": n, "reported_shares": n, "paid": paid,
                    "low": lo, "high": hi, "avg": avg, "basis": basis, "count_ok": ok, "estimated": False,
                    "detail": ""})
    checked = [b for b in out if b["count_ok"] is not None]
    series_bad = len(checked) >= 2 and sum(1 for b in checked if not b["count_ok"]) > len(checked) / 2
    for b in out:
        bad = b["count_ok"] is False or (series_bad and b["count_ok"] is None)
        if bad:
            b["count_ok"] = False
            implied = b["paid"]
            b["paid"] = None
            b["shares"] = b["spent"] / b["avg"] if b["avg"] else None
            b["estimated"] = b["shares"] is not None
            rng = f" vs a ${b['low']:,.0f}-{b['high']:,.0f} range" if b["high"] else ""
            b["flag"] = (f"Tagged count implies ${implied:,.0f}/share: not the shares bought; "
                         + ("estimated at the year's average price" if b["estimated"] else "no full-year prices to estimate"))
            b["detail"] = (f"The tagged count ({b['reported_shares'] / 1e6:,.1f}mm) implies ${implied:,.2f} a share{rng}"
                           + ("" if b["high"] else " (and in most other years it is far outside the year's range)")
                           + ". It can't be the shares bought: often it is the count net of shares reissued to "
                           "employees, or only one programme. "
                           + (f"Estimated ~{b['shares'] / 1e6:,.1f}mm at the year's average price."
                              if b["estimated"] else "No full-year price history to estimate from."))
            b["position"] = None
            continue
        pos = (b["paid"] - b["low"]) / (b["high"] - b["low"]) if b["low"] is not None and b["high"] and \
            b["high"] > b["low"] else None
        b["position"] = pos
        b["flag"] = ("Paid above the year's high: the $ likely includes other payments (e.g. tax withholding)"
                     if pos is not None and pos > 1.02 else
                     "Paid below the year's low: check the count and the $" if pos is not None and pos < -0.02 else
                     "Bought near the year's high" if pos is not None and pos > 0.75 else "")
    return out


def dilution(st: StatementSet, buybacks: list[dict] | None = None) -> list[dict]:
    """Gross shares issued (mostly comp) = change in shares outstanding + shares bought back."""
    paid = {b["label"]: b["paid"] or b["avg"] for b in (buybacks or []) if b["paid"] or b["avg"]}
    # where the tagged count was found unreliable, use the estimate (or nothing) rather than the tag
    est = {b["label"]: b["shares"] for b in (buybacks or []) if b.get("count_ok") is False}
    out = []
    for lab in st.fy_labels(include_lookback=False):
        prior = st.prior_fy(lab)
        s1, s0 = _v(st, "SharesOutstanding", lab), (_v(st, "SharesOutstanding", prior) if prior else None)
        rep = (est[lab] if lab in est else _v(st, "SharesRepurchased", lab)) or 0.0
        sbc, rev, ni, fcf = _v(st, "SBC", lab), _v(st, "Revenue", lab), _v(st, "NetIncome", lab), _v(st, "FCF", lab)
        issued = (s1 - s0 + rep) if s1 is not None and s0 is not None else None
        offset = min(rep, max(issued, 0.0)) if issued is not None else None
        out.append({"label": lab, "sbc": sbc,
                    "sbc_rev": sbc / rev if sbc is not None and rev else None,
                    "sbc_ni": sbc / ni if sbc is not None and ni and ni > 0 else None,
                    "sbc_fcf": sbc / fcf if sbc is not None and fcf and fcf > 0 else None,
                    "issued": issued, "repurchased": rep or None,
                    "net_change": (s1 - s0) / s0 if s1 is not None and s0 else None,
                    "offset_share": offset / rep if offset is not None and rep else None,
                    "offset_cost": offset * paid[lab] if offset is not None and lab in paid else None})
    return out


def one_time(st: StatementSet) -> dict:
    fys = st.fy_labels(include_lookback=False)
    rows = [(l, (_v(st, "Restructuring", l) or 0) + (_v(st, "GoodwillImpairment", l) or 0)
             + (_v(st, "IntangibleImpairment", l) or 0)) for l in fys]
    years_with = sum(1 for _, v in rows if v > 0)
    return {"rows": rows, "years_with": years_with, "years": len(fys),
            "flag": f"'One-time' charges in {years_with} of {len(fys)} years: treat them as a cost of doing business."
            if fys and years_with >= max(3, len(fys) / 2) else ""}


def filing_flags(filings: list[dict] | None, years: int = 10) -> list[dict]:
    if not filings:
        return []
    cutoff = date.today().replace(year=date.today().year - years).isoformat()
    out = []
    for f in filings:
        if f["filed"] < cutoff:
            continue
        if f["form"].startswith("NT 10-"):
            out.append({"filed": f["filed"], "what": f"Late filing notice ({f['form']})", "url": f["url"], "level": "red"})
        if f["form"] in ("8-K", "8-K/A"):
            for item in (f.get("items") or "").split(","):
                item = item.strip()
                if item in ("4.01", "4.02", "5.02"):
                    out.append({"filed": f["filed"], "what": f"8-K {item}: {ITEM_FLAGS[item]}", "url": f["url"],
                                "level": "red" if item == "4.02" else ("amber" if item == "4.01" else "info")})
    return out


def neo_materiality(neo: list[dict], st: StatementSet) -> list[dict]:
    """Named-executive total pay per year vs net income and FCF ($ typed in thousands or units, as entered)."""
    by_year: dict[str, float] = {}
    for r in neo:
        y = str(r.get("year", "")).strip()
        try:
            t = float(str(r.get("total", "")).replace(",", "").replace("$", ""))
        except ValueError:
            continue
        if y:
            by_year[y] = by_year.get(y, 0.0) + t
    out = []
    for y, t in sorted(by_year.items()):
        lab = f"FY{y}"
        ni, fcf = _v(st, "NetIncome", lab), _v(st, "FCF", lab)
        out.append({"year": y, "total": t, "pct_ni": t / ni if ni and ni > 0 else None,
                    "pct_fcf": t / fcf if fcf and fcf > 0 else None})
    return out


def incremental_roic(model_history: list[dict], years: int = 5):
    """Change in NOPAT over the last `years` / change in invested capital over the same span (lagged a year)."""
    fy = [h for h in model_history if h.get("kind") == "FY" and h.get("nopat") is not None and h.get("ic") is not None]
    if len(fy) < years + 2:
        return None
    d_nopat = fy[-1]["nopat"] - fy[-1 - years]["nopat"]
    d_ic = fy[-2]["ic"] - fy[-2 - years]["ic"]
    return d_nopat / d_ic if d_ic and d_ic > 0 else None


# ----- summary score: built only from YOUR grades and weights -----
def band(s: float) -> str:
    return next(label for lo, label in BANDS if s >= lo)


def score(mg: dict, filing_flags_list: list[dict] | None = None) -> dict:
    """Weighted average of the criteria you graded, 0-100. Each pillar's weight is split evenly across its
    criteria; ungraded criteria are left out (the remaining weights are rescaled), never counted as zero.
    Low-confidence grades count as entered but are listed so the card can mark them. Integrity red flags are
    warnings next to the score: nothing here caps or changes it."""
    grades, weights = mg.get("grades") or {}, mg.get("weights") or {}
    n_in = {p: sum(1 for k in PILLAR_OF if PILLAR_OF[k] == p) for p, _l, _w in PILLARS}
    num = den = 0.0
    pillars = {}
    for p, label, default in PILLARS:
        w = weights.get(p, default)
        w = max(float(w), 0.0) if isinstance(w, (int, float)) else float(default)
        ks = [k for k in PILLAR_OF if PILLAR_OF[k] == p]
        got = [(k, grades.get(k, {}).get("grade")) for k in ks]
        got = [(k, g) for k, g in got if isinstance(g, (int, float))]
        sub = round(sum(g for _k, g in got) / len(got) / 5 * 100, 1) if got else None
        pillars[p] = {"label": label, "weight": w, "score": sub, "graded": len(got), "of": len(ks)}
        for _k, g in got:
            num += w / n_in[p] * g / 5
            den += w / n_in[p]
    graded = sum(v["graded"] for v in pillars.values())
    s = round(num / den * 100, 1) if den > 0 else None
    low = [k for k in PILLAR_OF if isinstance(grades.get(k, {}).get("grade"), (int, float))
           and grades.get(k, {}).get("conf") == "Low"]
    return {"score": s, "band": band(s) if s is not None else "", "graded": graded, "of": len(CRITERIA),
            "pillars": pillars, "low_conf": low, "warnings": red_flags(mg, filing_flags_list)}


def red_flags(mg: dict, filing_flags_list: list[dict] | None = None) -> list[str]:
    """Integrity warnings. Your own flag and grades first; then red-level filings on record as evidence to weigh
    (they don't grade anything for you)."""
    out = []
    rf = mg.get("red_flag") or {}
    if rf.get("on"):
        out.append("Integrity red flag (yours)" + (f": {rf['note'].strip()}" if (rf.get("note") or "").strip()
                                                   else "") + ".")
    labels = dict(GRADES)
    for k in ("integrity_grade", "accounting"):
        g = (mg.get("grades") or {}).get(k, {}).get("grade")
        if isinstance(g, (int, float)) and g <= 1:
            out.append(f"{labels[k]} graded {g}/5.")
    reds = [f for f in (filing_flags_list or []) if f.get("level") == "red"]
    if reds:
        out.append(f"On file: {len(reds)} red filing flag{'s' if len(reds) > 1 else ''} "
                   f"({', '.join(sorted({f['what'] for f in reds}))}). Is it in your integrity grade?")
    if out:
        out.append("One integrity problem can outweigh everything else: the score is not capped for it.")
    return out
