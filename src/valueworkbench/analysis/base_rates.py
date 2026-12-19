"""BASE RATES: how often have companies like this one done what your forecast assumes?

Method from Mauboussin, Callahan & Majd, "The Base Rate Book: Integrating the Past to Better
Anticipate the Future" (Credit Suisse, 26 Sept 2016). Pick a reference class (companies of a
similar size, optionally the same industry), look at the spread of what they actually did over
1, 3, 5 and 10 years, and see where your number sits in it. The "outside view" to set against
the "inside view" of your own model.

Their data: Credit Suisse HOLT, top 1,000 global companies, 1950-2015, sizes in 2015 dollars.
Ours (rebuilt, see scripts/build_base_rates.py): every SEC filer tagging annual us-gaap XBRL,
fiscal years aligned to calendar years by SEC's frames API, CY2009-CY2025. US-listed only, more
small companies, a shorter and more recent window. Same caveats as the book: one observation per
company per starting year (overlapping windows), and only companies that report at both ends of
a window count, which leans the sample a little toward survivors. Acquisitions are not stripped
out: growth is reported growth.

Metrics
  sales     revenue CAGR over N years (nominal), by starting size in 2025 dollars
  earnings  net income CAGR over N years, only where it is positive at both ends (the share
            dropped for a loss at either end is reported alongside). Net income rather than EPS:
            SEC keeps old per-share figures as filed, so a later stock split would distort them.
  margin    change in operating margin (EBIT / revenue, percentage points) over N years,
            for companies that started in the same margin band: the mean-reversion check
"""
from __future__ import annotations

import csv
import gzip
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "base_rates.csv.gz"

# CPI-U, U.S. city average, annual averages (BLS, 1982-84 = 100). 2025 is missing October
# (no release during the 2025 funding lapse), as BLS published it.
CPI = {2008: 215.303, 2009: 214.537, 2010: 218.056, 2011: 224.939, 2012: 229.594, 2013: 232.957,
       2014: 236.736, 2015: 237.017, 2016: 240.007, 2017: 245.120, 2018: 251.107, 2019: 255.657,
       2020: 258.811, 2021: 270.970, 2022: 292.655, 2023: 304.702, 2024: 313.689, 2025: 321.943}
BASE_YEAR = 2025
MIN_SALES = 10e6            # starting revenue below $10M (2025 $) is left out: shells and start-ups
HORIZONS = (1, 3, 5, 10)
METRICS = {"sales": "Revenue growth (CAGR)", "earnings": "Net income growth (CAGR)", "margin": "Operating margin change"}

# Starting-revenue buckets, 2025 dollars
SIZE_BINS = [(0, 250e6, "< $250M"), (250e6, 500e6, "$250-500M"), (500e6, 1e9, "$0.5-1B"), (1e9, 2e9, "$1-2B"),
             (2e9, 5e9, "$2-5B"), (5e9, 10e9, "$5-10B"), (10e9, 25e9, "$10-25B"), (25e9, 50e9, "$25-50B"),
             (50e9, 100e9, "$50-100B"), (100e9, math.inf, "> $100B")]
MARGIN_BANDS = [(-math.inf, 0.0, "< 0%"), (0.0, 0.05, "0-5%"), (0.05, 0.10, "5-10%"), (0.10, 0.15, "10-15%"),
                (0.15, 0.20, "15-20%"), (0.20, 0.30, "20-30%"), (0.30, math.inf, "> 30%")]
SIC_DIVISIONS = [(100, 999, "Agriculture, forestry & fishing"), (1000, 1499, "Mining & oil/gas"),
                 (1500, 1799, "Construction"), (2000, 3999, "Manufacturing"),
                 (4000, 4999, "Transport, communications & utilities"), (5000, 5199, "Wholesale trade"),
                 (5200, 5999, "Retail trade"), (6000, 6799, "Finance, insurance & real estate"),
                 (7000, 8999, "Services"), (9000, 9999, "Public administration / other")]

