import json
from datetime import date

import pandas as pd
import pytest

from valueworkbench import index_data as D
from valueworkbench.analysis import index_pe as X

NI, SH = "NetIncomeLoss", "WeightedAverageNumberOfDilutedSharesOutstanding"
Q = [("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"), ("2025-07-01", "2025-09-30"),
     ("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30"), ("2026-07-01", "2026-09-30")]


def company(ni=100.0, shares=100.0):
    return {NI: {Q[5]: ni / 4, ("2025-10-01", "2026-09-30"): ni}, SH: {Q[5]: shares}}


def holding(cik, shares, value, cusip="x"):
    return {"cik": cik, "shares": shares, "value": value, "cusip": cusip, "isin": "", "name": str(cik)}


def test_ttm_rolls_a_year_forward_by_quarters():
    f = {("2025-01-01", "2025-12-31"): 100, Q[0]: 20, Q[1]: 25, Q[2]: 25, Q[3]: 30, Q[4]: 35, Q[5]: 40}
    assert X.ttm(f, "2025-12-31") == ("2025-12-31", 100)
    assert X.ttm(f, "2026-09-30") == ("2026-09-30", 100 + 105 - 70)
    assert X.ttm(f, "2026-08-31") == ("2026-06-30", 100 + 65 - 45)      # nothing from after the cutoff
    assert X.ttm(f, "2027-06-30") is None                               # too old to call trailing
    del f[Q[1]]
    assert X.ttm(f, "2026-03-31") == ("2026-03-31", 110)


def test_aggregate_with_and_without_losses():
    e = {1: company(100), 2: company(50), 3: company(-100)}
    # the fund owns 10% of each: earnings 10, 5 and -10 on holdings worth 150, 150 and 100
    r = X.aggregate([holding(1, 10, 150), holding(2, 10, 150), holding(3, 10, 100), holding(9, 10, 100)], e, "2026-09-30")
    assert r["pe_all"] == pytest.approx(400 / 5) and r["pe_profit"] == pytest.approx(300 / 15)
    assert r["loss_weight"] == pytest.approx(0.25) and r["coverage"] == pytest.approx(0.8) and r["companies"] == 3


def test_aggregate_repairs_splits_and_drops_typos():
    good = {i: company() for i in range(1, 6)}
    base = [holding(i, 10, 200) for i in good]
    # 6 split 10 for 1 after filing (fund now shows 10x the shares); 7 tagged earnings 1,000x too big
    e = {**good, 6: company(), 7: company(100_000)}
    r = X.aggregate(base + [holding(6, 100, 200), holding(7, 10, 200)], e, "2026-09-30")
    assert r["pe_profit"] == pytest.approx(20) and r["companies"] == 6


def test_index_series_waits_two_months_and_never_looks_ahead():
    days = [d.date().isoformat() for d in pd.bdate_range("2026-01-01", "2026-12-31")]
    prices = {d: 200.0 if d > "2026-10-01" else 100.0 for d in days}
    snaps = [{"quarter": "2026-06-30", "priced": "2026-06-30", "pe_all": -5, "pe_profit": 10},
             {"quarter": "2026-09-30", "priced": "2026-09-30", "pe_all": 500, "pe_profit": 8}]
    when = [date(2026, 7, 31), date(2026, 8, 31), date(2026, 10, 30), date(2026, 11, 30)]
    s = X.index_series(snaps, prices, when, "pe_profit")
    assert list(s.values()) == [None, 10, 20, 16]           # price doubled in October; Q3 earnings known in November
    assert set(X.index_series(snaps, prices, when, "pe_all").values()) == {None}      # negative or enormous: no ratio


def facts(rows):
    df = pd.DataFrame(rows, columns=["tag", "start", "end", "val", "filed"])
    for c in ("start", "end", "filed"):
        df[c] = pd.to_datetime(df[c])
    return df.assign(taxonomy="us-gaap", unit=["shares" if t == SH else "USD" for t in df["tag"]])


