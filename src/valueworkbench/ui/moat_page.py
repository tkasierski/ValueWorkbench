"""MOAT tab. For now: the quantitative evidence (returns on capital through time).

The scorecard itself is yours to fill in; it comes next.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QAbstractItemView, QLabel, QTableWidget, QTableWidgetItem

from ..analysis import returns
from . import theme
from .buffett_page import card
from .panels import PanelPage

ROWS = [
    ("Net margin (NI / revenue)", "net_margin", "%"),
    ("Asset turnover (rev / avg assets)", "asset_turnover", "x"),
    ("Equity multiplier (avg assets / avg equity)", "equity_multiplier", "x"),
    ("ROE = margin x turnover x multiplier", "roe", "%"),
    ("ROE on beginning equity", "roe_begin", "%"),
    ("Cost of equity (Model)", "ke", "%"),
    ("ROE - cost of equity", "roe_spread", "s"),
    ("Residual income ($mm)", "ri", "$"),
    ("ROIC (NOPAT / beginning IC)", "roic", "%"),
    ("WACC (Model)", "wacc", "%"),
    ("ROIC - WACC", "roic_spread", "s"),
    ("ROIC on owner earnings (Buffett Style)", "oe_roic", "%"),
]


class MoatPage(PanelPage):
    page_key = "moat"

    def __init__(self):
        super().__init__()
        rc, rl = card()
        self.table = QTableWidget()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                  f"border: none; padding: 0px 6px; font-weight: 400; }}")
        self.table.horizontalScrollBar().rangeChanged.connect(
            lambda _lo, hi: self.table.horizontalScrollBar().setValue(hi))
        self.verdict = QLabel("")
        self.verdict.setWordWrap(True)
        self.verdict.setStyleSheet(f"color: {theme.TEXT}; background: transparent; font-weight: 600;")
        rl.addWidget(self.verdict)
        rl.addWidget(self.table, 1)
        note = QLabel("What the business has earned on the capital it uses. Returns persistently above the cost of "
                      "capital are evidence of a moat; whether they can last is the qualitative question. "
                      "Cost of equity and WACC come from your Model tab; green = above, red = below.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        rl.addWidget(note)
        p = self.add_panel("returns", "VALUE CREATION  ·  DUPONT, RESIDUAL INCOME, ROIC vs WACC", rc, Qt.LeftDockWidgetArea)
        sc, sl = card()
        t = QLabel("Your moat scorecard goes here: sources of advantage, evidence for and against, durability. "
                   "You fill it in; nothing is scored automatically. We'll build it out next.")
        t.setWordWrap(True)
        t.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        sl.addWidget(t)
        sl.addStretch()
        self.add_panel("scorecard", "SCORECARD", sc, below=p)
        self.finish_layout()

    def set_data(self, statements, model_result, roic_fy):
        hist = returns.history(statements, model_result, roic_fy)
        self.verdict.setText(returns.hit_rate_text(hist))
        self.table.clear()
        self.table.setRowCount(len(ROWS))
        self.table.setColumnCount(len(hist))
        self.table.setHorizontalHeaderLabels([h["label"] for h in hist])
        self.table.setVerticalHeaderLabels([r[0] for r in ROWS])
        mono = theme.mono_font(10)
        for j, h in enumerate(hist):
            for i, (_, key, kind) in enumerate(ROWS):
                v = h.get(key)
                if v is None:
                    text = ""
                elif kind in ("%", "s"):
                    text = f"{v * 100:,.1f}%"
                elif kind == "x":
                    text = f"{v:,.2f}x"
                else:
                    text = f"({abs(v) / 1e6:,.1f})" if v < 0 else f"{v / 1e6:,.1f}"
                it = QTableWidgetItem(text)
                it.setFont(mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if kind == "s" and v is not None:
                    it.setForeground(QBrush(QColor(theme.ACCENT if v > 0 else theme.RED)))
                if key in ("ke", "wacc"):
                    it.setForeground(QBrush(QColor(theme.MUTED)))
                self.table.setItem(i, j, it)
        theme.fit_columns(self.table)
