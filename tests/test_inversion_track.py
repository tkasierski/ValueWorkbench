"""Journal track record ("journal_log") helpers, the inversion helpers, and a Journal page round-trip."""
import json

import pytest

from valueworkbench.analysis import inversion as V
from valueworkbench.analysis import journal as J

DAILY = {"2026-01-02": 100.0, "2026-01-05": 102.0, "2026-02-02": 110.0, "2026-03-02": 121.0}
BENCH = {"2026-01-02": 50.0, "2026-01-05": 50.0, "2026-02-02": 52.0, "2026-03-02": 55.0}


def test_log_event_appends_plain_json():
    b = J.log_event(None, "status", "Researching", "Owned", 101.23456, at="2026-01-03T15:00:00+00:00")
    b2 = J.log_event(b, "buy_target", None, 90.0, None, at="2026-02-02T15:00:00+00:00")
    assert len(b["events"]) == 1 and len(b2["events"]) == 2           # the original isn't mutated
    assert b2["events"][0] == {"at": "2026-01-03T15:00:00+00:00", "kind": "status", "from": "Researching",
                               "to": "Owned", "price": 101.2346}
    assert b2["events"][1]["price"] is None
    assert json.loads(json.dumps(b2)) == b2
    assert J.latest_status_event(b2["events"])["to"] == "Owned"
    assert J.now_iso().endswith("+00:00")


def test_returns_since():
    # weekend date falls back to the last close on or before it
    assert J.total_return(DAILY, "2026-01-03") == pytest.approx(0.21)
    assert J.total_return(DAILY, "2026-02-02", "2026-03-02") == pytest.approx(0.10)
    assert J.total_return(DAILY, "2025-12-01") is None                  # before the history starts
    assert J.total_return({}, "2026-01-03") is None
    peer = {"2026-01-02": 10.0, "2026-03-02": 9.0}
    no_hist = {"2026-02-20": 5.0, "2026-03-02": 6.0}
    ev = [{"at": "2026-01-03T10:00:00+00:00", "kind": "status", "from": "Watching", "to": "Owned", "price": 100}]
    r = J.returns_since(ev, DAILY, BENCH, peer_dailies=[peer, no_hist])[0]
    assert r["stock"] == pytest.approx(0.21) and r["spy"] == pytest.approx(0.10)
    assert r["excess"] == pytest.approx(0.11)
    assert r["peers"] == pytest.approx(-0.10) and r["n_peers"] == 1
    assert r["to"] == "Owned"                                           # the event's own fields are kept
    r2 = J.returns_since(ev, DAILY, None, at_date="2026-02-02")[0]
    assert r2["stock"] == pytest.approx(0.10) and r2["spy"] is None and r2["excess"] is None


def test_inversion_helpers():
    body = {"stories": [{"text": "Price war in termite", "prob": 20}, {"text": "", "prob": 10},
                        {"text": "CEO buys a big deal", "prob": None}],
            "checklist": {"leverage": {"state": "Problem"}, "moat": {"state": "Problem", "addressed": True},
                          "pay": {"state": "Watch"}}}
    n = V.normalize(body)
    assert set(n["checklist"]) == set(V.CHECK_KEYS) and n["stories"][0]["category"] == "Business"
    assert V.open_problems(n) == ["Leverage"]
    assert V.prob_total(n["stories"]) == 30
    s = V.snapshot(n, "Thesis", "Variant", "Owned", 100.0, "2026-01-03T00:00:00+00:00")
    assert [x["text"] for x in s["stories"]] == ["Price war in termite", "CEO buys a big deal"]
    assert json.loads(json.dumps(s)) == s
    links = V.link_options({"factors": [{"text": "Pricing", "E": 1, "P": 1, "I": 1, "C": 1},
                                        {"text": "Weather", "pinned": True}, {"text": ""}]}, ["Pricing", "Volume"])
    assert links == ["Factor: Weather", "Factor: Pricing", "Where to Care: Pricing", "Where to Care: Volume"]
    m = {"net_debt_ebitda": 2.5, "altman_z": 3.1, "beneish_m": -2.5, "price_vs_buy": 1.2}
    ctx = {"moat": {"_result": {"value_per_share": 72, "band": "Good"}},
           "reverse_dcf": {"_result": {"target": "H", "value": 14.0}},
           "management": {"neo": [{"year": "2025", "total": "5,000,000"}, {"year": "2025", "total": "3000000"}]}}
    assert "2.50x" in V.app_data("leverage", m, ctx)
    assert "72/100" in V.app_data("moat", m, ctx)
    assert "14.0 yrs" in V.app_data("perfection", m, ctx) and "1.20x" in V.app_data("perfection", m, ctx)
    assert "$8.0M" in V.app_data("pay", m, ctx)
    assert V.app_data("moat", {}, {}) == "No app data yet."


