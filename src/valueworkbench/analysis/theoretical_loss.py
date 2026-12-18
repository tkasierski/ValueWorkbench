"""THEORETICAL LOSS: how much could I lose? Your template's tab, three ways, downside first.

1. Tangible book floor
     total assets - total liabilities - off-balance-sheet liabilities - preferred - goodwill & intangibles
     = tangible book; / diluted shares = TBV per share (floored at 0)
     max loss = TBV per share / price - 1
2. Haircut liquidation
     current assets at fire-sale haircuts (cash 0%, receivables 25%, inventory 50%, prepaid and other 100%)
     less all claims (liabilities, off-balance-sheet, preferred) at 0% haircut
     residual (floored at 0) / shares;  loss = residual per share / price - 1
3. Market history (1-year horizon, from the price history)
     biggest drawdown, historical 95% VaR and CVaR of rolling 12-month total returns
     expected loss per share = average of the three x price
Position: shares = position $ / price; expected $ loss = expected loss per share x shares.

Fixes against the workbook: shares purchased was position / (-price) (negative shares), and the
last % was expected loss / position - 1; here it is expected loss / position.
Every input has a suggested value and your override; balance sheet values are the latest filed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

HAIRCUTS = {"cash": 0.0, "receivables": 0.25, "other_receivables": 0.25, "inventory": 0.50, "prepaid": 1.0,
            "other_current": 1.0}
CA_LINES = [("cash", "Cash & short-term investments"), ("receivables", "Accounts receivable"),
            ("other_receivables", "Other receivables"), ("inventory", "Inventory"),
            ("prepaid", "Prepaid expenses"), ("other_current", "Other current assets")]
BS_LINES = [("assets", "Total assets"), ("liabilities", "Total liabilities"),
            ("off_bs", "Off-balance-sheet liabilities"), ("preferred", "Preferred / stock other than common"),
            ("gw_intang", "Goodwill and intangible assets"), ("shares", "Diluted shares"), ("price", "Price per share")]
MKT_LINES = [("drawdown", "Biggest drawdown (10y)"), ("var", "95% VaR, 12-month"), ("cvar", "95% CVaR, 12-month")]


@dataclass
class TLInputs:
    overrides: dict = field(default_factory=dict)     # key -> value (balance sheet $, haircuts, market %)
    position: float | None = None                     # $ position size

    def body(self) -> dict:
        return {"overrides": self.overrides, "position": self.position}

    @classmethod
    def from_body(cls, b) -> "TLInputs":
        b = b or {}
        return cls(dict(b.get("overrides") or {}), b.get("position"))


def _latest_bs(st):
    return st.periods[-1].label if st.periods else None


def suggestions(st, price=None, daily: dict | None = None) -> dict:
    """Suggested inputs: latest balance sheet, LTM diluted shares, price, market-history losses."""
    lab = _latest_bs(st)
    v = lambda k: st.value(k, lab) if lab else None
    tl = v("Liabilities")
    if tl is None and v("Assets") is not None and v("Equity") is not None:
        tl = v("Assets") - v("Equity")
    s = {"assets": v("Assets"), "liabilities": tl, "off_bs": None, "preferred": v("PreferredStock"),
         "gw_intang": (v("Goodwill") or 0) + (v("Intangibles") or 0) if (v("Goodwill") or v("Intangibles")) else None,
         "shares": v("DilutedShares") or v("SharesOutstanding"), "price": price,
         "cash": (v("Cash") or 0) + (v("STInvestments") or 0) if v("Cash") is not None else None,
         "receivables": v("Receivables"), "other_receivables": None, "inventory": v("Inventory"),
         "prepaid": v("Prepaid"), "other_current": v("OtherCurrentAssets")}
    s.update({f"hc_{k}": h for k, h in HAIRCUTS.items()})
    s.update(market_losses(daily))
    s["_period"] = lab
    return s


def market_losses(daily: dict | None, horizon_months: int = 12) -> dict:
    out = {"drawdown": None, "var": None, "cvar": None}
    if not daily:
        return out
    px = pd.Series(daily, dtype=float)
    px.index = pd.to_datetime(px.index)
    m = px.sort_index().resample("ME").last().dropna()
    if len(m) < horizon_months + 12:
        return out
    out["drawdown"] = float((m / m.cummax() - 1).min())
    r = (m / m.shift(horizon_months) - 1).dropna().to_numpy()
    q = float(np.quantile(r, 0.05))
    out["var"] = min(q, 0.0)
    tail = r[r <= q]
    out["cvar"] = min(float(tail.mean()), 0.0) if len(tail) else None
    return out


def compute(sugg: dict, inp: TLInputs) -> dict:
    o = inp.overrides or {}
    a = {k: (o[k] if o.get(k) is not None else sugg.get(k)) for k in set(sugg) | set(o)}
    g = lambda k: a.get(k) or 0.0
    out = {"active": a, "notes": []}
    price, shares = a.get("price"), a.get("shares")
    if not price or not shares:
        out["notes"].append("Needs a price and diluted shares.")
        return out
    tbv = g("assets") - g("liabilities") - g("off_bs") - g("preferred") - g("gw_intang")
    tbvps = max(0.0, tbv / shares)
    out.update(tbv=tbv, tbvps=tbvps, tbv_loss=tbvps / price - 1)
    rows, rec = [], 0.0
    for k, label in CA_LINES:
        val, hc = a.get(k), a.get(f"hc_{k}", HAIRCUTS[k])
        fire = (val or 0) * (1 - (hc or 0))
        rec += fire
        rows.append({"key": k, "label": label, "value": val, "haircut": hc, "fire": fire})
    claims = g("liabilities") + g("off_bs") + g("preferred")
    resid = max(rec - claims, 0.0)
    out.update(ca_rows=rows, recoverable=rec, claims=claims, residual=resid, residual_ps=resid / shares,
               liq_loss=resid / shares / price - 1)
    mk = [a.get(k) for k, _l in MKT_LINES]
    per = [x * price for x in mk if x is not None]
    out["market_per_share"] = {k: (a.get(k) * price if a.get(k) is not None else None) for k, _l in MKT_LINES}
    out["expected_loss_ps"] = sum(per) / len(per) if per else None
    out["expected_loss_pct"] = out["expected_loss_ps"] / price if per else None
    if inp.position and out["expected_loss_ps"] is not None:
        sh = inp.position / price
        out.update(position=inp.position, shares_bought=sh, expected_loss_usd=out["expected_loss_ps"] * sh,
                   expected_loss_pos=out["expected_loss_ps"] * sh / inp.position)
    if not a.get("receivables") and not a.get("inventory"):
        out["notes"].append("No receivables or inventory tagged: check the balance sheet and type them in.")
    return out
