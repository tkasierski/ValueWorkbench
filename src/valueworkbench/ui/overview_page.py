"""OVERVIEW tab: the first stop for a new name.

What the company does (Yahoo's description plus your own one-paragraph version),
LTM multiples from our SEC statements, NTM multiples from analyst consensus, and
5-year risk/return against the S&P 500. Nothing here is a verdict; it is the
orientation you need before the moat work.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QPushButton, QSizePolicy,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import market
from . import theme
from .buffett_page import card


def mult(v, kind):
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return "n/m"
    return f"{v * 100:,.1f}%" if kind == "%" else f"{v:,.1f}x"


def pct(v):
    return "" if v is None else f"{v * 100:,.1f}%"


class GrowthChart(QWidget):
    """Growth of $1, stock vs benchmark. Two lines, no decoration."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.lines: list[tuple[str, list[float], str]] = []

    def set_lines(self, lines):
        self.lines = [x for x in lines if x[1]]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(6, 22, -44, -8)
        if not self.lines:
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "No price history yet")
            return
        vals = [v for _, ys, _ in self.lines for v in ys] + [1.0]
        lo, hi = min(vals), max(vals)
        span = (hi - lo) or 1.0
        y_of = lambda v: r.bottom() - (v - lo) / span * r.height()
        p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DashLine))
        p.drawLine(QPointF(r.left(), y_of(1.0)), QPointF(r.right(), y_of(1.0)))
        p.setFont(theme.mono_font(8))
        lx = r.left()
        for name, ys, color in self.lines:
            n = len(ys)
            path = QPainterPath()
            for i, v in enumerate(ys):
                pt = QPointF(r.left() + i / max(n - 1, 1) * r.width(), y_of(v))
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            p.setPen(QPen(QColor(color), 2 if color == theme.ACCENT else 1.4))
            p.drawPath(path)
            p.drawText(QPointF(r.right() + 4, y_of(ys[-1]) + 4), f"{ys[-1]:.2f}")
            p.drawText(QPointF(lx, 14), f"— {name}")
            lx += p.fontMetrics().horizontalAdvance(f"— {name}") + 18


