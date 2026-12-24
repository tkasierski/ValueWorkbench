"""BUFFETT STYLE tab: owner earnings by year, your assumptions, and the valuation.

Everything you can change is on the left (assumptions) or in blue cells in the
owner-earnings grid (nonrecurring gains, extra working capital, growth capex).
Every change recomputes instantly and is saved with a timestamp.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..analysis.buffett import MAINT_METHODS, BuffettAssumptions, BuffettResult, compute
from . import theme
from .panels import PanelPage
from .versions import VersionsPanel

EDITABLE = {"Nonrecurring gains (losses)": "nonrecurring", "Additional WC requirements": "extra_wc",
            "Growth capex": "growth_capex_override", "Owner earnings: your figure": "oe_override",
            "Maintenance capex (selected)": "maint_override"}
WC_ROW = "+ Working-capital cash effect"


def mm(v):
    if v is None:
        return ""
    x = v / 1e6
    return f"({abs(x):,.1f})" if x < 0 else f"{x:,.1f}"


def pct(v, digits=1):
    return "" if v is None else f"{v * 100:,.{digits}f}%"


def usd(v):
    return "" if v is None else f"${v:,.2f}"


def card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    f.setStyleSheet(f"#Card {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 12, 14, 12)
    if title:
        t = QLabel(title)
        t.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; letter-spacing: 1px; background: transparent;")
        lay.addWidget(t)
    return f, lay


class Stat(QWidget):
    def __init__(self, label: str):
        super().__init__()
        self.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.k = QLabel(label)
        self.k.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.v = QLabel("—")
        f = theme.mono_font(16)
        f.setBold(True)
        self.v.setFont(f)
        self.v.setStyleSheet("background: transparent;")
        lay.addWidget(self.k)
        lay.addWidget(self.v)

    def set(self, text: str, color: str | None = None):
        self.v.setText(text or "—")
        self.v.setStyleSheet(f"background: transparent; color: {color or theme.TEXT};")


class BuffettPage(PanelPage):
    page_key = "buffett"
    changed = Signal(dict)          # assumptions to save
    fetch_price = Signal()

    def __init__(self):
        super().__init__()
        self.a = BuffettAssumptions()
        self.st = None
        self.result: BuffettResult | None = None
        self._loading = False
        self.mono = theme.mono_font(10)

        # ----- left: assumptions -----
        left, ll = card()
        left.setMinimumWidth(300)
        left.setMaximumWidth(380)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)

        def spin(lo, hi, step, dec, suffix):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setDecimals(dec)
            s.setSuffix(suffix)
            s.valueChanged.connect(self._edited)
            return s

        self.price = spin(0, 1e6, 0.5, 2, "")
        self.price.setPrefix("$ ")
        self.price_src = QLabel("")
        self.price_src.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        self.price_src.setWordWrap(True)
        fetch = QPushButton("Fetch price")
        fetch.clicked.connect(self.fetch_price.emit)
        self.rate = spin(0, 30, 0.25, 2, " %")
        self.growth = spin(-10, 20, 0.25, 2, " %")
        self.mos = spin(0, 90, 5, 0, " %")
        self.haircut = spin(0, 90, 5, 0, " %")
        self.window = QSpinBox()
        self.window.setRange(1, 15)
        self.window.valueChanged.connect(self._edited)
        self.iwindow = QSpinBox()
        self.iwindow.setRange(1, 15)
        self.iwindow.valueChanged.connect(self._edited)
        self.rou = QCheckBox("Include lease ROU assets in asset base")
        self.rou.stateChanged.connect(self._edited)
        self.oe_basis = QComboBox()
        for k, v in (("average", "Average of the last N periods"), ("min10", "Lowest of the last 10 fiscal years"),
                     ("yours", "My own number")):
            self.oe_basis.addItem(v, k)
        self.oe_basis.currentIndexChanged.connect(self._edited)
        self.oe_yours = spin(-1e7, 1e7, 10, 1, " $mm")
        self.method = QComboBox()
        for k, v in MAINT_METHODS.items():
            self.method.addItem(v, k)
        self.method.currentIndexChanged.connect(self._edited)

        form.addRow("Share price", self.price)
        form.addRow("", fetch)
        form.addRow("", self.price_src)
        form.addRow("Discount rate (risk-free)", self.rate)
        form.addRow("Inflationary growth", self.growth)
        form.addRow("Required margin of safety", self.mos)
        self.oe_basis.setToolTip("Which owner earnings go into the perpetuity value")
        form.addRow("Value is based on", self.oe_basis)
        form.addRow("Your owner earnings", self.oe_yours)
        form.addRow("Normalize over (periods)", self.window)
        form.addRow("Downside earnings hit", self.haircut)
        ll.addLayout(form)
        sep = QLabel("MAINTENANCE CAPEX")
        sep.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; letter-spacing: 1px; background: transparent; margin-top: 10px;")
        ll.addWidget(sep)
        ll.addWidget(self.method)
        f2 = QFormLayout()
        f2.addRow("Asset intensity avg (periods)", self.iwindow)
        ll.addLayout(f2)
        ll.addWidget(self.rou)
        hint = QLabel("Blue cells in the grid are yours: nonrecurring gains, extra working capital, and a "
                      "growth-capex figure per year (e.g. from management commentary). Clear a cell to go back "
                      "to the estimate.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.FAINT}; background: transparent; margin-top: 10px;")
        ll.addWidget(hint)
        ll.addStretch()
        p_left = self.add_panel("assumptions", "ASSUMPTIONS", left, Qt.LeftDockWidgetArea)

        # ----- middle: owner earnings grid -----
        mid, ml = card()
        self.grid = QTableWidget()
        self.grid.verticalHeader().setDefaultSectionSize(26)
        self.grid.setShowGrid(False)
        self.grid.setAlternatingRowColors(True)
        self.grid.itemChanged.connect(self._cell_edited)
        self._wc_open = False
        self.grid.verticalHeader().setSectionsClickable(True)
        self.grid.verticalHeader().sectionClicked.connect(self._header_clicked)
        self.grid.cellClicked.connect(lambda r, _c: self._header_clicked(r))
        self.grid.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        # keep the latest periods (LTM) in view whenever the grid is resized
        self.grid.horizontalScrollBar().rangeChanged.connect(
            lambda _lo, hi: self.grid.horizontalScrollBar().setValue(hi))
        ml.addWidget(self.grid)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet(f"color: {theme.AMBER}; background: transparent;")
        ml.addWidget(self.notes)
        p_mid = self.add_panel("owner_earnings", "OWNER EARNINGS  ·  $mm", mid, right_of=p_left)

        # ----- right: valuation -----
        val, vl = card()
        val.setMinimumWidth(380)
        val.setMaximumWidth(460)
        g = QGridLayout()
        self.s_iv, self.s_px, self.s_mos = Stat("Intrinsic value / share"), Stat("Price"), Stat("Margin of safety")
        self.s_buy, self.s_pvgo, self.s_ret = Stat("Buy price"), Stat("PVGO % of price"), Stat("OE yield + g")
        for i, w in enumerate([self.s_iv, self.s_px, self.s_mos, self.s_buy, self.s_pvgo, self.s_ret]):
            g.addWidget(w, i // 2, i % 2)
        vl.addLayout(g)
        self.s_oe = QLabel("")
        self.s_oe.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.s_oe.setWordWrap(True)
        vl.addWidget(self.s_oe)
        self.oe_hist = QTableWidget(4, 4)
        self.oe_hist.setHorizontalHeaderLabels(["Owner earnings", "Avg $mm", "CAGR", "Smoothed CAGR"])
        self.oe_hist.horizontalHeaderItem(2).setToolTip("First to last fiscal year in the window (n-1 years of growth)")
        self.oe_hist.horizontalHeaderItem(3).setToolTip("3-year average at each end, so one lumpy year doesn't drive it "
                                                        "(n-3 years apart). Blank if either average is zero or negative.")
        self._table_style(self.oe_hist)
        self.oe_hist.verticalHeader().setVisible(False)
        vl.addWidget(self.oe_hist)
        vl.addStretch()
        p_val = self.add_panel("valuation", "VALUATION  ·  IN-PLACE, NORMALIZED", val, right_of=p_mid)

        down, dl = card()
        self.down = QTableWidget(3, 3)
        self.down.setHorizontalHeaderLabels(["Case", "Value", "vs price"])
        self._table_style(self.down)
        self.down.verticalHeader().setVisible(False)
        self.down.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        dl.addWidget(self.down)
        dl.addStretch()
        p_down = self.add_panel("downside", "DOWNSIDE", down, below=p_val)

        sens, sl = card()
        self.sens = QTableWidget(5, 5)
        self._table_style(self.sens)
        self.sens.horizontalHeader().setMinimumHeight(28)
        sl.addWidget(self.sens)
        sl.addStretch()
        self.add_panel("sensitivity", "VALUE / SHARE  ·  RATE × GROWTH", sens, below=p_down)
        self.versions = VersionsPanel("Value / sh")
        vw, vwl = card()
        vwl.addWidget(self.versions)
        self.add_panel("versions", "VERSIONS", vw, below=p_left)
        self.resizeDocks([p_left, p_mid, p_val], [320, 700, 400], Qt.Horizontal)
        self.finish_layout()

    def _table_style(self, t: QTableWidget):
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.verticalHeader().setDefaultSectionSize(26)
        t.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._fit_height(t)

    @staticmethod
    def _fit_height(t: QTableWidget):
        """Exactly as tall as its rows (the old fixed guess clipped the last row)."""
        head = max(t.horizontalHeader().sizeHint().height(), 28)
        t.setFixedHeight(head + 26 * t.rowCount() + 2 * t.frameWidth() + 2)

    # ----- data in -----
    def set_data(self, statements, assumptions: dict | None, price_hint=None):
        self.st = statements
        self.a = BuffettAssumptions.from_dict(assumptions) if assumptions else BuffettAssumptions()
        if self.a.price is None and price_hint is not None:
            self.a.price = price_hint.price
            self.price_src.setText(f"{price_hint.source}, {price_hint.as_of[:16]} UTC")
        self._push_to_widgets()
        self.recompute()

    def set_price(self, quote):
        if quote is None:
            self.price_src.setText("Couldn't fetch a price. Type one in.")
            return
        self.price_src.setText(f"{quote.source}, {quote.as_of[:16]} UTC")
        self.price.setValue(quote.price)

    def _push_to_widgets(self):
        self._loading = True
        a = self.a
        self.price.setValue(a.price or 0.0)
        self.rate.setValue(a.discount_rate * 100)
        self.growth.setValue(a.growth * 100)
        self.mos.setValue(a.required_mos * 100)
        self.haircut.setValue(a.downside_haircut * 100)
        self.window.setValue(a.window)
        self.oe_basis.setCurrentIndex(max(self.oe_basis.findData(a.oe_basis), 0))
        self.oe_yours.setValue((a.oe_yours or 0) / 1e6)
        self.oe_yours.setEnabled(a.oe_basis == "yours")
        self.window.setEnabled(a.oe_basis == "average")
        self.iwindow.setValue(a.intensity_window)
        self.rou.setChecked(a.include_rou_in_assets)
        self.method.setCurrentIndex(max(self.method.findData(a.maint_method), 0))
        self._loading = False

    def _edited(self, *_):
        if self._loading or self.st is None:
            return
        a = self.a
        a.price = self.price.value() or None
        a.discount_rate = self.rate.value() / 100
        a.growth = self.growth.value() / 100
        a.required_mos = self.mos.value() / 100
        a.downside_haircut = self.haircut.value() / 100
        a.window = self.window.value()
        a.oe_basis = self.oe_basis.currentData()
        a.oe_yours = self.oe_yours.value() * 1e6 if a.oe_basis == "yours" else a.oe_yours
        self.oe_yours.setEnabled(a.oe_basis == "yours")
        self.window.setEnabled(a.oe_basis == "average")
        a.intensity_window = self.iwindow.value()
        a.include_rou_in_assets = self.rou.isChecked()
        a.maint_method = self.method.currentData()
        self.recompute()
        self.changed.emit(self.body())

    def _cell_edited(self, item: QTableWidgetItem):
        if self._loading:
            return
        label = self.grid.verticalHeaderItem(item.row()).text().strip().lstrip("▸▾ ")
        field = EDITABLE.get(label)
        if not field:
            return
        period = self.grid.horizontalHeaderItem(item.column()).text()
        store = getattr(self.a, field)
        text = item.text().replace(",", "").replace("(", "-").replace(")", "").strip()
        if text == "":
            store.pop(period, None)
        else:
            try:
                store[period] = float(text) * 1e6
            except ValueError:
                pass
        self.recompute()
        self.changed.emit(self.body())

    def _header_clicked(self, row: int):
        it = self.grid.verticalHeaderItem(row)
        if it and WC_ROW in it.text():
            self._wc_open = not self._wc_open
            if self.result is not None:
                self._render_grid(self.result)

    def _wc_rows(self):
        """The working-capital change lines behind the total, with the sign they carry into it."""
        from ..edgar.taxonomy import by_key
        items = by_key()
        out = []
        short = {"ChgReceivables": "receivables", "ChgInventory": "inventory", "ChgPayables": "payables",
                 "ChgOtherAssets": "other op. assets", "ChgAccrued": "accrued liabilities",
                 "ChgDeferredRevenue": "deferred revenue", "ChgIncomeTaxes": "income taxes payable",
                 "ChgOtherNoncurrentAssets": "other long-term assets",
                 "ChgOtherNoncurrentLiabilities": "other long-term liabs",
                 "ChgOperatingCapital": "operating capital (combined)"}
        for sign, key in items["WCCashEffect"].formula:
            lab = short.get(key) or (items[key].label if key in items else key)
            out.append((f"      {lab}",
                        lambda x, k=key, sg=sign: mm(None if self.st.value(k, x.period) is None
                                                     else sg * self.st.value(k, x.period)), "muted"))
        return out

    def body(self) -> dict:
        d = self.a.to_dict()
        r = self.result
        if r is not None:
            d["_result"] = {"value_per_share": r.value_per_share, "price": r.price, "buy_price": r.buy_price}
        return d

    def set_versions(self, versions):
        self.versions.set_versions(versions)

    # ----- render -----
    def recompute(self):
        if self.st is None:
            return
        r = self.result = compute(self.st, self.a)
        self._render_grid(r)
        self._render_valuation(r)

    def _render_grid(self, r: BuffettResult):
        self._loading = True
        rows = [
            ("Sales", lambda x: mm(x.sales), None),
            ("  growth", lambda x: pct(x.sales_growth), None),
            ("Net income", lambda x: mm(x.net_income), None),
            ("Nonrecurring gains (losses)", lambda x: mm(x.nonrecurring) if x.nonrecurring else "", "edit"),
            ((("▾ " if self._wc_open else "▸ ") + WC_ROW), lambda x: mm(x.wc_cash_effect), None),
            *(self._wc_rows() if self._wc_open else []),
            ("+ D&A", lambda x: mm(x.da), None),
            ("Additional WC requirements", lambda x: mm(x.extra_wc) if x.extra_wc else "", "edit"),
            ("= Buffett's operating cash flow", lambda x: mm(x.buffett_ocf), "bold"),
            ("PP&E capex", lambda x: mm(x.capex_ppe), None),
            ("+ Cash acquisitions", lambda x: mm(x.acquisitions), None),
            ("= Total capex", lambda x: mm(x.total_capex), None),
            ("Asset base (PP&E" + (" + ROU)" if self.a.include_rou_in_assets else ")"), lambda x: mm(x.asset_base), None),
            ("  asset intensity", lambda x: pct(x.asset_intensity), None),
            ("Growth capex", lambda x: mm(x.growth_capex), "edit"),
            ("Maintenance capex (selected)", lambda x: mm(x.maint_capex), "edit"),
            ("  ref: D&A as maintenance", lambda x: mm(x.maint_alt["da"]), "muted"),
            ("  ref: reported PP&E capex", lambda x: mm(x.maint_alt["reported_ppe"]), "muted"),
            ("Owner earnings: your figure", lambda x: mm(x.owner_earnings) if x.period in self.a.oe_override else "", "edit"),
            ("= Owner earnings", lambda x: mm(x.owner_earnings), "accent"),
            ("  owner earnings growth", lambda x: pct(x.oe_growth), None),
        ]
        self.grid.clear()
        self.grid.setRowCount(len(rows))
        self.grid.setColumnCount(len(r.rows))
        self.grid.setHorizontalHeaderLabels([x.period for x in r.rows])
        self.grid.setVerticalHeaderLabels([name for name, _, _ in rows])
        self.grid.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                 f"border: none; padding: 0px 6px; font-weight: 400; }}")
        for c, yr in enumerate(r.rows):
            in_window = yr.period in r.window_periods
            for i, (name, fn, style) in enumerate(rows):
                it = QTableWidgetItem(fn(yr))
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if style == "edit":
                    it.setFlags(it.flags() | Qt.ItemIsEditable)
                    store = getattr(self.a, EDITABLE[name.strip()])
                    if name.startswith(("Growth capex", "Maintenance capex")):
                        mine = yr.period in store
                    else:
                        mine = bool(it.text())
                    it.setForeground(QBrush(QColor(theme.BLUE if mine else theme.MUTED)))
                    it.setToolTip("Owner earnings: type your own figure ($mm) to replace the computed one; clear to reset"
                                  if name.startswith("Owner earnings") else "Editable: type $mm, clear to reset")
                else:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if style == "muted":
                    it.setForeground(QBrush(QColor(theme.FAINT)))
                if style == "accent":
                    it.setForeground(QBrush(QColor(theme.ACCENT if in_window else theme.MUTED)))
                    f = theme.mono_font(10)
                    f.setBold(True)
                    it.setFont(f)
                if style == "bold":
                    f = theme.mono_font(10)
                    f.setBold(True)
                    it.setFont(f)
                if name.startswith("Maintenance") and yr.flags:
                    it.setBackground(QBrush(QColor(theme.AMBER_BG)))
                    it.setToolTip("\n".join(yr.flags))
                self.grid.setItem(i, c, it)
        theme.fit_columns(self.grid)
        # latest periods are what matter: show the right end first
        last = self.grid.columnCount() - 1
        if last >= 0:
            QTimer.singleShot(0, lambda: self.grid.scrollToItem(self.grid.item(0, last)))
        notes = list(r.notes)
        floored = [x.period for x in r.rows if any("floored" in f for f in x.flags)]
        if floored:
            notes.append(f"Maintenance capex floored at 0 in {', '.join(floored)}: estimated growth capex exceeded "
                         f"total capex. Consider your own growth-capex figure or another method.")
        self.notes.setText("\n".join(notes))
        self._loading = False

    def _render_valuation(self, r: BuffettResult):
        good, bad = theme.ACCENT, theme.RED
        self.s_iv.set(usd(r.value_per_share))
        self.s_px.set(usd(r.price))
        self.s_mos.set(pct(r.margin_of_safety), good if (r.margin_of_safety or 0) >= self.a.required_mos else
                       (bad if (r.margin_of_safety or 0) < 0 else theme.AMBER))
        self.s_buy.set(usd(r.buy_price))
        self.s_pvgo.set(pct(r.pvgo_pct_price), bad if (r.pvgo_pct_price or 0) > 0.70 else None)
        self.s_ret.set(pct(r.expected_return_price))
        w = ", ".join(r.window_periods)
        basis = {"average": f"avg of {w}", "min10": f"lowest of last 10 FY: {w}", "yours": "your number"}
        self.s_oe.setText(f"Owner earnings in the perpetuity {mm(r.normalized_oe)}mm "
                          f"({basis.get(self.a.oe_basis, w)}) · "
                          f"{(r.shares or 0) / 1e6:,.1f}mm diluted shares · avg asset intensity {pct(r.avg_intensity)}. "
                          f"PVGO above 70% of price is your automatic no-go."
                          + "".join(f"\nOwner earnings CAGR, last {n} FY: "
                                    f"{pct(h.get('cagr')) if h.get('cagr') is not None else 'n/m'}"
                                    f" (smoothed {pct(h.get('cagr_smooth')) if h.get('cagr_smooth') is not None else 'n/m'})"
                                    for n, h in ((n, r.oe_history.get(n)) for n in (5, 10)) if h))
        for i, n in enumerate((3, 5, 7, 10)):
            h = r.oe_history.get(n) or {}
            for c, text in enumerate([f"Last {n} FY" + (f" ({h['n']} with data)" if h and h["n"] < n else ""),
                                      mm(h.get("avg")), pct(h.get("cagr")) if h.get("cagr") is not None else
                                      ("n/m" if h else ""), pct(h.get("cagr_smooth"))]):
                it = QTableWidgetItem(text)
                if c == 2 and h and h.get("cagr") is None:
                    it.setToolTip(f"No CAGR: {h.get('why')}")
                elif c == 0 and not h:
                    it.setToolTip(f"Needs {n} fiscal years")
                if c:
                    it.setFont(self.mono)
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.oe_hist.setItem(i, c, it)
        for i, (name, v, loss, desc) in enumerate(r.downside):
            for c, text in enumerate([name, usd(v), pct(loss)]):
                it = QTableWidgetItem(text)
                it.setToolTip(desc)
                if c:
                    it.setFont(self.mono)
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 2 and loss is not None:
                    it.setForeground(QBrush(QColor(bad if loss < 0 else good)))
                self.down.setItem(i, c, it)
        s = r.sensitivity
        self.sens.setHorizontalHeaderLabels([f"g {x * 100:.2f}%" for x in s["growths"]])
        self.sens.setVerticalHeaderLabels([f"r {x * 100:.2f}%" for x in s["rates"]])
        for i, row in enumerate(s["values"]):
            for j, v in enumerate(row):
                it = QTableWidgetItem("" if v is None else f"{v:,.2f}")
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if v is not None and r.price:
                    it.setForeground(QBrush(QColor(good if v >= r.price else theme.MUTED)))
                if i == 2 and j == 2:
                    it.setBackground(QBrush(QColor(theme.ACCENT_DIM)))
                self.sens.setItem(i, j, it)
