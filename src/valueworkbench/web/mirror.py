"""Mirror the desktop window into a browser.

The server runs the real ValueWorkbench window without a screen (Qt's "offscreen" platform). This
module walks its widgets and describes them as plain data: labels, tables, inputs, panels, menus,
dialogs. The browser draws those as HTML and sends back what you tap or type, which is applied to
the real widget. So both versions run the same code, and a tab added to the desktop app shows up in
the browser with nothing extra to write, as long as it uses ordinary Qt widgets and layouts.

Everything here runs on Qt's main thread. `Mirror.send` is called with each message for the browser;
`Mirror.handle` takes one message from it.

Node format: {id: {"t": type, ...}}. Only nodes that changed since the last message are sent.
"""
from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QObject, QPoint, QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QContextMenuEvent, QKeyEvent, QMouseEvent, QPixmap, QRegion, QTextCursor
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog,
    QDockWidget, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QListWidget, QMainWindow,
    QMenu, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSplitter, QStackedWidget, QStatusBar,
    QTabBar, QTableWidget, QTabWidget, QTextEdit, QToolButton, QTreeWidget, QWidget,
)
from shiboken6 import isValid

MAX = 16777215
CSS_OK = {"color", "background", "background-color", "border", "border-color", "border-bottom", "border-top",
          "border-radius", "padding", "padding-top", "margin-top", "font-weight", "font-size", "letter-spacing",
          "font-style"}
_TAG = re.compile(r"<(?:[a-zA-Z][a-zA-Z0-9]*)(?:\s[^<>]*)?/?>")      # same idea as Qt's own "is this rich text?" test
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")


def css_decls(text: str) -> str:
    """Qt style declarations -> the subset that means the same in CSS."""
    out = []
    for part in text.split(";"):
        k, _, v = part.partition(":")
        k, v = k.strip().lower(), v.strip()
        if k in CSS_OK and v and "url" not in v and "qt" not in v.lower():
            out.append(f"{k}:{v}")
    return ";".join(out)


def css_of(w: QWidget) -> tuple[str, str]:
    """(own style, style when checked) from the widget's own style sheet."""
    ss = w.styleSheet()
    if not ss:
        return "", ""
    if "{" not in ss:
        return css_decls(ss), ""
    base, checked = "", ""
    names = {c.__name__ for c in type(w).__mro__}
    for sel, body in _RULE.findall(ss):
        for s in sel.split(","):
            s = s.strip()
            name, _, pseudo = s.partition(":")
            hit = name.lstrip("#") == w.objectName() if name.startswith("#") else name in names
            if not hit or "::" in s:
                continue
            if not pseudo:
                base = css_decls(body)
            elif pseudo == "checked":
                checked = css_decls(body)
    return base, checked


def is_painted(w: QWidget) -> bool:
    """A chart: a widget that draws itself in Python and holds nothing else."""
    for c in type(w).__mro__:
        if c is QWidget:
            return False
        if "paintEvent" in c.__dict__ and c.__module__.startswith("valueworkbench"):
            return True
    return False


def rich(label: QLabel, text: str) -> bool:
    f = label.textFormat()
    return f == Qt.RichText or (f == Qt.AutoText and bool(_TAG.search(text)))


def split_rects(rects: list) -> object:
    """Dock rectangles -> nested rows and columns. rects: [(key, x, y, w, h)].

    Finds a straight cut that no panel crosses, splits there, and repeats. Panels always tile
    their page, so there is always a cut; the fallback just stacks them."""
    if len(rects) == 1:
        return rects[0][0]
    for axis, name in ((0, "r"), (1, "c")):
        rs = sorted(rects, key=lambda r: r[1 + axis])
        groups, cur, end = [], [], None
        for r in rs:
            a, b = r[1 + axis], r[1 + axis] + r[3 + axis]
            if cur and a >= end - 3:
                groups.append(cur)
                cur = []
                end = None
            cur.append(r)
            end = b if end is None else max(end, b)
        groups.append(cur)
        if len(groups) > 1:
            sizes = [max(r[1 + axis] + r[3 + axis] for r in g) - min(r[1 + axis] for r in g) for g in groups]
            return [name, [[s, split_rects(g)] for s, g in zip(sizes, groups)]]
    return ["c", [[r[4], r[0]] for r in sorted(rects, key=lambda r: (r[2], r[1]))]]


