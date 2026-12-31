"""The amber "New 10-Q since your work" chip in the header, and the checks that feed it and the NAMES markers.

When: a few seconds after the app starts, then every hour, saved names whose last check is a day old are looked
up on SEC in a background thread (one name at a time, through EdgarClient's pacing and cache). Opening a company
uses the filing list the load just read. Offline (VALUEWORKBENCH_OFFLINE=1) nothing goes to the network; only
lists already on disk are used. The verdict is recomputed from the store whenever your work is saved, so the chip
goes away for a piece of work as soon as you save it again after the filing.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QPushButton

from .. import staleness as S
from . import theme


class _Fetcher(QObject):
    done = Signal(dict)          # cik -> filings list, or None when it couldn't be read

    def __init__(self, ciks: list[str], user_agent: str):
        super().__init__()
        self.ciks, self.ua = ciks, user_agent

    def run(self):
        out = {}
        client = None
        try:
            from ..edgar.client import EdgarClient
            client = EdgarClient(self.ua if self.ua and "@" in self.ua else "ValueWorkbench user@example.com")
        except Exception:
            pass
        for cik in self.ciks:
            try:
                out[cik] = S.fetch_filings(cik, self.ua, client)
            except Exception:
                out[cik] = None
        self.done.emit(out)


class StaleWatcher(QObject):
    """Owns the header chip; tells the NAMES list which names have new filings."""

    def __init__(self, parent, store, watch, settings, jump, refresh_sec=None):
        super().__init__(parent)
        self.store, self.watch, self.settings = store, watch, settings
        self.jump, self.refresh_sec = jump, refresh_sec
        self.cik: str | None = None
        self.current: S.Staleness | None = None
        self._thread: QThread | None = None
        self._queued: set[str] = set()
        self.chip = QPushButton("")
        self.chip.setObjectName("StaleChip")
        self.chip.setCursor(Qt.PointingHandCursor)
        self.chip.setStyleSheet(f"QPushButton#StaleChip {{ color: {theme.AMBER}; background: {theme.AMBER_BG}; "
                                f"border: 1px solid {theme.AMBER}; border-radius: 10px; padding: 2px 10px; }}"
                                f"QPushButton#StaleChip:hover {{ background: #3a2d17; }}")
        self.chip.clicked.connect(self.show_menu)
        self.chip.hide()
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(1500)
        self._debounce.timeout.connect(self.refresh)
        store.listeners.append(self._debounce.start)       # a save may clear (or an ack sync) the reminder
        self._tick = QTimer(self)
        self._tick.setInterval(3600 * 1000)
        self._tick.timeout.connect(self.check_all)
        self._tick.start()
        QTimer.singleShot(4000, self.check_all)
        self.refresh()

    # ----- checking -----
    def saved_ciks(self) -> list[str]:
        return [cik for cik, *_ in self.store.companies() if self.watch.is_saved(cik)]

    def check_all(self, ciks: list[str] | None = None):
        cache = S.load_cache()
        want = [c for c in (ciks if ciks is not None else self.saved_ciks()) if S.due(cache, c)]
        if want:
            self._fetch(want)

    def _fetch(self, ciks: list[str]):
        if self._thread is not None:
            self._queued.update(ciks)
            return
        self._thread = QThread(self)
        self._worker = _Fetcher(ciks, self.settings.sec_user_agent)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.done.connect(self._fetched)
        self._worker.done.connect(self._thread.quit)
        self._thread.finished.connect(self._thread_done)
        self._thread.start()

    def _thread_done(self):
        self._thread = None
        if self._queued:
            q, self._queued = sorted(self._queued), set()
            self.check_all(q)

    def _fetched(self, results: dict):
        cache = S.load_cache()
        for cik, filings in results.items():
            S.record(cache, cik, filings, ok=filings is not None)
        S.save_cache(cache)
        self.refresh()

    def company_opened(self, cik: str, filings: list[dict] | None):
        """The load just read SEC's filing list (cached up to half a day); use it rather than asking again."""
        self.cik = cik
        if filings:
            cache = S.load_cache()
            S.record(cache, cik, filings)
            S.save_cache(cache)
        else:
            self.check_all([cik])
        self.refresh()

    # ----- showing -----
    def compute(self, cik: str, cache: dict | None = None) -> S.Staleness | None:
        cache = S.load_cache() if cache is None else cache
        try:
            return S.for_company(self.store, cik, S.cached_filings(cache, cik))
        except Exception:
            return None

    def refresh(self):
        cache = S.load_cache()
        marks = {}
        for cik in self.saved_ciks():
            st = self.compute(cik, cache)
            if st:
                marks[cik] = st
        self.current = self.compute(self.cik, cache) if self.cik else None
        if self.cik and self.current:
            marks[self.cik] = self.current
        self.watch.set_stale(marks)
        st = self.current
        if not st:
            self.chip.hide()
            return
        more = f"  +{len(st.filings) - 1} more" if len(st.filings) > 1 else ""
        self.chip.setText(f"●  New {st.marker()} since your work{more}")
        self.chip.setToolTip(st.summary() + "\n\nClick for the filing, the tabs it touches, and Mark reviewed.")
        self.chip.show()

    def show_menu(self):
        """One flat menu (no submenus, so it works the same in the browser version)."""
        st = self.current
        if not st:
            return
        m = QMenu(self.chip)
        head = m.addAction("Filed since you last saved this work. A reminder, not a verdict.")
        head.setEnabled(False)
        shown = st.filings[:4]
        for f in shown:
            m.addSeparator()
            t = m.addAction(f.what)
            t.setEnabled(False)
            m.addAction("   Open filing on sec.gov", lambda f=f: QDesktopServices.openUrl(QUrl(f.url or f.index)))
            m.addAction("   Mark reviewed", lambda f=f: self.mark_reviewed([f.accn]))
        if len(st.filings) > len(shown):
            a = m.addAction(f"…and {len(st.filings) - len(shown)} older")
            a.setEnabled(False)
        m.addSeparator()
        t = m.addAction("Your work last saved before them:")
        t.setEnabled(False)
        for a in st.affects:
            tab = S.TAB_OF.get(a)
            which = ", ".join(f.label for f in st.filings if a in f.affects)
            act = m.addAction(f"   Go to {S.LABEL.get(a, a)}", lambda tab=tab: tab and self.jump(tab))
            act.setToolTip(f"Saved before: {which}")
        if len(st.filings) > 1:
            m.addSeparator()
            m.addAction(f"Mark all {len(st.filings)} reviewed", lambda: self.mark_reviewed([f.accn for f in st.filings]))
        if st.data_behind and self.refresh_sec:
            m.addSeparator()
            m.addAction("Numbers here were fetched before it: Refresh SEC", self.refresh_sec)
        m.exec(self.chip.mapToGlobal(self.chip.rect().bottomLeft()))

    def mark_reviewed(self, accns: list[str]):
        if self.cik:
            S.ack(self.store, self.cik, accns)
        self.refresh()
