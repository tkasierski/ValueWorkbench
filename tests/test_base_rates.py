import csv
import gzip
from datetime import date
from types import SimpleNamespace

import pytest

from valueworkbench.analysis import base_rates as B


def _write(tmp_path, rows):
    p = tmp_path / "br.csv.gz"
    with gzip.open(p, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["cik", "name", "sic", "year", "revenue", "op_income", "net_income"])
        for r in rows:
            w.writerow(r)
    B.load.cache_clear()
    return B.load(str(p))


@pytest.fixture
def data(tmp_path):
    rows = []
    # A: $1.0B growing 10%/yr, 10% margin rising 1 pt/yr, net income $100M growing 10%
    for k, y in enumerate(range(2015, 2026)):
        rows.append([1, "ALPHA CO", "2834", y, 1e9 * 1.1 ** k, 1e9 * 1.1 ** k * (0.10 + 0.01 * k), 1e8 * 1.1 ** k])
    # B: $3.0B flat, margin flat 20%, a loss in 2020
    for y in range(2015, 2026):
        rows.append([2, "BETA INC", "3711", y, 3e9, 0.6e9, -5e7 if y == 2020 else 4e8])
    # C: tiny ($5M) - below MIN_SALES, never counted
    for y in range(2015, 2026):
        rows.append([3, "TINY", "7372", y, 5e6, 1e6, 1e5])
    return _write(tmp_path, rows)


def test_sales_cagr_and_size_filter(data):
    res = B.observations(B.Query(metric="sales", horizon=5), data)
    by = {(o["cik"], o["start"]): o["value"] for o in res["obs"]}
    assert by[(1, 2015)] == pytest.approx(0.10)
    assert by[(2, 2017)] == pytest.approx(0.0)
    assert not any(o["cik"] == 3 for o in res["obs"])
    assert len(res["obs"]) == 2 * 6                       # start years 2015-2020 for each of A and B
    # A in 2015 is $1.0B nominal, ~$1.36B in 2025 dollars -> the $1-2B bucket
    i = B.size_bin(B.to_real(1e9, 2015))
    assert B.SIZE_BINS[i][2] == "$1-2B"
    only = B.observations(B.Query(metric="sales", horizon=5, size=i), data)["obs"]
    assert {o["cik"] for o in only} == {1}


def test_industry_filters(data):
    q = B.Query(metric="sales", horizon=1, industry="sic2", sic="2836")
    assert {o["cik"] for o in B.observations(q, data)["obs"]} == {1}
    q = B.Query(metric="sales", horizon=1, industry="division", sic="2000")
    assert {o["cik"] for o in B.observations(q, data)["obs"]} == {1, 2}


def test_earnings_excludes_losses(data):
    res = B.observations(B.Query(metric="earnings", horizon=1), data)
    assert res["excluded"] == 2                            # BETA 2019->2020 and 2020->2021
    a = [o["value"] for o in res["obs"] if o["cik"] == 1]
    assert all(v == pytest.approx(0.10) for v in a)


def test_margin_change_and_band(data):
    res = B.observations(B.Query(metric="margin", horizon=3), data)
    a = {o["start"]: o["value"] for o in res["obs"] if o["cik"] == 1}
    assert a[2015] == pytest.approx(0.03, abs=1e-9)
    band = B.margin_band(0.20)
    only = B.observations(B.Query(metric="margin", horizon=3, band=band), data)["obs"]
    assert {o["cik"] for o in only} == {2}                 # ALPHA starts its 3y windows below 20%
    assert all(o["value"] == pytest.approx(0.0) for o in only if o["cik"] == 2)


def test_stats_and_share():
    st = B.stats([0.0, 0.05, 0.10, 0.15, 0.20])
    assert st["median"] == pytest.approx(0.10)
    assert st["n"] == 5 and sum(st["counts"]) == 5
    assert B.share_at_or_above(st, 0.10) == pytest.approx(0.6)
    assert B.share_at_or_above(st, 0.25) == 0
    assert len(st["counts"]) == len(st["edges"]) + 1


def test_book_row():
    r = B.book_row(1.5e9, 2015)
    assert r["median"][5] == 5.7                           # $1,250-2,000M bucket in the 2016 book
    assert B.book_row(80e9, 2025)["label"].startswith("> $50,000M")


def test_markers_from_model():
    hist = [{"kind": "FY", "revenue": 100.0 * 1.05 ** k, "margin": 0.10 + 0.005 * k, "net_income": 10.0 * 1.05 ** k,
             "shares": 1.0, "end": date(2015 + k, 12, 31)} for k in range(11)]
    hist.append({"kind": "LTM", "revenue": hist[-1]["revenue"], "margin": hist[-1]["margin"], "end": date(2025, 12, 31)})
    fc = [{"t": t, "revenue": hist[-1]["revenue"] * 1.08 ** t, "margin": 0.17} for t in range(1, 11)]
    mr = SimpleNamespace(history=hist, forecast=fc)
    m = dict(B.markers("sales", 5, mr))
    assert m["History (last 5y)"] == pytest.approx(0.05)
    assert m["Your Model"] == pytest.approx(0.08)
    proj = {"rows": [{"revenue": hist[-1]["revenue"] * 1.03 ** t} for t in range(1, 11)]}
    assert dict(B.markers("sales", 3, mr, proj))["Price implies (Rev DCF)"] == pytest.approx(0.03)
    mm = dict(B.markers("margin", 5, mr))
    assert mm["Your Model"] == pytest.approx(0.17 - 0.15)


@pytest.mark.skipif(not B.DATA_FILE.exists(), reason="dataset not built")
def test_shipped_dataset_is_sane():
    B.load.cache_clear()
    d = B.load()
    assert d["first"] <= 2010 and d["last"] >= 2024 and d["companies"] > 3000
    st = B.stats([o["value"] for o in B.observations(B.Query(metric="sales", horizon=5), d)["obs"]])
    assert 0.0 < st["median"] < 0.12
    big = B.observations(B.Query(metric="sales", horizon=5, size=len(B.SIZE_BINS) - 1), d)["obs"]
    assert any("APPLE" in o["name"].upper() for o in big)
    B.load.cache_clear()
