"""Valuation blend: your per-share values from each method, weighted the way you choose.

Nothing here forms a view. It takes the values you already produced (Buffett Style, the DCF
model, peer-implied comps, your own number) and the weights you set, and does the arithmetic:

    blended = sum(w_i * v_i) / sum(w_i)    over methods that have a value and a weight > 0

so a method with no value yet drops out and the remaining weights renormalize. Reverse DCF and
Theoretical Loss are context (what the price implies, how much you could lose), never weighted.
"""
from __future__ import annotations

import math
import statistics

METHODS = [("buffett", "Buffett Style"), ("model", "DCF model"), ("comps", "Comps (peer median multiples)"),
           ("own", "Your own value")]
DEFAULT_WEIGHTS = {"buffett": 50.0, "model": 50.0, "comps": 0.0, "own": 0.0}
DEFAULT_MOS = 0.20
COMPS_ALL = "median"          # comps basis: median of every peer-multiple implied value


def _ok(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def blend(values: dict, weights: dict) -> dict:
    """values: {method: value per share or None}; weights: {method: weight, any scale}.

    Returns {"value": blended or None, "shares": {method: normalized weight}, "total": sum of the
    weights used}. Methods without a value, or with a zero / negative / missing weight, are left out.
    """
    used = {k: float(weights.get(k) or 0) for k, v in values.items()
            if _ok(v) and _ok(weights.get(k)) and float(weights.get(k)) > 0}
    total = sum(used.values())
    if not used or total <= 0:
        return {"value": None, "shares": {}, "total": 0.0}
    value = sum(w * values[k] for k, w in used.items()) / total
    return {"value": value, "shares": {k: w / total for k, w in used.items()}, "total": total}


def upside(value, price):
    return value / price - 1 if _ok(value) and _ok(price) and price > 0 else None


def buy_price(value, mos):
    """Value less your required margin of safety (mos as a fraction, 0.20 = 20%)."""
    if not _ok(value) or not _ok(mos):
        return None
    return value * (1 - mos)


def comps_value(implied: list[dict], basis: str = COMPS_ALL):
    """implied: rows from comps.implied() (key, per_share). basis: a multiple key, or COMPS_ALL for
    the median of every multiple that gives a positive per-share value."""
    vals = {r["key"]: r.get("per_share") for r in implied or []}
    if basis != COMPS_ALL:
        v = vals.get(basis)
        return v if _ok(v) and v > 0 else None
    good = [v for v in vals.values() if _ok(v) and v > 0]
    return statistics.median(good) if good else None


def from_body(body: dict | None, default_mos: float | None = None) -> dict:
    """Saved settings for one company, with defaults filled in."""
    body = body or {}
    w = dict(DEFAULT_WEIGHTS)
    for k, v in (body.get("weights") or {}).items():
        if k in w and _ok(v):
            w[k] = float(v)
    mos = body.get("mos")
    if not _ok(mos):
        mos = default_mos if _ok(default_mos) else DEFAULT_MOS
    own = body.get("own_value")
    return {"weights": w, "mos": float(mos), "own_value": float(own) if _ok(own) and own > 0 else None,
            "comps_basis": body.get("comps_basis") or COMPS_ALL, "mos_set": _ok(body.get("mos"))}


def to_body(state: dict) -> dict:
    b = {"weights": dict(state["weights"]), "own_value": state.get("own_value"),
         "comps_basis": state.get("comps_basis") or COMPS_ALL}
    if state.get("mos_set"):
        b["mos"] = state["mos"]
    return b
