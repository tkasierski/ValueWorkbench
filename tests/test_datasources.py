"""DATA mode: the five source clients against recorded replies, pins/links, cache, keys, and the window.

No network: every client gets a fake session that answers from tests/fixtures/datasources.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures" / "datasources"
KEY = "SECRETKEY1234567890abcdef"


class Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self.text = text if text is not None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def _fx(name):
    p = FIX / name
    return Resp(200, None, p.read_text()) if p.suffix == ".csv" else Resp(200, json.loads(p.read_text()))


class FakeSession:
    """Routes by URL and parameters to a fixture; remembers every call."""

    def __init__(self, fail=None):
        self.headers = {}
        self.calls = []
        self.fail = fail

    def request(self, method, url, params=None, json=None, timeout=None):
        params = dict(params or {})
        self.calls.append((method, url, params, json))
        if self.fail:
            raise self.fail
        if "stlouisfed.org/fred/series/search" in url:
            return _fx("fred_search.json") if params.get("api_key") == KEY else _fx_status(400, "fred_error_badkey.json")
        if url.endswith("/fred/series"):
            return _fx("fred_series_RSAFS.json")
        if url.endswith("/fred/series/observations"):
            return _fx("fred_obs_RSAFS.json")
        if "fredgraph.csv" in url:
            return _fx("fred_graph_UNRATE.csv")
        if "api.bls.gov" in url:
            return _fx("bls_CUUR0000SA0.json") if json["seriesid"] == ["CUUR0000SA0"] else _fx("bls_bad.json")
        if "apps.bea.gov" in url:
            if params.get("method") == "GetParameterValues":
                return _fx("bea_tables.json")
            return _fx("bea_T10105_Q.json") if params.get("Frequency") == "Q" else _fx("bea_error.json")
        if "api.census.gov" in url:
            if url.endswith("marts/variables/category_code.json"):
                return _fx("census_marts_categories.json")
            if url.endswith("m3/variables/category_code.json"):
                return _fx("census_m3_categories.json")
            return _fx("census_marts_44X72.json")
        if "api.eia.gov/v2/seriesid/" in url:
            return _fx("eia_PET.RWTC.D.json")
        if url == "https://api.eia.gov/v2/":
            return _fx("eia_routes.json")
        return Resp(404, {"message": "not found"})


def _fx_status(status, name):
    r = _fx(name)
    r.status_code = status
    return r


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.delenv("VALUEWORKBENCH_OFFLINE", raising=False)      # the fake session is the network
    for s in ("FRED", "BLS", "BEA", "CENSUS", "EIA"):
        monkeypatch.delenv(f"VWB_{s}_KEY", raising=False)
    return tmp_path


KEYS = {"fred": KEY, "bea": KEY, "eia": KEY, "census": KEY, "bls": KEY}


# ----- clients -----
def test_fred_search_and_fetch(home):
    from valueworkbench import datasources as DS
    sess = FakeSession()
    c = DS.client("fred", KEYS, sess)
    hits = c.search("retail sales")
    assert [h.id for h in hits] == ["RSAFS", "RRSFS"]
    assert hits[0].units == "Millions of Dollars (SA)" and hits[0].frequency == "Monthly"
    s = c.fetch("rsafs")
    assert s.id == "RSAFS" and s.title.startswith("Advance Retail Sales")
    assert all(d != "2016-05-01" for d, _ in s.observations)          # "." is missing, skipped
    assert s.observations[0][0] == "2016-01-01" and s.latest[0] == "2026-11-01"
    assert sess.calls[0][2]["api_key"] == KEY and sess.calls[0][2]["file_type"] == "json"


def test_fred_without_key(home):
    from valueworkbench import datasources as DS
    c = DS.client("fred", {}, FakeSession())
    with pytest.raises(DS.NeedKey) as e:
        c.search("cpi")
    assert "add a free FRED API key in Settings" in str(e.value) and "http" not in str(e.value)
    s = c.fetch("UNRATE")                                    # known IDs still come from the public CSV
    assert s.observations == [("2026-08-01", 4.3), ("2026-09-01", 4.4), ("2026-11-01", 4.5)]


def test_fred_bad_key_message_hides_key(home):
    from valueworkbench import datasources as DS
    c = DS.client("fred", {"fred": "WRONGKEY99"}, FakeSession())
    with pytest.raises(DS.SourceError) as e:
        c.search("cpi")
    assert "WRONGKEY99" not in str(e.value) and "HTTP 400" in str(e.value)


def test_network_error_never_shows_url_or_key(home):
    from valueworkbench import datasources as DS
    boom = ConnectionError(f"HTTPSConnectionPool: /fred/series/search?api_key={KEY}")
    c = DS.client("fred", KEYS, FakeSession(fail=boom))
    with pytest.raises(DS.SourceError) as e:
        c.search("cpi")
    assert KEY not in str(e.value) and "api_key" not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_bls(home):
    from valueworkbench import datasources as DS
    sess = FakeSession()
    c = DS.client("bls", KEYS, sess)
    assert any(h.id == "CUUR0000SA0" for h in c.search("cpi all items"))
    assert c.search("CES0500000099")[0].id == "CES0500000099"           # any ID typed in is offered
    assert len(c.search("")) > 15                                         # empty query lists the popular ones
    s = c.fetch("CUUR0000SA0")
    assert s.title.startswith("All items in U.S. city average")
    assert s.frequency == "Monthly" and s.latest[0] == "2026-11-01"
    assert not any(v == 999 for _, v in s.observations)                  # M13 annual average skipped
    body = sess.calls[-1][3]
    assert body["registrationkey"] == KEY and body["catalog"] is True
    assert int(body["endyear"]) - int(body["startyear"]) == 19
    with pytest.raises(DS.SourceError) as e:
        c.fetch("ZZBOGUS1")
    assert "does not exist" in str(e.value)


def test_bls_without_key_is_ok(home):
    from valueworkbench import datasources as DS
    sess = FakeSession()
    s = DS.client("bls", {}, sess).fetch("CUUR0000SA0")
    body = sess.calls[-1][3]
    assert "registrationkey" not in body and int(body["endyear"]) - int(body["startyear"]) == 9
    assert s.observations


def test_bea(home):
    from valueworkbench import datasources as DS
    c = DS.client("bea", KEYS, FakeSession())
    hits = c.search("gross domestic product")
    assert [h.id for h in hits] == ["NIPA:T10101", "NIPA:T10105"] and hits[0].kind == "table"
    freq, lines = c.lines("NIPA:T10105")
    assert freq == "Q" and lines == [("1", "Gross domestic product"), ("2", "Personal consumption expenditures")]
    s = c.fetch("NIPA:T10105:1:Q")
    assert s.observations[0][0] == "2023-01-01" and s.latest[0] == "2026-07-01"
    assert s.units == "Millions of current dollars"
    assert s.observations[0][1] > 1e7                                    # "27,324,000" -> number
    with pytest.raises(DS.SourceError) as e:
        c.fetch("NIPA:T10105:1:A")
    assert "UserID" in str(e.value)
    with pytest.raises(DS.NeedKey):
        DS.client("bea", {}, FakeSession()).search("gdp")


def test_census(home):
    from valueworkbench import datasources as DS
    c = DS.client("census", {}, FakeSession())
    hits = c.search("nonstore")
    assert "marts:454:SM:SA" in [h.id for h in hits]
    assert any(h.id == "m3:NXA:NO:SA" for h in c.search("capital goods"))
    c = DS.client("census", {"census": "test-key"}, FakeSession())     # downloading needs a key
    s = c.fetch("marts:44X72:SM:SA")
    assert s.title.startswith("Advance retail sales") and s.units == "Millions of dollars"
    assert all(v > 1000 for _, v in s.observations)                    # sampling-error rows dropped
    assert s.observations[0][0] == "2011-01-01" and s.latest[0] == "2026-11-01"
    with pytest.raises(DS.SourceError):
        c.fetch("bad id")


def test_eia(home):
    from valueworkbench import datasources as DS
    c = DS.client("eia", KEYS, FakeSession())
    hits = c.search("wti")
    assert hits[0].id == "PET.RWTC.D"
    assert any(h.kind == "route" for h in c.search("petroleum"))
    s = c.fetch("PET.RWTC.D")
    assert s.units == "$/BBL" and s.frequency == "Daily" and s.latest[0] == "2026-12-30"
    with pytest.raises(DS.NeedKey) as e:
        DS.client("eia", {}, FakeSession()).fetch("PET.RWTC.D")
    assert "Settings" in str(e.value) and "http" not in str(e.value)


def test_search_all_collects_key_messages(home):
    from valueworkbench import datasources as DS
    hits, errors = DS.search("retail", keys={}, session=FakeSession())
    assert any(h.source == "census" for h in hits)
    assert any(e.startswith("FRED: add a free") for e in errors) and any(e.startswith("BEA:") for e in errors)


def test_offline_flag_blocks_network(home, monkeypatch):
    from valueworkbench import datasources as DS
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    sess = FakeSession()
    with pytest.raises(DS.Offline):
        DS.client("fred", KEYS, sess).fetch("RSAFS")
    assert not sess.calls


# ----- cache, pins, links, arithmetic -----
def test_fetch_caches_and_falls_back(home):
    from valueworkbench import datasources as DS
    sess = FakeSession()
    s = DS.fetch("eia", "PET.RWTC.D", KEYS, session=sess)
    n = len(sess.calls)
    assert DS.fetch("eia", "PET.RWTC.D", KEYS, session=sess).latest == s.latest and len(sess.calls) == n
    assert (home / "cache" / "series" / "eia").is_dir()
    again = DS.fetch("eia", "PET.RWTC.D", KEYS, refresh=True, session=FakeSession(fail=OSError("down")))
    assert again.latest == s.latest                                       # last good copy
    with pytest.raises(DS.SourceError):
        DS.fetch("eia", "PET.WCRSTUS1.W", KEYS, session=FakeSession(fail=OSError("down")))


def test_pins_and_links():
    from valueworkbench import datasources as DS
    h = DS.Hit("fred", "RSAFS", "Retail sales", "$mm", "Monthly")
    b = DS.add_pin(None, h, "0000084839")
    b = DS.add_pin(b, h)                                                    # no duplicate
    assert len(b["pinned"]) == 1 and b["pinned"][0]["links"]["ciks"] == ["0000084839"]
    b = DS.add_pin(b, DS.Hit("bls", "CUUR0000SA0", "CPI"))
    b = DS.link(b, "bls", "CUUR0000SA0", "0000084839", "Pricing power vs CPI")
    b = DS.link(b, "bls", "CUUR0000SA0", "0000084839", "Pricing power vs CPI")
    p = b["pinned"][1]
    assert p["links"] == {"ciks": ["0000084839"], "factors": [{"cik": "0000084839", "factor": "Pricing power vs CPI"}]}
    assert [x["id"] for x in DS.linked_to(b, "0000084839")] == ["RSAFS", "CUUR0000SA0"]
    b = DS.unlink(b, "bls", "CUUR0000SA0", "0000084839")
    assert [x["id"] for x in DS.linked_to(b, "0000084839")] == ["RSAFS"]
    b = DS.remove_pin(b, "fred", "RSAFS")
    assert [x["id"] for x in b["pinned"]] == ["CUUR0000SA0"]
    json.dumps(b)                                                            # plain JSON


def test_factor_titles_critical_first():
    from valueworkbench import datasources as DS
    body = {"factors": [{"text": "Low", "E": 1, "P": 1, "I": 1, "C": 1}, {"text": "High", "E": 5, "P": 5, "I": 5, "C": 5},
                        {"text": "Pinned", "pinned": True}, {"text": "  "}]}
    assert DS.factor_titles(body) == ["Pinned", "High", "Low"]


def test_yoy_monthly_and_daily():
    from valueworkbench import datasources as DS
    m = [("2025-01-01", 100.0), ("2025-02-01", 100.0), ("2026-01-01", 110.0), ("2026-02-01", 95.0)]
    assert DS.yoy(m) == [("2026-01-01", pytest.approx(0.10)), ("2026-02-01", pytest.approx(-0.05))]
    d = [("2025-01-03", 50.0), ("2026-01-05", 55.0)]                     # weekday shifts: nearest earlier within 10 days
    assert DS.yoy(d) == [("2026-01-05", pytest.approx(0.10))]
    assert DS.since(m, 1)[0][0] == "2025-02-01"


def test_period_dates():
    from valueworkbench.datasources.base import period_date
    assert period_date("2024Q3") == "2024-07-01" == period_date("2024-Q3")
    assert period_date("2024M03") == "2024-03-01" == period_date("2024-03")
    assert period_date("2024") == "2024-01-01" and period_date("2024-03-15") == "2024-03-15"
    assert period_date("junk") is None


def test_keys_file_not_in_settings(home, monkeypatch):
    from valueworkbench.config import Settings, load_data_keys, save_data_keys
    save_data_keys({"fred": "  abc  ", "bls": "", "nope": "x"})
    assert load_data_keys() == {"fred": "abc"}
    assert "abc" not in Settings.path().read_text() if Settings.path().exists() else True
    monkeypatch.setenv("VWB_EIA_KEY", "fromenv")
    assert load_data_keys()["eia"] == "fromenv"


# ----- window -----
@pytest.fixture
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from valueworkbench.ui import theme
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


def test_data_window(home, qapp):
    from valueworkbench import datasources as DS
    from valueworkbench.config import save_data_keys
    from valueworkbench.store import Store
    from valueworkbench.ui.data_window import DataWindow
    save_data_keys(KEYS)
    store = Store(home / "w.db")
    cik = "0000084839"
    factors = {"factors": [{"text": "Pricing above CPI", "E": 5, "P": 4, "I": 4, "C": 4}]}
    w = DataWindow(store, lambda: (cik, "ROL", factors), inline=True, session=FakeSession())
    w.resize(1366, 800)
    w.reload()
    w.query.setText("retail sales")
    w.source.setCurrentIndex(w.source.findData("fred"))
    w.search()
    assert w.results.rowCount() == 2
    w.results.selectRow(0)
    w.pin_selected(link=True)
    body = store.load_assumptions("_global", DS.ANALYSIS)
    assert body["pinned"][0]["id"] == "RSAFS" and body["pinned"][0]["links"]["ciks"] == [cik]
    assert w.pinned.rowCount() == 1 and w.pinned.item(0, 3).text() not in ("", "—", "…")
    # a second series, linked to a factor through the picker
    w.pin_selected(hits=[DS.Hit("bls", "CUUR0000SA0", "CPI")])
    w.pinned.selectRow(1)
    from unittest import mock
    with mock.patch("valueworkbench.ui.data_window.QInputDialog.getItem", return_value=("Pricing above CPI", True)):
        w.link_factor()
    body = store.load_assumptions("_global", DS.ANALYSIS)
    assert body["pinned"][1]["links"]["factors"] == [{"cik": cik, "factor": "Pricing above CPI"}]
    w.yoy.setChecked(True)
    assert w.plot.lines and w.plot.pct
    # filter: unlink RSAFS -> only CPI stays visible
    w.pinned.selectRow(0)
    w.unlink_selected()
    w.only_linked.setChecked(True)
    assert w.pinned.rowCount() == 1 and w.pinned.item(0, 1).text() == "CUUR0000SA0"
    # BEA table: pin goes through the line picker
    with mock.patch("valueworkbench.ui.data_window.QInputDialog.getItem",
                    return_value=("Line 2: Personal consumption expenditures", True)):
        w.pin_selected(hits=[DS.Hit("bea", "NIPA:T10105", "GDP", kind="table")])
    ids = [p["id"] for p in store.load_assumptions("_global", DS.ANALYSIS)["pinned"]]
    assert "NIPA:T10105:2:Q" in ids
    store.close()


def test_abbreviations_match_both_ways_and_census_download_needs_key():
    import pytest as _pt
    from valueworkbench.datasources import key_status
    from valueworkbench.datasources.base import NeedKey, matches
    from valueworkbench.datasources.catalog import BLS, search_catalog
    from valueworkbench.datasources.census import Census
    assert search_catalog(BLS, "bls", "consumer price index") == search_catalog(BLS, "bls", "CPI")
    assert matches("cpi", "Consumer Price Index for all urban consumers")
    with _pt.raises(NeedKey):
        Census("").fetch("marts:44X72:SM:SA")
    label = dict(key_status({}))
    assert any("downloading needs" in v for v in label.values())
