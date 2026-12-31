"""Segment, product-line and geographic breakdowns from each 10-K's XBRL.

SEC's companyfacts API leaves out "dimensional" facts, which is where segment data
lives, so we read them from each 10-K's own XBRL (via EdgarTools) and keep facts that
carry exactly one of three standard axes:

  segment    StatementBusinessSegmentsAxis   (the reportable segments in the segment note)
  product    ProductOrServiceAxis            (revenue by product or service line)
  geography  StatementGeographicalAxis       (revenue / assets by country or region)

Each 10-K reports three years; for every (axis, member, concept, year) the most recently
filed figure wins, as with the statements. Members are shown with the company's own
labels; a segment reorganization shows up as old members ending and new ones starting.
"""
from __future__ import annotations

import re

import pandas as pd

from .fiscal import fiscal_year, fiscal_years, same_year

AXES = {"StatementBusinessSegmentsAxis": "segment", "ProductOrServiceAxis": "product",
        "StatementGeographicalAxis": "geography"}
AXIS_LABELS = {"segment": "Business segments", "product": "Products & services", "geography": "Geography"}

SEG_COLUMNS = ["accn", "form", "filed", "axis", "member", "member_label", "concept", "start", "end",
               "ptype", "value", "decimals"]

# Metrics shown by name; any other concept is listed by its own name.
METRICS: dict[str, list[str]] = {
    "Revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
                "SalesRevenueGoodsNet", "SalesRevenueServicesNet"],
    "Operating income": ["OperatingIncomeLoss"],
    "Gross profit": ["GrossProfit"],
    "Cost of revenue": ["CostOfGoodsAndServicesSold", "CostOfRevenue"],
    "Operating expenses": ["OperatingExpenses", "CostsAndExpenses"],
    "D&A": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "Depreciation"],
    "Capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "Assets": ["Assets"],
    "Long-lived assets": ["NoncurrentAssets", "LongLivedAssets", "PropertyPlantAndEquipmentNet"],
}


def local(concept: str) -> str:
    return concept.split(":", 1)[-1].split("_", 1)[-1] if concept else ""


def pretty(concept: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", local(concept)).capitalize()


def metric_of(concept: str) -> str:
    name = local(concept)
    for metric, tags in METRICS.items():
        if name in tags:
            return metric
    return pretty(concept)


def rows_from_facts(df: pd.DataFrame, accn: str, form: str, filed: str) -> pd.DataFrame:
    """Single-axis USD facts on the three axes, annual durations or instants."""
    if df is None or df.empty or "dimension" not in df.columns:
        return pd.DataFrame(columns=SEG_COLUMNS)
    dimcols = [c for c in df.columns if c.startswith("dim_")]
    d = df[df["dimension"].notna() & df["numeric_value"].notna()].copy()
    if d.empty:
        return pd.DataFrame(columns=SEG_COLUMNS)
    d = d[d[dimcols].notna().sum(axis=1) == 1]
    d["axis"] = d["dimension"].astype(str).str.split(":").str[-1].map(AXES)
    d = d[d["axis"].notna()]
    unit = d.get("unit_ref", pd.Series("", index=d.index)).astype(str).str.lower()
    d = d[unit.str.contains("usd") & ~unit.str.contains("share")]
    start = pd.to_datetime(d["period_start"], errors="coerce")
    end = pd.to_datetime(d["period_end"].fillna(d.get("period_instant")), errors="coerce")
    days = (end - start).dt.days
    instant = d["period_type"].astype(str).eq("instant")
    d = d[instant | days.between(340, 380)]
    if d.empty:
        return pd.DataFrame(columns=SEG_COLUMNS)
    dec = pd.to_numeric(d["decimals"].replace("INF", 99), errors="coerce").fillna(-99)
    out = pd.DataFrame({
        "accn": accn, "form": form, "filed": filed, "axis": d["axis"], "member": d["member"].astype(str),
        "member_label": d["dimension_member_label"].fillna(d["member"]).astype(str),
        "concept": d["concept"].astype(str).str.replace(":", "_", n=1),
        "start": start.loc[d.index].dt.date.astype(str).where(~instant.loc[d.index], None),
        "end": end.loc[d.index].dt.date.astype(str),
        "ptype": instant.loc[d.index].map({True: "I", False: "D"}),
        "value": d["numeric_value"].astype(float), "decimals": dec,
    })
    return out.drop_duplicates(subset=["axis", "member", "concept", "end", "ptype", "value"])[SEG_COLUMNS]


def _norm_label(label: str) -> str:
    words = re.findall(r"[a-z0-9]+", (label or "").lower())
    words = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words]
    return " ".join(w for w in words if w not in ("and", "the", "of", "member", "segment"))


