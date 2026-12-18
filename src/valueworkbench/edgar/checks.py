"""Tie-out checks: the app tells you when the statements don't hang together.

A wrong or missing tag mapping almost always breaks one of these, so it shows
up in red instead of quietly feeding a model.

Status: "ok", "warn" (worth a look) or "fail" (fix before relying on it).
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .statements import StatementSet

# Lines the owner-earnings work depends on, with words to look for in the filing's own
# labels when one is missing (to suggest what to map).
ESSENTIAL = {
    "Revenue": ["revenue", "sales"],
    "NetIncome": ["net income", "net earnings", "net loss"],
    "DA": ["depreciation", "amortization"],
    "Capex": ["property", "equipment", "capital expenditure", "additions"],
    "CFO": ["operating activities", "from operations"],
    "Equity": ["equity"],
    "Assets": ["total assets"],
    "DilutedShares": ["diluted"],
}


@dataclass
class Check:
    period: str
    name: str
    status: str
    detail: str


def _v(st: StatementSet, key: str, period: str):
    return st.value(key, period)


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol * max(abs(a), abs(b), 1.0)


HOME_OF = {"Revenue": "IS", "NetIncome": "IS", "DilutedShares": "IS", "DA": "CF", "Capex": "CF", "CFO": "CF",
           "Equity": "BS", "Assets": "BS"}


def _candidates(filed: pd.DataFrame | None, key: str, end: pd.Timestamp) -> pd.DataFrame:
    """Unmapped face-statement rows for this period whose label looks like `key`."""
    if filed is None or filed.empty:
        return pd.DataFrame()
    words = ESSENTIAL[key]
    f = filed[filed["line_key"].isna() & (filed["statement"] == HOME_OF[key])
              & (pd.to_datetime(filed["end"]) == end)]
    if f.empty:
        return f
    return f[f["label"].str.lower().apply(lambda s: any(w in s for w in words))].drop_duplicates("concept")


def run_checks(st: StatementSet, unmapped: pd.DataFrame | None = None,
               filed: pd.DataFrame | None = None) -> list[Check]:
    out: list[Check] = []
    filed_ends = set(pd.to_datetime(filed["end"])) if filed is not None and not filed.empty else set()
    for p in st.periods:
        lab = p.label
        # 0. Essential line not taken from the face statement although the filing has one:
        #    the company may use its own tag (e.g. MSFT's "Depreciation, amortization, and other").
        if p.end in filed_ends:
            for key in ESSENTIAL:
                cell = st.cells.get((key, lab))
                if cell is None or cell.value is None or not cell.sources:
                    continue
                if any(s.via != "SEC companyfacts" for s in cell.sources):
                    continue
                # The companyfacts tag is itself printed on a face statement (e.g. D&A on the
                # income statement) -> it is a presented number, nothing to flag.
                tags = {f"us-gaap_{s.tag}" for s in cell.sources}
                same = filed[filed["concept"].isin(tags) & (pd.to_datetime(filed["end"]) == p.end)]
                if not same.empty:
                    continue
                cand = _candidates(filed, key, p.end)
                if not cand.empty:
                    shown = "; ".join(f"'{r.label}' ({r.concept}) {r.value / 1e6:,.1f}mm" for r in cand.head(3).itertuples())
                    out.append(Check(lab, f"{key} from face statement", "warn",
                                     f"Using {cell.sources[0].tag} = {cell.value / 1e6:,.1f}mm from SEC companyfacts, "
                                     f"but the statement has unmapped line(s): {shown}. Map one if it's the right line."))
        # 1. Essential lines present
        for key, words in ESSENTIAL.items():
            if _v(st, key, lab) is None:
                hint = ""
                if unmapped is not None and not unmapped.empty:
                    cand = unmapped[unmapped["label"].str.lower().apply(lambda s: any(w in s for w in words))]
                    if not cand.empty:
                        hint = " Unmapped filed lines that may be it: " + "; ".join(
                            sorted(set(cand["label"].astype(str)))[:3])
                out.append(Check(lab, f"{key} present", "fail", f"No value found for {key}.{hint}"))
        # 2. Balance sheet balances
        a, l, e = _v(st, "Assets", lab), _v(st, "Liabilities", lab), _v(st, "Equity", lab)
        if a is not None and l is not None and e is not None:
            if _close(a, l + e, 0.005):
                out.append(Check(lab, "Assets = liabilities + equity", "ok", ""))
            else:
                gap = a - l - e
                out.append(Check(lab, "Assets = liabilities + equity", "warn",
                                 f"Off by {gap / 1e6:,.1f}mm ({gap / a:.1%} of assets). Usually minority interest, "
                                 f"mezzanine equity, or a mapping problem."))
        # 3. Gross profit identity
        r, c, g = _v(st, "Revenue", lab), _v(st, "CostOfRevenue", lab), _v(st, "GrossProfit", lab)
        if None not in (r, c, g):
            ok = _close(r - c, g, 0.005)
            out.append(Check(lab, "Revenue - cost of revenue = gross profit", "ok" if ok else "fail",
                             "" if ok else f"Revenue - cost = {(r - c) / 1e6:,.1f}mm vs gross profit {g / 1e6:,.1f}mm"))
        # 4. Pre-tax - tax ~ net income (minority interest and equity-method income can differ)
        pt, tx, ni = _v(st, "PretaxIncome", lab), _v(st, "IncomeTax", lab), _v(st, "NetIncome", lab)
        if None not in (pt, tx, ni):
            ok = _close(pt - tx, ni, 0.05)
            out.append(Check(lab, "Pre-tax - tax ~ net income", "ok" if ok else "warn",
                             "" if ok else f"Pre-tax - tax = {(pt - tx) / 1e6:,.1f}mm vs net income {ni / 1e6:,.1f}mm "
                                           f"(minority interest, equity income or discontinued ops?)"))
        # 5. Any warnings on cells (e.g., face statement vs companyfacts disagree)
        conflicts = [k for (k, pl), cell in st.cells.items()
                     if pl == lab and k in ESSENTIAL and any("Face statement" in w for w in cell.warnings)]
        if conflicts:
            out.append(Check(lab, "Face statement vs SEC companyfacts", "warn",
                             "Different values for: " + ", ".join(sorted(conflicts))))
    return out


def summarize(checks: list[Check]) -> str:
    fails = sum(c.status == "fail" for c in checks)
    warns = sum(c.status == "warn" for c in checks)
    if not fails and not warns:
        return "All checks pass"
    return f"{fails} failing, {warns} to review"