def test_company_eps_is_as_known_then_split_adjusted():
    f = facts([(NI, "2024-01-01", "2024-12-31", 400, "2025-02-20"), (SH, "2024-01-01", "2024-12-31", 100, "2025-02-20"),
               (NI, "2025-01-01", "2025-12-31", 600, "2026-02-20"), (SH, "2025-01-01", "2025-12-31", 200, "2026-02-20"),
               (NI, "2024-01-01", "2024-12-31", 1, "2026-02-20")])           # a later restatement must not rewrite 2025
    eps = X.company_eps(f, {"2025-06-10": 2.0})
    assert [(r["known"], r["eps"]) for r in eps] == [("2025-02-20", 2.0), ("2026-02-20", 3.0)]
    prices = {"2025-01-31": 30.0, "2025-02-28": 30.0, "2026-02-27": 30.0}
    pe, why = X.stock_series(eps, prices, [date(2025, 1, 31), date(2025, 2, 28), date(2026, 2, 28)])
    assert list(pe.values()) == [None, 15.0, 10.0] and why == {"2025-01-31": "no earnings filed"}


def test_company_eps_fixes_share_counts_filed_in_thousands():
    rows = []
    for y, sh in ((2021, 1e6), (2022, 1e3), (2023, 1e6)):
        rows += [(NI, f"{y}-01-01", f"{y}-12-31", 2e6, f"{y + 1}-02-20"), (SH, f"{y}-01-01", f"{y}-12-31", sh, f"{y + 1}-02-20")]
    assert [r["eps"] for r in X.company_eps(facts(rows))] == [2.0, 2.0, 2.0]


def test_losses_show_no_ratio():
    pe, why = X.stock_series([{"known": "2026-02-01", "end": "2025-12-31", "eps": -1.0}], {"2026-02-27": 10.0}, [date(2026, 2, 28)])
    assert pe == {"2026-02-28": None} and why == {"2026-02-28": "loss"}
    assert X.relative(pe, {"2026-02-28": 20.0}) == {"2026-02-28": None}


def test_shipped_history_matches_shiller(monkeypatch):
    """The method's proof: the S&P 500 P/E built from fund holdings and SEC filings vs Shiller's published one."""
    sp, r2k = D.snapshots("sp"), D.snapshots("r2k")
    shiller = {"2021-12-31": 4674.77 / 197.87, "2023-06-30": 4345.37 / 181.01, "2024-12-31": 6010.91 / 210.17,
               "2025-12-31": 6853.03 / 235.81}
    got = {s["quarter"]: s["pe_all"] for s in sp}
    for q, pe in shiller.items():
        assert got[q] == pytest.approx(pe, rel=0.05)
    assert r2k[0]["quarter"] == "2016-09-30" and len(r2k) >= 41
    assert all(8 < s["pe_profit"] < 25 and s["coverage"] > 0.9 for s in r2k)
    assert all(0.7 < b["pe_profit"] / a["pe_profit"] < 1.4 for a, b in zip(r2k, r2k[1:]))


NPORT = """<edgarSubmission xmlns="http://www.sec.gov/edgar/nport"><formData><genInfo><repPdDate>2026-12-31</repPdDate></genInfo>
<invstOrSecs>{}</invstOrSecs></formData></edgarSubmission>"""
ROW = """<invstOrSec><name>{n}</name><title>{n}</title><cusip>N/A</cusip><identifiers><isin value="{i}"/></identifiers>
<balance>10</balance><units>NS</units><valUSD>{v}</valUSD><assetCat>EC</assetCat></invstOrSec>"""


class FakeSec:
    """One new fund filing and the company figures behind it."""
    def __init__(self, value=150):
        self.calls, self.value = [], value

    def ticker_map(self):
        return {"AAA": {"cik": "0000000001", "name": "Alpha Corp"}, "BBB": {"cik": "0000000002", "name": "Beta plc"}}

    def _get(self, url):
        self.calls.append(url)
        if "browse-edgar" in url:
            return (b"<filing-date>2027-02-25</filing-date>\n<filing-href>https://www.sec.gov/f/9-index.htm</filing-href>"
                    b"<filing-date>2026-11-27</filing-date>\n<filing-href>https://www.sec.gov/f/8-index.htm</filing-href>")
        if url.endswith("-index.htm"):
            d = "2026-12-31" if "9-index" in url else "2026-09-30"
            return f'<div class="infoHead">Period of Report</div>\n <div class="info">{d}</div>'.encode()
        if url.endswith("primary_doc.xml"):
            return NPORT.format(ROW.format(n="Alpha Corp.", i="US1", v=self.value) + ROW.format(n="Beta PLC", i="IE2", v=self.value)).encode()
        if "CY2026.json" in url and (NI + "/" in url or SH in url):
            return json.dumps({"data": [{"cik": c, "start": "2026-01-01", "end": "2026-12-31", "val": 100} for c in (1, 2)]}).encode()
        if NI + "/" in url or SH in url:
            return json.dumps({"data": []}).encode()
        raise RuntimeError(f"SEC has no data at {url}")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.delenv("VALUEWORKBENCH_OFFLINE", raising=False)


