"""Metric chart window: plot any statement line, ratio or return (ROIC - WACC, ...) over time.

Opened from the header's Chart button, from the Financials tree's right-click menu, or from a
right-click on a row of any read-only number table whose row name matches a series (Ratios,
Moat history, ...; see RowChartFilter). Non-modal, one per main window, follows the current
company. Series of one unit share a chart; mixed units stack one small chart per unit.
The selection is saved per company (assumptions "chart").
"""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton,
    QSizePolicy, QSplitter, QTableWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..analysis import metric_series as MS
from . import grid, theme

PALETTE = [theme.ACCENT, theme.BLUE, theme.AMBER, "#c792ea", "#4dd0e1", "#ff8fb1", "#e6e9ec", theme.RED]
DEFAULT = ["ret:roic", "ret:wacc", "ret:roic_spread"]
ID_ROLE = Qt.UserRole


def short(label: str) -> str:
    if label.startswith("FY") and len(label) == 6:
        return "FY" + label[-2:]
    if label.startswith("LTM"):
        return "LTM"
    return label


def nice_step(span: float, n: int = 4) -> float:
    if span <= 0:
        return 1.0
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def inputs_from(mw) -> dict | None:
    """What the chart needs, read off the main window (same inputs as the MOAT and RATIOS tabs)."""
    data = getattr(mw, "data", None)
    if not data or data.statements is None:
        return None
    from ..analysis import fundamentals, scores
    st = data.statements
    buffett = getattr(getattr(mw, "buffett", None), "result", None)
    roic = fundamentals.oe_roic(st, buffett)
    by_period = dict(roic.get("roic_fy") or {})
    ltm = next((p.label for p in st.periods if p.kind == "LTM"), None)
    if ltm and roic.get("ltm") is not None:
        by_period[ltm] = roic["ltm"]
    try:
        caps = scores.market_caps(st, getattr(mw, "market", None))
    except Exception:
        caps = {}
    return {"cik": data.cik, "ticker": data.ticker or data.cik, "statements": st,
            "model": getattr(getattr(mw, "model", None), "result", None), "caps": caps,
            "roic_fy": by_period, "buffett": buffett}


