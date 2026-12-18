"""CRITICAL FACTORS (TAP): your newsworthy factors, scored, sized against Where to Care.

The app never writes factors. You type or paste them; pasted rows arrive unscored and count
for nothing until you score them. T = E + P + I + C; the top 3 by T (plus anything you pin)
are your critical factors. E stays yours: the app only flags when your own sizing disagrees.

Sizing (one number, unit set by the zone), converted to an estimated EPS impact:
  P   % price change            -> pct x revenue (or segment revenue), straight to pre-tax
  V   % volume or $mm revenue   -> revenue change x incremental margin
  OC  $mm cost (positive = more) -> -$ pre-tax
  O-interest  $mm pre-tax       -> $ pre-tax
  O-tax       rate points       -> EPS change = -points / (1 - t)
  O-shares    mm shares (+ issued, - bought back), or $mm buyback (negative $ / price)
  EPS impact % = pre-tax $ x (1 - t) / shares / EPS base
"""
from __future__ import annotations

import re

ZONES = {"V": "Volume", "P": "Pricing", "OC": "Operating cost", "O-tax": "Other: tax rate",
         "O-shares": "Other: share count", "O-interest": "Other: interest / other income", "N": "None"}
# $ and share sizes are typed in millions ($mm, mm shares).
SIZE_UNITS = {"V": ["% volume", "$mm revenue"], "P": ["% price"], "OC": ["$mm cost"], "O-tax": ["tax points"],
              "O-shares": ["mm shares", "$mm buyback"], "O-interest": ["$mm pre-tax"], "N": [""]}
KNOW = ["K", "U-R", "U-I"]
SCORE_KEYS = ("E", "P", "I", "C")
FIELDS = ["text", "E", "zone", "P", "know", "source", "I", "C", "segment", "size", "size_unit", "recurring",
          "keywords", "pinned", "note"]
NEVER_CRITICAL = ("Never critical on their own: macro (GDP, rates, FX), commodity prices, Fed or political "
                  "events. Nobody forecasts them reliably. Use the overreactions they cause instead.")
STOP = set("""a an and are as at be by for from has have in into is it its of on or that the this to was
were will with would could should their they them than then over under more less new can may about
""".split())


def blank() -> dict:
    return {"text": "", "E": None, "zone": "N", "P": None, "know": "", "source": "", "I": None, "C": None,
            "segment": "", "size": None, "size_unit": "", "recurring": True, "keywords": "", "pinned": False,
            "note": ""}


def _score(x):
    try:
        v = int(float(str(x).strip()))
    except (TypeError, ValueError):
        return None
    return v if 1 <= v <= 5 else None


def suggest_keywords(text: str, n: int = 4) -> str:
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", text)]
    seen = []
    for w in words:
        if w not in STOP and w not in seen:
            seen.append(w)
    return ", ".join(seen[:n])


def parse_paste(text: str) -> list[dict]:
    """One factor per line; bullets and numbering stripped. Tab-separated lines (from Excel) are
    read in TAP order: factor, E, Zone, P, K/U-R/U-I, Source, I, C. Scores land blank unless given."""
    out = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        cols = raw.split("\t")
        name = re.sub(r"^\s*(?:[-*•·]+|\(?\d+[.)]|\d+\s*[-:])\s*", "", cols[0]).strip()
        if not name or name.lower() in ("factor", "newsworthy factor", "factors"):
            continue
        f = blank()
        f["text"] = name
        if len(cols) > 1:
            get = lambda i: cols[i].strip() if len(cols) > i else ""
            f["E"], f["P"], f["I"], f["C"] = _score(get(1)), _score(get(3)), _score(get(6)), _score(get(7))
            z = get(2).upper()
            f["zone"] = {"V": "V", "P": "P", "OC": "OC", "O": "O-interest", "N": "N"}.get(z, "N")
            f["know"] = get(4) if get(4) in KNOW else ""
            f["source"] = get(5)
        f["keywords"] = suggest_keywords(name)
        out.append(f)
    return out


