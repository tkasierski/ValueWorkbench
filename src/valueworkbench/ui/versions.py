"""VERSIONS panel: every set of choices you've made on a name, by date.

Your choices save automatically as you go; this list shows your named versions plus the
last state of each day you worked on the name. Open one to make it current again (the
state you're leaving is kept in the history, so nothing is lost).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from . import theme


class VersionsPanel(QWidget):
    save_requested = Signal(str)     # note
    open_requested = Signal(dict)    # body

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
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.doubleClicked.connect(lambda *_: self._open())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        b1 = QPushButton("Save version…")
        b1.clicked.connect(self._save)
        b2 = QPushButton("Open selected")
        b2.clicked.connect(self._open)
        row.addWidget(b1)
        row.addWidget(b2)
        lay.addLayout(row)
        self.bodies: list[dict] = []

    def set_versions(self, versions: list[tuple[str, str, dict]]):
        self.bodies = []
        self.table.setRowCount(len(versions))
        mono = theme.mono_font(9)
        for i, (kind, when, body) in enumerate(versions):
            res = body.get("_result") or {}
            v, p = res.get("value_per_share"), res.get("price")
            cells = [when[:16].replace("T", " "),
                     body.get("_version_note", "") if kind == "saved" else "auto (last of the day)",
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

    def _save(self):
        note, ok = QInputDialog.getText(self, "Save version", "Note (e.g. 'base case after Q3 call'):")
        if ok:
            self.save_requested.emit(note.strip())

    def _open(self):
        i = self.table.currentRow()
        if 0 <= i < len(self.bodies):
            body = {k: v for k, v in self.bodies[i].items() if k not in ("_version_note",)}
            self.open_requested.emit(body)