def one_date_per_year(seg: pd.DataFrame, st=None) -> pd.DataFrame:
    """Put a fiscal year that 10-Ks date a few days apart (see edgar/fiscal.py) on one end date:
    the one the statements use, else the one most 10-Ks use."""
    if seg is None or seg.empty:
        return seg
    fixed = [p.end.date().isoformat() for p in st.lookback + st.periods if p.kind == "FY"] if st else []
    strays = same_year(seg[seg["ptype"] == "D"].groupby("end")["accn"].nunique().to_dict(), fixed)
    if not strays:
        return seg
    out = seg.copy()
    out["end"] = out["end"].map(lambda e: strays.get(e, e))
    return out


def link_renamed(s: pd.DataFrame, tol: float = 0.03) -> dict[str, str]:
    """Map members that a company renamed between filings onto the newest name.

    Two members are the same line when no single filing reports both, and either their
    labels match (ignoring plurals and punctuation) or they report nearly the same value
    (within `tol`) for a year both cover.
    """
    if s.empty:
        return {}
    info = {}
    for m, g in s.groupby("member"):
        latest = g.sort_values("filed").drop_duplicates("end", keep="last")
        info[m] = {"filings": set(g["accn"]), "last": g["filed"].max(),
                   "label": _norm_label(g.sort_values("filed")["member_label"].iloc[-1]),
                   "vals": dict(zip(latest["end"], latest["value"]))}
    parent = {m: m for m in info}

    def find(m):
        while parent[m] != m:
            m = parent[m]
        return m

    members = sorted(info, key=lambda m: info[m]["last"])
    for i, a in enumerate(members):
        for b in members[i + 1:]:
            A, B = info[a], info[b]
            if A["filings"] & B["filings"]:
                continue
            same = A["label"] == B["label"]
            if not same:
                shared = set(A["vals"]) & set(B["vals"])
                same = bool(shared) and all(
                    A["vals"][e] and abs(B["vals"][e] / A["vals"][e] - 1) <= tol for e in shared)
            if same:
                ra, rb = find(a), find(b)
                if ra != rb:
                    newer = ra if info[ra]["last"] >= info[rb]["last"] else rb
                    older = rb if newer == ra else ra
                    parent[older] = newer
    return {m: find(m) for m in info if find(m) != m}


def annual(seg: pd.DataFrame, axis: str, metric: str) -> pd.DataFrame:
    """Members x fiscal-year-end table for one axis and metric (raw USD).

    Latest filing wins per (member, year); within a filing the most precise figure wins.
    For named metrics the first matching tag in METRICS order is used per member/year.
    """
    if seg is None or seg.empty:
        return pd.DataFrame()
    s = seg[seg["axis"] == axis].copy()
    if s.empty:
        return pd.DataFrame()
    s["metric"] = s["concept"].map(metric_of)
    s = s[s["metric"] == metric]
    if s.empty:
        return pd.DataFrame()
    renamed = link_renamed(s)
    if renamed:
        s["member"] = s["member"].map(lambda m: renamed.get(m, m))
    tags = METRICS.get(metric, [])
    s["rank"] = s["concept"].map(lambda c: tags.index(local(c)) if local(c) in tags else 0)
    s = s.sort_values(["rank", "filed", "decimals"], ascending=[True, False, False])
    s = s.drop_duplicates(subset=["member", "end"], keep="first")
    labels = (seg[seg["axis"] == axis].sort_values("filed").groupby("member")["member_label"].last())
    labels = labels[~labels.index.isin(list(renamed))]
    t = s.pivot(index="member", columns="end", values="value")
    t.index = [labels.get(m, m) for m in t.index]
    t = t.groupby(level=0).first()            # two members with one label: keep one row
    t = t[sorted(t.columns)]
    last = t.columns[-1]
    return t.sort_values(last, ascending=False, na_position="last")


