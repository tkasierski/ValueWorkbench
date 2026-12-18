"""Statements as the company actually presented them, read filing by filing.

SEC's companyfacts API (client.py) is fast but flat: it drops company-specific
("extension") tags and loses which statement line a tag sits on. Reading the
filings themselves keeps both, so a line like MSFT's own
"Depreciation, amortization, and other" is still found, labelled and placed
under cash from operations.

We use EdgarTools (MIT) to parse each filing's XBRL. Parsed rows are saved in
SQLite by accession number, so a filing is downloaded once, ever.

Output: one long table, one row per (filing, statement, concept, period):
    accn, form, filed, statement, concept, label, standard_concept,
    parent_concept, end, ptype, value
ptype is FY (annual duration), YTD, Q (quarter) or I (balance-sheet instant).
"""
from __future__ import annotations

import re

import pandas as pd

ROW_COLUMNS = ["accn", "form", "filed", "statement", "concept", "label", "standard_concept",
               "parent_concept", "end", "ptype", "value"]
STATEMENT_METHODS = {"IS": "income_statement", "BS": "balance_sheet", "CF": "cash_flow_statement"}
_COL = re.compile(r"^(\d{4}-\d{2}-\d{2})(?: \((FY|YTD|Q\d)\))?$")


def parse_period(col: str) -> tuple[str, str] | None:
    m = _COL.match(str(col).strip())
    if not m:
        return None
    end, kind = m.group(1), m.group(2)
    if kind is None:
        return end, "I"
    return end, "Q" if kind.startswith("Q") else kind


def rows_from_statement_frame(df: pd.DataFrame, accn: str, form: str, filed: str, statement: str) -> pd.DataFrame:
    """Turn one EdgarTools statement dataframe into long rows (no dimensional or abstract rows)."""
    if df is None or df.empty:
        return pd.DataFrame(columns=ROW_COLUMNS)
    keep = df.copy()
    for flag in ("abstract", "dimension", "is_breakdown"):
        if flag in keep.columns:
            keep = keep[~keep[flag].fillna(False).astype(bool)]
    periods = [(c, parse_period(c)) for c in keep.columns]
    periods = [(c, p) for c, p in periods if p]
    rows = []
    for _, r in keep.iterrows():
        for col, (end, ptype) in periods:
            v = r[col]
            if v is None or (isinstance(v, float) and pd.isna(v)):
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            rows.append((accn, form, filed, statement, str(r.get("concept", "")), str(r.get("label", "")),
                         r.get("standard_concept") if isinstance(r.get("standard_concept"), str) else None,
                         r.get("parent_concept") if isinstance(r.get("parent_concept"), str) else None,
                         end, ptype, v))
    out = pd.DataFrame(rows, columns=ROW_COLUMNS)
    # A concept can appear twice on one statement (e.g. net income at the top of the cash flow
    # and again in a reconciliation); keep the first, which is the face-statement line.
    return out.drop_duplicates(subset=["statement", "concept", "end", "ptype"], keep="first")


def statement_frame(statement) -> pd.DataFrame:
    """Values as filed (XBRL sign), not as displayed.

    EdgarTools shows outflows like buybacks as negatives by default; SEC companyfacts and our
    taxonomy keep the filed sign (payments are positive), so ask for raw values.
    """
    try:
        return statement.to_dataframe(presentation=False)
    except TypeError:  # older EdgarTools: undo the display sign ourselves
        df = statement.to_dataframe()
        if "preferred_sign" in df.columns:
            for col in df.columns:
                if parse_period(col):
                    df[col] = df[col] * df["preferred_sign"].fillna(1.0)
        return df


def fetch_filing_rows(cik: str, identity: str, years: int = 10, known_accns: set[str] | None = None,
                      progress=None) -> pd.DataFrame:
    """Download and parse the last `years` 10-Ks and the latest 10-Q, skipping filings already stored."""
    return fetch_filing_data(cik, identity, years, known_accns, None, progress)[0]


def fetch_filing_data(cik: str, identity: str, years: int = 10, known_accns: set[str] | None = None,
                      segment_known: set[str] | None = None, progress=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Statement rows (10-Ks + latest 10-Q) and segment rows (10-Ks), reading each filing once.

    segment_known=None skips segments. A filing is read when either part still needs it.
    """
    from edgar import Company, set_identity  # imported lazily: heavy import

    from .segments import SEG_COLUMNS, rows_from_facts

    set_identity(identity)
    company = Company(int(cik))
    known = known_accns or set()
    seg_frames = []
    wanted = list(company.get_filings(form="10-K").latest(years) or [])
    latest_q = company.get_filings(form="10-Q").latest(1)
    if latest_q is not None:
        wanted.append(latest_q)
    frames = []
    for i, filing in enumerate(wanted):
        accn = filing.accession_no
        need_rows = accn not in known
        need_seg = segment_known is not None and filing.form == "10-K" and accn not in segment_known
        if not need_rows and not need_seg:
            continue
        if progress:
            progress(f"Reading {filing.form} filed {filing.filing_date} ({i + 1}/{len(wanted)})")
        try:
            xbrl = filing.xbrl()
        except Exception:
            xbrl = None
        marker_seg = pd.DataFrame([(accn, filing.form, str(filing.filing_date), "", "", "", "", None, "", "",
                                    float("nan"), 0)], columns=SEG_COLUMNS)
        if xbrl is None:
            # Pre-XBRL or unparseable filing: record an empty marker so we don't retry forever.
            if need_rows:
                frames.append(pd.DataFrame([(accn, filing.form, str(filing.filing_date), "", "", "", None, None, "",
                                             "", float("nan"))], columns=ROW_COLUMNS))
            if need_seg:
                seg_frames.append(marker_seg)
            continue
        if need_seg:
            try:
                seg = rows_from_facts(xbrl.facts.to_dataframe(), accn, filing.form, str(filing.filing_date))
            except Exception:
                seg = pd.DataFrame(columns=SEG_COLUMNS)
            seg_frames.append(seg if not seg.empty else marker_seg)
        if not need_rows:
            continue
        for code, method in STATEMENT_METHODS.items():
            try:
                df = statement_frame(getattr(xbrl.statements, method)())
            except Exception:
                continue
            frames.append(rows_from_statement_frame(df, accn, filing.form, str(filing.filing_date), code))
    rows = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=ROW_COLUMNS)
    segs = pd.concat(seg_frames, ignore_index=True) if seg_frames else pd.DataFrame(columns=SEG_COLUMNS)
    return rows, segs