class MetricPlot(QWidget):
    """One panel: several series of the same unit over shared periods, hover crosshair."""
    hovered = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.labels: list[str] = []
        self.lines: list[tuple[MS.Series, str]] = []
        self.kind = "%"
        self.hover: int | None = None

    def set_lines(self, labels, lines, kind):
        self.labels, self.lines, self.kind = list(labels), list(lines), kind
        self.hover = None
        self.update()

    def _rect(self):
        return QRectF(self.rect()).adjusted(66, 26, -14, -24)

    def _x(self, r, i):
        n = max(len(self.labels), 1)
        return r.left() + (i + 0.5) * r.width() / n

    def mouseMoveEvent(self, e):
        if not self.labels:
            return
        r = self._rect()
        n = len(self.labels)
        i = int((e.position().x() - r.left()) / max(r.width(), 1) * n)
        self.hovered.emit(min(max(i, 0), n - 1))

    def leaveEvent(self, _):
        self.hovered.emit(None)

    def set_hover(self, i):
        self.hover = i
        self.update()

    def _fmt(self, v):
        if self.kind == "%":
            return f"{v * 100:,.1f}%"
        if self.kind in ("$", "sh"):
            return f"{v / 1e6:,.0f}" if abs(v) >= 1e8 else f"{v / 1e6:,.1f}"
        if self.kind == "x":
            return f"{v:,.1f}x"
        return f"{v:,.1f}"

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        r = self._rect()
        p.setFont(theme.mono_font(8))
        fm = p.fontMetrics()
        vals = [v for s, _ in self.lines for v in (s.values.get(lab) for lab in self.labels) if v is not None]
        unit = MS.UNIT_NAME.get(self.kind, self.kind)
        if not vals:
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "No values for these periods")
            return
        lo, hi = min(vals), max(vals)
        spread = any(s.spread for s, _ in self.lines)
        if spread or (lo < 0 < hi):
            lo, hi = min(lo, 0.0), max(hi, 0.0)
        if hi == lo:
            pad = abs(hi) * 0.1 or 1.0
            lo, hi = lo - pad, hi + pad
        step = nice_step(hi - lo)
        lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
        if spread and lo == 0:
            lo = -step
        span = hi - lo
        y_of = lambda v: r.bottom() - (v - lo) / span * r.height()

        # grid + y labels
        t = lo
        while t <= hi + step / 2:
            y = y_of(t)
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DotLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(theme.FAINT))
            txt = self._fmt(t)
            p.drawText(QRectF(0, y - 8, r.left() - 6, 16), Qt.AlignRight | Qt.AlignVCenter, txt)
            t += step
        if lo < 0 < hi or (spread and lo <= 0 <= hi):
            p.setPen(QPen(QColor(theme.MUTED), 1.2))
            p.drawLine(QPointF(r.left(), y_of(0)), QPointF(r.right(), y_of(0)))

        # x labels, thinned to fit
        n = len(self.labels)
        widest = max(fm.horizontalAdvance(short(lab)) for lab in self.labels) + 10
        every = max(1, math.ceil(widest / max(r.width() / max(n, 1), 1)))
        p.setPen(QColor(theme.FAINT))
        for i, lab in enumerate(self.labels):
            if (n - 1 - i) % every:
                continue
            x = self._x(r, i)
            p.drawText(QRectF(x - 40, r.bottom() + 4, 80, 16), Qt.AlignHCenter | Qt.AlignTop, short(lab))

        # lines (gaps where a value is missing)
        for s, color in self.lines:
            pen = QPen(QColor(color), 2 if color == PALETTE[0] else 1.6)
            path, started, alone = QPainterPath(), False, []
            pts = [(self._x(r, i), s.values.get(lab)) for i, lab in enumerate(self.labels)]
            for k, (x, v) in enumerate(pts):
                if v is None:
                    started = False
                    continue
                pt = QPointF(x, y_of(v))
                if started:
                    path.lineTo(pt)
                else:
                    path.moveTo(pt)
                    started = True
                prev_none = k == 0 or pts[k - 1][1] is None
                next_none = k == len(pts) - 1 or pts[k + 1][1] is None
                if prev_none and next_none:
                    alone.append(pt)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            for x, v in pts:
                if v is not None:
                    p.drawEllipse(QPointF(x, y_of(v)), 2.4, 2.4)
            for pt in alone:
                p.drawEllipse(pt, 3.2, 3.2)

        # legend
        x = 8.0
        p.setPen(QColor(theme.MUTED))
        p.drawText(QPointF(x, 15), unit)
        x += fm.horizontalAdvance(unit) + 14
        for s, color in self.lines:
            text = f"— {s.label}"
            w = fm.horizontalAdvance(text)
            if x + w > self.width() - 8:
                p.setPen(QColor(theme.FAINT))
                p.drawText(QPointF(x, 15), "…")
                break
            p.setPen(QColor(color))
            p.drawText(QPointF(x, 15), text)
            x += w + 16

        if self.hover is not None and 0 <= self.hover < n:
            self._draw_hover(p, r, y_of)

    def _draw_hover(self, p, r, y_of):
        i = self.hover
        lab = self.labels[i]
        x = self._x(r, i)
        p.setPen(QPen(QColor(theme.MUTED), 1, Qt.DotLine))
        p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        rows = []
        for s, color in self.lines:
            v = s.values.get(lab)
            if v is not None:
                p.setBrush(QColor(color))
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(x, y_of(v)), 3.5, 3.5)
            rows.append((f"{s.label}  {MS.fmt(v, s.kind) or 'n/a'}", color))
        fm = p.fontMetrics()
        w = max([fm.horizontalAdvance(lab)] + [fm.horizontalAdvance(t) for t, _ in rows]) + 16
        h = 15 * (len(rows) + 1) + 8
        bx = x + 10 if x + 10 + w < r.right() else max(r.left(), x - 10 - w)
        box = QRectF(bx, r.top() + 2, w, h)
        p.setBrush(QColor(theme.BG))
        p.setPen(QColor(theme.BORDER))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QPointF(box.left() + 8, box.top() + 15), lab)
        for k, (t, color) in enumerate(rows):
            p.setPen(QColor(color))
            p.drawText(QPointF(box.left() + 8, box.top() + 15 * (k + 2)), t)


