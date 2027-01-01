"""Trailing P/E of an index, built from a fund's SEC-filed holdings and each company's SEC-filed earnings, and a
stock's own trailing P/E history beside it. Pure math, no network (index_data.py does the fetching).

Index P/E = value of the fund's stocks / the fund's share of those companies' last-four-quarter GAAP net income
(shares held x net income / diluted shares). Two versions, because in small caps they are very different numbers:

  all       every company, losses subtracted. What "the index's earnings" literally are. For the Russell 2000 the
            losses nearly cancel the profits in many years, so this is often enormous or negative (shown n/m).
  profit    companies with positive earnings only, both sides. The usual fund-sheet convention and the usable one.

Timing: a P/E for a month uses only earnings investors had by then. Index earnings for a quarter count from two
months after the quarter ends; a company's count from the day it filed them. So today's ratio, which always rests
on slightly old earnings, is compared with a history built the same way. Nothing looks ahead.
"""
from __future__ import annotations

import bisect
import math
import re
import statistics
from collections import defaultdict
from datetime import date, timedelta

NI_TAGS = ("NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLoss")
SHARE_TAGS = ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
              "WeightedAverageNumberOfSharesOutstandingBasic")
MAX_AGE = 135            # days: earnings older than this at the quarter end don't count as trailing
LAG_MONTHS = 2           # index earnings are treated as known this long after the quarter ends
BERKSHIRE = 1067983      # reports Class A equivalent shares; one B share is 1/1500 of an A
TYPO = 20                # |earnings| past 20x a company's market value: a filing error (thousands tagged as millions)
MAX_PE = 200             # above this the earnings are too close to zero for the ratio to mean anything

_WEAK = {"INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "PLC", "LLC", "LP", "THE",
         "AND", "NV", "SA", "COMPANIES", "COS", "NEW"}
_HARD = _WEAK | {"AG", "REIT", "TRUST", "HOLDINGS", "HOLDING", "GROUP", "CLASS", "A", "B", "C", "DE", "COMMON", "STOCK",
                 "OF", "ORDINARY", "SHARES"}


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def month_end(y: int, m: int) -> date:
    return date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)


