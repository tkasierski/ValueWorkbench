"""Market data for the Overview tab: business description, consensus estimates,
daily total-return prices (10 years), and the company logo.

Everything here comes from Yahoo Finance (via yfinance) except the logo, which is the
company website's icon. These are inputs we show with their source, not facts we
vouch for. Results are cached on disk for a day so the app opens fast and works
offline with the last copy.

The math (multiples, NTM blend, risk stats) is in plain functions so it can be
tested without a network.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from .config import data_dir

BENCHMARK = "SPY"          # S&P 500 total return proxy (dividends reinvested)
BENCHMARK_LABEL = "S&P 500 (SPY)"
SMALL_CAP = "IWM"          # Russell 2000 total return proxy
SMALL_CAP_LABEL = "Russell 2000 (IWM)"
CACHE_HOURS = 24


@dataclass
class Estimate:
    """Consensus for one fiscal year (Yahoo's '0y' = current FY, '+1y' = next)."""
    revenue: float | None = None
    eps: float | None = None
    analysts: int | None = None


@dataclass
class MarketData:
    ticker: str
    fetched_at: str
    price: float | None = None
    summary: str = ""
    short_summary: str = ""
    short_source: str = ""
    website: str = ""
    sector: str = ""
    industry: str = ""
    employees: int | None = None
    current_fy: Estimate = field(default_factory=Estimate)
    next_fy: Estimate = field(default_factory=Estimate)
    current_fy_end: str | None = None           # ISO date the current fiscal year ends
    daily: dict[str, float] = field(default_factory=dict)          # date -> total-return close (10y)
    bench_daily: dict[str, float] = field(default_factory=dict)
    small_daily: dict[str, float] = field(default_factory=dict)
    raw_daily: dict[str, float] = field(default_factory=dict)      # split-adjusted, not dividend-adjusted
    splits: dict[str, float] = field(default_factory=dict)         # date -> split ratio
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "MarketData":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        d["current_fy"] = Estimate(**(d.get("current_fy") or {}))
        d["next_fy"] = Estimate(**(d.get("next_fy") or {}))
        return cls(**d)


# ----- pure math -----

def ntm_weight(current_fy_end: str | None, today: date | None = None) -> float | None:
    """Share of the next twelve months that falls in the current fiscal year."""
    if not current_fy_end:
        return None
    today = today or date.today()
    days = (date.fromisoformat(current_fy_end[:10]) - today).days
    return min(max(days / 365.0, 0.0), 1.0)


def ntm(cur: float | None, nxt: float | None, w: float | None) -> float | None:
    if cur is None or nxt is None or w is None:
        return None
    return w * cur + (1 - w) * nxt


def _ratio(num, den):
    if num is None or den is None or den == 0:
        return None
    if den < 0:
        return float("nan")      # shown as "n/m": a multiple on a loss means nothing
    return num / den


def _period_multiples(v, price, oe=None, roic=None) -> dict:
    """Trailing multiples for one period, given a value getter and the share price then."""
    shares = v("DilutedShares") or v("SharesOutstanding")
    mcap = price * shares if price and shares else None
    ev = mcap + (v("TotalDebt") or 0) - (v("Cash") or 0) - (v("STInvestments") or 0) if mcap is not None else None
    ebit, da = v("EBIT"), v("DA")
    ebitda = ebit + da if ebit is not None and da is not None else None
    return {
        "P/E": _ratio(mcap, v("NetIncome")),
        "EV / Sales": _ratio(ev, v("Revenue")),
        "EV / EBITDA": _ratio(ev, ebitda),
        "EV / EBIT": _ratio(ev, ebit),
        "P / FCF": _ratio(mcap, v("FCF")),
        "P / Book": _ratio(mcap, v("Equity")),
        "Earnings yield (EBIT / EV)": _ratio(ebit, ev),
        "FCF yield": _ratio(v("FCF"), mcap),
        "Owner earnings yield": _ratio(oe, mcap),
        "ROIC, owner earnings": roic,
        "_mcap": mcap, "_ev": ev,
    }


def price_at(md: MarketData | None, when: date, shares: float | None = None,
             latest_shares: float | None = None) -> float | None:
    """As-traded close on or before `when`, on the same share basis as `shares`.

    Yahoo's history is split-adjusted. Filings report shares as of the time, but later
    10-Ks restate prior years for splits, so we check which basis the reported share
    count is on (closer to today's count = already restated) and match the price to it.
    """
    if not md or not md.raw_daily:
        return None
    key = when.isoformat()
    days = [d for d in md.raw_daily if d <= key]
    if not days:
        return None
    d = max(days)
    if (date.fromisoformat(key) - date.fromisoformat(d)).days > 10:
        return None
    px = md.raw_daily[d]
    factor = 1.0
    for sd, ratio in md.splits.items():
        if sd > d and ratio:
            factor *= ratio
    if factor != 1.0 and shares and latest_shares:
        restated = abs(math.log(shares / latest_shares)) < abs(math.log(shares * factor / latest_shares))
        if not restated:
            px *= factor
    return px


def multiples(st, price: float | None, md: MarketData | None = None, today: date | None = None,
              roic: dict | None = None, years: int = 5) -> dict:
    """LTM multiples from SEC statements + price; NTM from Yahoo consensus; and the average
    of each trailing multiple at the last `years` fiscal year-ends (price at each FY end).

    Returns {"rows": [(label, ltm, avg, ntm, kind)], "market_cap", "ev", "ntm_weight", "avg_years"}.
    kind is "x" for multiples and "%" for yields. Averages skip years with a negative or
    missing denominator, and say how many years they use.
    """
    roic = roic or {}
    ltm = next((p.label for p in st.periods if p.kind == "LTM"), st.periods[-1].label if st.periods else None)
    getter = lambda period: (lambda k: st.value(k, period)) if period else (lambda k: None)
    cur = _period_multiples(getter(ltm), price, roic.get("norm_oe"), roic.get("ltm"))

    latest_sh = getter(ltm)("DilutedShares")
    hist = []
    for p in [p for p in st.periods if p.kind == "FY"][-years:]:
        v = getter(p.label)
        px = price_at(md, p.end.date(), v("DilutedShares"), latest_sh)
        if px:
            hist.append(_period_multiples(v, px, roic.get("oe_fy", {}).get(p.label),
                                          roic.get("roic_fy", {}).get(p.label)))

    def avg(name):
        vals = [h[name] for h in hist if h[name] is not None and not math.isnan(h[name])]
        return (sum(vals) / len(vals), len(vals)) if vals else (None, 0)

    w = ntm_weight(md.current_fy_end, today) if md else None
    n_rev = ntm(md.current_fy.revenue, md.next_fy.revenue, w) if md else None
    n_eps = ntm(md.current_fy.eps, md.next_fy.eps, w) if md else None
    rev = getter(ltm)("Revenue")
    ntm_col = {"P/E": _ratio(price, n_eps), "EV / Sales": _ratio(cur["_ev"], n_rev)}
    kinds = {"Earnings yield (EBIT / EV)": "%", "FCF yield": "%", "Owner earnings yield": "%",
             "ROIC, owner earnings": "%"}
    rows, counts = [], []
    for name, val in cur.items():
        if name.startswith("_"):
            continue
        a, n = avg(name)
        counts.append(n)
        label = name + (" (normalized)" if name in ("Owner earnings yield",) else "")
        rows.append((label, val, a, ntm_col.get(name), kinds.get(name, "x")))
    rows.append(("ROIC, owner earnings (normalized)", roic.get("normalized"), None, None, "%"))
    rows.append(("Sales growth (NTM vs LTM)", None, None, (n_rev / rev - 1) if n_rev and rev else None, "%"))
    return {"rows": rows, "market_cap": cur["_mcap"], "ev": cur["_ev"], "ntm_weight": w, "ltm_label": ltm,
            "avg_years": max(counts) if counts else 0}


PERIODS = {"1M": 1, "3M": 3, "6M": 6, "YTD": None, "1Y": 12, "3Y": 36, "5Y": 60, "10Y": 120}
FREQS = {"D": ("Daily", 252), "W": ("Weekly", 52), "M": ("Monthly", 12)}


def auto_freq(period: str) -> str:
    return "D" if period in ("1M", "3M", "6M", "YTD") else "W" if period in ("1Y", "3Y") else "M"


def period_start(period: str, last: date) -> date:
    if period == "YTD":
        return date(last.year - 1, 12, 31)
    months = PERIODS[period]
    y, m = divmod(last.year * 12 + last.month - 1 - months, 12)
    return date(y, m + 1, min(last.day, 28))


def returns(closes: dict[str, float], freq: str, start: date | None) -> dict[str, float]:
    """Simple returns at the chosen frequency from total-return closes, from `start` on."""
    import pandas as pd

    if not closes:
        return {}
    s = pd.Series(closes, dtype=float)
    s.index = pd.to_datetime(s.index)
    s = s.sort_index().dropna()
    last_day = s.index[-1]
    if freq in ("W", "M"):
        s = s.resample("W-FRI" if freq == "W" else "ME").last().dropna()
        s.index = s.index[:-1].append(pd.DatetimeIndex([last_day]))   # partial period: label it with the real date
    if start is not None:
        # keep the last close on/before start as the base, so the first return starts at `start`
        base = s[s.index <= pd.Timestamp(start)]
        s = pd.concat([base.iloc[-1:], s[s.index > pd.Timestamp(start)]]) if len(base) else s
    r = s.pct_change().dropna()
    return {i.date().isoformat(): float(x) for i, x in r.items()}


def risk_stats(stock: dict[str, float], bench: dict[str, float], per_year: int = 12,
               bench2: dict[str, float] | None = None) -> dict:
    """Stats on periodic total returns. Downside deviation uses a 0% threshold.

    Annualized: returns compound (CAGR over the elapsed periods), risk scales by sqrt(per_year).
    """
    s = sorted((k, float(x)) for k, x in stock.items() if x is not None and not math.isnan(float(x)))
    b = dict(bench)
    out = {"n": len(s)}
    if len(s) < 10:
        return out
    r = [x for _, x in s]
    n = len(r)
    growth = 1.0
    peak, mdd, path = 1.0, 0.0, [1.0]
    for x in r:
        growth *= 1 + x
        path.append(growth)
        peak = max(peak, growth)
        mdd = min(mdd, growth / peak - 1)
    mean = sum(r) / n
    var = sum((x - mean) ** 2 for x in r) / (n - 1)
    years = n / per_year
    out.update(
        total=growth - 1,
        cagr=growth ** (1 / years) - 1 if years >= 1 else None,   # don't annualize under a year
        vol=math.sqrt(var) * math.sqrt(per_year),
        downside_dev=math.sqrt(sum(min(x, 0.0) ** 2 for x in r) / n) * math.sqrt(per_year),
        max_drawdown=mdd,
        path=path,
        path_dates=[s[0][0]] + [k for k, _ in s],   # first point is the base just before the first return
        start=s[0][0], end=s[-1][0],
    )
    for suffix, bb in (("", b), ("2", dict(bench2 or {}))):
        pairs = [(x, bb[k]) for k, x in s if k in bb]
        if len(pairs) >= 10:
            xs, ys = zip(*pairs)
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            cov = sum((x - mx) * (y - my) for x, y in pairs) / (len(pairs) - 1)
            vb = sum((y - my) ** 2 for y in ys) / (len(ys) - 1)
            vs = sum((x - mx) ** 2 for x in xs) / (len(xs) - 1)
            out["beta" + suffix] = cov / vb if vb else None
            out["correlation" + suffix] = cov / math.sqrt(vb * vs) if vb and vs else None
    return out


_ABBR = ("Inc", "Corp", "Co", "Ltd", "L.P", "N.V", "S.A", "U.S", "St", "No", "Jr", "Mr", "Dr", "vs", "e.g", "i.e", "etc")


def sentences(text: str) -> list[str]:
    """Split prose into sentences without breaking on 'Inc.' or 'U.S.'."""
    import re

    out, cur = [], ""
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])", (text or "").strip()):
        cur = f"{cur} {part}".strip() if cur else part
        if not cur.rstrip(".").endswith(_ABBR) and not re.search(r"\b[A-Z]\.$", cur):
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def shorten(text: str, max_sentences: int = 2, max_chars: int = 420) -> str:
    out = ""
    for sent in sentences(text)[:max_sentences]:
        if out and len(out) + len(sent) > max_chars:
            break
        out = f"{out} {sent}".strip()
    return out


