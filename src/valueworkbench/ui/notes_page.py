"""NOTES tab: free-form notes per company, with basic formatting. Saved as you type.

Headings (Ctrl+Alt+1/2/3, Ctrl+Alt+0 for body text) fold: click ▾ / ▸ in the left margin, Ctrl+. in a
section, or Collapse all / Expand all. An OPEN QUESTIONS panel stays in view beside the notes; lines in
the notes that start with "?" or "Q:" are listed there too. Pasted text loses its source colours and fonts
so it is readable on the dark theme (toggle "Keep source formatting"); Ctrl+Shift+V pastes plain text.

Saved body: {"html", "text", "updated", "questions": [{"text", "done"}], "collapsed": [heading text]}.
Older bodies with only html/text load unchanged.
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QKeySequence, QTextCharFormat, QTextCursor,
                           QTextListFormat)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

from . import grid, theme
from .buffett_page import card
from .notes_editor import BODY_PT, HEADING_PT, NotesEdit, clean_range
from .panels import PanelPage, layout_settings

SIZES = [10, 11, 12, 13, 14, 16, 18, 20, 24, 28]
BLOCKS = {"Body": 0, "Heading 1": 1, "Heading 2": 2, "Heading 3": 3}
HIGHLIGHT = "#5a4a14"
# (label, colour or None for the theme's default text colour)
SWATCHES = [("Default text colour", None), ("White", "#ffffff"), ("Amber", theme.AMBER), ("Green", theme.ACCENT),
            ("Red", theme.RED), ("Blue", theme.BLUE), ("Grey", theme.MUTED)]
QUESTION_RE = re.compile(r"^\s*(\?|q:)\s*(.*)$", re.IGNORECASE)
KEEP_SOURCE_KEY = "notes_prefs/keep_source_format"


def note_questions(text: str) -> list[tuple[int, str]]:
    """(block number, question) for lines that start with "?" or "Q:"."""
    out = []
    for i, line in enumerate((text or "").split("\n")):
        m = QUESTION_RE.match(line)
        if m and m.group(2).strip():
            out.append((i, m.group(2).strip()))
    return out


class QuestionsPanel(QWidget):
    """Your open questions for this company: add, edit (double-click), tick when answered, drag to reorder."""
    changed = Signal()
    jump = Signal(int)     # block number of a "?"/"Q:" line in the notes

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.add_box = QLineEdit()
        self.add_box.setPlaceholderText("Add a question, then Enter")
        self.add_box.returnPressed.connect(self._add)
        lay.addWidget(self.add_box)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setTextElideMode(Qt.ElideNone)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.list.setToolTip("Tick a question when it's answered. Double-click to edit, drag to reorder, Del to remove.")
        self.list.itemChanged.connect(self._item_changed)
        self.list.model().rowsMoved.connect(lambda *_: self.changed.emit())
        self.list.installEventFilter(self)
        self.list.setSpacing(2)
        self.list.setStyleSheet(
            f"QListWidget::item {{ padding: 4px 4px; }} "
            f"QListWidget::indicator {{ width: 14px; height: 14px; border: 1px solid {theme.MUTED}; "
            f"border-radius: 3px; background: {theme.BG}; }} "
            f"QListWidget::indicator:checked {{ background: {theme.ACCENT}; border-color: {theme.ACCENT}; }}")
        lay.addWidget(self.list, 3)
        row = QHBoxLayout()
        self.hide_done = QCheckBox("Hide answered")
        self.hide_done.toggled.connect(self._filter)
        row.addWidget(self.hide_done)
        row.addStretch()
        self.b_del = QPushButton("Remove")
        self.b_del.setToolTip("Remove the selected question  (Del)")
        self.b_del.clicked.connect(self._remove)
        row.addWidget(self.b_del)
        lay.addLayout(row)
        self.count = grid.note("")
        lay.addWidget(self.count)
        t = QLabel("IN YOUR NOTES  ·  ? / Q: LINES")
        t.setWordWrap(True)
        t.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; letter-spacing: 1px; background: transparent; "
                        f"padding-top: 6px;")
        lay.addWidget(t)
        self.from_notes = QListWidget()
        self.from_notes.setWordWrap(True)
        self.from_notes.setResizeMode(QListWidget.Adjust)
        self.from_notes.setTextElideMode(Qt.ElideNone)
        self.from_notes.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.from_notes.setSpacing(2)
        self.from_notes.setToolTip("Click to jump to the line in your notes")
        self.from_notes.itemClicked.connect(lambda it: self.jump.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.from_notes, 2)
        self._loading = False
        self._refresh_count()

    def _make_item(self, text: str, done: bool) -> QListWidgetItem:
        it = QListWidgetItem(text)
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable | Qt.ItemIsUserCheckable
                    | Qt.ItemIsDragEnabled)
        it.setCheckState(Qt.Checked if done else Qt.Unchecked)
        self._style(it)
        return it

    def _style(self, it: QListWidgetItem):
        done = it.checkState() == Qt.Checked
        f = it.font()
        f.setStrikeOut(done)
        it.setFont(f)
        it.setForeground(QBrush(QColor(theme.FAINT if done else theme.TEXT)))

    def _add(self):
        text = self.add_box.text().strip()
        if not text:
            return
        self.list.addItem(self._make_item(text, False))
        self.add_box.clear()
        self._refresh_count()
        self.changed.emit()

    def _remove(self):
        row = self.list.currentRow()
        if row >= 0:
            self.list.takeItem(row)
            self._refresh_count()
            self.changed.emit()

    def _item_changed(self, it: QListWidgetItem):
        if self._loading:
            return
        self._loading = True
        if not it.text().strip():
            self.list.takeItem(self.list.row(it))
        else:
            self._style(it)
            it.setHidden(self.hide_done.isChecked() and it.checkState() == Qt.Checked)
        self._loading = False
        self._refresh_count()
        self.changed.emit()

    def _filter(self):
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(self.hide_done.isChecked() and it.checkState() == Qt.Checked)

    def _refresh_count(self):
        qs = self.questions()
        open_n = sum(1 for q in qs if not q["done"])
        self.count.setText(f"{open_n} open, {len(qs) - open_n} answered." if qs else
                           "No questions yet. Type one above and press Enter.")

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if obj is self.list and ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Delete \
                and self.list.state() != QAbstractItemView.EditingState:
            self._remove()
            return True
        return super().eventFilter(obj, ev)

    def questions(self) -> list[dict]:
        return [{"text": self.list.item(i).text().strip(), "done": self.list.item(i).checkState() == Qt.Checked}
                for i in range(self.list.count()) if self.list.item(i).text().strip()]

    def set_questions(self, qs):
        self._loading = True
        self.list.clear()
        for q in qs or []:
            if isinstance(q, str):
                q = {"text": q, "done": False}
            if isinstance(q, dict) and str(q.get("text", "")).strip():
                self.list.addItem(self._make_item(str(q["text"]).strip(), bool(q.get("done"))))
        self._filter()
        self._loading = False
        self._refresh_count()

    def set_note_questions(self, items: list[tuple[int, str]]):
        self.from_notes.clear()
        for n, text in items:
            it = QListWidgetItem("?  " + text)
            it.setData(Qt.UserRole, n)
            it.setForeground(QBrush(QColor(theme.MUTED)))
            self.from_notes.addItem(it)
        if not items:
            it = QListWidgetItem("None. Start a line with ? or Q: to list it here.")
            it.setFlags(Qt.NoItemFlags)
            it.setForeground(QBrush(QColor(theme.FAINT)))
            self.from_notes.addItem(it)


class NotesPage(PanelPage):
    page_key = "notes"

    def __init__(self, store=None):
        super().__init__()
        self.store = store
        self.cik = None
        self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(800)
        self._timer.timeout.connect(self._save)
        self._q_timer = QTimer(self)
        self._q_timer.setSingleShot(True)
        self._q_timer.setInterval(300)
        self._q_timer.timeout.connect(self._scan_questions)

        c, lay = card()
        self.edit = NotesEdit()
        self.edit.setAcceptRichText(True)
        self.edit.setPlaceholderText("What you're seeing in this company. Ctrl+Alt+1/2/3 make a heading you can "
                                     "fold (click ▾ in the margin). Ctrl+B / I / U, Ctrl+Shift+8 bullets, "
                                     "Ctrl+Shift+7 numbering, Tab / Shift+Tab to indent a list. Start a line with "
                                     "? or Q: to list it under Open questions.")
        f = self.edit.font()
        f.setPointSize(BODY_PT)
        self.edit.document().setDefaultFont(f)
        self.edit.setStyleSheet(f"QTextEdit {{ background: {theme.PANEL}; color: {theme.TEXT}; border: 1px solid "
                                f"{theme.BORDER}; border-radius: 8px; padding: 10px; }}")
        self.edit.keep_source_format = self._pref_keep_source()
        self.edit.textChanged.connect(self._dirty)
        self.edit.textChanged.connect(self._q_timer.start)
        self.edit.folds_changed.connect(self._dirty)
        self.edit.installEventFilter(self)
        self.edit.currentCharFormatChanged.connect(self._sync)
        self.edit.cursorPositionChanged.connect(self._sync)
        lay.addWidget(self._toolbar())
        lay.addWidget(self._toolbar2())
        lay.addWidget(self.edit, 1)
        self.status = grid.note("")
        lay.addWidget(self.status)
        self.d_notes = self.add_panel("notes", "NOTES  ·  THIS COMPANY", c, Qt.LeftDockWidgetArea)

        qc, ql = card()
        self.questions = QuestionsPanel()
        self.questions.changed.connect(self._dirty)
        self.questions.jump.connect(self._jump_to_block)
        ql.addWidget(self.questions)
        qc.setMinimumWidth(240)
        self.d_questions = self.add_panel("questions", "OPEN QUESTIONS", qc, right_of=self.d_notes)
        self.resizeDocks([self.d_notes, self.d_questions], [900, 320], Qt.Horizontal)
        self.finish_layout()

    def finish_layout(self):
        """A layout saved before the OPEN QUESTIONS panel existed would put it under the notes at full width:
        use the default layout (questions on the right) until the user saves one that includes it."""
        saved = layout_settings().value(self.page_key)
        try:
            raw = bytes(saved) if saved is not None else b""
        except TypeError:
            raw = b""
        if raw and "notes.questions".encode("utf-16-be") not in raw:
            layout_settings().remove(self.page_key)
        super().finish_layout()

    @staticmethod
    def _pref_keep_source() -> bool:
        try:
            return str(layout_settings().value(KEEP_SOURCE_KEY, "false")).lower() == "true"
        except Exception:  # noqa: BLE001
            return False

    # ----- toolbar -----
    def _shortcut(self, seq, slot):
        a = QAction(self)
        a.setShortcut(QKeySequence(seq))
        a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        a.triggered.connect(slot)
        self.edit.addAction(a)
        return a

    def _btn(self, text, tip, slot, checkable=False, shortcut=None, font=None):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip + (f"  ({shortcut})" if shortcut else ""))
        b.setCheckable(checkable)
        b.setAutoRaise(True)
        b.setMinimumWidth(30)
        if font:
            b.setFont(font)
        b.clicked.connect(slot)
        if shortcut:
            self._shortcut(shortcut, lambda: (b.toggle() if checkable else None, slot()))
        return b

    def _toolbar(self) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 2)
        self.block = QComboBox()
        self.block.addItems(list(BLOCKS))
        self.block.setToolTip("Paragraph style. Headings fold: Ctrl+Alt+1 / 2 / 3, Ctrl+Alt+0 for body text")
        self.block.activated.connect(lambda _i: self._set_block(BLOCKS[self.block.currentText()]))
        row.addWidget(self.block)
        for lvl in range(4):
            self._shortcut(f"Ctrl+Alt+{lvl}", lambda lvl=lvl: self._set_block(lvl))
        self.size = QComboBox()
        self.size.addItems([str(s) for s in SIZES])
        self.size.setCurrentText(str(BODY_PT))
        self.size.activated.connect(lambda _i: self._merge(size=float(self.size.currentText())))
        row.addWidget(self.size)
        bf, itf, uf, sf = QFont(), QFont(), QFont(), QFont()
        bf.setBold(True)
        itf.setItalic(True)
        uf.setUnderline(True)
        sf.setStrikeOut(True)
        self.b_bold = self._btn("B", "Bold", lambda: self._merge(bold=self.b_bold.isChecked()), True, "Ctrl+B", bf)
        self.b_ital = self._btn("I", "Italic", lambda: self._merge(italic=self.b_ital.isChecked()), True, "Ctrl+I", itf)
        self.b_under = self._btn("U", "Underline", lambda: self._merge(underline=self.b_under.isChecked()), True,
                                 "Ctrl+U", uf)
        self.b_strike = self._btn("S", "Strikethrough", lambda: self._merge(strike=self.b_strike.isChecked()), True,
                                  None, sf)
        self.b_hi = self._btn("▌", "Highlight", lambda: self._merge(highlight=self.b_hi.isChecked()), True)
        for b in (self.b_bold, self.b_ital, self.b_under, self.b_strike, self.b_hi):
            row.addWidget(b)
        row.addSpacing(8)
        for b in (self._btn("•", "Bulleted list", lambda: self._list(QTextListFormat.ListDisc), shortcut="Ctrl+Shift+8"),
                  self._btn("1.", "Numbered list", lambda: self._list(QTextListFormat.ListDecimal),
                            shortcut="Ctrl+Shift+7"),
                  self._btn("⇤", "Outdent", lambda: self._indent(-1)),
                  self._btn("⇥", "Indent", lambda: self._indent(1)),
                  self._btn("—", "Horizontal line", self._rule)):
            row.addWidget(b)
        row.addSpacing(8)
        self.b_fold = self._btn("▾▸", "Fold / unfold the section the cursor is in", self.edit.toggle_fold_at_cursor,
                                shortcut="Ctrl+.")
        self.b_collapse = self._btn("Collapse all", "Fold every heading: only the headings show",
                                    lambda: self.edit.set_all_folds(True))
        self.b_expand = self._btn("Expand all", "Show every section", lambda: self.edit.set_all_folds(False))
        for b in (self.b_fold, self.b_collapse, self.b_expand):
            row.addWidget(b)
        row.addStretch()
        return w

    def _swatch(self, label: str, color: str | None) -> QToolButton:
        b = QToolButton()
        b.setText("A")
        b.setAutoRaise(True)
        b.setFixedSize(24, 24)
        shown = color or theme.TEXT
        border = theme.MUTED if color is None else theme.BORDER
        b.setStyleSheet(f"QToolButton {{ color: {shown}; font-weight: 700; border: 1px solid {border}; "
                        f"border-radius: 4px; background: {theme.BG}; }} QToolButton:hover {{ border-color: "
                        f"{theme.ACCENT}; }}")
        b.setToolTip(f"Text colour: {label}" + ("  (clears any pasted colour)" if color is None else ""))
        b.clicked.connect(lambda: self._color(color))
        return b

    def _toolbar2(self) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 4)
        row.setSpacing(4)
        lab = QLabel("Colour")
        lab.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
        row.addWidget(lab)
        self.swatches = [self._swatch(lbl, col) for lbl, col in SWATCHES]
        for b in self.swatches:
            row.addWidget(b)
        row.addWidget(self._btn("More…", "Pick any text colour", self._color_more))
        row.addSpacing(8)
        row.addWidget(self._btn("Make readable", "Strip colours, backgrounds and fonts (from pasted text) from the "
                                "selection, or the whole note if nothing is selected. Bold, italic, lists and "
                                "headings stay. Note: this also removes highlights", self._make_readable))
        row.addWidget(self._btn("✕ Clear formatting", "Reset the selection to plain body text", self._clear))
        row.addSpacing(8)
        self.keep_src = QCheckBox("Keep source formatting on paste")
        self.keep_src.setToolTip("Off: pasted text keeps bold / italic / lists / headings but takes the notes' own "
                                 "colours and font, so it's readable here. Ctrl+Shift+V always pastes plain text.")
        self.keep_src.setChecked(self.edit.keep_source_format)
        self.keep_src.toggled.connect(self._set_keep_source)
        row.addWidget(self.keep_src)
        self._shortcut("Ctrl+Shift+V", self.edit.paste_plain)
        row.addStretch()
        return w

    # ----- formatting -----
    def _merge(self, bold=None, italic=None, underline=None, strike=None, size=None, highlight=None):
        fmt = QTextCharFormat()
        if bold is not None:
            fmt.setFontWeight(QFont.Bold if bold else QFont.Normal)
        if italic is not None:
            fmt.setFontItalic(italic)
        if underline is not None:
            fmt.setFontUnderline(underline)
        if strike is not None:
            fmt.setFontStrikeOut(strike)
        if size is not None:
            fmt.setFontPointSize(size)
        if highlight is not None:
            if highlight:
                fmt.setBackground(QBrush(QColor(HIGHLIGHT)))
            else:
                fmt.clearBackground()
        self._apply_char(fmt)

    def _apply_char(self, fmt: QTextCharFormat):
        cur = self.edit.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor)
        cur.mergeCharFormat(fmt)
        self.edit.mergeCurrentCharFormat(fmt)
        self.edit.setFocus()

    def _color(self, color: str | None):
        """Set the text colour of the selection (or word / what you type next). None = theme default."""
        if color is not None:
            fmt = QTextCharFormat()
            fmt.setForeground(QBrush(QColor(color)))
            self._apply_char(fmt)
            return
        cur = self.edit.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor)
        self._strip_props(cur, lambda f: f.clearForeground())
        f = self.edit.currentCharFormat()
        f.clearForeground()
        self.edit.setCurrentCharFormat(f)
        self.edit.setFocus()

    def _strip_props(self, cur: QTextCursor, fn):
        """Apply fn to the char format of each fragment in the cursor's selection (setCharFormat, not merge,
        because merging can't remove a property)."""
        doc = self.edit.document()
        a, b = cur.selectionStart(), cur.selectionEnd()
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        block = doc.findBlock(a)
        while block.isValid() and block.position() <= b:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                s, e = max(frag.position(), a), min(frag.position() + frag.length(), b)
                if s < e:
                    f = QTextCharFormat(frag.charFormat())
                    fn(f)
                    c = QTextCursor(doc)
                    c.setPosition(s)
                    c.setPosition(e, QTextCursor.KeepAnchor)
                    c.setCharFormat(f)
                it += 1
            block = block.next()
        edit.endEditBlock()

    def _color_more(self):
        c = QColorDialog.getColor(QColor(theme.TEXT), self, "Text colour")
        if c.isValid():
            self._color(c.name())

    def _make_readable(self):
        cur = self.edit.textCursor()
        doc = self.edit.document()
        if cur.hasSelection():
            clean_range(doc, cur.selectionStart(), cur.selectionEnd())
        else:
            clean_range(doc)
        self.edit.setFocus()

    def _set_keep_source(self, on: bool):
        self.edit.keep_source_format = bool(on)
        try:
            layout_settings().setValue(KEEP_SOURCE_KEY, "true" if on else "false")
        except Exception:  # noqa: BLE001
            pass

    def _set_block(self, level: int):
        cur = self.edit.textCursor()
        cur.beginEditBlock()
        bf = cur.blockFormat()
        bf.setHeadingLevel(level)
        cur.setBlockFormat(bf)
        sel = QTextCursor(cur)
        sel.select(QTextCursor.BlockUnderCursor)
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Bold if level else QFont.Normal)
        fmt.setFontPointSize(HEADING_PT.get(level, BODY_PT))
        sel.mergeCharFormat(fmt)
        self.edit.mergeCurrentCharFormat(fmt)
        cur.endEditBlock()
        if level == 0 and cur.block().userState() == 1:
            cur.block().setUserState(-1)
        self.edit.apply_folds()
        self.edit.setFocus()

    def _list(self, style):
        cur = self.edit.textCursor()
        lst = cur.currentList()
        if lst is not None and lst.format().style() == style:
            # toggle off: take the paragraph(s) out of the list
            cur.beginEditBlock()
            for i in reversed(range(lst.count())):
                b = lst.item(i)
                if cur.selectionStart() <= b.position() + b.length() and b.position() <= max(cur.selectionEnd(), cur.position()):
                    lst.remove(b)
                    c2 = QTextCursor(b)
                    bf = c2.blockFormat()
                    bf.setIndent(0)
                    c2.setBlockFormat(bf)
            cur.endEditBlock()
        else:
            fmt = QTextListFormat()
            fmt.setStyle(style)
            fmt.setIndent((lst.format().indent() if lst else 0) or 1)
            cur.createList(fmt)
        self.edit.setFocus()

    def _indent(self, d: int):
        cur = self.edit.textCursor()
        lst = cur.currentList()
        if lst is not None:
            fmt = lst.format()
            fmt.setIndent(max(1, fmt.indent() + d))
            nested = {1: QTextListFormat.ListDisc, 2: QTextListFormat.ListCircle, 3: QTextListFormat.ListSquare}
            if fmt.style() in nested.values():
                fmt.setStyle(nested.get(min(fmt.indent(), 3)))
            cur.createList(fmt) if d > 0 else lst.setFormat(fmt)
        else:
            bf = cur.blockFormat()
            bf.setIndent(max(0, bf.indent() + d))
            cur.setBlockFormat(bf)
        self.edit.setFocus()

    def _rule(self):
        self.edit.textCursor().insertHtml("<hr/><p></p>")
        self.edit.setFocus()

    def _clear(self):
        cur = self.edit.textCursor()
        if cur.hasSelection():
            cur.setCharFormat(QTextCharFormat())
        self.edit.setCurrentCharFormat(QTextCharFormat())

    def _sync(self, *_):
        f = self.edit.currentCharFormat()
        for b, on in ((self.b_bold, f.fontWeight() >= QFont.Bold), (self.b_ital, f.fontItalic()),
                      (self.b_under, f.fontUnderline()), (self.b_strike, f.fontStrikeOut()),
                      (self.b_hi, f.background().style() != Qt.NoBrush)):
            b.setChecked(bool(on))
        pt = f.fontPointSize() or BODY_PT
        self.size.setCurrentText(str(int(round(pt))))
        lvl = self.edit.textCursor().blockFormat().headingLevel()
        self.block.setCurrentText(next((k for k, v in BLOCKS.items() if v == lvl), "Body"))

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if obj is self.edit and ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Tab, Qt.Key_Backtab) \
                and self.edit.textCursor().currentList() is not None:
            self._indent(-1 if ev.key() == Qt.Key_Backtab or ev.modifiers() & Qt.ShiftModifier else 1)
            return True
        return super().eventFilter(obj, ev)

    # ----- questions -----
    def _scan_questions(self):
        self.questions.set_note_questions(note_questions(self.edit.toPlainText()))

    def _jump_to_block(self, n):
        if n is None:
            return
        b = self.edit.document().findBlockByNumber(int(n))
        if b.isValid():
            c = QTextCursor(b)
            c.movePosition(QTextCursor.EndOfBlock)
            self.edit.setTextCursor(c)      # opens a folded section if needed
            self.edit.ensureCursorVisible()
            self.edit.setFocus()

    # ----- data -----
    def set_company(self, cik: str | None, body: dict | None):
        """Saves any pending edit to the company it belongs to, then shows this company's notes."""
        self.flush()
        self.cik = cik
        self.set_data(body)

    def set_data(self, body: dict | None):
        body = body if isinstance(body, dict) else {}
        self._loading = True
        self.edit.setHtml(body.get("html") or "")
        self.edit.restore_folds(body.get("collapsed"))
        self.questions.set_questions(body.get("questions"))
        self._scan_questions()
        self._loading = False
        self._timer.stop()
        u = body.get("updated")
        self.status.setText(f"Last saved {u}." if u else "Saved automatically as you type.")

    def body(self) -> dict:
        from datetime import datetime
        when = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.status.setText(f"Saved {when}.")
        qs = self.questions.questions()
        text = self.edit.toPlainText()
        if qs:   # exports / AI prompts read "text": include the questions there too
            text = (text.rstrip() + "\n\n" if text.strip() else "") + "Open questions:\n" + "\n".join(
                f"- [{'x' if q['done'] else ' '}] {q['text']}" for q in qs)
        return {"html": self.edit.toHtml(), "text": text, "updated": when, "questions": qs,
                "collapsed": self.edit.collapsed_titles()}

    def _dirty(self):
        if not self._loading:
            self._timer.start()

    def _save(self):
        if self.store is not None and self.cik:
            self.store.save_assumptions(self.cik, "notes", self.body())

    def flush(self):
        """Save now if a save is pending (switching company or closing)."""
        if self._timer.isActive():
            self._timer.stop()
            self._save()
