import pytest

from valueworkbench.analysis import factors as F
from valueworkbench.analysis import where_to_care as W
from test_scores_ratios_comps import BASE, make_st


def _st():
    later = dict(BASE, Revenue=1200, EBIT=200, PretaxIncome=170, IncomeTax=40, NetIncome=130, DilutedEPS=1.3)
    return make_st({"FY2020": dict(BASE, DilutedEPS=0.9), "FY2021": dict(BASE, DilutedEPS=0.9),
                    "FY2022": dict(BASE, DilutedEPS=0.9), "FY2023": later})


def test_thresholds():
    st = _st()
    r = W.compute(st, W.WtcInputs(eps_mode="ltm"))
    a = r.active
    assert a["eps"] == 1.3 and a["shares"] == 100
    tax = (30 / 120 + 30 / 120 + 40 / 170) / 3
    assert a["tax"] == pytest.approx(tax)
    assert a["margin"] == pytest.approx((200 - 150) / (1200 - 1000))   # 3y incremental
    pre = 1.3 * 0.05 * 100 / (1 - tax)
    rows = {x["line"]: x for x in r.rows}
    assert rows["Revenue: pricing"]["threshold"] == pytest.approx(pre)
    assert rows["Revenue: volume"]["threshold"] == pytest.approx(pre / 0.25)
    assert rows["Tax rate"]["threshold"] == pytest.approx(0.05 * (1 - tax))
    assert rows["Share count"]["threshold"] == pytest.approx(100 * (1 - 1 / 1.05))
    avg = W.compute(st, W.WtcInputs(eps_mode="ltm", use_avg_margin=True)).active["margin"]
    assert avg == pytest.approx(200 / 1200)
    own = W.compute(st, W.WtcInputs(eps_mode="own", own_eps=2.0, tax_rate=0.2)).active
    assert own["eps"] == 2.0 and own["tax"] == 0.2


def test_expectations_blank_when_payout_over_100():
    st = make_st({"FY2020": BASE, "FY2021": dict(BASE, Buybacks=200)})
    ex = W.expectations(st, {"price": 20}, 1.0, 0.09)
    assert ex["payout"] > 1 and ex["intrinsic_g"] is None and "retention" in ex["why_blank"]
    ok = W.expectations(make_st({"FY2020": BASE, "FY2021": BASE}), {"price": 20}, 1.0, 0.09)
    assert ok["intrinsic_g"] == pytest.approx(90 / 800 * (1 - 30 / 90))
    assert ok["implied_g"] == pytest.approx(0.09 - (30 / 90) / 20)


def test_factor_paste_score_and_sizing():
    fs = F.parse_paste("1. Price hike in pest\n- New competitor\n\nFactor\tE\tZone\tP\tK\tSrc\tI\tC\n"
                       "Fuel costs\t3\tOC\t4\tK\t10-K\t2\t5")
    assert [f["text"] for f in fs] == ["Price hike in pest", "New competitor", "Fuel costs"]
    assert fs[0]["E"] is None and fs[2]["E"] == 3 and fs[2]["zone"] == "OC" and F.total(fs[2]) == 14
    fs[0].update(E=5, P=5, I=5, C=5, pinned=False)
    fs[1].update(pinned=True)
    assert F.critical(fs) == [0, 1, 2]
    active = {"eps": 1.0, "tax": 0.25, "shares": 100e6, "margin": 0.3, "price": 20.0, "materiality": 0.05}
    p = F.eps_impact({"zone": "P", "size": 2.0, "size_unit": "% price"}, active, 1000e6)
    assert p["pct"] == pytest.approx(0.02 * 1000e6 * 0.75 / 100e6 / 1.0)
    v = F.eps_impact({"zone": "V", "size": 50, "size_unit": "$mm revenue"}, active, 1000e6)
    assert v["pct"] == pytest.approx(50e6 * 0.3 * 0.75 / 100e6)
    t = F.eps_impact({"zone": "O-tax", "size": 1.0}, active, None)
    assert t["pct"] == pytest.approx(-0.01 / 0.75)
    sh = F.eps_impact({"zone": "O-shares", "size": 100, "size_unit": "$mm buyback"}, active, None)
    assert sh["pct"] == pytest.approx(100e6 / (100e6 - 5e6) - 1)
    assert "E = 5" in F.disagreement({"E": 5}, 0.01, 0.05)
    assert F.disagreement({"E": 3}, 0.01, 0.05) == ""
