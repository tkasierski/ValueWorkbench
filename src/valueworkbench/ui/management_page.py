"""MANAGEMENT tab: capital allocation record, pay and dilution, accounting flags, governance,
and your grades. The app computes the record; the grades, weights, verdict and red flags are yours.
The summary score only adds up your grades: nothing on this tab is auto-graded."""
from __future__ import annotations

import pandas as pd
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..analysis import accruals as A
from ..analysis import management as G
from ..analysis import scores
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage
from .segments_page import MixChart

CASH_ROWS = [("Cash from operations", "cfo"), ("Capex + acquisitions", "total"),
             ("  maintenance (your Buffett rule)", "maint"), ("  growth", "growth"),
             ("  acquisitions (included above)", "acq"), ("Buybacks", "buybacks"),
             ("Dividends", "dividends"), ("Debt raised (+) / repaid (-)", "debt_change")]
DIL_ROWS = [("Stock comp ($mm)", "sbc", "$"), ("  % of revenue", "sbc_rev", "%"), ("  % of net income", "sbc_ni", "%"),
            ("  % of FCF", "sbc_fcf", "%"), ("Shares issued, gross (mm)", "issued", "$"),
            ("Shares repurchased (mm)", "repurchased", "$"), ("Net change in shares", "net_change", "%"),
            ("Buybacks that only offset issuance (% of repurchased)", "offset_share", "%"),
            ("  cost of that offset ($mm)", "offset_cost", "$")]


class GradeRow(QWidget):
    edited = Signal()

    def __init__(self, key, label, hint=""):
        super().__init__()
        self.key = key
        self.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 6)
        t = QLabel(label)
        t.setWordWrap(True)
        t.setStyleSheet(f"color: {theme.TEXT}; font-weight: 700; background: transparent;")
        t.setToolTip(hint)
        lay.addWidget(t)
        if hint:
            lay.addWidget(grid.note(hint))
        row = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.buttons = []
        for g in range(6):
            b = QPushButton(str(g))
            b.setCheckable(True)
            b.setFixedWidth(32)
            b.setStyleSheet(f"QPushButton {{ padding: 2px 0px; }} QPushButton:checked {{ background: {theme.ACCENT_DIM}; border: 1px solid {theme.ACCENT}; "
                            f"color: {theme.ACCENT}; }}")
            self.group.addButton(b, g)
            self.buttons.append(b)
            row.addWidget(b)
        row.addStretch()
        self.conf = QComboBox()
        self.conf.addItems(G.CONF)
        self.conf.setToolTip("Your confidence in this grade. Low-confidence grades are marked on the score card.")
        self.conf.currentIndexChanged.connect(self._conf_changed)
        row.addWidget(QLabel("Conf."))
        row.addWidget(self.conf)
        self._quiet = False
        self.group.idClicked.connect(self._clicked)
        lay.addLayout(row)
        self.note = QLineEdit()
        self.note.setPlaceholderText("Evidence (one line)")
        self.note.editingFinished.connect(self.edited.emit)
        lay.addWidget(self.note)
        self.grade = None

    def _clicked(self, g):
        self.grade = None if self.grade == g else g
        for b in self.buttons:
            b.setChecked(self.group.id(b) == self.grade)
        self.edited.emit()

    def _conf_changed(self, *_):
        if not self._quiet:
            self.edited.emit()

    def set(self, d):
        self.grade = d.get("grade")
        for b in self.buttons:
            b.setChecked(self.group.id(b) == self.grade)
        self.note.setText(d.get("note", ""))
        self._quiet = True
        self.conf.setCurrentText(d.get("conf") if d.get("conf") in G.CONF else "Medium")
        self._quiet = False

    def get(self):
        return {"grade": self.grade, "note": self.note.text().strip(), "conf": self.conf.currentText()}


