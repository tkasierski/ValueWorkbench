"""BASE RATES tab: the outside view. Where do your Model's growth and margin assumptions sit among
what companies of the same size (and industry, if you choose) actually did?

Descriptive only: it shows the spread and who did it, you judge whether this company is the exception.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QWidget

from ..analysis import base_rates as B
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

MARKER_COLORS = [theme.MUTED, theme.BLUE, theme.AMBER, theme.ACCENT]


class Histogram(QWidget):
    """Bars = share of the reference class in each bin; vertical lines = your numbers."""

    def __init__(self):
        super().__init__()
        self.st = None
        self.labels = []
        self.marks: list[tuple[str, float, str]] = []
        self.axis = ""
        self.fmt = lambda v: f"{v:+.1%}"
        self.setMinimumSize(420, 240)

    def set_data(self, st, labels, marks, axis=""):
        self.st, self.labels, self.marks, self.axis = st, labels, marks, axis
        self.update()

    def _x_of(self, v, x0, bw):
        """Pixel x of value v: inside its bin, linear between the bin's edges; tails sit mid-bar."""
        e = self.st["edges"]
        if v < e[0]:
            return x0 + bw * 0.5
        if v >= e[-1]:
            return x0 + bw * (len(e) + 0.5)
        for i in range(len(e) - 1):
            if e[i] <= v < e[i + 1]:
                return x0 + bw * (i + 1 + (v - e[i]) / (e[i + 1] - e[i]))
        return x0

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        st = self.st
        if not st or not st.get("n"):
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "No observations for this reference class.")
            return
        w, h = self.width(), self.height()
        left, right, top, bottom = 34, 10, 10 + 16 * len(self.marks), 34
        shares = st["shares"]
        nb = len(shares)
        bw = (w - left - right) / nb
        top_share = max(shares) or 1
        ph = h - top - bottom
        small = QFont(theme.mono_font(8))
        p.setFont(small)
        # y grid
        p.setPen(QPen(QColor(theme.BORDER), 1))
        for k in range(1, 5):
            y = top + ph - ph * k / 4
            p.drawLine(left, int(y), w - right, int(y))
            p.setPen(QColor(theme.FAINT))
            p.drawText(QRectF(0, y - 7, left - 4, 14), Qt.AlignRight | Qt.AlignVCenter, f"{top_share * k / 4:.0%}")
            p.setPen(QPen(QColor(theme.BORDER), 1))
        for i, s in enumerate(shares):
            bh = ph * s / top_share
            r = QRectF(left + i * bw + 1, top + ph - bh, bw - 2, bh)
            p.fillRect(r, QColor(theme.ACCENT_DIM))
            p.setPen(QColor(theme.ACCENT))
            p.drawLine(r.topLeft(), r.topRight())
        # x labels: each bar's lower edge; thinned out when bars are narrow
        p.setPen(QColor(theme.MUTED))
        step = 1 if bw >= 30 else 2
        for i, lab in enumerate(self.labels):
            if i % step and i != len(self.labels) - 1:
                continue
            p.drawText(QRectF(left + i * bw - 4, top + ph + 3, bw + 8, 14), Qt.AlignCenter, lab)
        p.setPen(QColor(theme.FAINT))
        p.drawText(QRectF(left, top + ph + 17, w - left - right, 14), Qt.AlignCenter, self.axis)
        # markers
        p.setFont(theme.mono_font(8))
        for k, (lab, v, col) in enumerate(self.marks):
            x = self._x_of(v, left, bw)
            p.setPen(QPen(QColor(col), 2, Qt.DashLine))
            p.drawLine(int(x), top - 2, int(x), top + ph)
            p.setPen(QColor(col))
            txt = f"{lab} {self.fmt(v)}"
            tw = p.fontMetrics().horizontalAdvance(txt)
            tx = min(max(left, x - tw / 2), w - right - tw)
            p.drawText(QRectF(tx, 4 + 16 * k, tw + 2, 14), Qt.AlignLeft | Qt.AlignVCenter, txt)


def _parse_pct(text):
    t = text.strip().replace(",", "").rstrip("%")
    if not t:
        return None
    try:
        return float(t) / 100
    except ValueError:
        return None