def add_months(d: date, n: int) -> date:
    k = d.year * 12 + d.month - 1 + n
    return month_end(k // 12, k % 12 + 1)


# ----- names -> companies -----

def norm_name(s: str, hard: bool = False) -> str:
    """Company name with punctuation, state suffixes and words like Inc. removed (hard: also Holdings, Group...)."""
    s = s.upper().replace("\u2019", "'")
    if hard:
        s = re.sub(r"(?<=.{5})/.*", "", s)              # "Independent Bank Corp./Rockland MA"
    s = re.sub(r"/[A-Z]{2,3}/?|\\[A-Z]+\\?", " ", s).replace("'", "").replace(".", "").replace("&", " AND ")
    w = re.sub(r"[^A-Z0-9]+", " ", s).split()
    while len(w) > 2 and w[-1] in ("A", "B", "C") and w[-2] == "CLASS":
        w = w[:-2]
    return "".join(x for x in w if x not in (_HARD if hard else _WEAK)) or "".join(w)


class NameIndex:
    def __init__(self, pairs):
        """pairs: (company name, cik)"""
        self.soft, self.hard = defaultdict(set), defaultdict(set)
        for name, cik in pairs:
            self.soft[norm_name(name)].add(int(cik))
            self.hard[norm_name(name, True)].add(int(cik))

    def find(self, name: str) -> list[int]:
        return sorted(self.soft.get(norm_name(name)) or self.hard.get(norm_name(name, True)) or ())


# ----- last four quarters -----

def ttm(facts: dict, cutoff: str) -> tuple[str, float] | None:
    """(period end, last-four-quarter total) from {(start, end): value}, using periods that end by `cutoff`.

    A full year, or a year plus the quarters since minus the same quarters a year earlier, or four quarters.
    """
    years, quarters = {}, {}
    for (s, e), v in facts.items():
        if e > cutoff:
            continue
        n = (_d(e) - _d(s)).days
        if 345 <= n <= 380:
            years[_d(e)] = v
        elif 76 <= n <= 104:
            quarters[_d(e)] = v
    c = _d(cutoff)

    def near(target: date, tol: int = 14):
        k = [e for e in quarters if abs((e - target).days) <= tol]
        return quarters[min(k, key=lambda e: abs((e - target).days))] if k else None

    for e in sorted(set(years) | set(quarters), reverse=True)[:3]:
        if (c - e).days > MAX_AGE:
            return None
        if e in years:
            return e.isoformat(), years[e]
        back = [e - timedelta(days=round(91.3 * i)) for i in range(4)]
        for a in sorted(years, reverse=True)[:2]:
            n = round((e - a).days / 91.3)
            if 1 <= n <= 3:
                now = [near(x) for x in back[:n]]
                ago = [near(x - timedelta(days=365)) for x in back[:n]]
                if None not in now and None not in ago:
                    return e.isoformat(), years[a] + sum(now) - sum(ago)
        four = [near(x) for x in back]
        if None not in four:
            return e.isoformat(), sum(four)
    return None


def net_income(facts: dict, cutoff: str):
    """(period end, TTM net income to common) from {tag: {(start, end): value}}; the tag with the latest period wins."""
    got = [x for t in NI_TAGS if t in facts and (x := ttm(facts[t], cutoff))]
    if not got:
        return None
    last = max(x[0] for x in got)
    return next(x for x in got if x[0] == last)


def diluted_shares(facts: dict, cutoff: str) -> float | None:
    """Weighted average diluted shares for the latest (shortest) period ending by `cutoff`."""
    best = None
    for t in SHARE_TAGS:
        c = [(e, -(_d(e) - _d(s)).days, v) for (s, e), v in facts.get(t, {}).items() if e <= cutoff and v and v > 0
             and (_d(cutoff) - _d(e)).days <= 400]
        if c and (best is None or max(c)[0] > best[0]):
            best = max(c)
    return best[2] if best else None


# ----- one index at one quarter -----

def aggregate(holdings: list[dict], earnings: dict, quarter: str) -> dict | None:
    """holdings: [{"cusip", "shares", "value", "cik"}]; earnings: {cik: {tag: {(start, end): value}}}.

    Share counts that can't be right are caught by ownership: an index fund owns about the same slice of every
    company, and never much more than its slice of a fully floated one. A company it seems to own 2x or 1,000x too
    much of has split since it filed, or filed its share count in thousands; the count is scaled by that factor.
    Earnings that can't be right (more than 20x the company's whole value) are left out.
    """
    rows, missing = [], 0.0
    for h in holdings:
        if h["shares"] <= 0 or h["value"] <= 0:
            continue
        f = earnings.get(h.get("cik")) or {}
        ni, sh = net_income(f, quarter), diluted_shares(f, quarter)
        if not ni or not sh:
            missing += h["value"]
            continue
        if h["cik"] == BERKSHIRE and h["cusip"].endswith("702"):
            sh *= 1500
        rows.append((h["value"], h["shares"] / sh, ni[1]))
    if not rows:
        return None
    usual = statistics.median(r[1] for r in rows)
    v = e = vp = ep = 0.0
    used = 0
    for value, own, ni in rows:
        k = own / usual
        y = own / (round(k) if k > 1.6 else 1) * ni
        if abs(y) > TYPO * value:
            missing += value
            continue
        used += 1
        v, e = v + value, e + y
        if y > 0:
            vp, ep = vp + value, ep + y
    return {"quarter": quarter, "pe_all": v / e if e else None, "pe_profit": vp / ep if ep else None,
            "loss_weight": 1 - vp / v, "coverage": v / (v + missing), "companies": used}


# ----- monthly series -----

def months(last: date, years: int = 10) -> list[date]:
    """Month ends for the last `years` years; the final entry is the latest price date itself."""
    ends = [add_months(last, -i) for i in range(12 * years, 0, -1)]
    return ends + [last]


def last_on(daily_keys: list[str], when: date, max_gap: int = 10) -> str | None:
    i = bisect.bisect_right(daily_keys, when.isoformat()) - 1
    if i < 0 or (when - _d(daily_keys[i])).days > max_gap:
        return None
    return daily_keys[i]


def _known(quarter: str, when: date) -> bool:
    q = _d(quarter)
    return add_months(q, LAG_MONTHS) <= month_end(when.year, when.month)


def index_series(snapshots: list[dict], prices: dict[str, float], when: list[date], key: str) -> dict[str, float | None]:
    """{date: P/E} from quarterly snapshots, moved between quarters by the fund's price.

    snapshot: {"quarter": earnings through, "priced": date the holdings were valued, "pe_all", "pe_profit"}"""
    days, out = sorted(prices), {}
    snaps = sorted(snapshots, key=lambda s: s["quarter"])
    for d in when:
        s = next((s for s in reversed(snaps) if _known(s["quarter"], d)), None)
        p = last_on(days, d)
        base = last_on(days, _d(s["priced"])) if s else None
        pe = s.get(key) if s else None
        if not s or not p or not base or pe is None or (d - _d(s["quarter"])).days > 300:
            out[d.isoformat()] = None
            continue
        v = pe * prices[p] / prices[base]
        out[d.isoformat()] = v if 0 < v <= MAX_PE else None
    return out


def shiller_series(rows: list[dict], prices: dict[str, float], when: list[date]) -> dict[str, float | None]:
    """S&P 500 trailing GAAP P/E. rows: [{"date", "price", "eps"}] monthly (Shiller). EPS comes from the last
    quarter known at the time. The level is Shiller's monthly average, except the newest month, which uses the
    latest SPY price scaled to it."""
    eps = {r["date"][:7]: r["eps"] for r in rows if r.get("eps")}
    level = {r["date"][:7]: r["price"] for r in rows if r.get("price")}
    days, out = sorted(prices), {}
    for i, d in enumerate(when):
        q = quarter_known(d)
        e = None
        for _ in range(3):                       # Shiller can be a quarter or two behind
            e = eps.get(q.isoformat()[:7])
            if e:
                break
            q = add_months(q, -3)
        lv = level.get(d.isoformat()[:7])
        if i == len(when) - 1 or lv is None:     # newest month, or not in the file yet: move the last full month
            prev = next((add_months(d, -k) for k in range(1, 7) if add_months(d, -k).isoformat()[:7] in level
                         and _month_avg(days, prices, add_months(d, -k))), None)
            p = last_on(days, d)
            lv = level[prev.isoformat()[:7]] * prices[p] / _month_avg(days, prices, prev) if prev and p else lv
        out[d.isoformat()] = lv / e if lv and e and e > 0 else None
    return out


def quarter_known(d: date) -> date:
    """The latest calendar quarter end whose earnings count as known in d's month."""
    q = add_months(d, -LAG_MONTHS)
    return add_months(q, -(q.month % 3))


def _month_avg(days: list[str], prices: dict[str, float], d: date) -> float | None:
    m = d.isoformat()[:7]
    i, j = bisect.bisect_left(days, m + "-01"), bisect.bisect_right(days, m + "-31")
    return sum(prices[x] for x in days[i:j]) / (j - i) if j > i else None


def company_eps(facts, splits: dict[str, float] | None = None, fallback_shares=None) -> list[dict]:
    """A company's TTM EPS each time it reported: [{"known": date filed, "end": period end, "eps": per share in
    today's share terms}]. facts: the app's facts table (edgar.facts.flatten).

    Net income to common over diluted shares, both exactly as known that day; then adjusted for splits after it.
    fallback_shares(end) supplies a share count for companies that only report one per share class."""
    if facts is None or facts.empty:
        return []
    f = facts[(facts["taxonomy"] == "us-gaap") & facts["tag"].isin(NI_TAGS + SHARE_TAGS)
              & facts["unit"].isin(["USD", "shares"]) & facts["start"].notna()]
    if f.empty:
        return []
    f = f.sort_values("filed")
    rows = list(zip(f["tag"], f["start"].dt.date.astype(str), f["end"].dt.date.astype(str), f["val"],
                    f["filed"].dt.date.astype(str)))
    book: dict[str, dict] = {}
    out, i = [], 0
    while i < len(rows):
        day = rows[i][4]
        while i < len(rows) and rows[i][4] == day:
            tag, s, e, v, _ = rows[i]
            if v == v:
                book.setdefault(tag, {})[(s, e)] = float(v)
            i += 1
        ni = net_income(book, day)
        if not ni or (out and ni[0] < out[-1]["end"]):
            continue
        sh, filed_basis = diluted_shares(book, ni[0]), True
        if not sh and fallback_shares:
            sh, filed_basis = fallback_shares(ni[0]), False
        if not sh:
            continue
        for sd, ratio in (splits or {}).items():
            if filed_basis and ratio and sd > day:
                sh *= ratio
        row = {"known": day, "end": ni[0], "ni": ni[1], "shares": sh}
        if out and out[-1] == dict(row, known=out[-1]["known"]):
            continue
        out.append(row)
    if out:                                   # some filings give shares in thousands while tagging them as units
        usual = statistics.median(r["shares"] for r in out)
        for r in out:
            r["shares"] *= 1000.0 ** round(math.log10(usual / r["shares"]) / 3)
    return [{"known": r["known"], "end": r["end"], "eps": r["ni"] / r["shares"]} for r in out]


def stock_series(eps: list[dict], prices: dict[str, float], when: list[date]) -> tuple[dict, dict]:
    """({date: P/E or None}, {date: why there is none}) from split-adjusted prices and company_eps rows."""
    days, known = sorted(prices), [r["known"] for r in eps]
    out, why = {}, {}
    for d in when:
        k, p = d.isoformat(), last_on(days, d)
        i = bisect.bisect_right(known, k) - 1
        out[k] = None
        if not p:
            why[k] = "no price"
        elif i < 0 or (d - _d(eps[i]["end"])).days > 300:
            why[k] = "no earnings filed"
        elif eps[i]["eps"] <= 0:
            why[k] = "loss"
        elif prices[p] / eps[i]["eps"] > MAX_PE:
            why[k] = "earnings near zero"
        else:
            out[k] = prices[p] / eps[i]["eps"]
    return out, why


def relative(stock: dict, index: dict) -> dict:
    return {k: v / index[k] if v is not None and index.get(k) else None for k, v in stock.items()}


def summarize(series: dict, years: int) -> dict:
    """Now, and the median / low / high over the last `years` years, with where now sits (share of months below)."""
    keys = sorted(series)
    if not keys:
        return {}
    start = add_months(_d(keys[-1]), -12 * years).isoformat()
    window = [series[k] for k in keys if k >= start]
    vals = [v for v in window if v is not None]
    now = series[keys[-1]]
    out = {"now": now, "n": len(vals), "months": len(window)}
    if len(vals) >= 12:
        out.update(median=statistics.median(vals), low=min(vals), high=max(vals))
        if now is not None:
            out["rank"] = sum(v < now for v in vals) / len(vals)
            out["vs_median"] = now / out["median"] - 1
    return out


def earnings_flag(eps: list[dict], years: int = 5) -> str:
    """Says so when current EPS is far from its own recent norm, because then the P/E is too."""
    if not eps:
        return ""
    start = add_months(_d(eps[-1]["end"]), -12 * years).isoformat()
    by_end = {r["end"]: r["eps"] for r in eps if r["end"] >= start}
    if len(by_end) < 8:
        return ""
    med, now = statistics.median(by_end.values()), eps[-1]["eps"]
    if med <= 0 or now <= 0:
        return ""
    if now < 0.6 * med:
        return (f"Trailing EPS (${now:,.2f}) is {1 - now / med:.0%} below its {years}-year median (${med:,.2f}), so the "
                "P/E looks high for reasons that may be temporary.")
    return ""
