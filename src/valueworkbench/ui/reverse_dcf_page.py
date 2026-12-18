"""REVERSE DCF tab: solve the price for one assumption, the rest anchored on consensus and your Model."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit

from .. import market as M
from ..analysis import reverse_dcf as R
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

# field -> (label, kind) ; kind "%" typed as percent, "y" years, "x" multiple
FIELDS = [("H", "Advantage period (years)", "y"), ("g2", "Stage 2 revenue growth (%)", "%"),
          ("m2", "Stage 2 NOPAT margin (%)", "%"), ("g_term", "Terminal growth (%)", "%"),
          ("roic_term", "Terminal ROIC (%)", "%"), ("sc", "Sales-to-capital (x)", "x")]


def _parse(text: str, kind: str):
    t = text.strip().replace(",", "").rstrip("%x")
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v / 100 if kind == "%" else v


def _show(v, kind):
    if v is None:
        return ""
    return f"{v * 100:.1f}" if kind == "%" else (f"{v:.1f}" if kind == "y" else f"{v:.2f}")


class ReverseDcfPage(PanelPage):
    page_key = "reverse_dcf"
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.inputs = R.RdcfInputs()
        self.model_result = None
        self.md = None
        self.a = None
        self.sol = None
        self._loading = False

        ic, il = card()
        form = QFormLayout()
        self.target = QComboBox()
        for k, v in R.TARGETS.items():
            self.target.addItem(v, k)
        form.addRow("Solve for", self.target)
        self.edits = {}
        for key, label, kind in FIELDS:
            e = QLineEdit()
            e.setFont(self.mono)
            e.editingFinished.connect(self._edited)
            form.addRow(label, e)
            self.edits[key] = e
        self.target.currentIndexChanged.connect(self._edited)
        il.addLayout(form)
        self.anchor = QLabel("")
        self.anchor.setFont(theme.mono_font(9))
        self.anchor.setWordWrap(True)
        self.anchor.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        il.addWidget(self.anchor)
        il.addWidget(grid.note(
            "Blank = default (grey). Yrs 1-2 are consensus; stage 2 holds growth and margin for the advantage "
            "period; stage 3 fades growth to terminal over 5 years. Terminal ROIC = WACC means growth after the "
            "advantage period creates no value. WACC, debt, cash and sales-to-capital come from your Model tab."))
        il.addStretch()
        ic.setMinimumWidth(380)
        ic.setMaximumWidth(420)
        p_in = self.add_panel("inputs", "INPUTS", ic, Qt.LeftDockWidgetArea)

        ac, al = card()
        self.answer = QLabel("")
        self.answer.setWordWrap(True)
        self.answer.setStyleSheet(f"color: {theme.TEXT}; font-size: 16px; font-weight: 600; background: transparent;")
        al.addWidget(self.answer)
        self.status = grid.note("", theme.AMBER)
        al.addWidget(self.status)
        self.compare = grid.table()
        al.addWidget(self.compare, 1)
        al.addWidget(grid.note("History: revenue CAGRs and NOPAT margins from the filings. Model: your Model tab "
                               "(yrs 2-5 growth, target EBIT margin pre-tax, terminal inputs, value per share)."))
        p_a = self.add_panel("answer", "WHAT THE PRICE IMPLIES", ac, right_of=p_in)

        gc, gl = card()
        self.grid_t = grid.table()
        gl.addWidget(self.grid_t, 1)
        gl.addWidget(grid.note("Value per share: advantage period (rows) x stage 2 growth (columns), everything else "
                               "as set. Green is at or above today's price."))
        p_g = self.add_panel("grid", "SENSITIVITY", gc, below=p_a)

        pc, pl = card()
        self.proj = grid.table(stick_right=False)
        pl.addWidget(self.proj, 1)
        p_p = self.add_panel("projection", "IMPLIED PATH ($mm)", pc, right_of=p_a)
        self.resizeDocks([p_in, p_a, p_p], [400, 760, 480], Qt.Horizontal)
        self.resizeDocks([p_a, p_g], [430, 330], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_body(self, body):
        self.inputs = R.RdcfInputs.from_body(body)
        self.recompute(save=False)

    def set_model(self, model_result, md):
        self.model_result, self.md = model_result, md
        self.recompute(save=False)

    def body(self) -> dict:
        b = self.inputs.body()
        if self.sol and self.sol.get("value") is not None:
            b["_result"] = {"target": self.inputs.target, "value": self.sol["value"]}
        return b

    def _edited(self, *_):
        if self._loading:
            return
        d = {"target": self.target.currentData()}
        for key, _l, kind in FIELDS:
            d[key] = _parse(self.edits[key].text(), kind)
        if d["H"] is None:
            d["H"] = 10.0
        if d["g_term"] is None:
            d["g_term"] = 0.03
        self.inputs = R.RdcfInputs.from_body(d)
        self.recompute(save=True)

    def recompute(self, save=True):
        self.a = self.sol = None
        if self.model_result is not None:
            w = M.ntm_weight(self.md.current_fy_end) if self.md else None
            self.a = R.anchors(self.model_result, self.md, w)
            self.sol = R.solve(self.a, self.inputs)
        self._fill()
        self.render()
        if save:
            self.changed.emit(self.body())

    def _fill(self):
        self._loading = True
        self.target.setCurrentIndex(max(0, self.target.findData(self.inputs.target)))
        p = self.sol["params"] if self.sol else {}
        for key, _l, kind in FIELDS:
            e = self.edits[key]
            mine = getattr(self.inputs, key)
            defaults_shown = key in ("g2", "m2", "roic_term", "sc")
            if key == self.inputs.target:
                e.setText("")
                e.setPlaceholderText("solved")
                e.setEnabled(False)
                continue
            e.setEnabled(True)
            e.setText("" if (defaults_shown and mine is None) else _show(mine, kind))
            e.setPlaceholderText(_show(p.get(key), kind) if p else "")
        self._loading = False

    def render(self):
        a, s = self.a, self.sol
        if a is None:
            self.answer.setText("Load a company and its Model first.")
            return
        cons = (f"Yr 1 (NTM) revenue ${a['rev1'] / 1e6:,.0f}M ({a['g1']:+.1%}), EPS {a['eps1']:.2f}; "
                f"yr 2 ${a['rev2'] / 1e6:,.0f}M ({a['g2_cons']:+.1%}), EPS {a['eps2']:.2f}"
                + (f"; {a['analysts']} analysts" if a.get("analysts") else "")) if a["source"] == "consensus" else \
            "Yrs 1-2 from your Model (no consensus)."
        self.anchor.setText(f"{cons}\nWACC {a['wacc']:.2%}  ·  price ${a['price'] or 0:,.2f}  ·  "
                            f"EV ${(a['ev_target'] or 0) / 1e6:,.0f}M\n" + "\n".join(a["notes"]))
        if not s or s["value"] is None:
            self.answer.setText(s["status"] if s else "")
            self.status.setText("")
            grid.reset(self.compare, [], [])
            grid.reset(self.proj, [], [])
            grid.reset(self.grid_t, [], [])
            return
        p = s["params"]
        sentence = {
            "H": f"At ${a['price']:,.2f} the market implies about {s['value']:.1f} years of {p['g2']:.1%} revenue "
                 f"growth at a {p['m2']:.1%} NOPAT margin before growth stops creating value.",
            "g2": f"At ${a['price']:,.2f} the market implies {s['value']:.1%} revenue growth for {p['H']:.0f} years "
                  f"after consensus, at a {p['m2']:.1%} NOPAT margin.",
            "m2": f"At ${a['price']:,.2f} the market implies a {s['value']:.1%} NOPAT margin, with {p['g2']:.1%} "
                  f"growth for {p['H']:.0f} years after consensus.",
            "g_term": f"At ${a['price']:,.2f} the market implies {s['value']:.1%} growth forever after the "
                      f"advantage period, earning a {p['roic_term']:.0%} ROIC on new capital.",
        }[self.inputs.target]
        self.answer.setText(sentence)
        self.status.setText("" if s["status"] == "ok" else s["status"])

        hc = R.history_context(self.model_result)
        pr = s["projection"]
        cagr = " · ".join(f"{n}y {_pct(hc[f'rev_cagr_{n}'])}" for n in (3, 5, 10) if hc.get(f"rev_cagr_{n}") is not None)
        rows = [("Revenue growth, stage 2", p["g2"], "%", cagr, _pct(a.get("model_g25"))),
                ("NOPAT margin, stage 2", p["m2"], "%", f"5y avg {_pct(hc.get('nopat_margin_5y'))} · max "
                 f"{_pct(hc.get('nopat_margin_max'))}", _pct(a.get("model_margin"))),
                ("Advantage period", p["H"], "y", "", ""),
                ("Terminal growth", p["g_term"], "%", "", _pct(a.get("model_g_term"))),
                ("Terminal ROIC", p["roic_term"], "%", "", _pct(a.get("model_roic_term"))),
                ("Terminal value share of EV", pr["tv_pct"], "%", "", ""),
                ("Value per share", pr["vps"], "$", f"price {a['price']:,.2f}",
                 f"{a['model_vps']:,.2f}" if a.get("model_vps") else "")]
        grid.reset(self.compare, [r[0] for r in rows], ["Implied", "History", "Model"])
        for i, (lab, v, kind, hist, mine) in enumerate(rows):
            solved = (lab.startswith("Advantage") and self.inputs.target == "H") or \
                     (lab.startswith("Revenue growth") and self.inputs.target == "g2") or \
                     (lab.startswith("NOPAT") and self.inputs.target == "m2") or \
                     (lab.startswith("Terminal growth") and self.inputs.target == "g_term")
            txt = f"{v:.1f} yrs" if kind == "y" else (f"${v:,.2f}" if kind == "$" else _pct(v))
            self.compare.setItem(i, 0, grid.item(txt, self.mono, color=theme.ACCENT if solved else None, bold=solved))
            self.compare.setItem(i, 1, grid.item(hist, self.mono, color=theme.MUTED, right=False))
            self.compare.setItem(i, 2, grid.item(mine, self.mono, color=theme.BLUE, right=False))
        theme.fit_columns(self.compare)

        cols = [f"Yr {r['t']}" for r in pr["rows"]]
        lines = [("Stage", "s"), ("Revenue", "$"), ("Growth", "%"), ("NOPAT", "$"), ("NOPAT margin", "%"),
                 ("Reinvestment", "$"), ("FCFF", "$"), ("PV of FCFF", "$")]
        keys = {"Stage": "stage", "Revenue": "revenue", "Growth": "growth", "NOPAT": "nopat",
                "NOPAT margin": "margin", "Reinvestment": "reinvest", "FCFF": "fcff", "PV of FCFF": "pv"}
        grid.reset(self.proj, [l for l, _k in lines] + ["", "PV explicit", "Terminal value", "PV terminal",
                                                         "Enterprise value", "Equity value"], cols)
        for i, (lab, kind) in enumerate(lines):
            for j, r in enumerate(pr["rows"]):
                v = r[keys[lab]]
                txt = v.split()[0] if kind == "s" else grid.fmt(v, kind)
                col = theme.AMBER if kind == "s" else None
                self.proj.setItem(i, j, grid.item(txt, self.mono, color=col))
        base = len(lines) + 1
        for k, v in enumerate([pr["pv_explicit"], pr["tv"], pr["pv_tv"], pr["ev"], pr["equity"]]):
            self.proj.setItem(base + k, 0, grid.item(grid.fmt(v, "$"), self.mono, bold=k >= 3))
        theme.fit_columns(self.proj)

        g = R.grid(a, self.inputs)
        grid.reset(self.grid_t, [f"{h} yrs" for h in g["hs"]], [_pct(x) for x in g["gs"]])
        for i, row in enumerate(g["vps"]):
            for j, v in enumerate(row):
                ok = v is not None and a["price"] and v >= a["price"]
                self.grid_t.setItem(i, j, grid.item(f"{v:,.2f}" if v is not None else "", self.mono,
                                                    color=theme.ACCENT if ok else theme.MUTED))
        theme.fit_columns(self.grid_t)


def _pct(v):
    return "" if v is None else f"{v:.1%}"
