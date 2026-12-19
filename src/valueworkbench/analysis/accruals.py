"""Accruals ratios (CFA curriculum, financial reporting quality), annual and quarterly.

Net operating assets (NOA) = (total assets - cash & short-term investments) - (total liabilities - total debt)

  balance-sheet method: (NOA_end - NOA_begin) / average NOA
  cash-flow method:     (net income - CFO - CFI) / average NOA

A larger share of earnings that is accruals (not cash) means lower earnings quality. This is evidence for
your accounting grade, not a grade.

Annual figures come from the rebuilt statements. Quarterly figures come from the raw SEC facts: balance-sheet
values at each 10-Q / 10-K date, and income / cash-flow values de-cumulated from year-to-date amounts
(Q2 = H1 - Q1, Q4 = FY - 9 months). The same tags as the statements are used, first tag with data wins.
Quarterly ratios cover one quarter (not annualised), so they run about a quarter the size of annual ones.
"""
from __future__ import annotations

import pandas as pd

from ..edgar.taxonomy import by_key

DEBT_KEYS = ("CurrentDebt", "ShortTermBorrowings", "LTDebt")
BS_KEYS = ("Assets", "Cash", "STInvestments", "CashAndST", "Liabilities", "Equity", "MinorityInterest") + DEBT_KEYS
FLOW_KEYS = ("NetIncome", "CFO", "CFI")


def noa(v: dict) -> tuple[float | None, list[str]]:
    """NOA from a dict of line values; (value, notes on what was assumed)."""
    notes = []
    a = v.get("Assets")
    if a is None:
        return None, ["no total assets"]
    # the combined line when filed (MSFT files cash and ST investments together in some years); the parts
    # when that is all there is; the larger when both, since either can be partial
    parts = [v.get(k) for k in ("Cash", "STInvestments") if v.get(k) is not None]
    both = [x for x in (sum(parts) if parts else None, v.get("CashAndST")) if x is not None]
    if both:
        cash = max(both)
    else:
        cash = 0.0
        notes.append("no cash line")
    liab = v.get("Liabilities")
    if liab is None and v.get("Equity") is not None:
        liab = a - v["Equity"] - (v.get("MinorityInterest") or 0.0)
        notes.append("liabilities = assets - equity")
    if liab is None:
        return None, notes + ["no total liabilities"]
    debt = v.get("TotalDebt")
    if debt is None:
        parts = [v.get(k) for k in DEBT_KEYS]
        debt = sum(x for x in parts if x is not None)
    return (a - cash) - (liab - debt), notes


def _ratios(n0, n1, ni, cfo, cfi):
    avg = (n0 + n1) / 2 if n0 is not None and n1 is not None else None
    ok = avg is not None and avg > 0
    bs = (n1 - n0) / avg if ok else None
    cf = (ni - cfo - cfi) / avg if ok and None not in (ni, cfo, cfi) else None
    return avg, bs, cf


def annual(st) -> list[dict]:
    """One row per shown fiscal year: NOA begin/end, both ratios. Beginning NOA uses the prior year
    (a hidden lookback year for the first shown one)."""
    def vals(lab):
        d = {k: st.value(k, lab) for k in BS_KEYS + FLOW_KEYS}
        d["TotalDebt"] = st.value("TotalDebt", lab)
        return d
    out = []
    for lab in st.fy_labels(include_lookback=False):
        prior = st.prior_fy(lab)
        v1 = vals(lab)
        n1, notes = noa(v1)
        n0, _ = noa(vals(prior)) if prior else (None, [])
        avg, bs, cf = _ratios(n0, n1, v1["NetIncome"], v1["CFO"], v1["CFI"])
        if avg is not None and avg <= 0:
            notes = notes + ["average NOA not positive: ratio not meaningful"]
        out.append({"label": lab, "noa_begin": n0, "noa_end": n1, "avg_noa": avg, "bs": bs, "cf": cf,
                    "ni": v1["NetIncome"], "cfo": v1["CFO"], "cfi": v1["CFI"], "notes": notes})
    return out


# ----- quarterly, from raw facts -----
def _tags(key: str) -> list[str]:
    return [t for t in by_key()[key].tags if isinstance(t, str)]


def _usd(facts: pd.DataFrame) -> pd.DataFrame:
    f = facts[(facts["taxonomy"] == "us-gaap") & (facts["unit"] == "USD") & facts["end"].notna()
              & facts["val"].notna()]
    return f[f["form"].fillna("").astype(str).str.match(r"10-[KQ]")]


def _instants(f: pd.DataFrame, key: str) -> dict[pd.Timestamp, float]:
    """end -> value, first tag (priority order) with a value at that date, latest filing."""
    out: dict[pd.Timestamp, float] = {}
    for tag in _tags(key):
        t = f[(f["tag"] == tag) & f["days"].isna()]
        if t.empty:
            continue
        for end, val in t.sort_values("filed").groupby("end")["val"].last().items():
            out.setdefault(end, float(val))
    return out


def _durations(f: pd.DataFrame, key: str) -> dict[str, dict]:
    """tag -> {(start, end): value} (latest filing), in tag priority order."""
    out = {}
    for tag in _tags(key):
        t = f[(f["tag"] == tag) & f["days"].notna() & f["start"].notna()]
        if t.empty:
            continue
        out[tag] = {k: float(v) for k, v in t.sort_values("filed").groupby(["start", "end"])["val"].last().items()}
    return out


