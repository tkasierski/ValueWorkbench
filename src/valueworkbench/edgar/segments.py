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


def view_table(seg: pd.DataFrame, axis: str, metric: str, view: str, years: int, st=None) -> dict:
    """Table for the Segments tab: {"table": DataFrame (rows x period labels), "notes": [...],
    "kind": "$"|"%", "cagr": DataFrame|None}."""
    base = annual(seg, axis, metric)
    notes: list[str] = []
    if base.empty:
        return {"table": pd.DataFrame(), "notes": ["No figures for this view."], "kind": "$", "cagr": None}
    cols = list(base.columns)[-years:]
    t = base[cols]
    t = t[t.notna().any(axis=1)]

    def label(end: str) -> str:
        if st is not None:
            for p in st.periods:
                if p.kind == "FY" and p.end.date().isoformat() == end:
                    return p.label
        return f"FY{end[:4]}"

    total_key = TOTAL_KEYS.get(metric)
    reported = pd.Series({c: (st.value(total_key, label(c)) if st is not None and total_key else None) for c in cols},
                         dtype=float)
    summed = t.sum(axis=0, min_count=1)
    for c in cols:
        r, sm = reported.get(c), summed.get(c)
        if r and sm and sm > r * 1.02 and metric != "Assets":
            notes.append(f"{label(c)}: members add up to more than the reported total ({sm / 1e6:,.0f} vs "
                         f"{r / 1e6:,.0f}mm). Some members overlap (e.g. a product line and its group); "
                         f"don't add them up.")
            break
    rc = [(f, e) for f, e in recasts(seg, axis, metric) if e > cols[0]]
    if rc:
        parts = ", ".join(f"{f} (back to {label(e)})" for f, e in rc)
        notes.append(f"Recast in the 10-K{'s' if len(rc) > 1 else ''} filed {parts}. Years before a recast are "
                     f"as originally reported and may not compare with later ones.")

    kind = "$"
    cagr = None
    if view == "$mm":
        out = t.copy()
        out.loc["Sum of members"] = summed
        if reported.notna().any():
            out.loc["Reported total"] = reported
            out.loc["Difference (corporate, eliminations, other)"] = reported - summed
        n = len(cols) - 1
        cagr = pd.DataFrame(index=out.index)
        for yrs in (3, 5):
            if n >= yrs:
                a, b = out[cols[-1 - yrs]], out[cols[-1]]
                cagr[f"{yrs}Y CAGR"] = [((y / x) ** (1 / yrs) - 1) if pd.notna(x) and pd.notna(y) and x > 0 and y > 0
                                        else None for x, y in zip(a, b)]
    elif view == "% of total":
        denom = reported.where(reported.notna(), summed) if metric in ("Revenue",) else summed
        out = t.div(denom, axis=1)
        kind = "%"
        notes.append("Share of the reported total." if metric == "Revenue" and reported.notna().any()
                     else "Share of the sum of members.")
    elif view == "YoY growth":
        full = base.loc[t.index]
        prev = full.shift(1, axis=1)
        out = (full / prev - 1).where(prev > 0)[cols]
        kind = "%"
    else:  # Margin: metric / revenue, same member and year
        rev = annual(seg, axis, "Revenue")
        if metric == "Revenue" or rev.empty:
            return {"table": pd.DataFrame(), "kind": "%", "cagr": None,
                    "notes": ["Pick a metric other than Revenue (e.g. Operating income) to see margins."]}
        out = t.div(rev.reindex(index=t.index, columns=cols))
        kind = "%"
    out.columns = [label(c) for c in cols]
    if cagr is not None:
        cagr = cagr.reindex(out.index)
    return {"table": out, "notes": notes, "kind": kind, "cagr": cagr}
