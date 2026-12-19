import pytest

from valueworkbench.analysis import moat as M


def card(grades: dict, conf: dict | None = None, **kw):
    c = M.blank()
    for k, g in grades.items():
        c["grades"][k]["grade"] = g
    for k, v in (conf or {}).items():
        c["grades"][k]["conf"] = v
    c.update(kw)
    return c


def test_weights_and_full_score():
    assert sum(M.WEIGHT.values()) == 100
    assert sum(w for _, w in M.PILLARS) == 100
    s = M.score(card({k: 5 for k in M.KEYS}))
    assert s["score"] == 100 and s["complete"] and s["band"] == "Wide, very high confidence" and not s["warnings"]


def test_low_confidence_caps_and_partial():
    s = M.score(card({k: 5 for k in M.KEYS}, {"M1": "Low"}))
    assert s["score"] == pytest.approx(100 - 22 * 2 / 5) and s["capped"] == ["M1"]
    part = M.score(card({"M1": 4}))
    assert not part["complete"] and part["band"] == "" and part["score"] == pytest.approx(22 * 4 / 5)


def test_gates_are_warnings_only():
    g = {k: 4 for k in M.KEYS}
    g["P1"] = 1
    s = M.score(card(g))
    assert s["score"] == pytest.approx(100 * 4 / 5 - 15 * 3 / 5)   # unchanged by the gate
    assert any("No proof" in w and "40" in w for w in s["warnings"])
    emerging = M.score(card(g, emerging=True, emerging_why="expensed R&D"))
    assert any("55" in w for w in emerging["warnings"])
    assert any("returns don't confirm" in c for c in s["contradictions"])
    wide = {k: 5 for k in M.KEYS}
    wide["T2"] = 2
    s2 = M.score(card(wide))
    assert any("Wide-moat check" in w for w in s2["warnings"])


def test_base_rate():
    assert M.base_rate([80, 75, 90, 72, 60]) .startswith("80%")
    assert M.base_rate([50, 40]) == ""
