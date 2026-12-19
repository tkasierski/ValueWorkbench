"""OVERVIEW tab: the first stop for a new name.

What the company does (Yahoo's description plus your own one-paragraph version),
LTM multiples from our SEC statements, NTM multiples from analyst consensus, and
5-year risk/return against the S&P 500. Nothing here is a verdict; it is the
orientation you need before the moat work.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from datetime import date

from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QPushButton,
    QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import market
from ..analysis import fundamentals
from . import theme
from .buffett_page import card
from .panels import PanelPage, layout_settings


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
        self.span = ("", "")
        self.dates: list[str] = []
        self.hover: int | None = None
        self.setMouseTracking(True)

    def set_lines(self, lines, span=("", ""), dates=None):
        self.lines = [x for x in lines if x[1]]
        self.span = span
        self.dates = list(dates or [])
        self.hover = None
        self.update()

    def _plot_rect(self):
        return self.rect().adjusted(6, 22, -44, -20)

    def mouseMoveEvent(self, e):
        if not self.lines:
            return
        r = self._plot_rect()
        n = len(self.lines[0][1])
        x = min(max(e.position().x(), r.left()), r.right())
        self.hover = round((x - r.left()) / max(r.width(), 1) * (n - 1))
        self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._plot_rect()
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
        p.setPen(QColor(theme.FAINT))
        p.drawText(QPointF(r.left(), r.bottom() + 15), self.span[0])
        w = p.fontMetrics().horizontalAdvance(self.span[1])
        p.drawText(QPointF(r.right() - w, r.bottom() + 15), self.span[1])
        if self.hover is not None:
            self._draw_hover(p, r, y_of)

    def _draw_hover(self, p, r, y_of):
        n = len(self.lines[0][1])
        i = min(max(self.hover, 0), n - 1)
        x = r.left() + i / max(n - 1, 1) * r.width()
        p.setPen(QPen(QColor(theme.MUTED), 1, Qt.DotLine))
        p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        rows = []
        when = self.dates[i] if i < len(self.dates) else ""
        if i == 0 and when:
            when = f"start ({when})"
        for name, ys, color in self.lines:
            if i < len(ys):
                v = ys[i]
                p.setBrush(QColor(color))
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(x, y_of(v)), 3, 3)
                rows.append((f"{name}  ${v:.2f}  ({(v - 1) * 100:+.1f}%)", color))
        fm = p.fontMetrics()
        w = max([fm.horizontalAdvance(when)] + [fm.horizontalAdvance(t) for t, _ in rows]) + 16
        h = 16 * (len(rows) + 1) + 8
        bx = x + 10 if x + 10 + w < r.right() else x - 10 - w
        box = QRectF(bx, r.top() + 4, w, h)
        p.setBrush(QColor(theme.PANEL))
        p.setPen(QColor(theme.BORDER))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QPointF(box.left() + 8, box.top() + 16), when)
        for k, (t, color) in enumerate(rows):
            p.setPen(QColor(color))
            p.drawText(QPointF(box.left() + 8, box.top() + 16 * (k + 2)), t)


class OverviewPage(PanelPage):
    page_key = "overview"
    notes_changed = Signal(str)
    refresh_market = Signal()

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.period, self.freq = "5Y", "auto"

        # what it does
        what, wl = card()
        self.tags = QLabel("")
        self.tags.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.tags.setWordWrap(True)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setStyleSheet(f"background: transparent; border: none; color: {theme.TEXT};")
        wl.addWidget(self.tags)
        wl.addWidget(self.summary, 1)
        row = QHBoxLayout()
        self.src = QLabel("")
        self.src.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        row.addWidget(self.src, 1)
        self.more = QPushButton("Full description")
        self.more.setCheckable(True)
        self.more.toggled.connect(lambda _: self._show_summary())
        row.addWidget(self.more)
        wl.addLayout(row)
        p_what = self.add_panel("what", "WHAT IT DOES", what, Qt.LeftDockWidgetArea)

        mine, ml = card()
        hint = QLabel("How does it make money, who pays, and why do they keep paying? Saved per company.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Write it so a smart 12-year-old would get it.")
        self.notes.textChanged.connect(self._notes_edited)
        ml.addWidget(hint)
        ml.addWidget(self.notes, 1)
        self._words = mine

        # multiples
        mc, mcl = card()
        self.cap = QLabel("")
        self.cap.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.cap.setWordWrap(True)
        mcl.addWidget(self.cap)
        self.mult = QTableWidget(0, 3)
        self.mult.setHorizontalHeaderLabels(["LTM", "5Y avg", "NTM"])
        self._table(self.mult)
        mcl.addWidget(self.mult)
        self.mult_note = QLabel("")
        self.mult_note.setWordWrap(True)
        self.mult_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        mcl.addWidget(self.mult_note)
        mcl.addStretch()
        mc.setMinimumWidth(440)
        p_mult = self.add_panel("multiples", "MULTIPLES & RETURNS ON CAPITAL", mc, right_of=p_what)

        fc, fcl = card()
        self.fund = QTableWidget(0, 4)
        self.fund.setHorizontalHeaderLabels(["LTM", "YoY", "3Y CAGR", "5Y CAGR"])
        self._table(self.fund)
        fcl.addWidget(self.fund)
        self.fund_note = QLabel("$mm except per share. Growth compares fiscal years (latest FY vs 1, 3, 5 years "
                                "earlier); blank where the base is negative.")
        self.fund_note.setWordWrap(True)
        self.fund_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        fcl.addWidget(self.fund_note)
        fcl.addStretch()
        self._fund_card = fc

        # performance chart + risk
        pc, pcl = card()
        bar = QHBoxLayout()
        bar.setSpacing(2)
        self.period_buttons = QButtonGroup(self)
        self.period_buttons.setExclusive(True)
        for name in market.PERIODS:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setMinimumWidth(38)
            b.setStyleSheet(f"QPushButton {{ padding: 3px 4px; }} QPushButton:checked {{ color: {theme.BG}; "
                            f"background: {theme.ACCENT}; border-color: {theme.ACCENT}; }}")
            b.setChecked(name == self.period)
            b.clicked.connect(lambda _=False, n=name: self._set_period(n))
            self.period_buttons.addButton(b)
            bar.addWidget(b)
        bar.addStretch()
        self.bench_box = QComboBox()
        self.bench_box.addItem("vs S&P 500", "sp")
        self.bench_box.addItem("vs Russell 2000", "r2k")
        self.bench_box.setCurrentIndex(1 if layout_settings().value("benchmark") == "r2k" else 0)
        self.bench_box.currentIndexChanged.connect(self._set_bench)
        bar.addWidget(self.bench_box)
        self.freq_box = QComboBox()
        self.freq_box.addItem("Auto", "auto")
        for k, (label, _) in market.FREQS.items():
            self.freq_box.addItem(label, k)
        self.freq_box.currentIndexChanged.connect(self._set_freq)
        bar.addWidget(self.freq_box)
        pcl.addLayout(bar)
        self.chart = GrowthChart()
        pcl.addWidget(self.chart, 1)
        p_chart = self.add_panel("performance", "PERFORMANCE  ·  GROWTH OF $1", pc, right_of=p_mult)

        rc, rcl = card()
        self.risk = QTableWidget(0, 2)
        self.risk.setHorizontalHeaderLabels(["Stock", "S&P 500"])
        self._table(self.risk)
        rcl.addWidget(self.risk)
        self.risk_note = QLabel("")
        self.risk_note.setWordWrap(True)
        self.risk_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        rcl.addWidget(self.risk_note)
        b = QPushButton("Refresh market data")
        b.clicked.connect(self.refresh_market.emit)
        rcl.addWidget(b)
        rcl.addStretch()
        p_fund = self.add_panel("fundamentals", "FUNDAMENTALS & GROWTH", self._fund_card, below=p_what)
        self.add_panel("words", "IN YOUR WORDS", self._words, below=p_fund)
        self.add_panel("risk", "RISK & RETURN", rc, below=p_chart)
        self.resizeDocks([p_what, p_mult, p_chart], [470, 450, 520], Qt.Horizontal)

        self.st = None
        self.buffett = None
        self.md: market.MarketData | None = None
        self._loading = False
        self.finish_layout()

    def _table(self, t: QTableWidget):
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(26)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                         f"border: none; padding: 0px 6px; font-weight: 400; }}")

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

    def set_buffett(self, result):
        self.buffett = result
        self.render()

    def set_market(self, md: market.MarketData | None):
        self.md = md
        if md is not None:
            bits = [x for x in (md.sector, md.industry) if x]
            if md.employees:
                bits.append(f"{md.employees:,} employees")
            if md.website:
                bits.append(market.domain_of(md.website))
            self.tags.setText("  ·  ".join(bits))
        self._show_summary()
        self.render()

    def _show_summary(self):
        md = self.md
        if md is None:
            self.summary.setPlainText("Couldn't reach Yahoo Finance. Multiples use SEC data only; "
                                      "no price means no market multiples yet.")
            return
        full = self.more.isChecked() or not md.short_summary
        self.summary.setPlainText((md.summary if full else md.short_summary) or "No description available.")
        src = "Yahoo Finance" if full else md.short_source
        self.src.setText(f"{src}  ·  fetched {md.fetched_at[:16].replace('T', ' ')} UTC")
        self.more.setVisible(bool(md.short_summary))

    def _set_period(self, name: str):
        self.period = name
        for b in self.period_buttons.buttons():
            b.setChecked(b.text() == name)
        self.render_performance()

    def _set_bench(self, _i):
        layout_settings().setValue("benchmark", self.bench_box.currentData())
        self.render_performance()

    def _set_freq(self, _i):
        self.freq = self.freq_box.currentData()
        self.render_performance()

    def render(self):
        if self.st is None:
            return
        md = self.md
        price = md.price if md else None
        roic = fundamentals.oe_roic(self.st, self.buffett)
        m = market.multiples(self.st, price, md, roic=roic)
        self._fill(self.mult, [r[0] for r in m["rows"]],
                   [[mult(r[1], r[4]), mult(r[2], r[4]), mult(r[3], r[4])] for r in m["rows"]])
        for i in range(self.mult.rowCount()):
            it = self.mult.item(i, 1)
            if it:
                it.setForeground(QColor(theme.MUTED))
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
        if m["avg_years"]:
            note += (f" 5Y avg = average of the multiple at each of the last {m['avg_years']} fiscal year-ends "
                     f"(price that day, that year's figures).")
        self.mult_note.setText(note + " n/m = negative denominator. ROIC = (owner earnings + after-tax interest) / "
                               "(equity + debt - cash); owner earnings per your Buffett Style assumptions.")
        g = fundamentals.growth_table(self.st)
        money = lambda r, v: "" if v is None else (f"${v:,.2f}" if r["per_share"] else
                                                     (f"({abs(v) / 1e6:,.0f})" if v < 0 else f"{v / 1e6:,.0f}"))
        self._fill(self.fund, [r["label"] for r in g],
                   [[money(r, r["ltm"]), pct(r["yoy"]), pct(r["cagr3"]), pct(r["cagr5"])] for r in g])
        self.render_performance()

    def render_performance(self):
        md = self.md
        freq = market.auto_freq(self.period) if self.freq == "auto" else self.freq
        per_year = market.FREQS[freq][1]
        r2k = self.bench_box.currentData() == "r2k"
        bname = "Russell 2000" if r2k else "S&P 500"
        blabel = market.SMALL_CAP_LABEL if r2k else market.BENCHMARK_LABEL
        s = bm = {}
        if md and md.daily:
            last = date.fromisoformat(max(md.daily))
            start = market.period_start(self.period, last)
            sr = market.returns(md.daily, freq, start)
            br = market.returns(md.small_daily if r2k else md.bench_daily, freq, start)
            s = market.risk_stats(sr, br, per_year)
            bm = market.risk_stats(br, br, per_year)
        annual = s.get("cagr") is not None
        self.risk.setHorizontalHeaderLabels(["Stock", bname])
        lab = [f"Beta to {bname}", "Avg annual total return" if annual else "Total return", "Volatility (annualized)",
               "Downside deviation (0% MAR)", "Max drawdown", f"Correlation to {bname}"]
        keys = ["beta", "cagr" if annual else "total", "vol", "downside_dev", "max_drawdown", "correlation"]
        fmt = lambda d, k: (f"{d[k]:.2f}" if k.startswith(("beta", "corr")) else pct(d[k])) if d.get(k) is not None else ""
        self._fill(self.risk, lab, [[fmt(s, k), fmt(bm, k)] for k in keys])
        self.chart.set_lines([(md.ticker if md else "Stock", s.get("path", []), theme.ACCENT),
                              (blabel, bm.get("path", []), theme.MUTED)],
                             (s.get("start", ""), s.get("end", "")), s.get("path_dates"))
        if s.get("path"):
            self.risk_note.setText(f"{self.period}, {s['n']} {market.FREQS[freq][0].lower()} total returns "
                                   f"(dividends reinvested), {s['start']} to {s['end']}.")
        else:
            self.risk_note.setText("Not enough price history for this period." if md else "No price history yet.")

    def _notes_edited(self):
        if not self._loading:
            self.notes_changed.emit(self.notes.toPlainText())