def test_new_quarter_is_added_without_anyone_asking(home, monkeypatch):
    monkeypatch.setattr(D, "frames", lambda get, q, progress=None: {1: {NI: {("2026-01-01", "2026-12-31"): 100.0}, SH: {("2026-01-01", "2026-12-31"): 100.0}},
                                                                   2: {NI: {("2026-01-01", "2026-12-31"): 100.0}, SH: {("2026-01-01", "2026-12-31"): 100.0}}})
    sec = FakeSec()
    assert D.update_from_sec(sec, today=date(2027, 3, 1)) == []
    new = D.snapshots("r2k")[-1]
    assert new["quarter"] == "2026-12-31" and new["pe_profit"] == pytest.approx(15) and new["companies"] == 2
    n = len(sec.calls)
    assert D.update_from_sec(sec, today=date(2027, 3, 1)) == [] and len(sec.calls) == n       # not asked again for days


def test_implausible_quarter_is_left_out_and_said(home, monkeypatch):
    f = {("2026-01-01", "2026-12-31"): 100.0}
    monkeypatch.setattr(D, "frames", lambda *a, **k: {1: {NI: f, SH: f}, 2: {NI: f, SH: f}})
    out = D.update_from_sec(FakeSec(value=900), today=date(2027, 3, 1))          # a 90x P/E against 15x last quarter
    assert len(out) == 2 and "sanity" in out[0]
    assert D.snapshots("r2k")[-1]["quarter"] == "2026-09-30"


def test_sec_down_keeps_the_history(home):
    class Down(FakeSec):
        def _get(self, url):
            raise RuntimeError("503")
    assert len(D.update_from_sec(Down())) == 2 and len(D.snapshots("r2k")) >= 41


def test_foreign_companies_are_matched_by_isin_not_na_cusip():
    _, held = D.parse_nport(NPORT.format(ROW.format(n="Gamma plc", i="IE3", v=5)).encode())
    assert held[0]["isin"] == "IE3"
    e = {7: company(), 8: company()}
    D.assign_ciks(held, {"IE3": [8], "N/A": [7]}, X.NameIndex([]), e, "2026-09-30")
    assert held[0]["cik"] == 8


def test_stale_shiller_falls_back_to_sec_figures():
    days = {d.date().isoformat(): 100.0 for d in pd.bdate_range("2025-01-01", "2026-12-31")}
    sh = [{"date": "2025-03-01", "price": 1000.0, "eps": 50.0}]
    snap = [{"quarter": "2026-09-30", "priced": "2026-09-30", "pe_all": 25.0, "pe_profit": 24.0}]
    r = D.index_history({"shiller": sh, "SPY": days, "IWM": days, "sp": snap, "r2k": snap}, [date(2026, 11, 30), date(2026, 12, 31)])
    assert list(r["sp"].values()) == [25.0, 25.0] and "SEC" in r["sp_source"]


def test_page_shows_ratio(home, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    from PySide6.QtWidgets import QApplication

    from valueworkbench.market import MarketData
    from valueworkbench.ui.market_pe_page import MarketPePage
    app = QApplication.instance() or QApplication([])
    days = {d.date().isoformat(): 50.0 for d in pd.bdate_range("2016-12-01", "2026-09-30")}
    rows = []
    for y in range(2015, 2026):
        rows += [(NI, f"{y}-01-01", f"{y}-12-31", 200, f"{y + 1}-02-20"), (SH, f"{y}-01-01", f"{y}-12-31", 100, f"{y + 1}-02-20")]
    months = pd.date_range("2016-01-01", "2026-12-01", freq="MS")
    page = MarketPePage()
    page.src = {"shiller": [{"date": m.date().isoformat(), "price": 1000.0, "eps": 50.0} for m in months], "SPY": days, "IWM": days,
                "sp": D.snapshots("sp"), "r2k": D.snapshots("r2k"), "problems": []}
    page.loaded_at = 9e12
    page.show()
    page.set_company("0000000001", "TEST", facts(rows), None)
    assert "Loading" in page.headline.text()
    page.set_market(MarketData("TEST", "", raw_daily=days))
    assert page.table.item(0, 0).text() == "25.0x" and page.table.item(3, 0).text() == "1.25x"
    page.set_company("0000000001", "TEST", facts(rows), None)          # an override reloads the same company
    assert page.table.item(0, 0).text() == "25.0x"
    page.close()
    app.processEvents()
