"""INVERSION panel on the Journal tab: pre-mortem stories, the inversion checklist, and outcome reviews.

All of it is your thinking. The app shows its numbers beside the checklist (read-only), adds up your own
probabilities, and stores snapshots; it never answers an item, picks a probability or judges a story.
See analysis/inversion.py for the saved format ("inversion").
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from ..analysis import inversion as V
from . import grid, theme

MAX_STORIES = 8


def _lab(text: str, color: str | None = None, bold: bool = False, wrap: bool = True) -> QLabel:
    l = QLabel(text)
    l.setWordWrap(wrap)
    l.setTextInteractionFlags(Qt.TextSelectableByMouse)
    l.setStyleSheet(f"color: {color or theme.MUTED}; background: transparent;" + (" font-weight: 600;" if bold else ""))
    return l


def _pct(v) -> str:
    return "" if v is None else f"{v * 100:+.1f}%"


class StoryCard(QFrame):
    """One failure story: text, category, your probability and severity, what it runs through, the warning sign."""

    edited = Signal()
    remove = Signal(object)
    to_kill = Signal(object)

    def __init__(self, n: int, story: dict, links: list[str]):
        super().__init__()
        self.setObjectName("Story")
        self.setStyleSheet(f"#Story {{ background: {theme.BG}; border: 1px solid {theme.BORDER}; border-radius: 8px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        top = QHBoxLayout()
        self.title = _lab(f"STORY {n}", theme.AMBER, bold=True, wrap=False)
        top.addWidget(self.title)
        top.addStretch()
        rm = QPushButton("Remove")
        rm.clicked.connect(lambda: self.remove.emit(self))
        top.addWidget(rm)
        lay.addLayout(top)
        self.text = QPlainTextEdit(story.get("text", ""))
        self.text.setPlaceholderText("How it went wrong, in a few sentences: what happened first, what followed, "
                                     "why you didn't sell in time.")
        self.text.setMinimumHeight(64)
        self.text.setMaximumHeight(96)
        self.text.textChanged.connect(self.edited)
        lay.addWidget(self.text)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(4)
        self.cat = QComboBox()
        self.cat.addItems(V.CATEGORIES)
        self.cat.setCurrentIndex(max(0, self.cat.findText(story.get("category") or "Business")))
        self.cat.currentIndexChanged.connect(self.edited)
        self.prob = QDoubleSpinBox()
        self.prob.setRange(-1, 100)
        self.prob.setDecimals(0)
        self.prob.setSuffix(" %")
        self.prob.setSpecialValueText("not set")
        self.prob.setValue(story["prob"] if isinstance(story.get("prob"), (int, float)) else -1)
        self.prob.valueChanged.connect(self.edited)
        self.sev = QLineEdit(story.get("severity") or "")
        self.sev.setPlaceholderText(V.SEVERITY_HINT)
        self.sev.textChanged.connect(self.edited)
        for col, (lab, w) in enumerate((("Category", self.cat), ("Your probability", self.prob),
                                        ("Severity", self.sev))):
            g.addWidget(_lab(lab, wrap=False), 0, col)
            g.addWidget(w, 1, col)
        self.link = QComboBox()
        self.link.setEditable(True)
        self.link.setInsertPolicy(QComboBox.NoInsert)
        self.link.addItem("")
        self.link.addItems(links)
        self.link.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.link.setMinimumContentsLength(24)
        self.link.setCurrentText(story.get("link") or "")
        self.link.lineEdit().setPlaceholderText("Pick a critical factor / Where to Care line, or type")
        self.link.currentTextChanged.connect(self.edited)
        g.addWidget(_lab("Runs through", wrap=False), 2, 0)
        g.addWidget(self.link, 3, 0, 1, 3)
        for c in range(3):
            g.setColumnStretch(c, 1)
        lay.addLayout(g)
        row = QHBoxLayout()
        self.sign = QLineEdit(story.get("sign") or "")
        self.sign.setPlaceholderText("Early warning sign you could actually observe (a number, a filing, an event)")
        self.sign.textChanged.connect(self.edited)
        row.addWidget(_lab("Warning sign", wrap=False))
        row.addWidget(self.sign, 1)
        kb = QPushButton("→ Kill criteria")
        kb.setToolTip("Add this warning sign to your kill criteria (Manual: you set its status). "
                      "Pick a metric there if the app can check it.")
        kb.clicked.connect(lambda: self.to_kill.emit(self))
        row.addWidget(kb)
        lay.addLayout(row)

    def story(self) -> dict:
        return {"text": self.text.toPlainText(), "category": self.cat.currentText(),
                "prob": self.prob.value() if self.prob.value() >= 0 else None, "severity": self.sev.text().strip(),
                "link": self.link.currentText().strip(), "sign": self.sign.text().strip()}


class InversionPanel(QWidget):
    changed = Signal(dict)
    to_kill = Signal(str, str)          # warning sign, note
    problems_changed = Signal(list)     # open Problems (labels)

    def __init__(self):
        super().__init__()
        self.body_: dict = V.normalize(None)
        self.metrics: dict = {}
        self.ctx: dict = {}
        self.links: list[str] = []
        self.cards: list[StoryCard] = []
        self._loading = False
        # set by the Journal page: (snapshot "at" date) -> {"stock", "spy", "peers", "n_peers"}; current status
        self.returns_for = lambda _day: {}
        self.status_now = lambda: ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._save)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)

        # --- pre-mortem ---
        pm = QWidget()
        pl = QVBoxLayout(pm)
        pl.setContentsMargins(8, 8, 8, 8)
        q = _lab(V.PROMPT, theme.TEXT, bold=True)
        q.setStyleSheet(q.styleSheet() + " font-size: 13pt;")
        pl.addWidget(q)
        pl.addWidget(grid.note("Write 3-5 failure stories. Your probabilities and severities are yours; the app "
                               "only adds them up."))
        self.story_box = QVBoxLayout()
        self.story_box.setSpacing(8)
        pl.addLayout(self.story_box)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Add failure story")
        self.add_btn.clicked.connect(self._add_story)
        row.addWidget(self.add_btn)
        row.addStretch()
        pl.addLayout(row)
        self.prob_lbl = grid.note("")
        pl.addWidget(self.prob_lbl)
        pl.addWidget(grid.note("Warning signs don't feed the News filter yet: News matches your Critical Factors' "
                               "keywords. Add a keyword there if you want the feed to watch for one."))
        pl.addStretch()
        self.tabs.addTab(pm, "Pre-mortem")

        # --- checklist ---
        ck = QWidget()
        cl = QVBoxLayout(ck)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.addWidget(grid.note("Invert: how does this lose money? Mark each one yourself. The middle column is "
                               "the app's data, shown for reference only."))
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        for c, h in enumerate(("Item", "What the app has", "You", "Addressed", "Your note")):
            g.addWidget(_lab(h, theme.FAINT, bold=True, wrap=False), 0, c)
        self.chk: dict[str, dict] = {}
        for r, (k, label, prompt) in enumerate(V.CHECKLIST, start=1):
            name = _lab(label, theme.TEXT, bold=True)
            name.setToolTip(prompt)
            sub = _lab(prompt, theme.FAINT)
            box = QVBoxLayout()
            box.setSpacing(2)
            box.addWidget(name)
            box.addWidget(sub)
            wrap = QWidget()
            wrap.setLayout(box)
            box.setContentsMargins(0, 0, 0, 0)
            data = _lab("", theme.MUTED)
            data.setFont(theme.mono_font(9))
            st = QComboBox()
            for s in V.STATES:
                st.addItem(s or "—", s)
            st.currentIndexChanged.connect(self._check_edited)
            ad = QCheckBox()
            ad.setToolTip("Tick once you've dealt with a Problem: priced it into the buy target, made it a kill "
                          "criterion, or accepted it on purpose. Unticked Problems show next to the buy target.")
            ad.toggled.connect(self._check_edited)
            note = QLineEdit()
            note.setPlaceholderText("Why")
            note.textChanged.connect(self._check_edited)
            for c, w in enumerate((wrap, data, st, ad, note)):
                if c in (0, 1):
                    g.addWidget(w, r, c, Qt.AlignTop)
                else:
                    g.addWidget(w, r, c, Qt.AlignTop | Qt.AlignLeft if c == 3 else Qt.Alignment())
            self.chk[k] = {"state": st, "addressed": ad, "note": note, "data": data}
        g.setColumnStretch(0, 3)
        g.setColumnStretch(1, 3)
        g.setColumnStretch(4, 4)
        cl.addLayout(g)
        self.prob_open = grid.note("")
        cl.addWidget(self.prob_open)
        cl.addStretch()
        self.tabs.addTab(ck, "Inversion checklist")

        # --- outcome review ---
        rv = QWidget()
        rl = QVBoxLayout(rv)
        rl.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        self.snap_btn = QPushButton("Snapshot for review")
        self.snap_btn.setToolTip("Store a dated copy of the pre-mortem, checklist and thesis to compare with "
                                 "what actually happens.")
        top.addWidget(self.snap_btn)
        top.addWidget(_lab("Snapshot", wrap=False))
        self.snap_pick = QComboBox()
        self.snap_pick.setMinimumContentsLength(22)
        self.snap_pick.currentIndexChanged.connect(self._show_review)
        top.addWidget(self.snap_pick, 1)
        rl.addLayout(top)
        self.snap_hint = grid.note("")
        rl.addWidget(self.snap_hint)
        cols = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(_lab("THEN (snapshot)", theme.AMBER, bold=True, wrap=False))
        self.then = _lab("", theme.TEXT)
        self.then.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.then.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        left.addWidget(self.then)
        left.addStretch()
        right = QVBoxLayout()
        right.addWidget(_lab("SINCE THEN", theme.AMBER, bold=True, wrap=False))
        self.since = _lab("", theme.TEXT)
        self.since.setFont(theme.mono_font(9))
        right.addWidget(self.since)
        right.addWidget(_lab("What actually happened", wrap=False))
        self.happened = QPlainTextEdit()
        self.happened.setPlaceholderText("In your words, with dates.")
        self.happened.setMinimumHeight(80)
        self.happened.textChanged.connect(self._review_edited)
        right.addWidget(self.happened)
        right.addWidget(_lab("Which failure story, if any, came true", wrap=False))
        self.came_true = QComboBox()
        self.came_true.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.came_true.setMinimumContentsLength(24)
        self.came_true.currentIndexChanged.connect(self._review_edited)
        right.addWidget(self.came_true)
        right.addStretch()
        lw, rw = QWidget(), QWidget()
        lw.setLayout(left)
        rw.setLayout(right)
        cols.addWidget(lw, 1)
        cols.addWidget(rw, 1)
        rl.addLayout(cols, 1)
        self.tabs.addTab(rv, "Outcome review")

    # ----- data -----
    def set_body(self, body: dict | None):
        self._loading = True
        self.body_ = V.normalize(body)
        for k, w in self.chk.items():
            c = self.body_["checklist"][k]
            w["state"].setCurrentIndex(max(0, w["state"].findData(c.get("state") or "")))
            w["addressed"].setChecked(bool(c.get("addressed")))
            w["note"].setText(c.get("note") or "")
        self._loading = False
        self._build_cards()
        self._fill_snapshots()
        self._after_check()

    def set_context(self, metrics: dict | None, ctx: dict | None):
        self.metrics, self.ctx = metrics or {}, ctx or {}
        for k, w in self.chk.items():
            w["data"].setText(V.app_data(k, self.metrics, self.ctx))
        links = V.link_options(self.ctx.get("factors"), self.ctx.get("wtc_lines"))
        if links != self.links:
            self.links = links
            for c in self.cards:
                cur = c.link.currentText()
                c.link.blockSignals(True)
                c.link.clear()
                c.link.addItem("")
                c.link.addItems(links)
                c.link.setCurrentText(cur)
                c.link.blockSignals(False)
        self._show_review()

    def body(self) -> dict:
        b = dict(self.body_)
        b["stories"] = [c.story() for c in self.cards]
        b["checklist"] = {k: {"state": w["state"].currentData() or "", "note": w["note"].text().strip(),
                              "addressed": w["addressed"].isChecked()} for k, w in self.chk.items()}
        return b

    def open_problems(self) -> list[str]:
        return V.open_problems(self.body())

    def _dirty(self, *_):
        if not self._loading:
            self._timer.start()

    def _save(self):
        self._timer.stop()
        self.body_ = self.body()
        self.changed.emit(self.body_)

    # ----- stories -----
    def _build_cards(self):
        for c in self.cards:
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        for s in self.body_["stories"]:
            self._card(s)
        self._after_stories()

    def _card(self, s: dict):
        c = StoryCard(len(self.cards) + 1, s, self.links)
        c.edited.connect(self._story_edited)
        c.remove.connect(self._remove_story)
        c.to_kill.connect(self._send_kill)
        self.story_box.addWidget(c)
        self.cards.append(c)

    def _add_story(self):
        if len(self.cards) >= MAX_STORIES:
            return
        self._card(V.blank_story())
        self._save()
        self._after_stories()
        self.cards[-1].text.setFocus()

    def _remove_story(self, card):
        if card in self.cards:
            self.cards.remove(card)
            card.setParent(None)
            card.deleteLater()
            for i, c in enumerate(self.cards, start=1):
                c.title.setText(f"STORY {i}")
            self._save()
            self._after_stories()

    def _story_edited(self):
        self._dirty()
        self._after_stories()

    def _after_stories(self):
        st = [c.story() for c in self.cards]
        n = len([s for s in st if s["text"].strip()])
        t = V.prob_total(st)
        bits = [f"{n} stor{'y' if n == 1 else 'ies'} written."]
        if t is not None:
            bits.append(f"Your probabilities add to {t:.0f}%.")
        if n < 3:
            bits.append("Aim for 3-5.")
        self.prob_lbl.setText(" ".join(bits))
        self.add_btn.setEnabled(len(self.cards) < MAX_STORIES)

    def _send_kill(self, card):
        s = card.story()
        sign = s["sign"] or s["text"].strip().split("\n")[0][:120]
        if not sign:
            return
        note = "From pre-mortem" + (f" ({s['category']})" if s["category"] else "") + \
               (f": {s['text'].strip()[:80]}" if s["text"].strip() and s["sign"] else "")
        self.to_kill.emit(sign, note)

    # ----- checklist -----
    def _check_edited(self, *_):
        self._dirty()
        self._after_check()

    def _after_check(self):
        if self._loading:
            return
        probs = self.open_problems()
        for k, w in self.chk.items():
            s = w["state"].currentData() or ""
            col = {"Problem": theme.RED, "Watch": theme.AMBER, "Clear": theme.ACCENT}.get(s, theme.FAINT)
            w["state"].setStyleSheet(f"QComboBox {{ color: {col}; }}")
            w["addressed"].setEnabled(s == "Problem")
        self.prob_open.setText(f"⚠ Open problems (not ticked as addressed): {', '.join(probs)}. Shown next to your "
                               "buy target as a reminder; nothing is locked." if probs else "")
        self.prob_open.setStyleSheet(f"color: {theme.AMBER}; background: transparent; font-weight: 600;")
        self.problems_changed.emit(probs)

    # ----- snapshots / review -----
    def take_snapshot(self, thesis: str, variant: str, status: str, price: float | None, at: str):
        body = self.body()
        snap = V.snapshot(body, thesis, variant, status, price, at)
        body["snapshots"] = list(body.get("snapshots") or []) + [snap]
        self.body_ = body
        self.changed.emit(body)
        self._fill_snapshots(select=at)
        self.tabs.setCurrentIndex(2)

    def _fill_snapshots(self, select: str | None = None):
        snaps = self.body_.get("snapshots") or []
        self.snap_pick.blockSignals(True)
        self.snap_pick.clear()
        for s in sorted(snaps, key=lambda s: s.get("at") or "", reverse=True):
            self.snap_pick.addItem(f"{(s.get('at') or '')[:10]}  ·  {s.get('status') or ''}", s.get("at"))
        if select:
            self.snap_pick.setCurrentIndex(max(0, self.snap_pick.findData(select)))
        self.snap_pick.blockSignals(False)
        self.snap_hint.setText("" if snaps else "No snapshots yet. Take one when you buy, pass or sell (the app "
                                                "offers this when the status changes to Sold or Passed).")
        self.snap_hint.setVisible(not snaps)
        self._show_review()

    def _snap(self) -> dict | None:
        at = self.snap_pick.currentData()
        return next((s for s in self.body_.get("snapshots") or [] if s.get("at") == at), None)

    def _show_review(self, *_):
        s = self._snap()
        self._loading = True
        self.happened.setEnabled(s is not None)
        self.came_true.setEnabled(s is not None)
        self.came_true.clear()
        if s is None:
            self.then.setText("")
            self.since.setText("")
            self.happened.setPlainText("")
            self._loading = False
            return
        lines = [f"<b>{(s.get('at') or '')[:16].replace('T', ' ')} UTC</b> · status {s.get('status') or '—'}"
                 + (f" · price ${s['price']:,.2f}" if s.get("price") else "")]
        if (s.get("thesis") or "").strip():
            lines.append(f"<br><span style='color:{theme.MUTED}'>Thesis:</span> " + _esc(s["thesis"]))
        if (s.get("variant") or "").strip():
            lines.append(f"<span style='color:{theme.MUTED}'>Where I differed:</span> " + _esc(s["variant"]))
        for i, st in enumerate(s.get("stories") or [], start=1):
            meta = ", ".join(x for x in (st.get("category"), f"{st['prob']:.0f}%" if isinstance(st.get("prob"),
                             (int, float)) else "", st.get("severity")) if x)
            lines.append(f"<br><b>Story {i}</b> ({_esc(meta)}): {_esc(st.get('text') or '')}"
                         + (f"<br><span style='color:{theme.MUTED}'>Warning sign:</span> {_esc(st['sign'])}"
                            if st.get("sign") else ""))
        marked = [(V.LABELS[k], c) for k, c in (s.get("checklist") or {}).items() if k in V.LABELS and c.get("state")]
        if marked:
            lines.append("<br><span style='color:%s'>Checklist:</span> " % theme.MUTED +
                         "; ".join(f"{lab} {c['state']}" + (f" ({_esc(c['note'])})" if c.get("note") else "")
                                   for lab, c in marked))
        self.then.setText("<br>".join(lines))
        r = self.returns_for((s.get("at") or "")[:10]) or {}
        since = [f"Stock      {_pct(r.get('stock')) or 'no price history'}",
                 f"SPY        {_pct(r.get('spy')) or '—'}",
                 f"vs SPY     {_pct(r.get('excess')) or '—'}",
                 f"Your names {_pct(r.get('peers')) or '—'}" + (f" (avg of {r['n_peers']})" if r.get("n_peers") else ""),
                 f"Status now {self.status_now() or '—'}  (then {s.get('status') or '—'})"]
        self.since.setText("\n".join(since))
        rev = (self.body_.get("reviews") or {}).get(s.get("at")) or {}
        self.happened.setPlainText(rev.get("happened") or "")
        self.came_true.addItem("", "")
        for i, st in enumerate(s.get("stories") or [], start=1):
            t = (st.get("text") or "").strip().split("\n")[0]
            self.came_true.addItem(f"Story {i}: {t[:70]}", f"Story {i}: {t[:70]}")
        self.came_true.addItem(V.NONE_CAME_TRUE, V.NONE_CAME_TRUE)
        self.came_true.addItem(V.UNLISTED, V.UNLISTED)
        want = rev.get("came_true") or ""
        i = self.came_true.findData(want)
        if i < 0 and want:
            self.came_true.addItem(want, want)
            i = self.came_true.count() - 1
        self.came_true.setCurrentIndex(max(0, i))
        self._loading = False

    def _review_edited(self, *_):
        if self._loading:
            return
        s = self._snap()
        if s is None:
            return
        rv = dict(self.body_.get("reviews") or {})
        rv[s["at"]] = {"happened": self.happened.toPlainText(), "came_true": self.came_true.currentData() or ""}
        self.body_["reviews"] = rv
        self._dirty()


def _esc(t: str) -> str:
    import html
    return html.escape(t or "").replace("\n", "<br>")
