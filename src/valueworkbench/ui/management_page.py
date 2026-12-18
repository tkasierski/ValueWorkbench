"""MANAGEMENT tab: capital allocation record, pay and dilution, accounting flags, governance,
and your four grades. The app computes the record; the grades and verdict are yours."""
from __future__ import annotations

import pandas as pd
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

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

    def __init__(self, key, label):
        super().__init__()
        self.key = key
        self.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 6)
        t = QLabel(label)
        t.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; background: transparent;")
        lay.addWidget(t)
        row = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.buttons = []
        for g in range(6):
            b = QPushButton(str(g))
            b.setCheckable(True)
            b.setFixedWidth(38)
            b.setStyleSheet(f"QPushButton:checked {{ background: {theme.ACCENT_DIM}; border: 1px solid {theme.ACCENT}; "
                            f"color: {theme.ACCENT}; }}")
            self.group.addButton(b, g)
            self.buttons.append(b)
            row.addWidget(b)
        row.addStretch()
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

    def set(self, d):
        self.grade = d.get("grade")
        for b in self.buttons:
            b.setChecked(self.group.id(b) == self.grade)
        self.note.setText(d.get("note", ""))

    def get(self):
        return {"grade": self.grade, "note": self.note.text().strip()}


class ManagementPage(PanelPage):
    page_key = "management"
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.mg = G.blank()
        self.st = self.md = self.buffett = self.filings = None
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
        self.bb = grid.table(stick_right=True)
        al.addWidget(self.bb, 1)
        al.addWidget(grid.note("Average price paid = $ spent / shares repurchased, against that fiscal year's "
                               "trading range (put on the same split basis as the reported share count). "
                               "Position 0% = bought at the low, 100% = at the high."))
        p_alloc = self.add_panel("allocation", "CAPITAL ALLOCATION RECORD", ac, below=p_cash)

        # grades
        gc, gl = card()
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        il = QVBoxLayout(inner)
        il.addWidget(grid.note(
            "Before grading candor: read shareholder letters and results commentary (mostly not in the 10-K). "
            "Salesperson or partner? Do they own mistakes and give bad news plainly?", theme.AMBER))
        il.addWidget(grid.note(
            "Read the comp group's commentary too: how does each team talk about share, margins, pricing? "
            "Whose story do the numbers back?", theme.AMBER))
        self.grade_rows = {}
        for k, label in G.GRADES:
            r = GradeRow(k, label)
            r.edited.connect(self._edited)
            self.grade_rows[k] = r
            il.addWidget(r)
        self.verdict = QPlainTextEdit()
        self.verdict.setPlaceholderText("Your one-line verdict on management")
        self.verdict.setMaximumHeight(70)
        self.verdict.textChanged.connect(self._text_changed)
        il.addWidget(self.verdict)
        il.addWidget(grid.note("No 0-100 score on purpose: one integrity red flag can outweigh everything else."))
        il.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(inner)
        sc.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        gl.addWidget(sc)
        gc.setMinimumWidth(380)
        gc.setMaximumWidth(480)
        p_gr = self.add_panel("grades", "YOUR GRADES (0-5)", gc, right_of=p_cash)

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
        self.tabifyDockWidget(p_pay, p_acct)
        self.tabifyDockWidget(p_pay, p_gov)
        p_pay.raise_()
        self.resizeDocks([p_cash, p_gr], [1000, 520], Qt.Horizontal)
        self.resizeDocks([p_gr, p_pay], [440, 450], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_data(self, statements, body, buffett=None, filings=None, model_history=None):
        self.st, self.buffett, self.filings = statements, buffett, filings
        self.model_history = model_history or []
        self.mg = G.normalize(body)
        self._loading = True
        for k, r in self.grade_rows.items():
            r.set(self.mg["grades"][k])
        self.verdict.setPlainText(self.mg["verdict"])
        self.candor.setPlainText(self.mg["candor_log"])
        for k, e in self.gov.items():
            e.setText(str(self.mg["gov"].get(k, "")))
        self._loading = False
        self.render()

    def set_market(self, md):
        self.md = md
        self.render_buybacks()

    def body(self) -> dict:
        return dict(self.mg)

    def _collect(self):
        for k, r in self.grade_rows.items():
            self.mg["grades"][k] = r.get()
        self.mg["verdict"] = self.verdict.toPlainText().strip()
        self.mg["candor_log"] = self.candor.toPlainText().strip()
        self.mg["gov"] = {k: e.text().strip() for k, e in self.gov.items()}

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
        self.changed.emit(self.body())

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

    def render_buybacks(self):
        if self.st is None:
            return
        bq = G.buyback_quality(self.st, self.md)
        cols = ["Spent ($mm)", "Shares (mm)", "Avg paid", "Year low", "Year high", "Position", ""]
        grid.reset(self.bb, [b["label"] for b in bq], cols)
        for i, b in enumerate(bq):
            vals = [(grid.fmt(b["spent"], "$"), None), (grid.fmt(b["shares"], "$"), None),
                    (f"${b['paid']:,.2f}", theme.TEXT), (f"${b['low']:,.2f}" if b["low"] else "", theme.MUTED),
                    (f"${b['high']:,.2f}" if b["high"] else "", theme.MUTED),
                    (grid.fmt(b["position"], "%"), theme.AMBER if b["flag"] else None), (b["flag"], theme.AMBER)]
            for j, (t, c) in enumerate(vals):
                self.bb.setItem(i, j, grid.item(t, self.mono if j < 6 else None, color=c, right=j < 6,
                                                tip=f"Range basis: {b['basis']}" if b["basis"] else ""))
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
