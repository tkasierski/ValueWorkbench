"""Shared table helpers for the number grids (one look across tabs)."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import QAbstractItemView, QLabel, QTableWidget, QTableWidgetItem

from . import theme


def table(editable: bool = False, stick_right: bool = False) -> QTableWidget:
    t = QTableWidget()
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    if not editable:
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().setDefaultSectionSize(26)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                     f"border: none; padding: 0px 6px; font-weight: 400; }}")
    if stick_right:
        t.horizontalScrollBar().rangeChanged.connect(lambda _lo, hi: t.horizontalScrollBar().setValue(hi))
    return t


def note(text: str = "", color: str | None = None) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lab.setStyleSheet(f"color: {color or theme.FAINT}; background: transparent;")
    return lab


def fmt(v, kind: str) -> str:
    """kind: % fraction, x multiple, $ raw dollars shown in $mm, d days, y years, n number, s text."""
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return ""
    if kind == "s":
        return str(v)
    if kind == "%":
        return f"{v * 100:,.1f}%"
    if kind == "x":
        return f"{v:,.2f}x"
    if kind == "$":
        m = v / 1e6
        return f"({abs(m):,.1f})" if m < 0 else f"{m:,.1f}"
    if kind == "d":
        return f"{v:,.0f}"
    if kind == "y":
        return f"{v:,.1f}"
    return f"{v:,.2f}"


def item(text: str, mono: QFont | None = None, color: str | None = None, right: bool = True,
         tip: str = "", bold: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if mono is not None:
        it.setFont(mono)
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    it.setTextAlignment((Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignVCenter)
    if color:
        it.setForeground(QBrush(QColor(color)))
    if tip:
        it.setToolTip(tip)
    return it


def reset(t: QTableWidget, rows: list[str], cols: list[str]) -> None:
    t.clear()
    t.setRowCount(len(rows))
    t.setColumnCount(len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.setVerticalHeaderLabels(rows)
