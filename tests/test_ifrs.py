"""IFRS filers (20-F): Rentokil Initial (RTO) from a trimmed copy of its real SEC companyfacts.

Rentokil files ifrs-full tags only, switched its presentation currency from GBP to USD with the FY2025
20-F (which restated FY2023-FY2024 in USD), files no 10-Q, and its NYSE ADR (RTO) is 5 ordinary shares.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from valueworkbench.analysis import comps as C
from valueworkbench.config import Settings
from valueworkbench.edgar import facts as F
from valueworkbench.edgar.client import RawFacts, parse_adr_cover
from valueworkbench.edgar.statements import build, detect_basis, to_edgar_raw

FIX = Path(__file__).parent / "fixtures" / "rto_companyfacts_ifrs.json"
RTO_CIK = "0000930157"


@pytest.fixture
def rto_payload() -> dict:
    return json.loads(FIX.read_text(encoding="utf-8"))


@pytest.fixture
def rto(rto_payload):
    return build(F.flatten(rto_payload), RTO_CIK, "RENTOKIL INITIAL PLC")


class IfrsClient:
    def __init__(self, payload, ticker="RTO", adr=None):
        self.payload, self.ticker = payload, ticker
        self.adr = adr if adr is not None else {"ratio": 5.0, "symbol": "RTO", "form": "20-F"}

    def lookup(self, text):
        return RTO_CIK, self.ticker, "Rentokil Initial plc"

    def company_facts(self, cik, refresh=False):
        return RawFacts(cik, self.payload, "2026-12-24T00:00:00+00:00", "test://rto", "sha", False)

    def adr_info(self, cik):
        return self.adr


def test_basis_detected(rto_payload, rol_payload):
    b = detect_basis(F.flatten(rto_payload))
    assert (b.accounting, b.taxonomy, b.currency) == ("IFRS", "ifrs-full", "USD")
    assert b.annual_forms == ("20-F", "40-F")
    g = detect_basis(F.flatten(rol_payload))
    assert (g.accounting, g.taxonomy, g.annual_forms, g.currency) == ("US GAAP", "us-gaap", ("10-K",), "USD")


def test_ifrs_statements_usd_only(rto):
    assert rto.accounting == "IFRS" and rto.currency == "USD" and rto.annual_form == "20-F" and rto.is_ifrs
    # FY2020-FY2022 exist only in GBP: left out, never converted or mixed into the USD series
    assert [p.label for p in rto.periods] == ["FY2023", "FY2024", "FY2025", "LTM Dec-2025"]
    assert rto.lookback == []
    v = lambda k, p="FY2025": rto.value(k, p)
    assert v("Revenue") == 6_908e6 and v("Revenue", "FY2023") == 6_385e6        # USD restatement, not GBP 5,375
    assert v("EBIT") == 584e6 and v("PretaxIncome") == 390e6 and v("IncomeTax") == 100e6
    assert v("NetIncome") == 470e6                                              # attributable to owners
    assert v("InterestExpense") == 250e6 and v("DA") == 528e6
    assert v("CFO") == 972e6 and v("Capex") == 208e6 and v("FCF") == 764e6 and v("Dividends") == 304e6
    assert v("Cash") == 2_319e6 and v("CurrentDebt") == 1_411e6 and v("LTDebt") == 4_156e6
    assert v("TotalDebt") == 5_567e6 and v("OperatingLeases") == 563e6
    assert v("Equity") == 5_496e6
    # no total-assets line filed: current + non-current
    assert v("Assets") == 3_859e6 + 10_575e6 and v("Liabilities") == 3_315e6 + 5_625e6
    assert v("Intangibles") == 8_917e6 - 6_584e6
    # IFRS files the cash effect (decrease in receivables); our line is the increase
    assert v("ChgReceivables") == 20e6 and v("ChgPayables") == 162e6
    # per-share as filed (per ordinary share) without an ADR ratio
    assert v("DilutedEPS") == pytest.approx(0.1854) and v("DilutedShares") == 2_535e6
    # LTM: no 10-Q, so the last fiscal year, and it says so
    assert rto.value("Revenue", "LTM Dec-2025") == 6_908e6
    assert "20-F" in rto.cells[("Revenue", "LTM Dec-2025")].warnings[0]
    notes = " ".join(rto.basis_notes)
    assert "FY2020-FY2022 filed only in GBP" in notes and "IFRS 16" in notes and "LTM = last fiscal year" in notes
    assert rto.cells[("Revenue", "FY2025")].sources[0].tag == "RevenueFromContractsWithCustomers"


def test_adr_basis(rto_payload):
    st = build(F.flatten(rto_payload), RTO_CIK, "RENTOKIL", adr_ratio=5)
    assert st.adr_ratio == 5
    assert st.value("DilutedShares", "FY2025") == pytest.approx(2_535e6 / 5)
    assert st.value("DilutedEPS", "FY2025") == pytest.approx(0.1854 * 5)
    assert st.value("DilutedShares", "LTM Dec-2025") == pytest.approx(507e6)
    assert "per ADR" in st.cells[("DilutedShares", "FY2025")].sources[0].label
    assert st.value("Revenue", "FY2025") == 6_908e6                            # money lines untouched
    r = C.peer_row(st, 24.0)
    assert r["mcap"] == pytest.approx(24.0 * 507e6)
    assert r["pe"] == pytest.approx(24.0 * 507e6 / 470e6)
    assert r["ev"] == pytest.approx(24.0 * 507e6 + 5_567e6 - 2_319e6 - 2e6)
    assert r["accounting"] == "IFRS" and r["currency"] == "USD"
    assert any("per ADR" in n for n in st.basis_notes)


def test_non_usd_statements_get_no_price_multiples(rto_payload):
    p = json.loads(json.dumps(rto_payload))
    for body in p["facts"]["ifrs-full"].values():
        body["units"] = {u.replace("USD", "EUR"): o for u, o in body["units"].items()}
    st = build(F.flatten(p), RTO_CIK, "X")
    assert st.currency == "EUR" and st.value("Revenue", "FY2025") == 6_908e6
    r = C.peer_row(st, 24.0)
    assert r["mcap"] is None and r["pe"] is None and r["ebit_margin"] == pytest.approx(584 / 6908)
    assert "EUR" in r["note"]
    assert C.ltm_metrics(st, 24.0).get("pe") is None


def test_gaap_unchanged(rol_payload):
    st = build(F.flatten(rol_payload), "0000084839", "ROL")
    assert st.accounting == "US GAAP" and st.annual_form == "10-K" and st.basis_notes == [] and st.adr_ratio is None
    assert C.basis_tip(st) == "" and not C.is_ifrs(st)


def test_edgar_raw_export_reads_ifrs(rto_payload, rto):
    raw = to_edgar_raw(F.flatten(rto_payload), rto, ["Revenue"])
    fy = raw[raw["Period"] == "FY"]
    assert fy["Value"].tolist() == [6_385e6, 6_617e6, 6_908e6]


def test_parse_adr_cover():
    html = ('<td><ix:nonNumeric name="dei:Security12bTitle"><span>American Depositary Shares, each representing '
            'five ordinary shares of &#163;0.01 each</span></ix:nonNumeric></td><td>&#8203;</td>'
            '<td><span>RTO</span></td><td>New York Stock Exchange</td>')
    hit = parse_adr_cover(html)
    assert hit["ratio"] == 5 and hit["symbol"] == "RTO"
    assert parse_adr_cover("American Depositary Shares, each representing one-fifth of one ordinary share")["ratio"] \
        == pytest.approx(0.2)
    assert parse_adr_cover("Ordinary shares, no par value  ABC  New York Stock Exchange") is None


def test_load_peer_ifrs(rto_payload, tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    from valueworkbench.workspace import load_peer
    s = Settings(sec_user_agent="Test test@example.com")
    p = load_peer("RTO", s, client=IfrsClient(rto_payload), with_market=False)
    assert p.error == "" and p.statements.is_ifrs and p.statements.adr_ratio == 5
    assert p.statements.value("DilutedShares", "FY2025") == pytest.approx(507e6)
    # the OTC line of the ordinary shares is priced per share: no ADR basis, and it says why
    q = load_peer("RKLIF", s, client=IfrsClient(rto_payload, ticker="RKLIF"), with_market=False)
    assert q.statements.adr_ratio is None and q.statements.value("DilutedShares", "FY2025") == 2_535e6
    assert any("not the ADR" in n for n in q.statements.basis_notes)


def test_load_company_ifrs(rto_payload, tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    from valueworkbench.store import Store
    from valueworkbench.workspace import load_company, rebuild
    store = Store(tmp_path / "w.db")
    s = Settings(sec_user_agent="Test test@example.com")
    data = load_company("RTO", s, store, client=IfrsClient(rto_payload), filings_fetcher=False)
    assert data.statements.is_ifrs and data.adr_ratio == 5
    rebuild(data, s, store)              # a rebuild (after an override) keeps the ADR basis
    assert data.statements.value("DilutedEPS", "FY2025") == pytest.approx(0.927)


# ----- comps: IFRS peers flagged and left out of the stats -----

def test_left_out_rule(rto, rol_payload):
    gaap = build(F.flatten(rol_payload), "0000084839", "ROL")
    assert C.left_out(rto, gaap) and not C.left_out(gaap, gaap)
    assert not C.left_out(rto, gaap, exclude=False)
    assert not C.left_out(rto, rto) and C.left_out(gaap, rto)     # an IFRS subject leaves GAAP peers out
    assert "IFRS 16" in C.basis_tip(rto)


def test_comps_set_saves_ifrs_setting():
    cs = C.CompsSet.from_body({"peers": ["rto"]})
    assert cs.exclude_ifrs and cs.body() == {"peers": ["RTO"], "transactions": []}
    cs.exclude_ifrs = False
    assert cs.body()["ifrs_in_stats"] is True
    assert C.CompsSet.from_body(cs.body()) == cs


def test_peer_stats_keep():
    rows = [{"pe": 10.0, "accounting": "US GAAP"}, {"pe": 30.0, "accounting": "US GAAP"},
            {"pe": 100.0, "accounting": "IFRS"}]
    assert C.peer_stats(rows, ["pe"])["pe"]["median"] == 30.0
    assert C.peer_stats(rows, ["pe"], keep=lambda r: r["accounting"] != "IFRS")["pe"]["median"] == 20.0


def test_comps_page_ifrs(rto_payload, rol_payload, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    from PySide6.QtWidgets import QApplication

    from valueworkbench.ui import theme
    from valueworkbench.ui.comps_page import IFRS_BG, CompsPage
    from valueworkbench.workspace import Peer
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    gaap = build(F.flatten(rol_payload), "0000084839", "ROL")
    rto = build(F.flatten(rto_payload), RTO_CIK, "RENTOKIL", adr_ratio=5)
    page = CompsPage(load_peer=None)
    saved = []
    page.changed.connect(saved.append)
    page.set_subject("ROL", gaap, {"peers": ["CTAS", "RTO"]})
    page.set_subject_market(40.0, None)
    page.cache["CTAS"] = Peer("CTAS", "1", "CTAS", gaap, None)
    page.cache["RTO"] = Peer("RTO", RTO_CIK, "Rentokil", rto, None)
    page.render()
    t = page.g_table
    heads = [t.verticalHeaderItem(i).text() for i in range(t.rowCount())]
    assert heads[:3] == ["ROL  (subject)", "CTAS", "RTO  (IFRS)"]
    assert page.ifrs_box.isChecked() and "1 left out" in page.ifrs_note.text()
    assert t.item(2, 0).background().color().name() == IFRS_BG
    assert "IFRS 16" in t.verticalHeaderItem(2).toolTip() and "Left out" in t.verticalHeaderItem(2).toolTip()
    # stats: only the GAAP peer counts (no price for peers here, so use a margin metric)
    col = [m[1] for m in C.PEER_METRICS].index("ebit_margin")
    gaap_margin = C.peer_row(gaap, None)["ebit_margin"]
    rto_margin = C.peer_row(rto, None)["ebit_margin"]
    median_row = heads.index("Median")
    assert t.item(median_row, col).text() == grid_fmt(gaap_margin)
    prow, _d = page._implied_rows()
    assert all(r["n"] <= 1 for r in prow)
    # turn it off: both peers count, the choice is saved with the company
    page.ifrs_box.setChecked(False)
    assert saved[-1]["ifrs_in_stats"] is True
    assert t.item(median_row, col).text() == grid_fmt((gaap_margin + rto_margin) / 2)
    assert "flagged" in page.ifrs_note.text()
    # history keeps the IFRS row (tinted); the trend median leaves it out when the setting is on
    page.ifrs_box.setChecked(True)
    names = [page.h_table.verticalHeaderItem(i).text() for i in range(page.h_table.rowCount())]
    assert "RTO" in names
    _s, peers = page._trend_inputs(stats_only=True)
    assert list(peers) == ["CTAS"]
    assert "left out of the median" in page.r_summary.text()
    page.wait()


def grid_fmt(v):
    from valueworkbench.ui import grid
    return grid.fmt(v, "%")
