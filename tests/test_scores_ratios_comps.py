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