WIKI_UA = {"User-Agent": "ValueWorkbench/0.1 (personal research tool)"}


def _get(url: str, **kw):
    """GET with one polite retry on rate limits or server hiccups."""
    import time

    import requests

    for attempt in range(3):
        r = requests.get(url, headers=WIKI_UA, timeout=15, **kw)
        if r.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
            r.raise_for_status()
            return r
        time.sleep(2 * (attempt + 1))


def wikipedia_summary(cik: str) -> str:
    """Lead of the company's English Wikipedia article, found by SEC CIK on Wikidata (P5531)."""
    cik10 = str(cik).zfill(10)
    q = ('SELECT ?article WHERE { VALUES ?cik { "%s" "%s" } ?item wdt:P5531 ?cik . '
         '?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . } LIMIT 1') % (cik10, cik10.lstrip("0"))
    r = _get("https://query.wikidata.org/sparql", params={"query": q, "format": "json"})
    rows = r.json()["results"]["bindings"]
    if not rows:
        return ""
    title = rows[0]["article"]["value"].rsplit("/", 1)[-1]
    r = _get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{title}")
    return r.json().get("extract", "")


def domain_of(website: str) -> str:
    if not website:
        return ""
    host = urlparse(website if "://" in website else "https://" + website).hostname or ""
    return host[4:] if host.startswith("www.") else host


