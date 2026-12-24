"""Look and feel: a terminal rebuilt in 2026.

Dark, dense, quiet. One accent (green) for focus and "good"; amber for section
labels and things to review; red only for failures. Numbers are monospaced so
columns line up like a ledger.
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

BG = "#0a0c0e"          # window
PANEL = "#111417"       # cards / panels
PANEL_ALT = "#14181c"   # alternating rows
BORDER = "#1f252b"
TEXT = "#e6e9ec"
MUTED = "#8a939c"
FAINT = "#5b636b"
ACCENT = "#3ddc84"      # focus, positive, "ok"
ACCENT_DIM = "#173d2a"
AMBER = "#f5a623"       # section labels, "review"
AMBER_BG = "#2b2213"
RED = "#ff5c5c"
BLUE = "#6cb6ff"        # your overrides / your mappings

MONO_CANDIDATES = ["Cascadia Mono", "JetBrains Mono", "Consolas", "DejaVu Sans Mono", "Menlo", "monospace"]
UI_CANDIDATES = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"]


def _first_available(candidates: list[str]) -> str:
    families = set(QFontDatabase.families())
    for name in candidates:
        if name in families:
            return name
    return candidates[-1]


def mono_font(size: int = 10) -> QFont:
    f = QFont(_first_available(MONO_CANDIDATES), size)
    f.setStyleHint(QFont.Monospace)
    return f


def ui_font(size: int = 10) -> QFont:
    return QFont(_first_available(UI_CANDIDATES), size)


def stylesheet() -> str:
    return f"""
    QWidget {{ background: {BG}; color: {TEXT}; }}
    QMainWindow::separator {{ background: {BORDER}; width: 1px; height: 1px; }}
    QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px; }}

    #CommandBar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
    #Command {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 12px;
               selection-background-color: {ACCENT_DIM}; font-size: 11pt; }}
    #Command:focus {{ border: 1px solid {ACCENT}; }}
    #Brand {{ color: {ACCENT}; font-weight: 700; letter-spacing: 2px; padding: 0 10px; }}
    #Chip {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 10px; padding: 3px 10px; color: {MUTED}; }}
    #ChipOk {{ background: {ACCENT_DIM}; border: 1px solid {ACCENT}; border-radius: 10px; padding: 3px 10px; color: {ACCENT}; }}
    #ChipWarn {{ background: {AMBER_BG}; border: 1px solid {AMBER}; border-radius: 10px; padding: 3px 10px; color: {AMBER}; }}
    #ChipFail {{ background: #2e1414; border: 1px solid {RED}; border-radius: 10px; padding: 3px 10px; color: {RED}; }}

    #Header {{ background: {BG}; }}
    #Ticker {{ font-size: 22pt; font-weight: 700; color: {TEXT}; }}
    #CompanyName {{ font-size: 12pt; color: {MUTED}; }}
    #Meta {{ color: {FAINT}; }}

    #GroupsRow {{ background: {BG}; }}
    #TabsRow {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
    #HeaderPrice {{ color: {TEXT}; font-weight: 600; }}
    QPushButton#SaveAll {{ color: {ACCENT}; border: 1px solid {BORDER}; background: transparent; padding: 4px 10px; }}
    QPushButton#SaveAll:hover {{ border-color: {ACCENT}; }}
    QPushButton#SaveName {{ color: {AMBER}; border: 1px solid {AMBER}; background: transparent; padding: 4px 10px; }}
    QPushButton#SaveName[saved="true"] {{ color: {BG}; background: {AMBER}; }}
    QPushButton#SaveName:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
    QPushButton#SubTab {{ background: transparent; color: {MUTED}; border: none; border-bottom: 2px solid transparent;
                          border-radius: 0; padding: 9px 14px; font-size: 13px; font-weight: 600; letter-spacing: 0.3px; }}
    QPushButton#SubTab:checked {{ color: {AMBER}; border-bottom: 2px solid {AMBER}; }}
    QPushButton#SubTab:hover:!checked {{ color: {TEXT}; }}
    QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 10px; border: none; font-size: 12px;
                   border-bottom: 2px solid transparent; font-weight: 600; letter-spacing: 0.3px; }}
    QPushButton#Group {{ background: transparent; color: {MUTED}; border: 1px solid transparent; border-radius: 6px;
                         padding: 5px 14px; font-weight: 700; font-size: 12px; letter-spacing: 0.6px; }}
    QPushButton#Group:checked {{ color: {BG}; background: {AMBER}; }}
    QPushButton#Group:hover:!checked {{ color: {TEXT}; border-color: {BORDER}; }}
    QTabBar::tab:selected {{ color: {AMBER}; border-bottom: 2px solid {AMBER}; }}
    QTabBar::tab:disabled {{ color: {FAINT}; }}
    QTabBar::tab:hover:!selected {{ color: {TEXT}; }}

    QTreeWidget, QTableWidget, QPlainTextEdit, QListWidget {{
        background: {PANEL}; alternate-background-color: {PANEL_ALT}; border: 1px solid {BORDER};
        border-radius: 8px; gridline-color: {BORDER}; selection-background-color: {ACCENT_DIM};
        selection-color: {TEXT}; outline: 0; }}
    QTreeWidget::item {{ padding: 3px 8px; }}
    QTableWidget::item {{ padding: 2px 6px; }}
    QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {ACCENT_DIM}; }}
    QHeaderView::section {{ background: {PANEL}; color: {AMBER}; border: none; border-bottom: 1px solid {BORDER};
                           padding: 6px; font-weight: 600; }}

    QDockWidget {{ color: {AMBER}; font-weight: 600; titlebar-close-icon: none; }}
    QDockWidget::title {{ background: {BG}; padding: 8px 10px; text-align: left; }}

    QPushButton {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 14px; color: {TEXT}; }}
    QPushButton:hover {{ border: 1px solid {ACCENT}; }}
    QPushButton:pressed {{ background: {ACCENT_DIM}; }}
    QPushButton#Primary {{ background: {ACCENT}; color: #04140b; border: none; font-weight: 700; }}

    QLineEdit, QSpinBox, QComboBox {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 8px; }}
    QTableWidget QSpinBox, QTableWidget QDoubleSpinBox, QTableWidget QComboBox, QTableWidget QLineEdit {{ padding: 0px 4px; border-radius: 4px; }}
    QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {BORDER}; border-radius: 3px; background: {BG}; }}
    QCheckBox::indicator:checked {{ background: {ACCENT}; }}
    QStatusBar {{ background: {PANEL}; color: {FAINT}; border-top: 1px solid {BORDER}; }}
    QScrollBar:vertical, QScrollBar:horizontal {{ background: {PANEL}; width: 10px; height: 10px; border: none; }}
    QScrollBar::handle {{ background: {BORDER}; border-radius: 5px; min-height: 24px; min-width: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; }}
    QMenu::item:selected {{ background: {ACCENT_DIM}; }}
    QDialog {{ background: {PANEL}; }}
    """


def apply(app) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    for role, color in [(QPalette.Window, BG), (QPalette.Base, PANEL), (QPalette.AlternateBase, PANEL_ALT),
                        (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.Button, PANEL),
                        (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT_DIM),
                        (QPalette.HighlightedText, TEXT), (QPalette.ToolTipBase, PANEL), (QPalette.ToolTipText, TEXT)]:
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setFont(ui_font(10))
    app.setStyleSheet(stylesheet())


def fit_columns(table, extra: int = 22) -> None:
    """resizeColumnsToContents measures header text in the plain font, but headers are drawn
    semi-bold with padding, so long titles got clipped ("uggeste"). Size to the wider of the two."""
    from PySide6.QtGui import QFontMetrics
    table.resizeColumnsToContents()
    f = table.horizontalHeader().font()
    f.setWeight(QFont.DemiBold)
    fm = QFontMetrics(f)
    for c in range(table.columnCount()):
        item = table.horizontalHeaderItem(c)
        if item is None:
            continue
        need = fm.horizontalAdvance(item.text()) + extra
        if table.columnWidth(c) < need:
            table.setColumnWidth(c, need)
