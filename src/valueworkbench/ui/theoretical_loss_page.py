"""THEORETICAL LOSS tab: tangible book floor, haircut liquidation, market-history loss, position $ at risk."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QTableWidgetItem

from ..analysis import theoretical_loss as T
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

# how each input is typed and shown: $mm, mm shares, $ per share, %
KIND = {"assets": "$mm", "liabilities": "$mm", "off_bs": "$mm", "preferred": "$mm", "gw_intang": "$mm",
        "shares": "mm", "price": "$", "drawdown": "%", "var": "%", "cvar": "%",
        **{k: "$mm" for k, _l in T.CA_LINES}, **{f"hc_{k}": "%" for k, _l in T.CA_LINES}}


def show(v, kind):
    if v is None:
        return ""
    if kind in ("$mm", "mm"):
        return f"{v / 1e6:,.1f}"
    if kind == "%":
        return f"{v * 100:.1f}%"
    return f"{v:,.2f}"


def parse(text, kind):
    t = text.strip().replace(",", "").replace("$", "").replace("%", "")
    if not t:
        return None
    v = float(t)
    return v * 1e6 if kind in ("$mm", "mm") else (v / 100 if kind == "%" else v)


class TheoreticalLossPage(PanelPage):
    page_key = "theoretical_loss_v2"   # v2: panels re-arranged so they all resize
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.inputs = T.TLInputs()
        self.sugg: dict = {}
        self.st = None
        self.price = None
        self.daily = None
        self.res: dict = {}
        self._loading = False
        self._rowkeys: dict = {}

        sc, sl = card()
        # four headline figures; they re-flow to two rows when the panel is narrow
        self.big_cells = []
        for _ in range(4):
            lab = QLabel("")
            lab.setTextFormat(Qt.RichText)
            lab.setWordWrap(True)
            lab.setStyleSheet("background: transparent;")
            self.big_cells.append(lab)
        self.big_grid = QGridLayout()
        self.big_grid.setHorizontalSpacing(28)
        self._big_cols = 0
        sl.addLayout(self.big_grid)
        self._flow_big(4)
        pr = QHBoxLayout()
        lab = QLabel("Position size $")
        lab.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        pr.addWidget(lab)
        self.pos = QDoubleSpinBox()
        self.pos.setRange(0, 1e10)
        self.pos.setDecimals(0)
        self.pos.setGroupSeparatorShown(True)
        self.pos.setMinimumWidth(150)
        self.pos.setPrefix("$ ")
        self.pos.setSingleStep(1000)
        self.pos.valueChanged.connect(self._pos_changed)   # updates as you type, not only on Enter
        pr.addWidget(self.pos)
        self.pos_note = QLabel("")
        self.pos_note.setStyleSheet(f"color: {theme.TEXT}; background: transparent;")
        pr.addWidget(self.pos_note, 1)
        sl.addLayout(pr)
        self.notes = grid.note("", theme.AMBER)
        sl.addWidget(self.notes)
        sl.addStretch()
        # every panel lives in one dock area so all the splitters between them can be dragged
        p_s = self.add_panel("summary", "HOW MUCH COULD I LOSE?", sc, Qt.LeftDockWidgetArea)

        self.tables = {}
        docks = []
        for key, title, note in (
                ("tbv", "1 · TANGIBLE BOOK FLOOR", "Your column wins. $ in millions, shares in millions. "
                 "Off-balance-sheet: guarantees, purchase obligations, unfunded pensions not on the balance sheet."),
                ("liq", "2 · HAIRCUT LIQUIDATION", "Haircuts are yours to change (fire-sale discount). Claims are "
                 "all liabilities, off-balance-sheet and preferred, at full value."),
                ("mkt", "3 · MARKET HISTORY  ·  1-YEAR HORIZON", "Monthly total returns, 10 years. VaR / CVaR are "
                 "on rolling 12-month returns. Expected loss = average of the three.")):
            c, lay = card()
            t = grid.table(editable=True)
            t.itemChanged.connect(lambda it, k=key: self._edited(k, it))
            lay.addWidget(t, 1)
            lay.addWidget(grid.note(note))
            self.tables[key] = t
            if not docks:
                docks.append(self.add_panel(key, title, c, below=p_s))
            elif key == "liq":
                docks.append(self.add_panel(key, title, c, right_of=docks[0]))
            else:
                docks.append(self.add_panel(key, title, c, below=docks[0]))
        self.resizeDocks([p_s, docks[0], docks[2]], [210, 380, 250], Qt.Vertical)
        self.finish_layout()

    def _flow_big(self, cols: int):
        if cols == self._big_cols:
            return
        self._big_cols = cols
        for lab in self.big_cells:
            self.big_grid.removeWidget(lab)
        for i, lab in enumerate(self.big_cells):
            self.big_grid.addWidget(lab, i // cols, i % cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._flow_big(4 if self.width() > 900 else 2)

    # ----- data -----
    def set_data(self, st, body):
        self.st = st
        self.inputs = T.TLInputs.from_body(body)
        self._loading = True
        self.pos.setValue(self.inputs.position or 0)
        self._loading = False
        self.recompute(save=False)

    def set_market(self, price, daily):
        self.price, self.daily = price, daily
        self.recompute(save=False)

    def body(self) -> dict:
        b = self.inputs.body()
        r = self.res
        b["_result"] = {"tbv_loss": r.get("tbv_loss"), "liq_loss": r.get("liq_loss"),
                        "expected_loss_pct": r.get("expected_loss_pct")}
        return b

    def recompute(self, save=True):
        if self.st is None:
            return
        self.sugg = T.suggestions(self.st, self.price, self.daily)
        self.res = T.compute(self.sugg, self.inputs)
        self.render()
        if save:
            self.changed.emit(self.body())

    def _pos_changed(self):
        if not self._loading:
            self.inputs.position = self.pos.value() or None
            self.recompute()

    def _edited(self, table, it: QTableWidgetItem):
        if self._loading:
            return
        key = self._rowkeys.get((table, it.row(), it.column()))
        if key is None:
            return
        try:
            v = parse(it.text(), KIND[key])
        except ValueError:
            v = None
        if v is None:
            self.inputs.overrides.pop(key, None)
        else:
            self.inputs.overrides[key] = v
        self.recompute()

    # ----- view -----
    def _yours(self, table, r, c, key):
        ov = self.inputs.overrides.get(key)
        it = QTableWidgetItem(show(ov, KIND[key]) if ov is not None else "")
        it.setFont(self.mono)
        it.setForeground(QBrush(QColor(theme.BLUE)))
        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._rowkeys[(table, r, c)] = key
        return it

    def _ro(self, text, color=None, bold=False):
        it = grid.item(text, self.mono, color=color, bold=bold)
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
        return it

    def render(self):
        self._loading = True
        self._rowkeys = {}
        r, s = self.res, self.sugg
        a = r.get("active", {})
        lossc = lambda v: theme.RED if v is not None and v < 0 else theme.ACCENT

        # 1 tangible book
        t = self.tables["tbv"]
        rows = T.BS_LINES
        extra = [("Tangible book value ($mm)", show(r.get("tbv"), "$mm")),
                 ("Tangible book per share", show(r.get("tbvps"), "$")),
                 ("Maximum loss", show(r.get("tbv_loss"), "%"))]
        grid.reset(t, [l for _k, l in rows] + [e[0] for e in extra], ["Suggested", "Yours", "Used"])
        for i, (k, _l) in enumerate(rows):
            t.setItem(i, 0, self._ro(show(s.get(k), KIND[k]), theme.MUTED))
            t.setItem(i, 1, self._yours("tbv", i, 1, k))
            t.setItem(i, 2, self._ro(show(a.get(k), KIND[k])))
        for j, (_l, v) in enumerate(extra):
            i = len(rows) + j
            for c in (0, 1):
                t.setItem(i, c, self._ro(""))
            t.setItem(i, 2, self._ro(v, lossc(r.get("tbv_loss")) if j == 2 else None, bold=True))
        theme.fit_columns(t)

        # 2 liquidation
        t = self.tables["liq"]
        ca = r.get("ca_rows", [])
        tail = [("Recoverable value", r.get("recoverable"), "$mm"), ("Less: total claims", r.get("claims"), "$mm"),
                ("Residual value", r.get("residual"), "$mm"), ("Residual per share", r.get("residual_ps"), "$"),
                ("Loss", r.get("liq_loss"), "%")]
        grid.reset(t, [x["label"] for x in ca] + [x[0] for x in tail],
                   ["Value", "Yours", "Haircut", "Yours ", "Fire sale"])
        for i, x in enumerate(ca):
            k = x["key"]
            t.setItem(i, 0, self._ro(show(s.get(k), "$mm"), theme.MUTED))
            t.setItem(i, 1, self._yours("liq", i, 1, k))
            t.setItem(i, 2, self._ro(show(T.HAIRCUTS[k], "%"), theme.MUTED))
            t.setItem(i, 3, self._yours("liq", i, 3, f"hc_{k}"))
            t.setItem(i, 4, self._ro(show(x["fire"], "$mm")))
        for j, (_l, v, kind) in enumerate(tail):
            i = len(ca) + j
            for c in range(4):
                t.setItem(i, c, self._ro(""))
            t.setItem(i, 4, self._ro(show(v, kind), lossc(v) if j == 4 else None, bold=j >= 2))
        theme.fit_columns(t)

        # 3 market
        t = self.tables["mkt"]
        mps = r.get("market_per_share", {})
        grid.reset(t, [l for _k, l in T.MKT_LINES] + ["Expected loss"], ["Suggested", "Yours", "Used", "Per share"])
        for i, (k, _l) in enumerate(T.MKT_LINES):
            t.setItem(i, 0, self._ro(show(s.get(k), "%"), theme.MUTED))
            t.setItem(i, 1, self._yours("mkt", i, 1, k))
            t.setItem(i, 2, self._ro(show(a.get(k), "%")))
            t.setItem(i, 3, self._ro(show(mps.get(k), "$")))
        n = len(T.MKT_LINES)
        for c in (0, 1):
            t.setItem(n, c, self._ro(""))
        t.setItem(n, 2, self._ro(show(r.get("expected_loss_pct"), "%"), lossc(r.get("expected_loss_pct")), True))
        t.setItem(n, 3, self._ro(show(r.get("expected_loss_ps"), "$"), None, True))
        theme.fit_columns(t)

        pos = self.inputs.position

        def big(label, v):
            col = lossc(v)
            txt = "n/a" if v is None else f"{v:+.1%}"
            usd = "" if v is None or not pos else (f"<div style='color:{col}'>{'-' if v < 0 else ''}"
                                                   f"${abs(v * pos):,.0f} on ${pos:,.0f}</div>")
            return (f"<div style='color:{theme.MUTED}'>{label}</div>"
                    f"<div style='color:{col}; font-size:26px; font-weight:700'>{txt}</div>{usd}")
        price = a.get("price")
        cells = [big("Tangible book floor", r.get("tbv_loss")), big("Haircut liquidation", r.get("liq_loss")),
                 big("Market history, 1 year (expected)", r.get("expected_loss_pct")),
                 f"<div style='color:{theme.MUTED}'>Price</div><div style='font-size:26px'>"
                 f"{'' if not price else f'${price:,.2f}'}</div>"]
        for lab, html in zip(self.big_cells, cells):
            lab.setText(html)
        if r.get("expected_loss_usd") is not None:
            usd = r["expected_loss_usd"]
            self.pos_note.setText(f"   {r['shares_bought']:,.0f} shares; expected loss {'-' if usd < 0 else ''}${abs(usd):,.0f} "
                                  f"({r['expected_loss_pos']:+.1%} of the position)")
        elif pos and not price:
            self.pos_note.setText("   Needs the share price (loads with market data) to turn this into shares.")
        else:
            self.pos_note.setText("   Enter a position size to see the dollars at risk in each case.")
        per = s.get("_period")
        self.notes.setText(" ".join(r.get("notes", [])) + (f"  Balance sheet as of {per}." if per else ""))
        self._loading = False
