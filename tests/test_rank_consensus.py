from datetime import date

import pytest

from test_dcf import st, template_assumptions  # noqa: F401  (fixture)
from valueworkbench.analysis import dcf, rank


def test_per_share_and_share_overrides(st):  # noqa: F811
    a = template_assumptions()
    r = dcf.compute(st, a)
    yr = [f for f in r.forecast if f.get("t")]
    assert all(f["eps"] is not None and f["shares"] for f in yr)
    a.overrides["share_change"] = -0.02
    a.shares_by_year = {"2": 0.05}
    r2 = [f for f in dcf.compute(st, a).forecast if f.get("t")]
    assert r2[0]["share_change"] == pytest.approx(-0.02)
    assert r2[1]["share_change"] == pytest.approx(0.05)
    assert r2[1]["shares"] == pytest.approx(r2[0]["shares"] * 1.05)
    assert r2[2]["shares"] == pytest.approx(r2[1]["shares"] * 0.98)


def test_fiscal_years_blend_and_consensus(st):  # noqa: F811
    r = dcf.compute(st, template_assumptions())
    fys = [p for p in st.periods if p.kind == "FY"]
    mine = dcf.fiscal_years(r, fys[-1].label, fys[-1].end.date())
    assert mine and mine[0]["label"].startswith("FY")
    assert int(mine[1]["label"][2:]) == int(mine[0]["label"][2:]) + 1
    rows = dcf.consensus_vs(mine, {mine[0]["label"]: {"eps": mine[0]["eps"] * 1.10}}, 0.05)
    assert rows[0]["eps"]["diff"] == pytest.approx(1 / 1.10 - 1)
    assert rows[0]["eps"]["flag"] and rows[1]["eps"]["diff"] is None


class _Est:
    def __init__(self, eps):
        self.eps, self.revenue, self.analysts = eps, None, 5


class _MD:
    price = 50.0
    current_fy = _Est(2.0)
    next_fy = _Est(2.2)
    current_fy_end = (date.today().replace(month=12, day=31)).isoformat()
    daily = {"2026-01-02": 40.0, "2026-06-01": 50.0}
    bench_daily = {"2026-01-02": 100.0, "2026-06-01": 105.0}


def test_rank_row():
    bodies = {"targets": {"price_target": 60.0, "buy_target": 40.0},
              "model": {"_result": {"eps_yr1": 2.4}},
              "scenarios": {"bear": {"price": 30, "prob": 25}, "base": {"price": 55, "prob": 50},
                            "bull": {"price": 80, "prob": 25}},
              "journal_log": {"events": [{"at": "2026-01-02T15:00:00+00:00", "kind": "status", "from": "",
                                          "to": "Watching", "price": 40.0}]},
              "where_to_care": {"gate": {"too_hard": True}}}
    r = rank.row("1", "XYZ", "XYZ Corp", bodies, _MD(), market_pe=20.0)
    assert r["upside"] == pytest.approx(0.2) and r["to_buy"] == pytest.approx(-0.2)
    assert r["risk_value"] == pytest.approx(55.0) and r["risk_upside"] == pytest.approx(0.1)
    assert r["pe_target"] == pytest.approx(25.0)
    assert r["eps_cons"] is not None and r["vs_cons"] is not None
    assert r["rel_pe"] == pytest.approx(r["pe_now"] / 20.0)
    assert r["since_return"] == pytest.approx(0.25) and r["since_vs_spy"] == pytest.approx(0.20)
    assert r["too_hard"]
    assert rank.scenario_value({})[0] is None


def test_first_fiscal_year_has_cash_flow_per_share(st):  # noqa: F811
    r = dcf.compute(st, template_assumptions())
    fys = [p for p in st.periods if p.kind == "FY"]
    mine = dcf.fiscal_years(r, fys[-1].label, fys[-1].end.date())
    assert all(m["cfps"] is not None for m in mine)
