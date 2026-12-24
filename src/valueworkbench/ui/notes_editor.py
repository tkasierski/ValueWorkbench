"""The rich-text editor behind the NOTES tab.

- Headings fold: click the ▾ / ▸ in the left gutter (or Ctrl+. in the section) to hide or show
  everything down to the next heading of the same or a higher level. Folding only hides blocks
  on screen (QTextBlock.setVisible); the text stays in the document, in toHtml() and toPlainText().
- Pasting from web pages / Word keeps structure (bold, italic, lists, headings, links, tables) but
  drops the source's text colour, background and font family/size, so it is readable on the dark
  theme. `keep_source_format = True` pastes as-is; Ctrl+Shift+V pastes plain text.
"""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFormat, QTextTable)
from PySide6.QtWidgets import QApplication, QTextEdit, QWidget

from . import theme

HEADING_PT = {1: 20, 2: 16, 3: 14}
BODY_PT = 12
COLLAPSED = 1          # QTextBlock.userState() of a folded heading
GUTTER = 20

P = QTextFormat.Property
_CHAR_STRIP = [P.ForegroundBrush, P.BackgroundBrush, P.FontFamilies, P.FontFamily, P.FontStyleHint,
               P.FontStyleStrategy, P.FontPointSize, P.FontPixelSize, P.FontSizeAdjustment, P.TextUnderlineColor,
               P.TextOutline, P.FontLetterSpacing, P.FontLetterSpacingType, P.FontWordSpacing, P.FontStretch,
               P.FontCapitalization]
_BLOCK_STRIP = [P.BackgroundBrush, P.ForegroundBrush, P.LineHeight, P.LineHeightType]


def clean_char_format(fmt: QTextCharFormat) -> QTextCharFormat:
    """Same formatting minus colours, backgrounds and fonts; bold/italic/underline/strike/links stay."""
    out = QTextCharFormat(fmt)
    for p in _CHAR_STRIP:
        out.clearProperty(p)
    return out


def _clean_tables(frame):
    for child in frame.childFrames():
        if isinstance(child, QTextTable):
            tf = child.format()
            tf.clearBackground()
            tf.setBorderBrush(QBrush(QColor(theme.BORDER)))
            child.setFormat(tf)
            for r in range(child.rows()):
                for c in range(child.columns()):
                    cell = child.cellAt(r, c)
                    cf = cell.format()
                    cf.clearBackground()
                    cf.clearForeground()
                    cell.setFormat(cf)
        else:
            ff = child.frameFormat()
            ff.clearBackground()
            child.setFrameFormat(ff)
        _clean_tables(child)


def clean_range(doc: QTextDocument, start: int = 0, end: int | None = None):
    """Strip colours / backgrounds / fonts in [start, end) of doc (whole doc by default). Headings are
    re-sized to the notes' heading sizes so they still read as headings."""
    end = doc.characterCount() - 1 if end is None else end
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    block = doc.findBlock(start)
    while block.isValid() and block.position() <= end:
        bf = QTextBlockFormat(block.blockFormat())
        for p in _BLOCK_STRIP:
            bf.clearProperty(p)
        lvl = min(bf.headingLevel(), 3)
        bf.setHeadingLevel(lvl)
        bc = QTextCursor(block)
        bc.setBlockFormat(bf)
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            a, b = max(frag.position(), start), min(frag.position() + frag.length(), end)
            if a < b:
                f = clean_char_format(frag.charFormat())
                if lvl:
                    f.setFontWeight(QFont.Bold)
                    f.setFontPointSize(HEADING_PT[lvl])
                c = QTextCursor(doc)
                c.setPosition(a)
                c.setPosition(b, QTextCursor.KeepAnchor)
                c.setCharFormat(f)
            it += 1
        bcf = clean_char_format(block.charFormat())
        bc.setBlockCharFormat(bcf)
        block = block.next()
    if start == 0 and end >= doc.characterCount() - 1:
        _clean_tables(doc.rootFrame())
    cur.endEditBlock()


def readable_fragment(html: str, default_font: QFont | None = None):
    """Pasted HTML -> a QTextDocumentFragment with structure kept and colours/fonts dropped."""
    doc = QTextDocument()
    if default_font is not None:
        doc.setDefaultFont(default_font)
    doc.setHtml(html)
    clean_range(doc)
    cur = QTextCursor(doc)
    cur.select(QTextCursor.Document)
    return cur.selection()


