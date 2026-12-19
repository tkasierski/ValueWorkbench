from types import SimpleNamespace

import pandas as pd
import pytest

from valueworkbench.analysis import accruals as A
from valueworkbench.analysis import management as G
from test_scores_ratios_comps import make_st


def _bs(assets, cash, liab, debt):
    return {"Assets": assets, "Cash": cash, "Liabilities": liab, "TotalDebt": debt, "LTDebt": debt}


def test_annual_both_methods():
    st = make_st({"FY2020": _bs(1000, 100, 500, 200),                       # NOA = 900 - 300 = 600
                  "FY2021": dict(_bs(1200, 100, 560, 260), NetIncome=100, CFO=80, CFI=-40)})  # NOA = 800
    rows = A.annual(st)
    r = rows[-1]
    assert r["noa_begin"] == 600 and r["noa_end"] == 800
    assert r["bs"] == pytest.approx(200 / 700)
    assert r["cf"] == pytest.approx((100 - 80 + 40) / 700)
    assert rows[0]["bs"] is None                                             # no beginning balance


def test_noa_fallbacks():
    v, notes = A.noa({"Assets": 1000, "CashAndST": 150, "Cash": 50, "Equity": 300, "LTDebt": 100})
    assert v == (1000 - 150) - (700 - 100) and "liabilities = assets - equity" in notes


def test_summary_trend():
    rows = [{"bs": x} for x in (0.01, 0.02, 0.04, 0.06, 0.09)]
    s = A.summary(rows, "bs")
    assert s["trend"] == "rising" and s["avg"][3] == pytest.approx(0.19 / 3)
    assert A.summary([{"bs": 0.05}] * 5, "bs")["trend"] == "flat"
    assert A.summary([{"bs": 0.05}], "bs")["trend"] == ""


def _fact(tag, end, val, start=None, form="10-Q", filed="2024-12-01"):
    end = pd.Timestamp(end)
    start = pd.Timestamp(start) if start else None
    return {"taxonomy": "us-gaap", "tag": tag, "unit": "USD", "start": start, "end": end,
            "days": (end - start).days if start is not None else None, "val": float(val), "form": form,
            "fy": 2024, "fp": "", "filed": pd.Timestamp(filed), "accn": "a", "frame": None}


def test_quarterly_decumulates_ytd():
    rows = []
    ends = ["2023-12-31", "2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31"]
    for i, e in enumerate(ends):
        rows += [_fact("Assets", e, 1000 + 100 * i), _fact("CashAndCashEquivalentsAtCarryingValue", e, 100),
                 _fact("Liabilities", e, 400), _fact("LongTermDebtNoncurrent", e, 200)]
    s = "2024-01-01"
    # net income filed quarterly; CFO / CFI only year-to-date (and the full year in the 10-K)
    rows += [_fact("NetIncomeLoss", e, 50, start=st) for st, e in
             (("2024-01-01", "2024-03-31"), ("2024-04-01", "2024-06-30"), ("2024-07-01", "2024-09-30"))]
    rows += [_fact("NetIncomeLoss", "2024-12-31", 220, start=s, form="10-K")]
    for e, cfo, cfi in (("2024-03-31", 30, -10), ("2024-06-30", 70, -30), ("2024-09-30", 120, -40)):
        rows += [_fact("NetCashProvidedByUsedInOperatingActivities", e, cfo, start=s),
                 _fact("NetCashProvidedByUsedInInvestingActivities", e, cfi, start=s)]
    rows += [_fact("NetCashProvidedByUsedInOperatingActivities", "2024-12-31", 200, start=s, form="10-K"),
             _fact("NetCashProvidedByUsedInInvestingActivities", "2024-12-31", -60, start=s, form="10-K")]
    q = A.quarterly(pd.DataFrame(rows))
    assert [r["label"] for r in q["rows"]] == ["Q Mar-2024", "Q Jun-2024", "Q Sep-2024", "Q Dec-2024"]
    q2, q4 = q["rows"][1], q["rows"][3]
    assert (q2["cfo"], q2["cfi"], q2["how"]["CFO"]) == (40, -20, "YTD")       # H1 - Q1
    assert (q4["ni"], q4["cfo"], q4["cfi"]) == (70, 80, -20)                  # FY - 9 months
    n0, n1 = (1300 - 100) - (400 - 200), (1400 - 100) - (400 - 200)          # NOA at Sep and Dec
    assert q4["bs"] == pytest.approx((n1 - n0) / ((n0 + n1) / 2))
    assert q4["cf"] == pytest.approx((70 - 80 + 20) / ((n0 + n1) / 2))
    assert A.quarterly(None)["rows"] == []


def _md(prices: dict, splits=None):
    return SimpleNamespace(raw_daily=prices, splits=splits or {})


def _year(y, lo, hi):
    days = pd.bdate_range(f"{y}-01-02", f"{y}-12-31")
    return {d.date().isoformat(): lo + (hi - lo) * i / (len(days) - 1) for i, d in enumerate(days)}


def test_buyback_count_that_cannot_be_the_shares_bought():
    """ZTS: the tagged count implies $175-$3,000 a share in years trading at $50-250. Treat it as unreliable,
    estimate at the average price, and don't print a 'position' of 8,808%."""
    data = {f"FY{y}": {"Buybacks": 300e6, "SharesRepurchased": 1.7e6, "SharesOutstanding": 500e6}
            for y in (2020, 2021, 2022)}
    st = make_st(data)
    md = _md({**_year(2021, 50, 60), **_year(2022, 50, 60)})                  # FY2020 not covered
    bq = G.buyback_quality(st, md)
    assert [b["count_ok"] for b in bq] == [False, False, False]
    assert bq[0]["shares"] is None and bq[0]["position"] is None              # no prices to estimate from
    assert bq[1]["paid"] is None and bq[1]["shares"] == pytest.approx(300e6 / 55, rel=0.01)
    assert "not the shares bought" in bq[1]["flag"]
    d = G.dilution(st, bq)
    assert d[1]["repurchased"] == pytest.approx(300e6 / 55, rel=0.01)


def test_buyback_ok_and_split_basis():
    st = make_st({"FY2020": {"Buybacks": 110e6, "SharesRepurchased": 2e6}})   # $55 a share
    b = G.buyback_quality(st, _md(_year(2020, 50, 60)))[0]
    assert b["count_ok"] and b["position"] == pytest.approx(0.5, abs=0.01) and b["basis"] == "as traded"
    # Yahoo's closes are split-adjusted: a pre-split count matches the as-traded (x2) prices
    st = make_st({"FY2020": {"Buybacks": 220e6, "SharesRepurchased": 2e6}})   # $110 a share, pre-split
    b = G.buyback_quality(st, _md(_year(2020, 50, 60), {"2021-06-01": 2.0}))[0]
    assert b["count_ok"] and b["low"] == pytest.approx(100) and b["position"] == pytest.approx(0.5, abs=0.01)


def test_management_page_accruals_tab():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from valueworkbench.ui.management_page import ManagementPage
    pg = ManagementPage()
    st = make_st({"FY2020": _bs(1000, 100, 500, 200),
                  "FY2021": dict(_bs(1200, 100, 560, 260), NetIncome=100, CFO=80, CFI=-40)})
    pg.set_data(st, {}, facts=None)
    assert pg.acc_table.columnCount() == 2 and "Balance-sheet method" in pg.acc_sum.text()
    pg.acc_mode.setCurrentIndex(1)                      # quarterly with no facts: says so, no crash
    assert "raw SEC facts" in pg.acc_note.text()
    pg.grade_flow.resize(1000, 400)
    app.processEvents()
