import pandas as pd
import pytest

from valueworkbench.edgar import facts as factmod
from valueworkbench.edgar.statements import TEMPLATE_KEYS, build, to_edgar_raw

# The template's EDGAR tab (cached values, $mm) for ROL: FY2021-FY2025 and LTM Sep-2026.
EXPECTED_MM = {
    "Revenue": [2424.3, 2695.823, 3073.278, 3388.708, 3761.05, 3987.583],
    "EBIT": [447.636, 493.388, 583.226, 657.224, 726.068, 729.77],
    "PretaxIncome": [482.485, 498.917, 586.257, 630.23, 700.926, 694.15],
    "IncomeTax": [125.92, 130.318, 151.3, 163.851, 174.221, 168.034],
    "NetIncome": [356.565, 368.599, 434.957, 466.379, 526.705, 526.116],
    "DA": [86.558, 91.326, 99.752, 113.22, 124.744, 130.948],
    "Capex": [27.194, 30.628, 32.465, 27.572, 28.086, 25.658],
    "Equity": [1111.217, 1267.197, 1155.567, 1330.593, 1374.321, 1390.458],
    "DilutedShares": [492.054, 492.413, 490.13, 484.295, 484.147, 478.978],
    "Assets": [2021.54, 2122.028, 2595.46, 2819.695, 3140.523, 3358.788],
}
PERIODS = ["FY2021", "FY2022", "FY2023", "FY2024", "FY2025", "LTM Sep-2026"]


@pytest.fixture
def rol(rol_payload):
    facts = factmod.flatten(rol_payload)
    return facts, build(facts, "0000084839", "ROLLINS, INC.", years=10)


def test_periods(rol):
    _, st = rol
    labels = [p.label for p in st.periods]
    assert labels[-1] == "LTM Sep-2026"
    assert labels[-6:-1] == PERIODS[:-1]
    assert len(labels) == 11  # 10 fiscal years + LTM
    assert st.ltm_end == pd.Timestamp("2026-09-30")


@pytest.mark.parametrize("key", list(EXPECTED_MM))
def test_matches_template(rol, key):
    _, st = rol
    got = [st.value(key, p) / 1e6 for p in PERIODS]
    assert got == pytest.approx(EXPECTED_MM[key], abs=1e-6)


def test_total_debt_matches_template(rol):
    _, st = rol
    # Template: 0 for FY2021-24, 123.683 in FY2025, 239.562 at LTM (short-term borrowings only).
    got = [st.value("TotalDebt", p) for p in PERIODS]
    assert got[0] is None or got[0] == 0
    assert got[4] / 1e6 == pytest.approx(123.683)
    assert got[5] / 1e6 == pytest.approx(239.562)


def test_cash_plus_st_investments(rol):
    _, st = rol
    # Template line is cash + ST investments; ROL files no ST investments.
    assert st.value("Cash", "LTM Sep-2026") / 1e6 == pytest.approx(129.05)
    assert st.value("STInvestments", "LTM Sep-2026") is None


def test_latest_filing_wins_and_tag_priority(rol):
    _, st = rol
    assert st.value("Revenue", "FY2024") / 1e6 == pytest.approx(3388.708)  # not the stale 1.0
    assert st.value("Revenue", "FY2025") / 1e6 == pytest.approx(3761.05)   # not quarterly 999 or low-priority 5


def test_lower_priority_tag_fills_gap(rol):
    facts, _ = rol
    st = build(facts, years=20)
    assert st.value("Revenue", "FY2014") == pytest.approx(1_234_000_000.0)


def test_ltm_provenance(rol):
    _, st = rol
    cell = st.cells[("Revenue", "LTM Sep-2026")]
    assert [s.role for s in cell.sources] == ["FY", "YTD", "YTD_PY"]
    assert cell.sources[1].form == "10-Q"
    assert not cell.warnings


def test_ltm_shares_use_latest_quarter(rol):
    _, st = rol
    assert st.cells[("DilutedShares", "LTM Sep-2026")].sources[0].role == "Q"


def test_derived_lines(rol):
    _, st = rol
    # The ROL fixture has no CFO line, so FCF is left blank instead of showing -capex.
    cell = st.cells[("FCF", "FY2025")]
    assert cell.value is None and cell.warnings
    # Total capex = capex + acquisitions; acquisitions not in fixture -> capex with a warning.
    tc = st.cells[("TotalCapex", "FY2025")]
    assert tc.value == pytest.approx(28_086_000) and tc.warnings


def test_edgar_raw_roundtrip(rol, rol_payload):
    facts, st = rol
    out = to_edgar_raw(facts, st, TEMPLATE_KEYS)
    import csv
    from conftest import FIXTURES
    expected = {(r["LineItem"], r["Period"], r["end"]): float(r["Value"])
                for r in csv.DictReader(open(FIXTURES / "rol_edgar_raw.csv", encoding="utf-8"))}
    got = {(r.LineItem, r.Period, r.end.date().isoformat()): r.Value for r in out.itertuples()}
    # Every template row is reproduced (the extra FY2014 noise row is fine).
    for k, v in expected.items():
        assert got[k] == pytest.approx(v), k


def test_split_restatement_puts_old_years_on_todays_basis():
    import pandas as pd
    from valueworkbench.edgar.statements import _split_events
    f = lambda d: pd.Timestamp(d)
    rows = [  # 4:1 split; FY2018 and FY2019 refiled in 2020 at 4x, FY2017 never refiled
        ("2017-09-30", 5.25e9, "2019-10-31", "a"), ("2018-09-29", 5.0e9, "2019-10-31", "a"),
        ("2018-09-29", 20.0e9, "2020-10-30", "b"), ("2019-09-28", 4.65e9, "2019-10-31", "a"),
        ("2019-09-28", 18.6e9, "2020-10-30", "b"),
    ]
    t = pd.DataFrame([{"end": f(e), "val": v, "filed": f(d), "accn": a, "unit": "shares"} for e, v, d, a in rows])
    ev = _split_events(t)
    assert len(ev) == 1 and ev[0][1] == pytest.approx(4.0) and ev[0][0] == f("2020-10-30")
    # one year moving by a ratio is an ordinary restatement, not a split
    assert _split_events(t[t["end"] != f("2019-09-28")]) == []