class OverviewPage(QWidget):
    notes_changed = Signal(str)
    refresh_market = Signal()

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 8, 6, 10)
        root.setSpacing(10)

        # left: what it does
        left = QVBoxLayout()
        what, wl = card("WHAT IT DOES")
        self.tags = QLabel("")
        self.tags.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.tags.setWordWrap(True)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setStyleSheet(f"background: transparent; border: none; color: {theme.TEXT};")
        wl.addWidget(self.tags)
        wl.addWidget(self.summary, 1)
        self.src = QLabel("")
        self.src.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        wl.addWidget(self.src)
        left.addWidget(what, 3)

        mine, ml = card("IN YOUR WORDS")
        hint = QLabel("How does it make money, who pays, and why do they keep paying? Saved per company.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Write it so a smart 12-year-old would get it.")
        self.notes.textChanged.connect(self._notes_edited)
        ml.addWidget(hint)
        ml.addWidget(self.notes, 1)
        left.addWidget(mine, 2)
        lw = QWidget()
        lw.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        root.addWidget(lw, 5)

        # middle: multiples
        mid = QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mc, mcl = card("MULTIPLES")
        self.cap = QLabel("")
        self.cap.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.cap.setWordWrap(True)
        mcl.addWidget(self.cap)
        self.mult = QTableWidget(0, 2)
        self.mult.setHorizontalHeaderLabels(["LTM", "NTM"])
        self._table(self.mult)
        mcl.addWidget(self.mult)
        self.mult_note = QLabel("")
        self.mult_note.setWordWrap(True)
        self.mult_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        mcl.addWidget(self.mult_note)
        mcl.addStretch()
        mid.addWidget(mc)
        mw = QWidget()
        mw.setLayout(mid)
        root.addWidget(mw, 4)

        # right: risk & return
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        rc, rcl = card("RISK & RETURN  ·  5Y MONTHLY")
        self.risk = QTableWidget(0, 2)
        self.risk.setHorizontalHeaderLabels(["Stock", "S&P 500"])
        self._table(self.risk)
        rcl.addWidget(self.risk)
        self.chart = GrowthChart()
        rcl.addWidget(self.chart, 1)
        self.risk_note = QLabel("")
        self.risk_note.setWordWrap(True)
        self.risk_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        rcl.addWidget(self.risk_note)
        b = QPushButton("Refresh market data")
        b.clicked.connect(self.refresh_market.emit)
        rcl.addWidget(b)
        right.addWidget(rc)
        rw = QWidget()
        rw.setLayout(right)
        root.addWidget(rw, 4)

        self.st = None
        self.md: market.MarketData | None = None
        self._loading = False

    def _table(self, t: QTableWidget):
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(26)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                         f"border: none; padding-left: 6px; font-weight: 400; }}")

    def _fill(self, t: QTableWidget, labels: list[str], rows: list[list[str]]):
        t.setRowCount(len(labels))
        t.setVerticalHeaderLabels(labels)
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                it = QTableWidgetItem(text)
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if j > 0 and t is self.risk:
                    it.setForeground(QColor(theme.MUTED))
                t.setItem(i, j, it)
        t.setFixedHeight(len(labels) * 26 + t.horizontalHeader().sizeHint().height() + 6)

    # ----- data in -----
    def set_company(self, statements, notes: str):
        self.st = statements
        self._loading = True
        self.notes.setPlainText(notes or "")
        self._loading = False
        self.md = None
        self.summary.setPlainText("Loading market data…")
        self.tags.setText("")
        self.src.setText("")
        self.render()

    def set_market(self, md: market.MarketData | None):
        self.md = md
        if md is None:
            self.summary.setPlainText("Couldn't reach Yahoo Finance. Multiples below use SEC data only; "
                                      "no price means no market multiples yet.")
        else:
            self.summary.setPlainText(md.summary or "No description available.")
            bits = [x for x in (md.sector, md.industry) if x]
            if md.employees:
                bits.append(f"{md.employees:,} employees")
            if md.website:
                bits.append(market.domain_of(md.website))
            self.tags.setText("  ·  ".join(bits))
            self.src.setText(f"Yahoo Finance, fetched {md.fetched_at[:16].replace('T', ' ')} UTC")
        self.render()

    def render(self):
        if self.st is None:
            return
        md = self.md
        price = md.price if md else None
        m = market.multiples(self.st, price, md)
        self._fill(self.mult, [r[0] for r in m["rows"]], [[mult(r[1], r[3]), mult(r[2], r[3])] for r in m["rows"]])
        cap = []
        if price:
            cap.append(f"Price ${price:,.2f}")
        if m["market_cap"]:
            cap.append(f"Mkt cap ${m['market_cap'] / 1e6:,.0f}mm")
        if m["ev"]:
            cap.append(f"EV ${m['ev'] / 1e6:,.0f}mm")
        self.cap.setText("  ·  ".join(cap) or "No price yet")
        note = f"LTM = {m['ltm_label']} from SEC filings, diluted shares, debt incl. per your settings."
        if m["ntm_weight"] is not None and md:
            n = md.current_fy.analysts or md.next_fy.analysts
            note += (f" NTM = {m['ntm_weight']:.0%} current FY + {1 - m['ntm_weight']:.0%} next FY consensus"
                     f"{f' ({n} analysts)' if n else ''}, Yahoo Finance.")
        elif md:
            note += " NTM: no consensus estimates available."
        self.mult_note.setText(note + " n/m = negative denominator.")

        s = market.risk_stats(md.monthly, md.bench_monthly) if md else {}
        bm = market.risk_stats(md.bench_monthly, md.bench_monthly) if md else {}
        lab = ["Beta", "Avg annual total return", "Volatility (annualized)", "Downside deviation (0% MAR)",
               "Max drawdown", "Correlation to S&P 500"]
        keys = ["beta", "cagr", "vol", "downside_dev", "max_drawdown", "correlation"]
        fmt = lambda d, k: (f"{d[k]:.2f}" if k in ("beta", "correlation") else pct(d[k])) if d.get(k) is not None else ""
        self._fill(self.risk, lab, [[fmt(s, k), fmt(bm, k)] for k in keys])
        self.chart.set_lines([(md.ticker if md else "Stock", s.get("path", []), theme.ACCENT),
                              (market.BENCHMARK_LABEL, bm.get("path", []), theme.MUTED)])
        if s.get("months"):
            self.risk_note.setText(f"{s['months']} monthly total returns (dividends reinvested), "
                                   f"{s.get('start', '')[:7]} to {s.get('end', '')[:7]}. Chart: growth of $1.")
        else:
            self.risk_note.setText("No price history yet.")

    def _notes_edited(self):
        if not self._loading:
            self.notes_changed.emit(self.notes.toPlainText())
