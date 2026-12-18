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
    win.on_loaded(load_company("ROL", s, store, client=client, filings_fetcher=False))
    assert win.tree.topLevelItemCount() == 4
    assert win.tree.headerItem().text(win.tree.columnCount() - 1) == "LTM Sep-2026"
    win.detail_view()
    if os.environ.get("VWB_SCREENSHOT"):
        win.resize(1500, 900)
        win.grab().save(os.environ["VWB_SCREENSHOT"])
    win.close()
