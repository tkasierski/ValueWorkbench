"""NOTES tab: free-form notes per company, with basic formatting. Saved as you type."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QFont, QKeySequence, QTextCharFormat, QTextCursor, QTextListFormat
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QTextEdit, QToolButton, QWidget

from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

SIZES = [10, 11, 12, 13, 14, 16, 18, 20, 24, 28]
BLOCKS = {"Body": 0, "Heading 1": 1, "Heading 2": 2, "Heading 3": 3}
HEADING_PT = {1: 20, 2: 16, 3: 14}
HIGHLIGHT = "#5a4a14"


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

        c, lay = card()
        self.edit = QTextEdit()
        self.edit.setAcceptRichText(True)
        self.edit.setPlaceholderText("What you're seeing in this company. Ctrl+B / I / U, Ctrl+Shift+8 bullets, "
                                     "Ctrl+Shift+7 numbering, Tab / Shift+Tab to indent a list.")
        f = self.edit.font()
        f.setPointSize(12)
        self.edit.document().setDefaultFont(f)
        self.edit.setStyleSheet(f"QTextEdit {{ background: {theme.PANEL}; color: {theme.TEXT}; border: 1px solid "
                                f"{theme.BORDER}; border-radius: 8px; padding: 10px; }}")
        self.edit.textChanged.connect(self._dirty)
        self.edit.installEventFilter(self)
        self.edit.currentCharFormatChanged.connect(self._sync)
        self.edit.cursorPositionChanged.connect(self._sync)
        lay.addWidget(self._toolbar())
        lay.addWidget(self.edit, 1)
        self.status = grid.note("")
        lay.addWidget(self.status)
        self.add_panel("notes", "NOTES  ·  THIS COMPANY", c, Qt.LeftDockWidgetArea)
        self.finish_layout()

    # ----- toolbar -----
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
            a = QAction(self)
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            a.triggered.connect(lambda: (b.toggle() if checkable else None, slot()))
            self.edit.addAction(a)
        return b

    def _toolbar(self) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 4)
        self.block = QComboBox()
        self.block.addItems(list(BLOCKS))
        self.block.activated.connect(lambda _i: self._set_block(BLOCKS[self.block.currentText()]))
        row.addWidget(self.block)
        self.size = QComboBox()
        self.size.addItems([str(s) for s in SIZES])
        self.size.setCurrentText("12")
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
        row.addSpacing(10)
        for b in (self._btn("•", "Bulleted list", lambda: self._list(QTextListFormat.ListDisc), shortcut="Ctrl+Shift+8"),
                  self._btn("1.", "Numbered list", lambda: self._list(QTextListFormat.ListDecimal),
                            shortcut="Ctrl+Shift+7"),
                  self._btn("⇤", "Outdent", lambda: self._indent(-1)),
                  self._btn("⇥", "Indent", lambda: self._indent(1)),
                  self._btn("—", "Horizontal line", self._rule),
                  self._btn("✕", "Clear formatting", self._clear)):
            row.addWidget(b)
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
                fmt.setBackground(grid.QBrush(grid.QColor(HIGHLIGHT)))
            else:
                fmt.clearBackground()
        cur = self.edit.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.WordUnderCursor)
        cur.mergeCharFormat(fmt)
        self.edit.mergeCurrentCharFormat(fmt)
        self.edit.setFocus()

    def _set_block(self, level: int):
        cur = self.edit.textCursor()
        cur.beginEditBlock()
        bf = cur.blockFormat()
        bf.setHeadingLevel(level)
        cur.setBlockFormat(bf)
        cur.select(QTextCursor.BlockUnderCursor)
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Bold if level else QFont.Normal)
        fmt.setFontPointSize(HEADING_PT.get(level, 12))
        cur.mergeCharFormat(fmt)
        cur.endEditBlock()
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
        pt = f.fontPointSize() or 12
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

    # ----- data -----
    def set_company(self, cik: str | None, body: dict | None):
        """Saves any pending edit to the company it belongs to, then shows this company's notes."""
        self.flush()
        self.cik = cik
        self.set_data(body)

    def set_data(self, body: dict | None):
        self._loading = True
        self.edit.setHtml((body or {}).get("html", ""))
        self._loading = False
        u = (body or {}).get("updated")
        self.status.setText(f"Last saved {u}." if u else "Saved automatically as you type.")

    def body(self) -> dict:
        from datetime import datetime
        when = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.status.setText(f"Saved {when}.")
        return {"html": self.edit.toHtml(), "text": self.edit.toPlainText(), "updated": when}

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
