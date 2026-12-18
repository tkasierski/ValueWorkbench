import pytest

from valueworkbench.analysis import management as G
from test_scores_ratios_comps import BASE, make_st


def test_dilution_and_flags():
    st = make_st({"FY2020": dict(BASE, SharesOutstanding=100e6),
                  "FY2021": dict(BASE, SharesOutstanding=99e6, SharesRepurchased=3e6, SBC=20, Buybacks=60e6)})
    d = G.dilution(st)[-1]
    assert d["issued"] == pytest.approx(2e6)          # -1m net + 3m bought back
    assert d["offset_share"] == pytest.approx(2 / 3)
    assert d["sbc_rev"] == pytest.approx(20 / 1000)
    fl = G.filing_flags([{"form": "8-K", "filed": "2099-01-01", "items": "4.02,9.01", "url": "u"},
                         {"form": "NT 10-K", "filed": "2099-01-01", "items": "", "url": "u"},
                         {"form": "8-K", "filed": "2099-01-01", "items": "2.02", "url": "u"}])
    assert [f["level"] for f in fl] == ["red", "red"]
    ot = G.one_time(make_st({f"FY20{i}": dict(BASE, Restructuring=5) for i in range(10, 16)}))
    assert ot["years_with"] == 6 and ot["flag"]
    neo = G.neo_materiality([{"year": "2021", "total": "9"}, {"year": "2021", "total": "1"}], st)
    assert neo[0]["total"] == 10 and neo[0]["pct_ni"] == pytest.approx(10 / 90)
    body = G.normalize({"grades": {"capital": {"grade": 4}}, "gov": {"founder": "yes"}})
    assert body["grades"]["capital"]["grade"] == 4 and body["grades"]["candor"]["grade"] is None


def test_library_import_and_search(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    from valueworkbench import library as L
    from valueworkbench.store import Store
    store = Store(tmp_path / "w.db")
    f = tmp_path / "call notes.txt"
    f.write_text("Management said termite claims were rising in the Southeast.")
    L.import_file(store, "1", f)
    L.import_file(store, "1", f)                      # second copy gets a new name
    docs = store.documents("1", "termite")
    assert len(docs) == 2 and "termite" in L.snippet(docs[0]["text"], "termite")
    assert store.documents("1", "nothing-here") == []
    fil = [{"form": "8-K", "filed": "2026-10-21", "items": "2.02,9.01", "desc": "", "url": "u"},
           {"form": "8-K", "filed": "2026-11-23", "items": "1.01,9.01", "desc": "", "url": "u"},
           {"form": "10-K", "filed": "2026-02-01", "items": "", "desc": "Annual report", "url": "u"}]
    assert len(L.filter_filings(fil, "Earnings & updates (8-K 2.02 / 7.01 / 8.01)")) == 1
    assert L.describe_items("2.02,9.01") == "2.02 Results of operations"
    assert L.html_to_text("<p>Hi&amp;bye</p><script>x</script>") == "Hi&bye"
