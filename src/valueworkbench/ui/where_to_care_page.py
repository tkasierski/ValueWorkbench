"""WHERE TO CARE tab: the size of change on each line that moves EPS by your materiality."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit

from ..analysis import where_to_care as W
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage
from .versions import VersionsPanel

ZONE_TIP = {"P": "Pricing", "V": "Volume", "OC": "Operating cost", "O": "Other"}


def _num(text: str, pct: bool = False, scale: float = 1.0):
    t = text.strip().replace(",", "").replace("%", "").replace("$", "")
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v / 100 if pct else v * scale


class WhereToCarePage(PanelPage):
    page_key = "wtc"
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.st = self.md = self.segments = None
        self.ke = None
        self.inputs = W.WtcInputs()
        self.result: W.WtcResult | None = None
        self._loading = False

        ic, il = card()
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.eps_mode = QComboBox()
        for k, v in W.EPS_MODES.items():
            self.eps_mode.addItem(v, k)
        self.own_eps = QLineEdit()
        self.own_eps.setPlaceholderText("your EPS, if 'My own number'")
        self.materiality = QLineEdit()
        self.materiality.setPlaceholderText("5.0")
        self.tax = QLineEdit()
        self.shares = QLineEdit()
        self.margin = QLineEdit()
        self.use_avg = QCheckBox("Use the average EBIT margin")
        for label, w in (("EPS base", self.eps_mode), ("Own EPS ($)", self.own_eps),
                         ("Materiality (% of EPS)", self.materiality), ("Tax rate (%)", self.tax),
                         ("Diluted shares (mm)", self.shares), ("Incremental margin (%)", self.margin)):
            form.addRow(label, w)
            w.setFont(self.mono)
        form.addRow("", self.use_avg)
        il.addLayout(form)
        self.guide = QLabel("")
        self.guide.setFont(theme.mono_font(9))
        self.guide.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        self.guide.setWordWrap(True)
        il.addWidget(self.guide)
        il.addWidget(grid.note("Blank = the suggested value (shown in grey). Type to override; clear to go back."))
        il.addStretch()
        for w in (self.own_eps, self.materiality, self.tax, self.shares, self.margin):
            w.editingFinished.connect(self._edited)
        self.eps_mode.currentIndexChanged.connect(self._edited)
        self.use_avg.toggled.connect(self._edited)
        ic.setMinimumWidth(400)
        ic.setMaximumWidth(480)
        p_in = self.add_panel("inputs", "INPUTS", ic, Qt.LeftDockWidgetArea)

        tc, tl = card()
        self.headline = QLabel("")
        self.headline.setWordWrap(True)
        self.headline.setStyleSheet(f"color: {theme.TEXT}; background: transparent; font-weight: 600;")
        tl.addWidget(self.headline)
        self.table = grid.table()
        tl.addWidget(self.table, 1)
        self.notes = grid.note("", theme.AMBER)
        tl.addWidget(self.notes)
        tl.addWidget(grid.note("Hover a row for the formula with the numbers plugged in. Zones match Critical "
                               "Factors: V volume, P pricing, OC operating cost, O other."))
        p_t = self.add_panel("thresholds", "WHAT MOVES EPS BY YOUR MATERIALITY", tc, right_of=p_in)

        ec, el = card()
        self.exp = grid.table()
        el.addWidget(self.exp, 1)
        self.exp_note = grid.note("")
        el.addWidget(self.exp_note)
        p_e = self.add_panel("expectations", "MARKET EXPECTATIONS", ec, below=p_t)

        vc, vl = card()
        self.versions = VersionsPanel("EPS base")
        vl.addWidget(self.versions)
        self.add_panel("versions", "VERSIONS", vc, below=p_in)
        self.resizeDocks([p_t, p_e], [440, 380], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_data(self, statements, body, segments=None, ke=None):
        self.st, self.segments, self.ke = statements, segments, ke
        self.inputs = W.WtcInputs.from_body(body)
        self._fill_inputs()
        self.recompute(save=False)

    def set_market(self, md, ke=None):
        self.md = md
        if ke is not None:
            self.ke = ke
        self.recompute(save=False)

    def set_ke(self, ke):
        self.ke = ke
        self.recompute(save=False)

    def set_versions(self, versions):
        self.versions.set_versions(versions)

    def body(self) -> dict:
        b = self.inputs.body()
        r = self.result
        if r is not None:
            b["_result"] = {"value_per_share": r.active.get("eps"), "price": r.active.get("price"),
                            "pre_tax_threshold": r.active.get("pre"), "tax": r.active.get("tax"),
                            "margin": r.active.get("margin")}
        return b

    def _fill_inputs(self):
        self._loading = True
        a = self.inputs
        self.eps_mode.setCurrentIndex(max(0, self.eps_mode.findData(a.eps_mode)))
        self.own_eps.setText("" if a.own_eps is None else f"{a.own_eps:g}")
        self.materiality.setText("" if a.materiality == 0.05 else f"{a.materiality * 100:g}")
        self.tax.setText("" if a.tax_rate is None else f"{a.tax_rate * 100:g}")
        self.shares.setText("" if a.shares is None else f"{a.shares / 1e6:g}")
        self.margin.setText("" if a.incr_margin is None else f"{a.incr_margin * 100:g}")
        self.use_avg.setChecked(a.use_avg_margin)
        self._loading = False

    def _edited(self, *_):
        if self._loading:
            return
        a = self.inputs
        a.eps_mode = self.eps_mode.currentData()
        a.own_eps = _num(self.own_eps.text())
        a.materiality = _num(self.materiality.text(), pct=True) or 0.05
        a.tax_rate = _num(self.tax.text(), pct=True)
        a.shares = _num(self.shares.text(), scale=1e6)
        a.incr_margin = _num(self.margin.text(), pct=True)
        a.use_avg_margin = self.use_avg.isChecked()
        self.recompute(save=True)

    def recompute(self, save: bool = False):
        if self.st is None:
            return
        self.result = r = W.compute(self.st, self.inputs, self.md, self.segments, self.ke)
        g = r.guides
        self.tax.setPlaceholderText(f"{g['tax3'] * 100:.1f}  (3y avg effective)" if g["tax3"] is not None else "21.0")
        self.shares.setPlaceholderText(f"{g['shares'] / 1e6:,.1f}  (latest diluted)" if g["shares"] else "")
        self.margin.setPlaceholderText(f"{g['incr3'] * 100:.1f}  (3y incremental EBIT)" if g["incr3"] is not None
                                       else "n/m, average used")
        e = g["eps"]
        pct = lambda x: "  n/a" if x is None else f"{x * 100:5.1f}%"
        lines = [f"EPS   NTM consensus {e['ntm']:.2f}" if e["ntm"] else "EPS   NTM consensus  (needs market data)",
                 f"      LTM GAAP      {e['ltm']:.2f}" if e["ltm"] else "      LTM GAAP       n/a",
                 f"EBIT margin (LTM average) {pct(g['avg_margin'])}", "",
                 "FY     Tax rate   Incremental margin"]
        incr = dict(g["incr_history"])
        for lab, v in g["tax_history"]:
            lines.append(f"{lab[2:]}   {pct(v)}     {pct(incr.get(lab))}")
        self.guide.setText("\n".join(lines))
        a = r.active
        if a.get("pre"):
            self.headline.setText(
                f"A {a['materiality']:.0%} move in EPS ({a['eps']:,.2f} base) = ${a['post'] / 1e6:,.1f}M after tax, "
                f"${a['pre'] / 1e6:,.1f}M pre-tax at a {a['tax']:.1%} tax rate.")
        else:
            self.headline.setText("")
        grid.reset(self.table, [x["line"] for x in r.rows], ["Zone", "Threshold", "As %", "Of"])
        for i, x in enumerate(r.rows):
            u = x["unit"]
            thr = ("" if x["threshold"] is None else
                   f"${x['threshold'] / 1e6:,.1f}M" if u == "$" else
                   f"{x['threshold'] * 100:.2f} pts" if u == "pts" else f"{x['threshold'] / 1e6:,.1f}M sh")
            cells = [(x["zone"], None, False), (thr, theme.TEXT, True), (grid.fmt(x["pct"], "%"), theme.ACCENT, True),
                     (x["pct_of"], theme.MUTED, False)]
            for j, (text, color, right) in enumerate(cells):
                self.table.setItem(i, j, grid.item(text, self.mono if j in (1, 2) else None, color=color,
                                                   right=right, tip=x["formula"]))
            self.table.verticalHeaderItem(i).setToolTip(x["formula"])
        theme.fit_columns(self.table)
        self.notes.setText("\n".join(r.notes))
        ex = r.expectations
        rows = [("Payout (dividends + buybacks) / NI, 3y", ex["payout"], "%"),
                ("Cost of equity (Model tab)", ex["ke"], "%"),
                ("Forward P/E (price / EPS base)", ex["fwd_pe"], "x"),
                ("Market-implied growth = ke - payout / fwd P/E", ex["implied_g"], "%"),
                ("ROE on beginning equity, 3y avg", ex["roe"], "%"),
                ("Intrinsic growth = ROE x retention", ex["intrinsic_g"], "%"),
                ("Justified forward P/E = payout / (ke - g)", ex["justified_pe"], "x")]
        grid.reset(self.exp, [x[0] for x in rows], ["Value"])
        for i, (_l, v, k) in enumerate(rows):
            self.exp.setItem(i, 0, grid.item(grid.fmt(v, k), self.mono))
        theme.fit_columns(self.exp)
        gap = ""
        if ex["implied_g"] is not None and ex["intrinsic_g"] is not None:
            gap = (f"The price implies {ex['implied_g']:.1%} growth vs {ex['intrinsic_g']:.1%} the business can "
                   f"fund from retained earnings. ")
        self.exp_note.setText(gap + (ex["why_blank"] or ""))
        if save:
            self.changed.emit(self.body())
