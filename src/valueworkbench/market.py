"""Market data for the Overview tab: business description, consensus estimates,
monthly total returns, and the company logo.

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
    website: str = ""
    sector: str = ""
    industry: str = ""
    employees: int | None = None
    current_fy: Estimate = field(default_factory=Estimate)
    next_fy: Estimate = field(default_factory=Estimate)
    current_fy_end: str | None = None           # ISO date the current fiscal year ends
    monthly: dict[str, float] = field(default_factory=dict)        # month end -> total return
    bench_monthly: dict[str, float] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "MarketData":
        d = dict(d)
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


def multiples(st, price: float | None, md: MarketData | None = None, today: date | None = None) -> dict:
    """LTM multiples from our SEC statements + price; NTM from Yahoo consensus.

    Returns {"rows": [(label, ltm, ntm, kind)], "market_cap", "ev", "ntm_weight"}.
    kind is "x" for multiples and "%" for yields.
    """
    ltm = next((p.label for p in st.periods if p.kind == "LTM"), st.periods[-1].label if st.periods else None)
    v = (lambda k: st.value(k, ltm)) if ltm else (lambda k: None)
    shares = v("DilutedShares") or v("SharesOutstanding")
    mcap = price * shares if price and shares else None
    debt, cash, sti = v("TotalDebt"), v("Cash"), v("STInvestments")
    ev = mcap + (debt or 0) - (cash or 0) - (sti or 0) if mcap is not None else None
    ebit, da = v("EBIT"), v("DA")
    ebitda = ebit + da if ebit is not None and da is not None else None

    w = ntm_weight(md.current_fy_end, today) if md else None
    n_rev = ntm(md.current_fy.revenue, md.next_fy.revenue, w) if md else None
    n_eps = ntm(md.current_fy.eps, md.next_fy.eps, w) if md else None
    rev = v("Revenue")

    rows = [
        ("P/E", _ratio(mcap, v("NetIncome")), _ratio(price, n_eps), "x"),
        ("EV / Sales", _ratio(ev, rev), _ratio(ev, n_rev), "x"),
        ("EV / EBITDA", _ratio(ev, ebitda), None, "x"),
        ("EV / EBIT", _ratio(ev, ebit), None, "x"),
        ("P / FCF", _ratio(mcap, v("FCF")), None, "x"),
        ("P / Book", _ratio(mcap, v("Equity")), None, "x"),
        ("Earnings yield (EBIT / EV)", _ratio(ebit, ev), None, "%"),
        ("FCF yield", _ratio(v("FCF"), mcap), None, "%"),
        ("Sales growth (NTM vs LTM)", None, (n_rev / rev - 1) if n_rev and rev else None, "%"),
    ]
    return {"rows": rows, "market_cap": mcap, "ev": ev, "ntm_weight": w, "ltm_label": ltm}


def _series(d: dict[str, float]) -> list[tuple[str, float]]:
    return sorted((k, float(x)) for k, x in d.items() if x is not None and not math.isnan(float(x)))


def risk_stats(monthly: dict[str, float], bench: dict[str, float], months: int = 60) -> dict:
    """5y stats on monthly total returns. Downside deviation uses a 0% threshold.

    All figures annualized: returns compound (CAGR), risk scales by sqrt(12).
    """
    s = _series(monthly)[-months:]
    b = dict(_series(bench))
    out = {"months": len(s)}
    if len(s) < 12:
        return out
    r = [x for _, x in s]
    n = len(r)
    growth = 1.0
    peak, mdd, path = 1.0, 0.0, []
    for x in r:
        growth *= 1 + x
        path.append(growth)
        peak = max(peak, growth)
        mdd = min(mdd, growth / peak - 1)
    mean = sum(r) / n
    var = sum((x - mean) ** 2 for x in r) / (n - 1)
    out.update(
        cagr=growth ** (12 / n) - 1,
        vol=math.sqrt(var) * math.sqrt(12),
        downside_dev=math.sqrt(sum(min(x, 0.0) ** 2 for x in r) / n) * math.sqrt(12),
        max_drawdown=mdd,
        path=path,
        start=s[0][0], end=s[-1][0],
    )
    pairs = [(x, b[k]) for k, x in s if k in b]
    if len(pairs) >= 12:
        xs, ys = zip(*pairs)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        cov = sum((x - mx) * (y - my) for x, y in pairs) / (len(pairs) - 1)
        vb = sum((y - my) ** 2 for y in ys) / (len(ys) - 1)
        vs = sum((x - mx) ** 2 for x in xs) / (len(xs) - 1)
        out["beta"] = cov / vb if vb else None
        out["correlation"] = cov / math.sqrt(vb * vs) if vb and vs else None
    return out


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


def _monthly_returns(yf, symbol: str) -> dict[str, float]:
    hist = yf.Ticker(symbol).history(period="6y", interval="1mo", auto_adjust=True)
    if hist is None or hist.empty:
        return {}
    close = hist["Close"].dropna()
    # Yahoo's last monthly bar is the month to date; keep it, it is the latest price
    rets = close.pct_change().dropna()
    return {idx.date().isoformat(): float(x) for idx, x in rets.items()}


def _estimate(df, row: str) -> tuple[float | None, int | None]:
    try:
        if df is None or df.empty or row not in df.index:
            return None, None
        avg = df.loc[row, "avg"]
        n = df.loc[row, "numberOfAnalysts"] if "numberOfAnalysts" in df.columns else None
        return (float(avg) if avg == avg else None), (int(n) if n == n and n is not None else None)
    except Exception:
        return None, None


def fetch(ticker: str) -> MarketData:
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
    try:
        md.monthly = _monthly_returns(yf, sym)
        md.bench_monthly = _monthly_returns(yf, BENCHMARK)
    except Exception as exc:
        md.errors.append(f"returns: {exc}")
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


def load(ticker: str, refresh: bool = False) -> MarketData | None:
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
    if cached and not refresh:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(cached.fetched_at)
        if age.total_seconds() < CACHE_HOURS * 3600:
            return cached
    try:
        md = fetch(ticker)
    except Exception:
        return cached
    if not md.summary and not md.monthly and cached:
        return cached        # offline or blocked: keep the last good copy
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
