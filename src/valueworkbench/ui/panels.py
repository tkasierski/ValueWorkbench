"""Pages made of movable panels.

Each box on a page is a dock: drag it by its title to move it, stack it, tab it with
another, float it out, or hide it from the Panels menu. Layouts are remembered between
sessions (layout.ini in the data folder); "Reset layout" puts things back.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtWidgets import QDockWidget, QFrame, QLabel, QMainWindow, QScrollArea, QWidget

from ..config import data_dir
from . import theme

LAYOUT_VERSION = 7   # bump when a page's default panels change, so old saved layouts are dropped


def layout_settings() -> QSettings:
    return QSettings(str(data_dir() / "layout.ini"), QSettings.IniFormat)


def title_bar(text: str) -> QLabel:
    t = QLabel(text)
    t.setStyleSheet(f"color: {theme.AMBER}; font-weight: 700; letter-spacing: 1px; background: {theme.BG}; "
                    f"padding: 8px 4px 6px 4px;")
    t.setToolTip("Drag to move this panel. Hide or bring it back from Panels.")
    return t


def scrollable(widget: QWidget) -> QScrollArea:
    """Every panel can be made smaller than its content: it scrolls instead of squeezing its neighbours,
    so pages fit laptop screens and any panel can be dragged to any size."""
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setWidget(widget)
    sa.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    sa.viewport().setAutoFillBackground(False)
    sa.setMinimumSize(160, 90)
    return sa


class PanelPage(QMainWindow):
    """A QMainWindow used as a page: no central widget, every box is a dock."""

    page_key = "page"

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.Widget)
        self.setDockNestingEnabled(True)
        self.setDockOptions(QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks)
        self.panels: list[QDockWidget] = []
        self._default_state: QByteArray | None = None

    def add_panel(self, key: str, title: str, widget: QWidget, area=Qt.LeftDockWidgetArea,
                  below: QDockWidget | None = None, right_of: QDockWidget | None = None) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(f"{self.page_key}.{key}")
        d.setWidget(scrollable(widget))
        d.setTitleBarWidget(title_bar(title))
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        if below is not None:
            self.splitDockWidget(below, d, Qt.Vertical)
        elif right_of is not None:
            self.splitDockWidget(right_of, d, Qt.Horizontal)
        else:
            self.addDockWidget(area, d)
        self.panels.append(d)
        return d

    def finish_layout(self):
        """Call once the default layout is built: remembers it, then restores the user's."""
        self._default_state = self.saveState(LAYOUT_VERSION)
        saved = layout_settings().value(self.page_key)
        if saved:
            self.restoreState(saved, LAYOUT_VERSION)

    def save_layout(self):
        layout_settings().setValue(self.page_key, self.saveState(LAYOUT_VERSION))

    def reset_layout(self):
        if self._default_state is not None:
            for d in self.panels:
                d.setFloating(False)
                d.show()
            self.restoreState(self._default_state, LAYOUT_VERSION)
            layout_settings().remove(self.page_key)
