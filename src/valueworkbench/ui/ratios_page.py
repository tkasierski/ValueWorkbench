"""RATIOS tab: common-size statements with growth and CAGRs, and your workbook's ratio set."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout

from ..analysis import ratios, scores
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

RATIO_NOTE = ("Valuation ratios use the as-traded price at each fiscal year end (current price for LTM). "
              "Turnover and day counts use average balances. ROIC = NOPAT / beginning invested capital; "
              "cost of equity and WACC come from your Model tab. Fixed from the workbook: tax burden = NI / EBT, "
              "interest burden = EBT / EBIT, residual income margin = (NI - ke x beginning equity) / revenue, "
              "ROIC on NOPAT. Asset life = gross PP&E / D&A. Blue columns = simple 3, 5 and 10 fiscal-year averages.")


class RatiosPage(PanelPage):
    page_key = "ratios"

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.st = self.md = None
        self.ke = self.wacc = None

        sc, sl = card()
        bar = QHBoxLayout()
        self.stmt_box = QComboBox()
        self.stmt_box.addItems(list(ratios.STATEMENT_ROOTS))
        self.view_box = QComboBox()
        self.view_box.addItems(ratios.VIEWS)
        self.view_box.setCurrentText("Common size")
        for b in (self.stmt_box, self.view_box):
            b.currentIndexChanged.connect(self.render_statements)
            bar.addWidget(b)
        bar.addStretch()
        sl.addLayout(bar)
        self.s_table = grid.table(stick_right=True)
        sl.addWidget(self.s_table, 1)
        self.s_note = grid.note("")
        sl.addWidget(self.s_note)
        p_s = self.add_panel("statements", "COMMON SIZE & GROWTH", sc, Qt.LeftDockWidgetArea)

        rc, rl = card()
        self.r_table = grid.table(stick_right=True)
        rl.addWidget(self.r_table, 1)
        rl.addWidget(grid.note(RATIO_NOTE))
        p_r = self.add_panel("ratios", "RATIOS", rc, right_of=p_s)
        self.resizeDocks([p_s, p_r], [800, 800], Qt.Horizontal)
        self.finish_layout()

    def set_data(self, statements, model_result=None):
        self.st = statements
        cap = model_result.capital if model_result else {}
        self.ke, self.wacc = cap.get("ke"), cap.get("wacc")
        self.render_statements()
        self.render_ratios()

    def set_market(self, md):
        self.md = md
        self.render_ratios()

    def render_statements(self, *_):
        if self.st is None:
            return
        view = self.view_box.currentText()
        v = ratios.statement_view(self.st, self.stmt_box.currentText(), view)
        cols = v["columns"] + ["3Y CAGR", "5Y CAGR", "10Y CAGR"]
        rows = v["rows"]
        grid.reset(self.s_table, ["    " * r["depth"] + r["label"] for r in rows], cols)
        kind = "$" if view == "$mm" else "%"
        n = len(v["columns"])
        for i, r in enumerate(rows):
            k = "n" if view == "$mm" and r["unit"] != "USD" else kind
            for j, val in enumerate(r["values"]):
                text = grid.fmt(val, k) if not (k == "n" and r["unit"] == "shares") else grid.fmt(val, "$")
                color = None
                if view == "YoY growth" and val is not None:
                    color = theme.ACCENT if val > 0 else theme.RED
                self.s_table.setItem(i, j, grid.item(text, self.mono, color=color))
            for j, key in enumerate(("cagr3", "cagr5", "cagr10")):
                self.s_table.setItem(i, n + j, grid.item(grid.fmt(r[key], "%"), self.mono, color=theme.BLUE))
            if r["depth"] == 0:
                self.s_table.verticalHeaderItem(i).setForeground(theme_color(theme.TEXT))
            else:
                self.s_table.verticalHeaderItem(i).setForeground(theme_color(theme.MUTED))
        theme.fit_columns(self.s_table)
        base = f" Each line as % of {v['base'].lower()}." if v["base"] else ""
        self.s_note.setText(f"$mm unless noted.{base} YoY for LTM compares year-to-date with the same period last "
                            f"year (duration lines) or the balance a year earlier. Blue = CAGR on fiscal-year dollars "
                            f"(blank from a negative or zero base).")

    def render_ratios(self):
        if self.st is None:
            return
        caps = scores.market_caps(self.st, self.md)
        data = ratios.compute(self.st, caps, self.ke, self.wacc)
        labels = list(data)
        rows, specs, group = [], [], None
        for g, label, key, kind in ratios.RATIOS:
            if g != group:
                rows.append(g.upper())
                specs.append(None)
                group = g
            rows.append("  " + label)
            specs.append((key, kind))
        avg_cols = [f"{n}Y avg" for n in ratios.AVG_WINDOWS]
        grid.reset(self.r_table, rows, labels + avg_cols)
        for i, spec in enumerate(specs):
            if spec is None:
                self.r_table.verticalHeaderItem(i).setForeground(theme_color(theme.AMBER))
                continue
            key, kind = spec
            for j, lab in enumerate(labels):
                val = data[lab].get(key)
                color = None
                if key == "roic_wacc" and val is not None:
                    color = theme.ACCENT if val > 0 else theme.RED
                self.r_table.setItem(i, j, grid.item(grid.fmt(val, kind), self.mono, color=color))
            for k, (n, v) in enumerate(ratios.averages(data, key).items()):
                self.r_table.setItem(i, len(labels) + k, grid.item(grid.fmt(v, kind), self.mono, color=theme.BLUE,
                                                                   tip=f"Average of the last {n} fiscal years "
                                                                       f"(LTM excluded); blank if any year is missing"))
        theme.fit_columns(self.r_table)


def theme_color(c):
    from PySide6.QtGui import QBrush, QColor
    return QBrush(QColor(c))
