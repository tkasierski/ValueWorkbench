"""The Model engine must reproduce first_pass_model.xlsx's Model tab (cached values, ROL)."""
import json
from pathlib import Path

import pytest

from test_workspace_ui import FakeClient
from valueworkbench.analysis import dcf
from valueworkbench.config import Settings
from valueworkbench.store import Store
from valueworkbench.workspace import load_company

FIX = json.loads((Path(__file__).parent / "fixtures" / "rol_model_template.json").read_text())
S = FIX["summary"]
ROWS = FIX["rows"]
FCOLS = "OPQRSTUVWX"


@pytest.fixture
def st(tmp_path, monkeypatch, rol_payload):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    return load_company("ROL", Settings(sec_user_agent="T t@example.com"), Store(tmp_path / "w.db"),
                        client=FakeClient(rol_payload), filings_fetcher=False).statements


def template_assumptions():
    return dcf.ModelAssumptions(price=37.26, rfr=0.05, erp=0.055, beta=0.67, cost_of_debt=0.06, kd_yours=True,
                                marginal_tax=0.21,
                                overrides={"growth_y1": 0.10, "growth_y2_5": 0.19, "margin_target": 0.15,
                                           "margin_year": 5, "terminal_growth": 0.03, "terminal_roic": 0.40})


def test_matches_template(st):
    r = dcf.compute(st, template_assumptions())
    c = r.capital
    assert c["ke"] == pytest.approx(S["M9"])
    assert c["weight_debt"] == pytest.approx(S["M13"], rel=1e-6)
    assert c["wacc"] == pytest.approx(S["M14"], rel=1e-9)
    act = {d.key: d for d in r.drivers}
    assert act["growth_y1"].suggested == pytest.approx(S["Q6"])
    assert act["margin_y1"].active == pytest.approx(S["Y5"])
    assert act["margin_target"].suggested == pytest.approx(S["W6"])
    assert act["tax_y1_5"].active == pytest.approx(S["Y8"])
    assert act["sc_y1_5"].active == pytest.approx(S["Y9"])
    for i, col in enumerate(FCOLS):
        f = r.forecast[i]
        assert f["revenue"] / 1e6 == pytest.approx(ROWS["36"][col], rel=1e-9)
        assert f["margin"] == pytest.approx(ROWS["38"][col], rel=1e-9)
        assert f["fcff"] / 1e6 == pytest.approx(ROWS["44"][col], rel=1e-9)
        assert f["ic"] / 1e6 == pytest.approx(ROWS["45"][col], rel=1e-9)
        assert f["pv"] / 1e6 == pytest.approx(ROWS["53"][col], rel=1e-9)
    assert r.forecast[-1]["fcff"] / 1e6 == pytest.approx(ROWS["44"]["Y"], rel=1e-9)
    v = r.valuation
    for key, cell in [("pv_fcff", "C57"), ("tv", "C58"), ("pv_tv", "C59"), ("ev", "C60"), ("equity", "C63")]:
        assert v[key] / 1e6 == pytest.approx(S[cell], rel=1e-9), key
    assert v["value_per_share"] == pytest.approx(S["C65"], rel=1e-9)
    assert v["upside"] == pytest.approx(S["C67"], rel=1e-9)
    assert v["tv_pct_ev"] == pytest.approx(S["C68"], rel=1e-9)


def test_history_matches_template(st):
    r = dcf.compute(st, template_assumptions())
    h = {x["label"]: x for x in r.history}
    # FY2019-20 debt differs from the template's EDGAR pull (known ROL review flag), so FY2021's
    # reinvestment (vs FY2020) differs too; from FY2022 on, every figure matches.
    for col, label in zip("JKLMN", ["FY2022", "FY2023", "FY2024", "FY2025", "LTM Sep-2026"]):
        assert h[label]["sc"] == pytest.approx(ROWS["42"][col], rel=1e-9)
        assert h[label]["fcff"] / 1e6 == pytest.approx(ROWS["44"][col], rel=1e-9)


