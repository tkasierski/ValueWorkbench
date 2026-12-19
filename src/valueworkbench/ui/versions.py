"""VERSIONS panel: every set of choices you've made on a name, by date.

Your choices save automatically as you go; this list shows your named versions plus the
last state of each day you worked on the name. Open one to make it current again (the
state you're leaving is kept in the history, so nothing is lost). Delete removes past versions
you no longer want (after a confirmation); the current working copy can't be deleted.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from . import theme


class VersionsPanel(QWidget):
    save_requested = Signal(str)     # note
    open_requested = Signal(dict)    # body
    delete_requested = Signal(list)  # store row ids (assumptions.id) to delete

    def __init__(self, value_label: str = "Value / sh", value_fmt: str = "${:,.2f}", show_price: bool = True):
        super().__init__()
        self.value_fmt, self.show_price = value_fmt, show_price
        self.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["When", "Version", value_label, "Price"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.doubleClicked.connect(lambda *_: self._open())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        b1 = QPushButton("Save version…")
        b1.setToolTip("Save the current choices as a named version")
        b1.clicked.connect(self._save)
        b2 = QPushButton("Open")
        b2.setToolTip("Make the selected version current (your present state stays in the history)")
        b2.clicked.connect(self._open)
        self.delete_btn = QPushButton("Delete…")
        self.delete_btn.setToolTip("Delete the selected past versions (Ctrl/Shift-click to pick several). "
                                   "The current working copy is never deleted.")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._delete)
        for b in (b1, b2, self.delete_btn):
            b.setMinimumWidth(b.fontMetrics().horizontalAdvance(b.text()) + 24)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.table.itemSelectionChanged.connect(self._update_delete_btn)
        self.bodies: list[dict] = []

    def _selected_rows(self) -> list[int]:
        return sorted({ix.row() for ix in self.table.selectionModel().selectedRows()})

    def _deletable(self, i: int) -> bool:
        return 0 <= i < len(self.bodies) and not self.bodies[i].get("_current") \
            and bool(self.bodies[i].get("_version_ids"))

    def _update_delete_btn(self):
        self.delete_btn.setEnabled(any(self._deletable(i) for i in self._selected_rows()))

    def set_versions(self, versions: list[tuple[str, str, dict]]):
        self.bodies = []
        self.table.setRowCount(len(versions))
        mono = theme.mono_font(9)
        for i, (kind, when, body) in enumerate(versions):
            res = body.get("_result") or {}
            v, p = res.get("value_per_share"), res.get("price")
            cells = [when[:16].replace("T", " "),
                     body.get("_version_note", "") if kind == "saved" else
                     ("current (working copy)" if body.get("_current") else "auto (last of the day)"),
                     self.value_fmt.format(v) if v is not None else "",
                     f"${p:,.2f}" if p and self.show_price else ""]
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if j != 1:
                    it.setFont(mono)
                if kind == "auto":
                    it.setForeground(QColor(theme.MUTED))
                if j >= 2:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, j, it)
            self.bodies.append(body)
        self.table.clearSelection()
        self._update_delete_btn()

    def _save(self):
        note, ok = QInputDialog.getText(self, "Save version", "Note (e.g. 'base case after Q3 call'):")
        if ok:
            self.save_requested.emit(note.strip())

    def _open(self):
        i = self.table.currentRow()
        if 0 <= i < len(self.bodies):
            body = {k: v for k, v in self.bodies[i].items()
                    if k not in ("_version_note", "_version_ids", "_current")}
            self.open_requested.emit(body)

    def _delete(self):
        rows = [i for i in self._selected_rows() if self._deletable(i)]
        if not rows:
            return
        n = len(rows)
        skipped = len(self._selected_rows()) - n
        msg = (f"Delete {n} version{'s' if n != 1 else ''}? This can't be undone.")
        if skipped:
            msg += "\n\nThe current working copy is selected too; it will be kept."
        if not self.confirm_delete(msg):
            return
        ids = [vid for i in rows for vid in self.bodies[i].get("_version_ids", [])]
        self.delete_requested.emit(ids)

    def confirm_delete(self, msg: str) -> bool:
        """Ask before deleting (overridable in tests)."""
        box = QMessageBox(QMessageBox.Warning, "Delete versions", msg,
                          QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText("Delete")
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Yes
