import pytest

from valueworkbench.analysis import management as G


def grade(mg, k, g, conf="Medium"):
    mg["grades"][k].update(grade=g, conf=conf)


def test_old_body_loads_and_nothing_graded():
    mg = G.normalize({"grades": {"capital": {"grade": 4, "note": "x"}}, "verdict": "ok"})
    assert mg["grades"]["capital"]["conf"] == "Medium" and mg["grades"]["talent"]["grade"] is None
    assert mg["weights"] == {p: w for p, _l, w in G.PILLARS} and mg["red_flag"]["on"] is False
    s = G.score(G.normalize(None))
    assert s["score"] is None and s["band"] == "" and s["graded"] == 0 and s["of"] == len(G.CRITERIA)
    assert s["warnings"] == []


def test_ungraded_excluded_and_weights():
    mg = G.normalize(None)
    grade(mg, "capital", 5)              # capital allocation pillar (30), 1 of 3 criteria
    grade(mg, "candor", 0)               # candor pillar (20), 1 of 2 criteria
    s = G.score(mg)
    # capital weight 30/3 = 10, candor 20/2 = 10 -> (10*1 + 10*0) / 20
    assert s["score"] == pytest.approx(50.0) and s["band"] == "Average" and s["graded"] == 2
    assert s["pillars"]["capital_alloc"]["score"] == 100 and s["pillars"]["execution"]["score"] is None
    mg["weights"]["candor_comm"] = 0     # your weights: zero drops the pillar from the total
    assert G.score(mg)["score"] == pytest.approx(100.0)
    mg["weights"]["candor_comm"] = 20
    grade(mg, "payout", 5)
    grade(mg, "prudence", 5)             # capital pillar 30 fully at 5, candor 10 at 0 -> 30/40
    assert G.score(mg)["score"] == pytest.approx(75.0)


def test_all_graded_bands_and_low_confidence_marked_not_capped():
    mg = G.normalize(None)
    for k, _l in G.GRADES:
        grade(mg, k, 4)
    grade(mg, "talent", 4, "Low")
    s = G.score(mg)
    assert s["score"] == pytest.approx(80.0) and s["band"] == "Good" and s["graded"] == 12
    assert s["low_conf"] == ["talent"]
    assert [G.band(x) for x in (90, 85, 70, 50, 30, 0)] == ["Exceptional", "Exceptional", "Good", "Average",
                                                             "Weak", "Poor"]


def test_red_flags_warn_but_never_cap():
    mg = G.normalize(None)
    for k, _l in G.GRADES:
        grade(mg, k, 5)
    assert G.score(mg)["warnings"] == []
    mg["red_flag"] = {"on": True, "note": "CEO's brother's firm is the main supplier"}
    s = G.score(mg, [{"level": "red", "what": "8-K 4.02: restatement"}, {"level": "info", "what": "5.02"}])
    assert s["score"] == pytest.approx(100.0)        # not capped
    assert any("main supplier" in w for w in s["warnings"])
    assert any("1 red filing flag" in w and "restatement" in w for w in s["warnings"])
    mg["red_flag"]["on"] = False
    grade(mg, "accounting", 1)
    w = G.score(mg)["warnings"]
    assert any("Accounting conservatism graded 1/5" in x for x in w) and "not capped" in w[-1]
