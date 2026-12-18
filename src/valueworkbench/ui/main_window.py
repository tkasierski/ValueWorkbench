"""Main window: load a company, browse statements at the level of detail you want,
see where any number came from, and override it with a note."""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout, QInputDialog, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QToolBar, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..config import Settings
from ..edgar.taxonomy import STATEMENTS, by_key
from ..export import export_workbook, scale
from ..store import Store
from ..workspace import CompanyData, apply_overrides, load_company

KEY_ROLE = Qt.UserRole
OVERRIDE_BRUSH = QBrush(QColor("#1f4e9c"))
WARN_BRUSH = QBrush(QColor("#fff4ce"))


def fmt(value: float | None, unit: str) -> str:
    if value is None:
        return ""
    v = value / scale(unit)
    return f"{v:,.2f}" if unit == "USD/shares" else f"{v:,.1f}"


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings
        form = QFormLayout(self)
        self.ua = QLineEdit(settings.sec_user_agent)
        self.ua.setPlaceholderText("Your Name your.email@example.com")
        self.leases = QCheckBox("Include operating leases in total debt")
        self.leases.setChecked(settings.include_operating_leases_in_debt)
        self.years = QSpinBox()
        self.years.setRange(3, 30)
        self.years.setValue(settings.history_years)
        form.addRow(QLabel("SEC asks every tool that pulls its data to identify itself with a name and email."))
        form.addRow("SEC User-Agent", self.ua)
        form.addRow("Fiscal years shown", self.years)
        form.addRow(self.leases)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self):
        if "@" not in self.ua.text():
            QMessageBox.warning(self, "Settings", "Please enter a name and an email address.")
            return
        self.settings.sec_user_agent = self.ua.text().strip()
        self.settings.include_operating_leases_in_debt = self.leases.isChecked()
        self.settings.history_years = self.years.value()
        self.settings.save()
        super().accept()


