from valueworkbench.analysis import where_to_care as W
from valueworkbench.analysis import wtc_prompt as P
from test_wtc_factors import _st


def _result():
    st = _st()
    inputs = W.WtcInputs(eps_mode="ltm", note="Base is FY23 GAAP")
    return st, inputs, W.compute(st, inputs)


FACTORS = [
    {"text": "Price increase in pest control", "E": 5, "P": 4, "I": 4, "C": 3, "zone": "P", "size": 2.0,
     "size_unit": "% price", "keywords": "price, pest", "recurring": True},
    {"text": "Fuel cost spike", "E": 2, "P": 2, "I": 2, "C": 2, "zone": "OC", "size": 5, "size_unit": "$mm cost"},
    {"text": "CEO succession", "E": 4, "P": 4, "I": 4, "C": 4, "zone": "N"},
    {"text": "Unscored idea", "zone": "V"},
]


def test_prompt_lists_items_with_thresholds_and_placeholder():
    st, inputs, r = _result()
    text = P.build_prompt("Acme Corp", "ACME", r, inputs, FACTORS, P.PromptOptions(period="Q3 FY2026 call"))
    assert "Acme Corp (ACME)" in text and "Q3 FY2026 call" in text
    assert text.rstrip().endswith(P.PLACEHOLDER)
    rows = {x["line"]: x for x in r.rows}
    pricing = rows["Revenue: pricing"]["threshold"]
    assert f"${pricing / 1e6:,.1f}M" in text
    assert f"{rows['Tax rate']['threshold'] * 100:.2f} percentage points" in text
    assert f"{rows['Share count']['threshold'] / 1e6:,.1f}M shares" in text
    for line in rows:
        assert line in text
    eps = r.active["eps"]
    assert f"${eps * 0.95:,.2f} - ${eps * 1.05:,.2f}" in text
    for word in ("BREACH", "WATCH", "NO MENTION", "GUIDANCE", "ANALYST Q", "verbatim", "NEW"):
        assert word in text
    assert "Base is FY23 GAAP" in text
    # critical factors only by default: top 3 by T (CEO 16, pest 16, fuel 8); unscored excluded
    assert "Price increase in pest control" in text and "CEO succession" in text and "Fuel cost spike" in text
    assert "Unscored idea" not in text
    assert "My own sizing" in text
    assert "http" not in text and "www." not in text


def test_options_and_determinism():
    st, inputs, r = _result()
    a = P.build_prompt("Acme Corp", "ACME", r, inputs, FACTORS)
    assert a == P.build_prompt("Acme Corp", "ACME", r, inputs, FACTORS)
    no_f = P.build_prompt("Acme Corp", "ACME", r, inputs, FACTORS, P.PromptOptions(include_factors=False))
    assert "MY FACTORS" not in no_f and "Price increase" not in no_f
    no_n = P.build_prompt("Acme Corp", "ACME", r, inputs, FACTORS, P.PromptOptions(include_unthresholded=False))
    assert "CEO succession" not in no_n and "Price increase" in no_n
    every = P.build_prompt("Acme Corp", "ACME", r, inputs, FACTORS, P.PromptOptions(include_other_factors=True))
    assert "Unscored idea" in every


def test_prompt_without_eps_still_builds():
    r = W.WtcResult(guides={}, active={"eps": None, "materiality": 0.05}, rows=[], expectations={})
    text = P.build_prompt("Acme Corp", "", r)
    assert "Acme Corp" in text and text.rstrip().endswith(P.PLACEHOLDER)


def test_gate_summary_and_body_round_trip():
    from valueworkbench.analysis import where_to_care as W
    a = W.WtcInputs(gate={"understand": "yes", "edges": ["horizon"], "too_hard": False})
    b = W.WtcInputs.from_body(a.body())
    assert b.gate["edges"] == ["horizon"]
    assert W.gate_summary(b.gate) == "Understand it 10 years out: Yes. Edge: time horizon."
    assert W.gate_summary({"too_hard": True, "too_hard_why": "no edge on pricing"}) == "Too hard: no edge on pricing"
    assert "none named" in W.gate_summary({})