class Mirror(QObject):
    def __init__(self, window: QMainWindow, send):
        super().__init__()
        self.win, self.send = window, send
        self.widgets: dict[int, QWidget] = {}
        self.sent: dict[int, str] = {}
        self.sent_root = None
        self.tree_rows: dict[int, list] = {}
        self.images: OrderedDict[str, bytes] = OrderedDict()   # content hash -> PNG, served at /img/<hash>
        self.sizes: dict[int, tuple[int, int]] = {}            # chart id -> size the browser shows it at
        self.chart_state: dict[int, tuple] = {}
        self.dirty: set[int] = set()
        self.html_echo: dict[int, str] = {}                    # notes text as last typed in the browser
        self.html_cache: dict[int, str] = {}
        self.seq = 0
        self._next = 1
        self._rendering = False
        self.clients = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._hot = 0

    # ----- ids -----
    def wid(self, w: QWidget) -> int:
        i = w.property("_mid")
        if not i:
            i = self._next
            self._next += 1
            w.setProperty("_mid", i)
        self.widgets[i] = w
        return i

    def get(self, i) -> QWidget | None:
        w = self.widgets.get(i)
        return w if w is not None and isValid(w) else None

    # ----- when to look -----
    def poke(self, ticks: int = 14):
        """Look now, then often for a couple of seconds (typing timers and fetches land late)."""
        self._hot = max(self._hot, ticks)
        if self.clients:
            self.timer.start(20)

    def _tick(self):
        self.flush()
        self._hot = max(0, self._hot - 1)
        if not self.clients:
            self.timer.stop()
        else:
            self.timer.start(160 if self._hot or self._busy() else 900)

    def _busy(self) -> bool:
        for name in ("_thread", "_mthread", "_pthread"):
            t = getattr(self.win, name, None)
            try:
                if t is not None and isValid(t) and t.isRunning():
                    return True
            except RuntimeError:
                pass
        return False

    def flush(self, full: bool = False):
        import json
        if self._rendering:
            return
        self.after_action()
        nodes, root = self.snapshot()
        enc = {i: json.dumps(n, separators=(",", ":"), ensure_ascii=False) for i, n in nodes.items()}
        if full:
            self.sent, self.sent_root = {}, None
        changed = {i: nodes[i] for i, s in enc.items() if self.sent.get(i) != s}
        gone = [i for i in self.sent if i not in enc]
        if changed or gone or root != self.sent_root or full:
            msg = {"k": "p", "n": changed, "x": gone, "root": root, "seq": self.seq}
            if full:
                msg["full"] = 1
            self.send(msg)
        elif self._acked != self.seq:
            self.send({"k": "a", "seq": self.seq})
        self._acked = self.seq
        self.sent, self.sent_root = enc, root
        for i in [i for i in self.widgets if i not in enc]:
            w = self.widgets[i]
            if not isValid(w):
                del self.widgets[i]

    _acked = 0

    def after_action(self):
        """Hook: hand finished exports to the browser (set in dialogs.install)."""

    def full_state(self) -> None:
        self.flush(full=True)

    # ----- describing widgets -----
    def snapshot(self) -> tuple[dict, dict]:
        nodes: dict[int, dict] = {}
        self._nodes = nodes
        main = self.node(self.win)
        tops = []
        for w in QApplication.topLevelWidgets():
            if w is self.win or not w.isVisible() or type(w).__name__ in ("QTipLabel", "QComboBoxPrivateContainer"):
                continue
            if isinstance(w, QMenu):
                i = self.wid(w)
                nodes[i] = {"t": "menu", "a": [[a.text().replace("&", ""), int(a.isEnabled()), int(a.isSeparator()),
                                                (1 + int(a.isChecked())) if a.isCheckable() else 0]
                                               for a in w.actions() if a.isVisible()]}
                tops.append(i)
            elif w.parent() is None or w.isWindow():
                i = self.wid(w)
                inner = self.node(w, top=True)
                kind = "dlg" if isinstance(w, QDialog) else "win"
                nodes[-i] = {"t": kind, "ti": w.windowTitle(), "c": inner, "id": i,
                             "modal": int(w.isModal()), **(w.property("vwbExtra") or {})}
                tops.append(-i)
        # dialogs above windows, menus on top
        order = {"win": 0, "dlg": 1, "menu": 2}
        tops.sort(key=lambda i: order[nodes[i]["t"]])
        return nodes, {"main": main, "tops": tops, "title": self.win.windowTitle()}

    def node(self, w: QWidget, top: bool = False) -> int:
        """Describe w (and what it holds) and return its id. Pure wrappers are skipped."""
        while True:
            if isinstance(w, QScrollArea) and w.widget() is not None:
                w = w.widget()
            elif isinstance(w, QStackedWidget) and w.currentWidget() is not None:
                w = w.currentWidget()
            else:
                break
        i = self.wid(w)
        n: dict = {}
        base, checked = css_of(w)
        if base:
            n["s"] = base
        if checked:
            n["sc"] = checked
        if w.objectName() and not w.objectName().startswith("qt_"):
            n["o"] = w.objectName()
        if not w.isEnabled():
            n["d"] = 1
        if w.toolTip():
            n["tip"] = w.toolTip()
        self._nodes[i] = n
        self._describe(w, i, n)
        return i

    def _describe(self, w, i, n):
        if isinstance(w, QMainWindow):
            self._docked(w, n)
        elif isinstance(w, QTableWidget):
            self._table(w, n)
        elif isinstance(w, QTreeWidget):
            self._tree(w, i, n)
        elif isinstance(w, QListWidget):
            self._list(w, n)
        elif isinstance(w, QLabel):
            self._label(w, n)
        elif isinstance(w, (QCheckBox, QRadioButton)):
            n.update(t="chk", x=w.text().replace("&", ""), v=int(w.isChecked()))
        elif isinstance(w, QAbstractButton):
            n.update(t="btn", x=w.text().replace("&&", "\0").replace("&", "").replace("\0", "&"))
            if w.isCheckable():
                n["v"] = int(w.isChecked())
            if isinstance(w, QToolButton):
                n["tb"] = 1
            f = w.font()
            fx = ("b" if f.bold() and isinstance(w, QToolButton) else "") + ("i" if f.italic() else "") + \
                 ("u" if f.underline() else "") + ("s" if f.strikeOut() else "")
            if fx:
                n["fx"] = fx
        elif isinstance(w, QComboBox):
            n.update(t="cb", v=w.currentIndex(), it=[w.itemText(k) for k in range(w.count())])
            if w.isEditable():
                n["e"] = w.currentText()
        elif isinstance(w, QAbstractSpinBox):
            n.update(t="sp", v=w.text(), n=1)
            if w.isReadOnly():
                n["ro"] = 1
        elif isinstance(w, QLineEdit):
            n.update(t="in", v=w.text(), ph=w.placeholderText())
            if w.isReadOnly():
                n["ro"] = 1
            if w.echoMode() == QLineEdit.Password:
                n["pw"] = 1
            if w.property("vwbColor"):
                n["col"] = 1
        elif isinstance(w, QPlainTextEdit):
            n.update(t="ta", v=w.toPlainText(), ph=w.placeholderText(), h=w.height())
            if w.isReadOnly():
                n["ro"] = 1
            if w.font().fixedPitch() or w.font().styleHint() == w.font().StyleHint.Monospace:
                n["m"] = 1
        elif isinstance(w, QTextEdit):
            self._rich(w, i, n)
        elif isinstance(w, QTabWidget):
            n.update(t="tabs", v=w.currentIndex(), it=[w.tabText(k).replace("&", "") for k in range(w.count())],
                     c=self.node(w.currentWidget()) if w.currentWidget() else None)
        elif isinstance(w, QSplitter):
            sizes = w.sizes()
            n.update(t="split", dir="r" if w.orientation() == Qt.Horizontal else "c",
                     c=[[sizes[k] or 1, self.node(w.widget(k))] for k in range(w.count())
                        if not w.widget(k).isHidden()])
        elif isinstance(w, QStatusBar):
            n.update(t="status", x=w.currentMessage())
        elif is_painted(w):
            self._chart(w, i, n)
        elif w.layout() is not None:
            n.update(t="box", L=self._layout(w.layout()))
            if w.property("flow"):           # a long form the browser may lay out in two columns
                n["flow"] = 1
        else:
            kids = [c for c in w.children() if isinstance(c, QWidget) and not c.isHidden() and not c.isWindow()]
            n.update(t="box", L=["v", 0, [{"w": self.node(c)} for c in kids]])
        if w.minimumWidth() == w.maximumWidth() and w.maximumWidth() < 260:
            n["fw"] = w.maximumWidth()

    def _layout(self, lay: QLayout):
        items = []
        if isinstance(lay, QFormLayout):
            for r in range(lay.rowCount()):
                row = {}
                for key, role in (("l", QFormLayout.LabelRole), ("f", QFormLayout.FieldRole),
                                  ("sp", QFormLayout.SpanningRole)):
                    it = lay.itemAt(r, role)
                    d = self._item(it) if it is not None else None
                    if d:
                        row[key] = d
                if row and (set(row) - {"l"} or "w" in row.get("l", {})):
                    items.append(row)
            return ["form", lay.verticalSpacing(), items]
        if isinstance(lay, QGridLayout):
            for k in range(lay.count()):
                d = self._item(lay.itemAt(k))
                if d:
                    r, c, rs, cs = lay.getItemPosition(k)
                    d["g"] = [r, c, rs, cs]
                    items.append(d)
            return ["grid", lay.horizontalSpacing(), items, [lay.columnStretch(c) for c in range(lay.columnCount())]]
        horizontal = isinstance(lay, QHBoxLayout) or getattr(lay, "direction", lambda: None)() in (
            lay.Direction.LeftToRight, lay.Direction.RightToLeft) if hasattr(lay, "Direction") else False
        for k in range(lay.count()):
            d = self._item(lay.itemAt(k))
            if d:
                s = lay.stretch(k) if hasattr(lay, "stretch") else 0
                if s:
                    d["s"] = s
                items.append(d)
        return ["h" if horizontal else "v", lay.spacing(), items]

    def _item(self, it) -> dict | None:
        if it.widget() is not None:
            return None if it.widget().isHidden() else {"w": self.node(it.widget())}
        if it.layout() is not None:
            return {"L": self._layout(it.layout())}
        sp = it.spacerItem()
        if sp is None:
            return None
        grows = bool(sp.expandingDirections())
        return {"sp": 1} if grows else {"sz": max(sp.sizeHint().width(), sp.sizeHint().height())}

    # ----- pages made of panels -----
    def _docked(self, w: QMainWindow, n):
        docks = [d for d in w.findChildren(QDockWidget, options=Qt.FindDirectChildrenOnly)
                 if not d.isHidden() and d.widget() is not None]
        front = {b.tabText(b.currentIndex()) for b in w.findChildren(QTabBar, options=Qt.FindDirectChildrenOnly)
                 if b.count() and not b.isHidden()}
        seen, groups, floating = set(), [], []
        for d in docks:
            if d.objectName() in seen:
                continue
            if d.isFloating():
                floating.append(self._dock(d))
                continue
            grp = [d] + [x for x in w.tabifiedDockWidgets(d) if x in docks and not x.isFloating()]
            seen |= {x.objectName() for x in grp}
            cur = next((x for x in grp if x.windowTitle() in front), grp[0])
            ids = [self._dock(x, x is cur) for x in grp]
            key = ids[0] if len(ids) == 1 else {"tabs": ids, "v": grp.index(cur)}
            g = cur.geometry()
            groups.append((key, g.x(), g.y(), g.width(), g.height(), w.dockWidgetArea(d)))
        if w is self.win:
            left = [g[0] for g in groups if g[5] == Qt.LeftDockWidgetArea]
            right = [g[0] for g in groups if g[5] != Qt.LeftDockWidgetArea]
            n.update(t="main", c=self.node(w.centralWidget()), left=left, right=right,
                     st=w.statusBar().currentMessage(), busy=int(self._busy()))
            return
        lay = split_rects([g[:5] for g in groups]) if groups else None
        n.update(t="page", lay=lay, fl=floating)
        if w.centralWidget() is not None and not w.centralWidget().isHidden():
            n["c"] = self.node(w.centralWidget())

    def _dock(self, d: QDockWidget, shown: bool = True) -> int:
        i = self.wid(d)
        closable = bool(d.features() & QDockWidget.DockWidgetClosable)
        self._nodes[i] = {"t": "dock", "ti": d.windowTitle(), "o": d.objectName(), "cl": int(closable),
                          "c": self.node(d.widget()) if shown else None}
        return i

    # ----- text -----
    def _label(self, w: QLabel, n):
        n["t"] = "lab"
        pm = w.pixmap()
        if pm is not None and not pm.isNull():
            n["img"] = self._store_png(pm)
            n["iw"] = round(pm.width() / (pm.devicePixelRatio() or 1))
            return
        text = w.text()
        n["x"] = text
        if rich(w, text):
            n["r"] = 1
        if w.wordWrap():
            n["w"] = 1
        a = w.alignment()
        if a & Qt.AlignHCenter:
            n["al"] = "center"
        elif a & Qt.AlignRight:
            n["al"] = "right"
        f = w.font()
        if f.pointSizeF() > 0 and abs(f.pointSizeF() - QApplication.font().pointSizeF()) > .4 and \
                "font-size" not in n.get("s", ""):
            n["fs"] = round(f.pointSizeF() * 1.333, 1)
        if f.bold():
            n["b"] = 1
        if f.styleHint() == f.StyleHint.Monospace:
            n["m"] = 1
        if "mousePressEvent" in w.__dict__:
            n["ck"] = 1

    def _rich(self, w: QTextEdit, i, n):
        html = self.html_cache.get(i)
        if html is None:
            if not w.property("_seen"):
                w.setProperty("_seen", True)
                w.document().contentsChanged.connect(lambda _i=i: self.html_cache.pop(_i, None))
            html = self.html_cache[i] = w.toHtml()
        n.update(t="rt", v=html, ph=w.placeholderText(), ro=int(w.isReadOnly()))
        if self.html_echo.get(i) == html:
            n["own"] = 1                  # what the browser itself just typed: it keeps its own copy
        cur = w.textCursor()
        if not n.get("own"):
            n["sel"] = [*self._pos(w, cur.anchor()), *self._pos(w, cur.position())]
        fold = [b.blockNumber() for b in w.headings() if b.userState() == 1] if hasattr(w, "headings") else []
        n["fold"] = fold

    @staticmethod
    def _pos(w, p):
        b = w.document().findBlock(p)
        return b.blockNumber(), p - b.position()

    # ----- tables, trees, lists -----
    @staticmethod
    def _style(it, app_font) -> str:
        out = []
        fg, bg = it.foreground(), it.background()
        if fg.style() != Qt.NoBrush:
            out.append("color:" + fg.color().name())
        if bg.style() != Qt.NoBrush and bg.color().alpha():
            c = bg.color()
            out.append("background:" + (c.name() if c.alpha() == 255 else
                                        f"rgba({c.red()},{c.green()},{c.blue()},{c.alphaF():.2f})"))
        f = it.data(Qt.FontRole)
        if f is not None:
            if f.styleHint() == f.StyleHint.Monospace:
                out.append("m")
            if f.bold():
                out.append("font-weight:700")
            if f.italic():
                out.append("font-style:italic")
            if f.strikeOut():
                out.append("text-decoration:line-through")
        return ";".join(out)

    def _table(self, t: QTableWidget, n):
        rows = [r for r in range(t.rowCount()) if not t.isRowHidden(r)]
        cols = [c for c in range(t.columnCount()) if not t.isColumnHidden(c)]
        styles: dict[str, int] = {"": 0}
        editable = t.editTriggers() != QAbstractItemView.NoEditTriggers and t.isEnabled()

        def style(css):
            return styles.setdefault(css, len(styles))
        n.update(t="tbl", R=rows, C=cols)
        if not t.horizontalHeader().isHidden():
            hs = []
            for c in cols:
                h = t.horizontalHeaderItem(c)
                hs.append([h.text() if h else str(c + 1), h.toolTip() if h else ""])
            n["H"] = hs
        if not t.verticalHeader().isHidden():
            vs = []
            for r in rows:
                h = t.verticalHeaderItem(r)
                vs.append([h.text(), style(self._style(h, None)), h.toolTip()] if h else [str(r + 1), 0, ""])
            n["V"] = vs
        body = []
        spans = t.property("_nospan") is None
        for r in rows:
            line = []
            for c in cols:
                w = t.cellWidget(r, c)
                if w is not None:
                    line.append(["", 0, 0, "", self.node(w)])
                    continue
                it = t.item(r, c)
                if it is None:
                    line.append(["", 0, 1] if editable else 0)
                    continue
                f = it.flags()
                flag = 0
                if editable and f & Qt.ItemIsEditable and f & Qt.ItemIsEnabled:
                    flag |= 1
                if it.textAlignment() & int(Qt.AlignRight):
                    flag |= 2
                elif it.textAlignment() & int(Qt.AlignHCenter):
                    flag |= 4
                if f & Qt.ItemIsUserCheckable and it.data(Qt.CheckStateRole) is not None:
                    flag |= 8 | (16 if it.checkState() == Qt.Checked else 0)
                cell = [it.text(), style(self._style(it, None)), flag, it.toolTip()]
                if spans:
                    rs, cs = t.rowSpan(r, c), t.columnSpan(r, c)
                    if rs > 1 or cs > 1:
                        cell += [0, rs, cs]
                line.append(cell)
            body.append(line)
        n["B"] = body
        n["S"] = list(styles)
        sm = t.selectionModel()
        if sm is not None and t.selectionMode() != QAbstractItemView.NoSelection:
            by_row = t.selectionBehavior() == QAbstractItemView.SelectRows
            n["sel"] = sorted({ix.row() for ix in sm.selectedRows()}) if by_row else \
                [[ix.row(), ix.column()] for ix in sm.selectedIndexes()[:50]]
            n["br"] = int(by_row)
        if t.acceptDrops() and type(t).__name__ == "DropTable":
            n["drop"] = 1

    def _tree(self, t: QTreeWidget, i, n):
        styles: dict[str, int] = {"": 0}
        head = t.headerItem()
        cols = [c for c in range(t.columnCount()) if not t.isColumnHidden(c)]
        n.update(t="tree", C=cols)
        if not t.isHeaderHidden():
            n["H"] = [[head.text(c), head.toolTip(c)] for c in cols]
        flat, body = [], []
        cur = t.currentItem()

        def walk(it, depth):
            if it.isHidden():
                return
            kids = sum(1 for k in range(it.childCount()) if not it.child(k).isHidden())
            row = [depth, (2 if it.isExpanded() else 1) if kids else 0]
            cells = []
            for c in cols:
                css = []
                fg, bg = it.foreground(c), it.background(c)
                if fg.style() != Qt.NoBrush:
                    css.append("color:" + fg.color().name())
                if bg.style() != Qt.NoBrush and bg.color().alpha():
                    css.append("background:" + bg.color().name())
                f = it.data(c, Qt.FontRole)
                if f is not None:
                    if f.styleHint() == f.StyleHint.Monospace:
                        css.append("m")
                    if f.bold():
                        css.append("font-weight:700")
                    if f.italic():
                        css.append("font-style:italic")
                al = it.textAlignment(c)
                flag = 2 if al & int(Qt.AlignRight) else 0
                if it.flags() & Qt.ItemIsUserCheckable and it.data(c, Qt.CheckStateRole) is not None:
                    flag |= 8 | (16 if it.checkState(c) == Qt.Checked else 0)
                cells.append([it.text(c), styles.setdefault(";".join(css), len(styles)), flag, it.toolTip(c)])
            row.append(cells)
            row.append(1 if it is cur else 0)
            flat.append(it)
            body.append(row)
            if it.isExpanded():
                for k in range(it.childCount()):
                    walk(it.child(k), depth + 1)
        for k in range(t.topLevelItemCount()):
            walk(t.topLevelItem(k), 0)
        self.tree_rows[i] = flat
        n["B"], n["S"] = body, list(styles)
        n["cc"] = t.currentColumn()

    def _list(self, t: QListWidget, n):
        styles: dict[str, int] = {"": 0}
        items = []
        can_edit = t.editTriggers() != QAbstractItemView.NoEditTriggers
        for r in range(t.count()):
            it = t.item(r)
            if it.isHidden():
                continue
            f = it.flags()
            flag = (1 if can_edit and f & Qt.ItemIsEditable else 0) | (0 if f & Qt.ItemIsEnabled else 32)
            if f & Qt.ItemIsUserCheckable and it.data(Qt.CheckStateRole) is not None:
                flag |= 8 | (16 if it.checkState() == Qt.Checked else 0)
            items.append([r, it.text(), styles.setdefault(self._style(it, None), len(styles)), flag, it.toolTip()])
        n.update(t="list", B=items, S=list(styles), v=t.currentRow())
        if t.dragDropMode() == QAbstractItemView.InternalMove:
            n["mv"] = 1

    # ----- charts -----
    def _chart(self, w: QWidget, i, n):
        if i not in self.chart_state:
            orig = w.update

            def update(*a, _o=orig, _i=i):
                self.dirty.add(_i)
                _o(*a)
            w.update = update                  # charts call self.update() when their data changes
            self.dirty.add(i)
        size = self.sizes.get(i) or (max(w.width(), 300), max(w.height(), 180))
        st = self.chart_state.get(i)
        if i in self.dirty or st is None or st[0] != size:
            self.dirty.discard(i)
            h = self._draw(w, size)
            self.chart_state[i] = st = (size, h)
            self.dirty.discard(i)
        n.update(t="cv", img=st[1], h=w.minimumHeight(), mm=int(w.hasMouseTracking()))

    def _draw(self, w: QWidget, size) -> str:
        """Draw the chart at the size the browser shows it, at 2x so it's sharp on an iPad."""
        old = w.size()
        self._rendering = True
        try:
            w.resize(QSize(*size))
            pm = QPixmap(size[0] * 2, size[1] * 2)
            pm.setDevicePixelRatio(2)
            pm.fill(QColor("#111417"))
            w.render(pm, QPoint(0, 0), QRegion(), QWidget.DrawChildren)
        finally:
            w.resize(old)
            self._rendering = False
        return self._store_png(pm)

    def _store_png(self, pm: QPixmap) -> str:
        key = self._png_keys.get(pm.cacheKey())
        if key and key in self.images:
            return key
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "PNG", 80)
        raw = bytes(buf.data())
        key = hashlib.sha1(raw).hexdigest()[:20]
        self.images[key] = raw
        while len(self.images) > 150:
            self.images.popitem(last=False)
        if len(self._png_keys) > 500:
            self._png_keys.clear()
        self._png_keys[pm.cacheKey()] = key
        return key

    _png_keys: dict = {}

    # ----- what you do in the browser -----
    def handle(self, m: dict):
        """Apply one action. Never raises: a bad or stale message is dropped."""
        self.seq = m.get("seq", self.seq)
        # Looks again from a timer, so it also happens while a menu or dialog opened by this action waits.
        self.poke()
        w = self.get(m.get("i")) if "i" in m else None
        if "i" in m and w is None:
            return
        modal = QApplication.activeModalWidget()
        if w is not None and modal is not None and w.window() is not modal and not isinstance(w.window(), QMenu) \
                and m.get("a") not in ("size", "mm", "ml"):
            return                              # a dialog is open: same rule as on the desktop
        fn = getattr(self, "do_" + str(m.get("a")), None)
        if fn is None or (w is None and m["a"] not in ("save", "open")):
            return
        if w is not None and not w.isEnabled() and m["a"] not in ("size", "mm", "ml", "ctx"):
            return
        try:
            fn(w, m)
        except (TypeError, ValueError, KeyError, IndexError) as e:
            print(f"browser action {m.get('a')} failed: {type(e).__name__}: {e}", flush=True)
        self.poke()

    def do_click(self, w, m):
        if isinstance(w, QAbstractButton):
            w.click()
        elif isinstance(w, QLabel) and "mousePressEvent" in w.__dict__:
            w.mousePressEvent(None)

    def do_link(self, w, m):
        if isinstance(w, QLabel):
            w.linkActivated.emit(str(m.get("v", "")))

    def do_text(self, w, m):
        """Typing. fin=1 when you leave the box or press Enter."""
        v = str(m.get("v", ""))
        if isinstance(w, QLineEdit) and not w.isReadOnly():
            if w.text() != v:
                w.setText(v)
                w.setModified(True)
                w.textEdited.emit(v)
            if m.get("fin"):
                if m.get("enter"):
                    w.returnPressed.emit()
                if isValid(w):
                    w.editingFinished.emit()
        elif isinstance(w, QAbstractSpinBox) and not w.isReadOnly():
            w.lineEdit().setText(v)
            w.interpretText()
            w.editingFinished.emit()
        elif isinstance(w, QPlainTextEdit) and not w.isReadOnly():
            if w.toPlainText() != v:
                w.setPlainText(v)
        elif isinstance(w, QComboBox) and w.isEditable():
            w.setEditText(v)
            if m.get("fin"):
                le = w.lineEdit()
                if m.get("enter"):
                    le.returnPressed.emit()
                le.editingFinished.emit()

    def do_step(self, w, m):
        if isinstance(w, QAbstractSpinBox):
            w.stepBy(1 if m.get("v", 0) > 0 else -1)
            w.editingFinished.emit()

    def do_pick(self, w, m):
        k = int(m.get("v", -1))
        if isinstance(w, QComboBox) and 0 <= k < w.count():
            w.setCurrentIndex(k)
            w.activated.emit(k)

    def do_tab(self, w, m):
        if isinstance(w, QTabWidget):
            w.setCurrentIndex(int(m.get("v", 0)))

    def do_front(self, w, m):
        if isinstance(w, QDockWidget):
            w.raise_()
            QApplication.processEvents()

    def do_hide(self, w, m):
        if isinstance(w, QDockWidget):
            w.close()

    def do_close(self, w, m):
        if isinstance(w, QDialog):
            w.reject()
        elif w is not self.win:
            w.close()

    def do_menu(self, w, m):
        if not isinstance(w, QMenu):
            return
        acts = [a for a in w.actions() if a.isVisible()]
        k = int(m.get("v", -1))
        if 0 <= k < len(acts) and acts[k].isEnabled() and not acts[k].isSeparator():
            w.setActiveAction(acts[k])
            QApplication.sendEvent(w, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
            if isValid(w) and w.isVisible():
                w.close()
        else:
            w.close()

    # cells
    def _cell(self, w, m):
        r, c = int(m.get("r", -1)), int(m.get("c", -1))
        if isinstance(w, QTableWidget):
            return w.item(r, c) if 0 <= r < w.rowCount() and 0 <= c < w.columnCount() else None
        if isinstance(w, QTreeWidget):
            rows = self.tree_rows.get(m["i"], [])
            return rows[r] if 0 <= r < len(rows) and isValid(rows[r]) else None
        if isinstance(w, QListWidget):
            return w.item(r)
        return None

    def do_cell(self, w, m):
        """Tap on a table, tree or list cell (dbl=1 for a double tap)."""
        r, c = int(m.get("r", -1)), int(m.get("c", 0))
        it = self._cell(w, m)
        if isinstance(w, QTableWidget):
            if not (0 <= r < w.rowCount() and 0 <= c < w.columnCount()):
                return
            ix = w.model().index(r, c)
        elif it is not None and isinstance(w, QTreeWidget):
            ix = w.indexFromItem(it, c)
        elif it is not None:
            ix = w.indexFromItem(it)
        else:
            return
        sm = w.selectionModel()
        if w.selectionMode() != QAbstractItemView.NoSelection:
            by_row = w.selectionBehavior() == QAbstractItemView.SelectRows
            F = sm.SelectionFlag
            flag = (F.Toggle if m.get("add") and w.selectionMode() in (
                QAbstractItemView.ExtendedSelection, QAbstractItemView.MultiSelection) else F.ClearAndSelect)
            sm.setCurrentIndex(ix, flag | F.Rows if by_row else flag)
        w.clicked.emit(ix)                      # Qt's own itemClicked / cellClicked follow from this
        if m.get("dbl") and isValid(w):
            w.doubleClicked.emit(ix)

    def do_edit(self, w, m):
        it = self._cell(w, m)
        v = str(m.get("v", ""))
        if isinstance(w, QTableWidget):
            r, c = int(m.get("r", -1)), int(m.get("c", -1))
            if w.editTriggers() == QAbstractItemView.NoEditTriggers or not (0 <= r < w.rowCount() and
                                                                            0 <= c < w.columnCount()):
                return
            if it is not None and not it.flags() & Qt.ItemIsEditable:
                return
            w.model().setData(w.model().index(r, c), v, Qt.EditRole)
        elif isinstance(w, QListWidget) and it is not None and it.flags() & Qt.ItemIsEditable:
            it.setText(v)

    def do_check(self, w, m):
        it = self._cell(w, m)
        if it is None or not it.flags() & Qt.ItemIsUserCheckable:
            return
        if isinstance(w, QTreeWidget):
            c = int(m.get("c", 0))
            it.setCheckState(c, Qt.Unchecked if it.checkState(c) == Qt.Checked else Qt.Checked)
        else:
            it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)

    def do_expand(self, w, m):
        it = self._cell(w, m)
        if isinstance(w, QTreeWidget) and it is not None:
            it.setExpanded(not it.isExpanded())

    def do_move(self, w, m):
        if isinstance(w, QListWidget) and w.dragDropMode() == QAbstractItemView.InternalMove:
            a, b = int(m.get("r", -1)), int(m.get("v", -1))
            if 0 <= a < w.count() and 0 <= b < w.count() and a != b:
                w.model().moveRow(w.rootIndex(), a, w.rootIndex(), b + 1 if b > a else b)

    def do_head(self, w, m):
        """Tap on a row or column heading."""
        if isinstance(w, QTableWidget):
            h = w.verticalHeader() if m.get("v") else w.horizontalHeader()
            if h.sectionsClickable():
                h.sectionClicked.emit(int(m.get("r", 0)))

    def do_ctx(self, w, m):
        """Right click, or a long press on the iPad."""
        if isinstance(w, (QTableWidget, QTreeWidget)):
            it = self._cell(w, m)
            if it is not None:
                w.scrollToItem(it)
                if isinstance(w, QTreeWidget):
                    ix = w.indexFromItem(it, int(m.get("c", 0)))
                else:
                    ix = w.indexFromItem(it)
                w.setCurrentIndex(ix)
                rect = w.visualRect(ix)
            else:
                rect = w.viewport().rect()
            target, pos = w.viewport(), rect.center()
        else:
            target, pos = w, w.rect().center()
        if isinstance(w, QTextEdit):
            return
        QApplication.sendEvent(target, QContextMenuEvent(QContextMenuEvent.Mouse, pos, target.mapToGlobal(pos)))

    # charts
    def do_size(self, w, m):
        x, y = int(m.get("w", 0)), int(m.get("h", 0))
        if 80 <= x <= 3000 and 60 <= y <= 2000:
            self.sizes[m["i"]] = (x, y)

    def do_mm(self, w, m):
        if not is_painted(w):
            return
        size = self.sizes.get(m["i"])
        old = w.size()
        p = QPointF(float(m.get("x", 0)), float(m.get("y", 0)))
        self._rendering = True
        try:
            if size:
                w.resize(QSize(*size))
            QApplication.sendEvent(w, QMouseEvent(QEvent.MouseMove, p, QPointF(w.mapToGlobal(p.toPoint())),
                                                  Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        finally:
            w.resize(old)
            self._rendering = False
        self.dirty.add(m["i"])

    def do_ml(self, w, m):
        if is_painted(w):
            QApplication.sendEvent(w, QEvent(QEvent.Leave))
            self.dirty.add(m["i"])

    # notes editor
    def do_html(self, w, m):
        """The browser's copy of the note, plus where its cursor is (block and offset for each end)."""
        if not isinstance(w, QTextEdit) or w.isReadOnly():
            return
        if m.get("v") is not None:
            folds = w.collapsed_titles() if hasattr(w, "collapsed_titles") else None
            w.setHtml(str(m["v"]))
            if folds and hasattr(w, "restore_folds"):
                w.restore_folds(folds)
            self.html_echo[m["i"]] = w.toHtml()
        s = m.get("sel")
        if s and len(s) == 4:
            doc = w.document()

            def at(b, o):
                blk = doc.findBlockByNumber(int(b))
                return blk.position() + min(max(int(o), 0), max(blk.length() - 1, 0)) if blk.isValid() else 0
            c = QTextCursor(doc)
            c.setPosition(at(s[0], s[1]))
            c.setPosition(at(s[2], s[3]), QTextCursor.KeepAnchor)
            w.setTextCursor(c)

    def do_fold(self, w, m):
        if hasattr(w, "toggle_fold"):
            b = w.document().findBlockByNumber(int(m.get("v", -1)))
            if b.isValid():
                w.toggle_fold(b)

    # files
    def do_files(self, w, m):
        paths = [Path(p) for p in m.get("paths", [])]
        if hasattr(w, "dropped"):
            w.dropped.emit(paths)
        elif w is not None and hasattr(w, "got_files"):
            w.got_files([str(p) for p in paths])

    def do_save(self, w, m):
        self.win._save_now()

    def do_open(self, w, m):
        t = str(m.get("v", "")).strip()
        if t:
            self.win.open_ticker(t)