def metrics_for(seg: pd.DataFrame, axis: str) -> list[str]:
    if seg is None or seg.empty:
        return []
    s = seg[seg["axis"] == axis]
    found = s["concept"].map(metric_of).value_counts()
    named = [m for m in METRICS if m in found.index]
    return named + [m for m in found.index if m not in METRICS]


def axes_present(seg: pd.DataFrame) -> list[str]:
    if seg is None or seg.empty:
        return []
    return [a for a in AXIS_LABELS if (seg["axis"] == a).any()]


# ----- analysis views -----

TOTAL_KEYS = {"Revenue": "Revenue", "Operating income": "EBIT", "Assets": "Assets", "D&A": "DA",
              "Capex": "Capex", "Gross profit": "GrossProfit", "Cost of revenue": "CostOfRevenue"}
VIEWS = ["$mm", "% of total", "YoY growth", "Margin"]


def recasts(seg: pd.DataFrame, axis: str, metric: str, tol: float = 0.02) -> list[tuple[str, str]]:
    """Filings that restated earlier years for this axis/metric: [(filed, first restated year end)].

    A restatement is a member/year whose value in a later 10-K differs from an earlier
    10-K by more than `tol` (or a member that was renamed or regrouped).
    """
    s = seg[(seg["axis"] == axis)].copy()
    if s.empty:
        return []
    s = s[s["concept"].map(metric_of) == metric]
    renamed = link_renamed(s)
    s["member"] = s["member"].map(lambda m: renamed.get(m, m))
    out = {}
    for (member, end), g in s.groupby(["member", "end"]):
        if g["filed"].nunique() < 2:
            continue
        g = g.sort_values("filed")
        first, last = g.iloc[0], g.iloc[-1]
        if first["value"] and abs(last["value"] / first["value"] - 1) > tol:
            out[last["filed"]] = min(out.get(last["filed"], end), end)
    return sorted(out.items())


