import pandas as pd
import pytest

from valueworkbench.analysis import comps, ratios, scores
from valueworkbench.edgar.statements import Cell, Period, StatementSet


def make_st(data: dict[str, dict[str, float]]) -> StatementSet:
    periods = [Period(lab, "FY", pd.Timestamp(f"{2020 + i}-12-31"), 2020 + i) for i, lab in enumerate(data)]
    cells = {(k, lab): Cell(v) for lab, vals in data.items() for k, v in vals.items()}
    return StatementSet("1", "Test", periods, cells, {}, None, None)


BASE = {"Revenue": 1000, "CostOfRevenue": 600, "EBIT": 150, "NetIncome": 90, "PretaxIncome": 120,
        "IncomeTax": 30, "InterestExpense": 30, "DA": 50, "CFO": 140, "Capex": 60, "Assets": 2000,
        "CurrentAssets": 500, "CurrentLiabilities": 300, "RetainedEarnings": 400, "Liabilities": 1200,
        "Equity": 800, "NetPPE": 700, "Receivables": 100, "SGA": 200, "LTDebt": 500, "TotalDebt": 500,
        "Cash": 50, "Inventory": 80, "AccountsPayable": 60, "DilutedShares": 100, "SharesOutstanding": 100,
        "Dividends": 30}


def test_altman_versions():
    st = make_st({"FY2020": BASE, "FY2021": BASE})
    z = scores.altman(st, "7340")[-1]   # services -> Z''
    x1, x2, x3, x4 = 200 / 2000, 400 / 2000, 150 / 2000, 800 / 1200
    assert z["z"] == pytest.approx(6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4)
    assert z["zone"] == "grey"
    m = scores.altman(st, "2080", {"FY2021": 3000})[-1]   # manufacturer, uses market cap
    assert m["z"] == pytest.approx(1.2 * x1 + 1.4 * x2 + 3.3 * x3 + 0.6 * 3000 / 1200 + 1.0 * 1000 / 2000)
    assert scores.altman(st, "2080", {})[-1]["z"] is None   # no market cap yet
    assert scores.altman(st, "6021") == []                   # bank
    assert "isn't meaningful" in scores.altman_text(None)


def test_beneish_neutral_and_flag():
    st = make_st({"FY2020": BASE, "FY2021": BASE})
    b = scores.beneish(st)[-1]
    # Same statements both years: every index 1, accruals (90 - 140) / 2000
    expected = -4.84 + 0.920 + 0.528 + 0.404 + 0.892 + 0.115 - 0.172 - 0.327 + 4.679 * (-50 / 2000)
    assert b["m"] == pytest.approx(expected)
    assert b["flag"] == "unlikely" and not b["missing"]
    hot = dict(BASE, Receivables=250, Revenue=1300, NetIncome=200)
    b2 = scores.beneish(make_st({"FY2020": BASE, "FY2021": hot}))[-1]
    assert b2["m"] > b["m"] and b2["components"]["DSRI"] > 1
    assert "Beneish M was built" in scores.beneish_text(b, "6021")


def test_ratios_fixed_formulas():
    st = make_st({"FY2020": BASE, "FY2021": BASE})
    r = ratios.compute(st, {"FY2021": 2000}, ke=0.1, wacc=0.08)["FY2021"]
    assert r["tax_burden"] == pytest.approx(90 / 120)
    assert r["int_burden"] == pytest.approx(120 / 150)
    assert r["roe"] == pytest.approx(90 / 800)      # 5-stage product = NI / avg equity
    assert r["ri_margin"] == pytest.approx((90 - 0.1 * 800) / 1000)
    assert r["roic"] == pytest.approx(150 * 0.75 / (800 + 500 - 50))
    assert r["pe"] == pytest.approx(2000 / 90)
    assert r["ev_ebitda"] == pytest.approx((2000 + 500 - 50) / 200)
    assert r["dso"] == pytest.approx(365 / (1000 / 100))
    v = ratios.statement_view(st, "Income statement", "Common size")
    assert v["rows"][0]["values"] == [1.0, 1.0]
    bs = ratios.statement_view(st, "Balance sheet", "Common size")
    assert next(x for x in bs["rows"] if x["key"] == "Equity")["values"][-1] == pytest.approx(0.4)


