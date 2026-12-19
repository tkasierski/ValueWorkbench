import pytest

from valueworkbench.analysis import valuation_summary as V


def test_blend_weighted_average():
    r = V.blend({"buffett": 100.0, "model": 200.0}, {"buffett": 50, "model": 50})
    assert r["value"] == pytest.approx(150.0)
    assert r["shares"] == {"buffett": 0.5, "model": 0.5}


def test_weights_renormalize_over_methods_with_values():
    r = V.blend({"buffett": 100.0, "model": None, "comps": 80.0}, {"buffett": 60, "model": 30, "comps": 20})
    assert r["value"] == pytest.approx((60 * 100 + 20 * 80) / 80)
    assert set(r["shares"]) == {"buffett", "comps"}
    assert sum(r["shares"].values()) == pytest.approx(1.0)


def test_zero_weight_excluded():
    r = V.blend({"buffett": 100.0, "own": 999.0}, {"buffett": 50, "own": 0})
    assert r["value"] == pytest.approx(100.0)
    assert "own" not in r["shares"]


def test_empty_gives_none():
    assert V.blend({}, V.DEFAULT_WEIGHTS)["value"] is None
    assert V.blend({"buffett": None, "model": None}, V.DEFAULT_WEIGHTS)["value"] is None
    assert V.blend({"buffett": 100.0}, {"buffett": 0})["value"] is None
    assert V.blend({"buffett": float("nan")}, {"buffett": 50})["value"] is None


def test_upside_and_buy_price():
    assert V.upside(120.0, 100.0) == pytest.approx(0.2)
    assert V.upside(None, 100.0) is None
    assert V.upside(120.0, None) is None
    assert V.buy_price(100.0, 0.25) == pytest.approx(75.0)
    assert V.buy_price(None, 0.25) is None


def test_comps_value():
    rows = [{"key": "pe", "per_share": 10.0}, {"key": "ev_ebitda", "per_share": 30.0},
            {"key": "pb", "per_share": None}, {"key": "ev_rev", "per_share": -5.0}, {"key": "pfcf", "per_share": 20.0}]
    assert V.comps_value(rows) == pytest.approx(20.0)
    assert V.comps_value(rows, "ev_ebitda") == pytest.approx(30.0)
    assert V.comps_value(rows, "pb") is None
    assert V.comps_value([]) is None


def test_body_round_trip_and_defaults():
    s = V.from_body(None, default_mos=0.3)
    assert s["weights"] == V.DEFAULT_WEIGHTS and s["mos"] == 0.3 and not s["mos_set"]
    assert "mos" not in V.to_body(s)                  # follows the Buffett MOS until you set one
    s["weights"]["comps"] = 25.0
    s.update(mos=0.15, mos_set=True, own_value=42.0)
    back = V.from_body(V.to_body(s), default_mos=0.3)
    assert back["weights"]["comps"] == 25.0 and back["mos"] == 0.15 and back["own_value"] == 42.0
    assert V.from_body({}, None)["mos"] == V.DEFAULT_MOS
