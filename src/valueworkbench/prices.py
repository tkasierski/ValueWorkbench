"""Latest share price from Yahoo Finance (via yfinance), with the time it was read.

Prices are an input, not a fact we vouch for: the Buffett Style tab shows where the
price came from and lets you type your own.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass
class Quote:
    price: float
    as_of: str
    source: str


def latest_price(ticker: str) -> Quote | None:
    try:
        import yfinance as yf

        t = yf.Ticker(ticker.replace(".", "-"))
        price = None
        try:
            price = t.fast_info.get("last_price") if hasattr(t.fast_info, "get") else t.fast_info["last_price"]
        except Exception:
            price = None
        if not price:
            hist = t.history(period="5d")
            if hist is not None and not hist.empty:
                price = float(hist["Close"].iloc[-1])
        if not price:
            return None
        return Quote(float(price), datetime.now(timezone.utc).isoformat(timespec="minutes"), "Yahoo Finance")
    except Exception:
        return None
