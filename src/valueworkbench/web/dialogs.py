"""Browser stand-ins for the few things that need the computer's own screen: file pickers, the colour
picker, opening links, the clipboard. The pages keep calling the normal Qt functions; in the browser
version those are pointed here."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QDialog, QDialogButtonBox, QFileDialog, QLabel, QLineEdit, QVBoxLayout,
)

from ..config import data_dir


class UploadDialog(QDialog):
    """Shown as a "choose files" box in the browser; got_files is called when the upload lands."""

    def __init__(self, parent, title: str, many: bool):
        super().__init__(parent)
        self.setWindowTitle(title or "Add files")
        self.setProperty("vwbExtra", {"up": 2 if many else 1})
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Pick files from this device."))
        self.files: list[str] = []

    def got_files(self, paths: list[str]):
        self.files = paths
        self.accept()


class ColorDialog(QDialog):
    def __init__(self, parent, initial: QColor, title: str):
        super().__init__(parent)
        self.setWindowTitle(title or "Pick a colour")
        lay = QVBoxLayout(self)
        self.box = QLineEdit(initial.name())
        self.box.setProperty("vwbColor", True)
        lay.addWidget(self.box)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def exports_dir() -> Path:
    d = data_dir() / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def install(mirror, share, send) -> None:
    """share(path, name) -> URL the browser can download the file from."""
    pending: list[Path] = []

    def save_name(parent=None, caption="", directory="", *_a, **_k):
        name = re.sub(r"[^\w.\- ]", "_", Path(str(directory or "export")).name) or "export"
        path = exports_dir() / name
        path.unlink(missing_ok=True)
        pending.append(path)
        return str(path), ""

    def open_names(parent=None, caption="", *_a, **_k):
        d = UploadDialog(parent, caption, True)
        ok = d.exec() == QDialog.Accepted
        return (d.files if ok else []), ""

    def open_name(parent=None, caption="", *_a, **_k):
        d = UploadDialog(parent, caption, False)
        ok = d.exec() == QDialog.Accepted and d.files
        return (d.files[0] if ok else ""), ""

    def color(initial=None, parent=None, title="", *_a, **_k):
        d = ColorDialog(parent, QColor(initial or "#ffffff"), title)
        return QColor(d.box.text()) if d.exec() == QDialog.Accepted else QColor()

    def open_url(url):
        if url.isLocalFile():
            p = Path(url.toLocalFile())
            if not p.is_file():
                return False
            send({"k": "open", "url": share(p, p.name), "name": p.name})
        elif url.scheme() in ("http", "https", "mailto"):
            send({"k": "open", "url": url.toString(), "name": url.host() or "link"})
        else:
            return False
        return True

    QFileDialog.getSaveFileName = staticmethod(save_name)
    QFileDialog.getOpenFileNames = staticmethod(open_names)
    QFileDialog.getOpenFileName = staticmethod(open_name)
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: "")
    QColorDialog.getColor = staticmethod(color)
    QDesktopServices.openUrl = staticmethod(open_url)

    clip = QApplication.clipboard()
    clip.dataChanged.connect(lambda: clip.text() and send({"k": "copy", "text": clip.text()}))

    def finished():
        """Hand over exports once the file is written."""
        for p in list(pending):
            if p.exists() and p.stat().st_size:
                pending.remove(p)
                send({"k": "dl", "url": share(p, p.name, True), "name": p.name})
    mirror.after_action = finished
