"""Excel book: Where to Care, Reverse DCF, Comps implied value, Valuation Summary and the Model's per-share /
consensus block as live formulas. Structure is checked always; values are checked after a LibreOffice
recalculation when soffice is installed."""
from __future__ import annotations

import math
import shutil
import subprocess

import pytest

from valueworkbench.analysis import buffett as B
from valueworkbench.analysis import comps as C
from valueworkbench.analysis import dcf
from valueworkbench.analysis import reverse_dcf as RD
from valueworkbench.analysis import valuation_summary as V
from valueworkbench.analysis import where_to_care as W
from valueworkbench.config import Settings
from valueworkbench.edgar.client import RawFacts
from valueworkbench.excel_book import export_full, window_context
from valueworkbench.store import Store
from valueworkbench.workspace import load_company

openpyxl = pytest.importorskip("openpyxl")


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def lookup(self, text):
        return "0000084839", "ROL", "ROLLINS INC"

    def company_facts(self, cik, refresh=False):
        return RawFacts(cik, self.payload, "2026-12-18T03:00:00+00:00", "test://rol", "sha", False)


PEERS = [("AAA", {"ev_rev": 4.0, "ev_ebitda": 18.0, "ev_ebit": 22.0, "ev_fcff": 25.0, "pe": 30.0, "pb": 9.0, "pfcf": 28.0,
                  "accounting": "US GAAP"}),
         ("BBB", {"ev_rev": 6.0, "ev_ebitda": 24.0, "ev_ebit": 28.0, "ev_fcff": None, "pe": 40.0, "pb": 12.0, "pfcf": 35.0,
                  "accounting": "US GAAP"}),
         ("CCC", {"ev_rev": 5.0, "ev_ebitda": 20.0, "ev_ebit": 25.0, "ev_fcff": 30.0, "pe": 35.0, "pb": 15.0, "pfcf": 31.0,
                  "accounting": "US GAAP"}),
         ("RTO", {"ev_rev": 2.0, "ev_ebitda": 9.0, "ev_ebit": 15.0, "ev_fcff": 12.0, "pe": 18.0, "pb": 3.0, "pfcf": 14.0,
                  "accounting": "IFRS", "_out": True})]


@pytest.fixture
def book(tmp_path, monkeypatch, rol_payload):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    store = Store(tmp_path / "w.db")
    data = load_company("ROL", Settings(sec_user_agent="Test test@example.com"), store,
                        client=FakeClient(rol_payload), filings_fetcher=False)
    st = data.statements
    price = 40.0
    ma = dcf.ModelAssumptions(price=price, margin_by_year={"3": 0.21}, overrides={"share_change": -0.01})
    mres = dcf.compute(st, ma)
    ba = B.BuffettAssumptions(price=price, maint_method="da")   # the synthetic filings have no net PP&E
    bres = B.compute(st, ba)
    win = W.WtcInputs(eps_mode="ltm", materiality=0.05)
    wres = W.compute(st, win, None, None, mres.capital["ke"])
    a = RD.anchors(mres, None, None)
    rin = RD.RdcfInputs(target="H", g2=0.07)
    sol = RD.solve(a, rin)
    sset = C.CompsSet(peers=[t for t, _ in PEERS], stat="median", excluded=["ev_rev"])
    keep = [r for _t, r in PEERS if not r.get("_out")]
    stats = C.peer_stats(keep, C.IMPLIED)
    imp = C.implied(st, {k: stats[k]["median"] for k in C.IMPLIED}, price)
    state = V.from_body({"weights": {"buffett": 40, "model": 40, "comps": 20, "own": 0}, "mos": 0.25})
    fys = [p for p in st.periods if p.kind == "FY"]
    mine = dcf.fiscal_years(mres, fys[-1].label, fys[-1].end.date())
    cons = {mine[0]["label"]: {"eps": mine[0]["eps"] * 1.10, "revenue": mine[0]["revenue"] * 0.99}}
    ctx = {"buffett_a": ba, "buffett_res": bres, "model_a": ma, "model_res": mres,
           "wtc_inputs": win, "wtc_res": wres, "rdcf_a": a, "rdcf_inputs": rin, "rdcf_sol": sol,
           "comps_rows": [("ROL", "subject", {})] + [(t, "peer", r) for t, r in PEERS], "comps_set": sset,
           "comps_implied": imp, "summary_state": state, "summary_price": price,
           "consensus_rows": dcf.consensus_vs(mine, cons, 0.05), "materiality": 0.05,
           "bodies": {"Where to Care": ("Where to Care", win.body())}}
    path = export_full(tmp_path / "rol.xlsx", data, ctx)
    return {"path": path, "tmp": tmp_path, "st": st, "mres": mres, "bres": bres, "wres": wres, "a": a, "sol": sol,
            "imp": imp, "sset": sset, "state": state, "price": price, "mine": mine, "cons": cons}