def view_table(seg: pd.DataFrame, axis: str, metric: str, view: str, years: int, st=None,
               breakdown: int = 0) -> dict:
    """Table for the Segments tab: {"table": DataFrame (rows x period labels), "notes": [...],
    "kind": "$"|"%", "cagr": DataFrame|None, "breakdowns": [names], "breakdown": index used,
    "top": [row labels that add up to the total]}.

    Members are shown one breakdown at a time (see find_breakdowns), so lines that overlap
    (a species and the product classes sold to it) are never added together. The last option
    in "breakdowns" is every line, with no sum."""
    base = annual(seg, axis, metric)
    notes: list[str] = []
    empty = {"table": pd.DataFrame(), "kind": "$", "cagr": None, "breakdowns": [], "breakdown": 0, "top": []}
    if base.empty:
        return dict(empty, notes=["No figures for this view."])
    cols = list(base.columns)[-years:]
    t = base[cols]
    t = t[t.notna().any(axis=1)]

    known = {p.end.date().isoformat(): p.label for p in st.lookback + st.periods if p.kind == "FY"} if st else {}
    fy_of = fiscal_years(base.columns)

    def label(end: str) -> str:
        return known.get(end) or f"FY{fy_of.get(end, fiscal_year(end))}"

    total_key = TOTAL_KEYS.get(metric)
    reported = pd.Series({c: (st.value(total_key, label(c)) if st is not None and total_key else None) for c in cols},
                         dtype=float)
    bd = find_breakdowns(t, reported if reported.notna().any() else None)
    names = [b["name"] for b in bd["breakdowns"]] + ["All lines (they overlap, so no total)"]
    k = breakdown if 0 <= breakdown < len(names) else 0
    flat = k == len(names) - 1
    if flat:
        rows = [(n, 0) for n in t.index]
        top = []
        notes.append("Every line the company tags on this axis. Some overlap (a group and its parts, or two "
                     "different ways of slicing the same sales), so they are not added up here.")
    else:
        b = bd["breakdowns"][k]
        rows, top = b["rows"], b["top"]
        if bd["other"]:
            notes.append("Not part of this breakdown: " + ", ".join(bd["other"][:6])
                         + (" …" if len(bd["other"]) > 6 else "") + " (see All lines).")
        if any(d for _n, d in rows):
            notes.append("Indented lines add up to the line above them.")
    if not bd["breakdowns"] and not flat:
        rows, top = [(n, 0) for n in t.index if n not in bd["total_rows"]], []
    labels = [("    " * d) + n for n, d in rows]
    names_of = dict(zip(labels, [n for n, _d in rows]))
    sub = t.loc[[n for n, _d in rows]]
    sub.index = labels
    summed = sub.loc[["    " * 0 + n for n in top]].sum(axis=0, min_count=1) if top else None
    rc = [(f, e) for f, e in recasts(seg, axis, metric) if e > cols[0]]
    if rc:
        parts = ", ".join(f"{f} (back to {label(e)})" for f, e in rc)
        notes.append(f"Recast in the 10-K{'s' if len(rc) > 1 else ''} filed {parts}. Years before a recast are "
                     f"as originally reported and may not compare with later ones.")

    kind = "$"
    cagr = None
    if view == "$mm":
        out = sub.copy()
        if summed is not None:
            out.loc["Sum of these lines"] = summed
        if reported.notna().any():
            out.loc["Reported total"] = reported
            if summed is not None:
                out.loc["Difference (corporate, eliminations, other)"] = reported - summed
        n = len(cols) - 1
        cagr = pd.DataFrame(index=out.index)
        for yrs in (3, 5):
            if n >= yrs:
                a, b_ = out[cols[-1 - yrs]], out[cols[-1]]
                cagr[f"{yrs}Y CAGR"] = [((y / x) ** (1 / yrs) - 1) if pd.notna(x) and pd.notna(y) and x > 0 and y > 0
                                        else None for x, y in zip(a, b_)]
    elif view == "% of total":
        denom = summed if summed is not None else None
        if metric == "Revenue" and reported.notna().any():
            denom = reported.where(reported.notna(), summed) if summed is not None else reported
        if denom is None:
            return dict(empty, notes=notes + ["Pick a breakdown (not All lines) to see shares of the total."])
        out = sub.div(denom, axis=1)
        kind = "%"
        notes.append("Share of the reported total." if metric == "Revenue" and reported.notna().any()
                     else "Share of the sum of these lines.")
    elif view == "YoY growth":
        full = base.loc[[names_of[x] for x in labels]]
        full.index = labels
        if summed is not None:
            full.loc["Sum of these lines"] = base.loc[top].sum(axis=0, min_count=1)
        prev = full.shift(1, axis=1)
        g = (full / prev - 1).where(prev > 0)
        out = g[cols]
        kind = "%"
        cagr = pd.DataFrame(index=out.index)
        for yrs in (3, 5):
            if len(cols) >= yrs:
                cagr[f"{yrs}Y avg"] = out[cols[-yrs:]].mean(axis=1, skipna=False)
        notes.append("Blue columns: simple average of the last 3 and 5 years' growth rates.")
    else:  # Margin: metric / revenue, same member and year
        rev = annual(seg, axis, "Revenue")
        if metric == "Revenue" or rev.empty:
            return dict(empty, notes=["Pick a metric other than Revenue (e.g. Operating income) to see margins."],
                        kind="%")
        r_ = rev.reindex(index=[names_of[x] for x in labels], columns=cols)
        r_.index = labels
        out = sub.div(r_)
        kind = "%"
    out.columns = [label(c) for c in cols]
    if cagr is not None:
        cagr = cagr.reindex(out.index)
    return {"table": out, "notes": notes, "kind": kind, "cagr": cagr, "breakdowns": names, "breakdown": k,
            "top": top}


# ----- breakdowns: which members add up to which -----

