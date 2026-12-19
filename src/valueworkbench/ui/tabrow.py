"""Sub-page selector: a plain row of buttons with the QTabBar calls the window uses.

QTabBar keeps an internal scroll offset, so after hiding and showing tabs (switching groups)
its buttons could slide out of view. A button row never scrolls: every page of the group is
always on screen, and the mouse wheel moves between pages.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget


class TabRow(QWidget):
    currentChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("SubTabs")
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.idClicked.connect(self.setCurrentIndex)
        self._buttons: list[QPushButton] = []
        self._current = -1

    def addTab(self, text: str) -> int:
        b = QPushButton(text)
        b.setObjectName("SubTab")
        b.setCheckable(True)
        i = len(self._buttons)
        self._group.addButton(b, i)
        self._lay.addWidget(b)
        self._buttons.append(b)
        return i

    def count(self) -> int:
        return len(self._buttons)

    def tabText(self, i: int) -> str:
        return self._buttons[i].text()

    def setTabText(self, i: int, text: str):
        self._buttons[i].setText(text)

    def setTabEnabled(self, i: int, on: bool):
        self._buttons[i].setEnabled(on)

    def setTabVisible(self, i: int, on: bool):
        self._buttons[i].setVisible(on)

    def isTabVisible(self, i: int) -> bool:
        return not self._buttons[i].isHidden()

    def currentIndex(self) -> int:
        return self._current

    def setCurrentIndex(self, i: int):
        if not 0 <= i < len(self._buttons):
            return
        self._buttons[i].setChecked(True)
        if i != self._current:
            self._current = i
            if not self.signalsBlocked():
                self.currentChanged.emit(i)

    def wheelEvent(self, e):
        vis = [i for i, b in enumerate(self._buttons) if not b.isHidden() and b.isEnabled()]
        if self._current in vis:
            k = vis.index(self._current) + (1 if e.angleDelta().y() < 0 else -1)
            if 0 <= k < len(vis):
                self.setCurrentIndex(vis[k])
        e.accept()