def _rows(ws, label, col, start=1):
    for row in ws.iter_rows(min_row=start):
        if row[0].value == label:
            return ws.cell(row=row[0].row, column=col)
    raise AssertionError(f"{label!r} not on {ws.title}")


def _start(ws, label):
    return next(r[0].row for r in ws.iter_rows() if r[0].value == label)


def test_new_sheets_are_formulas(book):
    wb = openpyxl.load_workbook(book["path"])
    for name in ("Where to Care", "Reverse DCF", "Comps", "Valuation Summary", "Model (DCF)"):
        assert name in wb.sheetnames
    wtc = wb["Where to Care"]
    assert str(_rows(wtc, "Revenue: volume", 3).value).startswith("=")
    assert "Financials!" in _rows(wtc, "LTM operating costs (revenue - EBIT)", 2).value
    assert _rows(wtc, "eps_mode", 2, _start(wtc, "YOUR SAVED WORK")).value == "ltm"    # saved work below
    rd = wb["Reverse DCF"]
    assert _rows(rd, "Advantage period, years (H)", 2).value == pytest.approx(book["sol"]["value"])
    assert "'Model (DCF)'!" in _rows(rd, "WACC", 2).value
    assert "Goal Seek" in " ".join(str(c.value) for row in rd.iter_rows() for c in row if c.value)
    cp = wb["Comps"]
    s0 = _start(cp, "IMPLIED VALUE (live formulas)")
    stat = _rows(cp, "Your statistic", 4, s0).value
    assert "MEDIAN(" in stat and "PERCENTILE(" in stat and "AVERAGE(" in stat
    assert _rows(cp, "RTO", 2, s0).value == 0 and _rows(cp, "AAA", 2, s0).value == 1     # IFRS left out
    assert _rows(cp, "EV / revenue", 10, s0).value == 0                                # excluded from blend
    sm = wb["Valuation Summary"]
    assert _rows(sm, "Buffett Style", 2).value.startswith("='Buffett Style'!")
    assert "'Model (DCF)'!" in _rows(sm, "DCF model", 2).value
    assert "Comps!" in _rows(sm, "Comps (peer median multiples)", 2).value
    m = wb["Model (DCF)"]
    p0 = _start(m, "PER SHARE (to compare with consensus)")
    assert str(_rows(m, "EPS", 3, p0).value).startswith("=")
    assert m.conditional_formatting, "amber flag on the consensus differences"


def test_window_context_tolerates_missing_pages():
    class Empty:
        pass
    assert window_context(Empty()) == {}


