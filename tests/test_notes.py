import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from valueworkbench.store import Store  # noqa: E402
from valueworkbench.ui import theme  # noqa: E402
from valueworkbench.ui.notes_page import NotesPage  # noqa: E402


def test_notes_format_and_persist(tmp_path):
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    s = Store(tmp_path / "w.db")
    p = NotesPage(s)
    p.set_company("1", None)
    p.edit.setPlainText("Pricing power\nRoute density")
    cur = p.edit.textCursor()
    cur.movePosition(QTextCursor.Start)
    cur.select(QTextCursor.LineUnderCursor)
    p.edit.setTextCursor(cur)
    p.b_bold.setChecked(True)
    p._merge(bold=True)
    p._list(__import__("PySide6.QtGui", fromlist=["x"]).QTextListFormat.ListDisc)
    p._merge(size=18.0)
    assert p.edit.textCursor().currentList() is not None
    # switching company saves the pending edit to the right company
    p.set_company("2", None)
    saved = s.load_assumptions("1", "notes")
    assert "Pricing power" in saved["text"] and "font-weight" in saved["html"] and "<ul" in saved["html"]
    assert p.edit.toPlainText() == "" and s.load_assumptions("2", "notes") is None
    p.set_company("1", saved)
    assert "Route density" in p.edit.toPlainText()
