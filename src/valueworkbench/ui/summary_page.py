"""SUMMARY tab: red-flag screens (Altman Z, Beneish M) with plain-English readouts.

Screens, not verdicts. They point at where to read the 10-K more carefully.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from ..analysis import scores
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


class SummaryPage(PanelPage):
    page_key = "summary"

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.st = self.profile = self.md = None

        zc, zl = card()
        self.z_big = _big()
        self.z_text = grid.note("", theme.TEXT)
        self.z_table = grid.table(stick_right=True)
        zl.addWidget(self.z_big)
        zl.addWidget(self.z_text)
        zl.addWidget(self.z_table, 1)
        self.z_note = grid.note("")
        zl.addWidget(self.z_note)
        p_z = self.add_panel("altman", "ALTMAN Z-SCORE  ·  BALANCE-SHEET DISTRESS", zc, Qt.LeftDockWidgetArea)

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
        self.add_panel("beneish", "BENEISH M-SCORE  ·  EARNINGS MANIPULATION", mc, right_of=p_z)
        self.finish_layout()

    def set_data(self, statements, profile: dict | None):
        self.st, self.profile = statements, profile or {}
        self.render()

    def set_market(self, md):
        self.md = md
        self.render()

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