class BaseRatesPage(PanelPage):
    page_key = "base_rates"
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.model_result = None
        self.rdcf_projection = None
        self.sic = ""
        self.sic_desc = ""
        self.revenue = None          # subject LTM revenue (nominal $)
        self.rev_year = B.BASE_YEAR
        self.body_: dict = {}
        self._loading = False
        self._grid_cache = {}
        self.data = None
        self.source = None           # callable -> (model_result, reverse-DCF projection); read on every refresh

        ic, il = card()
        form = QFormLayout()
        self.measure = QComboBox()
        for k, v in B.METRICS.items():
            self.measure.addItem(v, k)
        self.horizon = QComboBox()
        for n in B.HORIZONS:
            self.horizon.addItem(f"{n} year{'s' if n > 1 else ''}", n)
        self.size = QComboBox()
        self.size.addItem("All sizes", None)
        for i, (_lo, _hi, lab) in enumerate(B.SIZE_BINS):
            self.size.addItem(lab, i)
        self.industry = QComboBox()
        self.band = QComboBox()
        self.band.addItem("Any starting margin", None)
        for i, (_lo, _hi, lab) in enumerate(B.MARGIN_BANDS):
            self.band.addItem(f"Started at {lab}", i)
        self.excl_fin = QCheckBox("Leave out financials")
        self.excl_fin.setToolTip("Drop SIC 6000-6799: banks, insurers, REITs, funds.")
        self.mine = QLineEdit()
        self.mine.setFont(self.mono)
        self.mine.setPlaceholderText("e.g. 8.0")
        form.addRow("Measure", self.measure)
        form.addRow("Over", self.horizon)
        form.addRow("Size (2025 $)", self.size)
        form.addRow("Industry", self.industry)
        self.band_label = QLabel("Starting margin")
        form.addRow(self.band_label, self.band)
        form.addRow("", self.excl_fin)
        self.mine_label = QLabel("Your number (%)")
        form.addRow(self.mine_label, self.mine)
        il.addLayout(form)
        self.who = grid.note("", theme.MUTED)
        il.addWidget(self.who)
        self.src = grid.note("")
        il.addWidget(self.src)
        il.addStretch()
        for c in (self.measure, self.horizon, self.size, self.industry, self.band):
            c.setMinimumContentsLength(14)
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        ic.setMinimumWidth(320)
        ic.setMaximumWidth(420)
        p_in = self.add_panel("inputs", "REFERENCE CLASS", ic, Qt.LeftDockWidgetArea)
        for c in (self.measure, self.horizon, self.size, self.industry, self.band):
            c.currentIndexChanged.connect(self._edited)
        self.excl_fin.toggled.connect(self._edited)
        self.mine.editingFinished.connect(self._edited)

        hc, hl = card()
        self.headline = QLabel("")
        self.headline.setWordWrap(True)
        self.headline.setStyleSheet(f"color: {theme.TEXT}; font-size: 15px; font-weight: 600; background: transparent;")
        hl.addWidget(self.headline)
        self.hist = Histogram()
        hl.addWidget(self.hist, 1)
        self.stats_t = grid.table()
        self.stats_t.setMaximumHeight(110)
        hl.addWidget(self.stats_t)
        p_h = self.add_panel("distribution", "WHAT COMPANIES LIKE THIS ONE DID", hc, right_of=p_in)

        mc, ml = card()
        self.marks_t = grid.table()
        ml.addWidget(self.marks_t, 1)
        ml.addWidget(grid.note("Share that did at least as well: of every company-window in the reference class, "
                               "the fraction whose result was at or above that number. History = this company's "
                               "own last N fiscal years. Model and Reverse DCF are over the same N years from LTM."))
        p_m = self.add_panel("markers", "WHERE YOUR NUMBERS SIT", mc, below=p_h)

        gc, gl = card()
        self.grid_t = grid.table()
        gl.addWidget(self.grid_t, 1)
        self.grid_note = grid.note("")
        gl.addWidget(self.grid_note)
        p_g = self.add_panel("by_size", "BY SIZE AND HORIZON", gc, right_of=p_h)

        lc, ll = card()
        self.list_t = grid.table()
        ll.addWidget(self.list_t, 1)
        self.list_note = grid.note("")
        ll.addWidget(self.list_note)
        p_l = self.add_panel("who", "WHO DID IT", lc, below=p_g)
        self.resizeDocks([p_in, p_h, p_g], [360, 640, 520], Qt.Horizontal)
        self.resizeDocks([p_h, p_m], [520, 170], Qt.Vertical)
        self.resizeDocks([p_g, p_l], [330, 360], Qt.Vertical)
        self.finish_layout()

    # ----- data in -----
    def set_company(self, profile: dict | None, body: dict | None):
        prof = profile or {}
        self.sic = str(prof.get("sic") or "")
        self.sic_desc = prof.get("sicDescription") or ""
        self.body_ = dict(body or {})
        self._grid_cache.clear()
        self._loading = True
        self.industry.clear()
        self.industry.addItem("All industries", "all")
        div = B.sic_division(self.sic)
        if div:
            self.industry.addItem(f"Same division: {div}", "division")
        if self.sic:
            self.industry.addItem(f"Same SIC {self.sic.zfill(4)[:2]}xx ({self.sic_desc or 'SIC ' + self.sic})", "sic2")
        self._loading = False

    def set_model(self, model_result, rdcf_projection=None, redraw=True):
        self.model_result, self.rdcf_projection = model_result, rdcf_projection
        self.revenue = None
        if model_result is not None:
            h = model_result.history
            ltm = next((r for r in h if r["kind"] == "LTM"), h[-1] if h else None)
            if ltm and ltm.get("revenue"):
                self.revenue = ltm["revenue"]
                self.rev_year = min(ltm["end"].year, B.BASE_YEAR) if ltm.get("end") else B.BASE_YEAR
        if redraw and self.isVisible():
            self.refresh()

    def body(self) -> dict:
        return dict(self.body_)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    # ----- interaction -----
    def _query(self) -> B.Query:
        metric = self.measure.currentData() or "sales"
        return B.Query(metric=metric, horizon=self.horizon.currentData() or 5, size=self.size.currentData(),
                       industry=self.industry.currentData() or "all", sic=self.sic,
                       band=self.band.currentData() if metric == "margin" else None,
                       exclude_financials=self.excl_fin.isChecked())

    def _edited(self, *_):
        if self._loading:
            return
        q = self._query()
        b = self.body_
        b.update(metric=q.metric, horizon=q.horizon, size=q.size, industry=q.industry, band=q.band,
                 exclude_financials=q.exclude_financials)
        mine = b.setdefault("mine", {})
        key = f"{q.metric}_{q.horizon}"
        v = _parse_pct(self.mine.text())
        if self.sender() is self.mine:
            if v is None:
                mine.pop(key, None)
            else:
                mine[key] = v
        self.changed.emit(self.body())
        self.refresh()

    def _restore_controls(self):
        """Put the saved reference class in the controls; size and margin band default to this company's."""
        b = self.body_
        self._loading = True
        self.measure.setCurrentIndex(max(0, self.measure.findData(b.get("metric", "sales"))))
        self.horizon.setCurrentIndex(max(0, self.horizon.findData(b.get("horizon", 5))))
        size = b.get("size", "auto")
        if size == "auto" or "size" not in b:
            size = B.size_bin(B.to_real(self.revenue, self.rev_year)) if self.revenue else None
        self.size.setCurrentIndex(max(0, self.size.findData(size)))
        self.industry.setCurrentIndex(max(0, self.industry.findData(b.get("industry", "all"))))
        band = b.get("band", "auto")
        if band == "auto" or "band" not in b:
            m = self._ltm_margin()
            band = B.margin_band(m) if m is not None else None
        self.band.setCurrentIndex(max(0, self.band.findData(band)))
        self.excl_fin.setChecked(bool(b.get("exclude_financials", False)))
        q = self._query()
        v = (b.get("mine") or {}).get(f"{q.metric}_{q.horizon}")
        self.mine.setText("" if v is None else f"{v * 100:.1f}")
        is_m = q.metric == "margin"
        self.band.setVisible(is_m)
        self.band_label.setVisible(is_m)
        self._loading = False

    def _ltm_margin(self):
        if self.model_result is None:
            return None
        h = self.model_result.history
        ltm = next((r for r in h if r["kind"] == "LTM"), h[-1] if h else None)
        return ltm.get("margin") if ltm else None

    def refresh(self):
        if self.source is not None:
            self.set_model(*self.source(), redraw=False)
        if self.data is None:
            try:
                self.data = B.load()
            except (OSError, ValueError) as e:
                self.headline.setText(f"Base-rate dataset not found ({e}). Run scripts/build_base_rates.py.")
                return
        self._restore_controls()
        q = self._query()
        res = B.observations(q, self.data)
        obs = res["obs"]
        st = B.stats([o["value"] for o in obs], q.metric)
        mine = _parse_pct(self.mine.text())
        marks = [(lab, v) for lab, v in B.markers(q.metric, q.horizon, self.model_result, self.rdcf_projection)]
        if mine is not None:
            marks.append(("Your number", mine))
        cols = {"History": theme.MUTED, "Your Model": theme.BLUE, "Price implies": theme.AMBER,
                "Your number": theme.ACCENT}
        colored = [(lab, v, next((c for k, c in cols.items() if lab.startswith(k)), theme.TEXT)) for lab, v in marks]
        edges = st.get("edges") or (B.MARGIN_EDGES if q.metric == "margin" else B.GROWTH_EDGES)
        labels = [f"<{round(edges[0] * 100, 1):g}"] + [f"{round(e * 100, 1):g}" for e in edges]
        axis = ("change in operating margin, points (bar starts at)" if q.metric == "margin" else
                f"{q.horizon}-year CAGR, % (bar starts at)") + "  ·  bar height = share of the class"
        self.hist.fmt = lambda v: _v(v, q)
        self.hist.set_data(st, labels, colored, axis)
        self.mine_label.setText("Your number (pts)" if q.metric == "margin" else "Your number (%)")
        self._who(q, res)
        self._headline(q, st, marks)
        self._stats(q, st)
        self._marks(q, st, marks)
        self._grid(q, mine)
        self._list(q, obs, mine)

    def _who(self, q, res):
        d = self.data
        cls = []
        cls.append(self.size.currentText() if q.size is not None else "any size")
        cls.append(self.industry.currentText().replace("Same ", "") if q.industry != "all" else "all industries")
        if q.metric == "margin" and q.band is not None:
            cls.append(f"starting margin {B.MARGIN_BANDS[q.band][2]}")
        rev = ""
        if self.revenue:
            real = B.to_real(self.revenue, self.rev_year)
            rev = f"LTM revenue ${self.revenue / 1e6:,.0f}M" + (
                f" (${real / 1e6:,.0f}M in 2025 $). " if abs(real / self.revenue - 1) > 0.005 else ". ")
        comp = len({o["cik"] for o in res["obs"]})
        self.who.setText(f"{rev}Reference class: {', '.join(cls)}. {len(res['obs']):,} company-windows from "
                         f"{comp:,} companies." + (f" {res['excluded']:,} left out because {res['reason']}."
                                                     if res["excluded"] else ""))
        self.src.setText(f"Data: SEC XBRL annual figures, every US filer, fiscal years CY{d['first']}-CY{d['last']} "
                         f"({d['companies']:,} companies). Method: {B.BOOK_SOURCE}. Growth is nominal and includes "
                         f"acquisitions; size buckets are inflation-adjusted with CPI-U. Windows overlap (one per "
                         f"company per starting year) and only companies reporting at both ends count.")

    def _headline(self, q, st, marks):
        if not st.get("n"):
            self.headline.setText("No companies in this reference class. Widen it (size, industry).")
            return
        unit = "points" if q.metric == "margin" else ""
        what = {"sales": "revenue CAGR", "earnings": "net income CAGR", "margin": "change in operating margin"}[q.metric]
        med = f"{st['median']:+.1%}".replace("%", " pts") if q.metric == "margin" else f"{st['median']:.1%}"
        text = f"Median {q.horizon}-year {what}: {med}. Middle half: {_v(st['p25'], q)} to {_v(st['p75'], q)}."
        model = next((v for lab, v in marks if lab == "Your Model"), None)
        if model is not None:
            text += f" Your Model's {_v(model, q)} was matched or beaten by {B.share_at_or_above(st, model):.0%}."
        self.headline.setText(text + ("" if unit else ""))

    def _stats(self, q, st):
        cols = ["N", "Median", "Mean", "Std dev", "P10", "P25", "P75", "P90"]
        rows = ["This class"]
        book = B.book_row(self.revenue, self.rev_year) if q.metric == "sales" and self.revenue and \
            q.industry == "all" else None
        if book:
            rows.append("2016 book")
        grid.reset(self.stats_t, rows, cols)
        if st.get("n"):
            vals = [f"{st['n']:,}"] + [_v(st[k], q) for k in ("median", "mean", "sd", "p10", "p25", "p75", "p90")]
            for j, t in enumerate(vals):
                self.stats_t.setItem(0, j, grid.item(t, self.mono, bold=j == 1))
        if book:
            n = q.horizon
            for j, t in [(1, book["median"][n]), (2, book["mean"][n]), (3, book["sd"][n])]:
                self.stats_t.setItem(1, j, grid.item(f"{t:.1f}%", self.mono, color=theme.MUTED))
            self.stats_t.setItem(1, 0, grid.item("", self.mono, tip=f"{B.BOOK_SOURCE}. Bucket {book['label']}."))
            self.stats_t.verticalHeaderItem(1).setToolTip(f"{B.BOOK_SOURCE}. Bucket {book['label']}.")
        theme.fit_columns(self.stats_t)

    def _marks(self, q, st, marks):
        grid.reset(self.marks_t, [lab for lab, _v2 in marks] or ["(none)"],
                   ["Value", "Share that did at least as well", "Percentile"])
        if not marks:
            self.marks_t.setItem(0, 0, grid.item("Load a company and its Model, or type your number.", right=False,
                                                 color=theme.FAINT))
        for i, (lab, v) in enumerate(marks):
            s = B.share_at_or_above(st, v)
            self.marks_t.setItem(i, 0, grid.item(_v(v, q), self.mono, bold=True))
            col = theme.RED if s is not None and s < 0.10 else (theme.AMBER if s is not None and s < 0.25 else None)
            self.marks_t.setItem(i, 1, grid.item("" if s is None else f"{s:.0%}", self.mono, color=col))
            self.marks_t.setItem(i, 2, grid.item("" if s is None else _ordinal(round((1 - s) * 100)), self.mono,
                                                 color=theme.MUTED))
        theme.fit_columns(self.marks_t)

    def _grid(self, q, mine):
        """Median by size (rows) x horizon (cols) for this measure and industry; with your number, the share
        that did at least as well instead."""
        key = (q.metric, q.industry, q.band, q.exclude_financials)
        if key not in self._grid_cache:
            cells = {}
            for n in B.HORIZONS:
                res = B.observations(B.Query(**{**q.__dict__, "horizon": n, "size": None}), self.data)
                by = {}
                for o in res["obs"]:
                    by.setdefault(B.size_bin(o["real0"]), []).append(o["value"])
                for i in range(len(B.SIZE_BINS)):
                    cells[(i, n)] = B.stats(by.get(i, []), q.metric)
            self._grid_cache[key] = cells
        cells = self._grid_cache[key]
        cols = [f"{n}y" for n in B.HORIZONS]
        grid.reset(self.grid_t, [lab for _lo, _hi, lab in B.SIZE_BINS], cols)
        mine_key = mine is not None
        for i in range(len(B.SIZE_BINS)):
            for j, n in enumerate(B.HORIZONS):
                st = cells[(i, n)]
                if not st.get("n") or st["n"] < 20:
                    txt, col = ("" if not st.get("n") else "n<20"), theme.FAINT
                elif mine_key and n == q.horizon:
                    s = B.share_at_or_above(st, mine)
                    txt, col = f"{s:.0%} ≥", theme.ACCENT
                else:
                    txt, col = _v(st["median"], q, short=True), None
                hi = (q.size == i and n == q.horizon)
                self.grid_t.setItem(i, j, grid.item(txt, self.mono, color=theme.AMBER if hi else col, bold=hi,
                                                    tip=f"n = {st.get('n', 0):,}"))
        theme.fit_columns(self.grid_t)
        self.grid_note.setText("Median result for each starting size and window"
                               + (" (margin change in points)" if q.metric == "margin" else "") + ", hover for N. "
                               + ("In your horizon's column: share at or above your number. " if mine_key else "")
                               + "Highlighted: this company's size and the window you picked.")

    def _list(self, q, obs, mine):
        cut = mine
        if cut is None:
            cut = next((v for lab, v in B.markers(q.metric, q.horizon, self.model_result, self.rdcf_projection)
                        if lab == "Your Model"), None)
        sel = sorted([o for o in obs if cut is None or o["value"] >= cut], key=lambda o: -o["value"])
        shown = sel[:300]
        cols = ["Company", "Years", "Start revenue ($M)", "Result"]
        grid.reset(self.list_t, [str(i + 1) for i in range(len(shown))], cols)
        for i, o in enumerate(shown):
            self.list_t.setItem(i, 0, grid.item(o["name"].title()[:30], right=False,
                                                tip=f"CIK {o['cik']} · SIC {o['sic']}"))
            self.list_t.setItem(i, 1, grid.item(f"{o['start']}-{o['end']}", self.mono, color=theme.MUTED))
            self.list_t.setItem(i, 2, grid.item(f"{o['rev0'] / 1e6:,.0f}", self.mono))
            self.list_t.setItem(i, 3, grid.item(_v(o["value"], q), self.mono, color=theme.ACCENT))
        theme.fit_columns(self.list_t)
        n_co = len({o["cik"] for o in sel})
        self.list_note.setText(
            (f"{len(sel):,} windows from {n_co:,} companies did at least {_v(cut, q)}" if cut is not None else
             "Every window in the class, best first") + (f" (top 300 shown)." if len(sel) > 300 else ".")
            + " Ask of each: organic or bought? What did it look like at the start?")


def _v(x, q, short=False):
    if x is None:
        return ""
    if q.metric == "margin":
        return f"{x * 100:+.1f}" + ("" if short else " pts")
    return f"{x:.1%}"


def _ordinal(n: int) -> str:
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"
