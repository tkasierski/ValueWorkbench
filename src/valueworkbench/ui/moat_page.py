"""MOAT tab: your scorecard (graded by you, qualitative first) and the returns evidence.

Order is the anti-halo design from the spec: Mechanism, Threats, Trajectory first, with the
returns panel hidden; Proof opens last. Score, band and gate warnings show once all ten
criteria are graded. Gates are warnings only; the score is never changed.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QScrollArea, QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from ..analysis import moat as M
from ..analysis import returns
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage
from .versions import VersionsPanel

ROWS = [
    ("Net margin (NI / revenue)", "net_margin", "%"),
    ("Asset turnover (rev / avg assets)", "asset_turnover", "x"),
    ("Equity multiplier (avg assets / avg equity)", "equity_multiplier", "x"),
    ("ROE = margin x turnover x multiplier", "roe", "%"),
    ("ROE on beginning equity", "roe_begin", "%"),
    ("Cost of equity (Model)", "ke", "%"),
    ("ROE - cost of equity", "roe_spread", "s"),
    ("Residual income ($mm)", "ri", "$"),
    ("ROIC (NOPAT / beginning IC)", "roic", "%"),
    ("WACC (Model)", "wacc", "%"),
    ("ROIC - WACC", "roic_spread", "s"),
    ("ROIC on owner earnings (Buffett Style)", "oe_roic", "%"),
]
STEP_PILLARS = ["Mechanism", "Threats", "Trajectory", "Proof"]


class CriterionBox(QWidget):
    edited = Signal()

    def __init__(self, crit):
        super().__init__()
        key, _pillar, weight, name, question, anchors = crit
        self.key = key
        self.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 10)
        lay.setSpacing(4)
        t = QLabel(f"{key}  {name}  ·  {weight} pts")
        t.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; background: transparent;")
        lay.addWidget(t)
        lay.addWidget(grid.note(question, theme.TEXT))
        lay.addWidget(grid.note(f"0: {anchors[0]}   3: {anchors[1]}   5: {anchors[2]}", theme.FAINT))
        row = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.buttons = []
        for g, meaning in M.GRADE_SCALE:
            b = QPushButton(str(g))
            b.setCheckable(True)
            b.setFixedWidth(40)
            b.setToolTip(meaning)
            b.setStyleSheet(f"QPushButton:checked {{ background: {theme.ACCENT_DIM}; border: 1px solid {theme.ACCENT}; "
                            f"color: {theme.ACCENT}; }}")
            self.group.addButton(b, g)
            self.buttons.append(b)
            row.addWidget(b)
        self.group.idClicked.connect(self._clicked)
        row.addSpacing(12)
        self.conf = QComboBox()
        self.conf.addItems(M.CONF)
        self.conf.setToolTip("Low confidence (narrative, no primary evidence) caps this grade at 3 in the score.")
        self.conf.currentIndexChanged.connect(lambda *_: self.edited.emit())
        row.addWidget(QLabel("Confidence"))
        row.addWidget(self.conf)
        row.addStretch()
        lay.addLayout(row)
        self.evidence = QLineEdit()
        self.evidence.setPlaceholderText("Evidence for (one line)")
        self.against = QLineEdit()
        self.against.setPlaceholderText("Evidence against")
        for w in (self.evidence, self.against):
            w.editingFinished.connect(self.edited.emit)
            lay.addWidget(w)
        self.grade = None

    def _clicked(self, g):
        self.grade = None if self.grade == g else g
        for b in self.buttons:
            b.setChecked(self.group.id(b) == self.grade)
        self.edited.emit()

    def set(self, d: dict):
        self.blockSignals(True)
        self.grade = d.get("grade")
        for b in self.buttons:
            b.setChecked(self.group.id(b) == self.grade)
        self.conf.setCurrentText(d.get("conf") or "Medium")
        self.evidence.setText(d.get("evidence", ""))
        self.against.setText(d.get("against", ""))
        self.blockSignals(False)

    def get(self) -> dict:
        return {"grade": self.grade, "conf": self.conf.currentText(), "evidence": self.evidence.text().strip(),
                "against": self.against.text().strip()}


class MoatPage(PanelPage):
    page_key = "moat"
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.card = M.blank()
        self._loading = False
        self.boxes: dict[str, CriterionBox] = {}
        self.others: list[float] = []

        # ----- scorecard steps -----
        sc, sl = card()
        self.steps = QTabWidget()
        self.steps.setDocumentMode(True)
        for i, pillar in enumerate(STEP_PILLARS):
            page = QWidget()
            page.setStyleSheet("background: transparent;")
            pl = QVBoxLayout(page)
            pl.setContentsMargins(4, 4, 8, 4)
            page.setProperty("flow", True)
            if pillar == "Mechanism":
                pl.addWidget(self._mechanism_header())
            if pillar == "Proof":
                pl.addWidget(grid.note("Now look at the returns panel (it's open). Grade what the record shows, "
                                       "not what the story says.", theme.MUTED))
                self.emerging = QCheckBox("Emerging moat (young firm, or returns hidden by expensed intangibles)")
                self.emerging_why = QLineEdit()
                self.emerging_why.setPlaceholderText("Why the returns don't show it yet")
                self.emerging.toggled.connect(self._edited)
                self.emerging_why.editingFinished.connect(self._edited)
                pl.addWidget(self.emerging)
                pl.addWidget(self.emerging_why)
            for crit in M.CRITERIA:
                if crit[1] != pillar:
                    continue
                b = CriterionBox(crit)
                b.edited.connect(self._edited)
                self.boxes[crit[0]] = b
                pl.addWidget(b)
            pl.addStretch()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            self.steps.addTab(scroll, f"{i + 1}  {pillar.upper()}  ·  {dict(M.PILLARS)[pillar]}")
        self.steps.currentChanged.connect(self._step_changed)
        sl.addWidget(self.steps, 1)
        p_sc = self.add_panel("scorecard", "MOAT SCORECARD  ·  YOU GRADE, THE APP ADDS UP", sc, Qt.LeftDockWidgetArea)

        # ----- result -----
        rc, rl = card()
        self.score_lbl = QLabel("—")
        f = theme.mono_font(22)
        f.setBold(True)
        self.score_lbl.setFont(f)
        self.score_lbl.setStyleSheet("background: transparent;")
        rl.addWidget(self.score_lbl)
        self.band_lbl = grid.note("", theme.TEXT)
        rl.addWidget(self.band_lbl)
        self.pillar_lbl = QLabel("")
        self.pillar_lbl.setFont(theme.mono_font(10))
        self.pillar_lbl.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        rl.addWidget(self.pillar_lbl)
        self.warn_lbl = grid.note("", theme.AMBER)
        rl.addWidget(self.warn_lbl)
        self.base_lbl = grid.note("")
        rl.addWidget(self.base_lbl)
        form = QFormLayout()
        self.runway = QLineEdit()
        self.runway.setPlaceholderText("How much capital can it reinvest at high returns? (not scored)")
        self.runway.editingFinished.connect(self._edited)
        form.addRow("Reinvestment runway", self.runway)
        rl.addLayout(form)
        self.verdict = QPlainTextEdit()
        self.verdict.setPlaceholderText("Your verdict on the moat, in a few lines")
        self.verdict.setMaximumHeight(90)
        self.verdict.textChanged.connect(self._verdict_changed)
        self._vtimer = QTimer(self)
        self._vtimer.setSingleShot(True)
        self._vtimer.setInterval(800)
        self._vtimer.timeout.connect(lambda: self.changed.emit(self.body()))
        rl.addWidget(self.verdict)
        rl.addWidget(grid.note("The score is not a valuation; price lives in Buffett Style and the Model."))
        rl.addStretch()
        rc.setMinimumWidth(360)
        rc.setMaximumWidth(460)
        p_res = self.add_panel("result", "SCORE", rc, right_of=p_sc)

        # ----- returns evidence (hidden until Proof) -----
        ec, el = card()
        self.ret_stack = QStackedWidget()
        hidden = QWidget()
        hl = QVBoxLayout(hidden)
        hl.addWidget(grid.note("Hidden until you reach Proof, so strong recent returns don't colour your "
                               "mechanism and threat grades.", theme.MUTED))
        b = QPushButton("Show it now anyway")
        b.clicked.connect(self.open_proof)
        hl.addWidget(b, 0, Qt.AlignLeft)
        hl.addStretch()
        self.ret_stack.addWidget(hidden)
        shown = QWidget()
        sl2 = QVBoxLayout(shown)
        sl2.setContentsMargins(0, 0, 0, 0)
        self.hit = grid.note("", theme.TEXT)
        self.hit.setStyleSheet(f"color: {theme.TEXT}; background: transparent; font-weight: 600;")
        sl2.addWidget(self.hit)
        self.table = grid.table(stick_right=True)
        sl2.addWidget(self.table, 1)
        sl2.addWidget(grid.note("Cost of equity and WACC come from your Model tab; green = above, red = below. "
                                "Feeds P1."))
        self.ret_stack.addWidget(shown)
        el.addWidget(self.ret_stack, 1)
        p_ret = self.add_panel("returns", "VALUE CREATION  ·  DUPONT, RESIDUAL INCOME, ROIC vs WACC", ec, below=p_sc)

        vc, vl = card()
        self.versions = VersionsPanel("Score", "{:.0f}", show_price=False)
        vl.addWidget(self.versions)
        self.add_panel("history", "HISTORY", vc, below=p_res)
        self.resizeDocks([p_sc, p_res], [1050, 420], Qt.Horizontal)
        self.resizeDocks([p_sc, p_ret], [640, 240], Qt.Vertical)
        self.finish_layout()

    def _mechanism_header(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 6)
        form = QFormLayout()
        self.source = QComboBox()
        self.source.addItems([""] + M.SOURCES)
        self.source.currentIndexChanged.connect(self._edited)
        self.benefit = QLineEdit()
        self.benefit.setPlaceholderText("Higher price or lower cost? How do you see it?")
        self.barrier = QLineEdit()
        self.barrier.setPlaceholderText("Why can't rivals copy it?")
        for x in (self.benefit, self.barrier):
            x.editingFinished.connect(self._edited)
        form.addRow("Primary source", self.source)
        form.addRow("Benefit", self.benefit)
        form.addRow("Barrier", self.barrier)
        lay.addLayout(form)
        lay.addWidget(grid.note("Moat trap check: " + M.TRAPS, theme.AMBER))
        q = "\n".join(f'"{t}"  ({who})' for t, who in M.QUOTES)
        lay.addWidget(grid.note(q, theme.MUTED))
        lay.addWidget(grid.note("Source profile, 0-5 (a thinking aid; only M1 and M2 enter the score):", theme.MUTED))
        prof = QGridLayout()
        prof.setHorizontalSpacing(10)
        self.profile = {}
        for i, src in enumerate(M.SOURCES):
            box = QSpinBox()
            box.setRange(-1, 5)
            box.setSpecialValueText("–")
            box.setValue(-1)
            box.setFixedWidth(64)
            box.valueChanged.connect(self._edited)
            self.profile[src] = box
            cell = QHBoxLayout()
            lab = QLabel(src)
            lab.setStyleSheet(f"color: {theme.TEXT}; background: transparent;")
            cell.addWidget(lab)
            cell.addWidget(box)
            cell.addStretch()
            prof.addLayout(cell, i // 4, i % 4)
        lay.addLayout(prof)
        return w

    # ----- data -----
    def set_card(self, body: dict | None, others: list[float] | None = None):
        self.card = M.normalize(body)
        self.others = others or []
        self._loading = True
        for k, b in self.boxes.items():
            b.set(self.card["grades"][k])
        c = self.card
        self.source.setCurrentText(c["primary_source"])
        self.benefit.setText(c["benefit"])
        self.barrier.setText(c["barrier"])
        for s, box in self.profile.items():
            v = c["profile"].get(s)
            box.setValue(-1 if v is None else v)
        self.emerging.setChecked(bool(c["emerging"]))
        self.emerging_why.setText(c["emerging_why"])
        self.runway.setText(c["runway"])
        self.verdict.setPlainText(c["verdict"])
        self._loading = False
        self.steps.setCurrentIndex(0)
        self.render()

    def set_versions(self, versions):
        self.versions.set_versions(versions)

    def body(self) -> dict:
        b = {k: v for k, v in self.card.items()}
        s = M.score(self.card)
        b["_result"] = {"value_per_share": s["score"] if s["complete"] else None, "band": s["band"]}
        return b

    def _collect(self):
        c = self.card
        for k, b in self.boxes.items():
            c["grades"][k] = b.get()
        c["primary_source"] = self.source.currentText()
        c["benefit"], c["barrier"] = self.benefit.text().strip(), self.barrier.text().strip()
        c["profile"] = {s: (None if box.value() < 0 else box.value()) for s, box in self.profile.items()}
        c["emerging"], c["emerging_why"] = self.emerging.isChecked(), self.emerging_why.text().strip()
        c["runway"] = self.runway.text().strip()
        c["verdict"] = self.verdict.toPlainText().strip()

    def _edited(self, *_):
        if self._loading:
            return
        self._collect()
        self.render()
        self.changed.emit(self.body())

    def _verdict_changed(self):
        if not self._loading:
            self.card["verdict"] = self.verdict.toPlainText().strip()
            self._vtimer.start()

    def save_now(self):
        self._edited()

    def _step_changed(self, i):
        if STEP_PILLARS[i] == "Proof" and not self.card["proof_open"]:
            self.open_proof()

    def open_proof(self):
        if not self.card["proof_open"]:
            self.card["proof_open"] = True
            if not self._loading:
                self.changed.emit(self.body())
        self.ret_stack.setCurrentIndex(1)

    def render(self):
        self.ret_stack.setCurrentIndex(1 if self.card["proof_open"] else 0)
        s = M.score(self.card)
        done = sum(1 for k in M.KEYS if self.card["grades"][k]["grade"] is not None)
        if s["complete"]:
            self.score_lbl.setText(f"{s['score']:.0f} / 100")
            color = theme.ACCENT if s["score"] >= 70 else (theme.AMBER if s["score"] >= 50 else theme.RED)
            self.score_lbl.setStyleSheet(f"background: transparent; color: {color};")
            self.band_lbl.setText(s["band"])
        else:
            self.score_lbl.setText("—")
            self.score_lbl.setStyleSheet(f"background: transparent; color: {theme.MUTED};")
            nxt = "Grade Mechanism, Threats and Trajectory first; Proof opens last." if not M.qualitative_done(self.card) \
                else "Now grade Proof (P1, P2)."
            self.band_lbl.setText(f"{done} of 10 graded. The score shows once all are graded. {nxt}")
        lines = []
        for name, w in M.PILLARS:
            got, weight, full = s["pillars"][name]
            bar = "█" * round(got / weight * 20) + "·" * (20 - round(got / weight * 20))
            lines.append(f"{name:<11}{bar} {got:4.1f} / {weight}" + ("" if full else "  (partial)"))
        self.pillar_lbl.setText("\n".join(lines))
        msgs = [f"⚠ {w}" for w in s["warnings"]] + [f"⚠ {c}" for c in s["contradictions"]]
        if s["capped"]:
            msgs.append("Low confidence capped at 3: " + ", ".join(s["capped"]) + ".")
        self.warn_lbl.setText("\n".join(msgs))
        others = list(self.others) + ([s["score"]] if s["complete"] else [])
        self.base_lbl.setText(M.base_rate(others))

    # ----- returns evidence -----
    def set_data(self, statements, model_result, roic_fy):
        hist = returns.history(statements, model_result, roic_fy)
        self.hit.setText(returns.hit_rate_text(hist))
        grid.reset(self.table, [r[0] for r in ROWS], [h["label"] for h in hist])
        mono = theme.mono_font(10)
        for j, h in enumerate(hist):
            for i, (_, key, kind) in enumerate(ROWS):
                v = h.get(key)
                color = None
                if kind == "s" and v is not None:
                    color = theme.ACCENT if v > 0 else theme.RED
                if key in ("ke", "wacc"):
                    color = theme.MUTED
                self.table.setItem(i, j, grid.item(grid.fmt(v, "%" if kind == "s" else kind), mono, color=color))
        theme.fit_columns(self.table)
