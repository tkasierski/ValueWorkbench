"""Buffett Style engine vs the template's ROL tab (cached values)."""
import json

import pandas as pd
import pytest

from conftest import FIXTURES
from valueworkbench.analysis.buffett import BuffettAssumptions, compute
from valueworkbench.edgar.statements import Cell, Period, StatementSet

LABELS = [f"FY{y}" for y in range(2016, 2026)] + ["LTM Sep-2026"]


def template_statements() -> tuple[StatementSet, dict]:
    t = json.load(open(FIXTURES / "rol_buffett_template.json"))
    ends = [pd.Timestamp(f"{y}-12-31") for y in range(2016, 2026)] + [pd.Timestamp("2026-09-30")]
    periods = [Period(l, "LTM" if l.startswith("LTM") else "FY", e, e.year) for l, e in zip(LABELS, ends)]
    cells = {}
    m = 1e6
    for i, l in enumerate(LABELS):
        for key, name in [("Revenue", "sales"), ("NetIncome", "ni"), ("WCCashEffect", "wc"), ("DA", "da"),
                          ("Capex", "capex"), ("Acquisitions", "acq"), ("NetPPE", "ppe")]:
            cells[(key, l)] = Cell(t[name][i] * m)
        cells[("DilutedShares", l)] = Cell(t["shares"] * m)
    return StatementSet("84839", "ROL", periods, cells, {}, ends[-1], ends[-2]), t


def test_matches_template_with_old_capex_rule():
    st, t = template_statements()
    a = BuffettAssumptions(price=t["price"], maint_method="reported_ppe", include_rou_in_assets=False)
    r = compute(st, a)
    oe = {row.period: row.owner_earnings for row in r.rows}
    for label, expected in zip(LABELS[1:], t["oe"][1:]):
        assert oe[label] / 1e6 == pytest.approx(expected, abs=1e-6)
    # Cached values from first_pass_model.xlsx 'Buffett Style'
    assert r.normalized_oe / 1e6 == pytest.approx(487.6615, abs=1e-3)
    assert r.window_periods == LABELS[-6:]
    assert r.value_per_share == pytest.approx(41.7433, abs=1e-3)
    assert r.margin_of_safety == pytest.approx(0.1074, abs=1e-3)
    assert r.buy_price == pytest.approx(33.3946, abs=1e-3)
    assert r.upside == pytest.approx(0.1203, abs=1e-3)
    assert r.pvgo_pct_price == pytest.approx(0.4535, abs=1e-3)
    assert [d[1] for d in r.downside] == pytest.approx([30.5439, 15.2719, 10.1813], abs=1e-3)
    assert [d[2] for d in r.downside] == pytest.approx([-0.1803, -0.5901, -0.7268], abs=1e-3)
    assert r.oe_yield_price == pytest.approx(0.0280, abs=1e-3)
    assert r.expected_return_price == pytest.approx(0.0530, abs=1e-3)
    # Data-table corners: r=4.75%/g=2.25% -> 41.64; r=5.25%/g=2.75% -> 41.85
    grid = r.sensitivity["values"]
    assert grid[1][1] == pytest.approx(41.6415, abs=1e-3)
    assert grid[3][3] == pytest.approx(41.8451, abs=1e-3)
    assert grid[2][2] == pytest.approx(41.7433, abs=1e-3)


def test_asset_intensity_rule_and_floor():
    st, t = template_statements()
    a = BuffettAssumptions(price=t["price"], include_rou_in_assets=False)  # new default rule
    r = compute(st, a)
    # Template's 'Estimated Growth Capex' row (avg intensity of FY2020-LTM x change in sales)
    assert r.avg_intensity == pytest.approx(0.1440, abs=1e-4)
    by = {row.period: row for row in r.rows}
    assert by["FY2025"].growth_capex / 1e6 == pytest.approx(53.6175, abs=1e-3)
    # LTM change in sales is measured against the last fiscal year (template does the same)
    assert by["LTM Sep-2026"].growth_capex / 1e6 == pytest.approx(32.6209, abs=1e-3)
    # Growth estimate > total capex -> maintenance floors at 0 and says so
    assert by["FY2025"].maint_capex == 0.0
    assert any("floored at 0" in f for f in by["FY2025"].flags)
    # FY2021: total 101.6 vs growth 37.89 -> maintenance 63.71
    assert by["FY2021"].maint_capex / 1e6 == pytest.approx(101.6 - 37.8866, abs=1e-3)


def test_override_and_alternatives():
    st, t = template_statements()
    a = BuffettAssumptions(price=t["price"], growth_capex_override={"FY2025": 10e6})
    r = compute(st, a)
    row = [x for x in r.rows if x.period == "FY2025"][0]
    assert row.maint_capex / 1e6 == pytest.approx(35.6 - 10.0)
    assert row.maint_alt["da"] / 1e6 == pytest.approx(124.744)
    assert row.maint_alt["reported_ppe"] / 1e6 == pytest.approx(28.1)


def test_rate_must_exceed_growth():
    st, t = template_statements()
    r = compute(st, BuffettAssumptions(price=t["price"], discount_rate=0.02, growth=0.025))
    assert r.value_per_share is None and any("exceed" in n for n in r.notes)


def test_owner_earnings_override_growth_and_history():
    st, t = template_statements()
    base = compute(st, BuffettAssumptions(price=t["price"]))
    fy = [r for r in base.rows if r.period.startswith("FY")]
    assert fy[-2].owner_earnings > 0
    assert fy[-1].oe_growth == pytest.approx(fy[-1].owner_earnings / fy[-2].owner_earnings - 1)
    assert set(base.oe_history) == {3, 5, 7, 10}
    assert base.oe_history[3]["avg"] == pytest.approx(sum(r.owner_earnings for r in fy[-3:]) / 3)
    assert base.oe_history[10]["n"] < 10          # the first year has no prior sales, so no owner earnings
    a = BuffettAssumptions(price=t["price"], oe_override={"LTM Sep-2026": 500e6})
    r = compute(st, a)
    assert r.rows[-1].owner_earnings == 500e6 and r.rows[-1].oe_computed == base.rows[-1].owner_earnings
    assert r.normalized_oe != base.normalized_oe
