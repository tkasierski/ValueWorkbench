"""NAMES panel: the companies you saved, one click to reopen them.

All work on a name (overrides, mappings, assumptions, notes, targets) lives in the
local database keyed by CIK, so reopening a name brings everything back. The list
shows your price target and buy target next to the last price, and lights up a
name when the price is at or below your buy target. An amber "● 10-Q" after a ticker
means a filing came out after you last saved some of your work on it (staleness_chip.py).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLineEdit, QMenu, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .. import market
from . import theme

COLS = ["Ticker", "Last", "To buy", "Upside"]


def status(price: float | None, buy: float | None, target: float | None) -> dict:
    """Distances from the price to your targets. to_buy < 0 means it's above your buy price."""
    out = {"to_buy": None, "upside": None, "at_buy": False}
    if price:
        if buy:
            out["to_buy"] = buy / price - 1
            out["at_buy"] = price <= buy
        if target:
            out["upside"] = target / price - 1
    return out


class Watchlist(QWidget):
    open_ticker = Signal(str)
    refresh_prices = Signal()
    save_current = Signal()
    saved_changed = Signal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.mono = theme.mono_font(9)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter names")
        self.filter.textChanged.connect(self.reload)
        lay.addWidget(self.filter)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setDefaultSectionSize(26)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(False)
        h.setMinimumSectionSize(40)
        self.table.cellClicked.connect(self._clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.save_btn = QPushButton("+ Add to Names")
        self.save_btn.setToolTip("Add the company you have open to this list. (Your work saves on its own; "
                                 "click Saved at the top to check.)")
        self.save_btn.clicked.connect(self.save_current.emit)
        row.addWidget(self.save_btn)
        b = QPushButton("Refresh prices")
        b.clicked.connect(self.refresh_prices.emit)
        row.addWidget(b)
        lay.addLayout(row)
        self.current = None
        self.stale = {}             # cik -> staleness.Staleness, set by the header chip's watcher
        self._migrate()

    def tickers(self) -> list[str]:
        return [t for cik, t, _n, _u in self.store.companies() if t and self.is_saved(cik)]

    def is_saved(self, cik: str) -> bool:
        """Saved names stay in the list; a company you only looked up does not."""
        w = self.store.load_assumptions(cik, "watch") or {}
        return bool(w.get("saved", False))

    def _migrate(self):
        """Names listed before the Save button existed stay saved (unless you had hidden them)."""
        if self.store.load_assumptions("_global", "watch_migrated"):
            return
        for cik, *_ in self.store.companies():
            w = self.store.load_assumptions(cik, "watch")
            if w is None or "saved" not in w:
                self.store.save_assumptions(cik, "watch", {"saved": not (w or {}).get("hidden", False)})
        self.store.save_assumptions("_global", "watch_migrated", {"done": True})

    def set_saved(self, cik: str, on: bool):
        self.store.save_assumptions(cik, "watch", {"saved": on})
        self.reload()
        self.saved_changed.emit()

    def set_stale(self, marks: dict):
        if marks != self.stale:
            self.stale = dict(marks)
            self.reload()

    def _hidden(self, cik: str) -> bool:
        return not self.is_saved(cik)

    def reload(self, *_):
        f = self.filter.text().strip().upper()
        rows = []
        for cik, ticker, name, _u in self.store.companies():
            if self._hidden(cik) and cik != self.current:
                continue
            if f and f not in (ticker or "").upper() and f not in (name or "").upper():
                continue
            t = self.store.load_assumptions(cik, "targets") or {}
            md = market.cached(ticker) if ticker else None
            rows.append((cik, ticker or cik, name, md.price if md else None, t.get("buy_target"), t.get("price_target")))
        self.table.setRowCount(len(rows))
        self.save_btn.setEnabled(bool(self.current) and not self.is_saved(self.current))
        for i, (cik, ticker, name, price, buy, target) in enumerate(rows):
            unsaved = not self.is_saved(cik)
            s = status(price, buy, target)
            st = self.stale.get(cik)
            cells = [f"{ticker}  ●{st.marker()}" if st else ticker, f"{price:,.2f}" if price else "",
                     f"{s['to_buy'] * 100:+.0f}%" if s["to_buy"] is not None else "",
                     f"{s['upside'] * 100:+.0f}%" if s["upside"] is not None else ""]
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setFont(self.mono)
                it.setData(Qt.UserRole, cik)
                it.setData(Qt.UserRole + 1, ticker)
                it.setToolTip(f"{name}\nBuy target: {f'${buy:,.2f}' if buy else 'not set'}"
                              f"\nPrice target: {f'${target:,.2f}' if target else 'not set'}")
                if j:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if j == 0:
                    it.setForeground(QBrush(QColor(theme.FAINT if unsaved else theme.TEXT)))
                if unsaved:
                    f = it.font()
                    f.setItalic(True)
                    it.setFont(f)
                    it.setToolTip("Open now but not saved: click + Add to Names (or ☆ in the header) to keep it here")
                if j == 0 and st:
                    it.setForeground(QBrush(QColor(theme.AMBER)))
                    it.setToolTip(it.toolTip() + "\n\n" + st.summary())
                if s["at_buy"]:
                    it.setBackground(QBrush(QColor(theme.ACCENT_DIM)))
                    it.setToolTip(it.toolTip() + "\nAt or below your buy target")
                elif j in (2, 3) and text:
                    it.setForeground(QBrush(QColor(theme.MUTED)))
                self.table.setItem(i, j, it)
            if cik == self.current:
                self.table.selectRow(i)
        self.fit()

    def fit(self):
        """Columns sized to their bold headers; the panel is made wide enough to show all four."""
        theme.fit_columns(self.table, extra=16)
        need = sum(self.table.columnWidth(c) for c in range(self.table.columnCount())) + 24
        self.table.setMinimumWidth(need)
        self.setMinimumWidth(need + 14)

    def _clicked(self, row: int, _col: int):
        it = self.table.item(row, 0)
        if it and it.data(Qt.UserRole) != self.current:
            self.open_ticker.emit(it.data(Qt.UserRole + 1) or it.text())

    def _menu(self, pos):
        it = self.table.itemAt(pos)
        if not it:
            return
        cik = it.data(Qt.UserRole)
        hidden = self._hidden(cik)
        m = QMenu(self)
        act = m.addAction("Save to this list" if hidden else "Remove from list (keeps your work)")
        if m.exec(self.table.viewport().mapToGlobal(pos)) == act:
            self.set_saved(cik, hidden)