def test_comps_stats_and_implied():
    s = comps.stats([10, 20, 30])
    assert s["median"] == 20 and s["cv"] == pytest.approx(10 / 20)
    assert comps.cv_word(0.1) == "tight" and comps.cv_word(0.6) == "wide"
    st = make_st({"FY2020": BASE, "FY2021": BASE})
    imp = {r["key"]: r for r in comps.implied(st, {"ev_ebitda": 10, "pe": 20}, price=10)}
    assert imp["ev_ebitda"]["per_share"] == pytest.approx((10 * 200 - (500 - 50)) / 100)
    assert imp["pe"]["per_share"] == pytest.approx(20 * 90 / 100)
    assert imp["pe"]["upside"] == pytest.approx(18 / 10 - 1)
    row = comps.peer_row(st, 20)
    assert row["mcap"] == 2000 and row["pb"] == pytest.approx(2000 / 800)
    t = comps.txn_multiples({"ev": "1,200", "revenue": "400", "ebitda": "", "ebit": "100"})
    assert t == {"ev_rev": 3.0, "ev_ebitda": None, "ev_ebit": 12.0}
    cs = comps.CompsSet.from_body({"peers": ["ctas"], "transactions": [{"target": "X"}]})
    assert cs.body() == {"peers": ["CTAS"], "transactions": [{"target": "X"}]}


def test_peer_trends():
    from valueworkbench.analysis import comps as C
    subj = {"FY2020": {"ebit_margin": 0.15}, "FY2021": {"ebit_margin": 0.18}, "FY2022": {"ebit_margin": 0.20}}
    peers = {"A": {"FY2020": {"ebit_margin": 0.10}, "FY2021": {"ebit_margin": 0.11}, "FY2022": {"ebit_margin": 0.10}},
             "B": {"FY2020": {"ebit_margin": 0.20}, "FY2021": {"ebit_margin": 0.19}, "FY2022": {"ebit_margin": 0.18}},
             "C": {"FY2020": {"ebit_margin": 0.12}, "FY2022": {"ebit_margin": 0.12}}}
    t = C.trends(subj, peers, "ebit_margin")
    r0, r2 = t["rows"][0], t["rows"][-1]
    assert r0["median"] == 0.12 and abs(r0["gap"] - 0.03) < 1e-12 and r0["rank"] == 2 and r0["of"] == 4
    assert r2["rank"] == 1 and t["rows"][1]["n"] == 2
    s = t["summary"]
    assert s["direction"] == "gaining ground" and s["better_years"] == 3
    lev = C.trends({"FY2020": {"nd_ebitda": 3.0}, "FY2021": {"nd_ebitda": 1.0}},
                   {"A": {"FY2020": {"nd_ebitda": 2.0}, "FY2021": {"nd_ebitda": 2.0}}}, "nd_ebitda")
    assert lev["summary"]["direction"] == "gaining ground" and lev["summary"]["better_years"] == 1


def test_trend_sentence():
    from valueworkbench.analysis import comps as C
    from valueworkbench.ui.comps_page import trend_sentence
    subj = {"FY2020": {"ebit_margin": 0.15}, "FY2022": {"ebit_margin": 0.20}}
    peers = {"A": {"FY2020": {"ebit_margin": 0.12}, "FY2022": {"ebit_margin": 0.14}}}
    s = trend_sentence("EBIT margin", "%", C.trends(subj, peers, "ebit_margin")["summary"], 1)
    assert "+3.0 pts" in s and "+6.0 pts" in s and "gaining ground" in s and "2 of 2" in s
    assert "Add peers" in trend_sentence("EBIT margin", "%", {"years": 0}, 0)


def test_trends_skip_years_subject_or_peers_lack():
    from valueworkbench.analysis import comps as C
    subj = {"FY2024": {"ebit_margin": 0.2}, "FY2025": {"ebit_margin": 0.2}}
    peers = {"A": {"FY2024": {"ebit_margin": 0.1}, "FY2025": {"ebit_margin": 0.1}, "FY2026": {"ebit_margin": 0.3}},
             "B": {"FY2024": {"ebit_margin": 0.1}}}
    ys = [r["year"] for r in C.trends(subj, peers, "ebit_margin")["rows"]]
    assert ys == ["2024"]


def test_ratio_averages():
    from valueworkbench.analysis.ratios import averages
    data = {f"FY{y}": {"roe": 0.1 * (i + 1)} for i, y in enumerate(range(2016, 2026))}
    data["LTM"] = {"roe": 9.0}
    a = averages(data, "roe")
    assert abs(a[3] - 0.9) < 1e-9 and abs(a[10] - 0.55) < 1e-9
    data["FY2024"]["roe"] = None
    assert averages(data, "roe")[3] is None


def test_model_grid_cells_map_to_drivers():
    from valueworkbench.ui.model_page import grid_driver
    act = {"method": "Growth", "margin_year": 7}
    assert grid_driver("growth", 1, act) == "growth_y1" and grid_driver("growth", 4, act) == "growth_y2_5"
    assert grid_driver("growth", 7, act) is None and grid_driver("margin", 3, act) == "margin@3"
    assert grid_driver("margin", 7, act) == "margin@7" and grid_driver("sc", 8, act) == "sc_y6_10"
    assert grid_driver("growth", 1, {"method": "TAM"}) is None