class ManagementPage(PanelPage):
    page_key = "management_v2"   # v2: grades fill the width; accruals tab
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.mg = G.blank()
        self.st = self.md = self.buffett = self.filings = self.facts = None
        self._acc_q = None
        self.model_history = []
        self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(800)
        self._timer.timeout.connect(self._save)

        # cash
        cc, cl = card()
        self.cash = grid.table(stick_right=True)
        cl.addWidget(self.cash, 2)
        self.chart = MixChart()
        self.chart.setMinimumHeight(170)
        cl.addWidget(self.chart, 1)
        cl.addWidget(grid.note("$mm. Maintenance vs growth uses your Buffett Style rule (total capex including "
                               "acquisitions minus growth capex). Chart: how each year's uses split."))
        p_cash = self.add_panel("cash", "WHERE THE CASH WENT", cc, Qt.LeftDockWidgetArea)

        # capital allocation
        ac, al = card()
        self.acq_text = grid.note("", theme.TEXT)
        al.addWidget(self.acq_text)
        self.bb = grid.table()   # rows are years here: keep the numbers in view, not the notes
        al.addWidget(self.bb, 1)
        al.addWidget(grid.note("Average price paid = $ spent / shares repurchased, against that fiscal year's "
                               "trading range (put on the same split basis as the reported share count; years the "
                               "10-year price history only partly covers get no range). Where in range: 0% = bought "
                               "at the low, 100% = at the high. When the tagged count implies a price far outside the "
                               "range, it isn't the shares bought: shares are then estimated (~) at the year's "
                               "average price."))

        # grades: fills the panel's width; criteria flow into two columns when there is room
        gc, gl = card()
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        il = QVBoxLayout(inner)
        self._build_summary(il)
        il.addWidget(grid.note(
            "Before grading candor: read shareholder letters and results commentary (mostly not in the 10-K). "
            "Salesperson or partner? Do they own mistakes and give bad news plainly?", theme.AMBER))
        il.addWidget(grid.note(
            "Read the comp group's commentary too: how does each team talk about share, margins, pricing? "
            "Whose story do the numbers back?", theme.AMBER))
        self.grade_rows = {}
        sections = []
        for p, plabel, _w in G.PILLARS:
            sec = QWidget()
            sec.setStyleSheet("background: transparent;")
            sl = QVBoxLayout(sec)
            sl.setContentsMargins(0, 0, 0, 0)
            h = QLabel(plabel.upper())
            h.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; letter-spacing: 1px; background: transparent; "
                            f"border-bottom: 1px solid {theme.BORDER}; padding-top: 8px;")
            sl.addWidget(h)
            for k, pk, label, hint in G.CRITERIA:
                if pk != p:
                    continue
                r = GradeRow(k, label, hint)
                r.edited.connect(self._edited)
                self.grade_rows[k] = r
                sl.addWidget(r)
            if p == "integrity":
                self.red_on = QCheckBox("Integrity red flag (your call)")
                self.red_on.setStyleSheet(f"color: {theme.RED}; background: transparent;")
                self.red_on.toggled.connect(self._edited)
                sl.addWidget(self.red_on)
                self.red_note = QLineEdit()
                self.red_note.setPlaceholderText("What it is (shown next to the score)")
                self.red_note.editingFinished.connect(self._edited)
                sl.addWidget(self.red_note)
            sl.addStretch()
            sections.append(sec)
        self.grade_flow = ColumnFlow(sections)
        il.addWidget(self.grade_flow)
        self.verdict = QPlainTextEdit()
        self.verdict.setPlaceholderText("Your one-line verdict on management")
        self.verdict.setMaximumHeight(70)
        self.verdict.textChanged.connect(self._text_changed)
        il.addWidget(self.verdict)
        il.addWidget(grid.note("The score above only adds up your grades. Ungraded criteria are left out, not "
                               "counted as zero. One integrity red flag can outweigh everything else, so it shows "
                               "as a warning next to the score rather than being averaged away."))
        il.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(inner)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        gl.addWidget(sc)
        gc.setMinimumWidth(340)
        p_gr = self.add_panel("grades", "YOUR SCORE AND GRADES (0-5)", gc, right_of=p_cash)
        p_alloc = self.add_panel("allocation", "CAPITAL ALLOCATION RECORD", ac, below=p_cash)

        # pay & dilution
        pc, pl = card()
        self.dil = grid.table(stick_right=True)
        pl.addWidget(self.dil, 1)
        lab = QLabel("NAMED EXECUTIVES (from the proxy's Summary Compensation Table; typed in, $)")
        lab.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; background: transparent;")
        pl.addWidget(lab)
        self.neo = grid.table(editable=True)
        self.neo.itemChanged.connect(self._neo_edited)
        pl.addWidget(self.neo, 1)
        nb = QHBoxLayout()
        for text, slot in (("Add row", self._neo_add), ("Delete selected", self._neo_del)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            nb.addWidget(b)
        nb.addStretch()
        pl.addLayout(nb)
        self.neo_mat = grid.note("")
        pl.addWidget(self.neo_mat)
        p_pay = self.add_panel("pay", "PAY", pc, below=p_gr)

        # accounting & flags
        fc, fl = card()
        self.acct = grid.note("", theme.TEXT)
        fl.addWidget(self.acct)
        self.flags = grid.table()
        self.flags.cellDoubleClicked.connect(self._open_flag)
        fl.addWidget(self.flags, 1)
        fl.addWidget(grid.note("From the SEC filing index, last 10 years. Double-click to open the filing."))
        lab2 = QLabel("CANDOR TEST (old letters and calls vs what happened)")
        lab2.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; background: transparent;")
        fl.addWidget(lab2)
        self.candor = QPlainTextEdit()
        self.candor.setPlaceholderText("What they said ~5 years ago, what happened, whether they admitted mistakes. "
                                       "Guidance record: sandbag, hit, or overpromise?")
        self.candor.textChanged.connect(self._text_changed)
        fl.addWidget(self.candor, 1)
        p_acct = self.add_panel("accounting", "ACCOUNTING", fc, below=p_gr)

        # governance
        vc, vl = card()
        form = QFormLayout()
        self.gov = {}
        for k, label in G.GOV_FIELDS:
            e = QLineEdit()
            e.editingFinished.connect(self._edited)
            self.gov[k] = e
            form.addRow(label, e)
        vl.addLayout(form)
        vl.addWidget(grid.note("From the proxy (DEF 14A). Insider buying and selling (Form 4) is planned for the "
                               "Ownership panel."))
        vl.addStretch()
        p_gov = self.add_panel("governance", "GOVERNANCE", vc, below=p_gr)

        # accruals
        xc, xl = card()
        top = QHBoxLayout()
        self.acc_mode = QComboBox()
        self.acc_mode.addItems(["Annual", "Quarterly"])
        self.acc_mode.setToolTip("Annual: each fiscal year from the statements. Quarterly: each fiscal quarter from "
                                 "the 10-Q facts (income and cash flow de-cumulated from year-to-date figures).")
        self.acc_mode.currentIndexChanged.connect(self.render_accruals)
        top.addWidget(QLabel("Basis"))
        top.addWidget(self.acc_mode)
        top.addStretch()
        xl.addLayout(top)
        self.acc_sum = grid.note("", theme.TEXT)
        xl.addWidget(self.acc_sum)
        self.acc_chart = AccrualsChart()
        xl.addWidget(self.acc_chart, 1)
        self.acc_table = grid.table(stick_right=True)
        xl.addWidget(self.acc_table, 1)
        self.acc_note = grid.note("")
        xl.addWidget(self.acc_note)
        xl.addWidget(grid.note(
            "NOA = (total assets - cash & ST investments) - (total liabilities - total debt). Balance-sheet method = "
            "change in NOA / average NOA; cash-flow method = (net income - CFO - CFI) / average NOA. Higher = more "
            "of earnings is accruals rather than cash = lower earnings quality. Acquisitions raise both; buying or "
            "selling securities moves CFI, so cash-rich companies swing in the cash-flow method. Evidence for your "
            "accounting grade, not a grade."))
        p_accr = self.add_panel("accruals", "ACCRUALS", xc, below=p_gr)
        self.tabifyDockWidget(p_pay, p_acct)
        self.tabifyDockWidget(p_pay, p_accr)
        self.tabifyDockWidget(p_pay, p_gov)
        p_pay.raise_()
        self.resizeDocks([p_cash, p_gr], [900, 900], Qt.Horizontal)
        self.resizeDocks([p_cash, p_alloc], [430, 430], Qt.Vertical)
        self.resizeDocks([p_gr, p_pay], [600, 300], Qt.Vertical)
        self.finish_layout()
        self.render_score()

    # ----- data -----
    def set_data(self, statements, body, buffett=None, filings=None, model_history=None, facts=None):
        self.st, self.buffett, self.filings, self.facts = statements, buffett, filings, facts
        self._acc_q = None
        self.model_history = model_history or []
        self.mg = G.normalize(body)
        self._loading = True
        for k, r in self.grade_rows.items():
            r.set(self.mg["grades"][k])
        self.verdict.setPlainText(self.mg["verdict"])
        self.candor.setPlainText(self.mg["candor_log"])
        for k, e in self.gov.items():
            e.setText(str(self.mg["gov"].get(k, "")))
        self.red_on.setChecked(bool(self.mg["red_flag"].get("on")))
        self.red_note.setText(self.mg["red_flag"].get("note", ""))
        for p, sp in self.weight_spins.items():
            sp.setValue(int(round(float(self.mg["weights"].get(p, 0) or 0))))
        self._loading = False
        self.render()
        self.render_score()

    def set_market(self, md):
        self.md = md
        self.render_buybacks()

    def body(self) -> dict:
        b = dict(self.mg)
        s = G.score(self.mg, G.filing_flags(self.filings))
        b["_result"] = {"score": s["score"], "band": s["band"], "graded": s["graded"], "of": s["of"],
                        "pillars": {p: v["score"] for p, v in s["pillars"].items()},
                        "low_conf": len(s["low_conf"]), "red_flags": len(s["warnings"]) > 0}
        return b

    def _collect(self):
        for k, r in self.grade_rows.items():
            self.mg["grades"][k] = r.get()
        self.mg["verdict"] = self.verdict.toPlainText().strip()
        self.mg["candor_log"] = self.candor.toPlainText().strip()
        self.mg["gov"] = {k: e.text().strip() for k, e in self.gov.items()}
        self.mg["red_flag"] = {"on": self.red_on.isChecked(), "note": self.red_note.text().strip()}
        self.mg["weights"] = {p: sp.value() for p, sp in self.weight_spins.items()}

    def _edited(self, *_):
        if self._loading:
            return
        self._collect()
        self._save()

    def _text_changed(self):
        if not self._loading:
            self._timer.start()

    def _save(self):
        self._collect()
        self.render_score()
        self.changed.emit(self.body())

    # ----- summary score -----
    def _build_summary(self, lay):
        top = QHBoxLayout()
        self.sc_big = QLabel("—")
        self.sc_big.setFont(theme.mono_font(26))
        self.sc_big.setStyleSheet(f"color: {theme.TEXT}; background: transparent;")
        top.addWidget(self.sc_big)
        col = QVBoxLayout()
        self.sc_band = QLabel("")
        self.sc_band.setStyleSheet(f"color: {theme.ACCENT}; font-weight: 700; background: transparent;")
        self.sc_count = grid.note("", theme.MUTED)
        col.addWidget(self.sc_band)
        col.addWidget(self.sc_count)
        top.addLayout(col, 1)
        lay.addLayout(top)
        self.sc_warn = QLabel("")
        self.sc_warn.setWordWrap(True)
        self.sc_warn.setStyleSheet(f"color: {theme.RED}; background: {theme.AMBER_BG}; border: 1px solid {theme.RED}; "
                                   f"border-radius: 6px; padding: 6px;")
        self.sc_warn.hide()
        lay.addWidget(self.sc_warn)
        self.sc_table = grid.table()
        self.sc_table.setSelectionMode(QAbstractItemView.NoSelection)
        lay.addWidget(self.sc_table)
        self.weight_spins = {}
        for p, _l, w in G.PILLARS:
            sp = QSpinBox()
            sp.setRange(0, 100)
            sp.setValue(w)
            sp.setToolTip("Your weight for this pillar (relative; they needn't add to 100)")
            sp.setStyleSheet("QSpinBox { padding: 0px 4px; border-radius: 4px; }")
            sp.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            sp.valueChanged.connect(self._edited)
            self.weight_spins[p] = sp
        self.sc_low = grid.note("", theme.AMBER)
        lay.addWidget(self.sc_low)
        self._summary_built = False

    def render_score(self):
        s = G.score(self.mg, G.filing_flags(self.filings))
        if s["score"] is None:
            self.sc_big.setText("—")
            self.sc_band.setText("Not graded yet")
        else:
            self.sc_big.setText(f"{s['score']:.0f}")
            self.sc_band.setText(s["band"] + ("  (provisional)" if s["graded"] < s["of"] else ""))
        self.sc_count.setText(f"{s['graded']} of {s['of']} graded. Weighted average of your grades, 0-100; "
                              "ungraded criteria are left out.")
        self.sc_warn.setText("\n".join("⚠ " + w for w in s["warnings"]))
        self.sc_warn.setVisible(bool(s["warnings"]))
        if s["low_conf"]:
            labels = dict(G.GRADES)
            self.sc_low.setText("Low confidence (*): " + ", ".join(labels[k] for k in s["low_conf"]))
        else:
            self.sc_low.setText("")
        cols = ["Pillar", "Weight", "Score", "Graded"]
        if not self._summary_built:
            grid.reset(self.sc_table, [""] * len(G.PILLARS), cols)
            self.sc_table.verticalHeader().hide()
            for i, (p, _l, _w) in enumerate(G.PILLARS):
                self.sc_table.setCellWidget(i, 1, self.weight_spins[p])
                self.sc_table.setRowHeight(i, max(30, self.weight_spins[p].sizeHint().height() + 4))
            self._summary_built = True
        low_p = {G.PILLAR_OF[k] for k in s["low_conf"]}
        for i, (p, _l, _w) in enumerate(G.PILLARS):
            v = s["pillars"][p]
            self.sc_table.setItem(i, 0, grid.item(v["label"] + (" *" if p in low_p else ""), right=False,
                                                  color=theme.AMBER if p in low_p else None))
            self.sc_table.setItem(i, 2, grid.item("" if v["score"] is None else f"{v['score']:.0f}", self.mono))
            self.sc_table.setItem(i, 3, grid.item(f"{v['graded']}/{v['of']}", self.mono, color=theme.MUTED))
        theme.fit_columns(self.sc_table)
        self.sc_table.setColumnWidth(1, max(self.sc_table.columnWidth(1), 72))
        self.sc_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        h = self.sc_table.horizontalHeader().height() + sum(self.sc_table.rowHeight(i)
                                                            for i in range(self.sc_table.rowCount())) + 4
        self.sc_table.setFixedHeight(h)

    # ----- render -----
    def render(self):
        if self.st is None:
            return
        uses = G.cash_uses(self.st, self.buffett)
        grid.reset(self.cash, [r[0] for r in CASH_ROWS], [u["label"] for u in uses])
        for j, u in enumerate(uses):
            for i, (_l, k) in enumerate(CASH_ROWS):
                v = (u["capex"] or 0) + u["acq"] if k == "total" and u["capex"] is not None else u.get(k)
                color = theme.MUTED if k == "acq" else None
                self.cash.setItem(i, j, grid.item(grid.fmt(v, "$"), self.mono, color=color))
        theme.fit_columns(self.cash)
        mix = {u["label"]: {"Maintenance capex": u["maint"] or 0, "Growth capex + M&A": u["growth"] if u["growth"]
                            is not None else (u["capex"] or 0) + u["acq"], "Buybacks": u["buybacks"],
                            "Dividends": u["dividends"],
                            "Debt repaid": max(-(u["debt_change"] or 0), 0)} for u in uses}
        self.chart.set_data(pd.DataFrame(mix) if mix else None)

        a = G.acquisitions(self.st)
        inc = G.incremental_roic(self.model_history)
        ot = G.one_time(self.st)
        gw = [x for x in a["goodwill_pct"] if x[1] is not None]
        lines = [f"M&A over {a['years']} years: ${a['spend'] / 1e6:,.0f}M; later goodwill/intangible impairments "
                 f"${a['impairments'] / 1e6:,.0f}M" + (f" ({a['impaired_pct']:.0%} of what was paid)."
                                                       if a["impaired_pct"] is not None else ".")]
        if gw:
            lines.append(f"Goodwill: {gw[0][1]:.0%} of assets in {gw[0][0]} → {gw[-1][1]:.0%} in {gw[-1][0]}.")
        if inc is not None:
            lines.append(f"Incremental ROIC, last 5 years (change in NOPAT / change in invested capital): {inc:.1%}.")
        if ot["flag"]:
            lines.append("⚠ " + ot["flag"])
        self.acq_text.setText("\n".join(lines))
        self.render_buybacks()
        self.render_flags()
        self.render_accruals()

    def render_buybacks(self):
        if self.st is None:
            return
        bq = G.buyback_quality(self.st, self.md)
        cols = ["Spent ($mm)", "Shares (mm)", "Avg paid", "Year low", "Year high", "Where in range", ""]
        grid.reset(self.bb, [b["label"] for b in bq], cols)
        for i, b in enumerate(bq):
            pos = b["position"]
            where = ("" if pos is None else "above high" if pos > 1.02 else "below low" if pos < -0.02
                     else f"{min(max(pos, 0), 1) * 100:,.0f}%")
            shares = ("~" + grid.fmt(b["shares"], "$") if b["estimated"] else grid.fmt(b["shares"], "$"))
            tip_sh = (f"Estimated: $ spent / the year's average price. The tagged count was "
                      f"{b['reported_shares'] / 1e6:,.1f}mm." if b["count_ok"] is False else "")
            vals = [(grid.fmt(b["spent"], "$"), None, ""), (shares, theme.AMBER if b["count_ok"] is False else None, tip_sh),
                    (f"${b['paid']:,.2f}" if b["paid"] else "n/a", theme.TEXT if b["paid"] else theme.MUTED, tip_sh),
                    (f"${b['low']:,.2f}" if b["low"] else "", theme.MUTED, ""),
                    (f"${b['high']:,.2f}" if b["high"] else "", theme.MUTED, ""),
                    (where, theme.AMBER if b["flag"] else None,
                     "Where the average price paid sits in the year's low-high range: 0% = at the low, 100% = at the high."),
                    (b["flag"], theme.AMBER, b["detail"] or b["flag"])]
            for j, (t, c, tip) in enumerate(vals):
                tip = "\n".join(x for x in (tip, f"Range basis: {b['basis']}" if b["basis"] else "") if x)
                self.bb.setItem(i, j, grid.item(t, self.mono if j < 6 else None, color=c, right=j < 6, tip=tip))
        theme.fit_columns(self.bb)
        if not bq:
            grid.reset(self.bb, ["—"], ["Buyback prices"])
            self.bb.setItem(0, 0, grid.item("This company doesn't tag the annual count of shares repurchased in its "
                                            "10-K, so the price paid can't be computed.", color=theme.MUTED, right=False))
            theme.fit_columns(self.bb)
        dil = G.dilution(self.st, bq)
        grid.reset(self.dil, [r[0] for r in DIL_ROWS], [d["label"] for d in dil])
        for j, d in enumerate(dil):
            for i, (_l, k, kind) in enumerate(DIL_ROWS):
                self.dil.setItem(i, j, grid.item(grid.fmt(d.get(k), kind), self.mono))
        theme.fit_columns(self.dil)
        self._render_neo()

    def render_flags(self):
        b = scores.beneish(self.st)
        last = b[-1] if b else None
        self.acct.setText(scores.beneish_text(last) + "  (details on the Summary tab)")
        fl = G.filing_flags(self.filings)
        grid.reset(self.flags, [f["filed"] for f in fl], ["What"])
        color = {"red": theme.RED, "amber": theme.AMBER, "info": theme.MUTED}
        for i, f in enumerate(fl):
            it = grid.item(f["what"], color=color[f["level"]], right=False, tip=f["url"])
            it.setData(Qt.UserRole, f["url"])
            self.flags.setItem(i, 0, it)
        if not fl:
            grid.reset(self.flags, ["—"], ["What"])
            self.flags.setItem(0, 0, grid.item("No auditor changes, restatements, late filings or officer changes "
                                               "found" if self.filings else "Filing index not loaded (refresh from SEC)",
                                               color=theme.MUTED, right=False))
        theme.fit_columns(self.flags)

    # ----- accruals -----
    def _leases_in_debt(self):
        cells = [c for (k, _l), c in self.st.cells.items() if k == "TotalDebt"] if self.st is not None else []
        return any("OperatingLeasesCurrent" in (c.derived_from or []) for c in cells)

    def render_accruals(self, *_):
        if self.st is None:
            return
        quarterly = self.acc_mode.currentIndex() == 1
        if quarterly:
            if self._acc_q is None:
                self._acc_q = A.quarterly(self.facts, include_leases_in_debt=self._leases_in_debt())
            rows, notes = self._acc_q["rows"], list(self._acc_q["notes"])
            spans, trend_n, flat, unit = (4, 12), 8, 0.0025, "Q"
            notes.append("Quarterly ratios cover one quarter (not annualised); the balance-sheet method is seasonal "
                         "for many companies. Averages: last 4 and 12 quarters; trend: last 8.")
        else:
            rows = A.annual(self.st)
            notes = sorted({n for r in rows for n in r["notes"]})
            notes = [f"Assumed: {', '.join(notes)}."] if notes else []
            spans, trend_n, flat, unit = (3, 5), 5, 0.005, "Y"
        lines = []
        for key, name in (("bs", "Balance-sheet"), ("cf", "Cash-flow")):
            sm = A.summary(rows, key, spans, trend_n, flat)
            av = "  ".join(f"{n}{unit} avg {grid.fmt(sm['avg'][n], '%') or 'n/a'}" for n in spans)
            lines.append(f"{name} method: latest {grid.fmt(sm['last'], '%') or 'n/a'}   {av}   "
                         f"trend {A.trend_text(sm['trend'])}")
        self.acc_sum.setText("\n".join(lines))
        self.acc_note.setText(" ".join(notes))
        spec = [("NOA, beginning ($mm)", "noa_begin", "$"), ("NOA, end ($mm)", "noa_end", "$"),
                ("Average NOA ($mm)", "avg_noa", "$"), ("Net income ($mm)", "ni", "$"), ("CFO ($mm)", "cfo", "$"),
                ("CFI ($mm)", "cfi", "$"), ("Accruals ratio, balance-sheet method", "bs", "%"),
                ("Accruals ratio, cash-flow method", "cf", "%")]
        grid.reset(self.acc_table, [x[0] for x in spec], [r["label"] for r in rows])
        for j, r in enumerate(rows):
            for i, (_l, k, kind) in enumerate(spec):
                tip = ""
                if quarterly and k in ("ni", "cfo", "cfi"):
                    how = r["how"][{"ni": "NetIncome", "cfo": "CFO", "cfi": "CFI"}[k]]
                    tip = {"filed": "Quarter as filed", "YTD": "Year-to-date minus the prior year-to-date"}.get(how, "")
                self.acc_table.setItem(i, j, grid.item(grid.fmt(r.get(k), kind), self.mono, bold=kind == "%",
                                                       color=theme.TEXT if kind == "%" else theme.MUTED, tip=tip))
        theme.fit_columns(self.acc_table)
        labels = [r["label"].replace("Q ", "") for r in rows]
        self.acc_chart.set_data(labels, [("Balance-sheet method", [r["bs"] for r in rows], theme.ACCENT),
                                         ("Cash-flow method", [r["cf"] for r in rows], theme.BLUE)])

    def _open_flag(self, row, col):
        it = self.flags.item(row, col)
        url = it.data(Qt.UserRole) if it else None
        if url:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(url))

    # ----- named executives (manual) -----
    def _render_neo(self):
        self._loading = True
        rows = self.mg["neo"]
        grid.reset(self.neo, [str(i + 1) for i in range(len(rows))], [f[1] for f in G.NEO_FIELDS])
        for i, r in enumerate(rows):
            for j, (k, _l) in enumerate(G.NEO_FIELDS):
                it = QTableWidgetItem(str(r.get(k, "") or ""))
                it.setForeground(theme_brush(theme.BLUE))
                self.neo.setItem(i, j, it)
        theme.fit_columns(self.neo)
        mat = G.neo_materiality(rows, self.st) if self.st is not None else []
        self.neo_mat.setText("  ".join(f"{m['year']}: total ${m['total'] / 1e6:,.1f}M"
                                       + (f" = {m['pct_ni']:.1%} of NI" if m["pct_ni"] is not None else "")
                                       + (f", {m['pct_fcf']:.1%} of FCF" if m["pct_fcf"] is not None else "")
                                       for m in mat) or "Type pay in dollars; totals are compared with net income and FCF.")
        self._loading = False

    def _neo_edited(self, it):
        if self._loading or it.row() >= len(self.mg["neo"]):
            return
        self.mg["neo"][it.row()][G.NEO_FIELDS[it.column()][0]] = it.text().strip()
        self._save()
        self._render_neo()

    def _neo_add(self):
        self.mg["neo"].append({k: "" for k, _ in G.NEO_FIELDS})
        self._save()
        self._render_neo()

    def _neo_del(self):
        rows = sorted({i.row() for i in self.neo.selectedItems()}, reverse=True)
        for r in rows:
            if r < len(self.mg["neo"]):
                del self.mg["neo"][r]
        if rows:
            self._save()
            self._render_neo()


