"""MODEL tab: drivers -> 10-year forecast -> FCFF DCF, with residual income as a cross-check.

Every choice saves per company as you make it (with a dated history), and you can save a
named version at any point and reopen it later from the VERSIONS panel.
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHeaderView, QLabel,
    QTableWidget, QTableWidgetItem,
)

from ..analysis import dcf
from . import theme
from .buffett_page import Stat, card
from .panels import PanelPage
from .versions import VersionsPanel


def fmt(v, kind):
    if v is None or v == "" or (isinstance(v, float) and math.isnan(v)):
        return ""
    if kind == "%":
        return f"{v * 100:,.1f}%"
    if kind == "x":
        return f"{v:,.2f}x"
    if kind == "$":
        return f"{v:,.0f}"
    if kind == "yr":
        return f"{int(v)}"
    return str(v)


def parse(text: str, kind: str):
    t = text.strip().replace(",", "").replace("$", "").replace("x", "")
    if t == "":
        return None
    if kind == "text":
        return "TAM" if t.lower().startswith("t") else "Growth"
    pct = t.endswith("%")
    v = float(t.rstrip("%"))
    if kind == "%":
        return v / 100 if (pct or abs(v) > 1.5) else v   # "10" or "10%" -> 0.10; "0.1" stays
    if kind == "yr":
        return int(v)
    return v


def grid_driver(key: str, t: int, act: dict) -> str | None:
    """Which driver a forecast cell (row key, forecast year t = 1..10) sets when you type in it."""
    if key == "growth" and str(act.get("method") or "growth").lower() != "tam":
        return "growth_y1" if t == 1 else "growth_y2_5" if t <= 5 else None
    if key == "margin":
        return f"margin@{t}"     # that year only (the ramp itself is set in DRIVERS)
    if key == "share_change":
        return f"shares@{t}"     # that year only (the default rate is in DRIVERS)
    if key == "tax_rate":
        return "tax_y1_5" if t <= 5 else None
    if key == "sc":
        return "sc_y1_5" if t <= 5 else "sc_y6_10"
    return None


INPUT_BG = "#132131"     # tint for cells you can type in


def mm(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    x = v / 1e6
    return f"({abs(x):,.1f})" if x < 0 else f"{x:,.1f}"


class ModelPage(PanelPage):
    page_key = "model_v2"
    changed = Signal(dict)
    consensus_changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.a = dcf.ModelAssumptions()
        self.st = None
        self.result: dcf.ModelResult | None = None
        self.beta_hint = None
        self.market_price = None
        self.moat_score = None
        self.md = None
        self.consensus: dict = {}        # {"fy": {"FY2026": {"eps": .., "revenue": $, "cfps": .., "bvps": ..}}} (yours)
        self.materiality = 0.05
        self.cons_rows: list[dict] = []
        self._loading = False

        # cost of capital
        cc, cl = card()
        form = QFormLayout()

        def spin(lo, hi, step, dec, suffix=" %"):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setDecimals(dec)
            s.setSuffix(suffix)
            s.valueChanged.connect(self._edited)
            return s

        self.price = spin(0, 1e6, 0.5, 2, "")
        self.price.setPrefix("$ ")
        self.price.setSpecialValueText("latest market price")
        self.rfr, self.erp = spin(0, 20, 0.1, 2), spin(0, 20, 0.1, 2)
        self.beta = spin(0, 5, 0.05, 2, "")
        self.use_hint = QCheckBox("Use 5y beta vs S&&P 500")
        self.use_hint.stateChanged.connect(self._edited)
        self.extra = spin(-5, 20, 0.25, 2)
        self.kd, self.mtax = spin(0, 30, 0.25, 2), spin(0, 50, 1, 1)
        self.kd_auto = QCheckBox("Use the company's own rate on its debt")
        self.kd_auto.stateChanged.connect(self._edited)
        self.kd_why = QLabel("")
        self.kd_why.setWordWrap(True)
        self.kd_why.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        form.addRow("Share price", self.price)
        form.addRow("Risk-free rate", self.rfr)
        form.addRow("Equity risk premium", self.erp)
        form.addRow("Levered beta", self.beta)
        form.addRow("", self.use_hint)
        form.addRow("Add'l premium", self.extra)
        form.addRow("Pre-tax cost of debt", self.kd)
        form.addRow("", self.kd_auto)
        form.addRow("", self.kd_why)
        form.addRow("Marginal tax rate", self.mtax)
        cl.addLayout(form)
        self.cc_out = QLabel("")
        self.cc_out.setFont(theme.mono_font(9))
        self.cc_out.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        cl.addWidget(self.cc_out)
        cl.addStretch()
        cc.setMinimumWidth(500)
        cc.setMaximumWidth(560)
        p_cc = self.add_panel("capital", "COST OF CAPITAL", cc, Qt.LeftDockWidgetArea)

        # drivers
        dc, dl = card()
        self.drivers = QTableWidget(0, 3)
        self.drivers.setHorizontalHeaderLabels(["Yours ✎", "Suggested", "Active"])
        self.drivers.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed |
                                     QAbstractItemView.AnyKeyPressed | QAbstractItemView.SelectedClicked)
        self.drivers.setShowGrid(False)
        self.drivers.verticalHeader().setDefaultSectionSize(26)
        self.drivers.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.drivers.horizontalHeader().setMinimumSectionSize(56)
        self.drivers.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                    f"border: none; padding: 0px 6px; font-weight: 400; }}")
        self.drivers.itemChanged.connect(self._driver_edited)
        dl.addWidget(self.drivers, 1)
        hint = QLabel("Type in the blue Yours column (or the blue cells in FORECAST) to override (10 = 10%). Clear a cell to go back to the suggestion. "
                      "Hover a row for where the suggestion comes from.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        dl.addWidget(hint)
        self._drivers_card = dc

        # forecast
        fc, fl = card()
        self.grid = QTableWidget()
        self.grid.setShowGrid(False)
        self.grid.setAlternatingRowColors(True)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.grid.verticalHeader().setDefaultSectionSize(26)
        self.grid.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                 f"border: none; padding: 0px 6px; font-weight: 400; }}")
        self.grid.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed |
                                  QAbstractItemView.AnyKeyPressed)
        self.grid.itemChanged.connect(self._grid_edited)
        fhint = QLabel("Blue cells are inputs: click one and type (10 = 10%), then Enter. Each sets a driver "
                       "(hover to see which); your value shows in DRIVERS > Yours and everything recalculates. "
                       "Operating margin cells set that year only. Clear a cell to go back to the suggestion.")
        fhint.setWordWrap(True)
        fhint.setStyleSheet(f"color: {theme.BLUE}; background: transparent;")
        fl.addWidget(fhint)
        fl.addWidget(self.grid, 1)
        p_fc = self.add_panel("forecast", "FORECAST  ·  $mm", fc, right_of=p_cc)
        self.add_panel("drivers", "DRIVERS", self._drivers_card, below=p_cc)

        # valuation
        vc, vl = card()
        g = QGridLayout()
        self.s_vps, self.s_px, self.s_up = Stat("DCF value / share"), Stat("Price"), Stat("Upside / (downside)")
        self.s_ri, self.s_tv, self.s_wacc = Stat("Residual income / share"), Stat("Terminal % of EV"), Stat("WACC")
        for i, w in enumerate([self.s_vps, self.s_px, self.s_up, self.s_ri, self.s_tv, self.s_wacc]):
            g.addWidget(w, i // 3, i % 3)
        vl.addLayout(g)
        self.val_detail = QLabel("")
        self.val_detail.setFont(theme.mono_font(9))
        self.val_detail.setWordWrap(True)
        self.val_detail.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        vl.addWidget(self.val_detail)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet(f"color: {theme.AMBER}; background: transparent;")
        vl.addWidget(self.notes)
        vl.addStretch()
        p_val = self.add_panel("valuation", "VALUATION", vc, below=p_fc)

        # three-stage fade
        tc, tl = card()
        trow = QGridLayout()
        trow.addWidget(QLabel("Headline value"), 0, 0)
        self.stages = QComboBox()
        self.stages.addItem("Two-stage (terminal ROIC forever)", 2)
        self.stages.addItem("Three-stage (fade, then WACC)", 3)
        self.stages.setToolTip("Two-stage keeps your terminal ROIC above WACC forever. Three-stage lets the return "
                               "on new capital fade to its end value over the fade years, then assumes new "
                               "investment earns exactly WACC (growth adds no value). This choice also feeds Summary.")
        self.stages.currentIndexChanged.connect(self._stages_edited)
        trow.addWidget(self.stages, 0, 1)
        trow.setColumnStretch(1, 1)
        tl.addLayout(trow)
        g3 = QGridLayout()
        self.s_2st, self.s_3st = Stat("Two-stage / share"), Stat("Three-stage / share")
        self.s_st1, self.s_st2, self.s_st3 = Stat("Stage 1 % of EV"), Stat("Stage 2 % of EV"), Stat("Stage 3 % of EV")
        for i, w in enumerate([self.s_2st, self.s_3st]):
            g3.addWidget(w, 0, i)
        for i, w in enumerate([self.s_st1, self.s_st2, self.s_st3]):
            g3.addWidget(w, 1, i)
        tl.addLayout(g3)
        thint = QLabel("Stage 2 inputs are the four 'Stage 2' rows in DRIVERS (blue Yours column). "
                       "Fade length is suggested from your moat score. When stages 2 + 3 carry most of the value, "
                       "the price depends mostly on how long the moat lasts.")
        thint.setWordWrap(True)
        thint.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        tl.addWidget(thint)
        self.fade = QTableWidget()
        self.fade.setShowGrid(False)
        self.fade.setAlternatingRowColors(True)
        self.fade.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.fade.verticalHeader().setDefaultSectionSize(24)
        self.fade.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                 f"border: none; padding: 0px 6px; font-weight: 400; }}")
        tl.addWidget(self.fade, 1)
        self.fade_detail = QLabel("")
        self.fade_detail.setFont(theme.mono_font(9))
        self.fade_detail.setWordWrap(True)
        self.fade_detail.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        tl.addWidget(self.fade_detail)

        self.versions = VersionsPanel("DCF / sh")
        vwrap, vwl = card()
        vwl.addWidget(self.versions)
        p_fade = self.add_panel("fade", "THREE-STAGE  ·  FADE", tc, right_of=p_val)
        # consensus
        kc, kl = card()
        self.cons_head = QLabel("")
        self.cons_head.setWordWrap(True)
        self.cons_head.setStyleSheet(f"color: {theme.TEXT}; background: transparent;")
        kl.addWidget(self.cons_head)
        self.cons = QTableWidget()
        self.cons.setShowGrid(False)
        self.cons.verticalHeader().setDefaultSectionSize(24)
        self.cons.verticalHeader().setStyleSheet(f"QHeaderView::section {{ color: {theme.TEXT}; background: {theme.PANEL}; "
                                                 f"border: none; padding: 0px 6px; font-weight: 400; }}")
        self.cons.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed |
                                  QAbstractItemView.AnyKeyPressed)
        self.cons.itemChanged.connect(self._cons_edited)
        kl.addWidget(self.cons, 1)
        knote = QLabel("Your model restated by fiscal year so it lines up with consensus. Blue rows are consensus: "
                       "grey = Yahoo (this FY and next), type your own from any source for any year (clear to go back). "
                       "Amber % = at or past your Where to Care materiality. EPS = NOPAT - after-tax interest + other "
                       "income (driver), on your share-count driver.")
        knote.setWordWrap(True)
        knote.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        kl.addWidget(knote)
        p_cons = self.add_panel("consensus", "VS CONSENSUS  ·  BY FISCAL YEAR", kc, right_of=p_fade)
        p_ver = self.add_panel("versions", "VERSIONS", vwrap, right_of=p_cons)
        self.tabifyDockWidget(p_fade, p_cons)
        self.tabifyDockWidget(p_fade, p_ver)
        p_cons.raise_()
        self.resizeDocks([p_val, p_fade], [460, 640], Qt.Horizontal)
        self.resizeDocks([p_cc, p_fc], [440, 1100], Qt.Horizontal)
        self.resizeDocks([p_fc, p_val], [520, 360], Qt.Vertical)
        self.finish_layout()

    # ----- data in -----
    def set_data(self, statements, assumptions: dict | None):
        self.st = statements
        self.a = dcf.ModelAssumptions.from_dict(assumptions) if assumptions else dcf.ModelAssumptions()
        self._push()
        self.recompute()

    def set_market(self, price: float | None, beta: float | None):
        self.market_price, self.beta_hint = price, beta
        self.use_hint.setText(f"Use 5y beta vs S&&P 500 ({beta:.2f})" if beta is not None else
                              "Use 5y beta vs S&&P 500 (no price history)")
        self.recompute()

    def set_estimates(self, md):
        """Yahoo consensus (this FY and next) from the market data."""
        self.md = md
        if self.result is not None:
            self._render_consensus(self.result)

    def set_consensus(self, body: dict | None, materiality: float | None = None):
        self.consensus = {"fy": dict((body or {}).get("fy") or {})}
        if materiality:
            self.materiality = materiality
        if self.result is not None:
            self._render_consensus(self.result)

    def set_materiality(self, m: float | None):
        self.materiality = m or 0.05
        if self.result is not None:
            self._render_consensus(self.result)

    def yahoo_consensus(self, mine: list[dict]) -> dict:
        """Yahoo's current / next FY figures, matched to your fiscal-year labels by end date."""
        md = self.md
        out = {}
        if not md or not md.current_fy_end:
            return out
        from datetime import date as _d
        try:
            end0 = _d.fromisoformat(md.current_fy_end[:10])
        except ValueError:
            return out
        for est, end in ((md.current_fy, end0), (md.next_fy, dcf._add_years(end0, 1))):
            row = next((r for r in mine if abs((r["end"] - end).days) <= 45), None)
            if row is None or est is None:
                continue
            out[row["label"]] = {"eps": est.eps, "revenue": est.revenue, "analysts": est.analysts}
        return out

    def _cons_edited(self, item: QTableWidgetItem):
        if self._loading:
            return
        meta = item.data(Qt.UserRole)
        if not meta:
            return
        label, key = meta
        t = item.text().strip().replace(",", "").replace("$", "")
        fy = self.consensus.setdefault("fy", {})
        cur = dict(fy.get(label) or {})
        try:
            v = float(t) if t else None
        except ValueError:
            v = cur.get(key)
        if v is not None and key == "revenue":
            v *= 1e6
        if v is None:
            cur.pop(key, None)
        else:
            cur[key] = v
        if cur:
            fy[label] = cur
        else:
            fy.pop(label, None)
        self.consensus_changed.emit({"fy": fy})
        self._render_consensus(self.result)
        self.changed.emit(self.body())

    def _render_consensus(self, r):
        if r is None or self.st is None:
            return
        fys = [p for p in self.st.periods if p.kind == "FY"]
        if not fys:
            return
        mine = dcf.fiscal_years(r, fys[-1].label, fys[-1].end.date())
        yahoo = self.yahoo_consensus(mine)
        typed = self.consensus.get("fy") or {}
        cons = {}
        for row in mine:
            lab = row["label"]
            c = {k: v for k, v in (yahoo.get(lab) or {}).items() if k in ("eps", "revenue") and v is not None}
            c.update({k: v for k, v in (typed.get(lab) or {}).items() if v is not None})
            cons[lab] = c
        self.cons_rows = dcf.consensus_vs(mine, cons, self.materiality)
        spec = [("revenue", "Revenue ($mm)"), ("eps", "EPS"), ("cfps", "Cash flow / share"), ("bvps", "Book value / share")]
        labels = []
        for _k, name in spec:
            labels += [f"{name}, yours", "   consensus ✎", "   you vs consensus"]
        self._loading = True
        self.cons.clear()
        self.cons.setRowCount(len(labels))
        self.cons.setColumnCount(len(mine))
        self.cons.setHorizontalHeaderLabels([m["label"] for m in mine])
        self.cons.setVerticalHeaderLabels(labels)
        amber = 0
        for j, (m, cr) in enumerate(zip(mine, self.cons_rows)):
            for i, (key, _name) in enumerate(spec):
                d = cr[key]
                scale = 1e6 if key == "revenue" else 1
                fmt_ = (lambda v: f"{v / scale:,.0f}") if key == "revenue" else (lambda v: f"{v:,.2f}")
                yours = QTableWidgetItem(fmt_(d["yours"]) if d["yours"] is not None else "")
                yours.setFlags(yours.flags() & ~Qt.ItemIsEditable)
                cv = d["consensus"]
                mine_typed = (typed.get(m["label"]) or {}).get(key) is not None
                ci = QTableWidgetItem(fmt_(cv) if cv is not None else "")
                ci.setData(Qt.UserRole, (m["label"], key))
                ci.setBackground(QBrush(QColor(INPUT_BG)))
                ci.setForeground(QBrush(QColor(theme.BLUE if mine_typed else theme.MUTED)))
                y = yahoo.get(m["label"]) or {}
                ci.setToolTip("Your consensus figure" if mine_typed else
                              (f"Yahoo consensus ({y.get('analysts') or '?'} analysts). Type to replace."
                               if cv is not None else "Type a consensus figure (revenue in $mm)"))
                if mine_typed:
                    f = ci.font()
                    f.setBold(True)
                    ci.setFont(f)
                di = QTableWidgetItem(f"{d['diff'] * 100:+.1f}%" if d["diff"] is not None else "")
                di.setFlags(di.flags() & ~Qt.ItemIsEditable)
                if d["flag"]:
                    di.setForeground(QBrush(QColor(theme.AMBER)))
                    amber += 1
                for k, it in enumerate((yours, ci, di)):
                    it.setFont(self.mono)
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.cons.setItem(i * 3 + k, j, it)
        theme.fit_columns(self.cons)
        h = self.cons.horizontalHeader().height() + 24 * len(labels) + 4
        self.cons.setMinimumHeight(min(h, 520))
        self._loading = False
        first = self.cons_rows[0]["eps"] if self.cons_rows else {}
        self.cons_head.setText(
            f"{len(mine)} fiscal years. {amber} figure(s) differ from consensus by your materiality "
            f"({self.materiality:.0%}) or more." + (f" {mine[0]['label']} EPS: yours {first['yours']:,.2f} vs "
                                                   f"consensus {first['consensus']:,.2f}."
                                                   if first.get("yours") is not None and first.get("consensus") else ""))

    def set_moat(self, score: float | None):
        if score != self.moat_score:
            self.moat_score = score
            self.recompute(save=self.result is not None)

    def set_versions(self, versions):
        self.versions.set_versions(versions)

    def _push(self):
        self._loading = True
        a = self.a
        self.price.setValue(a.price or 0)
        self.rfr.setValue(a.rfr * 100)
        self.erp.setValue(a.erp * 100)
        self.beta.setValue(a.beta if a.beta is not None else (self.beta_hint or 1.0))
        self.use_hint.setChecked(a.beta is None)
        self.beta.setEnabled(a.beta is not None)
        self.extra.setValue(a.extra_premium * 100)
        if a.kd_yours and a.cost_of_debt is not None:
            self.kd.setValue(a.cost_of_debt * 100)
        self.kd_auto.setChecked(not a.kd_yours)
        self.kd.setEnabled(a.kd_yours)
        self.mtax.setValue(a.marginal_tax * 100)
        self.stages.setCurrentIndex(1 if a.stages == 3 else 0)
        self._loading = False

    def _edited(self, *_):
        if self._loading:
            return
        a = self.a
        a.price = self.price.value() or None
        a.rfr, a.erp = self.rfr.value() / 100, self.erp.value() / 100
        a.beta = None if self.use_hint.isChecked() else self.beta.value()
        self.beta.setEnabled(not self.use_hint.isChecked())
        a.extra_premium = self.extra.value() / 100
        a.kd_yours = not self.kd_auto.isChecked()
        self.kd.setEnabled(a.kd_yours)
        a.cost_of_debt = self.kd.value() / 100 if a.kd_yours else None
        a.marginal_tax = self.mtax.value() / 100
        self.recompute(save=True)

    def _stages_edited(self, *_):
        if self._loading:
            return
        self.a.stages = self.stages.currentData() or 2
        self.recompute(save=True)

    def _driver_edited(self, item: QTableWidgetItem):
        if self._loading or item.column() != 0:
            return
        key = item.data(Qt.UserRole)
        kind = dcf.DRIVERS[key][1]
        try:
            v = parse(item.text(), kind)
        except ValueError:
            v = self.a.overrides.get(key)
        if v is None:
            self.a.overrides.pop(key, None)
        else:
            self.a.overrides[key] = v
        self.recompute(save=True)

    def _grid_edited(self, item: QTableWidgetItem):
        if self._loading:
            return
        meta = item.data(Qt.UserRole)
        if not meta:
            return
        key, kind = meta
        if key.startswith(("margin@", "shares@")):
            t = key.split("@")[1]
            store = self.a.margin_by_year if key.startswith("margin@") else self.a.shares_by_year
            try:
                v = parse(item.text(), kind)
            except ValueError:
                v = store.get(t)
            if v is None:
                store.pop(t, None)
            else:
                store[t] = v
            self.recompute(save=True)
            return
        try:
            v = parse(item.text(), kind)
        except ValueError:
            v = self.a.overrides.get(key)
        if v is None:
            self.a.overrides.pop(key, None)
        else:
            self.a.overrides[key] = v
        self.recompute(save=True)

    def body(self) -> dict:
        d = self.a.to_dict()
        if self.result:
            v = self.result.valuation
            d["_result"] = {"value_per_share": v["value_per_share"], "price": v["price"],
                            "ri_per_share": self.result.ri.get("value_per_share"), "wacc": self.result.capital["wacc"],
                            "stages": v.get("stages", 2), "two_stage_vps": v.get("two_stage_vps"),
                            "three_stage_vps": (v.get("three") or {}).get("value_per_share"),
                            "eps_yr1": next((f.get("eps") for f in self.result.forecast if f.get("t") == 1), None),
                            "eps_fy": {c["label"]: c["eps"]["yours"] for c in self.cons_rows[:3]},
                            "eps_fy_cons": {c["label"]: c["eps"]["consensus"] for c in self.cons_rows[:3]}}
        return d

    def recompute(self, save: bool = False):
        if self.st is None:
            return
        a = dcf.ModelAssumptions.from_dict(self.a.to_dict())
        if a.price is None:
            a.price = self.market_price
        try:
            r = self.result = dcf.compute(self.st, a, beta_hint=self.beta_hint, moat_score=self.moat_score)
        except Exception as exc:  # incomplete history: say so instead of crashing the tab
            self.result = None
            self.notes.setText(f"Can't build the model for this company yet: {exc}")
            return
        self._render(r, a)
        if save:
            self.changed.emit(self.body())

    # ----- render -----
    def _render(self, r: dcf.ModelResult, a):
        c = r.capital
        if self.use_hint.isChecked():
            self._loading = True
            self.beta.setValue(c["beta"])
            self._loading = False
        if not a.kd_yours:     # show the rate in use (untick the box to type your own)
            self._loading, was = True, self._loading
            self.kd.setValue(c["cost_of_debt"] * 100)
            self._loading = was
        self.kd_why.setText(c.get("kd_why", "") if not a.kd_yours else
                            f"Your input. Company's own rate: {c['kd_suggested']:.2%}." if c.get("kd_suggested") else "Your input.")
        self.cc_out.setText(f"Beta used        {c['beta']:.2f}  ({c['beta_source']})\n"
                            f"Cost of equity   {c['ke'] * 100:.2f}%\n"
                            f"After-tax debt   {c['kd_after'] * 100:.2f}%\n"
                            f"Debt / capital   {c['weight_debt'] * 100:.1f}%\n"
                            f"WACC             {c['wacc'] * 100:.2f}%")
        # drivers
        self._loading = True
        self.drivers.setRowCount(len(r.drivers))
        self.drivers.setVerticalHeaderLabels([d.label for d in r.drivers])
        for i, d in enumerate(r.drivers):
            for j, (v, editable) in enumerate([(d.override, True), (d.suggested, False), (d.active, False)]):
                it = QTableWidgetItem(fmt(v, d.kind) if v is not None else "")
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                it.setData(Qt.UserRole, d.key)
                it.setToolTip(f"Suggested: {d.why}")
                if editable:
                    it.setFlags(it.flags() | Qt.ItemIsEditable)
                    it.setForeground(QBrush(QColor(theme.BLUE)))
                    it.setBackground(QBrush(QColor(INPUT_BG)))
                    it.setToolTip(f"Type your own value here (10 = 10%). Suggested: {d.why}")
                else:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if j == 1:
                        it.setForeground(QBrush(QColor(theme.MUTED)))
                self.drivers.setItem(i, j, it)
        theme.fit_columns(self.drivers)
        self._loading = False

        # forecast grid: last 3 FY + LTM, years 1..10, terminal
        hist = [h for h in r.history if h["kind"] == "FY"][-3:] + [h for h in r.history if h["kind"] == "LTM"]
        cols = [h["label"] for h in hist] + [f["label"] for f in r.forecast]
        rows = [("Revenue", "revenue", "$"), ("  growth", "growth", "%"), ("Operating margin", "margin", "%"),
                ("Operating income (EBIT)", "ebit", "$"), ("Tax rate", "tax_rate", "%"), ("NOPAT", "nopat", "$"),
                ("Sales-to-capital", "sc", "x"), ("Reinvestment", "reinvest", "$"), ("FCFF", "fcff", "$"),
                ("Invested capital", "ic", "$"), ("ROIC (on beginning IC)", "roic", "%"),
                ("Discount factor", "df", "f"), ("PV of FCFF", "pv", "$"),
                ("Net income (EPS basis)", "net_income", "$"), ("Diluted shares, change", "share_change", "%"),
                ("Diluted shares (mm)", "shares", "$"),
                ("EPS", "eps", "ps"), ("Cash flow / share (FCFE)", "cfps", "ps"), ("Book value / share", "bvps", "ps")]
        for h in hist:
            if h.get("shares") and h.get("net_income") is not None:
                h.setdefault("eps", h["net_income"] / h["shares"])
            if h.get("shares") and h.get("equity") is not None:
                h.setdefault("bvps", h["equity"] / h["shares"])
        act = {d.key: d.active for d in r.drivers}
        self._loading = True
        self.grid.clear()
        self.grid.setRowCount(len(rows))
        self.grid.setColumnCount(len(cols))
        self.grid.setHorizontalHeaderLabels(cols)
        self.grid.setVerticalHeaderLabels([x[0] for x in rows])
        for j, colrow in enumerate(hist + r.forecast):
            is_hist = j < len(hist)
            for i, (_, key, kind) in enumerate(rows):
                v = colrow.get(key)
                text = mm(v) if kind == "$" else (f"{v:.3f}" if kind == "f" and v is not None else
                                                  (f"{v:,.2f}" if v is not None else "") if kind == "ps" else fmt(v, kind))
                it = QTableWidgetItem(text)
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if is_hist:
                    it.setForeground(QBrush(QColor(theme.MUTED)))
                if key == "fcff" and not is_hist:
                    it.setForeground(QBrush(QColor(theme.ACCENT)))
                t = j - len(hist) + 1
                drv = grid_driver(key, t, act) if not is_hist and t <= 10 else None
                if drv:
                    it.setFlags(it.flags() | Qt.ItemIsEditable)
                    it.setData(Qt.UserRole, (drv, kind))
                    it.setForeground(QBrush(QColor(theme.BLUE)))
                    it.setBackground(QBrush(QColor(INPUT_BG)))
                    if drv.startswith("shares@"):
                        mine = drv.split("@")[1] in (self.a.shares_by_year or {})
                        it.setToolTip(f"Your % change in diluted shares for {colrow['label']} only. Clear it to go "
                                      "back to the yearly rate in DRIVERS." if mine else
                                      f"Type the % change in diluted shares for {colrow['label']} only "
                                      "(negative = net buyback). The default rate is in DRIVERS.")
                        if colrow.get("buyback_short"):
                            it.setForeground(QBrush(QColor(theme.AMBER)))
                            it.setToolTip(it.toolTip() + f"\nRetiring these shares costs about "
                                          f"${colrow['buyback_cost'] / 1e6:,.0f}mm, more than this year's FCFE "
                                          f"(${colrow['fcfe'] / 1e6:,.0f}mm).")
                    elif drv.startswith("margin@"):
                        mine = drv.split("@")[1] in (self.a.margin_by_year or {})
                        it.setToolTip(f"Your operating margin for {colrow['label']} only (other years don't move). "
                                      "Clear it to go back to the ramp from DRIVERS." if mine else
                                      f"Type to set {colrow['label']}'s margin only. The ramp (yr 1 margin to target "
                                      "by the year you choose) is set in DRIVERS.")
                    else:
                        mine = drv in self.a.overrides
                        it.setToolTip(f"Type to set: {dcf.DRIVERS[drv][0]}"
                                      + ("  (yours)" if mine else "  (suggested now)"))
                    if mine:
                        f = it.font()
                        f.setBold(True)
                        it.setFont(f)
                else:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.grid.setItem(i, j, it)
        theme.fit_columns(self.grid)
        self._loading = False

        v, ri = r.valuation, r.ri
        price = v["price"]
        self.s_vps.set(f"${v['value_per_share']:,.2f}" if v["value_per_share"] else "—", theme.ACCENT)
        self.s_px.set(f"${price:,.2f}" if price else "—")
        up = v["upside"]
        self.s_up.set(f"{up * 100:+.1f}%" if up is not None else "—", theme.ACCENT if (up or 0) > 0 else theme.RED)
        self.s_ri.set(f"${ri['value_per_share']:,.2f}" if ri.get("value_per_share") else "n/m")
        self.s_tv.set(f"{v['tv_pct_ev'] * 100:.0f}%" if v["tv_pct_ev"] else "—",
                      theme.AMBER if (v["tv_pct_ev"] or 0) > 0.75 else None)
        self.s_wacc.set(f"{c['wacc'] * 100:.2f}%")
        three = v.get("stages") == 3
        self.s_vps.k.setText("DCF value / share (three-stage)" if three else "DCF value / share")
        self.s_tv.k.setText("Beyond yr 10 % of EV" if three else "Terminal % of EV")
        src = "your price" if self.a.price else "latest market price"
        beyond = (v["ev"] - v["pv_fcff"]) if three and v.get("ev") is not None else v["pv_tv"]
        self.val_detail.setText(
            f"PV of FCFF (yrs 1-10)  {mm(v['pv_fcff'])}\n"
            + (f"PV beyond yr 10        {mm(beyond)}\n" if three else
               f"PV of terminal value   {mm(v['pv_tv'])}\n") +
            f"Enterprise value       {mm(v['ev'])}\nLess debt              ({mm(v['debt'])})\n"
            f"Plus cash & ST inv.    {mm(v['cash'])}\nEquity value           {mm(v['equity'])}\n"
            f"Implied EV / LTM rev   {fmt(v['ev_ltm_rev'], 'x')}\nImplied EV / LTM EBIT  {fmt(v['ev_ltm_ebit'], 'x')}\n"
            f"Revenue CAGR, 10 yrs   {fmt(v['rev_cagr_10'], '%')}\n"
            f"Price: {src}.  Residual income uses the same forecast at the cost of equity "
            f"({c['ke'] * 100:.2f}%) on today's book equity; a big gap to the DCF usually means book equity "
            f"is far from the capital the business really uses (goodwill, buybacks).")
        self.notes.setText("\n".join(r.notes))
        self._render_fade(r, v)
        self._render_consensus(r)

    def _render_fade(self, r: dcf.ModelResult, v: dict):
        t = v.get("three") or {}
        pick = v.get("stages", 2)
        self.s_2st.set(f"${v['two_stage_vps']:,.2f}" if v.get("two_stage_vps") else "—",
                       theme.ACCENT if pick == 2 else None)
        self.s_3st.set(f"${t['value_per_share']:,.2f}" if t.get("value_per_share") else "—",
                       theme.ACCENT if pick == 3 else None)
        pct = t.get("pct") or {}
        for i, w in ((1, self.s_st1), (2, self.s_st2), (3, self.s_st3)):
            x = pct.get(i)
            w.set(f"{x * 100:.0f}%" if x is not None else "—")
        rows = t.get("rows") or []
        spec = [("NOPAT", "nopat", "$"), ("  growth", "growth", "%"), ("Return on new capital", "ronic", "%"),
                ("Reinvestment", "reinvest", "$"), ("FCFF", "fcff", "$"), ("PV of FCFF", "pv", "$")]
        self.fade.clear()
        self.fade.setRowCount(len(spec))
        self.fade.setColumnCount(len(rows))
        self.fade.setHorizontalHeaderLabels([x["label"] for x in rows])
        self.fade.setVerticalHeaderLabels([x[0] for x in spec])
        for j, row in enumerate(rows):
            for i, (_, key, kind) in enumerate(spec):
                val = row.get(key)
                it = QTableWidgetItem(mm(val) if kind == "$" else fmt(val, kind))
                it.setFont(self.mono)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if key == "fcff":
                    it.setForeground(QBrush(QColor(theme.ACCENT)))
                self.fade.setItem(i, j, it)
        theme.fit_columns(self.fade)
        self.fade.setVisible(bool(rows))
        if t.get("ev"):
            self.fade_detail.setText(
                f"PV stage 1 (yrs 1-10)       {mm(t['pv1'])}\n"
                f"PV stage 2 ({t['years']} fade yrs)     {mm(t['pv2'])}\n"
                f"PV stage 3 (NOPAT / WACC)   {mm(t['pv3'])}\n"
                f"Enterprise value            {mm(t['ev'])}\n"
                f"Stage 3 uses next year's NOPAT ({mm(t['nopat_next'])}) / WACC: new capital earns its cost, "
                f"so terminal growth doesn't change it.")
        else:
            self.fade_detail.setText("Three-stage value needs a positive WACC.")
