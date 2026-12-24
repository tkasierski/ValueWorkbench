"""SUMMARY tab: your conclusions, your valuation blend, and red-flag screens (Altman Z, Beneish M).

The conclusions and the blend only show your own saved work for this company; nothing here grades or
decides anything for you. The screens are screens, not verdicts: they point at where to read the 10-K
more carefully.
"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from ..analysis import factors as F
from ..analysis import management as G
from ..analysis import moat as M
from ..analysis import scores
from ..analysis import valuation_summary as V
from ..analysis.reverse_dcf import TARGETS as RDCF_TARGETS
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

ZONE_COLOR = {"safe": theme.ACCENT, "grey": theme.AMBER, "distress": theme.RED,
              "unlikely": theme.ACCENT, "watch": theme.AMBER, "likely": theme.RED}
ZONE_WORD = {"safe": "SAFE", "grey": "GREY ZONE", "distress": "DISTRESS",
             "unlikely": "NO RED FLAG", "watch": "WATCH", "likely": "RED FLAG"}
YEARS = 8


def _big(text: str = "—") -> QLabel:
    lab = QLabel(text)
    lab.setFont(theme.mono_font(18))
    lab.setStyleSheet(f"color: {theme.TEXT}; background: transparent; font-weight: 700;")
    return lab


NOT_DONE = "Not done yet"
BLEND_ROWS = [(k, {"comps": "Comps (peer multiples)"}.get(k, lab)) for k, lab in V.METHODS] + [
    ("reverse_dcf", "Reverse DCF (context)"), ("theoretical_loss", "Theoretical loss (context)")]
METHOD_TAB = {"buffett": "BUFFETT STYLE", "model": "MODEL", "comps": "COMPS", "reverse_dcf": "REVERSE DCF",
              "theoretical_loss": "THEORETICAL LOSS"}


def _short(text: str | None, n: int = 260) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + " …"


def _money(v) -> str:
    return f"${v:,.2f}" if isinstance(v, (int, float)) else "—"


def _pct(v, signed: bool = True) -> str:
    if not isinstance(v, (int, float)):
        return ""
    return f"{v * 100:+.0f}%" if signed else f"{v * 100:.0f}%"


class _Conclusion(QFrame):
    """One line of the conclusions panel: what it is, your result, the gist, and a jump to its tab."""

    def __init__(self, title: str, tab: str | None, go):
        super().__init__()
        self.setStyleSheet(f"QFrame {{ background: transparent; border: none; border-bottom: 1px solid {theme.BORDER}; }}"
                           " QLabel { border: none; }")
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 6, 0, 8)
        lay.setHorizontalSpacing(10)
        lay.setVerticalSpacing(3)
        t = QLabel(title.upper())
        t.setStyleSheet(f"color: {theme.MUTED}; font-weight: 700; letter-spacing: 1px; font-size: 11px;")
        lay.addWidget(t, 0, 0)
        self.head = QLabel(NOT_DONE)
        self.head.setTextFormat(Qt.PlainText)
        self.head.setWordWrap(True)
        self.head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.head, 1, 0, 1, 2)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.RichText)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setStyleSheet(f"color: {theme.MUTED};")
        lay.addWidget(self.detail, 2, 0, 1, 2)
        lay.setColumnStretch(0, 1)
        if tab:
            b = QPushButton(f"Open {tab.title()} →")
            b.setCursor(Qt.PointingHandCursor)
            b.setFlat(True)
            b.setStyleSheet(f"QPushButton {{ color: {theme.BLUE}; background: transparent; border: none; padding: 0 2px; }}"
                            f" QPushButton:hover {{ text-decoration: underline; border: none; }}")
            b.setToolTip(f"Go to the {tab.title()} tab")
            b.clicked.connect(lambda: go(tab))
            lay.addWidget(b, 0, 1, Qt.AlignRight)

    def show_result(self, head: str | None, detail: str = "", color: str | None = None):
        """head None = not done yet. detail is HTML (escape your text before passing it)."""
        self.head.setText(head or NOT_DONE)
        c = color or (theme.TEXT if head else theme.FAINT)
        self.head.setStyleSheet(f"color: {c}; font-weight: {700 if head else 400}; font-size: 13px;")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))


class SummaryPage(PanelPage):
    page_key = "summary_v2"          # new default panels; older saved layouts of this page are dropped
    go_tab = Signal(str)              # tab name to open
    changed = Signal(dict)            # valuation-blend settings to save for this company
    target_requested = Signal(str, float)   # ("price_target" | "buy_target", value), only on a click

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.st = self.profile = self.md = None
        self.source = None            # callable -> inputs dict (set by the main window)
        self.inp: dict = {}
        self.cik = None
        self.state = V.from_body(None)
        self.blended = None
        self.buy = None
        self._dirty = False
        self._loading = False
        self._pull_timer = QTimer(self)
        self._pull_timer.setSingleShot(True)
        self._pull_timer.setInterval(120)
        self._pull_timer.timeout.connect(self._pull)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._save)

        # ----- your conclusions -----
        cc, cl = card()
        cl.addWidget(grid.note("Your own conclusions for this company, as you saved them on each tab. "
                               "Read-only here: change them on their tab."))
        go = self.go_tab.emit
        self.c = {
            "moat": _Conclusion("Moat scorecard", "MOAT", go),
            "management": _Conclusion("Management", "MANAGEMENT", go),
            "journal": _Conclusion("Thesis", "JOURNAL", go),
            "kill": _Conclusion("Kill criteria", "JOURNAL", go),
            "factors": _Conclusion("Critical factors", "CRITICAL FACTORS", go),
            "where_to_care": _Conclusion("Where to care", "WHERE TO CARE", go),
            "targets": _Conclusion("Your price targets", None, go),
            "notes": _Conclusion("Notes", "NOTES", go),
        }
        for w in self.c.values():
            cl.addWidget(w)
        cl.addStretch(1)
        p_c = self.add_panel("conclusions", "YOUR CONCLUSIONS", cc, Qt.LeftDockWidgetArea)

        # ----- valuation blend -----
        vc, vl = card()
        v_note = (grid.note("Your value per share from each method and the weight you give it. "
                               "Blended value = Σ(weight × value) ÷ Σ(weights of the methods that have a value), "
                               "so a method without a value yet drops out and the rest rescale. "
                               "Reverse DCF and Theoretical loss are context, not values, so they take no weight. "
                             "Hover a row for where its number comes from."))
        self.v_table = grid.table()
        cols = ["Value / share", "Your weight", "Share of blend", "vs price"]
        self.v_table.setRowCount(len(BLEND_ROWS))
        self.v_table.setColumnCount(len(cols))
        self.v_table.setHorizontalHeaderLabels(cols)
        self.v_table.setVerticalHeaderLabels([label for _k, label in BLEND_ROWS])
        self.v_table.horizontalHeader().setStretchLastSection(True)
        self.v_table.verticalHeader().setDefaultSectionSize(32)
        self.w_spin: dict[str, QDoubleSpinBox] = {}
        for i, (k, _label) in enumerate(V.METHODS):
            sp = QDoubleSpinBox()
            sp.setRange(0, 100)
            sp.setDecimals(0)
            sp.setSuffix(" %")
            sp.setFont(self.mono)
            sp.setToolTip("Your weight for this method. Weights needn't add to 100: they are rescaled over "
                          "the methods that have a value.")
            sp.valueChanged.connect(self._edited)
            self.w_spin[k] = sp
            self.v_table.setCellWidget(i, 1, sp)
        self.own = QDoubleSpinBox()
        self.own.setRange(0, 1e7)
        self.own.setDecimals(2)
        self.own.setPrefix("$ ")
        self.own.setSpecialValueText("type yours")
        self.own.setFont(self.mono)
        self.own.setToolTip("Your own value per share, from any work done outside the app")
        self.own.valueChanged.connect(self._edited)
        self.v_table.setCellWidget([k for k, _l in BLEND_ROWS].index("own"), 0, self.own)
        crow = QHBoxLayout()
        crow.addWidget(QLabel("Comps value from"))
        self.comps_basis = QComboBox()
        self.comps_basis.setToolTip("Which peer multiple sets the comps value. The basis (LTM, NTM, averages, "
                                    "normalized) and peer statistic are set on the Comps tab's Implied value panel")
        self.comps_basis.currentIndexChanged.connect(self._edited)
        crow.addWidget(self.comps_basis, 1)

        res = QGridLayout()
        res.setHorizontalSpacing(14)
        res.setVerticalSpacing(6)
        self.b_value = _big()
        self.b_up = grid.note("", theme.MUTED)
        self.mos = QDoubleSpinBox()
        self.mos.setRange(0, 90)
        self.mos.setDecimals(0)
        self.mos.setSuffix(" %")
        self.mos.setFont(self.mono)
        self.mos.setToolTip("Your required margin of safety. Until you change it, it follows the one on Buffett Style.")
        self.mos.valueChanged.connect(self._mos_edited)
        self.b_buy = _big()
        self.b_buy.setFont(theme.mono_font(14))
        lab = lambda t: grid.note(t, theme.MUTED)
        res.addWidget(lab("Blended value / share"), 0, 0)
        res.addWidget(self.b_value, 1, 0)
        res.addWidget(self.b_up, 2, 0)
        res.addWidget(lab("Required margin of safety"), 0, 1)
        res.addWidget(self.mos, 1, 1, Qt.AlignLeft)
        res.addWidget(lab("Buy price = blended × (1 − MOS)"), 0, 2)
        res.addWidget(self.b_buy, 1, 2)
        res.setColumnStretch(0, 2)
        res.setColumnStretch(2, 2)
        brow = QHBoxLayout()
        self.set_price_btn = QPushButton("Set as price target")
        self.set_price_btn.setToolTip("Write the blended value into your Price target (top of the window)")
        self.set_price_btn.clicked.connect(lambda: self.blended and self.target_requested.emit("price_target",
                                                                                               round(self.blended, 2)))
        self.set_buy_btn = QPushButton("Set as buy target")
        self.set_buy_btn.setToolTip("Write the buy price into your Buy target (top of the window)")
        self.set_buy_btn.clicked.connect(lambda: self.buy and self.target_requested.emit("buy_target",
                                                                                         round(self.buy, 2)))
        for b in (self.set_price_btn, self.set_buy_btn):
            b.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            brow.addWidget(b)
        brow.addStretch(1)
        self.b_targets = grid.note("", theme.MUTED)
        vl.addLayout(res)
        vl.addLayout(brow)
        vl.addWidget(self.b_targets)
        vl.addSpacing(6)
        vl.addWidget(self.v_table)
        vl.addLayout(crow)
        vl.addWidget(v_note)
        vl.addStretch(1)
        p_v = self.add_panel("blend", "VALUATION BLEND  ·  YOUR WEIGHTS", vc, right_of=p_c)

        zc, zl = card()
        self.z_big = _big()
        self.z_text = grid.note("", theme.TEXT)
        self.z_table = grid.table(stick_right=True)
        zl.addWidget(self.z_big)
        zl.addWidget(self.z_text)
        zl.addWidget(self.z_table, 1)
        self.z_note = grid.note("")
        zl.addWidget(self.z_note)
        p_z = self.add_panel("altman", "ALTMAN Z-SCORE  ·  BALANCE-SHEET DISTRESS", zc, below=p_v)

        mc, ml = card()
        self.m_big = _big()
        self.m_text = grid.note("", theme.TEXT)
        self.m_table = grid.table(stick_right=True)
        ml.addWidget(self.m_big)
        ml.addWidget(self.m_text)
        ml.addWidget(self.m_table, 1)
        ml.addWidget(grid.note(
            "M = -4.84 + 0.920 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI - 0.172 SGAI + 4.679 TATA "
            "- 0.327 LVGI (Beneish 1999). Index = this year vs last year; 1.00 means no change. Above -1.78 matched "
            "the profile of companies later caught manipulating; -2.22 is the stricter cutoff. Hover a row for "
            "what it measures."))
        p_m = self.add_panel("beneish", "BENEISH M-SCORE  ·  EARNINGS MANIPULATION", mc, right_of=p_z)
        self.tabifyDockWidget(p_z, p_m)
        p_z.raise_()
        self.resizeDocks([p_c, p_v], [520, 700], Qt.Horizontal)
        self.resizeDocks([p_v, p_z], [500, 240], Qt.Vertical)
        self.finish_layout()

    # ----- inputs from the main window -----
    def request_refresh(self):
        """Something was saved: re-read your work now if this page is showing, else when it next shows."""
        self._dirty = True
        if self.isVisible():
            self._pull_timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        self._dirty = True            # cheap to re-read; also picks up peers that finished loading on Comps
        self._pull_timer.start()

    def _pull(self):
        if self.source is None or not self._dirty:
            return
        self._dirty = False
        d = self.source()
        if d:
            self.set_inputs(d)

    def set_inputs(self, d: dict):
        """d: {"cik", "price", "bodies": {analysis key: saved body}, "notes_text", "comps": implied rows,
        "kill": [texts of tripped criteria] or None (None = use the saved count)}"""
        self.inp = d
        b = d.get("bodies") or {}
        if d.get("cik") != self.cik:
            self.cik = d.get("cik")
            mos = (b.get("buffett") or {}).get("required_mos")
            self.state = V.from_body(b.get("valuation_summary"), mos)
        elif not self.state.get("mos_set"):
            mos = (b.get("buffett") or {}).get("required_mos")
            if isinstance(mos, (int, float)):
                self.state["mos"] = float(mos)
        self._fill_controls()
        self.render_conclusions()
        self.render_blend()

    def _fill_controls(self):
        self._loading = True
        for k, sp in self.w_spin.items():
            if sp.value() != self.state["weights"][k]:
                sp.setValue(self.state["weights"][k])
        own = self.state.get("own_value") or 0
        if self.own.value() != own:
            self.own.setValue(own)
        if self.mos.value() != round(self.state["mos"] * 100):
            self.mos.setValue(round(self.state["mos"] * 100))
        rows = self.inp.get("comps") or []
        want = [(V.COMPS_ALL, "Median of all peer multiples")] + [(r["key"], r.get("label", r["key"])) for r in rows
                                                                  if r.get("per_share")]
        have = [(self.comps_basis.itemData(i), self.comps_basis.itemText(i)) for i in range(self.comps_basis.count())]
        if want != have:
            self.comps_basis.clear()
            for k, t in want:
                self.comps_basis.addItem(t, k)
        i = self.comps_basis.findData(self.state.get("comps_basis") or V.COMPS_ALL)
        self.comps_basis.setCurrentIndex(max(i, 0))
        self._loading = False

    def _edited(self, *_):
        if self._loading:
            return
        self.state["weights"] = {k: sp.value() for k, sp in self.w_spin.items()}
        self.state["own_value"] = self.own.value() or None
        basis = self.comps_basis.currentData()
        if basis is not None:
            self.state["comps_basis"] = basis
        self.render_blend()
        self._save_timer.start()

    def _mos_edited(self, *_):
        if self._loading:
            return
        self.state["mos"] = self.mos.value() / 100
        self.state["mos_set"] = True
        self.render_blend()
        self._save_timer.start()

    def _save(self):
        if self.cik:
            self.changed.emit(V.to_body(self.state))

    # ----- valuation blend -----
    def _price(self):
        p = self.md.price if self.md is not None and getattr(self.md, "price", None) else self.inp.get("price")
        return p if isinstance(p, (int, float)) and p > 0 else None

    def method_values(self) -> dict:
        b = self.inp.get("bodies") or {}
        res = lambda k: (b.get(k) or {}).get("_result") or {}
        return {"buffett": res("buffett").get("value_per_share"), "model": res("model").get("value_per_share"),
                "comps": V.comps_value(self.inp.get("comps") or [], self.state.get("comps_basis") or V.COMPS_ALL),
                "own": self.state.get("own_value")}

    def render_blend(self):
        price = self._price()
        vals = self.method_values()
        r = V.blend(vals, self.state["weights"])
        b = self.inp.get("bodies") or {}
        res = lambda k: (b.get(k) or {}).get("_result") or {}
        n_comps = len([x for x in self.inp.get("comps") or [] if x.get("per_share")])
        where = {"buffett": "Buffett Style tab: owner earnings in perpetuity (your saved inputs)",
                 "model": ("Model tab: your three-stage DCF value per share (fade)" if res("model").get("stages") == 3
                           else "Model tab: your two-stage DCF value per share"),
                 "comps": (f"Comps tab: {n_comps} peer multiples, on the basis and statistic set on the Comps tab"
                           if n_comps else "Comps tab: add peers to get a peer-implied value"),
                 "own": "Your own number, typed here"}
        for i, (k, _label) in enumerate(BLEND_ROWS):
            if k in vals:
                v = vals[k]
                if k != "own":
                    self.v_table.setItem(i, 0, grid.item(_money(v) if v is not None else NOT_DONE.lower(), self.mono,
                                                         color=theme.TEXT if v is not None else theme.FAINT,
                                                         tip=where[k]))
                share = r["shares"].get(k)
                self.v_table.setItem(i, 2, grid.item(_pct(share, False) if share is not None else "—", self.mono,
                                                     color=theme.ACCENT if share else theme.FAINT))
                up = V.upside(v, price)
                self.v_table.setItem(i, 3, grid.item(_pct(up) or "—", self.mono, color=theme.FAINT if up is None else
                                                     (theme.ACCENT if up > 0 else theme.RED)))
                tip = where[k]
            elif k == "reverse_dcf":
                rr = res("reverse_dcf")
                t, v = rr.get("target"), rr.get("value")
                done = v is not None and t in RDCF_TARGETS
                text = (f"{v:,.1f} yrs" if t == "H" else f"{v * 100:,.1f}%") if done else NOT_DONE.lower()
                self.v_table.setItem(i, 0, grid.item(text, self.mono, color=theme.TEXT if done else theme.FAINT))
                ctx = f"price implies this {RDCF_TARGETS[t].lower()}" if done else "solve it on the Reverse DCF tab"
                tip = "What today's price implies (Reverse DCF tab). Context, not a value, so no weight."
            else:
                tl = res("theoretical_loss")
                el = tl.get("expected_loss_pct")
                text = _pct(el) if el is not None else NOT_DONE.lower()
                if el is not None and price:
                    text += f" → {_money(price * (1 + el))}"
                self.v_table.setItem(i, 0, grid.item(text, self.mono, color=theme.RED if el is not None else theme.FAINT))
                bits = [f"{lab} {_pct(tl[key])}" for key, lab in (("tbv_loss", "to tangible book"),
                                                                 ("liq_loss", "to liquidation")) if tl.get(key) is not None]
                ctx = "expected loss; " + ", ".join(bits) if el is not None else "set it up on the Theoretical Loss tab"
                tip = "Your expected loss from the Theoretical Loss tab. Downside context, not a value, so no weight."
            if k not in vals:
                if self.v_table.columnSpan(i, 1) != 3:
                    self.v_table.setSpan(i, 1, 1, 3)
                self.v_table.setItem(i, 1, grid.item(ctx, right=False, color=theme.MUTED, tip=f"{text}: {ctx}\n{tip}"))
            self.v_table.verticalHeaderItem(i).setToolTip(tip + (f"\nChange it on the {METHOD_TAB[k].title()} tab."
                                                                 if k in METHOD_TAB else ""))
        theme.fit_columns(self.v_table)
        self.v_table.setColumnWidth(0, max(self.v_table.columnWidth(0), 128))
        self.v_table.setColumnWidth(1, 128)          # spinboxes; the spanned context text mustn't widen it
        h = self.v_table.horizontalHeader().height() + sum(self.v_table.rowHeight(i)
                                                           for i in range(self.v_table.rowCount())) + 6
        self.v_table.setFixedHeight(h + (self.v_table.horizontalScrollBar().sizeHint().height()))

        self.blended = r["value"]
        self.buy = V.buy_price(self.blended, self.state["mos"])
        if self.blended is None:
            self.b_value.setText("—")
            self.b_value.setStyleSheet(f"color: {theme.MUTED}; background: transparent; font-weight: 700;")
            self.b_up.setText("Give a weight to a method that has a value.")
            self.b_buy.setText("—")
        else:
            self.b_value.setText(_money(self.blended))
            self.b_value.setStyleSheet(f"color: {theme.TEXT}; background: transparent; font-weight: 700;")
            up = V.upside(self.blended, price)
            used = ", ".join(f"{dict(V.METHODS)[k].split(' (')[0]} {s * 100:.0f}%" for k, s in r["shares"].items())
            self.b_up.setText((f"{up * 100:+.0f}% vs price {_money(price)}.  " if up is not None else "") + f"Mix: {used}.")
            self.b_buy.setText(_money(self.buy))
        self.set_price_btn.setEnabled(self.blended is not None and bool(self.cik))
        self.set_buy_btn.setEnabled(self.buy is not None and bool(self.cik))
        t = (self.inp.get("bodies") or {}).get("targets") or {}
        self.b_targets.setText(f"Your targets now: price {_money(t.get('price_target')) if t.get('price_target') else 'not set'}"
                               f", buy {_money(t.get('buy_target')) if t.get('buy_target') else 'not set'}. "
                               "The buttons only change them when you click.")

    # ----- your conclusions -----
    def render_conclusions(self):
        b = self.inp.get("bodies") or {}
        esc = lambda s: html.escape(s or "")
        price = self._price()

        mo = b.get("moat")
        if mo and isinstance(mo.get("grades"), dict):
            try:
                s = M.score(mo)
            except Exception:  # noqa: BLE001
                s = None
            n = sum(1 for g in mo["grades"].values() if (g or {}).get("grade") is not None)
            det = []
            if mo.get("primary_source"):
                det.append(f"Primary source: {esc(mo['primary_source'])}")
            if mo.get("benefit"):
                det.append(f"Benefit: {esc(_short(mo['benefit'], 140))}")
            if mo.get("barrier"):
                det.append(f"Barrier: {esc(_short(mo['barrier'], 140))}")
            if mo.get("verdict"):
                det.append(f"Verdict: {esc(_short(mo['verdict']))}")
            if s and s["complete"]:
                head, color = f"{s['score']:.0f} / 100  ·  {s['band']}", theme.ACCENT if s["score"] >= 50 else theme.AMBER
            elif n:
                so_far = f" ({s['score']:.0f} so far)" if s else ""
                head, color = f"In progress: {n} of {len(M.KEYS)} graded{so_far}", theme.AMBER
            else:
                head, color = ("Not graded yet", theme.FAINT) if det else (None, None)
            self.c["moat"].show_result(head, "<br>".join(det), color)
        else:
            self.c["moat"].show_result(None)

        mg = b.get("management")
        r = (mg or {}).get("_result")
        if mg and not r:
            try:
                s = G.score(mg)
                r = {"score": s["score"], "band": s["band"], "graded": s["graded"], "of": s["of"],
                     "pillars": {p: v["score"] for p, v in s["pillars"].items()}, "red_flags": bool(s["warnings"])}
            except Exception:  # noqa: BLE001
                r = None
        if r and r.get("score") is not None:
            labels = {p: lab for p, lab, _w in G.PILLARS}
            pil = "  ·  ".join(f"{labels.get(p, p)} {v:.0f}" for p, v in (r.get("pillars") or {}).items() if v is not None)
            det = [pil] if pil else []
            if r.get("red_flags"):
                det.append(f"<span style='color:{theme.RED}'>⚑ Red flags on record: see Management</span>")
            if (mg or {}).get("verdict"):
                det.append(f"Verdict: {esc(_short(mg['verdict']))}")
            color = theme.ACCENT if r["score"] >= 70 else (theme.AMBER if r["score"] >= 50 else theme.RED)
            self.c["management"].show_result(
                f"{r['score']:.0f} / 100  ·  {r['band']}  ·  {r.get('graded', '?')} of {r.get('of', '?')} graded",
                "<br>".join(det), color)
        else:
            self.c["management"].show_result(None)

        j = b.get("journal") or {}
        if (j.get("thesis") or "").strip() or (j.get("variant") or "").strip():
            det = []
            if (j.get("variant") or "").strip():
                det.append(f"<b>Variant view:</b> {esc(_short(j['variant'], 320))}")
            meta = " · ".join(x for x in (j.get("status"), f"started {j['started']}" if j.get("started") else "") if x)
            self.c["journal"].show_result(_short(j.get("thesis"), 420) or "(no thesis text)",
                                          ((f"{esc(meta)}<br>" if meta else "") + "<br>".join(det)))
        else:
            self.c["journal"].show_result(None, esc(f"Status: {j['status']}") if j.get("status") else "")
        crit = [c for c in j.get("criteria") or [] if (c.get("text") or "").strip()]
        if crit:
            tripped = self.inp.get("kill")
            n = len(tripped) if tripped is not None else ((j.get("_result") or {}).get("tripped") or 0)
            det = "<br>".join(f"<span style='color:{theme.RED}'>⚑ {esc(_short(t, 160))}</span>" for t in tripped or [])
            self.c["kill"].show_result(f"{n} of {len(crit)} tripped" if n else f"None of {len(crit)} tripped",
                                       det, theme.RED if n else theme.ACCENT)
        else:
            self.c["kill"].show_result(None)

        fs = (b.get("factors") or {}).get("factors") or []
        idx = F.critical(fs) if fs else []
        if idx:
            lines = []
            for i in idx[:5]:
                f = fs[i]
                t = F.total(f)
                tag = " · ".join(x for x in (f"score {t}" if t is not None else "", "pinned" if f.get("pinned") else "") if x)
                lines.append(f"• {esc(_short(f.get('text'), 150))}" + (f" <span style='color:{theme.FAINT}'>({tag})</span>"
                                                                        if tag else ""))
            more = len(idx) - 5
            self.c["factors"].show_result(f"{len(idx)} critical of {len(fs)} listed",
                                          "<br>".join(lines) + (f"<br>… and {more} more" if more > 0 else ""))
        elif fs:
            self.c["factors"].show_result(f"{len(fs)} listed, none scored yet")
        else:
            self.c["factors"].show_result(None)

        w = b.get("where_to_care")
        if w:
            wr = w.get("_result") or {}
            bits = []
            if wr.get("value_per_share"):
                bits.append(f"EPS base {_money(wr['value_per_share'])}")
            if isinstance(w.get("materiality"), (int, float)):
                bits.append(f"materiality {w['materiality'] * 100:.1f}% of EPS")
            head = ", ".join(bits) or "Set up"
            det = []
            from ..analysis.where_to_care import gate_summary
            if w.get("gate"):
                det.append(esc(gate_summary(w["gate"])))
                if w["gate"].get("too_hard"):
                    head = "TOO HARD (your call). " + head
            if wr.get("pre_tax_threshold"):
                det.append(f"A line moves the needle at ${wr['pre_tax_threshold'] / 1e6:,.1f}M pre-tax")
            if (w.get("note") or "").strip():
                det.append(esc(_short(w["note"])))
            self.c["where_to_care"].show_result(head, "<br>".join(det))
        else:
            self.c["where_to_care"].show_result(None)

        t = b.get("targets") or {}
        if t.get("price_target") or t.get("buy_target"):
            bits = []
            for k, lab in (("buy_target", "Buy"), ("price_target", "Price target")):
                v = t.get(k)
                if v:
                    up = V.upside(v, price)
                    bits.append(f"{lab} {_money(v)}" + (f" ({up * 100:+.0f}% vs price)" if up is not None else ""))
            at_buy = bool(price and t.get("buy_target") and price <= t["buy_target"])
            self.c["targets"].show_result("  ·  ".join(bits), "At or below your buy target." if at_buy else "",
                                          theme.ACCENT if at_buy else None)
        else:
            self.c["targets"].show_result(None, "Set them at the top of the window, or from the valuation blend.")

        text = (self.inp.get("notes_text") or "").strip()
        if text:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            first = lines[0]
            rest = "<br>".join(esc(_short(ln, 200)) for ln in lines[1:4])
            more = len(lines) - 4
            self.c["notes"].show_result(_short(first, 200), rest + (f"<br>… {more} more lines" if more > 0 else ""))
        else:
            self.c["notes"].show_result(None)

    # ----- red-flag screens -----
    def set_data(self, statements, profile: dict | None):
        self.st, self.profile = statements, profile or {}
        self.render()

    def set_market(self, md):
        self.md = md
        self.render()
        if self.inp:
            self.render_blend()
            self.render_conclusions()

    def render(self):
        if self.st is None:
            return
        sic = self.profile.get("sic")
        caps = scores.market_caps(self.st, self.md)
        z = scores.altman(self.st, sic, caps)
        self._altman(z, sic)
        self._beneish(scores.beneish(self.st), sic)

    def _altman(self, rows, sic):
        kind = scores.model_for(sic)
        desc = self.profile.get("sicDescription") or "unknown industry"
        last = next((r for r in reversed(rows) if r["z"] is not None), rows[-1] if rows else None)
        if kind == scores.FINANCIAL or last is None:
            self.z_big.setText("n/a")
            self.z_big.setStyleSheet(f"color: {theme.MUTED}; background: transparent; font-weight: 700;")
        elif last["z"] is None:
            self.z_big.setText("—")
            self.z_big.setStyleSheet(f"color: {theme.MUTED}; background: transparent; font-weight: 700;")
        else:
            self.z_big.setText(f"{last['z']:.2f}  {ZONE_WORD[last['zone']]}  ·  {last['label']}")
            self.z_big.setStyleSheet(f"color: {ZONE_COLOR[last['zone']]}; background: transparent; font-weight: 700;")
        self.z_text.setText(scores.altman_text(None if kind == scores.FINANCIAL else last))
        if kind == scores.MANUFACTURER:
            spec = [("X1 working capital / assets  x1.2", "x1"), ("X2 retained earnings / assets  x1.4", "x2"),
                    ("X3 EBIT / assets  x3.3", "x3"), ("X4 market cap / liabilities  x0.6", "x4"),
                    ("X5 sales / assets  x1.0", "x5")]
            zones = "safe above 2.99, distress below 1.81"
        else:
            spec = [("X1 working capital / assets  x6.56", "x1"), ("X2 retained earnings / assets  x3.26", "x2"),
                    ("X3 EBIT / assets  x6.72", "x3"), ("X4 book equity / liabilities  x1.05", "x4")]
            zones = "safe above 2.6, distress below 1.1"
        rows = rows[-6:]
        labels = [s[0] for s in spec] + ["Z-score", "Zone"]
        grid.reset(self.z_table, labels, [r["label"] for r in rows])
        for j, r in enumerate(rows):
            for i, (_, k) in enumerate(spec):
                self.z_table.setItem(i, j, grid.item(grid.fmt(r.get(k), "n"), self.mono,
                                                     tip=scores.ALTMAN_DOC.get(k if k != "x4" or kind == scores.MANUFACTURER else "x4", "")))
            self.z_table.setItem(len(spec), j, grid.item(grid.fmt(r["z"], "n"), self.mono, bold=True,
                                                         color=ZONE_COLOR.get(r["zone"])))
            self.z_table.setItem(len(spec) + 1, j, grid.item(ZONE_WORD.get(r["zone"], ""), color=ZONE_COLOR.get(r["zone"])))
        theme.fit_columns(self.z_table)
        if kind == scores.FINANCIAL:
            self.z_note.setText(f"SIC {sic} ({desc}): financial company, so no Altman score.")
        else:
            which = "original Z (manufacturer)" if kind == scores.MANUFACTURER else "Z'' (non-manufacturer)"
            extra = (" X4 uses the market cap at each fiscal year end (current price for LTM); it fills in once "
                     "market data loads." if kind == scores.MANUFACTURER else "")
            self.z_note.setText(f"SIC {sic or '?'} ({desc}) → {which}; {zones}.{extra}")

    def _beneish(self, rows, sic):
        last = rows[-1] if rows else None
        if scores.model_for(sic) == scores.FINANCIAL or last is None or last["m"] is None:
            self.m_big.setText("n/a" if scores.model_for(sic) == scores.FINANCIAL else "—")
            self.m_big.setStyleSheet(f"color: {theme.MUTED}; background: transparent; font-weight: 700;")
        else:
            self.m_big.setText(f"{last['m']:.2f}  {ZONE_WORD[last['flag']]}  ·  {last['label']}")
            self.m_big.setStyleSheet(f"color: {ZONE_COLOR[last['flag']]}; background: transparent; font-weight: 700;")
        self.m_text.setText(scores.beneish_text(last, sic))
        rows = rows[-YEARS:]
        keys = list(scores.BENEISH_DOC)
        labels = [f"{k}  {scores.BENEISH_DOC[k][0].lower()}" for k in keys] + ["M-score", "Read"]
        grid.reset(self.m_table, labels, [r["label"] for r in rows])
        for j, r in enumerate(rows):
            for i, k in enumerate(keys):
                v = r["components"][k]
                text = grid.fmt(v, "n") if v is not None else "n/a"
                self.m_table.setItem(i, j, grid.item(text, self.mono, color=None if v is not None else theme.FAINT,
                                                     tip=scores.BENEISH_DOC[k][1]))
            self.m_table.setItem(len(keys), j, grid.item(grid.fmt(r["m"], "n"), self.mono, bold=True,
                                                         color=ZONE_COLOR.get(r["flag"])))
            self.m_table.setItem(len(keys) + 1, j, grid.item(ZONE_WORD.get(r["flag"], ""), color=ZONE_COLOR.get(r["flag"])))
        for i, k in enumerate(keys):
            self.m_table.verticalHeaderItem(i).setToolTip(scores.BENEISH_DOC[k][1])
        theme.fit_columns(self.m_table)
