"""Suggestions for filed lines the app couldn't place, so mapping is a click, not a hunt.

For each unmapped line on the latest 10-K / 10-Q we rank our lines on the same statement by:
  - label likeness (the filing's label vs our label and the tag names we look for),
  - whether our line is empty for that period (a gap this line could fill),
  - whether our line already shows the same number (then it's a duplicate: nothing to do).
Small lines (under 1% of revenue, or of total assets for the balance sheet) are flagged so the
list can start with what matters. Nothing is mapped without your click.
"""
from __future__ import annotations

import re

import pandas as pd

from .mapping import line_homes
from .statements import StatementSet

STOP = {"and", "of", "the", "in", "to", "for", "from", "net", "total", "other", "s", "by", "used", "provided",
        "on", "or", "a", "at", "attributable", "per", "member", "including", "excluding"}


# Lines the app never needs (totals it derives, roll-forward lines, equity detail, basic share counts).
NO_NEED = ("total liabilities and", "beginning of", "end of period", "end of year", "additional paid-in",
           "accumulated other comprehensive", "treasury stock", "common stock and paid-in", "retained earnings",
           "cash paid", "supplemental", "noncontrolling interest")


GENERIC = {"asset", "liabilitie", "liability", "current", "noncurrent", "long", "term", "expense", "income",
           "cash", "payable", "receivable", "operating", "activitie", "equivalent", "short", "value"}


def words(text: str) -> set[str]:
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    ws = re.findall(r"[a-z]+", t.lower())
    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in ws if w not in STOP}


def _period_for(st: StatementSet, end) -> str | None:
    end = pd.Timestamp(end).normalize()
    for p in st.periods:
        if p.kind in ("FY", "LTM") and pd.Timestamp(p.end).normalize() == end:
            return p.label
    return None


def scale(st: StatementSet, statement: str) -> float | None:
    key = "Assets" if statement == "BS" else "Revenue"
    for lab in reversed(st.fy_labels()):
        v = st.value(key, lab)
        if v:
            return abs(v)
    return None


def suggest(row: pd.Series, st: StatementSet, top: int = 3) -> list[dict]:
    """[{key, label, score, why, duplicate}] best first, for one unmapped filed row."""
    homes = line_homes()
    fw = words(row["label"])
    period = _period_for(st, row["end"])
    val = float(row["value"])
    out = []
    for key, (item, stmt) in homes.items():
        if stmt != row["statement"]:
            continue
        ow = words(item.label).union(*[words(t) for t in item.tags])
        if not fw or not ow:
            continue
        shared = fw & ow
        if not shared - GENERIC:                 # "assets", "current"... alone prove nothing
            continue
        sim = len(shared) / len(fw)              # how much of the filing's label our line explains
        if sim < 0.34:
            continue
        lw = words(item.label)
        sim = 0.7 * sim + 0.3 * (len(fw & lw) / len(lw) if lw else 0)
        have = st.value(key, period) if period else None
        score, why, dup = sim, [f"label match {sim:.0%}"], False
        if have is None:
            score += 0.15
            why.append("our line is empty for this period")
        elif abs(abs(have) - abs(val)) <= 0.01 * max(abs(have), 1):
            dup = True
            why.append("our line already shows this number")
        else:
            score -= 0.15
            why.append("would replace what our line shows now")
        out.append({"key": key, "label": item.label, "score": score, "why": "; ".join(why), "duplicate": dup})
    out.sort(key=lambda d: -d["score"])
    return out[:top]


def table(unmapped: pd.DataFrame, st: StatementSet, ignored: set[str] | None = None) -> pd.DataFrame:
    """Latest value per unmapped filed line, with best suggestion, size flag and ignore flag; biggest first."""
    if unmapped is None or unmapped.empty:
        return pd.DataFrame()
    latest = unmapped.sort_values("end", ascending=False).drop_duplicates(["statement", "concept"]).copy()
    rows = []
    for _, r in latest.iterrows():
        s = suggest(r, st, top=3)
        best = s[0] if s and s[0]["score"] >= 0.6 else None
        lab = str(r["label"]).lower()
        no_need = any(p in lab for p in NO_NEED) or (r["statement"] == "CF" and lab.startswith("net income")) \
            or (r["statement"] == "IS" and "basic" in lab)
        sc = scale(st, r["statement"])
        rows.append({**r.to_dict(), "suggestions": s, "best": best,
                     "small": bool(sc and abs(r["value"]) < 0.01 * sc) or no_need, "no_need": no_need,
                     "ignored": r["concept"] in (ignored or set())})
    t = pd.DataFrame(rows)
    t["size"] = t["value"].abs()
    return t.sort_values(["ignored", "small", "size"], ascending=[True, True, False]).reset_index(drop=True)
