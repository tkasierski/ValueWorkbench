import math
from datetime import date

import pytest

from valueworkbench import market
from valueworkbench.ui.watchlist import status
from valueworkbench.workspace import load_company


def test_ntm_blend():
    w = market.ntm_weight("2027-06-30", today=date(2026, 12, 31))
    assert w == pytest.approx(181 / 365)
    assert market.ntm(100, 120, w) == pytest.approx(w * 100 + (1 - w) * 120)
    assert market.ntm_weight("2026-01-01", today=date(2026, 12, 31)) == 0.0
    assert market.ntm(None, 120, w) is None


def test_risk_stats_known_series():
    months = [f"20{21 + i // 12}-{i % 12 + 1:02d}-01" for i in range(60)]
    bench = {m: (0.02 if i % 2 else -0.01) for i, m in enumerate(months)}
    stock = {m: 2 * r for m, r in bench.items()}           # beta exactly 2
    s = market.risk_stats(stock, bench)
    assert s["n"] == 60
    assert s["beta"] == pytest.approx(2.0)
    assert s["correlation"] == pytest.approx(1.0)
    g = (1.04 * 0.98) ** 30
    assert s["cagr"] == pytest.approx(g ** (12 / 60) - 1)
    assert s["downside_dev"] == pytest.approx(math.sqrt(30 * 0.02 ** 2 / 60) * math.sqrt(12))
    assert s["max_drawdown"] == pytest.approx(-0.02)
    small = {m: (0.03 if i % 2 else -0.02) for i, m in enumerate(months)}
    s2 = market.risk_stats(stock, bench, 12, small)
    assert s2["beta"] == pytest.approx(2.0) and s2["correlation2"] == pytest.approx(1.0)
    assert s2["beta2"] == pytest.approx(2 * 0.015 / 0.025)
    assert market.risk_stats({}, {}) == {"n": 0}
    short = market.risk_stats(dict(list(stock.items())[:11]), bench)
    assert short["cagr"] is None and short["total"] is not None   # under a year: not annualized


def test_returns_and_periods():
    closes = {f"2026-{m:02d}-{d:02d}": 100 + m + d / 100 for m in range(1, 13) for d in range(1, 29)}
    assert market.period_start("YTD", date(2026, 12, 18)) == date(2025, 12, 31)
    assert market.period_start("3M", date(2026, 12, 18)) == date(2026, 9, 18)
    assert market.period_start("10Y", date(2026, 12, 18)) == date(2016, 12, 18)
    m = market.returns(closes, "M", None)
    assert len(m) == 11
    first = list(m.values())[0]
    assert first == pytest.approx((102.28 / 101.28) - 1)
    d = market.returns(closes, "D", date(2026, 12, 20))
    assert min(d) > "2026-12-20" and len(d) == 8
    assert market.auto_freq("1M") == "D" and market.auto_freq("1Y") == "W" and market.auto_freq("10Y") == "M"


def test_short_description():
    text = ("Rollins, Inc., through its subsidiaries, provides pest control services in the U.S. and abroad. "
            "It serves homes and businesses. The company was founded in 1948 and is based in Atlanta, Georgia.")
    assert market.sentences(text)[0].endswith("abroad.")
    assert market.shorten(text) == ("Rollins, Inc., through its subsidiaries, provides pest control services in the "
                                    "U.S. and abroad. It serves homes and businesses.")


def test_domain():
    assert market.domain_of("https://www.rollins.com") == "rollins.com"
    assert market.domain_of("apple.com/") == "apple.com"
    assert market.domain_of("") == ""


def test_targets_status():
    s = status(90, 100, 150)
    assert s["at_buy"] and s["to_buy"] == pytest.approx(100 / 90 - 1)
    assert s["upside"] == pytest.approx(150 / 90 - 1)
    assert not status(120, 100, None)["at_buy"]
    assert status(None, 100, 150)["to_buy"] is None