GROWTH_EDGES = [-0.25 + 0.05 * i for i in range(15)]          # (25)% .. 45%, 5-point bins as in the book
MARGIN_EDGES = [-0.15 + 0.025 * i for i in range(13)]         # (15) .. +15 points, 2.5-point bins

# The 2016 book's sales-growth table (Exhibit 4 summary): starting sales in 2015 $M ->
# (mean, median, std dev) for 1/3/5/10-yr CAGRs, %. 1950-2015, HOLT top 1,000 global companies.
BOOK_2016 = [
    (0, 325, (61.0, 21.2, 16.8, 12.6), (12.1, 11.7, 11.2, 9.8), (821.1, 40.0, 21.8, 12.0)),
    (325, 700, (16.1, 10.7, 9.2, 7.4), (8.2, 7.5, 7.3, 6.7), (53.5, 15.9, 10.8, 7.0)),
    (700, 1250, (12.4, 9.2, 7.9, 6.2), (7.1, 6.8, 6.4, 5.7), (31.7, 13.5, 10.5, 7.0)),
    (1250, 2000, (12.3, 8.6, 7.2, 5.7), (6.8, 6.2, 5.7, 5.1), (35.1, 14.0, 10.1, 6.6)),
    (2000, 3000, (10.0, 7.2, 6.2, 5.1), (6.0, 5.4, 5.1, 4.5), (22.9, 12.1, 8.9, 6.0)),
    (3000, 4500, (8.8, 6.4, 5.4, 4.4), (5.4, 5.0, 4.7, 4.1), (25.6, 11.1, 8.5, 5.7)),
    (4500, 7000, (7.9, 5.7, 5.0, 3.9), (5.1, 4.4, 4.1, 3.7), (23.0, 11.6, 8.7, 6.0)),
    (7000, 12000, (6.8, 4.7, 3.9, 3.3), (4.3, 3.7, 3.5, 3.2), (25.6, 10.9, 8.3, 6.0)),
    (12000, 25000, (5.8, 3.8, 3.3, 2.9), (3.4, 3.0, 2.9, 2.7), (77.1, 12.3, 8.9, 6.1)),
    (25000, 50000, (3.6, 2.4, 2.1, 1.7), (2.7, 2.2, 2.0, 1.8), (18.1, 10.9, 8.6, 6.1)),   # book: "> 25,000"
    (50000, math.inf, (2.3, 1.2, 1.0, 0.8), (2.1, 1.5, 1.5, 1.1), (16.3, 10.3, 8.3, 5.8)),
]
BOOK_SOURCE = ("Mauboussin, Callahan & Majd, The Base Rate Book, Credit Suisse, Sept 2016 (HOLT, top 1,000 "
               "global companies, 1950-2015, 2015 dollars)")


def to_real(value: float, year: int, base: int = BASE_YEAR) -> float:
    y = min(max(year, min(CPI)), max(CPI))
    return value * CPI[base] / CPI[y]


def size_bin(real_revenue: float) -> int:
    for i, (lo, hi, _l) in enumerate(SIZE_BINS):
        if lo <= real_revenue < hi:
            return i
    return len(SIZE_BINS) - 1


def margin_band(m: float) -> int:
    for i, (lo, hi, _l) in enumerate(MARGIN_BANDS):
        if lo <= m < hi:
            return i
    return len(MARGIN_BANDS) - 1


def sic_division(sic) -> str:
    try:
        s = int(sic)
    except (TypeError, ValueError):
        return ""
    for lo, hi, name in SIC_DIVISIONS:
        if lo <= s <= hi:
            return name
    return ""


@dataclass
class Row:
    cik: int
    name: str
    sic: str
    year: int
    revenue: float
    op_income: float | None
    net_income: float | None


