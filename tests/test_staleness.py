"""New filings since your saved work: the reminder logic, the cache, the synced acks, and the chip / NAMES marker."""
import time

import pytest

from valueworkbench import staleness as S
from valueworkbench.store import Store

CIK = "0000084839"


def F(form, filed, accn, items="", report=""):
    return {"form": form, "filed": filed, "report": report, "accn": accn, "items": items,
            "url": f"https://www.sec.gov/Archives/edgar/data/84839/{accn.replace('-', '')}/doc.htm",
            "index": f"https://www.sec.gov/Archives/edgar/data/84839/{accn}-index.htm"}


FILINGS = [
    F("10-Q", "2026-10-29", "A-Q3", report="2026-09-30"),
    F("8-K", "2026-10-28", "A-ER", "2.02,9.01"),
    F("8-K", "2026-10-15", "A-DIV", "8.01,9.01"),          # dividend: not relevant
    F("4", "2026-10-20", "A-F4"),                           # insider form: not relevant
    F("8-K", "2026-09-01", "A-CEO", "5.02"),
    F("DEF 14A", "2026-03-10", "A-PROXY"),
    F("10-K", "2026-02-12", "A-K", report="2025-12-31"),
]


def test_relevant_forms_and_items():
    assert S.relevant(F("10-Q", "2026-01-01", "x"))[0] == "10-Q"
    assert "buffett" in S.relevant(F("10-K/A", "2026-01-01", "x"))[1]
    assert S.relevant(F("20-F", "2026-01-01", "x"))[1] == S.PERIODIC
    assert S.relevant(F("DEF 14A", "2026-01-01", "x"))[1] == ("management",)
    assert S.relevant(F("8-K", "2026-01-01", "x", "8.01,9.01")) is None
    assert S.relevant(F("4", "2026-01-01", "x")) is None
    label, touches = S.relevant(F("8-K", "2026-01-01", "x", "2.02,5.02,9.01"))
    assert label == "8-K 2.02/5.02" and "management" in touches and "model" in touches
    assert S.relevant(F("8-K", "2026-01-01", "x", ""))[1] == S.CURRENT_REPORT    # items unknown
    assert S.relevant(F("6-K", "2026-01-01", "x")) is not None


def test_only_saved_work_and_only_filings_after_it():
    saved = {"model": "2026-10-01T12:00:00.000+00:00", "management": "2026-10-01T12:00:00.000+00:00",
             "watch": "2020-01-01T00:00:00+00:00"}           # not a piece of work
    st = S.stale_work(saved, FILINGS)
    assert [f.accn for f in st.filings] == ["A-Q3", "A-ER"]          # newest first; CEO 8-K was before the save
    assert st.newest.label == "10-Q" and st.newest.affects == ["model"]  # Buffett never saved -> not listed
    assert st.marker() == "10-Q"
    assert st.affects == ["model"]
    assert "a reminder, not a verdict" in st.summary()


def test_work_saved_after_filing_clears_it_per_piece():
    saved = {"model": "2026-10-30T09:00:00+00:00", "buffett": "2026-10-01T09:00:00+00:00"}
    st = S.stale_work(saved, FILINGS)
    assert [f.accn for f in st.filings] == ["A-Q3"] and st.newest.affects == ["buffett"]
    saved["buffett"] = "2026-11-02T09:00:00+00:00"
    assert S.stale_work(saved, FILINGS) is None


def test_same_day_counts_as_seen_and_nothing_saved_means_nothing():
    assert S.stale_work({"model": "2026-10-29T23:00:00+00:00"}, FILINGS) is None
    assert S.stale_work({}, FILINGS) is None
    assert S.stale_work({"model": "2026-01-01T00:00:00+00:00"}, []) is None


def test_management_filings():
    st = S.stale_work({"management": "2026-01-05T00:00:00+00:00"}, FILINGS)
    assert [(f.label, f.affects) for f in st.filings] == [("8-K 5.02", ["management"]),
                                                          ("DEF 14A", ["management"])]
    assert st.marker() == "8-K"
    st = S.stale_work({"model": "2026-10-01T00:00:00+00:00"}, [F("8-K", "2026-11-23", "N", "1.01")] + FILINGS)
    assert st.newest.accn == "N" and st.headline.accn == "A-Q3" and st.marker() == "10-Q"


def test_acked_filings_drop_out_and_data_behind():
    saved = {"model": "2026-10-01T00:00:00+00:00"}
    st = S.stale_work(saved, FILINGS, facts_fetched="2026-10-20T00:00:00+00:00")
    assert st.data_behind                                   # companyfacts predates the 10-Q
    st = S.stale_work(saved, FILINGS, acked=["A-Q3"], facts_fetched="2026-10-20T00:00:00+00:00")
    assert [f.accn for f in st.filings] == ["A-ER"] and not st.data_behind
    assert S.stale_work(saved, FILINGS, acked=["A-Q3", "A-ER"]) is None


