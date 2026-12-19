import pandas as pd
import pytest

from valueworkbench.analysis import metric_series as MS
from valueworkbench.edgar.statements import Cell, Period, StatementSet


def make_st(data, ltm=None):
    periods = [Period(lab, "FY", pd.Timestamp(f"{2015 + i}-12-31"), 2015 + i) for i, lab in enumerate(data)]
    if ltm:
        periods.append(Period(ltm, "LTM", pd.Timestamp("2026-09-30"), 2026))
    cells = {(k, lab): Cell(v) for lab, vals in data.items() for k, v in vals.items()}
    return StatementSet("1", "Test", periods, cells, {}, None, None)


class FakeModel:
    capital = {"ke": 0.09, "wacc": 0.08}

    def __init__(self, labels, roic):
        self.history = [{"label": lab, "roic": r} for lab, r in zip(labels, roic)]


def base(rev):
    return {"Revenue": rev, "NetIncome": rev * 0.1, "EBIT": rev * 0.15, "Assets": 2000, "Equity": 800,
            "CFO": rev * 0.14, "Capex": 60, "TotalDebt": 500, "Cash": 50}


def test_catalog_groups_and_returns_spread():
    labs = [f"FY{2015 + i}" for i in range(6)]
    st = make_st({lab: base(1000 * 1.1 ** i) for i, lab in enumerate(labs)}, ltm="LTM Sep-2026")
    model = FakeModel(labs, [0.12, 0.10, 0.07, 0.15, None, 0.2])
    cat = MS.catalog(st, model)
    ids = {s.id: s for s in cat}
    assert {"Returns", "Ratios", "Statement lines"} <= {s.group for s in cat}
    sp = ids["ret:roic_spread"]
    assert sp.spread and sp.kind == "%"
    assert sp.values["FY2015"] == pytest.approx(0.04)
    assert sp.values["FY2017"] == pytest.approx(-0.01)
    assert sp.values["FY2019"] is None
    assert ids["ret:wacc"].values["FY2016"] == 0.08
    assert ids["line:Revenue"].kind == "$"
    assert ids["line:Revenue"].values["FY2016"] == pytest.approx(1100)
    assert "ratio:gross_margin" in ids
    assert not any(s.group == "Owner earnings" for s in cat)   # no Buffett result passed


def test_period_labels_ltm_toggle():
    st = make_st({"FY2015": base(1), "FY2016": base(2)}, ltm="LTM Sep-2026")
    assert MS.period_labels(st) == ["FY2015", "FY2016"]
    assert MS.period_labels(st, True) == ["FY2015", "FY2016", "LTM Sep-2026"]
    assert MS.period_labels(None) == []


def test_stats_averages_and_cagr():
    labels = [f"FY{2010 + i}" for i in range(11)] + ["LTM"]
    rev = MS.Series("line:Revenue", "Statement lines", "Revenue", "$",
                    {lab: 100 * 1.1 ** i for i, lab in enumerate(labels[:-1])} | {"LTM": 1e9})
    s = MS.stats(rev, labels)
    assert s["cagr3"] == pytest.approx(0.1)
    assert s["cagr10"] == pytest.approx(0.1)
    assert s["avg3"] == pytest.approx(sum(100 * 1.1 ** i for i in (8, 9, 10)) / 3)   # LTM ignored
    pct = MS.Series("ratio:x", "Ratios", "Margin", "%", {lab: 0.1 for lab in labels[:-1]})
    ps = MS.stats(pct, labels)
    assert ps["avg5"] == pytest.approx(0.1) and ps["cagr5"] is None       # no CAGR for ratios
    gap = MS.Series("ratio:y", "Ratios", "Gap", "%", {"FY2019": 0.1, "FY2020": 0.2})
    gs = MS.stats(gap, labels)
    assert gs["avg3"] is None                                              # a missing year blanks it
    neg = MS.Series("line:NI", "Statement lines", "NI", "$", {"FY2017": -5, "FY2020": 10})
    assert MS.stats(neg, labels)["cagr3"] is None                          # negative base


def test_find_and_tsv():
    labs = ["FY2015", "FY2016"]
    st = make_st({lab: base(1000) for lab in labs})
    cat = MS.catalog(st, FakeModel(labs, [0.1, 0.12]))
    assert MS.find(cat, "  ROIC − WACC ").id == "ret:roic_spread"
    assert MS.find(cat, "WACC (Model)").id == "ret:wacc"
    assert MS.find(cat, "  Gross margin").id == "ratio:gross_margin"
    assert MS.find(cat, "Revenue").id == "line:Revenue"
    assert MS.find(cat, "nothing like this") is None
    chosen = [MS.find(cat, "ROIC - WACC"), MS.find(cat, "Revenue")]
    tsv = MS.to_tsv(chosen, labs).splitlines()
    assert tsv[0].split("\t")[:4] == ["Series", "Unit", "FY2015", "FY2016"]
    assert tsv[1].split("\t")[2:4] == ["2.0%", "4.0%"]
    assert tsv[2].split("\t")[1:4] == ["$mm", "0.0", "0.0"]   # raw 1000 dollars in $mm