# ----- fetching (network) -----

def _cache_dir() -> Path:
    p = data_dir() / "market"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _yf_symbol(ticker: str) -> str:
    return ticker.upper().replace(".", "-")


def _daily_closes(yf, symbol: str) -> dict[str, float]:
    """10 years of daily closes adjusted for splits and dividends (total return)."""
    hist = yf.Ticker(symbol).history(period="10y", interval="1d", auto_adjust=True)
    if hist is None or hist.empty:
        return {}
    close = hist["Close"].dropna()
    return {idx.date().isoformat(): round(float(x), 6) for idx, x in close.items()}


def _estimate(df, row: str) -> tuple[float | None, int | None]:
    try:
        if df is None or df.empty or row not in df.index:
            return None, None
        avg = df.loc[row, "avg"]
        n = df.loc[row, "numberOfAnalysts"] if "numberOfAnalysts" in df.columns else None
        return (float(avg) if avg == avg else None), (int(n) if n == n and n is not None else None)
    except Exception:
        return None, None


def fetch(ticker: str, cik: str | None = None) -> MarketData:
    import yfinance as yf

    sym = _yf_symbol(ticker)
    md = MarketData(ticker=ticker.upper(), fetched_at=datetime.now(timezone.utc).isoformat(timespec="minutes"))
    t = yf.Ticker(sym)
    try:
        info = t.info or {}
        md.summary = info.get("longBusinessSummary") or ""
        md.website = info.get("website") or ""
        md.sector = info.get("sector") or ""
        md.industry = info.get("industry") or ""
        md.employees = info.get("fullTimeEmployees")
        md.price = info.get("currentPrice") or info.get("regularMarketPrice")
        fye = info.get("nextFiscalYearEnd")
        if fye:
            md.current_fy_end = datetime.fromtimestamp(int(fye), timezone.utc).date().isoformat()
    except Exception as exc:
        md.errors.append(f"profile: {exc}")
    for attr, field_ in (("revenue_estimate", "revenue"), ("earnings_estimate", "eps")):
        try:
            df = getattr(t, attr)
            for row, est in (("0y", md.current_fy), ("+1y", md.next_fy)):
                val, n = _estimate(df, row)
                setattr(est, field_, val)
                est.analysts = est.analysts or n
        except Exception as exc:
            md.errors.append(f"{attr}: {exc}")
    # each series on its own: one failed download (benchmark, rate limit) must not blank the others
    for field_, symbol in (("daily", sym), ("bench_daily", BENCHMARK), ("small_daily", SMALL_CAP)):
        for attempt in range(2):
            try:
                setattr(md, field_, _daily_closes(yf, symbol))
                break
            except Exception as exc:
                if attempt:
                    md.errors.append(f"{field_}: {exc}")
    for attempt in range(2):
        try:
            raw = t.history(period="10y", interval="1d", auto_adjust=False)
            if raw is not None and not raw.empty:
                md.raw_daily = {i.date().isoformat(): round(float(x), 4) for i, x in raw["Close"].dropna().items()}
                if "Stock Splits" in raw.columns:
                    md.splits = {i.date().isoformat(): float(x) for i, x in raw["Stock Splits"].items() if x}
                break
        except Exception as exc:
            if attempt:
                md.errors.append(f"prices as traded: {exc}")
    if cik:
        try:
            wiki = wikipedia_summary(cik)
            if wiki:
                md.short_summary, md.short_source = shorten(wiki, 2, 420), "Wikipedia"
        except Exception as exc:
            md.errors.append(f"wikipedia: {exc}")
    if not md.short_summary and md.summary:
        short = shorten(md.summary)
        if len(short) < len(md.summary):
            md.short_summary, md.short_source = short, "Yahoo Finance (first sentences)"
    if md.price is None:
        try:
            md.price = float(t.history(period="5d")["Close"].iloc[-1])
        except Exception:
            pass
    return md


