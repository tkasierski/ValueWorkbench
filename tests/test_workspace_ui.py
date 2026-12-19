import os

import pytest

from valueworkbench.config import Settings
from valueworkbench.edgar.client import RawFacts
from valueworkbench.export import export_workbook
from valueworkbench.store import Store
from valueworkbench.workspace import load_company


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def lookup(self, text):
        return "0000084839", "ROL", "ROLLINS INC"

    def company_facts(self, cik, refresh=False):
        return RawFacts(cik, self.payload, "2026-12-18T03:00:00+00:00", "test://rol", "sha", False)


@pytest.fixture
def env(tmp_path, monkeypatch, rol_payload):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    store = Store(tmp_path / "w.db")
    s = Settings(sec_user_agent="Test test@example.com")
    return store, s, FakeClient(rol_payload)


def test_load_override_export(env, tmp_path):
    store, s, client = env
    store.set_override("0000084839", "Capex", "FY2025", 50e6, "test")
    data = load_company("ROL", s, store, client=client, filings_fetcher=False)
    assert data.statements.value("Capex", "FY2025") == 50e6
    assert data.statements.cells[("Capex", "FY2025")].value == pytest.approx(28_086_000)
    out = export_workbook(data, tmp_path / "rol.xlsx")
    import openpyxl
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Info", "Statements", "EDGAR_Raw", "Sources"]
    assert wb["EDGAR_Raw"]["A1"].value == "LineItem"


def test_window_populates(env, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from valueworkbench.ui.main_window import MainWindow

    store, s, client = env
    s.save()
    from valueworkbench.ui import theme

    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    win = MainWindow()
    store = win.store
    win.on_loaded(load_company("ROL", s, store, client=client, filings_fetcher=False))
    assert win.tree.topLevelItemCount() == 4
    assert win.tree.headerItem().text(win.tree.columnCount() - 1) == "LTM Sep-2026"
    assert [win.tabs.tabText(i) for i in range(win.tabs.count())][:7] == \
        ["OVERVIEW", "SEGMENTS", "MOAT", "MANAGEMENT", "OWNERSHIP", "WHERE TO CARE", "CRITICAL FACTORS"]
    # grouped navigation: only the current group's tabs are visible; opening a page switches group
    vis = [win.tabs.tabText(i) for i in range(win.tabs.count()) if win.tabs.isTabVisible(i)]
    assert vis == ["OVERVIEW", "SEGMENTS", "MOAT", "MANAGEMENT", "OWNERSHIP"]
    win.tabs.setCurrentIndex([win.tabs.tabText(i) for i in range(win.tabs.count())].index("JOURNAL"))
    assert win.group_buttons["RECORD"].isChecked() and not win.tabs.isTabVisible(0)
    win.show_group("BUSINESS")
    win.show_group("RECORD")
    assert win.tabs.tabText(win.tabs.currentIndex()) == "JOURNAL"     # remembers the last page per group
    assert win.watch.table.rowCount() == 1 and win.watch.table.item(0, 0).text() == "ROL"
    # model: an override saves per company; a named version can be reopened
    assert win.model.result is not None
    win.model.a.overrides["growth_y1"] = 0.07
    win.model.recompute(save=True)
    assert store.load_assumptions("0000084839", "model")["overrides"]["growth_y1"] == 0.07
    # base rates: the Model's 5y revenue CAGR is placed in the shipped SEC reference class
    from valueworkbench.analysis import base_rates as BR
    if BR.DATA_FILE.exists():
        win.tabs.setCurrentIndex([win.tabs.tabText(i) for i in range(win.tabs.count())].index("BASE RATES"))
        win.base_rates.refresh()
        rows = [win.base_rates.marks_t.verticalHeaderItem(i).text() for i in range(win.base_rates.marks_t.rowCount())]
        assert "Your Model" in rows and win.base_rates.headline.text().startswith("Median 5-year revenue CAGR")
        win.base_rates.mine.setText("12")
        win.base_rates.mine.editingFinished.emit()
        assert store.load_assumptions("0000084839", "base_rates")["mine"]["sales_5"] == 0.12
    win._save_version("model", "base case")
    win.model.a.overrides["growth_y1"] = 0.02
    win.model.recompute(save=True)
    saved = [b for k, _, b in store.versions("0000084839", "model") if k == "saved"][0]
    win._open_version("model", saved)
    assert win.model.a.overrides["growth_y1"] == 0.07
    assert win.moat.table.rowCount() > 0
    assert "fiscal years" in win.moat.hit.text()
    # new tabs render without market data
    assert win.ratios.r_table.rowCount() > 0 and win.ratios.s_table.rowCount() > 0
    assert win.summary.m_table.rowCount() > 0
    # comps: peer list saved for this company; transactions computed
    from valueworkbench.workspace import Peer
    win.comps.load_peer = lambda t: Peer(t, "1", t + " INC", win.data.statements, None)
    win.comps._add_list(["ctas", "ecl"])
    assert store.load_assumptions("0000084839", "comps")["peers"] == ["CTAS", "ECL"]
    win.comps.wait()
    for _ in range(50):
        app.processEvents()
        if len(win.comps.cache) == 2:
            break
    win.comps._peer_loaded(Peer("CTAS", "1", "CTAS INC", win.data.statements, None))
    assert win.comps.g_table.rowCount() == 3 + 5   # subject + 2 peers + stats
    win.comps._add_txn()
    win.comps.t_table.item(0, 3).setText("1000")
    win.comps.t_table.item(0, 4).setText("250")
    assert store.load_assumptions("0000084839", "comps")["transactions"][0]["ev"] == "1000"
    assert win.comps.t_table.item(0, 8).text() == "4.00x"
    win.t_buy.setValue(10.0)
    win._save_targets()
    assert store.load_assumptions("0000084839", "targets")["buy_target"] == 10.0
    # full Excel book: every tab, live formulas pointing at Financials
    from valueworkbench.excel_book import export_full
    import openpyxl
    book = openpyxl.load_workbook(export_full(store.root / "book.xlsx" if hasattr(store, "root") else
                                              os.path.join(os.environ["VALUEWORKBENCH_HOME"], "book.xlsx"),
                                              win.data, win.export_context()))
    for sheet in ("Financials", "Buffett Style", "Model (DCF)", "Ratios", "Theoretical Loss", "Comps", "Targets", "EDGAR_Raw"):
        assert sheet in book.sheetnames
    formulas = [c.value for row in book["Buffett Style"].iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    assert len(formulas) > 50 and any("Financials!" in f for f in formulas)
    assert any(isinstance(c.value, str) and "WACC" in c.value for row in book["Model (DCF)"].iter_rows() for c in row)
    # panels: hide one, close, reopen: layout is remembered; reset brings it back
    from valueworkbench.ui.panels import layout_settings
    risk = [d for d in win.overview.panels if d.objectName() == "overview.risk"][0]
    win.show()
    risk.hide()
    win.close()
    assert layout_settings().value("overview") is not None
    win2 = MainWindow()
    win2.show()
    assert not [d for d in win2.overview.panels if d.objectName() == "overview.risk"][0].isVisible()
    win2.reset_layout()
    assert [d for d in win2.overview.panels if d.objectName() == "overview.risk"][0].isVisible()
    win2.close()
    win.detail_view()
    if os.environ.get("VWB_SCREENSHOT"):
        win.resize(1500, 900)
        win.grab().save(os.environ["VWB_SCREENSHOT"])
    win.close()