def test_ack_syncs_as_its_own_analysis_and_only_appends(tmp_path):
    store = Store(tmp_path / "w.db")
    store.save_assumptions(CIK, "model", {"x": 1})
    S.ack(store, CIK, ["A-Q3"])
    S.ack(store, CIK, ["A-Q3", "A-ER"])
    assert store.load_assumptions(CIK, S.ACK) == {"acked": ["A-Q3", "A-ER"]}
    assert store.load_assumptions(CIK, "model") == {"x": 1}          # existing work untouched
    from valueworkbench.sync import merge3
    base = {"acked": ["A-Q3"]}
    merged = merge3(base, {"acked": ["A-Q3", "PC"]}, {"acked": ["A-Q3", "WEB"]})
    assert set(merged["acked"]) == {"A-Q3", "PC", "WEB"}               # both devices' reviews survive a sync


def test_for_company_reads_the_store(tmp_path):
    store = Store(tmp_path / "w.db")
    assert S.for_company(store, CIK, FILINGS) is None
    store.save_assumptions(CIK, "model", {"x": 1})
    store.db.execute("UPDATE assumptions SET created_at='2026-10-01T00:00:00+00:00'")
    st = S.for_company(store, CIK, FILINGS)
    assert st.newest.accn == "A-Q3"


def test_cache_due_and_record(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    cache = S.load_cache()
    assert S.due(cache, CIK)
    now = time.time()
    S.record(cache, CIK, FILINGS, now=now)
    S.save_cache(cache)
    cache = S.load_cache()
    assert not S.due(cache, CIK, now + 3600)
    assert S.due(cache, CIK, now + S.CHECK_EVERY + 1)
    assert {f["accn"] for f in S.cached_filings(cache, CIK)} == {"A-Q3", "A-ER", "A-CEO", "A-PROXY", "A-K"}
    S.record(cache, CIK, None, ok=False, now=now + S.CHECK_EVERY + 1)     # failed check keeps the old list
    assert len(S.cached_filings(cache, CIK)) == 5
    assert not S.due(cache, CIK, now + S.CHECK_EVERY + 60)                 # and waits an hour to retry


def test_offline_fetch_reads_only_the_disk_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")

    class NoNet:
        cache_dir = tmp_path

        def filings(self, *a, **k):
            raise AssertionError("went to the network")

    assert S.fetch_filings(CIK, "Test test@example.com", NoNet()) is None
    (tmp_path / f"CIK{CIK}.filings.json").write_text('[{"form": "10-Q", "filed": "2026-10-29", "accn": "Z"}]')
    assert S.fetch_filings(CIK, "Test test@example.com", NoNet())[0]["accn"] == "Z"


def test_chip_and_names_marker(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    from PySide6.QtWidgets import QApplication

    from valueworkbench.config import Settings
    from valueworkbench.ui.staleness_chip import StaleWatcher
    from valueworkbench.ui.watchlist import Watchlist

    app = QApplication.instance() or QApplication([])
    store = Store(tmp_path / "w.db")
    store.upsert_company(CIK, "ROL", "ROLLINS INC")
    store.save_assumptions(CIK, "watch", {"saved": True})
    store.save_assumptions(CIK, "model", {"x": 1})
    store.save_assumptions(CIK, "buffett", {"y": 1})
    store.db.execute("UPDATE assumptions SET created_at='2026-10-01T00:00:00+00:00' WHERE analysis IN "
                     "('model','buffett')")
    watch = Watchlist(store)
    jumped = []
    w = StaleWatcher(None, store, watch, Settings(sec_user_agent="Test test@example.com"), jumped.append)
    w.company_opened(CIK, FILINGS)
    assert not w.chip.isHidden() and "New 10-Q since your work" in w.chip.text()
    watch.reload()
    cell = watch.table.item(0, 0)
    assert "●10-Q" in cell.text() and "Model (DCF)" in cell.toolTip()
    opened = []
    watch.open_ticker.connect(opened.append)
    watch.current = None
    watch._clicked(0, 0)
    assert opened == ["ROL"]                         # the marker isn't part of the ticker
    w.mark_reviewed(["A-Q3", "A-ER"])
    assert w.chip.isHidden() and "●" not in watch.table.item(0, 0).text()
    assert store.load_assumptions(CIK, S.ACK) == {"acked": ["A-Q3", "A-ER"]}
    app.processEvents()


def test_auto_refreshed_results_dont_count_as_work(tmp_path):
    store = Store(tmp_path / "w.db")
    store.save_assumptions(CIK, "buffett", {"growth": 0.05, "_result": {"price": 38.0}})
    store.db.execute("UPDATE assumptions SET created_at='2026-10-01T00:00:00+00:00'")
    store.save_assumptions(CIK, "buffett", {"growth": 0.05, "_result": {"price": 41.0}, "price": 41.0})
    store.save_assumptions(CIK, "journal", {"text": "not a piece of work a filing makes stale"})
    assert S.work_times(store, CIK) == {"buffett": "2026-10-01T00:00:00+00:00"}
    assert S.for_company(store, CIK, FILINGS).newest.affects == ["buffett"]
    store.save_assumptions(CIK, "buffett", {"growth": 0.06, "_result": {"price": 41.0}})
    assert S.for_company(store, CIK, FILINGS) is None          # you changed it today: nothing is newer
