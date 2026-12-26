"""OWNERSHIP tab: insider trades (Form 4), 5%+ holders (13D/G), institutions, managers you watch."""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QLineEdit, QPushButton, QTableWidget

from .. import ownership as O
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage


def _n(k):
    return f"{k} insider" + ("" if k == 1 else "s")


def _mm(v):
    return "" if v is None else f"{v / 1e6:,.1f}"


class Fetcher(QObject):
    """Downloads Form 4s, 13D/Gs and Yahoo's institution list off the UI thread (file cache only).

    Results arrive progressively: institutions (one Yahoo call) first, then 5%+ holders, then insider
    transactions in batches while the remaining Form 4s download concurrently."""
    progress = Signal(int, int)
    institutions = Signal(str, object)   # cik, Yahoo dict
    holders = Signal(str, object)        # cik, big_holders list
    partial = Signal(str, object)        # cik, insider transactions so far
    done = Signal(str, object)           # cik, institutions dict or None

    def __init__(self, client, filings, ticker, cik=""):
        super().__init__()
        self.client, self.filings, self.ticker, self.cik = client, filings, ticker, str(cik or "")

    def run(self):
        inst = None
        try:
            inst = O.institutions(self.ticker) if self.ticker else None
        except Exception:  # noqa: BLE001
            inst = None
        if inst is not None:
            self.institutions.emit(self.cik, inst)
        try:
            self.holders.emit(self.cik, self.client.big_holders(self.filings, cache_only=False))
        except Exception:  # noqa: BLE001 - shown as "couldn't be read" by the cached pass
            pass
        try:
            self.client.insider_txns(self.filings, progress=lambda i, n: self.progress.emit(i, n),
                                     cache_only=False,
                                     partial=lambda tx: self.partial.emit(self.cik, tx))
        except Exception:  # noqa: BLE001
            pass
        self.done.emit(self.cik, inst)