def theme_brush(c):
    from PySide6.QtGui import QBrush, QColor
    return QBrush(QColor(c))


class ColumnFlow(QWidget):
    """Lays its sections out in one column, or two when there is room, so a wide panel is used."""

    TWO_AT = 700

    def __init__(self, sections):
        super().__init__()
        self.setStyleSheet("background: transparent;")
        self.setProperty("flow", True)
        self.sections = sections
        self.lay = QGridLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setHorizontalSpacing(28)
        self.cols = 0
        self._place(1)

    def _place(self, cols):
        if cols == self.cols:
            return
        self.cols = cols
        for sec in self.sections:
            self.lay.removeWidget(sec)
        # two columns: fill down the left column first, keeping the pillars in order
        per = -(-len(self.sections) // cols)
        for i, sec in enumerate(self.sections):
            self.lay.addWidget(sec, i % per, i // per)
        for c in range(2):
            self.lay.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, e):
        self._place(2 if e.size().width() >= self.TWO_AT else 1)
        super().resizeEvent(e)


class AccrualsChart(QWidget):
    """Both accruals ratios by period, with a zero line. Same look as the other line charts."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.labels, self.lines = [], []

    def set_data(self, labels, lines):
        self.labels, self.lines = list(labels), lines
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect().adjusted(48, 22, -52, -20))
        vals = [v for _n, ys, _c in self.lines for v in ys if v is not None]
        n = len(self.labels)
        if n < 2 or not vals:
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "Not enough periods yet")
            return
        lo, hi = min(vals + [0.0]), max(vals + [0.0])
        pad = (hi - lo) * 0.08 or 0.01
        lo, hi = lo - pad, hi + pad
        x_of = lambda i: r.left() + i / (n - 1) * r.width()
        y_of = lambda v: r.bottom() - (v - lo) / (hi - lo) * r.height()
        p.setFont(theme.mono_font(8))
        for k in range(5):
            v = lo + (hi - lo) * k / 4
            y = y_of(v)
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DotLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(theme.FAINT))
            p.drawText(QRectF(0, y - 7, r.left() - 6, 14), Qt.AlignRight | Qt.AlignVCenter, f"{v * 100:.0f}%")
        p.setPen(QPen(QColor(theme.MUTED), 1))
        p.drawLine(QPointF(r.left(), y_of(0)), QPointF(r.right(), y_of(0)))
        lx = r.left()
        for name, ys, color in self.lines:
            path, started, last = QPainterPath(), False, None
            for i, v in enumerate(ys):
                if v is None:
                    started = False
                    continue
                pt = QPointF(x_of(i), y_of(v))
                path.lineTo(pt) if started else path.moveTo(pt)
                started, last = True, v
            p.setPen(QPen(QColor(color), 2 if color == theme.ACCENT else 1.6))
            p.drawPath(path)
            p.setBrush(QColor(color))
            for i, v in enumerate(ys):
                if v is not None:
                    p.drawEllipse(QPointF(x_of(i), y_of(v)), 2, 2)
            p.setBrush(Qt.NoBrush)
            if last is not None:
                p.drawText(QPointF(r.right() + 5, y_of(last) + 4), f"{last * 100:.1f}%")
            p.drawText(QPointF(lx, 14), f"— {name}")
            lx += p.fontMetrics().horizontalAdvance(f"— {name}") + 18
        p.setPen(QColor(theme.FAINT))
        step = max(1, -(-n // 10))
        for i in range(0, n, step):
            t = self.labels[i]
            w = p.fontMetrics().horizontalAdvance(t)
            p.drawText(QPointF(min(max(x_of(i) - w / 2, 0), self.width() - w), r.bottom() + 15), t)
