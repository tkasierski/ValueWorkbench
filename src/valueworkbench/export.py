"""Excel export.

- EDGAR_Raw: same layout as the template's Power Query output, so you can paste
  it into first_pass_model.xlsx (or point the template at this file).
- Statements: every line, every period, in $mm (shares in mm, EPS in $).
- Sources: the filing behind every number.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .edgar.statements import TEMPLATE_KEYS, to_edgar_raw
from .edgar.taxonomy import STATEMENTS
from .workspace import CompanyData


def scale(unit: str) -> float:
    return 1.0 if unit == "USD/shares" else 1e6


def statements_frame(data: CompanyData) -> pd.DataFrame:
    st = data.statements
    rows = []
    for section, roots in STATEMENTS.items():
        rows.append([section] + [None] * (len(st.periods) + 1))
        stack = [(r, 0) for r in reversed(roots)]
        while stack:
            item, depth = stack.pop()
            vals = []
            for p in st.periods:
                cell = st.cells.get((item.key, p.label))
                v = cell.shown if cell else None
                vals.append(None if v is None else v / scale(item.unit))
            rows.append(["    " * depth + item.label, item.key] + vals)
            stack.extend((c, depth + 1) for c in reversed(item.children))
    return pd.DataFrame(rows, columns=["Line", "Key"] + [p.label for p in st.periods])


def sources_frame(data: CompanyData) -> pd.DataFrame:
    rows = []
    for (key, period), cell in data.statements.cells.items():
        for s in cell.sources:
            rows.append((key, period, s.role, s.tag, s.form, s.accn, s.filed, s.start, s.end, s.val))
        if cell.override is not None:
            rows.append((key, period, "OVERRIDE", "", "", "", "", None, None, cell.override))
    return pd.DataFrame(rows, columns=["Key", "Period", "Role", "Tag", "Form", "Accession", "Filed", "Start", "End", "Value"])


def export_workbook(data: CompanyData, path: str | Path, template_only: bool = False) -> Path:
    path = Path(path)
    raw = to_edgar_raw(data.facts, data.statements, TEMPLATE_KEYS if template_only else None)
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        info = pd.DataFrame({
            "Field": ["Company", "Ticker", "CIK", "SEC data fetched (UTC)", "LTM period end", "Units"],
            "Value": [data.name, data.ticker, data.cik, data.fetched_at,
                      data.statements.ltm_end.date().isoformat() if data.statements.ltm_end is not None else "",
                      "Statements in $mm (shares in mm, EPS in $); EDGAR_Raw in raw USD/shares"],
        })
        info.to_excel(xw, sheet_name="Info", index=False)
        statements_frame(data).to_excel(xw, sheet_name="Statements", index=False)
        raw.to_excel(xw, sheet_name="EDGAR_Raw", index=False)
        sources_frame(data).to_excel(xw, sheet_name="Sources", index=False)
    return path