class OwnershipPage(PanelPage):
    page_key = "ownership"
    watch_changed = Signal(list)      # manager CIKs, shared across companies

    def __init__(self, client=None):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.client = client
        self.cik = self.ticker = self.name = None
        self.filings: list[dict] = []
        self.summary = None
        self.holders: list[dict] = []
        self.watch_ciks: list[str] = []
        self.rows: list[dict] = []
        self._fetched_for = None
        self._fthread = None

        sc, sl = card()
        bar = QHBoxLayout()
        b = QPushButton("Check for new filings")
        b.setToolTip("Loads automatically when you open this tab. Each Form 4 is downloaded once from SEC "
                     "(several at a time, within SEC's rate limit); later loads use the saved copies.")
        b.clicked.connect(lambda: self.fetch(force=True))
        bar.addWidget(b)
        bar.addStretch()
        sl.addLayout(bar)
        self.stats = grid.table()
        sl.addWidget(self.stats, 1)
        self.status = grid.note("")
        sl.addWidget(self.status)
        sc.setMinimumWidth(420)
        sc.setMaximumWidth(520)
        p_s = self.add_panel("summary", "INSIDERS  ·  LAST 12 MONTHS", sc, Qt.LeftDockWidgetArea)

        tc, tl = card()
        self.filter = QComboBox()
        self.filter.addItems(["Open-market buys and sales", "Buys only", "All transactions"])
        self.filter.currentIndexChanged.connect(self.render_txns)
        tl.addWidget(self.filter)
        self.txns = grid.table()
        self.txns.verticalHeader().setVisible(False)
        self.txns.setSelectionBehavior(QTableWidget.SelectRows)
        self.txns.cellDoubleClicked.connect(self._open_txn)
        tl.addWidget(self.txns, 1)
        tl.addWidget(grid.note("Only open-market buys (P) and sales (S) count in the summary. Grants, exercises, tax "
                               "withholding and gifts are listed under All. Joint filers of one trade are shown once. "
                               "Double-click to open the filing."))
        p_t = self.add_panel("trades", "INSIDER TRADES", tc, right_of=p_s)

        pc, pl = card()
        self.people = grid.table()
        self.people.verticalHeader().setVisible(False)
        pl.addWidget(self.people, 1)
        p_p = self.add_panel("people", "BY INSIDER  ·  12 MONTHS ($mm)", pc, below=p_s)

        hc, hl = card()
        self.h_table = grid.table()
        self.h_table.verticalHeader().setVisible(False)
        self.h_table.cellDoubleClicked.connect(self._open_holder)
        hl.addWidget(self.h_table, 1)
        hl.addWidget(grid.note("Schedule 13D = may seek influence or control; 13G = passive. XML filings (2025 on) "
                               "show holder and %; older ones are links."))
        p_h = self.add_panel("holders", "5%+ HOLDERS  ·  13D / 13G", hc, below=p_t)

        ic, il = card()
        ib = QHBoxLayout()
        bi = QPushButton("Reload institutions")
        bi.clicked.connect(self.load_institutions)
        ib.addWidget(bi)
        ib.addStretch()
        il.addLayout(ib)
        self.inst = grid.table()
        self.inst.verticalHeader().setVisible(False)
        il.addWidget(self.inst, 1)
        self.inst_note = grid.note("Top 10 from Yahoo Finance (compiled from 13F filings, so up to a quarter old).")
        il.addWidget(self.inst_note)
        p_i = self.add_panel("institutions", "INSTITUTIONS", ic, right_of=p_h)

        wc, wl = card()
        wb = QHBoxLayout()
        self.w_add = QLineEdit()
        self.w_add.setPlaceholderText("Manager CIK (e.g. 1067983 = Berkshire Hathaway)")
        self.w_add.returnPressed.connect(self._add_manager)
        wb.addWidget(self.w_add, 1)
        for text, slot in (("Add", self._add_manager), ("Remove", self._remove_manager), ("Check", self.load_watched)):
            bb = QPushButton(text)
            bb.clicked.connect(slot)
            wb.addWidget(bb)
        wl.addLayout(wb)
        self.w_table = grid.table()
        self.w_table.verticalHeader().setVisible(False)
        self.w_table.setSelectionBehavior(QTableWidget.SelectRows)
        wl.addWidget(self.w_table, 1)
        wl.addWidget(grid.note("Managers you follow, same list for every company. Their latest two 13F-HRs, matched "
                               "on this company's CUSIP (or its name)."))
        self.add_panel("watched", "MANAGERS YOU WATCH", wc, below=p_i)
        self.resizeDocks([p_s, p_t], [460, 1100], Qt.Horizontal)
        self.resizeDocks([p_t, p_h], [480, 330], Qt.Vertical)
        self.finish_layout()

    # ----- data -----
    def set_company(self, cik, ticker, name, filings, watch_ciks):
        self.cik, self.ticker, self.name, self.filings = cik, ticker, name, filings or []
        self.watch_ciks = list(watch_ciks or [])
        self.inst.clear()
        self.inst.setRowCount(0)
        self._fetched_for = None               # the tables were just emptied, so fill them again
        self.w_table.clear()
        self.w_table.setRowCount(0)
        self.load(cache_only=True)
        self._render_watch_list()
        if self.isVisible():
            self.fetch()

    def showEvent(self, e):
        super().showEvent(e)
        self.fetch()

    def fetch(self, force: bool = False):
        """Fill the tab on first open for each company, in the background."""
        if self.client is None or not self.cik or getattr(self, "_fthread", None) is not None:
            return
        if self._fetched_for == self.cik and not force:
            return
        self._fetched_for = self.cik
        cik = self.cik
        self.status.setText("Loading insider filings and holders from SEC…")
        self._fthread = QThread(self)
        self._fetcher = Fetcher(self.client, list(self.filings), self.ticker, cik)
        self._fetcher.moveToThread(self._fthread)
        self._fthread.started.connect(self._fetcher.run)
        # queued explicitly: these touch widgets, and the fetcher emits from its worker thread
        self._fetcher.progress.connect(self._progress, Qt.QueuedConnection)
        self._fetcher.institutions.connect(self._partial_institutions, Qt.QueuedConnection)
        self._fetcher.holders.connect(self._partial_holders, Qt.QueuedConnection)
        self._fetcher.partial.connect(self._partial_txns, Qt.QueuedConnection)
        self._fetcher.done.connect(self._fetched, Qt.QueuedConnection)
        self._fetcher.done.connect(self._fthread.quit)
        self._fthread.finished.connect(self._thread_done)
        self._fthread.start()

    def _thread_done(self):
        self._fthread = None
        if self.cik != self._fetched_for:      # company changed while loading
            self.fetch()

    def _progress(self, i, n):
        self.status.setText(f"Downloading Form 4s: {i + 1} of {n}…")

    def _partial_institutions(self, cik, inst):
        if cik == str(self.cik):
            self._show_institutions(inst)

    def _partial_holders(self, cik, holders):
        if cik == str(self.cik):
            self.holders = holders
            self.render_holders()

    def _partial_txns(self, cik, tx):
        """Show what has arrived so far while the remaining Form 4s download."""
        if cik != str(self.cik):
            return
        self.summary = O.summarise(tx)
        status = self.status.text()
        self.render()
        self.status.setText(status)

    def _fetched(self, cik, inst):
        if cik != str(self.cik):
            return
        self.load(cache_only=True)
        if self.watch_ciks:
            self.load_watched()

    def wait(self):
        t = getattr(self, "_fthread", None)
        if t is not None:
            t.quit()
            t.wait(5000)

    def load(self, cache_only=True):
        if self.client is None:
            return
        if not cache_only:
            QApplication.setOverrideCursor(Qt.WaitCursor)

        def prog(i, n):
            self.status.setText(f"Downloading Form 4s: {i + 1} of {n}…")
            QApplication.processEvents()
        try:
            tx, errors, missing = self.client.insider_txns(self.filings, progress=None if cache_only else prog,
                                                           cache_only=cache_only)
            self.holders = self.client.big_holders(self.filings, cache_only=cache_only)
        except Exception as e:  # noqa: BLE001
            tx, errors, missing = [], [str(e)[:120]], 0
        finally:
            if not cache_only:
                QApplication.restoreOverrideCursor()
        self.summary = O.summarise(tx)
        n4 = len([f for f in self.filings if f["form"] in O.FORM4])
        msg = f"{len(self.summary['txns'])} transactions from saved Form 4s." if tx else "No Form 4s loaded yet."
        if missing:
            msg += f" {missing} filings from the last 2 years not downloaded yet."
        if errors:
            msg += f" {len(errors)} couldn't be read."
        self.status.setText(msg + f" ({n4} Form 4s in SEC's recent index.)")
        self.render()

    def load_institutions(self):
        if not self.ticker:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            d = O.institutions(self.ticker)
        except Exception as e:  # noqa: BLE001
            self.inst_note.setText(f"Yahoo unavailable: {type(e).__name__}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._show_institutions(d)

    def _show_institutions(self, d):
        sp = d["split"]
        rows = d["top"]
        grid.reset(self.inst, [""] * len(rows), ["Holder", "As of", "% held", "Shares (mm)", "Q/Q change"])
        for i, r in enumerate(rows):
            ch = r["change"]
            for j, (t, c, right) in enumerate([(r["holder"], None, False), (r["date"], theme.MUTED, False),
                                               (grid.fmt(r["pct"], "%"), None, True), (_mm(r["shares"]), None, True),
                                               (f"{ch:+.1%}" if ch is not None else "",
                                                theme.ACCENT if (ch or 0) > 0 else theme.RED if (ch or 0) < 0 else None, True)]):
                self.inst.setItem(i, j, grid.item(t, self.mono if right else None, color=c, right=right))
        theme.fit_columns(self.inst)
        self.inst_note.setText("Yahoo sent no holders this time. Try Reload institutions in a minute.")
        if sp:
            self.inst_note.setText(
                f"Insiders hold {sp.get('insidersPercentHeld', 0):.1%}, institutions {sp.get('institutionsPercentHeld', 0):.1%} "
                f"({sp.get('institutionsCount', 0):,.0f} holders). Top 10 from Yahoo Finance, compiled from 13Fs.")

    def load_watched(self):
        if not self.client or not self.watch_ciks:
            return
        cusip = next((h["cusip"] for h in self.holders if h.get("cusip")), "")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = self.client.watched(self.watch_ciks, cusip, self.name or "")
        finally:
            QApplication.restoreOverrideCursor()
        grid.reset(self.w_table, [""] * len(res), ["Manager", "Quarter", "Shares (mm)", "Value ($mm)", "vs prior Q"])
        for i, r in enumerate(res):
            ch = r.get("change")
            cht = ch if isinstance(ch, str) else (f"{ch:+.1%}" if ch is not None else ("not held" if not r.get("error") else r["error"]))
            col = theme.ACCENT if ch == "new" or (isinstance(ch, float) and ch > 0) else \
                theme.RED if ch == "exited" or (isinstance(ch, float) and ch < 0) else theme.MUTED
            for j, (t, c, right) in enumerate([(r["manager"], None, False), (r.get("quarter") or "", theme.MUTED, False),
                                               (_mm(r.get("shares")), None, True), (_mm(r.get("value")), None, True),
                                               (cht, col, True)]):
                self.w_table.setItem(i, j, grid.item(t, self.mono if right else None, color=c, right=right))
        theme.fit_columns(self.w_table)

    def _render_watch_list(self):
        grid.reset(self.w_table, [""] * len(self.watch_ciks), ["Manager CIK", "", "", "", ""])
        for i, c in enumerate(self.watch_ciks):
            self.w_table.setItem(i, 0, grid.item(c, self.mono, right=False))
        theme.fit_columns(self.w_table)

    def _add_manager(self):
        c = "".join(ch for ch in self.w_add.text() if ch.isdigit())
        if c and str(int(c)) not in self.watch_ciks:
            self.watch_ciks.append(str(int(c)))
            self.watch_changed.emit(self.watch_ciks)
            self._render_watch_list()
        self.w_add.clear()

    def _remove_manager(self):
        rows = sorted({i.row() for i in self.w_table.selectedItems()}, reverse=True)
        for r in rows:
            if r < len(self.watch_ciks):
                del self.watch_ciks[r]
        if rows:
            self.watch_changed.emit(self.watch_ciks)
            self._render_watch_list()

    # ----- view -----
    def render(self):
        s = self.summary or O.summarise([])
        lines = [("Open-market buys", f"${s['buy_value_12m'] / 1e6:,.2f}M", _n(s["buyers_12m"])),
                 ("Open-market sales", f"${s['sell_value_12m'] / 1e6:,.2f}M", _n(s["sellers_12m"])),
                 ("  of which under 10b5-1 plans", f"${s['sell_plan_12m'] / 1e6:,.2f}M", "pre-scheduled"),
                 ("Cluster buys (3+ in 90 days, 2 yrs)", str(len(s["clusters"])),
                  "; ".join(f"{c['start']}: {len(c['people'])}" for c in s["clusters"]))]
        grid.reset(self.stats, [l[0] for l in lines], ["", ""])
        self.stats.horizontalHeader().setVisible(False)
        for i, (_l, v, n) in enumerate(lines):
            self.stats.setItem(i, 0, grid.item(v, self.mono, color=theme.ACCENT if i == 0 and s["buy_value_12m"] else None))
            self.stats.setItem(i, 1, grid.item(n, color=theme.MUTED, right=False))
        theme.fit_columns(self.stats)

        people = s["people"]
        grid.reset(self.people, [""] * len(people), ["Insider", "Role", "Bought", "Sold", "10b5-1", "Owns after (mm)"])
        for i, p in enumerate(people):
            for j, (t, c, right) in enumerate([(p["owner"], None, False), (p["role"], theme.MUTED, False),
                                               (_mm(p["bought"]) if p["bought"] else "", theme.ACCENT, True),
                                               (_mm(p["sold"]) if p["sold"] else "", theme.RED, True),
                                               (_mm(p["sold_plan"]) if p["sold_plan"] else "", theme.MUTED, True),
                                               (_mm(p["after"]), None, True)]):
                self.people.setItem(i, j, grid.item(t, self.mono if right else None, color=c, right=right))
        theme.fit_columns(self.people)
        self.people.setColumnWidth(0, min(self.people.columnWidth(0), 200))
        self.people.setColumnWidth(1, min(self.people.columnWidth(1), 180))
        self.render_txns()
        self.render_holders()

    def render_txns(self, *_):
        s = self.summary or O.summarise([])
        f = self.filter.currentIndex()
        rows = [t for t in s["txns"] if f == 2 or t["code"] == "P" or (f == 0 and t["code"] == "S")]
        self.rows = rows
        grid.reset(self.txns, [""] * len(rows), ["Date", "Insider", "Role", "Type", "Shares", "Price", "Value ($mm)",
                                                 "Owns after", "10b5-1", "Also filed by"])
        for i, t in enumerate(rows):
            col = theme.ACCENT if t["code"] == "P" else theme.RED if t["code"] == "S" else theme.MUTED
            cells = [(t["date"], theme.MUTED, True), (t["owner"], None, False), (t["role"], theme.MUTED, False),
                     (t["what"], col, False), (f"{t['shares']:,.0f}" if t["shares"] else "", None, True),
                     (f"{t['price']:,.2f}" if t["price"] else "", None, True), (_mm(t["value"]), col, True),
                     (f"{t['after']:,.0f}" if t["after"] else "", theme.MUTED, True), ("yes" if t["plan"] else "", theme.MUTED, False),
                     (", ".join(t.get("also", []))[:60], theme.MUTED, False)]
            for j, (txt, c, mono) in enumerate(cells):
                self.txns.setItem(i, j, grid.item(txt, self.mono if mono else None, color=c, right=mono and j > 0))
        theme.fit_columns(self.txns)
        self.txns.setColumnWidth(1, min(self.txns.columnWidth(1), 240))
        self.txns.setColumnWidth(2, min(self.txns.columnWidth(2), 240))

    def render_holders(self):
        rows, seen = [], set()
        for h in self.holders:                 # newest first: keep each holder's latest filing
            if h["holders"]:
                for p in h["holders"]:
                    if p["name"].lower() in seen:
                        continue
                    seen.add(p["name"].lower())
                    rows.append((h, p))
            else:
                rows.append((h, None))
        self._hrows = rows
        grid.reset(self.h_table, [""] * len(rows), ["Filed", "Form", "Holder", "Shares (mm)", "% of class"])
        for i, (h, p) in enumerate(rows):
            is13d = "13D" in h["form"]
            cells = [(h["filed"], theme.MUTED, False), (h["form"].replace("SCHEDULE", "SC"), theme.AMBER if is13d else None, False),
                     (p["name"] if p else "open filing to see", None if p else theme.FAINT, False),
                     (_mm(p["shares"]) if p else "", None, True), (grid.fmt(p["pct"], "%") if p else "", None, True)]
            for j, (t, c, right) in enumerate(cells):
                self.h_table.setItem(i, j, grid.item(t, self.mono if right else None, color=c, right=right, tip=h["url"]))
        theme.fit_columns(self.h_table)
        self.h_table.setColumnWidth(2, min(self.h_table.columnWidth(2), 230))

    def _open_txn(self, r, _c):
        if r < len(self.rows) and self.rows[r].get("url"):
            QDesktopServices.openUrl(QUrl(self.rows[r]["url"]))

    def _open_holder(self, r, _c):
        if r < len(getattr(self, "_hrows", [])):
            QDesktopServices.openUrl(QUrl(self._hrows[r][0]["url"]))
