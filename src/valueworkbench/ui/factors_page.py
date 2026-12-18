"""CRITICAL FACTORS tab (TAP): your newsworthy factors, scored and sized against Where to Care."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QPlainTextEdit, QPushButton, QTableWidgetItem,
)

from ..analysis import factors as F
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

COLS = [("text", "Factor"), ("E", "E"), ("P", "P"), ("I", "I"), ("C", "C"), ("_T", "T"),
        ("_impact", "Est. EPS impact"), ("zone", "Zone"), ("segment", "Segment"), ("size", "Size"),
        ("size_unit", "Unit"), ("recurring", "Recurring"), ("_flag", "Your E vs your sizing"),
        ("know", "K / U-R / U-I"), ("source", "Source"), ("keywords", "News keywords"), ("pinned", "Pin")]
IDX = {k: i for i, (k, _l) in enumerate(COLS)}
COMPUTED = {"_T", "_impact", "_flag"}
CHECKS = {"recurring", "pinned"}
SCORES = {"E", "P", "I", "C"}

GUIDE = (
    "SCORES (1-5, yours)\n"
    "E: would it move EPS past your Where to Care threshold?\n"
    "P: how likely is it to happen?\n"
    "I: could you forecast it with moderate research?\n"
    "C: is consensus bad at it?\n"
    "T = E + P + I + C. The top 3 by T are your critical factors; pin one to keep it on the list.\n"
    "K / U-R / U-I: knowable / unknown but researchable / unknown and unknowable.\n\n"
    "SIZING (optional, fills the EPS impact column)\n"
    "Pick the zone, then one number: % price (P), % volume or $mm revenue (V), $mm cost (OC), tax points, "
    "mm shares or $mm buyback, $mm interest/other. A segment uses that segment's revenue. The app never "
    "changes E; it flags when your own sizing disagrees with it.\n\n" + F.NEVER_CRITICAL)


class FactorsPage(PanelPage):
    page_key = "factors"
    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.items: list[dict] = []
        self.active: dict = {}
        self.revenue = None
        self.segments: dict = {}
        self._loading = False

        fc, fl = card()
        self.table = grid.table(editable=True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._edited)
        fl.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, slot in (("Add factor", self._add), ("Delete selected", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        fl.addLayout(row)
        self.status = grid.note("")
        fl.addWidget(self.status)
        p_f = self.add_panel("factors", "NEWSWORTHY FACTORS  ·  YOURS", fc, Qt.LeftDockWidgetArea)

        cc, cl = card()
        self.crit = grid.table()
        cl.addWidget(self.crit, 1)
        p_c = self.add_panel("critical", "CRITICAL FACTORS (TOP 3 BY T + PINNED)", cc, below=p_f)

        pc, pl = card()
        self.paste = QPlainTextEdit()
        self.paste.setPlaceholderText("Paste factors: one per line (bullets and numbers are stripped), or rows "
                                      "copied from Excel in TAP order: factor, E, Zone, P, K/U-R/U-I, Source, I, C.")
        pl.addWidget(self.paste, 1)
        b = QPushButton("Add pasted factors")
        b.clicked.connect(self._add_pasted)
        pl.addWidget(b)
        pl.addWidget(grid.note("Pasted rows arrive unscored and count for nothing until you score them."))
        pc.setMinimumWidth(320)
        pc.setMaximumWidth(420)
        p_p = self.add_panel("paste", "PASTE FACTORS", pc, right_of=p_f)

        gc, gl = card()
        gl.addWidget(grid.note(GUIDE, theme.MUTED))
        gl.addStretch()
        self.add_panel("guide", "GUIDE", gc, below=p_p)
        self.resizeDocks([p_f, p_c], [560, 260], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_data(self, body: dict | None):
        self.items = [dict(F.blank(), **f) for f in (body or {}).get("factors", [])]
        self.render()

    def set_sizing(self, wtc_result, segments: list[tuple[str, float]] | None = None):
        self.active = dict(wtc_result.active) if wtc_result else {}
        self.revenue = wtc_result.guides.get("revenue") if wtc_result else None
        self.segments = dict(segments or [])
        self.render()

    def body(self) -> dict:
        return {"factors": [dict(f) for f in self.items]}

    def _save(self):
        self.changed.emit(self.body())

    # ----- editing -----
    def _add(self):
        self.items.append(F.blank())
        self._save()
        self.render()

    def _add_pasted(self):
        new = F.parse_paste(self.paste.toPlainText())
        if new:
            self.items.extend(new)
            self.paste.clear()
            self._save()
            self.render()
            self.status.setText(f"Added {len(new)} factor(s) as drafts. Score them to count them.")

    def _delete(self):
        rows = sorted({i.row() for i in self.table.selectedItems()}, reverse=True)
        for r in rows:
            if r < len(self.items):
                del self.items[r]
        if rows:
            self._save()
            self.render()

    def _edited(self, it: QTableWidgetItem):
        if self._loading or it.row() >= len(self.items):
            return
        key = COLS[it.column()][0]
        if key in COMPUTED:
            return
        f = self.items[it.row()]
        if key in CHECKS:
            f[key] = it.checkState() == Qt.Checked
        elif key in SCORES:
            f[key] = F._score(it.text())
        elif key == "size":
            try:
                f[key] = float(it.text().replace(",", "").replace("$", "").replace("%", "")) if it.text().strip() else None
            except ValueError:
                f[key] = None
        elif key == "text":
            f[key] = it.text().strip()
            if not f.get("keywords"):
                f["keywords"] = F.suggest_keywords(f["text"])
        else:
            f[key] = it.text().strip()
        self._save()
        self.render()

    def _combo(self, row: int, key: str, options: list[str], labels: dict | None = None):
        box = QComboBox()
        box.setStyleSheet("QComboBox { padding: 0px 4px; border: none; background: transparent; }")
        for o in options:
            box.addItem(o, o)
            if labels:
                box.setItemData(box.count() - 1, labels.get(o, ""), Qt.ToolTipRole)
        cur = self.items[row].get(key) or ""
        box.setCurrentIndex(max(0, box.findData(cur)))

        def changed(_i, r=row, k=key, b=box):
            if self._loading or r >= len(self.items):
                return
            self.items[r][k] = b.currentData()
            if k == "zone":
                self.items[r]["size_unit"] = F.SIZE_UNITS[b.currentData()][0]
            self._save()
            self.render()
        box.currentIndexChanged.connect(changed)
        self.table.setCellWidget(row, IDX[key], box)

    # ----- render -----
    def render(self):
        self._loading = True
        grid.reset(self.table, [str(i + 1) for i in range(len(self.items))], [c[1] for c in COLS])
        m = self.active.get("materiality", 0.05)
        impacts = []
        for r, f in enumerate(self.items):
            imp = F.eps_impact(f, self.active, self.revenue, self.segments)
            impacts.append(imp)
            for key, _l in COLS:
                c = IDX[key]
                if key in CHECKS:
                    it = QTableWidgetItem("")
                    it.setFlags((it.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                    it.setCheckState(Qt.Checked if f.get(key) else Qt.Unchecked)
                elif key == "_T":
                    it = grid.item(grid.fmt(F.total(f), "d"), self.mono, color=theme.ACCENT)
                elif key == "_impact":
                    pct = imp["pct"]
                    color = None if pct is None else (theme.RED if abs(pct) >= m else theme.TEXT)
                    it = grid.item("" if pct is None else f"{pct:+.1%}", self.mono, color=color, tip=imp["formula"])
                elif key == "_flag":
                    it = grid.item(F.disagreement(f, imp["pct"], m), color=theme.AMBER, right=False)
                elif key in ("zone", "size_unit", "know"):
                    it = QTableWidgetItem("")
                else:
                    v = f.get(key)
                    text = "" if v is None else (f"{v:g}" if isinstance(v, float) else str(v))
                    it = QTableWidgetItem(text)
                    if key in SCORES or key == "size":
                        it.setFont(self.mono)
                        it.setTextAlignment(Qt.AlignCenter)
                        it.setForeground(theme_brush(theme.BLUE))
                if key in COMPUTED:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, c, it)
            self._combo(r, "zone", list(F.ZONES), F.ZONES)
            self._combo(r, "size_unit", F.SIZE_UNITS.get(f.get("zone") or "N", [""]))
            self._combo(r, "know", [""] + F.KNOW)
        theme.fit_columns(self.table)
        self.table.setColumnWidth(IDX["text"], max(self.table.columnWidth(IDX["text"]), 260))
        self.table.setColumnWidth(IDX["size_unit"], 130)
        self.table.setColumnWidth(IDX["zone"], 90)
        self.table.setColumnWidth(IDX["know"], 90)
        crit = F.critical(self.items)
        grid.reset(self.crit, [str(i + 1) for i in range(len(crit))], ["Factor", "T", "Zone", "Est. EPS impact", ""])
        self.crit.verticalHeader().setVisible(False)
        for row, i in enumerate(crit):
            f = self.items[i]
            pct = impacts[i]["pct"]
            cells = [(f["text"], theme.TEXT, False), (grid.fmt(F.total(f), "d"), theme.ACCENT, True),
                     (f.get("zone", ""), None, False), ("" if pct is None else f"{pct:+.1%}", None, True),
                     ("pinned" if f.get("pinned") else "", theme.MUTED, False)]
            for j, (text, color, right) in enumerate(cells):
                self.crit.setItem(row, j, grid.item(text, self.mono if j in (1, 3) else None, color=color, right=right))
        theme.fit_columns(self.crit)
        unscored = sum(1 for f in self.items if F.total(f) is None)
        self.status.setText(f"{len(self.items)} factors, {unscored} not fully scored (no T yet)." if self.items
                            else "No factors yet. Type them in, or paste a list on the right.")
        self._loading = False


def theme_brush(c):
    from PySide6.QtGui import QBrush, QColor
    return QBrush(QColor(c))
