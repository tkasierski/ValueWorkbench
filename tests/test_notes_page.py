import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from valueworkbench.store import Store  # noqa: E402
from valueworkbench.ui import theme  # noqa: E402
from valueworkbench.ui.notes_page import NotesPage, note_questions  # noqa: E402

HTML = ("<h1>Moat</h1><p>Route density</p><h2>Pricing</h2><p>Raised 4% a year</p>"
        "<h1>Risks</h1><p>Labour costs</p><p>? Is churn rising</p>")


def _page(tmp_path):
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return NotesPage(Store(tmp_path / "w.db"))


def _visible(p):
    out, b = [], p.edit.document().begin()
    while b.isValid():
        if b.isVisible():
            out.append(b.text())
        b = b.next()
    return out


def _heading(p, text):
    return next(h for h in p.edit.headings() if h.text() == text)


def test_fold_hides_section_but_keeps_text(tmp_path):
    p = _page(tmp_path)
    p.set_company("1", {"html": HTML})
    p.edit.toggle_fold(_heading(p, "Moat"))
    # everything under Moat (including the H2) hides, down to the next H1
    assert _visible(p) == ["Moat", "Risks", "Labour costs", "? Is churn rising"]
    body = p.body()
    for t in ("Route density", "Raised 4% a year", "Labour costs"):
        assert t in body["html"] and t in body["text"]
    assert body["collapsed"] == ["Moat"]
    # a folded H2 only hides its own section
    p.edit.set_all_folds(False)
    p.edit.toggle_fold(_heading(p, "Pricing"))
    assert "Route density" in _visible(p) and "Raised 4% a year" not in _visible(p)
    p.edit.set_all_folds(True)
    assert _visible(p) == ["Moat", "Risks"]
    p.edit.set_all_folds(False)
    assert len(_visible(p)) == 7


def test_fold_state_persists_and_cursor_reveals(tmp_path):
    p = _page(tmp_path)
    p.set_company("1", {"html": HTML})
    p.edit.toggle_fold(_heading(p, "Risks"))
    p.flush()
    saved = p.store.load_assumptions("1", "notes")
    assert saved["collapsed"] == ["Risks"] and "Labour costs" in saved["html"]
    p.set_company("2", None)
    p.set_company("1", saved)
    assert "Labour costs" not in _visible(p)
    # moving the cursor into a hidden line opens its section
    b = p.edit.document().findBlockByNumber(5)
    p.edit.setTextCursor(QTextCursor(b))
    assert "Labour costs" in _visible(p)


def test_old_bodies_load(tmp_path):
    p = _page(tmp_path)
    p.set_company("1", {"html": "<p>old note</p>", "text": "old note"})
    assert p.edit.toPlainText() == "old note" and p.questions.questions() == []
    p.set_company("2", None)
    assert p.edit.toPlainText() == ""


def test_questions_saved_and_restored(tmp_path):
    p = _page(tmp_path)
    p.set_company("1", None)
    for q in ("Why did DSO jump?", "Is the CEO buying?"):
        p.questions.add_box.setText(q)
        p.questions._add()
    from PySide6.QtCore import Qt
    p.questions.list.item(1).setCheckState(Qt.Checked)
    assert p._timer.isActive()
    p.set_company("2", None)          # saves company 1
    saved = p.store.load_assumptions("1", "notes")
    assert saved["questions"] == [{"text": "Why did DSO jump?", "done": False},
                                  {"text": "Is the CEO buying?", "done": True}]
    assert "Why did DSO jump?" in saved["text"]
    assert p.questions.questions() == []
    p.set_company("1", saved)
    assert p.questions.questions() == saved["questions"]


def test_questions_picked_up_from_notes(tmp_path):
    assert note_questions("x\n? one\nQ: two\nq:\nnot? this") == [(1, "one"), (2, "two")]
    p = _page(tmp_path)
    p.set_company("1", {"html": HTML})
    p._scan_questions()
    assert p.questions.from_notes.item(0).text().endswith("Is churn rising")


def test_paste_strips_colors_and_fonts(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))   # the toggle is remembered in layout.ini
    p = _page(tmp_path)
    p.set_company("1", None)
    md = QMimeData()
    md.setHtml('<div style="background:#ffffff"><h2 style="color:#000">Segment</h2>'
               '<p style="background-color:#ffffff"><span style="color:#222222;font-family:Times New Roman;'
               'font-size:9pt">Revenue <b>grew</b> <i>fast</i></span></p><ul><li style="color:#111">item</li></ul>'
               '</div>')
    md.setText("Segment\nRevenue grew fast\nitem")
    p.edit.insertFromMimeData(md)
    doc = p.edit.document()
    assert "Revenue grew fast" in doc.toPlainText()
    html = p.edit.toHtml().lower()
    for bad in ("#000000", "#222222", "#111111", "#ffffff", "times new roman"):
        assert bad not in html, bad
    assert "font-weight" in html and "font-style:italic" in html and "<ul" in html
    assert any(h.text() == "Segment" for h in p.edit.headings())
    # keep-source toggle pastes as-is
    p.edit.clear()
    p.keep_src.setChecked(True)
    try:
        p.edit.insertFromMimeData(md)
        assert "#222222" in p.edit.toHtml().lower()
    finally:
        p.keep_src.setChecked(False)


def test_text_color_and_make_readable(tmp_path):
    p = _page(tmp_path)
    p.set_company("1", {"html": '<p><span style="color:#101010;background-color:#ffffff">dark pasted</span></p>'})
    p._make_readable()
    html = p.edit.toHtml().lower()
    assert "#101010" not in html and "#ffffff" not in html and "dark pasted" in p.edit.toPlainText()
    cur = p.edit.textCursor()
    cur.select(QTextCursor.Document)
    p.edit.setTextCursor(cur)
    p._color(theme.AMBER)
    assert theme.AMBER.lower() in p.edit.toHtml().lower()
    cur.select(QTextCursor.Document)
    p.edit.setTextCursor(cur)
    p._color(None)
    assert theme.AMBER.lower() not in p.edit.toHtml().lower()


def test_enter_after_heading_starts_body_text(tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    p = _page(tmp_path)
    p.set_company("1", {"html": HTML})
    p.edit.toggle_fold(_heading(p, "Moat"))
    c = QTextCursor(_heading(p, "Moat"))
    c.movePosition(QTextCursor.EndOfBlock)
    p.edit.setTextCursor(c)
    QTest.keyClick(p.edit, Qt.Key_Return)
    QTest.keyClicks(p.edit, "new line")
    b = p.edit.textCursor().block()
    assert b.text() == "new line" and b.blockFormat().headingLevel() == 0 and b.isVisible()
    assert "Route density" in _visible(p)      # the folded section opened
    # making a heading from the toolbar / Ctrl+Alt+2
    p.edit.setTextCursor(QTextCursor(b))
    p._set_block(2)
    assert any(h.text() == "new line" for h in p.edit.headings())
