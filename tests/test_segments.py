import pandas as pd
import pytest

from valueworkbench.edgar import segments as S


def facts(rows):
    """EdgarTools-style facts frame: (axis, member, label, concept, start, end, value, extra_dim)."""
    recs = []
    for axis, member, label, concept, start, end, value, *extra in rows:
        r = {"concept": concept, "numeric_value": value, "unit_ref": "usd", "decimals": "-6",
             "period_type": "duration" if start else "instant", "period_start": start, "period_end": end,
             "period_instant": None if start else end, "dimension": axis, "member": member,
             "dimension_member_label": label, f"dim_{axis.replace(':', '_')}": member}
        if extra:
            r["dim_us-gaap_ConsolidationItemsAxis"] = "x"
        recs.append(r)
    return pd.DataFrame(recs)


SEG = "us-gaap:StatementBusinessSegmentsAxis"
REV = "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"


def test_rows_from_facts_filters():
    df = facts([
        (SEG, "a:CloudMember", "Cloud", REV, "2025-01-01", "2025-12-31", 100.0),
        (SEG, "a:CloudMember", "Cloud", REV, "2025-10-01", "2025-12-31", 30.0),            # quarter: dropped
        (SEG, "a:CloudMember", "Cloud", REV, "2025-01-01", "2025-12-31", 99.0, "two dims"),  # 2 axes: dropped
        ("srt:StatementGeographicalAxis", "country:US", "United States", REV, "2025-01-01", "2025-12-31", 70.0),
        ("us-gaap:LongtermDebtTypeAxis", "a:NoteMember", "Note", "us-gaap:LongTermDebt", None, "2025-12-31", 5.0),
    ])
    out = S.rows_from_facts(df, "acc-1", "10-K", "2026-02-01")
    assert sorted(out["axis"]) == ["geography", "segment"]
    assert out[out["axis"] == "segment"]["value"].tolist() == [100.0]
    assert out["concept"].iloc[0].startswith("us-gaap_")


def _seg_frame():
    rows = []
    # 10-K filed 2025: FY2023, FY2024 (old basis); 10-K filed 2026 restates FY2024 and adds FY2025
    for filed, end, cloud, devices in [("2025-02-01", "2023-12-31", 80, 50), ("2025-02-01", "2024-12-31", 90, 55),
                                       ("2026-02-01", "2024-12-31", 95, 50), ("2026-02-01", "2025-12-31", 120, 52)]:
        for member, label, v in [("a:CloudMember", "Cloud", cloud), ("a:DevicesMember", "Devices", devices)]:
            rows.append(("acc-" + filed, "10-K", filed, "segment", member, label, "us-gaap_Revenues", end[:4] + "-01-01",
                         end, "D", v * 1e6, -6))
            rows.append(("acc-" + filed, "10-K", filed, "segment", member, label, "us-gaap_OperatingIncomeLoss",
                         end[:4] + "-01-01", end, "D", v * 0.3e6, -6))
    return pd.DataFrame(rows, columns=S.SEG_COLUMNS)


def test_latest_filing_wins_and_views():
    seg = _seg_frame()
    t = S.annual(seg, "segment", "Revenue")
    assert t.loc["Cloud", "2024-12-31"] == 95e6          # restated figure wins
    assert list(t.index) == ["Cloud", "Devices"]          # sorted by latest year
    v = S.view_table(seg, "segment", "Revenue", "$mm", 6)
    assert v["table"].loc["Sum of these lines", "FY2025"] == 172e6
    assert v["cagr"] is None or "3Y CAGR" not in v["cagr"]
    assert any("Recast in the 10-K filed 2026-02-01 (back to FY2024)" in n for n in v["notes"])
    mix = S.view_table(seg, "segment", "Revenue", "% of total", 6)["table"]
    assert mix.loc["Cloud", "FY2025"] == pytest.approx(120 / 172)
    yoy = S.view_table(seg, "segment", "Revenue", "YoY growth", 6)["table"]
    assert yoy.loc["Cloud", "FY2025"] == pytest.approx(120 / 95 - 1)
    m = S.view_table(seg, "segment", "Operating income", "Margin", 6)["table"]
    assert m.loc["Devices", "FY2025"] == pytest.approx(0.3)
    assert S.metrics_for(seg, "segment")[:2] == ["Revenue", "Operating income"]


def test_renamed_members_are_linked():
    rows = []
    for filed, member, label, end, v in [
        ("2023-02-01", "a:ResidentialRevenueMember", "Residential revenue", "2022-12-31", 1212),
        ("2023-02-01", "a:TermiteMember", "Termite completions, bait monitoring, & renewals", "2022-12-31", 537),
        ("2023-02-01", "a:CommercialMember", "Commercial revenue", "2022-12-31", 915),
        ("2024-02-01", "a:ResidentialRevenuesMember", "Residential revenues", "2022-12-31", 1207),
        ("2024-02-01", "a:ResidentialRevenuesMember", "Residential revenues", "2023-12-31", 1410),
        ("2024-02-01", "a:TermiteAndAncillaryMember", "Termite and ancillary revenues", "2022-12-31", 535),
        ("2024-02-01", "a:TermiteAndAncillaryMember", "Termite and ancillary revenues", "2023-12-31", 606),
        ("2024-02-01", "a:CommercialMember", "Commercial revenue", "2023-12-31", 1024),
    ]:
        rows.append(("acc-" + filed, "10-K", filed, "product", member, label, "us-gaap_Revenues",
                     end[:4] + "-01-01", end, "D", v * 1e6, -6))
    seg = pd.DataFrame(rows, columns=S.SEG_COLUMNS)
    t = S.annual(seg, "product", "Revenue")
    assert sorted(t.index) == ["Commercial revenue", "Residential revenues", "Termite and ancillary revenues"]
    assert t.loc["Residential revenues", "2022-12-31"] == 1207e6


def test_overlapping_breakdowns_are_separated():
    # Zoetis-style: a total line, species (with sub-species), and product classes, all on one axis
    yrs = ["2024-12-31", "2025-12-31"]
    vals = {"Total Products": (100, 110), "Companion": (60, 66), "Livestock": (40, 44),
            "Dogs": (55, 60), "Horses": (5, 6), "Cattle": (30, 33), "Swine": (10, 11),
            "Vaccines": (50, 56), "Parasiticides": (35, 37), "Other pharma": (15, 17), "Contract mfg": (3, 4)}
    t = pd.DataFrame({n: dict(zip(yrs, [v * 1e6 for v in vv])) for n, vv in vals.items()}).T[yrs]
    b = S.find_breakdowns(t)
    assert b["total_rows"] == ["Total Products"]
    first, second = b["breakdowns"][0], b["breakdowns"][1]
    assert first["top"] == ["Companion", "Livestock"]
    assert ("Dogs", 1) in first["rows"] and ("Swine", 1) in first["rows"]
    assert sorted(second["top"]) == ["Other pharma", "Parasiticides", "Vaccines"]
    assert b["other"] == ["Contract mfg"]
