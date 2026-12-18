"""JOURNAL tab: thesis, kill criteria (checked against the app's numbers), dated log."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTableWidgetItem,
)

from ..analysis import journal as J
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

COLS = ["Kill if… (your words)", "Metric", "Op", "Threshold", "Now", "Status", "Note"]
STATE_COLOR = {"OK": theme.ACCENT, "TRIPPED": theme.RED, "WATCH": theme.AMBER, "NO DATA": theme.FAINT,
               "SET A THRESHOLD": theme.FAINT}


class JournalPage(PanelPage):
    page_key = "journal"
    changed = Signal(dict)
    entry_added = Signal(str)
    flags_changed = Signal(int)       # number of tripped criteria

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.body_: dict = {}
        self.criteria: list[dict] = []
        self.metrics: dict = {}
        self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._save)

        tc, tl = card()
        form = QFormLayout()
        self.status = QComboBox()
        self.status.addItems(J.STATUSES)
        self.status.currentIndexChanged.connect(self._dirty)
        form.addRow("Status", self.status)
        tl.addLayout(form)
        self.thesis = QPlainTextEdit()
        self.thesis.setPlaceholderText("The thesis in 3-5 sentences: what the business is worth, why, and why the "
                                       "price is wrong.")
        self.variant = QPlainTextEdit()
        self.variant.setPlaceholderText("Variant perception: what you believe that the market doesn't, and what "
                                        "would prove you right (and when).")
        for lab, w in (("THESIS", self.thesis), ("WHERE I DIFFER FROM THE MARKET", self.variant)):
            l = QLabel(lab)
            l.setStyleSheet(f"color: {theme.MUTED}; font-weight: 600; background: transparent;")
            tl.addWidget(l)
            tl.addWidget(w, 1)
            w.textChanged.connect(self._dirty)
        self.since = grid.note("")
        tl.addWidget(self.since)
        tc.setMinimumWidth(380)
        tc.setMaximumWidth(560)
        p_t = self.add_panel("thesis", "THESIS  ·  YOURS", tc, Qt.LeftDockWidgetArea)

        kc, kl = card()
        self.table = grid.table(editable=True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._edited)
        kl.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, slot in (("Add criterion", self._add), ("Delete selected", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        kl.addLayout(row)
        self.flag = grid.note("")
        kl.addWidget(self.flag)
        kl.addWidget(grid.note(
            "Write each one as the condition that would make you sell or pass. Pick a metric to have the app check "
            "it on every load (percent thresholds typed as percent, $mm in millions); leave it Manual and set the "
            "status yourself for anything qualitative."))
        p_k = self.add_panel("kill", "KILL CRITERIA", kc, right_of=p_t)

        lc, ll = card()
        self.entry = QPlainTextEdit()
        self.entry.setPlaceholderText("New entry: what changed, what you did, what you expect next.")
        self.entry.setMaximumHeight(90)
        ll.addWidget(self.entry)
        b = QPushButton("Add entry")
        b.clicked.connect(self._add_entry)
        ll.addWidget(b, 0, Qt.AlignLeft)
        self.log = grid.table()
        self.log.verticalHeader().setVisible(False)
        self.log.setWordWrap(True)
        ll.addWidget(self.log, 1)
        self.add_panel("log", "LOG", lc, below=p_k)
        self.resizeDocks([p_t, p_k], [520, 1000], Qt.Horizontal)
        self.finish_layout()

    # ----- data -----
    def set_data(self, body: dict | None, entries: list[tuple] | None):
        self._loading = True
        self.body_ = dict(body or {})
        self.status.setCurrentIndex(max(0, self.status.findText(self.body_.get("status", "Researching"))))
        self.thesis.setPlainText(self.body_.get("thesis", ""))
        self.variant.setPlainText(self.body_.get("variant", ""))
        self.criteria = [dict(J.blank(), **c) for c in self.body_.get("criteria", [])]
        self.since.setText(f"Started {self.body_['started']}." if self.body_.get("started") else "")
        self._loading = False
        self.set_entries(entries)
        self.render()

    def set_metrics(self, metrics: dict):
        self.metrics = metrics or {}
        self.render()

    def set_entries(self, entries):
        rows = list(reversed(entries or []))
        grid.reset(self.log, [""] * len(rows), ["When", "Entry"])
        for i, (_topic, body, when) in enumerate(rows):
            self.log.setItem(i, 0, grid.item(when[:16].replace("T", " "), self.mono, color=theme.MUTED, right=False))
            self.log.setItem(i, 1, grid.item(body, right=False))
        self.log.setColumnWidth(0, 150)
        self.log.horizontalHeader().setStretchLastSection(True)
        self.log.resizeRowsToContents()

    def body(self) -> dict:
        b = dict(self.body_)
        b.update(status=self.status.currentText(), thesis=self.thesis.toPlainText(),
                 variant=self.variant.toPlainText(), criteria=[dict(c) for c in self.criteria])
        if not b.get("started") and (b["thesis"].strip() or b["criteria"]):
            b["started"] = J.today()
        b["_result"] = {"tripped": len(J.tripped(self.criteria, self.metrics)), "status": b["status"]}
        return b

    def _dirty(self, *_):
        if not self._loading:
            self._timer.start()

    def _save(self):
        b = self.body()
        self.body_ = b
        self.changed.emit(b)

    # ----- criteria -----
    def _add(self):
        self.criteria.append(J.blank())
        self._save()
        self.render()

    def _delete(self):
        rows = sorted({i.row() for i in self.table.selectedItems()}, reverse=True)
        for r in rows:
            if r < len(self.criteria):
                del self.criteria[r]
        if rows:
            self._save()
            self.render()

    def _edited(self, it: QTableWidgetItem):
        if self._loading or it.row() >= len(self.criteria):
            return
        c = self.criteria[it.row()]
        col = it.column()
        if col == 0:
            c["text"] = it.text().strip()
        elif col == 3:
            try:
                c["threshold"] = float(it.text().replace(",", "").replace("%", "").replace("$", "").replace("x", "")) \
                    if it.text().strip() else None
            except ValueError:
                c["threshold"] = None
        elif col == 6:
            c["note"] = it.text().strip()
        else:
            return
        self._save()
        self.render()

    def _combo(self, row, col, key, options, labels=None):
        box = QComboBox()
        box.setStyleSheet("QComboBox { padding: 0px 4px; border: none; background: transparent; }")
        for o in options:
            box.addItem((labels or {}).get(o, o), o)
        box.setCurrentIndex(max(0, box.findData(self.criteria[row].get(key))))

        def changed(_i, r=row, k=key, b=box):
            if self._loading or r >= len(self.criteria):
                return
            self.criteria[r][k] = b.currentData()
            if k == "manual":
                self.criteria[r]["checked"] = J.today()
            self._save()
            self.render()
        box.currentIndexChanged.connect(changed)
        self.table.setCellWidget(row, col, box)

    def render(self):
        self._loading = True
        grid.reset(self.table, [""] * len(self.criteria), COLS)
        labels = {J.MANUAL: "Manual (you judge)", **{k: v[0] for k, v in J.METRICS.items()}}
        for r, c in enumerate(self.criteria):
            ev = J.evaluate(c, self.metrics)
            kind = J.METRICS.get(c.get("metric"), ("", ""))[1]
            cells = [QTableWidgetItem(c.get("text", "")), QTableWidgetItem(""), QTableWidgetItem(""),
                     QTableWidgetItem("" if c.get("threshold") is None or not ev["auto"] else
                                      f"{c['threshold']:g}" + ("%" if kind == "%" else "")),
                     grid.item(ev["text"], self.mono), None,
                     QTableWidgetItem(c.get("note", ""))]
            if ev["auto"]:
                cells[5] = grid.item(ev["status"], self.mono, color=STATE_COLOR.get(ev["status"]), right=False,
                                     bold=ev["status"] == "TRIPPED")
            else:
                cells[5] = QTableWidgetItem("")
            for j, it in enumerate(cells):
                if j in (1, 2, 4, 5):
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if j == 3:
                    it.setFont(self.mono)
                    it.setForeground(grid.QBrush(grid.QColor(theme.BLUE)))
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if not ev["auto"]:
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, j, it)
            self._combo(r, 1, "metric", [J.MANUAL] + list(J.METRICS), labels)
            if ev["auto"]:
                self._combo(r, 2, "op", J.OPS)
            else:
                self._combo(r, 5, "manual", J.MANUAL_STATES)
        theme.fit_columns(self.table)
        self.table.setColumnWidth(0, max(self.table.columnWidth(0), 300))
        self.table.setColumnWidth(1, 250)
        self.table.setColumnWidth(2, 64)
        self.table.setColumnWidth(5, max(self.table.columnWidth(5), 110))
        n = len(J.tripped(self.criteria, self.metrics))     # auto and manual
        self.flag.setText(f"⚑ {n} kill criteri{'on' if n == 1 else 'a'} tripped. Re-read the thesis." if n else
                          ("No criteria tripped." if self.criteria else "No kill criteria yet."))
        self.flag.setStyleSheet(f"color: {theme.RED if n else theme.MUTED}; background: transparent; font-weight: 600;")
        self._loading = False
        self.flags_changed.emit(n)

    # ----- log -----
    def _add_entry(self):
        t = self.entry.toPlainText().strip()
        if t:
            self.entry_added.emit(t)
            self.entry.clear()