def test_journal_page_round_trip(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    from PySide6.QtWidgets import QApplication

    from valueworkbench.market import MarketData
    from valueworkbench.ui.journal_page import JournalPage
    app = QApplication.instance() or QApplication([])
    p = JournalPage()
    saved = {}
    p.changed.connect(lambda b: saved.__setitem__("journal", b))
    p.log_changed.connect(lambda b: saved.__setitem__("journal_log", b))
    p.inversion_changed.connect(lambda b: saved.__setitem__("inversion", b))
    probs = []
    p.problems_changed.connect(lambda x: probs.append(list(x)))
    p.context = lambda: {"factors": {"factors": [{"text": "Termite claims"}]}, "wtc_lines": ["Pricing"], "peers": []}
    old_journal = {"status": "Watching", "thesis": "Old thesis", "criteria": [], "started": "2026-01-02"}
    p.set_data(old_journal, [])
    p.set_log({"events": [{"at": "2026-01-02T12:00:00+00:00", "kind": "status", "from": "Researching",
                           "to": "Watching", "price": 100.0}]})
    p.set_inversion({"stories": [{"text": "Price war", "category": "Business", "prob": 25, "sign": "Ad spend up"}],
                     "checklist": {"leverage": {"state": "Problem", "note": "2.5x"}}})
    p.set_metrics({"price": 121.0, "net_debt_ebitda": 2.5})
    md = MarketData(ticker="ROL", fetched_at="2026-03-02T00:00:00+00:00")
    md.daily, md.bench_daily = DAILY, BENCH
    p.set_market(md)
    app.processEvents()
    assert p.inv.chk["leverage"]["data"].text().startswith("Net debt / EBITDA")
    assert "Factor: Termite claims" in [p.inv.cards[0].link.itemText(i) for i in range(p.inv.cards[0].link.count())]
    assert probs and probs[-1] == ["Leverage"]
    assert "+21.0%" in p.track_sum.text() and "+10.0%" in p.track_sum.text()

    # status change -> an event with the price, and the review offer for Sold
    p.status.setCurrentIndex(p.status.findText("Sold"))
    ev = saved["journal_log"]["events"]
    assert len(ev) == 2 and ev[-1]["from"] == "Watching" and ev[-1]["to"] == "Sold" and ev[-1]["price"] == 121.0
    assert not p.offer_btn.isHidden()
    # the "journal" body keeps its old keys only (new data lives in its own analyses)
    assert set(saved["journal"]) - {"_result"} <= {"status", "thesis", "variant", "criteria", "started"}

    # a warning sign goes to kill criteria (as a Manual criterion in the existing list)
    p.inv.cards[0].to_kill.emit(p.inv.cards[0])
    assert saved["journal"]["criteria"][-1]["text"] == "Ad spend up"
    assert saved["journal"]["criteria"][-1]["metric"] == J.MANUAL

    # snapshot + review
    p.offer_btn.click()
    inv = saved["inversion"]
    assert len(inv["snapshots"]) == 1 and inv["snapshots"][0]["status"] == "Sold"
    assert inv["snapshots"][0]["stories"][0]["text"] == "Price war"
    assert p.offer_btn.isHidden()
    p.inv.happened.setPlainText("Pricing held; sold on valuation.")
    p.inv.came_true.setCurrentIndex(p.inv.came_true.findData(V.NONE_CAME_TRUE))
    p.inv._save()
    rv = saved["inversion"]["reviews"][inv["snapshots"][0]["at"]]
    assert rv == {"happened": "Pricing held; sold on valuation.", "came_true": V.NONE_CAME_TRUE}

    # addressing the problem clears the header warning
    p.inv.chk["leverage"]["addressed"].setChecked(True)
    assert probs[-1] == []
    p.inv._save()

    # reload what was saved into a fresh page: everything comes back
    q = JournalPage()
    q.set_data(saved["journal"], [])
    q.set_log(saved["journal_log"])
    q.set_inversion(saved["inversion"])
    assert q.status.currentText() == "Sold"
    assert q.inv.body()["stories"][0]["prob"] == 25
    assert q.inv.body()["checklist"]["leverage"] == {"state": "Problem", "note": "2.5x", "addressed": True}
    assert q.inv.snap_pick.count() == 1 and q.inv.happened.toPlainText().startswith("Pricing held")
    assert q.track.rowCount() == 2
    assert json.loads(json.dumps(q.inv.body())) == q.inv.body()
