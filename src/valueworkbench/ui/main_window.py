"""Main window.

Layout (terminal-style, every side panel dockable):
  command bar   type a ticker/CIK and Enter; Ctrl+K focuses it
  header        ticker, company, data date, check status
  function tabs Financials now; Buffett Style, Theoretical Loss, ... as they land
  center        statements tree, collapsible from summary to detail
  docks         Source (where a number came from), Checks (tie-outs),
                Filed lines (statement lines not mapped yet; map them once per company)
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QPixmap, QAction, QBrush, QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame, QListWidget, QListWidgetItem, QScrollArea, QStackedWidget, QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QDoubleSpinBox, QSpinBox, QTabBar, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..config import Settings
from ..edgar.taxonomy import STATEMENTS, by_key
from ..export import export_workbook, scale
from ..edgar.checks import summarize
from ..store import Store
from ..workspace import CompanyData, load_company, rebuild
from . import theme
from .buffett_page import BuffettPage
from .overview_page import OverviewPage
from .segments_page import SegmentsPage
from .model_page import ModelPage
from .moat_page import MoatPage
from .ratios_page import RatiosPage
from .comps_page import CompsPage
from .summary_page import SummaryPage
from .where_to_care_page import WhereToCarePage
from .management_page import ManagementPage
from .documents_page import DocumentsPage
from .factors_page import FactorsPage
from .news_page import NewsPage
from .journal_page import JournalPage
from .notes_page import NotesPage
from .theoretical_loss_page import TheoreticalLossPage
from .ownership_page import OwnershipPage
from .reverse_dcf_page import ReverseDcfPage
from ..analysis.reverse_dcf import RdcfInputs
from .watchlist import Watchlist, status as target_status
from .tabrow import TabRow
from .panels import LAYOUT_VERSION, PanelPage, layout_settings

KEY_ROLE = Qt.UserRole
STATEMENT_NAMES = {"IS": "Income", "BS": "Balance", "CF": "Cash flow"}
# Pages are grouped in the order of the analysis: judge the business, find what matters, value it,
# check the numbers, then write it down. The group bar picks a group; the tab bar shows its pages.
GROUPS = [("BUSINESS", ["OVERVIEW", "SEGMENTS", "MOAT", "MANAGEMENT", "OWNERSHIP"]),
          ("WHAT MATTERS", ["WHERE TO CARE", "CRITICAL FACTORS", "NEWS"]),
          ("VALUATION", ["BUFFETT STYLE", "MODEL", "REVERSE DCF", "BASE RATES", "THEORETICAL LOSS", "COMPS",
                         "P/E VS MARKET"]),
          ("FINANCIALS", ["FINANCIALS", "RATIOS"]),
          ("SUMMARY", ["SUMMARY"]),
          ("RECORD", ["DOCUMENTS", "NOTES", "JOURNAL"])]
FUNCTIONS = [(name, True) for _g, names in GROUPS for name in names]
GROUP_OF = {name: g for g, names in GROUPS for name in names}


def _hscroll(w: QWidget) -> QWidget:
    """A top bar that can shrink below its natural width: it scrolls sideways instead of
    setting a minimum width for the whole window (so the window resizes freely)."""
    from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy
    sa = QScrollArea()
    sa.setWidget(w)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    sa.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    sa.setStyleSheet("QScrollArea { background: transparent; } QScrollBar:horizontal { height: 6px; }")

    def fit():
        bar = sa.horizontalScrollBar()
        width = max(sa.viewport().width(), w.minimumSizeHint().width())
        lay = w.layout()
        h = lay.totalHeightForWidth(width) if lay is not None and lay.hasHeightForWidth() else -1
        h = max(h, w.sizeHint().height(), w.minimumSizeHint().height())
        extra = bar.sizeHint().height() if w.minimumSizeHint().width() > sa.viewport().width() else 0
        sa.setFixedHeight(h + extra)
    sa.resizeEvent = lambda e, f=fit, base=sa.resizeEvent: (base(e), f())
    fit()
    return sa


def fmt(value: float | None, unit: str) -> str:
    if value is None:
        return ""
    v = value / scale(unit)
    s = f"{abs(v):,.2f}" if unit == "USD/shares" else f"{abs(v):,.1f}"
    return f"({s})" if v < 0 else s


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings
        form = QFormLayout(self)
        self.ua = QLineEdit(settings.sec_user_agent)
        self.ua.setPlaceholderText("Your Name your.email@example.com")
        self.years = QSpinBox()
        self.years.setRange(3, 30)
        self.years.setValue(settings.history_years)
        self.leases = QCheckBox("Include operating leases in total debt")
        self.leases.setChecked(settings.include_operating_leases_in_debt)
        self.filings = QCheckBox("Read each filing's own statements (catches company-specific tags; slower first load)")
        self.filings.setChecked(settings.read_filings)
        note = QLabel("SEC asks every tool that pulls its data to identify itself with a name and email.")
        note.setObjectName("Meta")
        form.addRow(note)
        form.addRow("SEC User-Agent", self.ua)
        form.addRow("Fiscal years shown", self.years)
        form.addRow(self.leases)
        form.addRow(self.filings)
        keys_btn = QPushButton("Data source keys (FRED, BLS, BEA, Census, EIA)…")
        keys_btn.setAutoDefault(False)
        keys_btn.clicked.connect(self._data_keys)
        form.addRow("DATA window", keys_btn)
        from .. import backup as _b
        self.bk_on = QCheckBox("Back up my work once a day (database, notes, library)")
        self.bk_on.setChecked(settings.backups_enabled)
        self.bk_dir = QLineEdit(settings.backup_dir)
        self.bk_dir.setPlaceholderText(str(_b.target(None).parent) + "   (pick a Dropbox / OneDrive folder for an off-PC copy)")
        pick = QPushButton("Browse…")
        pick.clicked.connect(self._pick_dir)
        now = QPushButton("Back up now")
        now.clicked.connect(self._backup_now)
        row = QHBoxLayout()
        row.addWidget(self.bk_dir, 1)
        row.addWidget(pick)
        row.addWidget(now)
        lb = _b.last_backup(settings.backup_dir)
        self.bk_note = QLabel(f"Last backup: {lb.isoformat() if lb else 'none yet'}. Keeps 14 daily + 12 monthly copies.")
        self.bk_note.setObjectName("Meta")
        form.addRow(self.bk_on)
        form.addRow("Backup folder", row)
        form.addRow(self.bk_note)
        self.syncer = getattr(parent, "syncer", None)
        if self.syncer is not None:
            self._browser_section(form)
        from ..config import data_dir
        where = QLabel(f"Saved once, remembered every time. Your settings and work live in {data_dir()}")
        where.setObjectName("Meta")
        where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow(where)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browser_section(self, form):
        """Link this PC to your browser version (docs/browser.md)."""
        self.web_url = QLineEdit(self.syncer.link.url)
        self.web_url.setPlaceholderText("https://your-app.up.railway.app   (leave empty if you don't use it)")
        self.web_pw = QLineEdit()
        self.web_pw.setEchoMode(QLineEdit.Password)
        self.web_pw.setPlaceholderText("Password (the one you set on the server)")
        self.web_pw.returnPressed.connect(self._web_connect)
        self.web_go = QPushButton()
        self.web_go.clicked.connect(self._web_connect)
        self.web_off = QPushButton("Disconnect")
        self.web_off.clicked.connect(self._web_disconnect)
        for b in (self.web_go, self.web_off):
            b.setAutoDefault(False)
        self.web_note = QLabel()
        self.web_note.setObjectName("Meta")
        self.web_note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.web_pw, 1)
        row.addWidget(self.web_go)
        row.addWidget(self.web_off)
        form.addRow("Browser version", self.web_url)
        form.addRow("", row)
        form.addRow(self.web_note)
        self.syncer.status.connect(self._web_state)
        self._web_state()

    def _web_state(self, *_):
        on = self.syncer.link.on
        self.web_go.setText("Sync now" if on else "Connect")
        self.web_off.setVisible(on)
        self.web_url.setReadOnly(on)
        self.web_pw.setVisible(not on)
        last = self.syncer.link.last
        if last:
            from datetime import datetime
            last = datetime.fromisoformat(last).astimezone().strftime("%b %d, %I:%M %p").replace(" 0", " ")
        self.web_note.setText(self.syncer.text or (
            f"Connected. Last synced {last or 'never'}. Syncs on its own when you open, save, come back or close." if on
            else "Connect to share your work with the browser version. Your work stays on this PC too."))

    def _web_connect(self):
        from ..sync import SyncError, clean_address
        if self.syncer.link.on:
            self.syncer.start()
            return
        try:
            url = clean_address(self.web_url.text())
        except SyncError as e:
            self.web_note.setText(str(e))
            return
        if not url or not self.web_pw.text():
            self.web_note.setText("Enter the web address and the password.")
            return
        self.web_url.setText(url)
        self.web_go.setEnabled(False)
        self.web_note.setText("Connecting… (up to a minute if the server is asleep)")

        def done(err):
            try:
                self.web_go.setEnabled(True)
                self.web_pw.clear()
                self._web_state()
                if err:
                    self.web_note.setText(err)
            except RuntimeError:                 # Settings was closed meanwhile
                pass
        self.syncer.connect_to(url, self.web_pw.text(), done)

    def _web_disconnect(self):
        self.syncer.disconnect_from()
        self._web_state()

    def accept(self):
        if "@" not in self.ua.text():
            QMessageBox.warning(self, "Settings", "Please enter a name and an email address.")
            return
        self.settings.sec_user_agent = self.ua.text().strip()
        self.settings.history_years = self.years.value()
        self.settings.include_operating_leases_in_debt = self.leases.isChecked()
        self.settings.read_filings = self.filings.isChecked()
        self.settings.backups_enabled = self.bk_on.isChecked()
        self.settings.backup_dir = self.bk_dir.text().strip()
        self.settings.save()
        super().accept()

    def _data_keys(self):
        from .data_window import KeysDialog
        KeysDialog(self).exec()

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Backup folder", self.bk_dir.text() or str(Path.home()))
        if d:
            self.bk_dir.setText(d)

    def _backup_now(self):
        from .. import backup as _b
        try:
            r = _b.run(self.bk_dir.text().strip() or None)
            self.bk_note.setText(f"Backed up to {r['folder']} ({r['bytes'] / 1e6:,.1f} MB database, "
                                 f"{r['library_files']} library files copied).")
        except Exception as e:  # noqa: BLE001
            self.bk_note.setText(f"Backup failed: {e}")


class Loader(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, ticker: str, settings: Settings, refresh: bool):
        super().__init__()
        self.ticker, self.settings, self.refresh = ticker, settings, refresh

    def run(self):
        try:
            store = Store()  # SQLite connections stay on the thread that made them
            data = load_company(self.ticker, self.settings, store, refresh=self.refresh,
                                progress=self.progress.emit)
            store.close()
            self.done.emit(data)
        except Exception as exc:  # shown to the user, never swallowed
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MarketLoader(QObject):
    done = Signal(object, object)   # MarketData | None, logo bytes | None

    def __init__(self, ticker: str, refresh: bool, cik: str | None = None):
        super().__init__()
        self.ticker, self.refresh, self.cik = ticker, refresh, cik

    def run(self):
        from .. import market
        md = logo = None
        try:
            md = market.load(self.ticker, refresh=self.refresh, cik=self.cik)
            logo = market.logo(md.website) if md else None
        except Exception:
            pass
        self.done.emit(md, logo)


class PriceRefresher(QObject):
    done = Signal()

    def __init__(self, tickers: list[str]):
        super().__init__()
        self.tickers = tickers

    def run(self):
        from .. import market
        for t in self.tickers:
            try:
                market.load(t)
            except Exception:
                pass
        self.done.emit()


class MapDialog(QDialog):
    """Pick our line for a filed line: suggestions first, same statement next, with a search box."""

    @classmethod
    def pick(cls, parent, row, items) -> str | None:
        d = cls(parent, row, items)
        return d.choice if d.exec() == QDialog.Accepted else None

    def __init__(self, parent, row, items):
        super().__init__(parent)
        from ..edgar.mapping import line_homes
        self.setWindowTitle("Map filed line")
        self.resize(520, 520)
        self.choice = None
        lay = QVBoxLayout(self)
        head = QLabel(f"“{row['label']}”  ({fmt(row['value'], 'USD')} $mm) is the same as:")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Type to filter")
        lay.addWidget(self.search)
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        homes = line_homes()
        sugg = [s_["key"] for s_ in (row.get("suggestions") or [])]
        same = [k for k, (_i, stmt) in homes.items() if stmt == row["statement"] and k not in sugg]
        other = [k for k in homes if k not in sugg and k not in same]
        self.entries = []
        for group, keys in (("Suggested", sugg), ("Same statement", same), ("Everything else", other)):
            if not keys:
                continue
            self.entries.append((None, group))
            for k in keys:
                self.entries.append((k, f"   {homes[k][0].label}   [{k}]"))
        self._fill()
        self.search.textChanged.connect(self._fill)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _fill(self, *_):
        f = self.search.text().strip().lower()
        self.list.clear()
        for k, text in self.entries:
            if k is None:
                it = QListWidgetItem(text.upper())
                it.setFlags(Qt.NoItemFlags)
                it.setForeground(QBrush(QColor(theme.AMBER)))
            elif f and f not in text.lower():
                continue
            else:
                it = QListWidgetItem(text)
                it.setData(Qt.UserRole, k)
            self.list.addItem(it)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole):
                self.list.setCurrentRow(i)
                break

    def accept(self):
        it = self.list.currentItem()
        self.choice = it.data(Qt.UserRole) if it else None
        if self.choice:
            super().accept()


def app_icon():
    from pathlib import Path
    from PySide6.QtGui import QIcon
    d = Path(__file__).parent / "assets"
    return QIcon(str(d / ("icon.ico" if (d / "icon.ico").exists() else "icon.png")))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ValueWorkbench")
        self.resize(1600, 940)
        self.settings = Settings.load()
        self.store = Store()
        self.data: CompanyData | None = None
        self.items = by_key()
        self._thread: QThread | None = None
        self.syncer = None                       # the desktop app sets this (app.py): sync with the browser version
        self._col = 1
        self.hide_empty = True
        self.mono = theme.mono_font(10)

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(_hscroll(self._command_bar()))
        outer.addWidget(_hscroll(self._header()))
        self.tabs = TabRow()                    # every page of a group is always visible, never behind arrows
        for i, (name, enabled) in enumerate(FUNCTIONS):
            self.tabs.addTab(name)
            self.tabs.setTabEnabled(i, enabled)
            if not enabled:
                # Kept in order for when they land, but hidden so the bar fits on one line.
                self.tabs.setTabVisible(i, False)
        groups_row = QWidget()
        groups_row.setObjectName("GroupsRow")
        tl = QHBoxLayout(groups_row)
        tl.setContentsMargins(14, 2, 14, 2)
        self.group_buttons = {}
        self._last_in_group = {}
        for gi, (g, _names) in enumerate(GROUPS):
            gb = QPushButton(g)
            gb.setObjectName("Group")
            gb.setCheckable(True)
            gb.setToolTip(f"{g.title()}  (Ctrl+{gi + 1})")
            gb.clicked.connect(lambda _c=False, g=g: self.show_group(g))
            QShortcut(QKeySequence(f"Ctrl+{gi + 1}"), self, activated=lambda g=g: self.show_group(g))
            tl.addWidget(gb)
            self.group_buttons[g] = gb
        tl.addStretch()
        self.panels_btn = QPushButton("Panels ▾")
        self.panels_btn.setToolTip("Show or hide panels, or reset this page's layout")
        self.panels_btn.clicked.connect(self._panels_menu)
        tl.addWidget(self.panels_btn)
        outer.addWidget(_hscroll(groups_row))
        tabs_row = QWidget()
        tabs_row.setObjectName("TabsRow")
        tl = QHBoxLayout(tabs_row)
        tl.setContentsMargins(14, 0, 14, 0)
        tl.addWidget(self.tabs)
        tl.addStretch()
        self.fin_buttons = []
        for text, slot in [("Summary", self.summary_view), ("Detail", self.detail_view),
                           ("Empty lines", self.toggle_empty)]:
            b = QPushButton(text)
            b.clicked.connect(slot)
            tl.addWidget(b)
            self.fin_buttons.append(b)
        outer.addWidget(_hscroll(tabs_row))

        self.tree = QTreeWidget()
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.itemClicked.connect(self._tree_clicked)
        self.tree.currentItemChanged.connect(lambda *_: self.show_source())
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 6, 6, 10)
        bl.addWidget(self.tree)
        self.pages = QStackedWidget()
        self.overview = OverviewPage()
        self.overview.notes_changed.connect(self._queue_notes)
        self.overview.refresh_market.connect(lambda: self.load_market(True))
        self.buffett = BuffettPage()
        self.buffett.changed.connect(self._save_buffett)
        self.buffett.fetch_price.connect(self._fetch_price)
        self.buffett.versions.save_requested.connect(lambda note: self._save_version("buffett", note))
        self.buffett.versions.open_requested.connect(lambda body: self._open_version("buffett", body))
        self.buffett.versions.delete_requested.connect(lambda ids: self._delete_versions("buffett", ids))
        self.segments = SegmentsPage()
        self.moat = MoatPage()
        self.moat.changed.connect(self._save_moat)
        self.moat.versions.save_requested.connect(lambda note: self._save_version("moat", note))
        self.moat.versions.open_requested.connect(lambda body: self._open_version("moat", body))
        self.moat.versions.delete_requested.connect(lambda ids: self._delete_versions("moat", ids))
        self.model = ModelPage()
        self.model.changed.connect(lambda body: self._save_analysis("model", body))
        self.model.consensus_changed.connect(lambda body: self._save_analysis("consensus", body))
        self.model.versions.save_requested.connect(lambda note: self._save_version("model", note))
        self.model.versions.open_requested.connect(lambda body: self._open_version("model", body))
        self.model.versions.delete_requested.connect(lambda ids: self._delete_versions("model", ids))
        self.ratios = RatiosPage()
        self.summary = SummaryPage()
        self.summary.source = self._summary_inputs
        self.summary.changed.connect(
            lambda body: self.data and self.store.save_assumptions(self.data.cik, "valuation_summary", body))
        self.summary.target_requested.connect(self._set_target)
        self.summary.go_tab.connect(lambda name: self.tabs.setCurrentIndex([n for n, _ in FUNCTIONS].index(name)))
        self.comps = CompsPage(self._load_peer)
        self.comps.changed.connect(lambda body: self._save_analysis("comps", body))
        self.comps.copy_requested.connect(self._copy_peers)
        self.wtc = WhereToCarePage()
        self.wtc.changed.connect(self._save_wtc)
        self.wtc.versions.save_requested.connect(lambda note: self._save_version("where_to_care", note))
        self.wtc.versions.open_requested.connect(lambda body: self._open_version("where_to_care", body))
        self.wtc.versions.delete_requested.connect(lambda ids: self._delete_versions("where_to_care", ids))
        self.factors = FactorsPage()
        self.factors.changed.connect(lambda body: self._save_analysis("factors", body))
        self.mgmt = ManagementPage()
        self.mgmt.changed.connect(lambda body: self._save_analysis("management", body))
        from ..library import SecDocs
        self.docs = DocumentsPage(self.store, SecDocs(self.settings.sec_user_agent or "ValueWorkbench user@example.com"))
        self.docs.changed.connect(lambda body: self._save_analysis("documents", body))
        from ..news import NewsClient
        self.news = NewsPage(self.store, NewsClient())
        self.news.changed.connect(lambda body: self._save_analysis("news", body))
        self.news.journal.connect(self._add_journal_entry)
        self.rdcf = ReverseDcfPage()
        self.rdcf.changed.connect(lambda body: self._save_analysis("reverse_dcf", body))
        from .base_rates_page import BaseRatesPage
        self.base_rates = BaseRatesPage()
        self.base_rates.source = lambda: (self.model.result,
                                          (self.rdcf.sol or {}).get("projection") if self.rdcf.sol else None)
        self.base_rates.changed.connect(lambda body: self._save_analysis("base_rates", body))
        self._md = None
        from .market_pe_page import MarketPePage
        self.market_pe = MarketPePage(self.settings.sec_user_agent)
        from ..ownership import OwnershipClient
        self.own = OwnershipPage(OwnershipClient(self.settings.sec_user_agent or "ValueWorkbench user@example.com"))
        self.own.watch_changed.connect(lambda ciks: self.store.save_assumptions("_global", "watched_managers",
                                                                                {"ciks": ciks}))
        self.journal = JournalPage()
        self.journal.changed.connect(lambda body: self._save_analysis("journal", body))
        self.journal.entry_added.connect(self._add_journal_entry)
        self.journal.flags_changed.connect(self._journal_flags)
        # Track record and inversion are their own analyses (an older app on the other device only knows "journal").
        self.journal.log_changed.connect(
            lambda body: self.data and self.store.save_assumptions(self.data.cik, "journal_log", body))
        self.journal.inversion_changed.connect(
            lambda body: self.data and self.store.save_assumptions(self.data.cik, "inversion", body))
        self.journal.problems_changed.connect(self._inversion_problems)
        self.journal.context = self._journal_context
        self.notes_page = NotesPage(self.store)
        self.tloss = TheoreticalLossPage()
        self.tloss.changed.connect(lambda body: self._save_analysis("theoretical_loss", body))
        built = {"P/E VS MARKET": self.market_pe, "BASE RATES": self.base_rates, "THEORETICAL LOSS": self.tloss, "NOTES": self.notes_page, "JOURNAL": self.journal, "OWNERSHIP": self.own, "REVERSE DCF": self.rdcf, "NEWS": self.news, "DOCUMENTS": self.docs, "MANAGEMENT": self.mgmt, "WHERE TO CARE": self.wtc, "CRITICAL FACTORS": self.factors, "OVERVIEW": self.overview, "SEGMENTS": self.segments, "BUFFETT STYLE": self.buffett,
                 "MODEL": self.model, "MOAT": self.moat, "RATIOS": self.ratios, "COMPS": self.comps,
                 "SUMMARY": self.summary, "FINANCIALS": body}
        for name, _ in FUNCTIONS:
            page = built.get(name)
            if page is None:
                page = QLabel(f"{name.title()}: coming in a later phase")
                page.setAlignment(Qt.AlignCenter)
                page.setStyleSheet(f"color: {theme.FAINT};")
            self.pages.addWidget(page)
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(800)
        self._notes_timer.timeout.connect(self._save_notes)
        self._backup_timer = QTimer(self)
        self._backup_timer.setInterval(3600 * 1000)       # hourly check; backs up once per day
        self._backup_timer.timeout.connect(self._auto_backup)
        self._backup_timer.start()
        QTimer.singleShot(5000, self._auto_backup)
        self._pending_notes = None
        self.market = None
        self.tabs.currentChanged.connect(self._switch_page)
        self.show_group(GROUPS[0][0])
        self._switch_page(0)
        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.NoFrame)
        self.page_scroll.setWidget(self.pages)
        outer.addWidget(self.page_scroll, 1)
        self.setCentralWidget(central)

        self._names_dock()
        self._source_dock()
        self._checks_dock()
        self._filed_dock()
        from .staleness_chip import StaleWatcher
        self.stale = StaleWatcher(self, self.store, self.watch, self.settings,
                                  lambda tab: self.tabs.setCurrentIndex([n for n, _ in FUNCTIONS].index(tab)),
                                  lambda: self.load(True))
        self.h_stale_box.addWidget(self.stale.chip)
        checks = self.findChild(QDockWidget, "ChecksDock")
        checks.raise_()
        self.resizeDocks([checks, self.findChild(QDockWidget, "NamesDock")], [380, 300], Qt.Horizontal)

        saved = layout_settings().value("main")
        self._default_main = self.saveState(LAYOUT_VERSION)
        if saved:
            self.restoreState(saved, LAYOUT_VERSION)
        self.findChild(QDockWidget, "NamesDock").show()       # can't be closed; never restore it hidden
        # Start with all three shown on FINANCIALS. (Reading their state here always said "hidden": the window
        # isn't on screen yet, so they never came up on that tab.)
        self._fin_dock_state, self._on_fin = {}, False
        self._fin_docks(False)
        self.statusBar().showMessage("Ctrl+K: ticker or CIK   |   Right-click a number to override it   |   Values in $mm except per share")
        self.store.listeners.append(self._on_saved)
        self.store.listeners.append(self.summary.request_refresh)     # any saved analysis -> Summary re-reads
        from PySide6.QtWidgets import QApplication
        from .metric_chart import RowChartFilter
        self._row_chart = RowChartFilter(self._chart_series, lambda sid, add: self.open_chart(sid, add), self)
        QApplication.instance().installEventFilter(self._row_chart)   # right-click a table row -> chart it
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self._save_now)
        self.setWindowIcon(app_icon())
        QShortcut(QKeySequence("Ctrl+K"), self, activated=lambda: (self.command.setFocus(), self.command.selectAll()))
        if not self.settings.sec_user_agent:
            self.open_settings()

    # ----- chrome -----
    def _command_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("CommandBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 10, 14, 10)
        brand = QLabel("VALUE·WORKBENCH")
        brand.setObjectName("Brand")
        lay.addWidget(brand)
        self.command = QLineEdit()
        self.command.setObjectName("Command")
        self.command.setPlaceholderText("Ticker or CIK, then Enter        Ctrl+K")
        self.command.returnPressed.connect(lambda: self.load(False))
        self.command.setMaximumWidth(520)
        self.command.setMinimumWidth(170)
        lay.addWidget(self.command, 1)
        lay.addStretch()
        self.saved_lbl = QPushButton("✓ Autosave on")
        self.saved_lbl.setObjectName("SaveAll")
        self.saved_lbl.setCursor(Qt.PointingHandCursor)
        self.saved_lbl.clicked.connect(self._save_now)
        self.saved_lbl.setToolTip("Everything you type or change is saved to this PC as you go. Click (or Ctrl+S) "
                                  "to save anything still pending in every tab and see what is saved for this company.")
        lay.addWidget(self.saved_lbl)
        lay.addSpacing(8)
        self.chip_checks = QLabel("No company")
        self.chip_checks.setObjectName("Chip")
        self.chip_checks.setCursor(Qt.PointingHandCursor)
        lay.addWidget(self.chip_checks)
        for text, slot, primary in [("Chart", lambda: self.open_chart(), False),
                                    ("Portfolio", self.open_portfolio, False),
                                    ("Rank", self.open_rank, False),
                                    ("Data", self.open_data, False),
                                    ("Refresh SEC", lambda: self.load(True), False),
                                    ("Export to Excel", self.export, True),
                                    ("Settings", self.open_settings, False)]:
            b = QPushButton(text)
            if primary:
                b.setObjectName("Primary")
            b.clicked.connect(slot)
            lay.addWidget(b)
        return bar

    def _header(self) -> QWidget:
        w = QWidget()
        w.setObjectName("Header")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(18, 14, 18, 4)
        self.h_logo = QLabel("")
        self.h_logo.setFixedSize(44, 44)
        self.h_logo.setAlignment(Qt.AlignCenter)
        self.h_logo.setStyleSheet(f"background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 8px; "
                                  f"color: {theme.MUTED}; font-weight: 700;")
        lay.addWidget(self.h_logo)
        lay.addSpacing(10)
        self.h_ticker = QLabel("—")
        self.h_ticker.setObjectName("Ticker")
        self.h_name = QLabel("Load a company to begin")
        self.h_name.setObjectName("CompanyName")
        self.h_meta = QLabel("")
        self.h_meta.setObjectName("Meta")
        self.h_meta.setWordWrap(False)              # the header scrolls sideways on small screens
        self.h_meta.setMinimumWidth(120)
        self.h_name.setMinimumWidth(120)
        lay.addWidget(self.h_ticker)
        lay.addSpacing(10)
        pc = QVBoxLayout()
        pc.setSpacing(0)
        self.h_price = QLabel("")
        self.h_price.setObjectName("HeaderPrice")
        self.h_price.setFont(theme.mono_font(15))
        self.h_chg = QLabel("")
        self.h_chg.setObjectName("Meta")
        self.h_chg.setFont(theme.mono_font(9))
        self.h_mcap = QLabel("")
        self.h_mcap.setObjectName("Meta")
        self.h_mcap.setFont(theme.mono_font(9))
        pc.addWidget(self.h_price)
        pc.addWidget(self.h_chg)
        pc.addWidget(self.h_mcap)
        lay.addLayout(pc)
        lay.addSpacing(10)
        self.save_btn = QPushButton("☆  Save to Names")
        self.save_btn.setObjectName("SaveName")
        self.save_btn.setToolTip("Keep this company in the NAMES list on the left (your work is saved either way)")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.toggle_saved)
        lay.addWidget(self.save_btn)
        lay.addSpacing(8)
        self.h_hard = QLabel("TOO HARD")
        self.h_hard.setStyleSheet(f"color: {theme.BG}; background: {theme.AMBER}; border-radius: 4px; "
                                  "padding: 2px 6px; font-weight: 700;")
        self.h_hard.setCursor(Qt.PointingHandCursor)
        self.h_hard.mousePressEvent = lambda _e: self.tabs.setCurrentIndex([n for n, _ in FUNCTIONS].index("WHERE TO CARE"))
        self.h_hard.hide()
        lay.addWidget(self.h_hard)
        self.h_stale_box = QHBoxLayout()            # "New 10-Q since your work" chip (staleness_chip.py)
        self.h_stale_box.setContentsMargins(6, 0, 0, 0)
        lay.addLayout(self.h_stale_box)
        lay.addSpacing(14)
        col = QVBoxLayout()
        col.addWidget(self.h_name)
        col.addWidget(self.h_meta)
        lay.addLayout(col, 1)
        self.t_price = QDoubleSpinBox()
        self.t_buy = QDoubleSpinBox()
        for label, box in (("Buy target", self.t_buy), ("Price target", self.t_price)):
            box.setRange(0, 1e7)
            box.setDecimals(2)
            box.setPrefix("$ ")
            box.setSpecialValueText("not set")
            box.setFixedWidth(120)
            box.setFont(self.mono)
            box.editingFinished.connect(self._save_targets)
            c = QVBoxLayout()
            c.setSpacing(2)
            l = QLabel(label)
            l.setObjectName("Meta")
            c.addWidget(l)
            c.addWidget(box)
            lay.addLayout(c)
            lay.addSpacing(8)
        self.t_status = QLabel("")
        self.t_status.setObjectName("Meta")
        self.t_status.setMinimumWidth(170)
        self.h_inv = QLabel("")         # open Problems from the Journal's inversion checklist: a warning, never a lock
        self.h_inv.setStyleSheet(f"color: {theme.AMBER}; font-weight: 600;")
        self.h_inv.setCursor(Qt.PointingHandCursor)
        self.h_inv.mousePressEvent = lambda _e: self.tabs.setCurrentIndex([n for n, _ in FUNCTIONS].index("JOURNAL"))
        self.h_inv.hide()
        st_col = QVBoxLayout()          # under the target status, so it takes no extra header width
        st_col.setSpacing(0)
        st_col.addWidget(self.t_status)
        st_col.addWidget(self.h_inv)
        lay.addLayout(st_col)
        self.t_price.setEnabled(False)
        self.t_buy.setEnabled(False)
        return w

    # ----- saved names, price, save indicator -----
    def toggle_saved(self):
        if not self.data:
            return
        self.watch.set_saved(self.data.cik, not self.watch.is_saved(self.data.cik))

    def add_to_names(self):
        if self.data and not self.watch.is_saved(self.data.cik):
            self.watch.set_saved(self.data.cik, True)
            self.statusBar().showMessage(f"{self.data.ticker or self.data.cik} added to NAMES.", 5000)
        elif self.data:
            self.statusBar().showMessage("Already in NAMES. Your work saves automatically; click Saved at the top "
                                         "(or Ctrl+S) to check.", 6000)

    def _show_saved_state(self):
        on = bool(self.data) and self.watch.is_saved(self.data.cik)
        self.save_btn.setEnabled(bool(self.data))
        self.save_btn.setText("★  In Names" if on else "☆  Save to Names")
        self.save_btn.setProperty("saved", on)
        self.save_btn.style().unpolish(self.save_btn)
        self.save_btn.style().polish(self.save_btn)
        self.save_btn.setToolTip("Click to remove it from the NAMES list (your work stays saved)" if on else
                                 "Keep this company in the NAMES list on the left (your work is saved either way)")

    def _show_header_price(self, md):
        price = md.price if md else None
        self.h_price.setText(f"${price:,.2f}" if price else "")
        chg = ""
        closes = [v for _k, v in sorted((md.raw_daily or md.daily).items())] if md else []
        if price and len(closes) >= 2 and closes[-2]:
            d = closes[-1] / closes[-2] - 1
            chg = f"{d * 100:+.2f}% last close"
            self.h_chg.setStyleSheet(f"color: {theme.ACCENT if d >= 0 else theme.RED}; background: transparent;")
        self.h_chg.setText(chg)
        self.h_price.setToolTip(f"Yahoo Finance, fetched {md.fetched_at[:16]}" if md else "")
        mcap = None
        if price and self.data and self.data.statements and self.data.statements.periods:
            st = self.data.statements
            last = st.periods[-1].label
            sh = st.value("SharesOutstanding", last) or st.value("DilutedShares", last)
            mcap = price * sh if sh else None
        self.h_mcap.setText("" if not mcap else
                            f"Mkt cap ${mcap / 1e12:,.2f}T" if mcap >= 1e12 else f"Mkt cap ${mcap / 1e9:,.1f}B"
                            if mcap >= 1e9 else f"Mkt cap ${mcap / 1e6:,.0f}M")
        self.h_mcap.setToolTip("Price x latest shares outstanding from the filings" if mcap else "")

    def _on_saved(self):
        from datetime import datetime
        self.saved_lbl.setText("✓ Saved " + datetime.now().strftime("%I:%M %p").lstrip("0"))

    ANALYSIS_NAMES = {"overview": "Overview notes", "moat": "Moat", "where_to_care": "Where to Care",
                      "factors": "Critical Factors", "management": "Management", "buffett": "Buffett Style",
                      "model": "Model (DCF)", "reverse_dcf": "Reverse DCF", "base_rates": "Base Rates",
                      "theoretical_loss": "Theoretical Loss", "comps": "Comps", "valuation_summary": "Summary",
                      "documents": "Documents", "notes": "Notes", "journal": "Journal", "news": "News",
                      "targets": "Price / buy targets", "consensus": "Consensus (yours)", "scenarios": "Scenarios (Rank)", "chart": "Chart", "journal_log": "Journal track record",
                      "inversion": "Inversion / pre-mortem"}

    def _flush_pending(self):
        """Write every change that is still waiting on a short typing timer, for the company now open."""
        pending = [(self._notes_timer, self._save_notes), (self.journal._timer, self.journal._save),
                   (self.journal.inv._timer, self.journal.inv._save),
                   (self.mgmt._timer, self.mgmt._save), (self.summary._save_timer, self.summary._save),
                   (self.moat._vtimer, lambda: self.moat.changed.emit(self.moat.body()))]
        for timer, fn in pending:
            if timer.isActive():
                timer.stop()
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
        self.notes_page.flush()

    def _save_now(self):
        self._flush_pending()
        self._on_saved()
        if not self.data:
            self.statusBar().showMessage("Nothing open yet.", 5000)
            return
        self._save_targets()
        from datetime import datetime, timezone
        saved = self.store.saved_analyses(self.data.cik)
        lines = []
        for key, when in sorted(saved.items(), key=lambda kv: kv[1], reverse=True):
            try:
                t = datetime.fromisoformat(when.replace("Z", "+00:00"))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                when_s = t.astimezone().strftime("%b %d, %I:%M %p").replace(" 0", " ")
            except ValueError:
                when_s = when[:16]
            lines.append(f"{self.ANALYSIS_NAMES.get(key, key.replace('_', ' ').title()):<22} last saved {when_s}")
        msg = QMessageBox(self)
        msg.setWindowTitle("Saved")
        msg.setText(f"Everything for {self.data.ticker or self.data.cik} is saved on this PC.")
        msg.setInformativeText("Every change saves the moment you make it (typing saves within a second); "
                               "this also wrote anything still pending. What's saved for this company:\n\n"
                               + ("\n".join(lines) or "Nothing yet: you haven't entered any work for it."))
        msg.setStyleSheet(f"QLabel {{ font-family: '{theme.mono_font(9).family()}'; }}")
        msg.exec()

    def _save_targets(self):
        if not self.data:
            return
        body = {"price_target": self.t_price.value() or None, "buy_target": self.t_buy.value() or None}
        old = self.store.load_assumptions(self.data.cik, "targets") or {}
        if body != old:
            self.store.save_assumptions(self.data.cik, "targets", body)
            price = self.market.price if getattr(self, "market", None) is not None and \
                self.market.ticker == (self.data.ticker or "").upper() else None
            for k in ("price_target", "buy_target"):      # Journal's track record ("journal_log")
                if (old.get(k) or None) != body[k]:
                    self.journal.record_event(k, old.get(k) or None, body[k], price)
        self._show_target_status()
        self.watch.reload()

    def _set_target(self, key: str, value: float):
        """From the Summary page's valuation blend, only when you click its button."""
        box = self.t_price if key == "price_target" else self.t_buy
        if self.data and value > 0:
            box.setValue(value)
            self._save_targets()
            self.statusBar().showMessage(f"{'Price' if key == 'price_target' else 'Buy'} target set to ${value:,.2f}.", 5000)

    def _summary_inputs(self) -> dict | None:
        """Your saved work for the Summary page: the latest saved body of each analysis, plus live context."""
        if not self.data:
            return None
        cik = self.data.cik
        keys = ("moat", "management", "where_to_care", "factors", "journal", "notes", "overview", "targets",
                "buffett", "model", "reverse_dcf", "theoretical_loss", "valuation_summary")
        bodies = {k: self.store.load_assumptions(cik, k) for k in keys}
        live = {"buffett": self.buffett, "model": self.model, "reverse_dcf": self.rdcf, "theoretical_loss": self.tloss}
        for k, page in live.items():
            # The open page always holds this company's current result (also when you only saved a named
            # version, or never edited the defaults), so it wins over whatever was last autosaved.
            try:
                res = page.body().get("_result")
            except Exception:  # noqa: BLE001
                res = None
            if res:
                bodies[k] = dict(bodies.get(k) or {}, _result=res)
        notes = (bodies.get("notes") or {}).get("text") or (bodies.get("overview") or {}).get("notes") or ""
        kill = None
        try:
            from ..analysis import journal as J
            crit = self.journal.criteria
            kill = [crit[i]["text"] for i in J.tripped(crit, self.journal.metrics)]
        except Exception:  # noqa: BLE001
            pass
        comps = []
        try:
            # Same settings as the Comps tab's Implied value panel (basis, peer statistic, ticked rows).
            if any(kind == "peer" for _t, kind, _r in self.comps._rows()):
                comps = self.comps.implied_summary()
        except Exception:  # noqa: BLE001
            comps = []
        return {"cik": cik, "price": self.market.price if self.market else None, "bodies": bodies,
                "notes_text": notes, "kill": kill, "comps": comps}

    def _show_target_status(self):
        price = self.market.price if self.market else None
        s = target_status(price, self.t_buy.value() or None, self.t_price.value() or None)
        bits = []
        if s["at_buy"]:
            bits.append("AT OR BELOW BUY TARGET")
        elif s["to_buy"] is not None:
            bits.append(f"{-s['to_buy'] * 100:.0f}% above buy")
        if s["upside"] is not None:
            bits.append(f"{s['upside'] * 100:+.0f}% to target")
        self.t_status.setText("\n".join(bits) if bits else ("Set your targets" if price else ""))
        self.t_status.setStyleSheet(f"color: {theme.ACCENT if s['at_buy'] else theme.MUTED};")

    def _panels_menu(self):
        m = QMenu(self)
        m.addSection("Side panels")
        for d in self.findChildren(QDockWidget):
            if d.parent() is self:
                a = d.toggleViewAction()
                a.setText(d.windowTitle().title())
                m.addAction(a)
        page = self.pages.currentWidget()
        if isinstance(page, PanelPage):
            m.addSection("This page")
            for d in page.panels:
                a = d.toggleViewAction()
                a.setText(d.windowTitle().title())
                m.addAction(a)
        m.addSeparator()
        m.addAction("Reset layout", self.reset_layout)
        m.exec(self.panels_btn.mapToGlobal(self.panels_btn.rect().bottomLeft()))

    def reset_layout(self):
        for d in self.findChildren(QDockWidget):
            if d.parent() is self:
                d.setFloating(False)
                d.show()
        self.restoreState(self._default_main, LAYOUT_VERSION)
        layout_settings().remove("main")
        page = self.pages.currentWidget()
        if isinstance(page, PanelPage):
            page.reset_layout()

    def save_layouts(self):
        layout_settings().setValue("main", self.saveState(LAYOUT_VERSION))
        for i in range(self.pages.count()):
            page = self.pages.widget(i)
            if isinstance(page, PanelPage):
                page.save_layout()

    def _auto_backup(self):
        import os
        if os.environ.get("VALUEWORKBENCH_OFFLINE") or not self.settings.backups_enabled:
            return
        from .. import backup as _b
        try:
            if _b.due(self.settings.backup_dir or None):
                r = _b.run(self.settings.backup_dir or None)
                self.statusBar().showMessage(f"Daily backup saved to {r['folder']}.", 8000)
        except Exception as e:  # noqa: BLE001
            self.statusBar().showMessage(f"Daily backup failed: {e}  (Settings > Backup folder)")

    def closeEvent(self, event):
        self._flush_pending()
        self._auto_backup()
        self.save_layouts()
        if self.syncer is not None:
            self.syncer.close()
        self.comps.wait()
        self.own.wait()
        self.market_pe.wait()
        for name in ("_thread", "_mthread", "_pthread"):
            t = getattr(self, name, None)
            if t is not None and t.isRunning():
                t.quit()
                t.wait(5000)
        super().closeEvent(event)

    def _names_dock(self):
        dock = QDockWidget("NAMES", self)
        dock.setObjectName("NamesDock")
        self.watch = Watchlist(self.store)
        self.watch.setMinimumWidth(240)
        self.watch.open_ticker.connect(self.open_ticker)
        self.watch.refresh_prices.connect(self.refresh_prices)
        self.watch.save_current.connect(self.add_to_names)
        self.watch.saved_changed.connect(lambda: self._show_saved_state() if self.data else None)
        dock.setWidget(self.watch)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)   # no close button
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.watch.reload()

    def open_ticker(self, ticker: str):
        self.command.setText(ticker)
        self.load(False)

    def refresh_prices(self):
        self.statusBar().showMessage("Refreshing prices…")
        self._pthread = QThread(self)
        self._prefresher = PriceRefresher(self.watch.tickers())
        self._prefresher.moveToThread(self._pthread)
        self._pthread.started.connect(self._prefresher.run)
        self._prefresher.done.connect(lambda: (self.watch.reload(), self.statusBar().showMessage("Prices refreshed.")))
        self._prefresher.done.connect(self._pthread.quit)
        self._pthread.start()

    def _source_dock(self):
        dock = QDockWidget("SOURCE", self)
        dock.setObjectName("SourceDock")
        panel = QWidget()
        lay = QVBoxLayout(panel)
        self.source_text = QPlainTextEdit()
        self.source_text.setReadOnly(True)
        self.source_text.setFont(theme.mono_font(9))
        lay.addWidget(self.source_text)
        row = QHBoxLayout()
        b1 = QPushButton("Override value")
        b1.clicked.connect(self.override)
        b2 = QPushButton("Clear override")
        b2.clicked.connect(self.clear_override)
        row.addWidget(b1)
        row.addWidget(b2)
        lay.addLayout(row)
        dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)

    def _checks_dock(self):
        dock = QDockWidget("CHECKS", self)
        dock.setObjectName("ChecksDock")
        self.checks_table = QTableWidget(0, 3)
        self.checks_table.setHorizontalHeaderLabels(["Period", "Check", "Detail"])
        self.checks_table.verticalHeader().setVisible(False)
        self.checks_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.checks_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.checks_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.checks_table.setWordWrap(True)
        self.checks_table.verticalHeader().setDefaultSectionSize(26)
        self.checks_table.itemClicked.connect(
            lambda it: self.source_text.setPlainText(
                f"CHECK  {self.checks_table.item(it.row(), 1).text()}\n"
                f"PERIOD {self.checks_table.item(it.row(), 0).text()}\n\n"
                f"{self.checks_table.item(it.row(), 2).text()}"))
        dock.setWidget(self.checks_table)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self.chip_checks.mousePressEvent = lambda e: (dock.show(), dock.raise_())

    def _filed_dock(self):
        dock = QDockWidget("FILED LINES NOT MAPPED", self)
        dock.setObjectName("FiledDock")
        panel = QWidget()
        lay = QVBoxLayout(panel)
        hint = QLabel("Lines on the latest 10-K / 10-Q that match none of ours, biggest first. Most need nothing. "
                      "Where one fills a gap, a suggestion appears: select it and press Use suggestion. "
                      "A mapping applies to every year.")
        hint.setObjectName("Meta")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.filed_table = QTableWidget(0, 3)
        self.filed_table.setHorizontalHeaderLabels(["", "Filed line  → suggestion", "$mm"])
        self.filed_table.verticalHeader().setVisible(False)
        self.filed_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.filed_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.filed_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.filed_table.verticalHeader().setDefaultSectionSize(26)
        self.filed_table.setShowGrid(False)
        self.filed_table.itemDoubleClicked.connect(lambda *_: self.map_selected())
        self.filed_table.horizontalHeader().sectionResized.connect(
            lambda i, *_: self._fit_filed_rows() if i == 1 else None)
        lay.addWidget(self.filed_table)
        self.filed_all = QCheckBox("Show hidden lines")
        self.filed_all.setToolTip("Small lines (under 1% of revenue, or of assets for the balance sheet), lines the "
                                  "app never needs (totals, equity detail, roll-forwards) and ones you ignored")
        self.filed_all.toggled.connect(lambda *_: self.populate_filed())
        lay.addWidget(self.filed_all)
        row = QHBoxLayout()
        acc = QPushButton("Use suggestion")
        acc.setObjectName("Primary")
        acc.clicked.connect(self.accept_suggestions)
        b = QPushButton("Map to…")
        b.clicked.connect(self.map_selected)
        ig = QPushButton("Ignore")
        ig.setToolTip("Hide this line from the list (you can show it again with the checkbox)")
        ig.clicked.connect(self.ignore_filed)
        u = QPushButton("Undo a mapping…")
        u.clicked.connect(self.unmap)
        for w_ in (acc, b):
            row.addWidget(w_)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        for w_ in (ig, u):
            row2.addWidget(w_)
        lay.addLayout(row2)
        panel.setMinimumWidth(360)
        dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self.tabifyDockWidget(self.findChild(QDockWidget, "ChecksDock"), dock)

    # ----- loading -----
    def load(self, refresh: bool):
        text = self.command.text().strip()
        if not text:
            return
        if not self.settings.sec_user_agent and not self.open_settings():
            return
        self.statusBar().showMessage(f"Loading {text.upper()}…")
        self._thread = QThread(self)
        self._loader = Loader(text, self.settings, refresh)
        self._loader.moveToThread(self._thread)
        self._thread.started.connect(self._loader.run)
        self._loader.progress.connect(self.statusBar().showMessage)
        self._loader.done.connect(self.on_loaded)
        self._loader.failed.connect(self.on_failed)
        self._loader.done.connect(self._thread.quit)
        self._loader.failed.connect(self._thread.quit)
        self._thread.start()

    def on_failed(self, msg: str):
        self.statusBar().showMessage("Load failed.")
        QMessageBox.critical(self, "Load failed", msg)

    def on_loaded(self, data: CompanyData):
        if self.data is not None:
            self._flush_pending()   # pending typing belongs to the company being closed
        self.data = data
        self.setWindowTitle(f"ValueWorkbench — {data.ticker or data.cik}")
        self.h_ticker.setText(data.ticker or data.cik)
        self.h_name.setText(data.name)
        st = data.statements
        ltm = st.ltm_end.date().isoformat() if st.ltm_end is not None else "—"
        cached = "  ·  from cache" if data.from_cache else ""
        self.h_meta.setText(f"CIK {data.cik}  ·  LTM to {ltm}\nSEC data {data.fetched_at[:10]}{cached}  ·  $mm")
        self.h_meta.setMinimumWidth(self.h_meta.sizeHint().width())
        self.h_meta.setToolTip(f"SEC data fetched {data.fetched_at[:16]} UTC")
        self.statusBar().showMessage("Loaded.")
        self.market = None
        self.h_logo.setPixmap(QPixmap())
        self.h_logo.setText((data.ticker or data.name or "?")[:2].upper())
        self._show_targets()
        self.watch.current = data.cik
        self.watch.reload()
        self._show_saved_state()
        self.h_price.setText("")
        self.h_mcap.setText("")
        self.h_chg.setText("")
        saved = self.store.load_assumptions(data.cik, "overview") or {}
        self.overview.set_company(data.statements, saved.get("notes", ""))
        self.refresh_views()
        self.stale.company_opened(data.cik, data.filings)
        self.load_market(False)

    def _show_targets(self):
        t = self.store.load_assumptions(self.data.cik, "targets") or {}
        for box, k in ((self.t_price, "price_target"), (self.t_buy, "buy_target")):
            box.blockSignals(True)
            box.setValue(t.get(k) or 0)
            box.blockSignals(False)
            box.setEnabled(True)
        self._show_target_status()

    def show_synced(self, changed: set, who: str):
        """Work arrived from your other device: `changed` = (cik, analysis or table). Re-read the open company if
        it is one of them, so its pages can't save the older copy they still show over the newer one."""
        if not changed:
            return
        here = {what for cik, what in changed if self.data and cik in (self.data.cik, "_global")} - {"companies"}
        if here:
            if here & {"overrides", "tag_map"}:
                rebuild(self.data, self.settings, self.store)
            self._show_targets()
            self._show_saved_state()
            self.overview.set_company(self.data.statements,
                                      (self.store.load_assumptions(self.data.cik, "overview") or {}).get("notes", ""))
            self.refresh_views()
        self.watch.reload()
        folio = getattr(self, "portfolio", None)
        if folio is not None and folio.isVisible() and ("_global", "portfolio") in changed:
            folio.set_body(self.store.load_assumptions("_global", "portfolio"))
            folio.refresh(fetch=False)
        rw = getattr(self, "rank_win", None)
        if rw is not None and rw.isVisible():
            rw.refresh()
        dw = getattr(self, "data_win", None)
        if dw is not None and ("_global", "data_series") in changed:
            dw.reload()
        self.statusBar().showMessage(f"Updated with your work from {who}.", 8000)

    def load_market(self, refresh: bool):
        if not self.data or not self.data.ticker:
            self.overview.set_market(None)
            return
        self.statusBar().showMessage("Fetching market data…")
        self._mthread = QThread(self)
        self._mloader = MarketLoader(self.data.ticker, refresh, self.data.cik)
        self._mloader.moveToThread(self._mthread)
        self._mthread.started.connect(self._mloader.run)
        self._mloader.done.connect(self.on_market)
        self._mloader.done.connect(self._mthread.quit)
        self._mthread.start()

    def on_market(self, md, logo: bytes | None):
        if not self.data or (md and md.ticker != (self.data.ticker or "").upper()):
            return
        self.market = md
        self.overview.set_market(md)
        self._show_header_price(md)
        if logo:
            pm = QPixmap()
            if pm.loadFromData(logo):
                self.h_logo.setText("")
                self.h_logo.setPixmap(pm.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if md and md.price and self.buffett.a.price is None:
            from ..prices import Quote
            self.buffett.set_price(Quote(md.price, md.fetched_at, "Yahoo Finance"))
        from .. import market as _m
        self.model.set_market(md.price if md else None, _m.five_year_beta(md))
        self.model.set_estimates(md)
        if self.data:
            self._refresh_model_result()
        self._md = md
        self.rdcf.set_model(self.model.result, md)
        self.market_pe.set_market(md)
        self._refresh_moat()
        self.summary.set_market(md)
        self.mgmt.set_market(md)
        self.wtc.set_market(md, self._ke())
        self.tloss.set_market(md.price if md else None, md.daily if md else None)
        self._refresh_factor_sizing()
        self.ratios.set_market(md)
        self.comps.subject_md = md
        self.comps.set_subject_market(md.price if md else None, _m.five_year_beta(md))
        self._refresh_journal_metrics()
        self._show_target_status()
        self.watch.reload()
        self.statusBar().showMessage("Market data updated." if md else "Market data unavailable (offline?).")

    def _add_journal_entry(self, text: str):
        if self.data:
            self.store.add_note(self.data.cik, "journal", text)
            self.journal.set_entries(self.store.notes(self.data.cik, "journal"))

    def _journal_flags(self, n: int):
        i = [name for name, _ in FUNCTIONS].index("JOURNAL")
        self.tabs.setTabText(i, f"JOURNAL ⚑{n}" if n else "JOURNAL")
        if n:
            self.statusBar().showMessage(f"{n} kill criteri{'on' if n == 1 else 'a'} tripped: see the Journal tab.")

    def _inversion_problems(self, probs: list):
        """Inversion checklist Problems you haven't ticked as addressed: shown by the buy target, never a lock."""
        lbl = getattr(self, "h_inv", None)
        if lbl is None:
            return
        lbl.setText(f"⚠ {len(probs)} open problem{'s' if len(probs) != 1 else ''}" if probs else "")
        lbl.setToolTip("Inversion checklist (Journal tab), marked Problem and not ticked as addressed:\n• "
                       + "\n• ".join(probs) if probs else "")
        lbl.setVisible(bool(probs))

    def _journal_context(self) -> dict:
        """Saved work the Journal's inversion panel shows beside its checklist, and your other names."""
        if not self.data:
            return {}
        ctx = {k: self.store.load_assumptions(self.data.cik, k)
               for k in ("factors", "where_to_care", "moat", "reverse_dcf", "management")}
        res = getattr(self.wtc, "result", None)
        ctx["wtc_lines"] = [r["line"] for r in (res.rows if res else [])]
        ctx["peers"] = [t for t in self.watch.tickers() if t and t.upper() != (self.data.ticker or "").upper()]
        return ctx

    def _journal_metrics(self) -> dict:
        """Numbers the kill criteria can be tied to. Missing ones stay None (shown as NO DATA)."""
        if not self.data:
            return {}
        from ..analysis import fundamentals, scores
        st, md = self.data.statements, self.market
        m: dict = {}
        price = md.price if md else None
        m["price"] = price
        t = self.store.load_assumptions(self.data.cik, "targets") or {}
        if price and t.get("buy_target"):
            m["price_vs_buy"] = price / t["buy_target"]
        if price and t.get("price_target"):
            m["price_vs_target"] = price / t["price_target"]
        res = self.model.result
        if res:
            fys = [h for h in res.history if h["kind"] == "FY"]
            ltm = next((h for h in res.history if h["kind"] == "LTM"), None)
            m["rev_growth_fy"] = fys[-1]["growth"] if fys else None
            if ltm:
                m["op_margin_ltm"] = ltm["margin"]
                da = st.value("DA", ltm["label"])
                ebitda = (ltm["ebit"] or 0) + (da or 0) if ltm["ebit"] is not None else None
                if ebitda and ebitda > 0:
                    m["net_debt_ebitda"] = ((ltm["debt"] or 0) - (ltm["cash"] or 0)) / ebitda
        try:
            m["roic_ltm"] = fundamentals.oe_roic(st, self.buffett.result).get("ltm")
        except Exception:  # noqa: BLE001
            pass
        try:
            sic = (self.data.profile or {}).get("sic")
            z = [r for r in scores.altman(st, sic, scores.market_caps(st, md)) if r.get("z") is not None]
            m["altman_z"] = z[-1]["z"] if z else None
            b = [r for r in scores.beneish(st) if r.get("m") is not None]
            m["beneish_m"] = b[-1]["m"] if b else None
        except Exception:  # noqa: BLE001
            pass
        s = self.own.summary
        if s and (s["buy_value_12m"] or s["sell_value_12m"]):
            m["insider_net_sell"] = s["sell_value_12m"] - s["buy_value_12m"]
        mo = (self.store.load_assumptions(self.data.cik, "moat") or {}).get("_result") or {}
        m["moat_score"] = mo.get("value_per_share")
        sol = self.rdcf.sol
        if sol and sol.get("value") is not None and self.rdcf.inputs.target == "H":
            m["implied_cap"] = sol["value"]
        return m

    def _refresh_journal_metrics(self):
        if self.data:
            self.journal.set_metrics(self._journal_metrics())
            md = getattr(self, "market", None)
            self.journal.set_market(md if md is not None and md.ticker == (self.data.ticker or "").upper() else None)

    def _save_analysis(self, analysis: str, body: dict):
        if self.data:
            self.store.save_assumptions(self.data.cik, analysis, body)
            if analysis != "journal":
                self._refresh_journal_metrics()
            if analysis in ("model", "buffett"):
                self._refresh_versions(analysis)
                self._refresh_moat()
            if analysis == "model":
                self.rdcf.set_model(self.model.result, self._md)
                self.wtc.set_ke(self._ke())
                self._refresh_factor_sizing()
            if analysis == "factors":
                self.news.set_context(self.factors.items, self.factors.active, self.factors.revenue,
                                      self.factors.segments)

    def _refresh_moat(self):
        if not self.data:
            return
        from ..analysis import fundamentals
        roic = fundamentals.oe_roic(self.data.statements, self.buffett.result)
        by_period = dict(roic.get("roic_fy") or {})
        ltm = next((p.label for p in self.data.statements.periods if p.kind == "LTM"), None)
        if ltm and roic.get("ltm") is not None:
            by_period[ltm] = roic["ltm"]
        self.moat.set_data(self.data.statements, self.model.result, by_period)
        self.ratios.set_data(self.data.statements, self.model.result)

    def _load_peer(self, ticker: str):
        from ..workspace import load_peer
        return load_peer(ticker, self.settings)

    def _peer_sources(self) -> list[tuple[str, str]]:
        out = []
        for cik, ticker, _n, _u in self.store.companies():
            if self.data and cik == self.data.cik:
                continue
            if (self.store.load_assumptions(cik, "comps") or {}).get("peers"):
                out.append((cik, ticker or cik))
        return out

    def _copy_peers(self, cik: str):
        body = self.store.load_assumptions(cik, "comps") or {}
        peers = list(body.get("peers", []))
        other = next((t for c, t, _n, _u in self.store.companies() if c == cik), "")
        if other and self.data and other != self.data.ticker:
            peers.append(other)   # the other subject is itself a peer of this one
        self.comps.set_peers(peers)

    def _save_moat(self, body: dict):
        if self.data:
            self.store.save_assumptions(self.data.cik, "moat", body)
            self._refresh_versions("moat")
            self.model.set_moat((body.get("_result") or {}).get("value_per_share"))

    def _moat_others(self) -> list[float]:
        out = []
        for cik, _t, _n, _u in self.store.companies():
            if self.data and cik == self.data.cik:
                continue
            b = self.store.load_assumptions(cik, "moat") or {}
            v = (b.get("_result") or {}).get("value_per_share")
            if v is not None:
                out.append(v)
        return out

    def _ke(self):
        res = self.model.result
        return res.capital.get("ke") if res else None

    def _show_too_hard(self, body: dict | None):
        g = (body or {}).get("gate") or {}
        self.h_hard.setVisible(bool(g.get("too_hard")))
        self.h_hard.setToolTip("You marked this too hard on Where to Care" +
                               (f": {g['too_hard_why']}" if g.get("too_hard_why") else "") + ". Click to see it.")

    def _save_wtc(self, body: dict):
        self._show_too_hard(body)
        self.model.set_materiality(body.get("materiality"))
        if self.data:
            self.store.save_assumptions(self.data.cik, "where_to_care", body)
            self._refresh_versions("where_to_care")
            self._refresh_factor_sizing()

    def _refresh_factor_sizing(self):
        from ..analysis.where_to_care import segment_revenue
        segs = segment_revenue(self.data.segments, self.data.statements) if self.data else []
        self.factors.set_sizing(self.wtc.result, segs)
        self.news.set_context(self.factors.items, self.factors.active, self.factors.revenue, self.factors.segments)

    def _refresh_versions(self, analysis: str):
        page = {"model": self.model, "buffett": self.buffett, "where_to_care": self.wtc,
                "moat": self.moat}[analysis]
        page.set_versions(self.store.versions(self.data.cik, analysis))

    def _save_version(self, analysis: str, note: str):
        if not self.data:
            return
        page = {"model": self.model, "buffett": self.buffett, "where_to_care": self.wtc,
                "moat": self.moat}[analysis]
        self.store.save_version(self.data.cik, analysis, page.body(), note)
        self._refresh_versions(analysis)
        self.statusBar().showMessage("Version saved.")

    def _delete_versions(self, analysis: str, ids: list):
        if not self.data:
            return
        n = sum(self.store.delete_version(self.data.cik, analysis, i) for i in ids)
        self._refresh_versions(analysis)
        self.statusBar().showMessage("Selected versions deleted." if n else "Nothing deleted.")

    def _open_version(self, analysis: str, body: dict):
        if not self.data:
            return
        body = {k: v for k, v in body.items() if not k.startswith("_")}
        self.store.save_assumptions(self.data.cik, analysis, body)
        if analysis == "moat":
            self.moat.set_card(body, self._moat_others())
        elif analysis == "where_to_care":
            self.wtc.set_data(self.data.statements, body, self.data.segments, self._ke())
            self._refresh_factor_sizing()
        elif analysis == "model":
            self.model.set_data(self.data.statements, body)
        else:
            self.buffett.set_data(self.data.statements, body)
            self.overview.set_buffett(self.buffett.result)
        self._refresh_versions(analysis)
        self.statusBar().showMessage("Opened the selected version; your previous state is still in the history.")

    def _queue_notes(self, text: str):
        self._pending_notes = text
        self._notes_timer.start()

    def _save_notes(self):
        if self.data and self._pending_notes is not None:
            self.store.save_assumptions(self.data.cik, "overview", {"notes": self._pending_notes})
            self._pending_notes = None

    def refresh_views(self):
        self.populate()
        self.populate_checks()
        self.populate_filed()
        self.buffett.set_data(self.data.statements, self.store.load_assumptions(self.data.cik, "buffett"))
        self.overview.set_buffett(self.buffett.result)
        self.buffett.set_versions(self.store.versions(self.data.cik, "buffett"))
        self.segments.set_data(self.data.segments, self.data.statements)
        self.model.moat_score = ((self.store.load_assumptions(self.data.cik, "moat") or {}).get("_result") or {}).get("value_per_share")
        self.model.set_consensus(self.store.load_assumptions(self.data.cik, "consensus"),
                                 (self.store.load_assumptions(self.data.cik, "where_to_care") or {}).get("materiality"))
        self.model.set_data(self.data.statements, self.store.load_assumptions(self.data.cik, "model"))
        self._refresh_model_result()
        self.model.set_versions(self.store.versions(self.data.cik, "model"))
        self._md = None
        self.rdcf.inputs = RdcfInputs.from_body(self.store.load_assumptions(self.data.cik, "reverse_dcf"))
        self.rdcf.set_model(self.model.result, None)
        self.base_rates.set_company(self.data.profile, self.store.load_assumptions(self.data.cik, "base_rates"))
        self.base_rates.set_model(self.model.result, None)
        self.market_pe.set_company(self.data.cik, self.data.ticker, self.data.facts, self.data.statements)
        self._refresh_moat()
        self.summary.set_data(self.data.statements, self.data.profile)
        self.summary.request_refresh()
        self.moat.set_card(self.store.load_assumptions(self.data.cik, "moat"), self._moat_others())
        self.moat.set_versions(self.store.versions(self.data.cik, "moat"))
        self.docs.set_company(self.data.cik, self.data.filings, self.store.load_assumptions(self.data.cik, "documents"))
        self.mgmt.set_data(self.data.statements, self.store.load_assumptions(self.data.cik, "management"),
                           self.buffett.result, self.data.filings,
                           self.model.result.history if self.model.result else [], facts=self.data.facts)
        self._show_too_hard(self.store.load_assumptions(self.data.cik, "where_to_care"))
        self.wtc.set_data(self.data.statements, self.store.load_assumptions(self.data.cik, "where_to_care"),
                          self.data.segments, self._ke())
        self.wtc.set_versions(self.store.versions(self.data.cik, "where_to_care"))
        self.factors.set_data(self.store.load_assumptions(self.data.cik, "factors"))
        self.tloss.price = self.tloss.daily = None
        self.tloss.set_data(self.data.statements, self.store.load_assumptions(self.data.cik, "theoretical_loss"))
        self.notes_page.set_company(self.data.cik, self.store.load_assumptions(self.data.cik, "notes"))
        self.journal.set_data(self.store.load_assumptions(self.data.cik, "journal"),
                              self.store.notes(self.data.cik, "journal"))
        self.journal.set_log(self.store.load_assumptions(self.data.cik, "journal_log"))
        self.journal.set_inversion(self.store.load_assumptions(self.data.cik, "inversion"))
        self.own.set_company(self.data.cik, self.data.ticker, self.data.name, self.data.filings,
                             (self.store.load_assumptions("_global", "watched_managers") or {}).get("ciks", []))
        self.news.set_company(self.data.cik, self.data.ticker, self.data.name, self.data.filings,
                              self.store.load_assumptions(self.data.cik, "news"))
        self._refresh_factor_sizing()
        self.comps.subject_md = None
        self.comps.set_companies(self._peer_sources())
        self.comps.set_subject(self.data.ticker or self.data.cik, self.data.statements,
                               self.store.load_assumptions(self.data.cik, "comps"))
        self._refresh_journal_metrics()
        # A rebuild (filings arriving, a mapping change) clears the market-based views above; put the
        # market data we already have back, or Comps history / Model beta / loss stats stay blank.
        md = getattr(self, "market", None)
        if md is not None and md.ticker == (self.data.ticker or "").upper():
            self.on_market(md, None)

    def show_group(self, group: str):
        """Show only this group's tabs and open the page last used in it (else its first)."""
        names = dict(GROUPS)[group]
        want = self._last_in_group.get(group, names[0])
        idx = [n for n, _ in FUNCTIONS].index(want)
        self._group = group
        self.tabs.blockSignals(True)          # hiding the current tab makes Qt jump tabs; ignore that
        self.tabs.setTabVisible(idx, True)
        self.tabs.setCurrentIndex(idx)
        for i, (name, enabled) in enumerate(FUNCTIONS):
            self.tabs.setTabVisible(i, enabled and GROUP_OF[name] == group)
        self.tabs.setCurrentIndex(idx)
        self.tabs.blockSignals(False)
        for g, b in self.group_buttons.items():
            b.setChecked(g == group)
        self._switch_page(idx)

    def _switch_page(self, index: int):
        if 0 <= index < len(FUNCTIONS):
            name = FUNCTIONS[index][0]
            g = GROUP_OF[name]
            self._last_in_group[g] = name
            if getattr(self, "_group", None) != g:
                self.show_group(g)
        if index < self.pages.count():
            self.pages.setCurrentIndex(index)
        if 0 <= index < len(FUNCTIONS) and FUNCTIONS[index][0] == "JOURNAL":
            self._refresh_journal_metrics()
        on_fin = FUNCTIONS[index][0] == "FINANCIALS" if 0 <= index < len(FUNCTIONS) else False
        for b in self.fin_buttons:
            b.setVisible(on_fin)
        self._fin_docks(on_fin)

    FIN_DOCKS = ("SourceDock", "ChecksDock", "FiledDock")

    def _fin_docks(self, show: bool):
        """Source / Checks / Filed lines belong to the statements, so they only take space on FINANCIALS."""
        if not hasattr(self, "_fin_dock_state"):
            return
        for name in self.FIN_DOCKS:
            d = self.findChild(QDockWidget, name)
            if d is None:
                continue
            if show:
                d.setVisible(self._fin_dock_state.get(name, True))
            else:
                if self._on_fin:
                    self._fin_dock_state[name] = d.isVisible()
                d.hide()
        self._on_fin = show

    def _save_buffett(self, body: dict):
        if self.data:
            self.store.save_assumptions(self.data.cik, "buffett", body)
            self.overview.set_buffett(self.buffett.result)
            self._refresh_versions("buffett")
            self.mgmt.buffett = self.buffett.result
            self.mgmt.render()
            self._refresh_moat()

    def _fetch_price(self):
        if not self.data:
            return
        from ..prices import latest_price
        self.statusBar().showMessage("Fetching price…")
        q = latest_price(self.data.ticker or "")
        self.buffett.set_price(q)
        self.statusBar().showMessage("Price updated." if q else "Price fetch failed; type a price in.")

    # ----- statement tree -----
    def populate(self):
        st = self.data.statements
        self.tree.clear()
        self.tree.setColumnCount(len(st.periods) + 1)
        self.tree.setHeaderLabels(["In millions of USD"] + [p.label for p in st.periods])
        header = self.tree.header()
        header.setStretchLastSection(False)
        for c in range(1, len(st.periods) + 1):
            header.setSectionResizeMode(c, QHeaderView.ResizeToContents)
            self.tree.headerItem().setTextAlignment(c, Qt.AlignRight | Qt.AlignVCenter)
        section_font = theme.ui_font(10)
        section_font.setBold(True)
        for section, roots in STATEMENTS.items():
            head = QTreeWidgetItem([section.upper()])
            head.setFont(0, section_font)
            head.setForeground(0, QBrush(QColor(theme.AMBER)))
            self.tree.addTopLevelItem(head)
            for root in roots:
                self._add(head, root)
            head.setExpanded(True)
        self.apply_empty_filter()
        self.detail_view()

    def _add(self, parent, line):
        st = self.data.statements
        node = QTreeWidgetItem(parent, [line.label])
        node.setData(0, KEY_ROLE, line.key)
        if line.formula:
            node.setForeground(0, QBrush(QColor(theme.MUTED)))
            node.setToolTip(0, line.note or "Derived line")
        for col, p in enumerate(st.periods, start=1):
            cell = st.cells.get((line.key, p.label))
            node.setFont(col, self.mono)
            node.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            if not cell:
                continue
            node.setText(col, fmt(cell.shown, line.unit))
            via = cell.sources[0].via if cell.sources else ""
            if cell.override is not None or via == "your mapping":
                node.setForeground(col, QBrush(QColor(theme.BLUE)))
            elif p.kind == "LTM":
                node.setForeground(col, QBrush(QColor(theme.ACCENT)))
            if cell.warnings:
                node.setBackground(col, QBrush(QColor(theme.AMBER_BG)))
                node.setToolTip(col, "\n".join(cell.warnings))
        for child in line.children:
            self._add(node, child)
        return node

    def _tree_clicked(self, item, col: int):
        """Clicking a line's name opens or closes it, not just the small arrow."""
        if col == 0 and item.childCount():
            from PySide6.QtGui import QCursor
            x = self.tree.viewport().mapFromGlobal(QCursor.pos()).x()
            if x >= self.tree.visualItemRect(item).left():      # not on the arrow (Qt handles that itself)
                item.setExpanded(not item.isExpanded())
        self.show_source(col)

    def summary_view(self):
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top.setExpanded(True)
            for j in range(top.childCount()):
                top.child(j).setExpanded(False)
        self.tree.resizeColumnToContents(0)

    def detail_view(self):
        self.tree.expandAll()
        self.tree.resizeColumnToContents(0)

    def toggle_empty(self):
        self.hide_empty = not self.hide_empty
        self.apply_empty_filter()

    def apply_empty_filter(self):
        """Hide lines the company never filed (and that have no filed children)."""
        def visit(node) -> bool:
            has_data = any(node.text(c) for c in range(1, self.tree.columnCount()))
            child_data = [visit(node.child(i)) for i in range(node.childCount())]
            keep = has_data or any(child_data) or node.data(0, KEY_ROLE) is None
            node.setHidden(self.hide_empty and not keep)
            return has_data or any(child_data)
        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))
        self.tree.resizeColumnToContents(0)

    def _tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        if not item or not item.data(0, KEY_ROLE):
            return
        self._col = self.tree.columnAt(pos.x()) or self._col
        self.tree.setCurrentItem(item, self._col)
        menu = QMenu(self)
        menu.addAction("Override value…", self.override)
        menu.addAction("Clear override", self.clear_override)
        menu.addSeparator()
        key = item.data(0, KEY_ROLE)
        menu.addAction("Chart this line", lambda: self.open_chart(f"line:{key}"))
        menu.addAction("Add line to current chart", lambda: self.open_chart(f"line:{key}", True))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # ----- checks + filed lines -----
    def populate_checks(self):
        checks = [c for c in (self.data.checks or []) if c.status != "ok"]
        order = {"fail": 0, "warn": 1}
        checks.sort(key=lambda c: (order[c.status], c.period))
        self.checks_table.setRowCount(len(checks))
        color = {"fail": theme.RED, "warn": theme.AMBER}
        for r, c in enumerate(checks):
            for col, text in enumerate([c.period, c.name, c.detail]):
                it = QTableWidgetItem(text)
                if col < 2:
                    it.setForeground(QBrush(QColor(color[c.status])))
                it.setToolTip(c.detail)
                self.checks_table.setItem(r, col, it)
        theme.fit_columns(self.checks_table)
        self.checks_table.resizeRowsToContents()
        summary = summarize(self.data.checks or [])
        fails = any(c.status == "fail" for c in self.data.checks or [])
        warns = any(c.status == "warn" for c in self.data.checks or [])
        self.chip_checks.setObjectName("ChipFail" if fails else "ChipWarn" if warns else "ChipOk")
        self.chip_checks.setText(("●  " if (fails or warns) else "✓  ") + summary)
        self.chip_checks.style().unpolish(self.chip_checks)
        self.chip_checks.style().polish(self.chip_checks)

    def populate_filed(self):
        from ..edgar import suggest as G
        u = self.data.unmapped if self.data else None
        if u is None or u.empty:
            self.filed_table.setRowCount(0)
            self._filed_rows = None
            return
        ignored = set((self.store.load_assumptions(self.data.cik, "filed_ignored") or {}).get("concepts", []))
        t = G.table(u, self.data.statements, ignored)
        hidden = int((t["small"] | t["ignored"]).sum())
        if not self.filed_all.isChecked():
            t = t[~(t["small"] | t["ignored"])]
        self._filed_rows = t.reset_index(drop=True)
        self.filed_all.setText(f"Show {hidden} hidden lines (small, not needed, ignored)")
        self.filed_table.setRowCount(len(self._filed_rows))
        for r, row in self._filed_rows.iterrows():
            best = row["best"]
            sug = ""
            if row.get("no_need"):
                sug = "not needed"
            elif row["ignored"]:
                sug = "ignored"
            elif best:
                sug = (f"already shown as {best['label']}" if best["duplicate"] else "→ " + best["label"])
            vals = [row["statement"], "", fmt(row["value"], "USD")]
            tip = f"{row['label']}\n{row['concept']}\nperiod ending {row['end']}"
            if best:
                tip += f"\n\nSuggested: {best['label']} ({best['why']})"
            for col, text in enumerate(vals):
                it = QTableWidgetItem(str(text))
                it.setToolTip(tip)
                if col == 0 or row["small"] or row["ignored"]:
                    it.setForeground(QBrush(QColor(theme.MUTED)))
                if col == 2:
                    it.setFont(self.mono)
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.filed_table.setItem(r, col, it)
            import html as _h
            color = theme.MUTED if (row["small"] or row["ignored"]) else theme.TEXT
            txt = f"<span style='color:{color}'>{_h.escape(str(row['label']))}</span>"
            if sug:
                sc = theme.BLUE if best and not best["duplicate"] and sug.startswith("→") else theme.FAINT
                txt += f"<br><span style='color:{sc}'>{_h.escape(sug)}</span>"
            lab = QLabel(txt)
            lab.setWordWrap(True)
            lab.setToolTip(tip)
            lab.setStyleSheet("background: transparent; padding: 2px 4px;")
            lab.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.filed_table.setCellWidget(r, 1, lab)
        self.filed_table.resizeColumnToContents(0)
        self.filed_table.resizeColumnToContents(2)
        self._fit_filed_rows()

    def _fit_filed_rows(self, *_):
        w = self.filed_table.columnWidth(1)
        for r in range(self.filed_table.rowCount()):
            lab = self.filed_table.cellWidget(r, 1)
            if lab is not None:
                self.filed_table.setRowHeight(r, max(26, lab.heightForWidth(w - 14) + 8))

    def _selected_filed(self) -> list:
        if getattr(self, "_filed_rows", None) is None:
            return []
        return [self._filed_rows.iloc[i.row()] for i in self.filed_table.selectionModel().selectedRows()]

    def accept_suggestions(self):
        rows = [r for r in self._selected_filed() if r["best"] and not r["best"]["duplicate"]]
        if not rows:
            QMessageBox.information(self, "Use suggestion", "Select a line that has a suggestion (blue) first.")
            return
        for r in rows:
            self.store.set_tag_map(self.data.cik, r["concept"], r["best"]["key"],
                                   f"suggestion accepted for label '{r['label']}'")
        self._rebuild(f"Mapped {len(rows)} line{'s' if len(rows) > 1 else ''}. Check the tie-outs in CHECKS.")

    def ignore_filed(self):
        rows = self._selected_filed()
        if not rows:
            return
        body = self.store.load_assumptions(self.data.cik, "filed_ignored") or {}
        concepts = set(body.get("concepts", []))
        for r in rows:
            concepts.symmetric_difference_update({r["concept"]})      # ignore, or un-ignore if already ignored
        self.store.save_assumptions(self.data.cik, "filed_ignored", {"concepts": sorted(concepts)})
        self.populate_filed()

    def map_selected(self):
        rows = self._selected_filed()
        if not rows or not self.data:
            return
        row = rows[0]
        key = MapDialog.pick(self, row, self.items)
        if key:
            self.store.set_tag_map(self.data.cik, row["concept"], key, f"mapped from label '{row['label']}'")
            self._rebuild(f"Mapped {row['concept']} → {key} for {self.data.ticker or self.data.cik}.")

    def unmap(self):
        if not self.data:
            return
        current = self.store.tag_map(self.data.cik)
        if not current:
            QMessageBox.information(self, "Mappings", "No custom mappings for this company.")
            return
        choices = [f"{c}  →  {k}" for c, k in current.items()]
        choice, ok = QInputDialog.getItem(self, "Undo a mapping", "Remove:", choices, 0, False)
        if ok:
            concept = choice.split("  →  ")[0]
            self.store.set_tag_map(self.data.cik, concept, None, "removed")
            self._rebuild(f"Removed mapping for {concept}.")

    def _rebuild(self, message: str):
        rebuild(self.data, self.settings, self.store)
        self.refresh_views()
        self.statusBar().showMessage(message)

    # ----- provenance + overrides -----
    def _selected(self):
        item = self.tree.currentItem()
        if not item or not self.data:
            return None, None, None
        key = item.data(0, KEY_ROLE)
        col = self.tree.currentColumn() or self._col
        if not key or col < 1 or col > len(self.data.statements.periods):
            return key, None, None
        period = self.data.statements.periods[col - 1].label
        return key, period, self.data.statements.cells.get((key, period))

    def show_source(self, col: int | None = None):
        if col:
            self._col = col
        key, period, cell = self._selected()
        if not key:
            self.source_text.setPlainText("")
            return
        line = self.items[key]
        out = [f"{line.label}", f"[{key}]  ·  {period or 'click a number'}", ""]
        if cell:
            out.append(f"VALUE        {fmt(cell.value, line.unit)}")
            if cell.override is not None:
                out.append(f"YOUR VALUE   {fmt(cell.override, line.unit)}")
                ov = self.store.current_overrides(self.data.cik).get((key, period))
                if ov:
                    out.append(f"  why: {ov[1] or '—'}  ({ov[2][:16]})")
            for s in cell.sources:
                out.append("")
                out.append(f"{s.role:<7}{s.form} filed {s.filed}")
                out.append(f"       accession {s.accn}")
                out.append(f"       {s.tag}")
                if s.label:
                    out.append(f"       “{s.label}”")
                span = f"{s.start} → {s.end}" if s.start else f"as of {s.end}"
                out.append(f"       {span}   raw {s.val:,.0f}")
                out.append(f"       matched by: {s.via}")
            if cell.derived_from:
                out.append("")
                out.append("DERIVED FROM " + ", ".join(self.items[k].label for k in cell.derived_from))
            for w in cell.warnings:
                out.append("")
                out.append(f"⚠ {w}")
        if line.tags:
            out.append("")
            out.append("Tags tried in order: " + ", ".join(line.tags))
        if line.note:
            out.append(line.note)
        self.source_text.setPlainText("\n".join(out))

    def override(self):
        key, period, cell = self._selected()
        if not cell:
            return
        line = self.items[key]
        unit_note = "$ per share" if line.unit == "USD/shares" else "$mm (shares in mm)"
        current = (cell.shown or 0) / scale(line.unit)
        value, ok = QInputDialog.getDouble(self, "Override", f"{line.label}, {period} in {unit_note}:",
                                           current, -1e12, 1e12, 3)
        if not ok:
            return
        note, ok = QInputDialog.getText(self, "Override", "Why? (saved with the override)")
        if not ok:
            return
        self.store.set_override(self.data.cik, key, period, value * scale(line.unit), note)
        self._rebuild(f"Override saved for {line.label}, {period}.")

    def clear_override(self):
        key, period, cell = self._selected()
        if cell and cell.override is not None:
            self.store.set_override(self.data.cik, key, period, None, "cleared")
            self._rebuild("Override cleared.")

    # ----- misc -----
    def export(self):
        if not self.data:
            return
        default = f"{self.data.ticker or self.data.cik}_workbench.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "Export to Excel", default, "Excel (*.xlsx)")
        if path:
            from ..excel_book import export_full
            try:
                export_full(path, self.data, self.export_context())
                self.statusBar().showMessage(f"Exported every tab to {path}")
            except Exception as e:  # never lose the export over one sheet: fall back to the data-only book
                export_workbook(self.data, path)
                self.statusBar().showMessage(f"Full export failed ({e}); saved the financials only to {path}")

    def export_context(self) -> dict:
        """Everything the Excel book needs from the live pages and saved work."""
        from ..edgar import segments as S
        cik = self.data.cik
        ctx = {"buffett_a": self.buffett.a, "buffett_res": self.buffett.result,
               "model_a": self.model.a, "model_res": self.model.result,
               "tl_sugg": self.tloss.sugg, "tl_inp": self.tloss.inputs, "tl_res": getattr(self.tloss, "res", None)}
        seg = getattr(self.segments, "seg", None)
        frames = []
        if seg is not None and not seg.empty:
            for a in S.axes_present(seg):
                for metric in S.metrics_for(seg, a):
                    first = S.view_table(seg, a, metric, "$mm", 10, self.data.statements, 0)
                    for k, name in enumerate(first.get("breakdowns") or [""]):
                        r = first if k == 0 else S.view_table(seg, a, metric, "$mm", 10, self.data.statements, k)
                        frames.append((f"{S.AXIS_LABELS.get(a, a)}: {metric} ($mm). {name}", r.get("table"), "$"))
        ctx["segments"] = frames
        try:
            import pandas as pd
            from ..analysis import comps as C
            rows = self.comps._rows()
            if rows:
                df = pd.DataFrame([{m[0]: r.get(m[1]) for m in C.PEER_METRICS} for _t, _k, r in rows],
                                  index=[t + (" (subject)" if k == "subject" else "") for t, k, _r in rows])
                ctx["comps"] = [("Peer multiples and metrics (LTM)", df, "")]
        except Exception:
            pass
        ctx["rdcf"] = self.store.load_assumptions(cik, "reverse_dcf")
        bodies = {}
        for sheet, key, title in (("Moat", "moat", "Moat scorecard"), ("Where to Care", "where_to_care", "Where to Care"),
                                  ("Critical Factors", "factors", "Critical factors"),
                                  ("Management", "management", "Management"), ("Journal", "journal", "Journal: thesis and kill criteria"),
                                  ("Notes", "notes", "Notes"), ("Targets", "targets", "Price and buy targets")):
            b = self.store.load_assumptions(cik, key)
            if b:
                if key == "notes" and isinstance(b, dict):
                    b = {"text": b.get("text") or b.get("html", "")}
                bodies[sheet] = (title, b)
        ctx["bodies"] = bodies
        from ..excel_book import window_context
        ctx.update(window_context(self))
        return ctx

    def _cik_of(self, ticker: str):
        return next((c for c, t, _n, _u in self.store.companies() if (t or "").upper() == ticker.upper()), None)

    def open_chart(self, series_id: str | None = None, add: bool = False):
        """Metric chart window (non-modal), optionally with one series preselected."""
        from .metric_chart import ChartWindow, inputs_from
        if getattr(self, "chart_win", None) is None:
            self.chart_win = ChartWindow(lambda: inputs_from(self), self.store, self)
            self.chart_win.setWindowIcon(self.windowIcon())
            self.store.listeners.append(self.chart_win.request_refresh)
        self.chart_win.show_series(series_id, add)

    def _chart_series(self):
        """Series catalog for the right-click "Chart" menu, cached per company and save."""
        from ..analysis import metric_series
        from .metric_chart import inputs_from
        if not self.data:
            return []
        stamp = (self.data.cik, id(self.data.statements), id(self.model.result), id(self.buffett.result),
                 id(self.market))
        if getattr(self, "_chart_cache", (None,))[0] != stamp:
            inp = inputs_from(self)
            cat = metric_series.catalog(inp["statements"], inp["model"], inp["caps"], inp["roic_fy"],
                                        inp["buffett"]) if inp else []
            self._chart_cache = (stamp, cat)
        return self._chart_cache[1]

    def _refresh_model_result(self):
        """Keep the saved Model's computed figures (EPS, value) current for RANK and Summary. Only `_result`
        changes, which sync treats as app-filled, so this never beats your typed work on another device."""
        saved = self.store.load_assumptions(self.data.cik, "model")
        if saved is None or self.model.result is None:
            return
        new = self.model.body()
        from ..analysis.dcf import ModelAssumptions
        same = ModelAssumptions.from_dict(saved).to_dict() == ModelAssumptions.from_dict(new).to_dict()
        if same and new.get("_result") != saved.get("_result"):
            new = dict(saved, _result=new.get("_result"))     # keep the saved fields exactly as they were
            self.store.save_assumptions(self.data.cik, "model", new)

    def open_rank(self):
        """RANK window (non-modal): your saved names side by side."""
        if getattr(self, "rank_win", None) is None:
            from .rank_window import RankWindow

            def names():
                return [(c, t, n) for c, t, n, _u in self.store.companies() if t and self.watch.is_saved(c)]
            self.rank_win = RankWindow(self.store, names)
            self.rank_win.setWindowIcon(self.windowIcon())
            self.rank_win.open_ticker.connect(self.open_ticker)
            self.rank_win.resize(1500, 700)
        self.rank_win.refresh()
        self.rank_win.show()
        self.rank_win.raise_()

    def open_portfolio(self):
        if getattr(self, "portfolio", None) is None:
            from .. import market as _m
            from .portfolio_page import PortfolioPage

            def target(t):
                c = self._cik_of(t)
                return (self.store.load_assumptions(c, "targets") or {}).get("price_target") if c else None

            def status(t):
                c = self._cik_of(t)
                return (self.store.load_assumptions(c, "journal") or {}).get("status", "") if c else ""
            self.portfolio = PortfolioPage(load_md=lambda t: _m.load(t, cik=self._cik_of(t)),
                                           names=self.watch.tickers, targets=target, statuses=status)
            self.portfolio.changed.connect(lambda b: self.store.save_assumptions("_global", "portfolio", b))
            self.portfolio.resize(1600, 950)
        self.portfolio.set_body(self.store.load_assumptions("_global", "portfolio"))
        self.portfolio.show()
        self.portfolio.raise_()
        self.portfolio.refresh(fetch=False)

    def open_data(self):
        """DATA window (non-modal): FRED / BLS / BEA / Census / EIA series, pinned and linked to names and factors."""
        if getattr(self, "data_win", None) is None:
            from .data_window import DataWindow

            def company():
                d = self.data
                return (d.cik, d.ticker or d.cik, self.store.load_assumptions(d.cik, "factors")) if d else None
            self.data_win = DataWindow(self.store, company)
            self.data_win.setWindowIcon(self.windowIcon())
            self.data_win.resize(1340, 860)
        self.data_win.reload()
        self.data_win.show()
        self.data_win.raise_()

    def open_settings(self) -> bool:
        ok = SettingsDialog(self.settings, self).exec() == QDialog.Accepted
        if ok and hasattr(self, "docs") and self.settings.sec_user_agent:
            self.docs.sec.ua = self.settings.sec_user_agent
            self.own.client.ua = self.settings.sec_user_agent
            self.market_pe.user_agent = self.settings.sec_user_agent
        if ok and self.data:
            self.statusBar().showMessage("Settings saved. Reload to apply.")
        return ok
