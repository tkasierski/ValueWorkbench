"""PORTFOLIO window: your positions, their risk together, and what a candidate would do to it."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QTableWidgetItem,
)

from ..analysis import portfolio as P
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage


def _pct(v, plus=False):
    return "" if v is None else (f"{v:+.1%}" if plus else f"{v:.1%}")


class PortfolioPage(PanelPage):
    page_key = "portfolio"
    changed = Signal(dict)

    def __init__(self, load_md=None, names=None, targets=None, statuses=None):
        """load_md(ticker) -> MarketData | None; names() -> NAMES tickers; targets(ticker) -> price target;
        statuses(ticker) -> Journal status."""
        super().__init__()
        self.setWindowTitle("ValueWorkbench · Portfolio")
        self.mono = theme.mono_font(10)
        self.load_md, self.names_fn = load_md, names or (lambda: [])
        self.targets_fn, self.status_fn = targets or (lambda t: None), statuses or (lambda t: "")
        self.positions: list[dict] = []
        self.cash = 0.0
        self.md: dict = {}
        self.result = None
        self._loading = False

        hc, hl = card()
        bar = QHBoxLayout()
        self.pick = QComboBox()
        self.pick.setMinimumWidth(110)
        bar.addWidget(self.pick)
        for text, slot in (("Add", self._add), ("Remove selected", self._remove), ("Refresh prices", self.refresh)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        bar.addStretch()
        lab = QLabel("Cash $")
        lab.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        bar.addWidget(lab)
        self.cash_box = QDoubleSpinBox()
        self.cash_box.setRange(0, 1e12)
        self.cash_box.setDecimals(0)
        self.cash_box.setGroupSeparatorShown(True)
        self.cash_box.setMinimumWidth(130)
        self.cash_box.editingFinished.connect(self._cash_changed)
        bar.addWidget(self.cash_box)
        hl.addLayout(bar)
        self.table = grid.table(editable=True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._edited)
        hl.addWidget(self.table, 1)
        hl.addWidget(grid.note("Type shares in the Shares column (blue). Weights include cash. Risk share is each "
                               "position's part of total portfolio variance: when it is much bigger than the weight, "
                               "that name drives the risk. Upside uses your price target."))
        p_h = self.add_panel("holdings", "HOLDINGS", hc, Qt.LeftDockWidgetArea)

        sc, sl = card()
        self.stats = grid.table()
        sl.addWidget(self.stats, 1)
        self.notes = grid.note("", theme.AMBER)
        sl.addWidget(self.notes)
        sc.setMinimumWidth(470)
        p_s = self.add_panel("risk", "PORTFOLIO  ·  5 YEARS MONTHLY", sc, right_of=p_h)

        cc, cl = card()
        self.corr = grid.table()
        cl.addWidget(self.corr, 1)
        cl.addWidget(grid.note("Monthly return correlations, same months for every name. Red = moves together."))
        p_c = self.add_panel("correlation", "CORRELATION", cc, below=p_h)

        dc, dl = card()
        self.down = grid.table()
        self.down.verticalHeader().setVisible(False)
        dl.addWidget(self.down, 1)
        dl.addWidget(grid.note("From CovarianceMatrix (your package): downside deviation at a 0% minimum return, "
                               "historical CVaR, drawdowns on monthly total returns."))
        p_d = self.add_panel("downside", "DOWNSIDE BY NAME", dc, right_of=p_c)

        wc, wl = card()
        row = QHBoxLayout()
        self.cand = QComboBox()
        self.cand.setMinimumWidth(110)
        self.trial = QDoubleSpinBox()
        self.trial.setRange(0.5, 50)
        self.trial.setValue(5.0)
        self.trial.setSuffix(" %")
        b = QPushButton("Try it")
        b.clicked.connect(self.what_if)
        for w in (QLabel("Add"), self.cand, QLabel("at"), self.trial, b):
            if isinstance(w, QLabel):
                w.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
            row.addWidget(w)
        row.addStretch()
        wl.addLayout(row)
        self.wi = grid.table()
        wl.addWidget(self.wi, 1)
        wl.addWidget(grid.note("Everything else, cash included, is scaled down to make room. It shows what the size "
                               "does to risk; whether to buy is yours."))
        self.add_panel("whatif", "WHAT IF", wc, below=p_s)
        self.resizeDocks([p_h, p_s], [1000, 460], Qt.Horizontal)
        self.resizeDocks([p_h, p_c], [430, 380], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_body(self, body: dict | None):
        body = body or {}
        self.positions = [dict(p) for p in body.get("positions", [])]
        self.cash = float(body.get("cash") or 0)
        self._loading = True
        self.cash_box.setValue(self.cash)
        self._loading = False
        self._fill_pickers()

    def body(self) -> dict:
        return {"positions": self.positions, "cash": self.cash}

    def _fill_pickers(self):
        held = {p["ticker"] for p in self.positions}
        names = self.names_fn()
        for box, items in ((self.pick, [t for t in names if t not in held]), (self.cand, names)):
            cur = box.currentText()
            box.clear()
            box.addItems(items)
            if cur in items:
                box.setCurrentText(cur)

    def refresh(self, *_, fetch=True):
        tickers = [p["ticker"] for p in self.positions]
        cand = self.cand.currentText()
        need = tickers + ([cand] if cand else [])
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for t in need:
                if fetch or t not in self.md:
                    self.md[t] = self.load_md(t) if self.load_md else None
        finally:
            QApplication.restoreOverrideCursor()
        self.compute()

    def _prices(self):
        return {t: (m.price if m else None) for t, m in self.md.items()}

    def _series(self, extra=None):
        series = {t: m.daily for t, m in self.md.items() if m and m.daily and
                  (t in {p["ticker"] for p in self.positions} or t == extra)}
        bench = next((m.bench_daily for m in self.md.values() if m and m.bench_daily), None)
        if bench:
            series[P.BENCH] = bench
        return P.returns_frame(series)

    def compute(self):
        prices = self._prices()
        w, total = P.weights(self.positions, prices, self.cash)
        targets = {p["ticker"]: self.targets_fn(p["ticker"]) for p in self.positions}
        try:
            self.result = P.analyse(self._series(), w, targets, prices) if w else None
        except Exception as e:  # noqa: BLE001
            self.result = {"notes": [f"Couldn't compute risk: {e}"], "names": []}
        self.total = total
        self.render()

    # ----- editing -----
    def _add(self):
        t = self.pick.currentText().strip().upper()
        if t and t not in {p["ticker"] for p in self.positions}:
            self.positions.append({"ticker": t, "shares": None})
            self._save()
            self._fill_pickers()
            self.refresh(fetch=False)

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedItems()}, reverse=True)
        for r in rows:
            if r < len(self.positions):
                del self.positions[r]
        if rows:
            self._save()
            self._fill_pickers()
            self.compute()

    def _edited(self, it: QTableWidgetItem):
        if self._loading or it.column() != 1 or it.row() >= len(self.positions):
            return
        try:
            self.positions[it.row()]["shares"] = float(it.text().replace(",", "")) if it.text().strip() else None
        except ValueError:
            self.positions[it.row()]["shares"] = None
        self._save()
        self.compute()

    def _cash_changed(self):
        if not self._loading:
            self.cash = self.cash_box.value()
            self._save()
            self.compute()

    def _save(self):
        self.changed.emit(self.body())

    # ----- view -----
    def render(self):
        self._loading = True
        r = self.result or {}
        prices = self._prices()
        w = r.get("weights") or P.weights(self.positions, prices, self.cash)[0]
        cols = ["Ticker", "Shares", "Price", "Value ($)", "Weight", "Risk share", "Upside to target", "Journal"]
        grid.reset(self.table, [""] * len(self.positions), cols)
        for i, p in enumerate(self.positions):
            t = p["ticker"]
            px = prices.get(t)
            val = (p.get("shares") or 0) * px if px else None
            rc = (r.get("rc") or {}).get(t)
            up = (r.get("upside") or {}).get(t)
            hot = rc is not None and w.get(t) and rc > 1.5 * w[t]
            cells = [grid.item(t, self.mono, right=False, bold=True),
                     QTableWidgetItem("" if p.get("shares") is None else f"{p['shares']:,.0f}"),
                     grid.item(f"{px:,.2f}" if px else "no price", self.mono, color=None if px else theme.FAINT),
                     grid.item(f"{val:,.0f}" if val else "", self.mono),
                     grid.item(_pct(w.get(t)), self.mono),
                     grid.item(_pct(rc), self.mono, color=theme.AMBER if hot else None,
                               tip="Share of portfolio variance. Amber: more than 1.5x its weight." if hot else ""),
                     grid.item(_pct(up, True), self.mono, color=theme.ACCENT if (up or 0) > 0 else theme.RED if up else None),
                     grid.item(self.status_fn(t) or "", color=theme.MUTED, right=False)]
            for j, it in enumerate(cells):
                if j != 1:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                else:
                    it.setFont(self.mono)
                    it.setForeground(QBrush(QColor(theme.BLUE)))
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(i, j, it)
        theme.fit_columns(self.table)
        self._loading = False

        total = getattr(self, "total", 0) or 0
        rows = [("Total value", f"${total:,.0f}"), ("Invested (ex cash)", _pct(r.get("stock_weight"))),
                ("Volatility, annual", _pct(r.get("vol"))), ("  S&P 500 (SPY)", _pct(r.get("bench_vol"))),
                ("Beta vs SPY", f"{r['beta']:.2f}" if r.get("beta") is not None else ""),
                ("Correlation with SPY", f"{r['corr_bench']:.2f}" if r.get("corr_bench") is not None else ""),
                ("Downside deviation, annual", _pct(r.get("downside_dev"))),
                ("Max drawdown (as now weighted)", _pct(r.get("max_dd"))),
                ("Diversification ratio", f"{r['div_ratio']:.2f}" if r.get("div_ratio") else ""),
                ("Effective number of names", f"{r['eff_n']:.1f}" if r.get("eff_n") else ""),
                ("Weighted upside to your targets", _pct(r.get("weighted_upside"), True) if r.get("upside_covered") else
                 "no targets set"),
                ("  share of value with a target", _pct(r.get("upside_covered"))),
                ("Months used", str(r.get("observations") or ""))]
        grid.reset(self.stats, [a for a, _b in rows], [""])
        self.stats.horizontalHeader().setVisible(False)
        for i, (_a, b) in enumerate(rows):
            self.stats.setItem(i, 0, grid.item(b, self.mono))
        theme.fit_columns(self.stats)
        self.stats.horizontalHeader().setStretchLastSection(True)
        self.notes.setText("\n".join((r.get("notes") or []) + (r.get("warnings") or [])))

        cm = r.get("correlation")
        names = list(cm.index) if cm is not None else []
        grid.reset(self.corr, names, names)
        for i, a in enumerate(names):
            for j, b in enumerate(names):
                v = float(cm.loc[a, b])
                col = theme.FAINT if i == j else (theme.RED if v >= 0.6 else theme.AMBER if v >= 0.3 else theme.ACCENT)
                self.corr.setItem(i, j, grid.item(f"{v:.2f}", self.mono, color=col))
        theme.fit_columns(self.corr)

        d = r.get("downside")
        keys = [("Annualized Volatility", "Vol"), ("Annualized Downside Deviation", "Downside dev"),
                ("Historical 95% CVaR", "95% CVaR (mo)"), ("Largest Peak-to-Trough Drawdown", "Max drawdown"),
                ("Current Drawdown", "From peak")]
        idx = [n for n in (list(d.index) if d is not None else [])]
        grid.reset(self.down, [""] * len(idx), ["Name"] + [k[1] for k in keys])
        for i, n in enumerate(idx):
            self.down.setItem(i, 0, grid.item(n, self.mono, right=False, bold=True))
            for j, (k, _l) in enumerate(keys, start=1):
                v = d.loc[n, k] if k in d.columns else None
                self.down.setItem(i, j, grid.item(_pct(float(v)) if v is not None else "", self.mono))
        theme.fit_columns(self.down)
        self._fill_pickers()

    def what_if(self):
        cand = self.cand.currentText()
        if not cand:
            return
        if cand not in self.md:
            self.md[cand] = self.load_md(cand) if self.load_md else None
        prices = self._prices()
        w, _total = P.weights(self.positions, prices, self.cash)
        trial = self.trial.value() / 100
        w2 = P.with_candidate(w, cand, trial)
        rets = self._series(extra=cand)
        rows = []
        try:
            before = P.analyse(rets, w, None, None) if w else {}
            after = P.analyse(rets, w2, None, None)
            corr = None
            if before.get("port_returns") is not None and cand in rets.columns:
                pr = before["port_returns"]
                both = rets[[cand]].join(pr.rename("p"), how="inner").dropna()
                corr = float(both[cand].corr(both["p"])) if len(both) > 2 else None
            rows = [("Volatility", _pct(before.get("vol")), _pct(after.get("vol"))),
                    ("Beta vs SPY", f"{before['beta']:.2f}" if before.get("beta") is not None else "",
                     f"{after['beta']:.2f}" if after.get("beta") is not None else ""),
                    ("Downside deviation", _pct(before.get("downside_dev")), _pct(after.get("downside_dev"))),
                    ("Max drawdown", _pct(before.get("max_dd")), _pct(after.get("max_dd"))),
                    ("Effective names", f"{before['eff_n']:.1f}" if before.get("eff_n") else "",
                     f"{after['eff_n']:.1f}" if after.get("eff_n") else ""),
                    (f"{cand} weight", _pct(w.get(cand, 0)), _pct(w2.get(cand))),
                    (f"{cand} risk share", _pct((before.get("rc") or {}).get(cand)), _pct((after.get("rc") or {}).get(cand))),
                    (f"{cand} correlation with portfolio", f"{corr:.2f}" if corr is not None else "", "")]
        except Exception as e:  # noqa: BLE001
            rows = [(f"Couldn't compute: {e}", "", "")]
        grid.reset(self.wi, [a for a, _b, _c in rows], ["Now", "With it"])
        for i, (_a, b, c) in enumerate(rows):
            self.wi.setItem(i, 0, grid.item(b, self.mono))
            self.wi.setItem(i, 1, grid.item(c, self.mono, color=theme.BLUE))
        theme.fit_columns(self.wi)
        self.wi.horizontalHeader().setStretchLastSection(True)
