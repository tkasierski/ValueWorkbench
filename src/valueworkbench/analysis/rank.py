"""RANK: one row per saved name, so you can compare your own work across the list.

Everything here restates your numbers (targets, model EPS, scenario odds, status changes) next to the market's
(price, Yahoo consensus). Nothing ranks a stock for you; you sort by whichever column you care about.

  Upside            price target / price - 1
  Risk-adjusted     your bear / base / bull prices weighted by your probabilities, vs price
  You vs consensus  your NTM EPS (Model yr 1) / consensus NTM EPS (Yahoo this FY and next, time-weighted) - 1
  P/E now           price / consensus NTM EPS
  P/E at target     price target / your NTM EPS: the multiple your target asks the market to pay
  Multiple change   P/E at target / P/E now - 1
  Relative P/E      P/E now / the market P/E you type (S&P 500 forward P/E)
  Since status      return since your latest status change (Journal track record), and vs SPY
"""
from __future__ import annotations

from .. import market as M
from . import journal as J

SCENARIOS = ("bear", "base", "bull")


def scenario_value(body: dict | None) -> tuple[float | None, str]:
    """Probability-weighted value from your bear / base / bull prices and odds."""
    b = body or {}
    pairs = [((b.get(k) or {}).get("price"), (b.get(k) or {}).get("prob")) for k in SCENARIOS]
    pairs = [(p, w) for p, w in pairs if p is not None and w]
    if not pairs:
        return None, "Double-click to enter bear / base / bull prices and your odds"
    tot = sum(w for _p, w in pairs)
    v = sum(p * w for p, w in pairs) / tot
    note = " · ".join(f"{k} ${(b.get(k) or {}).get('price'):,.2f} @ {(b.get(k) or {}).get('prob'):g}%"
                      for k in SCENARIOS if (b.get(k) or {}).get("price") is not None and (b.get(k) or {}).get("prob"))
    if abs(tot - 100) > 0.5:
        note += f"  (odds add to {tot:g}%, so they're scaled to 100%)"
    return v, note


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def row(cik: str, ticker: str, name: str, bodies: dict, md, market_pe: float | None = None) -> dict:
    """bodies: the saved analyses for this name (targets, journal, journal_log, model, scenarios, moat,
    management, where_to_care); md: cached market data or None."""
    t = bodies.get("targets") or {}
    price = md.price if md else None
    target, buy = t.get("price_target"), t.get("buy_target")
    mres = (bodies.get("model") or {}).get("_result") or {}
    eps_you = mres.get("eps_yr1")
    eps_cons = None
    if md and md.current_fy and md.next_fy:
        eps_cons = M.ntm(md.current_fy.eps, md.next_fy.eps, M.ntm_weight(md.current_fy_end))
    risk_v, risk_note = scenario_value(bodies.get("scenarios"))
    pe_now = _div(price, eps_cons) if eps_cons and eps_cons > 0 else None
    pe_tgt = _div(target, eps_you) if eps_you and eps_you > 0 else None
    events = (bodies.get("journal_log") or {}).get("events") or []
    last = J.latest_status_event(events)
    since = None
    if last and md:
        since = J.returns_since([last], md.daily, md.bench_daily)[0]
    gate = (bodies.get("where_to_care") or {}).get("gate") or {}
    return {
        "cik": cik, "ticker": ticker, "name": name,
        "status": (bodies.get("journal") or {}).get("status", ""),
        "price": price, "buy": buy, "target": target,
        "upside": _div(target, price) - 1 if target and price else None,
        "to_buy": _div(buy, price) - 1 if buy and price else None,
        "risk_value": risk_v, "risk_note": risk_note,
        "risk_upside": _div(risk_v, price) - 1 if risk_v and price else None,
        "eps_you": eps_you, "eps_cons": eps_cons,
        "vs_cons": _div(eps_you, eps_cons) - 1 if eps_you is not None and eps_cons and eps_cons > 0 else None,
        "pe_now": pe_now, "pe_target": pe_tgt,
        "multiple_change": _div(pe_tgt, pe_now) - 1 if pe_tgt and pe_now else None,
        "rel_pe": _div(pe_now, market_pe) if pe_now and market_pe else None,
        "since_at": (last or {}).get("at", "")[:10], "since_status": (last or {}).get("to", ""),
        "since_return": (since or {}).get("stock"), "since_vs_spy": (since or {}).get("excess"),
        "moat": ((bodies.get("moat") or {}).get("_result") or {}).get("value_per_share"),
        "mgmt": ((bodies.get("management") or {}).get("_result") or {}).get("score"),
        "too_hard": bool(gate.get("too_hard")),
    }


ANALYSES = ("targets", "journal", "journal_log", "model", "scenarios", "moat", "management", "where_to_care")


def rows(store, names: list[tuple[str, str, str]], market_pe: float | None = None, md_of=M.cached) -> list[dict]:
    out = []
    for cik, ticker, name in names:
        bodies = {a: store.load_assumptions(cik, a) for a in ANALYSES}
        out.append(row(cik, ticker, name, bodies, md_of(ticker) if ticker else None, market_pe))
    return out
