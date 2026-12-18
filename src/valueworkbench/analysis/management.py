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
from datetime import date

from ..edgar.statements import StatementSet

GRADES = [("capital", "Capital allocation skill"), ("alignment", "Alignment through pay"),
          ("candor", "Honesty and candor"), ("owner", "Owner orientation")]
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
    return {"grades": {k: {"grade": None, "note": ""} for k, _ in GRADES}, "verdict": "", "neo": [],
            "gov": {k: "" for k, _ in GOV_FIELDS}, "candor_log": "", "guidance_log": ""}


def normalize(body: dict | None) -> dict:
    out = blank()
    for k, v in (body or {}).items():
        if k == "grades":
            for g, d in (v or {}).items():
                if g in out["grades"]:
                    out["grades"][g].update(d or {})
        elif k == "gov":
            out["gov"].update(v or {})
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


def buyback_quality(st: StatementSet, md=None) -> list[dict]:
    """Average price paid = $ spent / shares repurchased, vs that fiscal year's trading range.
    The range is put on the same share basis as the reported count (later 10-Ks restate for splits)."""
    out = []
    for p in [p for p in st.periods if p.kind == "FY"]:
        spent, n = _v(st, "Buybacks", p.label), _v(st, "SharesRepurchased", p.label)
        if not spent or not n or n <= 0:
            continue
        paid = spent / n
        lo = hi = avg = None
        basis = ""
        if md is not None and md.raw_daily:
            start = date(p.end.year - 1, p.end.month, min(p.end.day, 28)).isoformat()
            end = p.end.date().isoformat()
            days = sorted(d for d in md.raw_daily if start < d <= end)
            if days:
                def factor(d):
                    f = 1.0
                    for sd, ratio in md.splits.items():
                        if sd > d and ratio:
                            f *= ratio
                    return f
                raw = [md.raw_daily[d] for d in days]
                adj = [md.raw_daily[d] / factor(d) for d in days]
                mid = lambda xs: (min(xs) + max(xs)) / 2
                use = adj if abs(math.log(paid / mid(adj))) < abs(math.log(paid / mid(raw))) else raw
                basis = "split-adjusted" if use is adj and adj != raw else "as traded"
                lo, hi, avg = min(use), max(use), sum(use) / len(use)
        pos = (paid - lo) / (hi - lo) if lo is not None and hi and hi > lo else None
        out.append({"label": p.label, "spent": spent, "shares": n, "paid": paid, "low": lo, "high": hi, "avg": avg,
                    "position": pos, "basis": basis,
                    "flag": ("Paid above the year's high: the $ likely includes other payments (e.g. tax withholding)"
                             if pos is not None and pos > 1.02 else
                             "Bought near the year's high" if pos is not None and pos > 0.75 else "")})
    return out


def dilution(st: StatementSet, buybacks: list[dict] | None = None) -> list[dict]:
    """Gross shares issued (mostly comp) = change in shares outstanding + shares bought back."""
    paid = {b["label"]: b["paid"] for b in (buybacks or [])}
    out = []
    for lab in st.fy_labels(include_lookback=False):
        prior = st.prior_fy(lab)
        s1, s0 = _v(st, "SharesOutstanding", lab), (_v(st, "SharesOutstanding", prior) if prior else None)
        rep = _v(st, "SharesRepurchased", lab) or 0.0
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
