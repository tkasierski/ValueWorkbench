"""Filed-statement mapping and tie-out checks, on a small MSFT-like example."""
import pandas as pd
import pytest

from valueworkbench.edgar import facts as factmod
from valueworkbench.edgar.checks import run_checks
from valueworkbench.edgar.filings import parse_period, rows_from_statement_frame
from valueworkbench.edgar.mapping import map_rows
from valueworkbench.edgar.statements import build


def test_parse_period():
    assert parse_period("2026-06-30 (FY)") == ("2026-06-30", "FY")
    assert parse_period("2026-10-02 (YTD)") == ("2026-10-02", "YTD")
    assert parse_period("2026-10-02 (Q3)") == ("2026-10-02", "Q")
    assert parse_period("2026-10-02") == ("2026-10-02", "I")
    assert parse_period("label") is None


def _filed_rows():
    """A 10-K whose cash flow uses a company-specific D&A tag."""
    df = pd.DataFrame([
        {"concept": "us-gaap_Revenues", "label": "Total revenue", "standard_concept": "Revenue",
         "parent_concept": None, "abstract": False, "dimension": False, "2025-06-30 (FY)": 1000.0},
        {"concept": "us-gaap_NetIncomeLoss", "label": "Net income", "standard_concept": "NetIncome",
         "parent_concept": None, "abstract": False, "dimension": False, "2025-06-30 (FY)": 200.0},
        {"concept": "us-gaap_Revenues", "label": "Revenue by segment", "standard_concept": "Revenue",
         "parent_concept": None, "abstract": False, "dimension": True, "2025-06-30 (FY)": 600.0},
    ])
    cf = pd.DataFrame([
        {"concept": "us-gaap_NetIncomeLoss", "label": "Net income", "standard_concept": "NetIncome",
         "parent_concept": "us-gaap_NetCashProvidedByUsedInOperatingActivities", "abstract": False,
         "dimension": False, "2025-06-30 (FY)": 200.0},
        {"concept": "acme_DepreciationAmortizationAndOther", "label": "Depreciation, amortization, and other",
         "standard_concept": None, "parent_concept": "us-gaap_NetCashProvidedByUsedInOperatingActivities",
         "abstract": False, "dimension": False, "2025-06-30 (FY)": 55.0},
        {"concept": "us-gaap_NetCashProvidedByUsedInOperatingActivities", "label": "Net cash from operations",
         "standard_concept": "NetCashFromOperatingActivities", "parent_concept": None, "abstract": False,
         "dimension": False, "2025-06-30 (FY)": 300.0},
        {"concept": "acme_PurchasesOfPPE", "label": "Additions to property and equipment",
         "standard_concept": "CapitalExpenses", "parent_concept": None, "abstract": False,
         "dimension": False, "2025-06-30 (FY)": 40.0},
    ])
    a = rows_from_statement_frame(df, "A1", "10-K", "2025-07-30", "IS")
    b = rows_from_statement_frame(cf, "A1", "10-K", "2025-07-30", "CF")
    return pd.concat([a, b], ignore_index=True)


def _companyfacts():
    """companyfacts only has a note-level depreciation figure (rounded)."""
    return factmod.flatten({"facts": {"us-gaap": {"Depreciation": {"label": "Depreciation", "units": {"USD": [
        {"start": "2024-07-01", "end": "2025-06-30", "val": 50.0, "form": "10-K", "filed": "2025-07-30", "accn": "A1"}]}}}}})


def test_dimension_rows_dropped():
    rows = _filed_rows()
    assert (rows["label"] != "Revenue by segment").all()


def test_mapping_priorities():
    m = map_rows(_filed_rows())
    by = dict(zip(m["concept"] + "|" + m["statement"], m["map_source"]))
    assert by["us-gaap_Revenues|IS"] == "curated tag"
    assert by["acme_PurchasesOfPPE|CF"] == "EdgarTools standard concept"  # fallback works
    assert pd.isna(by["acme_DepreciationAmortizationAndOther|CF"])         # unmapped, not dropped
    m2 = map_rows(_filed_rows(), {"acme_DepreciationAmortizationAndOther": "DA"})
    row = m2[m2["concept"] == "acme_DepreciationAmortizationAndOther"].iloc[0]
    assert row["line_key"] == "DA" and row["map_source"] == "your mapping"


def test_check_flags_custom_tag_then_clears_after_mapping():
    facts = _companyfacts()
    filed = map_rows(_filed_rows())
    st = build(facts, filed=filed)
    assert st.value("DA", "FY2025") == 50.0          # fell back to the note figure...
    checks = run_checks(st, None, filed)
    flagged = [c for c in checks if c.name == "DA from face statement"]
    assert flagged and "Depreciation, amortization, and other" in flagged[0].detail  # ...and says so

    filed2 = map_rows(_filed_rows(), {"acme_DepreciationAmortizationAndOther": "DA"})
    st2 = build(facts, filed=filed2)
    cell = st2.cells[("DA", "FY2025")]
    assert cell.value == 55.0 and cell.sources[0].via == "your mapping"
    assert not cell.warnings  # your explicit choice isn't second-guessed
    assert not [c for c in run_checks(st2, None, filed2) if c.name == "DA from face statement"]


def test_face_statement_wins_and_capex_from_fallback():
    st = build(_companyfacts(), filed=map_rows(_filed_rows()))
    assert st.value("Revenue", "FY2025") == 1000.0
    assert st.value("Capex", "FY2025") == 40.0
    assert st.cells[("CFO", "FY2025")].sources[0].label == "Net cash from operations"


def test_missing_essential_line_fails():
    st = build(_companyfacts(), filed=map_rows(_filed_rows()))
    fails = {c.name for c in run_checks(st) if c.status == "fail"}
    assert "Assets present" in fails and "Revenue present" not in fails
