"""SEGMENTS tab: business segments, product lines and geography from the 10-Ks.

Pick a breakdown and a metric; see dollars, mix, growth or margin by year, with the
members summed and tied back to the reported consolidated total. Recasts and
overlapping members are called out rather than smoothed over.
"""
from __future__ import annotations

import math

import pandas as pd
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
    QWidget,
)

from ..edgar import segments as S
from . import theme
from .buffett_page import card
from .panels import PanelPage

PALETTE = ["#3ddc84", "#6cb6ff", "#f5a623", "#c792ea", "#ff8a65", "#4dd0e1", "#8a939c"]


class MixChart(QWidget):
    """Stacked bars: each year's mix across the largest members (rest grouped as Other)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.data: pd.DataFrame | None = None

    def set_data(self, shares: pd.DataFrame | None):
        self.data = shares
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.data is None or self.data.empty:
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "No mix to show")
            return
        d = self.data.fillna(0).clip(lower=0)
        top = d.iloc[:, -1].sort_values(ascending=False).index[:6]
        rows = d.loc[top]
        if len(d) > len(top):
            rows.loc["Other"] = d.drop(index=top).sum()
        n = len(d.columns)
        legend_w = 190
        r = self.rect().adjusted(8, 10, -legend_w, -24)
        bw = r.width() / max(n, 1)
        p.setFont(theme.mono_font(8))
        for j, col in enumerate(d.columns):
            total = rows[col].sum() or 1
            y = r.bottom()
            for i, name in enumerate(rows.index):
                h = rows.loc[name, col] / total * r.height()
                p.fillRect(QRectF(r.left() + j * bw + bw * 0.15, y - h, bw * 0.7, h), QColor(PALETTE[i % len(PALETTE)]))
                y -= h
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(r.left() + j * bw, r.bottom() + 4, bw, 16), Qt.AlignCenter, str(col).replace("FY", "'")[-3:]
                       if len(str(col)) > 6 else str(col))
        p.setFont(theme.ui_font(9))
        ly = r.top()
        for i, name in enumerate(rows.index):
            p.fillRect(QRectF(r.right() + 14, ly + 3, 10, 10), QColor(PALETTE[i % len(PALETTE)]))
            p.setPen(QColor(theme.TEXT))
            share = rows.loc[name, d.columns[-1]] / (rows[d.columns[-1]].sum() or 1)
            text = p.fontMetrics().elidedText(f"{name}", Qt.ElideRight, legend_w - 70)
            p.drawText(QPointF(r.right() + 30, ly + 12), text)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(self.width() - 46, ly + 12), f"{share * 100:.0f}%")
            ly += 20


class SegmentsPage(PanelPage):
    page_key = "segments"

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.seg: pd.DataFrame | None = None
        self.st = None

        bc, bl = card()
        bar = QHBoxLayout()
        self.axis_box = QComboBox()
        self.axis_box.currentIndexChanged.connect(self._axis_changed)
        self.metric_box = QComboBox()
        self.metric_box.currentIndexChanged.connect(self.render)
        self.view_box = QComboBox()
        self.view_box.addItems(S.VIEWS)
        self.view_box.currentIndexChanged.connect(self.render)
        self.years = QSpinBox()
        self.years.setRange(2, 12)
        self.years.setValue(6)
        self.years.setPrefix("Years: ")
        self.years.valueChanged.connect(self.render)
        for w in (self.axis_box, self.metric_box, self.view_box, self.years):
            bar.addWidget(w)
        bar.addStretch()
        bl.addLayout(bar)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                  f"border: none; padding-left: 6px; font-weight: 400; }}")
        bl.addWidget(self.table, 1)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet(f"color: {theme.AMBER}; background: transparent;")
        bl.addWidget(self.notes)
        self.src = QLabel("")
        self.src.setWordWrap(True)
        self.src.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        bl.addWidget(self.src)
        p_tab = self.add_panel("breakdown", "BREAKDOWN", bc, Qt.LeftDockWidgetArea)

        mc, ml = card()
        self.chart = MixChart()
        ml.addWidget(self.chart, 1)
        self.chart_note = QLabel("Mix of the selected metric by year (largest six, rest as Other).")
        self.chart_note.setWordWrap(True)
        self.chart_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        ml.addWidget(self.chart_note)
        mc.setMinimumWidth(360)
        mc.setMaximumWidth(560)
        p_mix = self.add_panel("mix", "MIX", mc, right_of=p_tab)
        self.resizeDocks([p_tab, p_mix], [900, 480], Qt.Horizontal)
        self.finish_layout()

    def set_data(self, segments: pd.DataFrame | None, statements):
        self.seg, self.st = segments, statements
        self.axis_box.blockSignals(True)
        self.axis_box.clear()
        for a in S.axes_present(segments):
            self.axis_box.addItem(S.AXIS_LABELS[a], a)
        self.axis_box.blockSignals(False)
        self._axis_changed()

    def _axis_changed(self, *_):
        a = self.axis_box.currentData()
        self.metric_box.blockSignals(True)
        current = self.metric_box.currentText()
        self.metric_box.clear()
        for m in S.metrics_for(self.seg, a) if a else []:
            self.metric_box.addItem(m)
        i = self.metric_box.findText(current)
        self.metric_box.setCurrentIndex(i if i >= 0 else 0)
        self.metric_box.blockSignals(False)
        self.render()

    def render(self, *_):
        a = self.axis_box.currentData()
        if self.seg is None or self.seg.empty or not a:
            self.table.clear()
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            self.notes.setText("")
            self.src.setText("No segment data yet. It's read from each 10-K's XBRL when a company is "
                             "loaded or refreshed from SEC (needs filings turned on in Settings).")
            self.chart.set_data(None)
            return
        metric = self.metric_box.currentText()
        r = S.view_table(self.seg, a, metric, self.view_box.currentText(), self.years.value(), self.st)
        t, kind, cagr = r["table"], r["kind"], r["cagr"]
        cols = list(t.columns) + (list(cagr.columns) if cagr is not None else [])
        self.table.clear()
        self.table.setRowCount(len(t.index))
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setVerticalHeaderLabels([str(x) for x in t.index])
        special = {"Sum of members", "Reported total", "Difference (corporate, eliminations, other)"}
        for i, name in enumerate(t.index):
            for j, c in enumerate(cols):
                v = t.loc[name, c] if c in t.columns else cagr.loc[name, c]
                is_pct = kind == "%" or c not in t.columns
                text = "" if v is None or (isinstance(v, float) and math.isnan(v)) else (
                    f"{v * 100:,.1f}%" if is_pct else (f"({abs(v) / 1e6:,.0f})" if v < 0 else f"{v / 1e6:,.0f}"))
                it = QTableWidgetItem(text)
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if name in special:
                    it.setForeground(QColor(theme.MUTED if name != "Difference (corporate, eliminations, other)"
                                            else theme.AMBER))
                if c not in t.columns:
                    it.setForeground(QColor(theme.BLUE))
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self.notes.setText("\n".join(r["notes"]))
        n_filings = self.seg[self.seg["axis"] == a]["accn"].nunique()
        self.src.setText(f"Source: {n_filings} 10-K XBRL filings (single-axis facts on "
                         f"{S.AXIS_LABELS[a].lower()}). $mm unless %. Latest filing wins for each year. "
                         f"Blue = CAGR on the dollar figures.")
        shares = S.view_table(self.seg, a, metric, "$mm", self.years.value(), self.st)["table"]
        shares = shares.drop(index=[x for x in shares.index if x in special], errors="ignore")
        self.chart.set_data(shares)