@lru_cache(maxsize=2)
def load(path: str | None = None) -> dict:
    """{cik: {year: Row}} plus metadata. Read once per session (about 100k company-years)."""
    p = Path(path) if path else DATA_FILE
    by: dict[int, dict[int, Row]] = {}
    years = set()
    with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            row = Row(int(r["cik"]), r["name"], r["sic"], int(r["year"]), float(r["revenue"]),
                      float(r["op_income"]) if r["op_income"] else None,
                      float(r["net_income"]) if r["net_income"] else None)
            by.setdefault(row.cik, {})[row.year] = row
            years.add(row.year)
    return {"by": by, "first": min(years) if years else None, "last": max(years) if years else None,
            "companies": len(by), "rows": sum(len(v) for v in by.values())}


@dataclass
class Query:
    metric: str = "sales"            # sales | earnings | margin
    horizon: int = 5
    size: int | None = None          # SIZE_BINS index; None = all sizes
    industry: str = "all"            # all | division | sic2
    sic: str = ""                    # the subject's SIC, for industry filters
    band: int | None = None          # MARGIN_BANDS index (margin metric): starting margin band
    exclude_financials: bool = False


def _industry_ok(q: Query, sic: str) -> bool:
    if q.exclude_financials and sic_division(sic).startswith("Finance"):
        return False
    if q.industry == "division":
        return bool(q.sic) and sic_division(sic) == sic_division(q.sic)
    if q.industry == "sic2":
        return bool(q.sic) and bool(sic) and str(sic).zfill(4)[:2] == str(q.sic).zfill(4)[:2]
    return True


def observations(q: Query, data: dict | None = None) -> dict:
    """Every company-window in the reference class: {'obs': [...], 'excluded': n, 'reason': str}."""
    data = data or load()
    n, out, excluded = q.horizon, [], 0
    for cik, years in data["by"].items():
        for y0, a in years.items():
            b = years.get(y0 + n)
            if b is None:
                continue
            real0 = to_real(a.revenue, y0)
            if real0 < MIN_SALES or a.revenue <= 0:
                continue
            if q.size is not None and size_bin(real0) != q.size:
                continue
            sic = b.sic or a.sic
            if not _industry_ok(q, sic):
                continue
            ob = {"cik": cik, "name": b.name or a.name, "sic": sic, "start": y0, "end": y0 + n,
                  "rev0": a.revenue, "rev1": b.revenue, "real0": real0}
            if q.metric == "sales":
                if b.revenue <= 0:
                    excluded += 1
                    continue
                ob["value"] = (b.revenue / a.revenue) ** (1 / n) - 1
            elif q.metric == "earnings":
                if a.net_income is None or b.net_income is None:
                    continue
                if a.net_income <= 0 or b.net_income <= 0:
                    excluded += 1
                    continue
                ob["value"] = (b.net_income / a.net_income) ** (1 / n) - 1
                ob["ni0"], ob["ni1"] = a.net_income, b.net_income
            else:
                if a.op_income is None or b.op_income is None or b.revenue <= 0:
                    continue
                m0, m1 = a.op_income / a.revenue, b.op_income / b.revenue
                if abs(m0) > 1 or abs(m1) > 1:          # margins beyond +/-100% are start-up noise
                    excluded += 1
                    continue
                if q.band is not None and margin_band(m0) != q.band:
                    continue
                ob["m0"], ob["m1"], ob["value"] = m0, m1, m1 - m0
            out.append(ob)
    reason = {"sales": "revenue fell to zero or below",
              "earnings": "net income was zero or negative at the start or end (a growth rate means nothing there)",
              "margin": "margin beyond +/-100% at either end"}[q.metric]
    return {"obs": out, "excluded": excluded, "reason": reason}


def percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def stats(values: list[float], metric: str = "sales") -> dict:
    v = sorted(values)
    n = len(v)
    if not n:
        return {"n": 0}
    mean = sum(v) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0
    edges = MARGIN_EDGES if metric == "margin" else GROWTH_EDGES
    counts = [0] * (len(edges) + 1)
    for x in v:
        i = 0
        while i < len(edges) and x >= edges[i]:
            i += 1
        counts[i] += 1
    return {"n": n, "mean": mean, "median": percentile(v, 0.5), "sd": sd,
            "p10": percentile(v, 0.10), "p25": percentile(v, 0.25), "p75": percentile(v, 0.75),
            "p90": percentile(v, 0.90), "edges": edges, "counts": counts,
            "shares": [c / n for c in counts], "sorted": v}


def share_at_or_above(st: dict, x: float) -> float | None:
    """Fraction of the reference class that did at least x."""
    v = st.get("sorted")
    if not v or x is None:
        return None
    import bisect
    return (len(v) - bisect.bisect_left(v, x)) / len(v)


def book_row(revenue_nominal: float, year: int) -> dict | None:
    """The 2016 book's sales-growth row for a company of this size (in 2015 dollars)."""
    if not revenue_nominal or revenue_nominal <= 0:
        return None
    mm = to_real(revenue_nominal, year, base=2015) / 1e6
    for lo, hi, mean, med, sd in BOOK_2016:
        if lo <= mm < hi:
            label = f"${lo:,.0f}-{hi:,.0f}M" if hi != math.inf else f"> ${lo:,.0f}M"
            return {"label": label + " (2015 $)", "mean": dict(zip(HORIZONS, mean)),
                    "median": dict(zip(HORIZONS, med)), "sd": dict(zip(HORIZONS, sd))}
    return None


# ----- the subject's own numbers to place in the distribution -----

def cagr(a, b, n):
    if a is None or b is None or a <= 0 or b <= 0 or n <= 0:
        return None
    return (b / a) ** (1 / n) - 1


def markers(metric: str, horizon: int, model_result=None, rdcf_projection=None) -> list[tuple[str, float]]:
    """(label, value) points to place on the distribution: the company's history, your Model, and
    what the price implies (Reverse DCF), all over the same horizon."""
    out = []
    if model_result is None:
        return out
    h = model_result.history
    fys = [r for r in h if r["kind"] == "FY"]
    ltm = next((r for r in h if r["kind"] == "LTM"), fys[-1] if fys else None)
    if metric == "sales":
        if len(fys) > horizon:
            v = cagr(fys[-1 - horizon]["revenue"], fys[-1]["revenue"], horizon)
            if v is not None:
                out.append((f"History (last {horizon}y)", v))
        f = [r for r in model_result.forecast if r.get("t")]
        if ltm and len(f) >= horizon:
            v = cagr(ltm["revenue"], f[horizon - 1]["revenue"], horizon)
            if v is not None:
                out.append(("Your Model", v))
        if rdcf_projection and ltm:
            rows = rdcf_projection.get("rows") or []
            if len(rows) >= horizon:
                v = cagr(ltm["revenue"], rows[horizon - 1]["revenue"], horizon)
                if v is not None:
                    out.append(("Price implies (Rev DCF)", v))
    elif metric == "earnings":
        ni = [r.get("net_income") for r in fys]
        if len(ni) > horizon:
            v = cagr(ni[-1 - horizon], ni[-1], horizon)
            if v is not None:
                out.append((f"History (last {horizon}y)", v))
    else:
        if len(fys) > horizon and fys[-1].get("margin") is not None and fys[-1 - horizon].get("margin") is not None:
            out.append((f"History (last {horizon}y)", fys[-1]["margin"] - fys[-1 - horizon]["margin"]))
        f = [r for r in model_result.forecast if r.get("t")]
        if ltm and ltm.get("margin") is not None and len(f) >= horizon and f[horizon - 1].get("margin") is not None:
            out.append(("Your Model", f[horizon - 1]["margin"] - ltm["margin"]))
    return out
