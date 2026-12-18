"""NEWS tab: headlines and 8-Ks, binned by estimated EPS impact against your Where to Care threshold."""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
)

from .. import news as N
from ..analysis import factors as F
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

BINS = [("material", "MATERIAL  ·  EST. EPS IMPACT ≥ THRESHOLD"),
        ("unsized", "UNSIZED BUT ON A CRITICAL FACTOR OR A KEY 8-K ITEM"),
        ("below", "BELOW THRESHOLD OR NOT LINKED")]
COLS = ["Date", "Headline", "Sources", "Zone", "Est. EPS impact", "Factor"]
VERDICTS = ["Auto", "material", "not material"]


class NewsPage(PanelPage):
    page_key = "news"
    changed = Signal(dict)          # feed URL / window, saved with the company
    journal = Signal(str)           # text to add to the Journal

    def __init__(self, store=None, client=None):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.store, self.client = store, client
        self.cik = self.ticker = self.name = None
        self.filings: list[dict] = []
        self.items: list[dict] = []
        self.overrides: dict = {}
        self.factors: list[dict] = []
        self.crit: list[int] = []
        self.active: dict = {}
        self.revenue = None
        self.segments: dict = {}
        self.bins: dict = {k: [] for k, _ in BINS}
        self.current = None
        self._loading = False
        self.tables: dict = {}

        docks = {}
        for key, title in BINS:
            c, lay = card()
            if key == "material":
                bar = QHBoxLayout()
                self.refresh_btn = QPushButton("Refresh news")
                self.refresh_btn.clicked.connect(self.refresh)
                bar.addWidget(self.refresh_btn)
                self.days = QComboBox()
                self.days.addItems(["30 days", "90 days", "180 days", "365 days"])
                self.days.setCurrentIndex(1)
                self.days.currentIndexChanged.connect(lambda _i: self.changed.emit(self.body()))
                bar.addWidget(self.days)
                self.feed = QLineEdit()
                self.feed.setPlaceholderText("IR press-release RSS / Atom feed URL (optional, saved with this company)")
                self.feed.editingFinished.connect(lambda: self.changed.emit(self.body()))
                bar.addWidget(self.feed, 1)
                lay.addLayout(bar)
                self.status = grid.note("")
                lay.addWidget(self.status)
            if key == "below":
                self.show_below = QCheckBox("Show")
                self.show_below.toggled.connect(lambda _b: self.render())
                lay.addWidget(self.show_below)
            t = grid.table()
            t.verticalHeader().setVisible(False)
            t.setSelectionBehavior(QTableWidget.SelectRows)
            t.setSelectionMode(QTableWidget.SingleSelection)
            t.itemSelectionChanged.connect(lambda k=key: self._selected(k))
            t.cellDoubleClicked.connect(lambda r, c, k=key: self._open_row(k, r))
            lay.addWidget(t, 1)
            self.tables[key] = t
            docks[key] = (title, c)

        dc, dl = card()
        self.d_title = QLabel("Select an item.")
        self.d_title.setWordWrap(True)
        self.d_title.setStyleSheet(f"color: {theme.TEXT}; font-size: 15px; font-weight: 600; background: transparent;")
        dl.addWidget(self.d_title)
        self.d_meta = grid.note("", theme.MUTED)
        dl.addWidget(self.d_meta)
        self.d_quote = grid.note("", theme.TEXT)
        dl.addWidget(self.d_quote)
        self.d_formula = grid.note("", theme.ACCENT)
        dl.addWidget(self.d_formula)
        self.d_prior = grid.note("", theme.AMBER)
        dl.addWidget(self.d_prior)

        g = QGridLayout()
        self.e_zone = QComboBox()
        for z, label in F.ZONES.items():
            self.e_zone.addItem(f"{z}  {label}", z)
        self.e_zone.currentIndexChanged.connect(self._zone_changed)
        self.e_size = QLineEdit()
        self.e_size.setPlaceholderText("number")
        self.e_unit = QComboBox()
        self.e_rec = QCheckBox("Recurring")
        self.e_factor = QComboBox()
        self.e_verdict = QComboBox()
        self.e_verdict.addItems(VERDICTS)
        for r, (lab, w) in enumerate([("Zone", self.e_zone), ("Size", self.e_size), ("Unit", self.e_unit),
                                      ("", self.e_rec), ("Critical factor", self.e_factor), ("Your call", self.e_verdict)]):
            ll = QLabel(lab)
            ll.setStyleSheet(f"color: {theme.MUTED}; background: transparent;")
            g.addWidget(ll, r, 0)
            g.addWidget(w, r, 1)
        dl.addLayout(g)
        row = QHBoxLayout()
        for text, slot in (("Apply", self._apply), ("Reset to auto", self._reset), ("Open", self._open_current),
                           ("Add to Journal", self._to_journal)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        dl.addLayout(row)
        dl.addWidget(grid.note(
            "Rules only. The app sizes an item only when the pattern is unambiguous (buyback $, restructuring "
            "charge $, cost savings $, price increase %, annual contract $). Anything else shows the figure it "
            "found but stays unsized: a deal price is not acquired revenue and a stock move is not an earnings "
            "impact. Your edits are saved per item and win over the rules."))
        dl.addStretch()
        p_m = self.add_panel("material", *docks["material"], Qt.LeftDockWidgetArea)
        p_d = self.add_panel("detail", "ITEM  ·  SIZE IT YOURSELF", dc, right_of=p_m)
        p_u = self.add_panel("unsized", *docks["unsized"], below=p_m)
        p_b = self.add_panel("below", *docks["below"], below=p_u)
        docks = {"material": p_m, "unsized": p_u, "below": p_b}
        self.resizeDocks([docks["material"], p_d], [1120, 440], Qt.Horizontal)
        self.resizeDocks([docks["material"], docks["unsized"], docks["below"]], [330, 300, 260], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_company(self, cik, ticker, name, filings, body):
        self.cik, self.ticker, self.name, self.filings = cik, ticker, name, filings or []
        body = body or {}
        self._loading = True
        self.feed.setText(body.get("feed_url", ""))
        i = self.days.findText(f"{body.get('days', 90)} days")
        self.days.setCurrentIndex(i if i >= 0 else 1)
        self._loading = False
        self.current = None
        self.items, self.overrides = (self.store.news(cik) if self.store and cik else ([], {}))
        if not self.items:
            # 8-Ks need no network beyond SEC's index, which is already loaded.
            self.items = N.dedupe(N.from_8ks(self.filings, self._since()))
            if self.store and cik:
                self.store.save_news(cik, self.items)
        self.status.setText(f"{len(self.items)} items stored. Refresh to fetch headlines." if self.items else
                            "Nothing stored yet. Refresh to fetch headlines.")
        self.render()

    def set_context(self, factors: list[dict], active: dict, revenue, segments: dict | None):
        self.factors = factors or []
        self.crit = F.critical(self.factors)
        self.active, self.revenue, self.segments = active or {}, revenue, segments or {}
        self._fill_factor_combo()
        self.render()

    def body(self) -> dict:
        return {"feed_url": self.feed.text().strip(), "days": int(self.days.currentText().split()[0])}

    def _since(self):
        from datetime import date, timedelta
        return (date.today() - timedelta(days=365)).isoformat()

    def refresh(self):
        if self.client is None or not self.cik:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            items, errors = self.client.fetch(self.ticker or "", self.name or "", self.feed.text().strip(),
                                              self.filings, self.body()["days"])
        finally:
            QApplication.restoreOverrideCursor()
        if self.store:
            self.store.save_news(self.cik, items)
            self.items, self.overrides = self.store.news(self.cik)
        else:
            self.items = items
        msg = f"{len(items)} items after dedupe."
        if errors:
            msg += "  Couldn't reach: " + "; ".join(errors)
        self.status.setText(msg)
        self.render()

    # ----- view -----
    def _fill_factor_combo(self):
        self.e_factor.blockSignals(True)
        self.e_factor.clear()
        self.e_factor.addItem("(none)", None)
        for i, f in enumerate(self.factors):
            star = "★ " if i in self.crit else ""
            self.e_factor.addItem(f"{star}{f.get('text', '')[:60]}", i)
        self.e_factor.blockSignals(False)

    def render(self):
        self.bins = N.bin_items(self.items, self.factors, self.crit, self.active, self.revenue, self.segments,
                                self.overrides)
        m = self.active.get("materiality", 0.05) or 0.05
        for key, _t in BINS:
            rows = self.bins[key]
            t = self.tables[key]
            if key == "below":
                self.show_below.setText(f"Show {len(rows)} hidden items")
                t.setVisible(self.show_below.isChecked())
            t.blockSignals(True)
            grid.reset(t, [""] * len(rows), COLS)
            for i, r in enumerate(rows):
                tg, imp = r["tags"], r["impact"]
                fi = tg.get("factor")
                fname = self.factors[fi]["text"] if fi is not None and fi < len(self.factors) else ""
                pct = imp.get("pct")
                pcol = theme.ACCENT if pct is not None and abs(pct) >= m else theme.MUTED
                ov = bool(r["override"])
                cells = [(r.get("date", ""), theme.MUTED, self.mono, False),
                         (r["title"], theme.BLUE if ov else None, None, False),
                         (", ".join(r.get("sources", []))[:60], theme.MUTED, None, False),
                         (tg.get("zone", ""), theme.AMBER, self.mono, False),
                         (f"{pct:+.1%}" if pct is not None else (tg.get("candidate") and f"found {tg['candidate']}" or ""),
                          pcol, self.mono, True),
                         (("★ " if tg.get("critical") else "") + fname[:50], None, None, False)]
                for j, (txt, col, font, right) in enumerate(cells):
                    t.setItem(i, j, grid.item(txt, font, color=col, right=right,
                                              tip=imp.get("formula") or r.get("summary", "")))
            theme.fit_columns(t)
            t.setColumnWidth(1, min(t.columnWidth(1), 480))
            t.blockSignals(False)
        self._show_detail()

    def _row(self, key, r):
        rows = self.bins.get(key, [])
        return rows[r] if 0 <= r < len(rows) else None

    def _selected(self, key):
        sel = self.tables[key].selectedItems()
        if not sel:
            return
        row = self._row(key, sel[0].row())
        if row:
            self.current = row["key"]
            for k, t in self.tables.items():
                if k != key:
                    t.blockSignals(True)
                    t.clearSelection()
                    t.blockSignals(False)
            self._show_detail()

    def _find(self):
        for rows in self.bins.values():
            for r in rows:
                if r["key"] == self.current:
                    return r
        return None

    def _show_detail(self):
        r = self._find() if self.current else None
        if r is None:
            self.d_title.setText("Select an item.")
            for w in (self.d_meta, self.d_quote, self.d_formula, self.d_prior):
                w.setText("")
            return
        tg, imp = r["tags"], r["impact"]
        self.d_title.setText(r["title"])
        self.d_meta.setText(f"{r.get('date', '')}  ·  {', '.join(r.get('sources', []))}  ·  {tg.get('line', '')}")
        q = tg.get("quote") or ""
        self.d_quote.setText(f"“{q}”" if q else (r.get("summary") or "")[:400])
        if imp.get("formula"):
            self.d_formula.setText(imp["formula"])
        elif tg.get("candidate"):
            self.d_formula.setText(f"Found {tg['candidate']}, not used: the rules can't tell what it measures. "
                                   "Size it below if it matters.")
        else:
            self.d_formula.setText("No figure found. Size it below if it matters.")
        self.d_prior.setText(tg.get("prior", ""))
        self._loading = True
        self.e_zone.setCurrentIndex(max(0, self.e_zone.findData(tg.get("zone", "N"))))
        self._zone_changed()
        self.e_size.setText("" if tg.get("size") is None else f"{tg['size']:g}")
        if tg.get("unit"):
            self.e_unit.setCurrentIndex(max(0, self.e_unit.findText(tg["unit"])))
        self.e_rec.setChecked(bool(tg.get("recurring", True)))
        self.e_factor.setCurrentIndex(max(0, self.e_factor.findData(tg.get("factor"))))
        self.e_verdict.setCurrentIndex(max(0, self.e_verdict.findText(r["override"].get("verdict", "Auto"))))
        self._loading = False

    def _zone_changed(self, *_):
        z = self.e_zone.currentData() or "N"
        cur = self.e_unit.currentText()
        self.e_unit.clear()
        self.e_unit.addItems([u for u in F.SIZE_UNITS.get(z, [""]) if u])
        if cur:
            i = self.e_unit.findText(cur)
            if i >= 0:
                self.e_unit.setCurrentIndex(i)

    def _apply(self):
        r = self._find()
        if r is None or self.store is None:
            return
        try:
            size = float(self.e_size.text().replace(",", "")) if self.e_size.text().strip() else None
        except ValueError:
            size = None
        ov = {"zone": self.e_zone.currentData(), "size": size, "unit": self.e_unit.currentText(),
              "recurring": self.e_rec.isChecked(), "factor": self.e_factor.currentData()}
        if self.e_verdict.currentText() != "Auto":
            ov["verdict"] = self.e_verdict.currentText()
        ov = {k: v for k, v in ov.items() if k == "factor" or v != r["auto"].get(k)}
        if ov.get("factor") == r["auto"].get("factor"):
            ov.pop("factor")
        self.store.set_news_override(self.cik, r["key"], ov, self.active.get("materiality"))
        self.items, self.overrides = self.store.news(self.cik)
        self.render()

    def _reset(self):
        r = self._find()
        if r is None or self.store is None:
            return
        self.store.set_news_override(self.cik, r["key"], None, None)
        self.items, self.overrides = self.store.news(self.cik)
        self.render()

    def _open_row(self, key, row):
        r = self._row(key, row)
        if r and r.get("url"):
            QDesktopServices.openUrl(QUrl(r["url"]))

    def _open_current(self):
        r = self._find()
        if r and r.get("url"):
            QDesktopServices.openUrl(QUrl(r["url"]))

    def _to_journal(self):
        r = self._find()
        if r is None:
            return
        pct = r["impact"].get("pct")
        text = f"[News {r.get('date', '')}] {r['title']}\n{r.get('url', '')}"
        if pct is not None:
            text += f"\nEst. EPS impact {pct:+.1%}: {r['impact'].get('formula', '')}"
        self.journal.emit(text)
        self.status.setText("Added to the Journal.")
