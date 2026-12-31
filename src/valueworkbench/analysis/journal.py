"""JOURNAL: your thesis, your kill criteria, and a dated log. The app only checks the numbers.

A kill criterion is written as the condition that would make you sell or pass ("kill if ROIC < 12%").
Tie it to a metric the app already computes and it is checked on every load; leave it Manual for
anything qualitative and set its status yourself. Tripped criteria are flagged on the tab and the
status bar. Nothing is ever sold, scored or decided for you.
"""
from __future__ import annotations

from datetime import date

STATUSES = ["Researching", "Watching", "Owned", "Sold", "Passed"]
MANUAL = "Manual"
OPS = ["<", "<=", ">", ">="]
MANUAL_STATES = ["OK", "WATCH", "TRIPPED"]
# key -> (label, kind) ; kind: % (typed as percent), x, $, $mm, n
METRICS = {
    "price": ("Share price", "$"),
    "price_vs_buy": ("Price / your buy target", "x"),
    "price_vs_target": ("Price / your price target", "x"),
    "rev_growth_fy": ("Revenue growth, last FY", "%"),
    "op_margin_ltm": ("Operating margin, LTM", "%"),
    "roic_ltm": ("Owner-earnings ROIC, LTM", "%"),
    "net_debt_ebitda": ("Net debt / EBITDA, LTM", "x"),
    "altman_z": ("Altman Z, latest", "n"),
    "beneish_m": ("Beneish M, latest FY", "n"),
    "insider_net_sell": ("Insider net open-market selling, 12m ($mm)", "$mm"),
    "moat_score": ("Your moat score (0-100)", "n"),
    "implied_cap": ("Reverse DCF implied advantage period (yrs)", "n"),
}


def blank() -> dict:
    return {"text": "", "metric": MANUAL, "op": "<", "threshold": None, "manual": "OK", "note": "", "checked": ""}


def to_display(v, kind):
    if v is None:
        return None
    return v * 100 if kind == "%" else (v / 1e6 if kind == "$mm" else v)


def fmt(v, kind) -> str:
    if v is None:
        return ""
    if kind == "%":
        return f"{v * 100:.1f}%"
    if kind == "$":
        return f"${v:,.2f}"
    if kind == "$mm":
        return f"{v / 1e6:,.1f}"
    if kind == "x":
        return f"{v:.2f}x"
    return f"{v:,.2f}"


def evaluate(c: dict, metrics: dict) -> dict:
    """{'status': OK / TRIPPED / NO DATA / WATCH, 'current': raw value or None, 'text': shown value}"""
    m = c.get("metric") or MANUAL
    if m == MANUAL or m not in METRICS:
        return {"status": c.get("manual") or "OK", "current": None, "text": "", "auto": False}
    kind = METRICS[m][1]
    v = metrics.get(m)
    thr = c.get("threshold")
    if v is None or thr is None:
        return {"status": "NO DATA" if v is None else "SET A THRESHOLD", "current": v, "text": fmt(v, kind),
                "auto": True}
    d = to_display(v, kind)
    hit = {"<": d < thr, "<=": d <= thr, ">": d > thr, ">=": d >= thr}[c.get("op", "<")]
    return {"status": "TRIPPED" if hit else "OK", "current": v, "text": fmt(v, kind), "auto": True}


def tripped(criteria: list[dict], metrics: dict) -> list[int]:
    return [i for i, c in enumerate(criteria) if c.get("text") and evaluate(c, metrics)["status"] == "TRIPPED"]


def today() -> str:
    return date.today().isoformat()


# ----- TRACK RECORD ("journal_log") -----
# Saved as its own analysis so an older app on the other device can't drop it when it re-saves "journal":
#   {"events": [{"at": ISO-8601 UTC, "kind": "status"|"price_target"|"buy_target", "from": old, "to": new,
#                "price": price at that moment or None}]}
# Events are only ever appended (sync keeps additions made on both devices).
EVENT_KINDS = {"status": "Status", "price_target": "Price target", "buy_target": "Buy target"}


def now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def log_event(body: dict | None, kind: str, frm, to, price: float | None, at: str | None = None) -> dict:
    """A copy of the journal_log body with one event appended."""
    events = [dict(e) for e in (body or {}).get("events", [])]
    events.append({"at": at or now_iso(), "kind": kind, "from": frm, "to": to,
                   "price": round(float(price), 4) if price else None})
    return {"events": events}


def event_date(e: dict) -> str:
    return str(e.get("at") or "")[:10]


def close_on_or_before(daily: dict | None, day: str) -> tuple[str, float] | None:
    days = [d for d in (daily or {}) if d <= day]
    if not days:
        return None
    d = max(days)
    return d, daily[d]


def total_return(daily: dict | None, start: str, end: str | None = None) -> float | None:
    """Total return between the last close on or before `start` and the last close on or before `end`
    (default: the latest close). None when the series doesn't reach back to `start`."""
    if not daily:
        return None
    if start < min(daily):
        return None
    a = close_on_or_before(daily, start)
    b = close_on_or_before(daily, end or max(daily))
    if not a or not b or not a[1]:
        return None
    return b[1] / a[1] - 1


def peer_average(peer_dailies: list[dict], start: str, end: str | None = None) -> tuple[float | None, int]:
    """Equal-weight average total return of your other names since `start`; names without history are left out."""
    rs = [r for r in (total_return(d, start, end) for d in peer_dailies or []) if r is not None]
    return (sum(rs) / len(rs) if rs else None), len(rs)


def returns_since(events: list[dict], daily: dict | None, bench_daily: dict | None, at_date: str | None = None,
                  peer_dailies: list[dict] | None = None) -> list[dict]:
    """Each event with what happened since it, up to `at_date` (default: latest close):
    stock / spy / excess (stock - spy) / peers (average of your other names) / n_peers."""
    out = []
    for e in events or []:
        d = event_date(e)
        s = total_return(daily, d, at_date)
        b = total_return(bench_daily, d, at_date)
        p, n = peer_average(peer_dailies or [], d, at_date)
        out.append(dict(e, stock=s, spy=b, excess=(s - b) if s is not None and b is not None else None,
                        peers=p, n_peers=n))
    return out


def latest_status_event(events: list[dict]) -> dict | None:
    st = [e for e in events or [] if e.get("kind") == "status"]
    return max(st, key=lambda e: e.get("at") or "") if st else None