class _Gutter(QWidget):
    def __init__(self, edit: "NotesEdit"):
        super().__init__(edit)
        self.edit = edit
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click ▾ / ▸ beside a heading to hide or show its section  (Ctrl+.)")

    def sizeHint(self):
        return QSize(GUTTER, 0)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        p.setPen(QColor(theme.MUTED))
        for block, top, h in self.edit.visible_headings():
            collapsed = block.userState() == COLLAPSED
            p.setPen(QColor(theme.AMBER if collapsed else theme.FAINT))
            first = block.layout().lineAt(0) if block.layout().lineCount() else None
            lh = int(first.height()) if first is not None else h
            p.drawText(QRect(0, top, GUTTER, lh), Qt.AlignCenter, "▸" if collapsed else "▾")

    def mousePressEvent(self, ev):
        y = int(ev.position().y())
        for block, top, h in self.edit.visible_headings():
            if top <= y < top + max(h, 1):
                self.edit.toggle_fold(block)
                return
        super().mousePressEvent(ev)


class NotesEdit(QTextEdit):
    folds_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keep_source_format = False
        self._folding = False
        self.gutter = _Gutter(self)
        self.setViewportMargins(GUTTER, 0, 0, 0)
        self._fold_timer = QTimer(self)
        self._fold_timer.setSingleShot(True)
        self._fold_timer.setInterval(0)
        self._fold_timer.timeout.connect(self.apply_folds)
        self.document().contentsChanged.connect(self._fold_timer.start)
        self.document().documentLayout().update.connect(lambda *_: self.gutter.update())
        self.verticalScrollBar().valueChanged.connect(lambda *_: self.gutter.update())
        self.cursorPositionChanged.connect(self._reveal_cursor)

    # ----- geometry -----
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        cr = self.contentsRect()
        self.gutter.setGeometry(QRect(cr.left(), cr.top(), GUTTER, cr.height()))

    def visible_headings(self):
        """(block, top y in viewport coords, height) for headings on screen."""
        doc, lay = self.document(), self.document().documentLayout()
        dy = self.verticalScrollBar().value()
        vh = self.viewport().height()
        out = []
        b = doc.begin()
        while b.isValid():
            if b.isVisible() and b.blockFormat().headingLevel() > 0:
                r = lay.blockBoundingRect(b)
                top = int(r.top()) - dy
                if top > vh:
                    break
                if top + r.height() >= 0:
                    out.append((b, top, int(r.height())))
            b = b.next()
        return out

    # ----- folding -----
    def headings(self):
        b = self.document().begin()
        while b.isValid():
            if b.blockFormat().headingLevel() > 0:
                yield b
            b = b.next()

    def toggle_fold(self, block, collapsed: bool | None = None):
        if block.blockFormat().headingLevel() <= 0:
            return
        if collapsed is None:
            collapsed = block.userState() != COLLAPSED
        block.setUserState(COLLAPSED if collapsed else -1)
        self.apply_folds()
        self.folds_changed.emit()

    def set_all_folds(self, collapsed: bool):
        for h in self.headings():
            h.setUserState(COLLAPSED if collapsed else -1)
        self.apply_folds()
        self.folds_changed.emit()

    def toggle_fold_at_cursor(self):
        """Fold/unfold the section the cursor is in (its nearest heading)."""
        b = self.textCursor().block()
        while b.isValid() and b.blockFormat().headingLevel() <= 0:
            b = b.previous()
        if b.isValid():
            self.toggle_fold(b)
            if b.userState() == COLLAPSED:
                c = QTextCursor(b)
                c.movePosition(QTextCursor.EndOfBlock)
                self.setTextCursor(c)

    def collapsed_titles(self) -> list[str]:
        return [h.text().strip() for h in self.headings() if h.userState() == COLLAPSED]

    def restore_folds(self, titles):
        want = {str(t).strip() for t in (titles or [])}
        for h in self.headings():
            h.setUserState(COLLAPSED if h.text().strip() in want else -1)
        self.apply_folds()

    @staticmethod
    def _in_table(block) -> bool:
        return QTextCursor(block).currentTable() is not None

    def apply_folds(self):
        if self._folding:
            return
        self._folding = True
        try:
            doc = self.document()
            changed = False
            hide_level = None
            b = doc.begin()
            while b.isValid():
                lvl = b.blockFormat().headingLevel()
                if hide_level is not None and (lvl <= 0 or lvl > hide_level) and not self._in_table(b):
                    vis = False
                else:
                    vis = True
                    if lvl > 0:
                        hide_level = lvl if b.userState() == COLLAPSED else None
                if b.isVisible() != vis:
                    b.setVisible(vis)
                    changed = True
                b = b.next()
            if changed:
                doc.markContentsDirty(0, doc.characterCount())
                self.viewport().update()
            self.gutter.update()
        finally:
            self._folding = False

    def _reveal_cursor(self):
        """Typing or moving into a hidden section opens it, so you never edit text you can't see."""
        b = self.textCursor().block()
        if b.isVisible() or self._folding:
            return
        limit = 99
        p = b.previous()
        opened = False
        while p.isValid():
            lvl = p.blockFormat().headingLevel()
            if 0 < lvl < limit:
                if p.userState() == COLLAPSED:
                    p.setUserState(-1)
                    opened = True
                limit = lvl
                if lvl == 1:
                    break
            p = p.previous()
        if opened:
            self.apply_folds()
            self.folds_changed.emit()

    def keyPressEvent(self, ev):
        # Enter at the end of a heading starts a normal paragraph, not another heading.
        cur = self.textCursor()
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and not ev.modifiers() & Qt.ShiftModifier \
                and cur.block().blockFormat().headingLevel() > 0 and cur.atBlockEnd() and not cur.hasSelection():
            if cur.block().userState() == COLLAPSED:
                self.toggle_fold(cur.block(), False)
            bf = QTextBlockFormat(cur.blockFormat())
            bf.setHeadingLevel(0)
            cf = QTextCharFormat()
            cf.setFontWeight(QFont.Normal)
            cf.setFontPointSize(BODY_PT)
            cur.insertBlock(bf, cf)
            self.setTextCursor(cur)
            self.ensureCursorVisible()
            return
        super().keyPressEvent(ev)

    # ----- painting: a "⋯ N lines hidden" hint after folded headings -----
    def paintEvent(self, ev):
        super().paintEvent(ev)
        lay = self.document().documentLayout()
        dy = self.verticalScrollBar().value()
        dx = self.horizontalScrollBar().value()
        p = QPainter(self.viewport())
        f = QFont(self.font())
        f.setPointSize(10)
        p.setFont(f)
        p.setPen(QColor(theme.FAINT))
        for b, top, _h in self.visible_headings():
            if b.userState() != COLLAPSED or not b.layout().lineCount():
                continue
            n = self._hidden_count(b)
            line = b.layout().lineAt(b.layout().lineCount() - 1)
            r = lay.blockBoundingRect(b)
            x = int(r.left() + line.naturalTextRect().right()) - dx + 12
            y = top + int(line.y())
            p.drawText(QRect(x, y, 400, int(line.height())), Qt.AlignVCenter | Qt.AlignLeft,
                       f"⋯  {n} line{'s' if n != 1 else ''} hidden")
        p.end()

    @staticmethod
    def _hidden_count(block) -> int:
        n, b = 0, block.next()
        while b.isValid() and not b.isVisible():
            n += 1
            b = b.next()
        return n

    # ----- paste -----
    def insertFromMimeData(self, src):
        if self.keep_source_format or not src.hasHtml():
            return super().insertFromMimeData(src)
        frag = readable_fragment(src.html(), self.document().defaultFont())
        cur = self.textCursor()
        cur.insertFragment(frag)
        self.setTextCursor(cur)
        self.ensureCursorVisible()

    def paste_plain(self):
        text = QApplication.clipboard().text()
        if text:
            self.insertPlainText(text)
            self.ensureCursorVisible()

    def contextMenuEvent(self, ev):
        menu = self.createStandardContextMenu(ev.pos())
        act = menu.addAction("Paste as plain text\tCtrl+Shift+V", self.paste_plain)
        act.setEnabled(bool(QApplication.clipboard().text()))
        menu.exec(ev.globalPos())