class ChartWindow(QWidget):
    """The chart window. `provider()` returns inputs_from(main window) or None."""

    def __init__(self, provider, store, parent=None):
        super().__init__(parent, Qt.Window)
        self.provider, self.store = provider, store
        self.setWindowTitle("Chart")
        self.resize(1100, 700)
        self.setMinimumSize(640, 420)
        self.cik = None
        self.series: list[MS.Series] = []
        self.selected: list[str] = []
        self.labels: list[str] = []
        self._save_timer = QTimer(self, singleShot=True, interval=700, timeout=self._save)
        self._reload_timer = QTimer(self, singleShot=True, interval=400, timeout=lambda: self.reload(force=True))

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        bar = QHBoxLayout()
        self.title = QLabel("")
        self.title.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; letter-spacing: 1px;")
        bar.addWidget(self.title)
        bar.addStretch()
        self.ltm = QCheckBox("Include LTM")
        self.ltm.setToolTip("Add the last-twelve-months column after the fiscal years. Averages and CAGRs "
                            "always use fiscal years only.")
        self.ltm.toggled.connect(self._changed)
        bar.addWidget(self.ltm)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear)
        bar.addWidget(clear)
        copy = QPushButton("Copy table")
        copy.setToolTip("Copy the values table as tab-separated text (pastes into Excel).")
        copy.clicked.connect(self.copy)
        bar.addWidget(copy)
        root.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 6, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search metrics… (e.g. roic, margin, debt)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        ll.addWidget(self.search)
        self.hide_empty = QCheckBox("Hide series with no data")
        self.hide_empty.setChecked(True)
        self.hide_empty.toggled.connect(self._filter)
        ll.addWidget(self.hide_empty)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.itemChanged.connect(self._item_checked)
        ll.addWidget(self.tree, 1)
        split.addWidget(left)

        right = QSplitter(Qt.Vertical)
        self.charts_box = QWidget()
        self.charts = QVBoxLayout(self.charts_box)
        self.charts.setContentsMargins(0, 0, 0, 0)
        self.charts.setSpacing(6)
        self.empty = QLabel("Tick one or more series on the left.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet(f"color: {theme.FAINT};")
        self.charts.addWidget(self.empty)
        right.addWidget(self.charts_box)
        tbox = QWidget()
        tl = QVBoxLayout(tbox)
        tl.setContentsMargins(0, 0, 0, 0)
        self.table = grid.table()
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        tl.addWidget(self.table, 1)
        self.note = grid.note("Averages: simple mean of the last 3 / 5 / 10 fiscal years, blank unless every year "
                              "exists. CAGR only for dollar, share and per-share lines (both ends positive). "
                              "Hover a chart for the year's values. Right-click a row in most tables to chart it.")
        tl.addWidget(self.note)
        right.addWidget(tbox)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setSizes([470, 170])
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([290, 810])
        root.addWidget(split, 1)
        self.plots: list[MetricPlot] = []

    # ----- data -----
    def reload(self, force: bool = False):
        inp = self.provider() if self.provider else None
        if not inp:
            self.cik, self.series = None, []
            self.title.setText("NO COMPANY LOADED")
            self._fill_tree()
            self.render()
            return
        new_company = inp["cik"] != self.cik
        if not (new_company or force):
            return
        self._st = inp["statements"]
        self.series = MS.catalog(inp["statements"], inp["model"], inp["caps"], inp["roic_fy"], inp["buffett"])
        self.title.setText(f"{inp['ticker']}  ·  METRIC CHART")
        self.setWindowTitle(f"Chart — {inp['ticker']}")
        if new_company:
            self.cik = inp["cik"]
            saved = (self.store.load_assumptions(self.cik, "chart") or {}) if self.store else {}
            ids = {s.id for s in self.series}
            self.selected = [i for i in saved.get("series", DEFAULT) if i in ids]
            self.ltm.blockSignals(True)
            self.ltm.setChecked(bool(saved.get("ltm", False)))
            self.ltm.blockSignals(False)
        self._fill_tree()
        self.render()

    def request_refresh(self, *_):
        """Hooked to store saves: the model's WACC or the Buffett rows may have changed."""
        if self.isVisible():
            self._reload_timer.start()

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            inp = self.provider() if self.provider else None
            if inp and inp["cik"] != self.cik:
                self.reload()
        super().changeEvent(e)

    def show_series(self, sid: str | None = None, add: bool = False):
        self.reload()
        if sid and any(s.id == sid for s in self.series):
            if add:
                if sid not in self.selected:
                    self.selected.append(sid)
            else:
                self.selected = [sid]
            self._fill_tree()
            self.render()
            self._save_timer.start()
        self.show()
        self.raise_()
        self.activateWindow()

    def _save(self):
        if self.store and self.cik:
            self.store.save_assumptions(self.cik, "chart", {"series": list(self.selected),
                                                            "ltm": self.ltm.isChecked()})

    def _changed(self, *_):
        self.render()
        self._save_timer.start()

    def clear(self):
        self.selected = []
        self._fill_tree()
        self._changed()

    # ----- picker -----
    def _fill_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = {}
        for g in MS.GROUPS:
            if any(s.group == g for s in self.series):
                it = QTreeWidgetItem([g.upper()])
                it.setFlags(Qt.ItemIsEnabled)
                it.setForeground(0, QBrush(QColor(theme.AMBER)))
                self.tree.addTopLevelItem(it)
                groups[g] = it
        for s in self.series:
            it = QTreeWidgetItem([s.label])
            it.setData(0, ID_ROLE, s.id)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            it.setCheckState(0, Qt.Checked if s.id in self.selected else Qt.Unchecked)
            it.setToolTip(0, f"{s.label}  ({MS.UNIT_NAME.get(s.kind, s.kind)})")
            if not MS.has_data(s):
                it.setForeground(0, QBrush(QColor(theme.FAINT)))
            groups[s.group].addChild(it)
        for g, it in groups.items():
            it.setExpanded(g != "Statement lines")
        self.tree.blockSignals(False)
        self._filter()

    def _filter(self, *_):
        q = MS._norm(self.search.text())
        by_id = {s.id: s for s in self.series}
        for gi in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(gi)
            shown = 0
            for ci in range(g.childCount()):
                c = g.child(ci)
                s = by_id.get(c.data(0, ID_ROLE))
                ok = (not q or q in MS._norm(c.text(0)) or q in (s.id.lower() if s else "")) and \
                     (not self.hide_empty.isChecked() or (s and MS.has_data(s)) or (s and s.id in self.selected))
                c.setHidden(not ok)
                shown += ok
            g.setHidden(shown == 0)
            if q and shown:
                g.setExpanded(True)

    def _item_checked(self, item, _col):
        sid = item.data(0, ID_ROLE)
        if not sid:
            return
        if item.checkState(0) == Qt.Checked and sid not in self.selected:
            self.selected.append(sid)
        elif item.checkState(0) != Qt.Checked and sid in self.selected:
            self.selected.remove(sid)
        self._changed()

    # ----- chart + table -----
    def _chosen(self) -> list[MS.Series]:
        by_id = {s.id: s for s in self.series}
        return [by_id[i] for i in self.selected if i in by_id]

    def render(self):
        st = getattr(self, "_st", None) if self.cik else None
        self.labels = MS.period_labels(st, self.ltm.isChecked())
        chosen = self._chosen()
        colors = {s.id: PALETTE[k % len(PALETTE)] for k, s in enumerate(chosen)}
        for p in self.plots:
            self.charts.removeWidget(p)
            p.hide()
            p.setParent(None)
            p.deleteLater()
        self.plots = []
        kinds = []
        for s in chosen:
            if s.kind not in kinds:
                kinds.append(s.kind)
        self.empty.setVisible(not chosen)
        for kind in kinds:
            plot = MetricPlot()
            plot.set_lines(self.labels, [(s, colors[s.id]) for s in chosen if s.kind == kind], kind)
            plot.hovered.connect(self._hover)
            self.charts.addWidget(plot, 1)
            self.plots.append(plot)

        head, rows = MS.table_rows(chosen, self.labels)
        if not any(s.kind in MS.CAGR_KINDS for s in chosen):     # CAGR columns would all be blank
            keep = len(head) - len(MS.WINDOWS)
            head, rows = head[:keep], [r[:keep] for r in rows]
        cols = head[2:]
        grid.reset(self.table, [f"{r[0]}  ({r[1]})" for r in rows], cols)
        mono = theme.mono_font(10)
        n = len(self.labels)
        for i, (s, r) in enumerate(zip(chosen, rows)):
            self.table.verticalHeaderItem(i).setForeground(QBrush(QColor(colors[s.id])))
            for j, text in enumerate(r[2:]):
                color = None
                if j < n and s.spread:
                    v = s.values.get(self.labels[j])
                    if v is not None:
                        color = theme.ACCENT if v > 0 else theme.RED
                elif j >= n:
                    color = theme.BLUE
                self.table.setItem(i, j, grid.item(text, mono, color=color))
        theme.fit_columns(self.table)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        if self.table.columnCount():
            self.table.horizontalScrollBar().setValue(self.table.horizontalScrollBar().maximum())

    def _hover(self, i):
        for p in self.plots:
            p.set_hover(i)

    def copy(self):
        QApplication.clipboard().setText(MS.to_tsv(self._chosen(), self.labels))


class RowChartFilter(QObject):
    """App-wide: right-click a row of a read-only table (one without its own menu) whose row
    name matches a chartable series, and get "Chart ..." / "Add to chart". Other right-clicks
    pass through untouched."""

    def __init__(self, series_fn, open_fn, parent=None):
        super().__init__(parent)
        self.series_fn, self.open_fn = series_fn, open_fn

    def _target(self, obj, ev):
        if isinstance(obj, QHeaderView) and obj.orientation() == Qt.Vertical:
            view = obj.parent()
            if isinstance(view, QTableWidget):
                return view, obj.logicalIndexAt(ev.pos())
            return None
        view = obj.parent() if obj is not None else None
        if isinstance(view, QTableWidget) and obj is view.viewport():
            if view.contextMenuPolicy() != Qt.DefaultContextMenu:
                return None
            return view, view.indexAt(ev.pos()).row()
        return None

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.ContextMenu:
            return False
        try:
            hit = self._target(obj, ev)
        except Exception:
            return False
        if not hit:
            return False
        view, row = hit
        if row is None or row < 0 or view.window().__class__ is ChartWindow:
            return False
        h = view.verticalHeaderItem(row)
        text = h.text() if h is not None else (view.item(row, 0).text() if view.item(row, 0) else "")
        s = MS.find(self.series_fn() or [], text)
        if s is None:
            return False
        menu = QMenu(view)
        menu.addAction(f"Chart “{s.label}”", lambda: self.open_fn(s.id, False))
        menu.addAction("Add to current chart", lambda: self.open_fn(s.id, True))
        menu.exec(ev.globalPos())
        return True