def test_export_without_live_keys(book, tmp_path, rol_payload):
    """Old context (no live-page keys): everything is rebuilt from the saved bodies and still exports."""
    store = Store(tmp_path / "w2.db")
    data = load_company("ROL", Settings(sec_user_agent="Test test@example.com"), store,
                        client=FakeClient(rol_payload), filings_fetcher=False)
    ma = dcf.ModelAssumptions(price=40.0)
    ctx = {"model_a": ma, "model_res": dcf.compute(data.statements, ma), "rdcf": {"target": "g2"},
           "bodies": {"Where to Care": ("Where to Care", {"materiality": 0.04, "eps_mode": "ltm"})}}
    wb = openpyxl.load_workbook(export_full(tmp_path / "old.xlsx", data, ctx))
    assert _rows(wb["Reverse DCF"], "Solve for (H / g2 / m2 / g_term)", 2).value == "g2"
    assert _rows(wb["Where to Care"], "Materiality (EPS move that matters)", 2).value == 0.04
    assert "Valuation Summary" in wb.sheetnames


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_recalculated_values_match_the_app(book):
    out = book["tmp"] / "recalc"
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(out), str(book["path"])],
                   check=True, capture_output=True, timeout=180)
    wb = openpyxl.load_workbook(out / "rol.xlsx", data_only=True)
    approx = lambda v: pytest.approx(v, rel=1e-6, abs=1e-9)

    # Where to Care
    ws = wb["Where to Care"]
    for x in book["wres"].rows:
        if x["line"] == "Tax rate":
            r = next(r[0].row for r in ws.iter_rows() if r[0].value == "Tax rate" and r[1].value == "O")
            assert ws.cell(row=r, column=3).value == approx(x["threshold"])
            continue
        assert _rows(ws, x["line"], 3).value == approx(x["threshold"] / 1e6)
        if x["pct"] is not None:
            assert _rows(ws, x["line"], 5).value == approx(x["pct"])

    # Reverse DCF: the solved H reproduces the price
    a, sol = book["a"], book["sol"]
    q = sol["params"]
    lo = math.floor(q["H"])
    e0, e1 = RD.project(a, dict(q, H=lo))["ev"], RD.project(a, dict(q, H=lo + 1))["ev"]
    ev = e0 + (e1 - e0) * (q["H"] - lo)
    ws = wb["Reverse DCF"]
    assert _rows(ws, "Enterprise value at your inputs ($mm)", 2).value == approx(ev / 1e6)
    assert _rows(ws, "Implied value per share", 2).value == approx((ev - a["debt"] + a["cash"]) / a["shares"])
    if sol["status"] == "ok":
        assert _rows(ws, "Implied value per share", 2).value == pytest.approx(book["price"], rel=1e-5)

    # Comps
    ws = wb["Comps"]
    s0 = _start(ws, "IMPLIED VALUE (live formulas)")
    names = {m[1]: m[0] for m in C.PEER_METRICS}
    for x in book["imp"]:
        cell = _rows(ws, names[x["key"]], 8, s0)
        assert (cell.value in (None, "")) if x["per_share"] is None else cell.value == approx(x["per_share"])
    bl = C.blended(book["imp"], book["sset"].excluded)
    assert _rows(ws, "Blend: median of the multiples you include", 2, s0).value == approx(bl["median"])
    assert _rows(ws, "Blend: average", 2, s0).value == approx(bl["mean"])

    # Model per-share rows and the consensus block
    ws = wb["Model (DCF)"]
    p0 = _start(ws, "PER SHARE (to compare with consensus)")
    fc = [r for r in book["mres"].forecast if r.get("t")]
    eps_row = _rows(ws, "EPS", 3, p0).row
    for t in range(10):
        assert ws.cell(row=eps_row, column=3 + t).value == approx(fc[t]["eps"])
    c0 = _start(ws, "YOUR MODEL BY FISCAL YEAR vs CONSENSUS")
    er = _rows(ws, "EPS, yours", 3, c0).row
    for i, m in enumerate(book["mine"]):
        assert ws.cell(row=er, column=3 + i).value == approx(m["eps"])
    lab0 = book["mine"][0]["label"]
    assert ws.cell(row=er + 2, column=3).value == approx(1 / 1.10 - 1)
    assert ws.cell(row=er + 1, column=4).value is None          # no consensus typed: blank for you
    assert book["cons"][lab0]["eps"] == pytest.approx(ws.cell(row=er + 1, column=3).value)

    # Valuation summary: live links reproduce the blend
    ws = wb["Valuation Summary"]
    vals = {"buffett": book["bres"].value_per_share, "model": book["mres"].valuation["value_per_share"],
            "comps": V.comps_value([x for x in book["imp"] if x["key"] not in book["sset"].excluded]), "own": None}
    r = V.blend(vals, book["state"]["weights"])
    assert _rows(ws, "Blended value per share", 2).value == approx(r["value"])
    assert _rows(ws, "Buy price (after your margin of safety)", 2).value == approx(r["value"] * 0.75)
    assert book["bres"].value_per_share is not None
    assert _rows(ws, "Your own value", 7).value in (None, "")