def test_residual_income_and_guards(st):
    r = dcf.compute(st, template_assumptions())
    assert r.ri["value_per_share"] and r.ri["value_per_share"] > 0
    # RI with no excess return equals book: if every year ROE == ke, value == book
    a = template_assumptions()
    a.overrides["terminal_growth"] = 0.20
    bad = dcf.compute(st, a)
    assert not bad.valuation["wacc_gt_g"] and any("WACC" in n for n in bad.notes)
    # TAM method without inputs falls back to Growth with a note
    a2 = template_assumptions()
    a2.overrides["method"] = "TAM"
    assert any("TAM method needs" in n for n in dcf.compute(st, a2).notes)
    # TAM method: yr-10 revenue = TAM x (1+g)^10 x target share
    a3 = template_assumptions()
    a3.overrides.update(method="TAM", tam=20000, tam_growth=0.05, target_share=0.3)
    t = dcf.compute(st, a3)
    assert t.forecast[9]["revenue"] == pytest.approx(20000e6 * 1.05 ** 10 * 0.3)
    assert dcf.ModelAssumptions.from_dict(a3.to_dict()) == a3


def test_returns_history(st):
    from valueworkbench.analysis import returns
    r = dcf.compute(st, template_assumptions())
    h = {x["label"]: x for x in returns.history(st, r)}
    fy = h["FY2025"]
    ni, rev = st.value("NetIncome", "FY2025"), st.value("Revenue", "FY2025")
    avg_a = (st.value("Assets", "FY2025") + st.value("Assets", "FY2024")) / 2
    avg_e = (st.value("Equity", "FY2025") + st.value("Equity", "FY2024")) / 2
    assert fy["roe"] == pytest.approx(ni / avg_e)          # DuPont identity
    assert fy["asset_turnover"] == pytest.approx(rev / avg_a)
    assert fy["ri"] == pytest.approx(ni - r.capital["ke"] * st.value("Equity", "FY2024"))
    assert fy["roic_spread"] == pytest.approx(fy["roic"] - r.capital["wacc"])


def test_cost_of_debt_from_company(st):
    a = template_assumptions()
    a.kd_yours = False
    a.cost_of_debt = None
    r = dcf.compute(st, a)
    sugg, why = dcf.cost_of_debt_suggestion(st)
    assert r.capital["cost_of_debt"] == pytest.approx(sugg if sugg is not None else dcf.DEFAULT_KD)
    assert r.capital["kd_source"] == why
    # older saves (no kd_yours) drop the 6% placeholder and use the company's rate
    assert dcf.ModelAssumptions.from_dict({"cost_of_debt": 0.06}).cost_of_debt is None


def test_three_stage_fade(st):
    a = template_assumptions()
    two = dcf.compute(st, a)
    assert two.valuation["stages"] == 2
    a.stages = 3
    r = dcf.compute(st, a, moat_score=80)
    act = {d.key: d for d in r.drivers}
    assert act["fade_years"].active == 20                      # wide moat -> 20 fade years
    assert act["ronic_end"].active == pytest.approx(r.capital["wacc"])
    t = r.valuation["three"]
    assert len(t["rows"]) == 20
    assert sum(t["pct"].values()) == pytest.approx(1.0)
    assert r.valuation["value_per_share"] == pytest.approx(t["value_per_share"])
    assert r.valuation["two_stage_vps"] == pytest.approx(two.valuation["value_per_share"])
    # stage 1 PV is the same forecast either way
    assert t["pv1"] == pytest.approx(two.valuation["pv_fcff"])
    assert dcf.compute(st, a, moat_score=55).valuation["three"]["years"] == 10
    assert dcf.compute(st, a, moat_score=20).valuation["three"]["years"] == 3


def test_three_stage_no_excess_return_equals_straight_to_stage3(st):
    """If new capital earns WACC throughout the fade, the fade adds no value: same as no fade at all."""
    a = template_assumptions()
    a.stages = 3
    base = dcf.compute(st, a)
    w, g = base.capital["wacc"], 0.03
    a.overrides.update(fade_years=0)
    v0 = dcf.compute(st, a).valuation["three"]["ev"]
    a.overrides.update(fade_years=15, ronic_start=w, ronic_end=w, fade_growth=g)
    v15 = dcf.compute(st, a).valuation["three"]["ev"]
    assert v15 == pytest.approx(v0, rel=1e-9)


def test_margin_for_one_year_only(st):
    a = template_assumptions()
    base = dcf.compute(st, a).forecast
    a.margin_by_year = {"3": 0.25}
    r = dcf.compute(st, a).forecast
    assert r[2]["margin"] == pytest.approx(0.25)
    for i in (0, 1, 3, 4, 5, 9):
        assert r[i]["margin"] == pytest.approx(base[i]["margin"])
    assert dcf.ModelAssumptions.from_dict(a.to_dict()).margin_by_year == {"3": 0.25}
