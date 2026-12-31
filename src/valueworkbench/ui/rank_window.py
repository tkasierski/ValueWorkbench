"""RANK window: your saved names side by side (upside, risk-adjusted upside, EPS vs consensus, multiples, track
record). Sort by any column; double-click a ticker to open it; double-click Risk-adj. to enter your scenarios."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..analysis import rank as R
from . import theme

COLS = [  # key, header, kind, tooltip
    ("ticker", "Ticker", "text", "Double-click to open it"),
    ("status", "Status", "text", "Your Journal status"),
    ("price", "Price", "usd", "Latest cached price"),
    ("target", "Price tgt", "usd", "Your price target"),
    ("upside", "Upside", "pct", "Price target / price - 1"),
    ("to_buy", "To buy", "pct", "Buy target / price - 1 (negative = above your buy price)"),
    ("risk_upside", "Risk-adj.", "pct", "Your bear / base / bull prices weighted by your odds, vs price. "
                                       "Double-click to enter them."),
    ("eps_you", "Your NTM EPS", "num", "Model tab, year 1 (next twelve months from the latest filing)"),
    ("eps_cons", "Cons. NTM EPS", "num", "Yahoo consensus, this FY and next, weighted to the next twelve months"),
    ("vs_cons", "You vs cons.", "pct", "Your NTM EPS / consensus - 1; amber at or past 5%"),
    ("pe_now", "P/E now", "x", "Price / consensus NTM EPS"),
    ("pe_target", "P/E at tgt", "x", "Price target / your NTM EPS: the multiple your target asks for"),
    ("multiple_change", "Multiple chg", "pct", "P/E at target / P/E now - 1: how much re-rating your target needs"),
    ("rel_pe", "Rel. P/E", "x", "P/E now / the market P/E you typed above"),
    ("since_at", "Status since", "text", "Date of your latest status change (Journal track record)"),
    ("since_return", "Return since", "pct", "Total return since that status change"),
    ("since_vs_spy", "vs SPY", "pct", "That return minus SPY's over the same days"),
    ("moat", "Moat", "num0", "Your moat score (0-100), once complete"),
    ("mgmt", "Mgmt", "num0", "Your management score (0-100)"),
    ("flags", "Flags", "text", "TOO HARD = you marked it on Where to Care"),
]


class _Item(QTableWidgetItem):
    """Sorts by the number behind the text (blanks last)."""
    def __lt__(self, other):
        a, b = self.data(Qt.UserRole + 2), other.data(Qt.UserRole + 2)
        if a is None or b is None:
            return (a is None) < (b is None) if (a is None) != (b is None) else self.text() < other.text()
        return a < b


def _text(v, kind):
    if v is None or v == "":
        return ""
    if kind == "usd":
        return f"{v:,.2f}"
    if kind == "pct":
        return f"{v * 100:+.1f}%"
    if kind == "x":
        return f"{v:,.1f}x"
    if kind == "num":
        return f"{v:,.2f}"
    if kind == "num0":
        return f"{v:,.0f}"
    return str(v)


class ScenarioDialog(QDialog):
    def __init__(self, ticker: str, body: dict | None, price: float | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{ticker}: your scenarios")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Your price in each case and how likely you think it is. The risk-adjusted value is "
                             "the probability-weighted average." + (f"  Price now ${price:,.2f}." if price else "")))
        g = QGridLayout()
        g.addWidget(QLabel("Price ($)"), 0, 1)
        g.addWidget(QLabel("Probability (%)"), 0, 2)
        self.boxes = {}
        for i, k in enumerate(R.SCENARIOS, 1):
            g.addWidget(QLabel(k.title()), i, 0)
            p, w = QDoubleSpinBox(), QDoubleSpinBox()
            p.setRange(0, 1e7)
            p.setDecimals(2)
            w.setRange(0, 100)
            w.setDecimals(0)
            b = (body or {}).get(k) or {}
            p.setValue(b.get("price") or 0)
            w.setValue(b.get("prob") or 0)
            g.addWidget(p, i, 1)
            g.addWidget(w, i, 2)
            self.boxes[k] = (p, w)
        lay.addLayout(g)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def body(self) -> dict:
        return {k: {"price": p.value() or None, "prob": w.value() or None} for k, (p, w) in self.boxes.items()}


class RankWindow(QWidget):
    open_ticker = Signal(str)

    def __init__(self, store, names, parent=None):
        super().__init__(parent, Qt.Window)
        self.store, self.names = store, names      # names: () -> [(cik, ticker, name)]
        self.setWindowTitle("ValueWorkbench — Rank and review")
        self.mono = theme.mono_font(10)
        self.rows: list[dict] = []
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Market forward P/E (S&P 500, yours):"))
        self.mpe = QDoubleSpinBox()
        self.mpe.setRange(0, 200)
        self.mpe.setDecimals(1)
        self.mpe.setSpecialValueText("not set")
        self.mpe.setToolTip("Type the S&P 500 forward P/E from your source; Rel. P/E divides by it. Saved and synced.")
        g = (store.load_assumptions("_global", "rank") or {})
        self.mpe.setValue(g.get("market_pe") or 0)
        self.mpe.editingFinished.connect(self._mpe_changed)
        top.addWidget(self.mpe)
        top.addStretch()
        b = QPushButton("Refresh")
        b.clicked.connect(self.refresh)
        top.addWidget(b)
        lay.addLayout(top)
        self.table = QTableWidget()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.cellDoubleClicked.connect(self._double)
        lay.addWidget(self.table, 1)
        note = QLabel("Your numbers next to the market's; nothing here ranks a stock for you. Sort by clicking a "
                      "header. Prices are the last ones fetched (Refresh prices in NAMES). Consensus is Yahoo's "
                      "this FY and next.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.FAINT};")
        lay.addWidget(note)

    def _mpe_changed(self):
        v = self.mpe.value() or None
        body = dict(self.store.load_assumptions("_global", "rank") or {})
        if body.get("market_pe") != v:
            body["market_pe"] = v
            self.store.save_assumptions("_global", "rank", body)
            self.refresh()

    def refresh(self):
        g = self.store.load_assumptions("_global", "rank") or {}
        if not self.mpe.hasFocus():
            self.mpe.blockSignals(True)
            self.mpe.setValue(g.get("market_pe") or 0)
            self.mpe.blockSignals(False)
        self.rows = R.rows(self.store, self.names(), g.get("market_pe"))
        t = self.table
        t.setSortingEnabled(False)
        t.clear()
        t.setColumnCount(len(COLS))
        t.setRowCount(len(self.rows))
        t.setHorizontalHeaderLabels([c[1] for c in COLS])
        for j, (_k, _h, _kind, tip) in enumerate(COLS):
            t.horizontalHeaderItem(j).setToolTip(tip)
        for i, r in enumerate(self.rows):
            r["flags"] = "TOO HARD" if r["too_hard"] else ""
            for j, (key, _h, kind, _tip) in enumerate(COLS):
                v = r.get(key)
                it = _Item(_text(v, kind))
                it.setData(Qt.UserRole, r["ticker"])
                it.setData(Qt.UserRole + 2, v if isinstance(v, (int, float)) else (v or None))
                if kind != "text":
                    it.setFont(self.mono)
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if kind == "pct" and isinstance(v, (int, float)):
                    it.setForeground(QBrush(QColor(theme.ACCENT if v >= 0 else theme.RED)))
                if key == "vs_cons" and v is not None and abs(v) >= 0.05:
                    it.setForeground(QBrush(QColor(theme.AMBER)))
                if key == "risk_upside":
                    it.setToolTip(r["risk_note"])
                    it.setBackground(QBrush(QColor("#132131")))
                if key == "since_at" and r.get("since_status"):
                    it.setToolTip(f"Status changed to {r['since_status']}")
                if key == "flags" and v:
                    it.setForeground(QBrush(QColor(theme.AMBER)))
                if key == "ticker":
                    it.setToolTip(r["name"])
                t.setItem(i, j, it)
        t.setSortingEnabled(True)
        theme.fit_columns(t)

    def _double(self, row: int, col: int):
        it = self.table.item(row, 0)
        if it is None:
            return
        ticker = it.data(Qt.UserRole)
        r = next((x for x in self.rows if x["ticker"] == ticker), None)
        if r is None:
            return
        if COLS[col][0] == "risk_upside":
            d = ScenarioDialog(ticker, self.store.load_assumptions(r["cik"], "scenarios"), r["price"], self)
            if d.exec():
                self.store.save_assumptions(r["cik"], "scenarios", d.body())
                self.refresh()
        else:
            self.open_ticker.emit(ticker)