def total(f: dict):
    vals = [f.get(k) for k in SCORE_KEYS]
    return sum(vals) if all(v is not None for v in vals) else None


def critical(factors: list[dict], n: int = 3) -> list[int]:
    """Indices of critical factors: top n scored by T, plus any pinned."""
    scored = sorted(((total(f), -i, i) for i, f in enumerate(factors) if total(f) is not None), reverse=True)
    top = {i for _t, _n, i in scored[:n]}
    return sorted(top | {i for i, f in enumerate(factors) if f.get("pinned")})


def eps_impact(f: dict, active: dict, revenue: float | None, segments: dict | None = None) -> dict:
    """{'pretax': $, 'pct': EPS impact as a fraction, 'formula': text} or pct None if it can't be sized."""
    out = {"pretax": None, "pct": None, "formula": ""}
    size = f.get("size")
    zone_unit = f.get("size_unit") or ""
    if size is not None and (zone_unit.startswith("$") or zone_unit == "mm shares"):
        size = size * 1e6
    eps, tax, shares, margin = (active.get(k) for k in ("eps", "tax", "shares", "margin"))
    zone, unit = f.get("zone", "N"), f.get("size_unit") or (SIZE_UNITS.get(f.get("zone", "N")) or [""])[0]
    if size is None or zone == "N" or not eps or not shares or eps <= 0 or tax is None:
        return out
    base_rev = (segments or {}).get(f.get("segment")) or revenue
    where = f"{f.get('segment')} revenue" if (segments or {}).get(f.get("segment")) else "revenue"
    mm = lambda x: f"${x / 1e6:,.1f}M"
    if zone == "O-tax":
        out["pct"] = -size / 100 / (1 - tax)
        out["formula"] = f"-{size:.2f} pts / (1 - {tax:.1%}) = {out['pct']:+.1%} of EPS"
        return out
    if zone == "O-shares":
        d = size if unit == "mm shares" else (-size / active["price"] if active.get("price") else None)
        if d is None:
            return out
        out["pct"] = shares / (shares + d) - 1
        out["formula"] = f"{shares / 1e6:,.1f}M / ({shares / 1e6:,.1f}M {d / 1e6:+,.1f}M) - 1 = {out['pct']:+.1%}"
        return out
    if zone == "P":
        if not base_rev:
            return out
        pre = size / 100 * base_rev
        how = f"{size:+.1f}% x {where} {mm(base_rev)}"
    elif zone == "V":
        if margin is None:
            return out
        rev_chg = size / 100 * base_rev if unit == "% volume" and base_rev else (size if unit != "% volume" else None)
        if rev_chg is None:
            return out
        pre = rev_chg * margin
        how = f"{mm(rev_chg)} revenue x {margin:.1%} incr. margin"
    elif zone == "OC":
        pre = -size
        how = f"-{mm(size)} cost"
    else:
        pre = size
        how = mm(size)
    out["pretax"] = pre
    out["pct"] = pre * (1 - tax) / shares / eps
    out["formula"] = (f"{how} x (1 - {tax:.1%}) / {shares / 1e6:,.1f}M sh = ${pre * (1 - tax) / shares:,.3f}"
                      f" = {out['pct']:+.1%} of EPS {eps:,.2f}")
    if not f.get("recurring", True):
        out["formula"] += " (one-time: that year only)"
    return out


def disagreement(f: dict, pct, materiality: float) -> str:
    e = f.get("E")
    if e is None or pct is None:
        return ""
    a = abs(pct)
    if e >= 4 and a < materiality / 2:
        return f"E = {e} but your sizing gives {a:.1%} EPS impact (threshold {materiality:.0%})."
    if e <= 2 and a >= materiality:
        return f"E = {e} but your sizing gives {a:.1%} EPS impact, above the {materiality:.0%} threshold."
    return ""