def _subset_sum(target: float, pool: list[tuple[str, float]], tol: float, max_k: int = 16,
                budget: int = 600_000, accept=None) -> list[list[str]]:
    """Smallest subsets of pool (name, value>0) whose values sum to target within tol (relative)
    and pass accept(subset). Searches sizes 1..max_k; returns those of the first size with any."""
    items = sorted([(n, v) for n, v in pool if v and v > 0 and v <= target * (1 + tol)], key=lambda x: -x[1])
    lo, hi = target * (1 - tol), target * (1 + tol)
    suffix = [0.0] * (len(items) + 1)
    for i in range(len(items) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + items[i][1]
    steps = [0]
    for k in range(1, min(max_k, len(items)) + 1):
        found: list[list[str]] = []

        def dfs(start, chosen, total):
            steps[0] += 1
            if steps[0] > budget or len(found) > 20:
                return
            if len(chosen) == k:
                if lo <= total <= hi:
                    sub = [items[i][0] for i in chosen]
                    if accept is None or accept(sub):
                        found.append(sub)
                return
            for i in range(start, len(items)):
                if len(items) - i < k - len(chosen):
                    break
                v = items[i][1]
                if total + v > hi:
                    continue
                if total + suffix[i] < lo:      # even taking everything left can't reach it
                    break
                dfs(i + 1, chosen + [i], total + v)
        dfs(0, [], 0.0)
        if found:
            return found
        if steps[0] > budget:
            break
    return []


def _holds(t: pd.DataFrame, parent: pd.Series, kids: list[str], tol: float) -> bool:
    """The children add up to the parent in every year where all of them are reported."""
    ok = 0
    for c in t.columns:
        p = parent.get(c)
        vals = t.loc[kids, c]
        if p is None or pd.isna(p) or vals.isna().any():
            continue
        if not p or abs(vals.sum() / p - 1) > tol:
            return False
        ok += 1
    return ok > 0


def find_breakdowns(t: pd.DataFrame, total: pd.Series | None = None, tol: float = 0.006) -> dict:
    """Split one axis's members into breakdowns that each add up to the total.

    Companies tag several overlapping views on one axis (e.g. Zoetis: by species, and by product
    class, plus a total line). Summing all of them is meaningless. Here we find, for the latest
    year, the smallest set of members adding up to the total, then which members add up to each
    of those (one level of detail), remove them, and repeat. Every sum is checked in every year
    where all its members are reported. Returns {"total_rows": [...], "breakdowns": [{"name",
    "rows": [(label, depth)], "top": [...]}], "other": [labels in no breakdown], "target": Series}.
    """
    if t is None or t.empty:
        return {"total_rows": [], "breakdowns": [], "other": [], "target": None}
    last = t.columns[-1]
    names = [n for n in t.index if pd.notna(t.loc[n, last]) and t.loc[n, last] > 0]
    total_rows = [n for n in names if str(n).lower().startswith("total")]
    target = None
    if total_rows:
        target = t.loc[total_rows[0]]
    elif total is not None and pd.notna(total.get(last)):
        target = total
    if target is None or pd.isna(target.get(last)):
        rest = [n for n in t.index if n not in total_rows]       # nothing to check a sum against
        return {"total_rows": total_rows, "target": None, "other": [],
                "breakdowns": [{"name": "All lines (no reported total to check the sum)", "rows": [(n, 0) for n in rest],
                                "top": rest}]}
    remaining = [n for n in names if n not in total_rows]
    breakdowns = []

    def best(parent: pd.Series, pool: list[str]) -> list[str] | None:
        cands = _subset_sum(float(parent[last]), [(n, float(t.loc[n, last])) for n in pool], tol,
                            accept=lambda c: _holds(t, parent, c, tol * 2))
        # several fits: prefer the one with the longest history
        return max(cands, key=lambda c: int(t.loc[c].notna().sum(axis=1).sum())) if cands else None

    while len(breakdowns) < 4:
        top = best(target, remaining)
        if not top or (len(top) == 1 and len(remaining) > 1 and not breakdowns):
            if not top:
                break
        pool = [n for n in remaining if n not in top]
        rows = []
        for m in sorted(top, key=lambda n: -t.loc[n, last]):
            rows.append((m, 0))
            kids = best(t.loc[m], pool) if len(pool) > 1 else None
            if kids and len(kids) > 1:
                for k in sorted(kids, key=lambda n: -t.loc[n, last]):
                    rows.append((k, 1))
                pool = [n for n in pool if n not in kids]
        breakdowns.append({"rows": rows, "top": sorted(top, key=lambda n: -t.loc[n, last])})
        remaining = pool
        if len(top) == 1:
            break
    for b in breakdowns:
        tops = b["top"]
        lead = " / ".join(tops[:3]) + (f" + {len(tops) - 3} more" if len(tops) > 3 else "")
        b["name"] = f"{len(tops)} line{'' if len(tops) == 1 else 's'}: {lead}"
    other = [n for n in t.index if n not in total_rows and all(n not in [r[0] for r in b["rows"]] for b in breakdowns)]
    return {"total_rows": total_rows, "breakdowns": breakdowns, "other": other, "target": target}
