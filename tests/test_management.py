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
