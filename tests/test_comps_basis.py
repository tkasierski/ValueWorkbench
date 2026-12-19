"""Comps: LTM in history / trends, and the implied-value basis settings."""
import pandas as pd
import pytest

from valueworkbench.analysis import comps as C
from valueworkbench.edgar.statements import Cell, Period, StatementSet
from valueworkbench.market import Estimate, MarketData

BASE = {"Revenue": 1000, "EBIT": 150, "NetIncome": 90, "PretaxIncome": 120, "IncomeTax": 30,
        "InterestExpense": 30, "DA": 50, "CFO": 140, "Capex": 60, "Equity": 800, "TotalDebt": 500,
        "Cash": 50, "DilutedShares": 100, "SharesOutstanding": 100, "Assets": 2000}


def make_st(years: int = 5, ltm: dict | None = None) -> StatementSet:
    data = {f"FY{2020 + i}": dict(BASE, Revenue=1000 + 100 * i, NetIncome=90 + 10 * i) for i in range(years)}
    periods = [Period(lab, "FY", pd.Timestamp(f"{2020 + i}-12-31"), 2020 + i) for i, lab in enumerate(data)]
    if ltm is not None:
        data["LTM Jun-2025"] = ltm
        periods.append(Period("LTM Jun-2025", "LTM", pd.Timestamp("2025-06-30"), 2025))
    cells = {(k, lab): Cell(v) for lab, vals in data.items() for k, v in vals.items()}
    return StatementSet("1", "Test", periods, cells, {}, None, None)


def test_stats_percentiles():
    s = C.stats([10, 20, 30, 40, 50])
    assert s["p25"] == 20 and s["p75"] == 40


def test_basis_figures_and_ntm():
    st = make_st(5, ltm=dict(BASE, Revenue=1600, NetIncome=150))
    md = MarketData("T", "", price=20, current_fy=Estimate(revenue=1700, eps=1.6),
                    next_fy=Estimate(revenue=1900, eps=1.8), current_fy_end="2026-06-30")
    f = C.basis_figures(st, md, {"EBITDA": 250}, today=pd.Timestamp("2025-12-30").date())
    assert f["ltm"]["Revenue"] == 1600 and f["fy"]["Revenue"] == 1400
    assert f["avg3"]["Revenue"] == pytest.approx(1300) and f["avg5"]["Revenue"] == pytest.approx(1200)
    w = 182 / 365
    assert f["ntm"]["Revenue"] == pytest.approx(w * 1700 + (1 - w) * 1900)
    assert f["ntm"]["NetIncome"] == pytest.approx((w * 1.6 + (1 - w) * 1.8) * 100)
    assert f["ntm"]["EBITDA"] is None and "revenue and EPS only" in C.basis_note("ntm", "EBITDA", f)
    assert f["norm"]["EBITDA"] == 250 and f["norm"]["Revenue"] is None
    short = make_st(2)
    assert C.basis_figures(short)["avg3"]["Revenue"] is None
    assert "Needs 3" in C.basis_note("avg3", "Revenue", C.basis_figures(short))


def test_implied_on_each_basis():
    st = make_st(5, ltm=dict(BASE, Revenue=1600, NetIncome=150))
    # LTM default keeps the old behaviour
    pe = {r["key"]: r for r in C.implied(st, {"pe": 20}, price=25)}["pe"]
    assert pe["per_share"] == pytest.approx(20 * 150 / 100) and pe["basis"] == "ltm"
    # 3-year average of net income (110, 120, 130), net debt and shares from the latest balance sheet
    r = {x["key"]: x for x in C.implied(st, {"pe": 20, "ev_rev": 2}, basis="avg3")}
    assert r["pe"]["metric"] == pytest.approx(120) and r["pe"]["per_share"] == pytest.approx(24)
    assert r["ev_rev"]["ev"] == pytest.approx(2 * 1300)
    assert r["ev_rev"]["equity"] == pytest.approx(2600 - 450) and r["ev_rev"]["per_share"] == pytest.approx(21.5)
    # per-row override and your normalized figure
    r = {x["key"]: x for x in C.implied(st, {"pe": 20, "ev_rev": 2}, basis="fy", overrides={"pe": "norm"},
                                        normalized={"pe": 200})}
    assert r["pe"]["basis"] == "norm" and r["pe"]["per_share"] == pytest.approx(40)
    assert r["ev_rev"]["metric"] == 1400
    # NTM without estimates -> n/a with a note, not a crash
    r = C.implied(st, {"ev_ebitda": 10}, basis="ntm")[0]
    assert r["per_share"] is None and r["note"]


def test_blended_skips_excluded_and_negative():
    rows = [{"key": "a", "per_share": 10}, {"key": "b", "per_share": 20}, {"key": "c", "per_share": 60},
            {"key": "d", "per_share": None}, {"key": "e", "per_share": -5}]
    b = C.blended(rows)
    assert b["n"] == 3 and b["median"] == 20 and b["mean"] == pytest.approx(30)
    assert C.blended(rows, {"c"})["median"] == 15


def test_history_ltm_column():
    st = make_st(3, ltm=dict(BASE, Revenue=1500))
    h = C.history(st, None, ltm=True, price=10)
    assert list(h)[-1] == C.LTM and h[C.LTM]["_end"] == "2025-06-30"
    assert h[C.LTM]["revenue"] == 1500 and h[C.LTM]["rev_yoy"] is None
    assert h[C.LTM]["pe"] == pytest.approx(10 * 100 / 90)
    assert C.LTM not in C.history(st, None)
    # no quarter since the 10-K: LTM is the last fiscal year, at today's price
    h2 = C.history(make_st(3), None, ltm=True, price=10)
    assert h2[C.LTM]["_period"] == "FY2022" and h2[C.LTM]["rev_yoy"] == pytest.approx(1200 / 1100 - 1)
    # trends put LTM last
    peers = {"A": C.history(make_st(3, ltm=dict(BASE)), None, ltm=True, price=12),
             "B": C.history(make_st(3, ltm=dict(BASE)), None, ltm=True, price=8)}
    rows = C.trends(h, peers, "pe", years=11)["rows"]
    assert rows[-1]["year"] == C.LTM


def test_comps_set_settings_round_trip():
    assert C.CompsSet.from_body({"peers": ["a"]}).body() == {"peers": ["A"], "transactions": []}
    cs = C.CompsSet.from_body({"peers": ["a"], "implied": {"basis": "avg5", "stat": "p75",
                                                           "overrides": {"pe": "ntm", "bad": "ltm"},
                                                           "normalized": {"ev_ebitda": 250.0}, "excluded": ["pb"]}})
    assert cs.basis == "avg5" and cs.stat == "p75" and cs.overrides == {"pe": "ntm"}
    assert cs.normalized_raw() == {"ev_ebitda": 250e6}
    assert C.CompsSet.from_body(cs.body()) == cs
    junk = C.CompsSet.from_body({"implied": {"basis": "x", "stat": "y"}})
    assert junk.basis == "ltm" and junk.stat == "median"