def cached(ticker: str) -> MarketData | None:
    """Last saved copy, never touching the network."""
    path = _cache_dir() / f"{_yf_symbol(ticker)}.json"
    try:
        return MarketData.from_dict(json.loads(path.read_text())) if path.exists() else None
    except Exception:
        return None


def load(ticker: str, refresh: bool = False, cik: str | None = None) -> MarketData | None:
    """Cached market data, refreshed when older than a day (or on request).

    Set VALUEWORKBENCH_OFFLINE=1 to never touch the network (tests use this).
    """
    if os.environ.get("VALUEWORKBENCH_OFFLINE"):
        return None
    path = _cache_dir() / f"{_yf_symbol(ticker)}.json"
    cached = None
    if path.exists():
        try:
            cached = MarketData.from_dict(json.loads(path.read_text()))
        except Exception:
            cached = None
    if cached and not refresh and cached.daily and cached.small_daily and cached.raw_daily:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(cached.fetched_at)
        if age.total_seconds() < CACHE_HOURS * 3600:
            return cached
    try:
        md = fetch(ticker, cik)
    except Exception:
        return cached
    if not md.summary and not md.daily and cached:
        return cached        # offline or blocked: keep the last good copy
    if cached:               # a partial failure keeps the last good copy of what failed
        for f in ("daily", "bench_daily", "small_daily", "raw_daily", "splits"):
            if not getattr(md, f) and getattr(cached, f):
                setattr(md, f, getattr(cached, f))
    path.write_text(json.dumps(md.to_dict()))
    return md


def logo(website: str) -> bytes | None:
    """The company website's icon (via Google's favicon service), cached on disk."""
    dom = domain_of(website)
    if not dom or os.environ.get("VALUEWORKBENCH_OFFLINE"):
        return None
    path = _cache_dir() / f"logo_{dom}.png"
    if path.exists():
        return path.read_bytes()
    try:
        import requests

        r = requests.get("https://www.google.com/s2/favicons", params={"domain": dom, "sz": 128}, timeout=10)
        if r.ok and r.content and r.headers.get("content-type", "").startswith("image"):
            path.write_bytes(r.content)
            return r.content
    except Exception:
        pass
    return None


def five_year_beta(md: MarketData | None, benchmark: str = "sp") -> float | None:
    """5y monthly beta vs the S&P 500 (or Russell 2000), the Model's suggested beta."""
    if not md or not md.daily:
        return None
    last = date.fromisoformat(max(md.daily))
    start = period_start("5Y", last)
    bench = md.small_daily if benchmark == "r2k" else md.bench_daily
    return risk_stats(returns(md.daily, "M", start), returns(bench, "M", start), 12).get("beta")