def _span(d: dict, start: pd.Timestamp, end: pd.Timestamp, depth: int = 0):
    """The flow from `start` to `end` in one tag's facts: filed directly, or pieced together from a filed
    span plus or minus neighbouring spans (H1 - Q1; FY - 9 months; FY - Q1 - Q2 - Q3)."""
    near = lambda a, b: abs((a - b).days) <= 6
    for (s, e), v in d.items():
        if near(s, start) and near(e, end):
            return v
    if depth >= 3:
        return None
    # a longer span ending here, minus the part before `start`
    for (s, e), v in d.items():
        if near(e, end) and s < start - pd.Timedelta(days=6):
            before = _span(d, s, start - pd.Timedelta(days=1), depth + 1)
            if before is not None:
                return v - before
    # a span from `start` to an earlier date, plus the rest
    for (s, e), v in d.items():
        if near(s, start) and start < e < end - pd.Timedelta(days=6):
            rest = _span(d, e + pd.Timedelta(days=1), end, depth + 1)
            if rest is not None:
                return v + rest
    return None


def _quarter_flow(series: dict[str, dict], q_start: pd.Timestamp, q_end: pd.Timestamp):
    """(value, how) for the quarter q_start..q_end: a filed ~3-month figure, else de-cumulated from
    year-to-date figures (same start date). First tag that can produce it wins."""
    for _tag, d in series.items():
        for (s, e), v in d.items():
            if abs((e - q_end).days) <= 6 and abs((s - q_start).days) <= 6:
                return v, "filed"
        v = _span(d, q_start, q_end)
        if v is not None:
            return v, "YTD"
    return None, ""


def quarterly(facts: pd.DataFrame | None, quarters: int = 20, include_leases_in_debt: bool = False) -> dict:
    """{"rows": [...], "notes": [...]}: one row per fiscal quarter (oldest first)."""
    if facts is None or facts.empty:
        return {"rows": [], "notes": ["Quarterly needs the raw SEC facts (refresh from SEC)."]}
    f = _usd(facts)
    keys = BS_KEYS + (("OperatingLeasesCurrent", "OperatingLeasesNoncurrent") if include_leases_in_debt else ())
    bs = {k: _instants(f, k) for k in keys}
    ends = sorted(e for e in bs["Assets"])
    # quarter boundaries: consecutive balance-sheet dates 80-100 days apart
    pairs = [(a, b) for a, b in zip(ends, ends[1:]) if 80 <= (b - a).days <= 100]
    pairs = pairs[-(quarters + 1):]
    flows = {k: _durations(f, k) for k in FLOW_KEYS}
    rows, missing_flow = [], 0
    noa_at: dict[pd.Timestamp, float | None] = {}

    def noa_on(d):
        if d not in noa_at:
            v = {k: bs[k].get(d) for k in keys}
            if include_leases_in_debt:
                parts = [v.get(k) for k in DEBT_KEYS + ("OperatingLeasesCurrent", "OperatingLeasesNoncurrent")]
                v["TotalDebt"] = sum(x for x in parts if x is not None)
            noa_at[d] = noa(v)[0]
        return noa_at[d]

    for a, b in pairs[-quarters:]:
        q_start = a + pd.Timedelta(days=1)
        fl = {k: _quarter_flow(flows[k], q_start, b) for k in FLOW_KEYS}
        n0, n1 = noa_on(a), noa_on(b)
        avg, r_bs, r_cf = _ratios(n0, n1, *(fl[k][0] for k in FLOW_KEYS))
        if r_cf is None and avg:
            missing_flow += 1
        rows.append({"label": f"Q {b:%b-%Y}", "end": b, "noa_begin": n0, "noa_end": n1, "avg_noa": avg,
                     "bs": r_bs, "cf": r_cf, "ni": fl["NetIncome"][0], "cfo": fl["CFO"][0], "cfi": fl["CFI"][0],
                     "how": {k: fl[k][1] for k in FLOW_KEYS}})
    notes = []
    if not rows:
        notes.append("No quarterly balance sheets found in the 10-Q facts.")
    elif missing_flow:
        notes.append(f"Cash-flow method blank for {missing_flow} of {len(rows)} quarters: a year-to-date figure "
                     "needed to de-cumulate that quarter isn't tagged.")
    return {"rows": rows, "notes": notes}


# ----- summary -----
def slope(ys: list[float]) -> float | None:
    n = len(ys)
    if n < 3:
        return None
    mx, my = (n - 1) / 2, sum(ys) / n
    den = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (y - my) for i, y in enumerate(ys)) / den


def summary(rows: list[dict], key: str, spans=(3, 5), trend_n: int = 5, flat: float = 0.005) -> dict:
    """Averages over the last N points with a value, and the trend: slope sign over the last `trend_n`
    points (flat when it moves less than `flat` per period)."""
    vals = [r[key] for r in rows if r.get(key) is not None]
    avgs = {n: (sum(vals[-n:]) / n if len(vals) >= n else None) for n in spans}
    s = slope(vals[-trend_n:])
    trend = "" if s is None else ("rising" if s > flat else "falling" if s < -flat else "flat")
    return {"avg": avgs, "slope": s, "trend": trend, "last": vals[-1] if vals else None, "n": len(vals)}


def trend_text(trend: str) -> str:
    return {"rising": "rising (more of earnings is accruals: weaker quality)",
            "falling": "falling (earnings more backed by cash)", "flat": "flat", "": "not enough data"}[trend]
