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
