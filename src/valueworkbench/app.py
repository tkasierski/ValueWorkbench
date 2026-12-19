"""Entry point: `valueworkbench` (or `python -m valueworkbench`)."""
from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from .ui import theme
    from .ui.main_window import MainWindow

    if sys.platform == "win32":
        # Own taskbar identity, so Windows shows our icon instead of python's.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ValueWorkbench.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("ValueWorkbench")
    from .ui.main_window import app_icon
    app.setWindowIcon(app_icon())
    theme.apply(app)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