def test_multiples_rol(tmp_path, monkeypatch, rol_payload):
    from tests.test_workspace_ui import FakeClient
    from valueworkbench.config import Settings
    from valueworkbench.store import Store

    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    st = load_company("ROL", Settings(sec_user_agent="T t@example.com"), Store(tmp_path / "w.db"),
                      client=FakeClient(rol_payload), filings_fetcher=False).statements
    ltm = "LTM Sep-2026"
    v = lambda k: st.value(k, ltm)
    md = market.MarketData(ticker="ROL", fetched_at="2026-12-18T00:00+00:00", price=50.0,
                           current_fy=market.Estimate(revenue=4.0e9, eps=1.10),
                           next_fy=market.Estimate(revenue=4.4e9, eps=1.25), current_fy_end="2026-12-31")
    m = market.multiples(st, 50.0, md, today=date(2026, 12, 18))
    rows = {r[0]: (r[0], r[1], r[3], r[4]) for r in m["rows"]}
    mcap = 50.0 * v("DilutedShares")
    ev = mcap + (v("TotalDebt") or 0) - (v("Cash") or 0) - (v("STInvestments") or 0)
    assert m["ltm_label"] == ltm
    assert m["market_cap"] == pytest.approx(mcap) and m["ev"] == pytest.approx(ev)
    assert rows["P/E"][1] == pytest.approx(mcap / v("NetIncome"))
    assert rows["EV / EBIT"][1] == pytest.approx(ev / v("EBIT"))
    w = 13 / 365
    assert rows["P/E"][2] == pytest.approx(50.0 / (w * 1.10 + (1 - w) * 1.25))
    assert rows["EV / Sales"][2] == pytest.approx(ev / (w * 4.0e9 + (1 - w) * 4.4e9))
    # no price: nothing market-based, no crash
    assert market.multiples(st, None)["rows"][0][1] is None


def test_negative_denominator_is_nm():
    assert math.isnan(market._ratio(10, -5))
    assert market._ratio(10, 0) is None


def test_market_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    md = market.MarketData(ticker="X", fetched_at="2026-12-18T00:00+00:00", price=1.0,
                           current_fy=market.Estimate(1, 2, 3), daily={"2026-01-02": 1.0})
    (market._cache_dir() / "X.json").write_text(__import__("json").dumps(md.to_dict()))
    back = market.cached("X")
    assert back.price == 1.0 and back.current_fy.eps == 2
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    assert market.load("X") is None


def test_five_year_average_multiples(tmp_path, monkeypatch, rol_payload):
    from tests.test_workspace_ui import FakeClient
    from valueworkbench.config import Settings
    from valueworkbench.store import Store

    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    st = load_company("ROL", Settings(sec_user_agent="T t@example.com"), Store(tmp_path / "w.db"),
                      client=FakeClient(rol_payload), filings_fetcher=False).statements
    fys = [p for p in st.periods if p.kind == "FY"][-5:]
    raw = {p.end.date().isoformat(): 40.0 + i for i, p in enumerate(fys)}
    md = market.MarketData(ticker="ROL", fetched_at="x", price=50.0, raw_daily=raw)
    m = market.multiples(st, 50.0, md)
    rows = {r[0]: r for r in m["rows"]}
    pes = [(40.0 + i) * st.value("DilutedShares", p.label) / st.value("NetIncome", p.label) for i, p in enumerate(fys)]
    assert m["avg_years"] == 5
    assert rows["P/E"][2] == pytest.approx(sum(pes) / 5)


def test_price_at_split_basis():
    md = market.MarketData(ticker="X", fetched_at="x", raw_daily={"2020-12-31": 50.0}, splits={"2022-06-01": 4.0})
    # shares reported pre-split (100 vs 400 today): price must be the as-traded 200
    assert market.price_at(md, date(2020, 12, 31), 100, 400) == pytest.approx(200.0)
    # shares already restated for the split: keep the split-adjusted 50
    assert market.price_at(md, date(2020, 12, 31), 400, 410) == pytest.approx(50.0)
    assert market.price_at(md, date(2019, 1, 1)) is None