class Loader(QObject):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, ticker: str, settings: Settings, refresh: bool):
        super().__init__()
        self.ticker, self.settings, self.refresh = ticker, settings, refresh

    def run(self):
        try:
            store = Store()  # SQLite connections must stay on the thread that made them
            data = load_company(self.ticker, self.settings, store, refresh=self.refresh)
            store.close()
            self.done.emit(data)
        except Exception as exc:  # shown to the user, not swallowed
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ValueWorkbench")
        self.resize(1400, 850)
        self.settings = Settings.load()
        self.store = Store()
        self.data: CompanyData | None = None
        self.items = by_key()
        self._thread: QThread | None = None

        tb = QToolBar("Main")
        self.addToolBar(tb)
        self.ticker = QLineEdit()
        self.ticker.setPlaceholderText("Ticker or CIK")
        self.ticker.setMaximumWidth(160)
        self.ticker.returnPressed.connect(lambda: self.load(False))
        tb.addWidget(self.ticker)
        for text, slot in [("Load", lambda: self.load(False)), ("Refresh from SEC", lambda: self.load(True)),
                           ("Summary view", self.summary_view), ("Detail view", self.detail_view),
                           ("Show/hide empty lines", self.toggle_empty),
                           ("Export to Excel", self.export), ("Settings", self.open_settings)]:
            act = QAction(text, self)
            act.triggered.connect(slot)
            tb.addAction(act)

        self.tree = QTreeWidget()
        self.tree.setAlternatingRowColors(True)
        self.tree.itemSelectionChanged.connect(self.show_source)
        self.tree.currentItemChanged.connect(lambda *_: self.show_source())
        self.tree.itemClicked.connect(lambda item, col: self.show_source(col))
        self.setCentralWidget(self.tree)

        dock = QDockWidget("Where this number came from", self)
        panel = QWidget()
        lay = QVBoxLayout(panel)
        self.source_text = QPlainTextEdit()
        self.source_text.setReadOnly(True)
        lay.addWidget(self.source_text)
        self.btn_override = QPushButton("Override value...")
        self.btn_override.clicked.connect(self.override)
        self.btn_clear = QPushButton("Clear override")
        self.btn_clear.clicked.connect(self.clear_override)
        lay.addWidget(self.btn_override)
        lay.addWidget(self.btn_clear)
        dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self._col = 1
        self.hide_empty = True

        self.statusBar().showMessage("Enter a ticker to load SEC data.")
        if not self.settings.sec_user_agent:
            self.open_settings()

    # ----- loading -----
    def load(self, refresh: bool):
        text = self.ticker.text().strip()
        if not text:
            return
        if not self.settings.sec_user_agent and not self.open_settings():
            return
        self.statusBar().showMessage(f"Loading {text.upper()} from {'SEC' if refresh else 'cache or SEC'}...")
        self._thread = QThread(self)
        self._loader = Loader(text, self.settings, refresh)
        self._loader.moveToThread(self._thread)
        self._thread.started.connect(self._loader.run)
        self._loader.done.connect(self.on_loaded)
        self._loader.failed.connect(self.on_failed)
        self._loader.done.connect(self._thread.quit)
        self._loader.failed.connect(self._thread.quit)
        self._thread.start()

    def on_failed(self, msg: str):
        self.statusBar().showMessage("Load failed.")
        QMessageBox.critical(self, "Load failed", msg)

    def on_loaded(self, data: CompanyData):
        self.data = data
        self.setWindowTitle(f"ValueWorkbench - {data.name} ({data.ticker})")
        cached = " (from local cache; use Refresh to re-pull)" if data.from_cache else ""
        self.statusBar().showMessage(
            f"{data.name} | CIK {data.cik} | SEC data fetched {data.fetched_at} UTC{cached} | $mm except per share")
        self.populate()

    # ----- statement tree -----
    def populate(self):
        st = self.data.statements
        self.tree.clear()
        self.tree.setColumnCount(len(st.periods) + 1)
        self.tree.setHeaderLabels(["Line"] + [p.label for p in st.periods])
        bold = QFont()
        bold.setBold(True)
        for section, roots in STATEMENTS.items():
            head = QTreeWidgetItem([section])
            head.setFont(0, bold)
            head.setFirstColumnSpanned(True)
            self.tree.addTopLevelItem(head)
            for root in roots:
                self._add(head, root)
            head.setExpanded(True)
        self.apply_empty_filter()
        self.summary_view()

    def _add(self, parent, line):
        st = self.data.statements
        node = QTreeWidgetItem(parent, [line.label])
        node.setData(0, KEY_ROLE, line.key)
        if line.formula:
            node.setToolTip(0, line.note or "Derived line")
        for col, p in enumerate(st.periods, start=1):
            cell = st.cells.get((line.key, p.label))
            if not cell:
                continue
            node.setText(col, fmt(cell.shown, line.unit))
            node.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            if cell.override is not None:
                node.setForeground(col, OVERRIDE_BRUSH)
                f = node.font(col)
                f.setBold(True)
                node.setFont(col, f)
            if cell.warnings:
                node.setBackground(col, WARN_BRUSH)
                node.setToolTip(col, "\n".join(cell.warnings))
        for child in line.children:
            self._add(node, child)
        return node

    def summary_view(self):
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top.setExpanded(True)
            for j in range(top.childCount()):
                top.child(j).setExpanded(False)
        self.tree.resizeColumnToContents(0)

    def detail_view(self):
        self.tree.expandAll()
        self.tree.resizeColumnToContents(0)

    def toggle_empty(self):
        self.hide_empty = not self.hide_empty
        self.apply_empty_filter()

    def apply_empty_filter(self):
        """Hide lines the company never filed (and that have no filed children)."""
        def visit(node) -> bool:
            has_data = any(node.text(c) for c in range(1, self.tree.columnCount()))
            child_data = [visit(node.child(i)) for i in range(node.childCount())]
            keep = has_data or any(child_data) or node.data(0, KEY_ROLE) is None
            node.setHidden(self.hide_empty and not keep)
            return has_data or any(child_data)
        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))
        self.tree.resizeColumnToContents(0)

    # ----- provenance + overrides -----
    def _selected(self):
        item = self.tree.currentItem()
        if not item or not self.data:
            return None, None, None
        key = item.data(0, KEY_ROLE)
        col = self.tree.currentColumn() or self._col
        if not key or col < 1 or col > len(self.data.statements.periods):
            return key, None, None
        period = self.data.statements.periods[col - 1].label
        return key, period, self.data.statements.cells.get((key, period))

    def show_source(self, col: int | None = None):
        if col:
            self._col = col
        key, period, cell = self._selected()
        if not key:
            self.source_text.setPlainText("")
            return
        line = self.items[key]
        lines = [f"{line.label}  [{key}]", f"Period: {period or '(click a number)'}"]
        if line.tags:
            lines.append("Tags tried, in order: " + ", ".join(line.tags))
        if line.note:
            lines.append(line.note)
        if cell:
            lines.append("")
            lines.append(f"Value: {fmt(cell.value, line.unit)}")
            if cell.override is not None:
                lines.append(f"YOUR OVERRIDE: {fmt(cell.override, line.unit)}")
                ov = self.store.current_overrides(self.data.cik).get((key, period))
                if ov:
                    lines.append(f"  note: {ov[1] or '-'}  (set {ov[2]})")
            for s in cell.sources:
                label = self.data.tag_labels.get(s.tag, s.tag)
                span = f"{s.start} to {s.end}" if s.start else f"as of {s.end}"
                lines.append(f"- {s.role}: {s.form} filed {s.filed}, accession {s.accn}")
                lines.append(f"    {s.tag} ({label}), {span}, raw {s.val:,.0f}")
            if cell.derived_from:
                lines.append("Derived from: " + ", ".join(self.items[k].label for k in cell.derived_from))
            for w in cell.warnings:
                lines.append(f"! {w}")
        self.source_text.setPlainText("\n".join(lines))

    def override(self):
        key, period, cell = self._selected()
        if not cell:
            return
        line = self.items[key]
        unit_note = "$ per share" if line.unit == "USD/shares" else "$mm (shares in mm)"
        current = (cell.shown or 0) / scale(line.unit)
        value, ok = QInputDialog.getDouble(self, "Override", f"{line.label}, {period} in {unit_note}:", current, -1e12, 1e12, 3)
        if not ok:
            return
        note, ok = QInputDialog.getText(self, "Override", "Why? (saved with the override)")
        if not ok:
            return
        self.store.set_override(self.data.cik, key, period, value * scale(line.unit), note)
        self.reapply()

    def clear_override(self):
        key, period, cell = self._selected()
        if cell and cell.override is not None:
            self.store.set_override(self.data.cik, key, period, None, "cleared")
            self.reapply()

    def reapply(self):
        for cell in self.data.statements.cells.values():
            cell.override = None
        apply_overrides(self.data.statements, self.store.current_overrides(self.data.cik))
        self.populate()
        self.show_source()

    # ----- misc -----
    def export(self):
        if not self.data:
            return
        default = f"{self.data.ticker or self.data.cik}_edgar.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "Export to Excel", default, "Excel (*.xlsx)")
        if path:
            export_workbook(self.data, path)
            self.statusBar().showMessage(f"Exported {path}")

    def open_settings(self) -> bool:
        ok = SettingsDialog(self.settings, self).exec() == QDialog.Accepted
        if ok and self.data:
            self.statusBar().showMessage("Settings saved. Reload to apply.")
        return ok
