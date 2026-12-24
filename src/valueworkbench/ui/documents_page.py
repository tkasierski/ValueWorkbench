"""DOCUMENTS tab: SEC filings and exhibits, your own files (drag in), all searchable locally."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QPushButton, QTableWidget,
)

from .. import library as L
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage


class DropTable(QTableWidget):
    dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dropped.emit(paths)
            e.acceptProposedAction()


def _open(url: str):
    if url:
        QDesktopServices.openUrl(QUrl(url) if url.startswith("http") else QUrl.fromLocalFile(url))


class DocumentsPage(PanelPage):
    page_key = "documents"
    changed = Signal(dict)     # links / notes to save

    def __init__(self, store=None, sec=None):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.store, self.sec = store, sec
        self.cik = None
        self.filings: list[dict] = []
        self.shown: list[dict] = []
        self.exh: list[dict] = []
        self.docs: list[dict] = []
        self.current = None

        fc, fl = card()
        bar = QHBoxLayout()
        self.cat = QComboBox()
        self.cat.addItems(list(L.CATEGORIES))
        self.cat.setCurrentIndex(1)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Filter (form, item, description, date)")
        self.cat.currentIndexChanged.connect(self.render_filings)
        self.q.textChanged.connect(self.render_filings)
        bar.addWidget(self.cat)
        bar.addWidget(self.q, 1)
        fl.addLayout(bar)
        self.f_table = grid.table()
        self.f_table.verticalHeader().setVisible(False)
        self.f_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.f_table.itemSelectionChanged.connect(self._filing_selected)
        self.f_table.cellDoubleClicked.connect(lambda r, c: _open(self.shown[r]["url"]) if r < len(self.shown) else None)
        fl.addWidget(self.f_table, 1)
        frow = QHBoxLayout()
        fb = QPushButton("Open filing")
        fb.setToolTip("Open the selected filing on sec.gov")
        fb.clicked.connect(self._open_filing)
        frow.addWidget(fb)
        frow.addStretch()
        fl.addLayout(frow)
        fl.addWidget(grid.note("From SEC's filing index (about the last 1,000 filings). Double-click to open on "
                               "sec.gov; select one to see its exhibits."))
        p_f = self.add_panel("filings", "SEC FILINGS", fc, Qt.LeftDockWidgetArea)

        ec, el = card()
        self.e_table = grid.table()
        self.e_table.verticalHeader().setVisible(False)
        self.e_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.e_table.cellDoubleClicked.connect(lambda r, c: _open(self.exh[r]["url"]) if r < len(self.exh) else None)
        el.addWidget(self.e_table, 1)
        row = QHBoxLayout()
        b = QPushButton("Save to library")
        b.setToolTip("Download the selected document(s) and index the text for search")
        b.clicked.connect(self._save_selected)
        row.addWidget(b)
        b2 = QPushButton("Open")
        b2.setToolTip("Open the selected document(s); with none selected, opens the selected filing")
        b2.clicked.connect(self._open_exhibits)
        row.addWidget(b2)
        row.addStretch()
        el.addLayout(row)
        self.e_note = grid.note("Select a filing. Press releases and decks are usually Ex 99.1 / 99.2 on 8-Ks.")
        el.addWidget(self.e_note)
        p_e = self.add_panel("exhibits", "DOCUMENTS IN THE FILING", ec, below=p_f)

        lc, ll = card()
        lb = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search titles and full text of everything in the library")
        self.search.textChanged.connect(self.render_library)
        lb.addWidget(self.search, 1)
        for text, slot in (("Add files…", self._add_files), ("Remove", self._remove)):
            bb = QPushButton(text)
            bb.clicked.connect(slot)
            lb.addWidget(bb)
        ll.addLayout(lb)
        self.l_table = DropTable()
        self.l_table.setShowGrid(False)
        self.l_table.setAlternatingRowColors(True)
        self.l_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.l_table.verticalHeader().setVisible(False)
        self.l_table.verticalHeader().setDefaultSectionSize(26)
        self.l_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.l_table.dropped.connect(self._import)
        self.l_table.cellDoubleClicked.connect(lambda r, c: _open(self.docs[r]["path"]) if r < len(self.docs) else None)
        ll.addWidget(self.l_table, 1)
        ll.addWidget(grid.note("Drag files here (transcripts, decks, notes, PDFs). They're copied into this "
                               "company's library folder and their text is indexed. Double-click to open."))
        p_l = self.add_panel("library", "LIBRARY  ·  THIS COMPANY", lc, right_of=p_f)

        kc, kl = card()
        row2 = QHBoxLayout()
        self.ir = QLineEdit()
        self.ir.setPlaceholderText("Investor relations page URL (saved with this company)")
        self.ir.editingFinished.connect(lambda: self.changed.emit(self.body()))
        row2.addWidget(self.ir, 1)
        ob = QPushButton("Open")
        ob.clicked.connect(lambda: _open(self.ir.text().strip()))
        row2.addWidget(ob)
        kl.addLayout(row2)
        self.transcripts = QLineEdit()
        self.transcripts.setPlaceholderText("Where you get transcripts for this name (URL), if anywhere")
        self.transcripts.editingFinished.connect(lambda: self.changed.emit(self.body()))
        kl.addWidget(self.transcripts)
        kl.addWidget(grid.note("Free transcripts aren't reliably available from an official source, so drop "
                               "them into the library when you get them."))
        self.add_panel("links", "LINKS", kc, below=p_l)
        self.resizeDocks([p_f, p_l], [820, 700], Qt.Horizontal)
        self.resizeDocks([p_f, p_e], [520, 330], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_company(self, cik: str, filings: list[dict] | None, body: dict | None):
        self.cik = cik
        self.filings = filings or []
        body = body or {}
        self.ir.setText(body.get("ir_url", ""))
        self.transcripts.setText(body.get("transcripts_url", ""))
        self.exh = []
        self.render_filings()
        self.render_exhibits()
        self.render_library()

    def body(self) -> dict:
        return {"ir_url": self.ir.text().strip(), "transcripts_url": self.transcripts.text().strip()}

    @staticmethod
    def _rows(t):
        return sorted({i.row() for i in t.selectedItems()})

    def render_filings(self, *_):
        self.shown = L.filter_filings(self.filings, self.cat.currentText(), self.q.text().strip())
        grid.reset(self.f_table, [""] * len(self.shown), ["Filed", "Form", "What", "Period"])
        for i, f in enumerate(self.shown):
            what = L.describe_items(f.get("items", "")) or f.get("desc", "")
            for j, (t, c, right) in enumerate([(f["filed"], theme.MUTED, False), (f["form"], theme.AMBER, False),
                                              (what, None, False), (f.get("report", ""), theme.MUTED, False)]):
                self.f_table.setItem(i, j, grid.item(t, self.mono if j in (0, 3) else None, color=c, right=right,
                                                     tip=f["url"]))
        theme.fit_columns(self.f_table)
        if not self.filings:
            self.e_note.setText("Filing index not loaded yet (refresh from SEC).")

    def _filing_selected(self):
        rows = self._rows(self.f_table)
        if not rows or rows[0] >= len(self.shown) or self.sec is None:
            return
        self.current = self.shown[rows[0]]
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.exh = self.sec.exhibits(self.current)
            self.e_note.setText(f"{self.current['form']} filed {self.current['filed']}: {len(self.exh)} documents.")
        except Exception as e:  # noqa: BLE001
            self.exh = []
            self.e_note.setText(f"Couldn't list the filing's documents: {e}")
        finally:
            QApplication.restoreOverrideCursor()
        self.render_exhibits()

    def render_exhibits(self):
        grid.reset(self.e_table, [""] * len(self.exh), ["Type", "File", "In library"])
        for i, x in enumerate(self.exh):
            have = self.store.has_document_source(self.cik, x["url"]) if self.store and self.cik else False
            for j, (t, c) in enumerate([(x["kind"], theme.AMBER if x["kind"].startswith("Ex 99") else None),
                                        (x["name"], None), ("✓" if have else "", theme.ACCENT)]):
                self.e_table.setItem(i, j, grid.item(t, color=c, right=False, tip=x["url"]))
        theme.fit_columns(self.e_table)

    def _open_filing(self):
        rows = [r for r in self._rows(self.f_table) if r < len(self.shown)]
        if not rows and self.f_table.currentRow() >= 0:
            rows = [self.f_table.currentRow()]
        for r in rows[:5]:
            _open(self.shown[r]["url"])

    def _open_exhibits(self):
        rows = [r for r in self._rows(self.e_table) if r < len(self.exh)]
        if not rows and self.e_table.currentRow() >= 0 and self.e_table.currentRow() < len(self.exh):
            rows = [self.e_table.currentRow()]
        if rows:
            for r in rows[:5]:
                _open(self.exh[r]["url"])
        else:
            self._open_filing()

    def _save_selected(self):
        if self.sec is None or self.current is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        n = 0
        try:
            for r in self._rows(self.e_table):
                if r >= len(self.exh):
                    continue
                x = self.exh[r]
                title = f"{self.current['form']} {x['kind']} ({self.current['filed']})"
                if self.sec.save(self.store, self.cik, x["url"], title, f"{self.current['form']} {x['kind']}",
                                 self.current["filed"]) >= 0:
                    n += 1
            self.e_note.setText(f"Saved {n} document(s) to the library.")
        except Exception as e:  # noqa: BLE001
            self.e_note.setText(f"Download failed: {e}")
        finally:
            QApplication.restoreOverrideCursor()
        self.render_exhibits()
        self.render_library()

    def render_library(self, *_):
        if self.store is None or self.cik is None:
            return
        q = self.search.text().strip()
        self.docs = self.store.documents(self.cik, q)
        grid.reset(self.l_table, [""] * len(self.docs), ["Date", "Title", "Kind", "Match" if q else "Added"])
        for i, d in enumerate(self.docs):
            last = L.snippet(d.get("text") or "", q) if q else (d["added_at"] or "")[:10]
            for j, (t, c) in enumerate([((d.get("doc_date") or "")[:10], theme.MUTED), (d["title"], None),
                                        (d.get("kind") or "", theme.AMBER), (last, theme.MUTED)]):
                self.l_table.setItem(i, j, grid.item(t, color=c, right=False, tip=d["path"]))
        theme.fit_columns(self.l_table)
        self.l_table.setColumnWidth(3, min(self.l_table.columnWidth(3), 520))

    def _import(self, paths):
        if self.store is None or self.cik is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                if p.is_file():
                    L.import_file(self.store, self.cik, p)
        finally:
            QApplication.restoreOverrideCursor()
        self.render_library()

    def _add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add to library")
        if files:
            self._import([Path(f) for f in files])

    def _remove(self):
        for r in reversed(self._rows(self.l_table)):
            if r < len(self.docs):
                self.store.remove_document(self.docs[r]["id"])
        self.render_library()
