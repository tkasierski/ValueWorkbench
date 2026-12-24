"""COMPS tab: guideline public companies (a peer list per company) and comparable transactions.

Peers load in the background from SEC + Yahoo and are cached for the session. Transactions
are typed in by you; the app only does the arithmetic.
"""
from __future__ import annotations

import statistics

from PySide6.QtCore import QObject, QPointF, QRectF, QThread, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QSizePolicy, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..analysis import comps as C
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

CV_COLOR = {"tight": theme.ACCENT, "moderate": theme.AMBER, "wide": theme.RED}
IFRS_BG = "#3a3312"     # yellow tint on IFRS (20-F / 40-F) peers' rows
IFRS_FG = "#f2d464"
STAT_ROWS = [("Mean", "mean"), ("Median", "median"), ("High", "high"), ("Low", "low"),
             ("Coeff. of variation", "cv")]


class PeerLoader(QObject):
    loaded = Signal(object)   # workspace.Peer
    finished = Signal()

    def __init__(self, tickers: list[str], load_fn):
        super().__init__()
        self.tickers, self.load_fn = tickers, load_fn

    def run(self):
        for t in self.tickers:
            try:
                self.loaded.emit(self.load_fn(t))
            except Exception as e:  # noqa: BLE001
                from ..workspace import Peer
                self.loaded.emit(Peer(t, "", "", None, None, str(e)))
        self.finished.emit()


class CompsPage(PanelPage):
    page_key = "comps_v2"     # v2: Implied value moved to full width (drops the old saved layout once)
    changed = Signal(dict)          # body to save for this company
    copy_requested = Signal(str)    # cik of the company whose peer list to copy

    def __init__(self, load_peer=None):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.load_peer = load_peer
        self.cache: dict = {}        # ticker -> Peer (session cache, shared across subjects)
        self.set = C.CompsSet()
        self.subject = None          # (ticker, statements, price, beta)
        self._threads = []
        self._loading_txn = False

        # peers
        pc, pl = card()
        add = QHBoxLayout()
        self.peer_in = QLineEdit()
        self.peer_in.setPlaceholderText("Add tickers (comma or space separated), Enter")
        self.peer_in.returnPressed.connect(self._add_peers)
        add.addWidget(self.peer_in, 1)
        pl.addLayout(add)
        self.peer_list = QListWidget()
        self.peer_list.setFont(self.mono)
        pl.addWidget(self.peer_list, 1)
        row = QHBoxLayout()
        rm = QPushButton("Remove")
        rm.clicked.connect(self._remove_peer)
        rl = QPushButton("Reload")
        rl.setToolTip("Fetch the peers' filings and prices again")
        rl.clicked.connect(lambda: self._load(list(self.set.peers), force=True))
        row.addWidget(rm)
        row.addWidget(rl)
        pl.addLayout(row)
        cp = QHBoxLayout()
        self.copy_box = QComboBox()
        self.copy_box.setToolTip("Start from another company's peer list (you can edit it after)")
        cpb = QPushButton("Copy list")
        cpb.clicked.connect(lambda: self.copy_box.currentData() and self.copy_requested.emit(self.copy_box.currentData()))
        cp.addWidget(self.copy_box, 1)
        cp.addWidget(cpb)
        pl.addLayout(cp)
        self.status = grid.note("")
        pl.addWidget(self.status)
        pc.setMinimumWidth(230)
        pc.setMaximumWidth(300)
        p_peers = self.add_panel("peers", "PEERS  ·  THIS COMPANY", pc, Qt.LeftDockWidgetArea)

        # guideline table
        gc, gl = card()
        gb = QHBoxLayout()
        self.ifrs_box = QCheckBox("Leave IFRS peers out of peer stats")
        self.ifrs_box.setChecked(True)
        self.ifrs_box.setToolTip(
            "On by default, so US GAAP and IFRS numbers aren't blindly mixed. Peers whose accounting differs from "
            "the subject's (IFRS 20-F / 40-F filers for a US company) still show, tinted yellow, but are left out "
            "of the mean, median, high / low, percentiles and CV here, the implied values and the trend median.\n"
            "Why: IFRS 16 puts lease costs below EBITDA (EV / EBITDA and EV / EBIT look cheaper), their LTM is the "
            "last fiscal year (no 10-Q), and figures are in their reporting currency. Saved with this company.")
        self.ifrs_box.toggled.connect(self._ifrs_toggled)
        gb.addWidget(self.ifrs_box)
        self.ifrs_note = QLabel("")
        self.ifrs_note.setStyleSheet(f"color: {IFRS_FG};")
        gb.addWidget(self.ifrs_note)
        gb.addStretch()
        gl.addLayout(gb)
        self.g_table = grid.table()
        gl.addWidget(self.g_table, 1)
        gl.addWidget(grid.note(
            "LTM figures from each company's filings; current prices. Stats exclude the subject. Coefficient of "
            "variation = standard deviation / mean across peers: green under 0.25 (peers agree, the multiple is a "
            "reliable yardstick), amber 0.25-0.5, red above 0.5 (the median hides a wide spread). Yellow rows are "
            "IFRS filers (20-F / 40-F): hover the name for currency, LTM and lease notes."))
        p_g = self.add_panel("guideline", "GUIDELINE PUBLIC COMPANIES", gc, right_of=p_peers)

        # implied values
        ic, il = card()
        ib = QHBoxLayout()
        ib.addWidget(QLabel("Apply multiples to"))
        self.i_basis = QComboBox()
        for k, label in C.BASES:
            self.i_basis.addItem(label, k)
        self.i_basis.setToolTip("The subject's figure each multiple is applied to. NTM uses consensus (revenue and "
                                "EPS only). Normalized uses the figures you type in the 'Yours' column. A row's "
                                "own Basis setting overrides this.")
        self.i_basis.currentIndexChanged.connect(self._implied_settings_edited)
        ib.addWidget(self.i_basis)
        ib.addSpacing(12)
        ib.addWidget(QLabel("Peer statistic"))
        self.i_stat = QComboBox()
        for k, label in C.PEER_STATS:
            self.i_stat.addItem(label, k)
        self.i_stat.setToolTip("Which point of the peer (and deal) distribution is applied to the subject")
        self.i_stat.currentIndexChanged.connect(self._implied_settings_edited)
        ib.addWidget(self.i_stat)
        ib.addStretch()
        il.addLayout(ib)
        self.i_table = grid.table(editable=True)
        self.i_table.verticalHeader().hide()
        self.i_table.itemChanged.connect(self._implied_item_edited)
        il.addWidget(self.i_table, 1)
        self.i_blend = QLabel("")
        self.i_blend.setWordWrap(True)
        self.i_blend.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.i_blend.setStyleSheet(f"color: {theme.TEXT};")
        il.addWidget(self.i_blend)
        il.addWidget(grid.note("$mm. Ticked rows make the blend and the Summary tab's comps value. Blue = your "
                               "normalized figures. Hover for every basis and the bridge."))
        self._loading_imp = False
        p_i = self.add_panel("implied", "IMPLIED VALUE", ic, below=p_g)

        # history
        hc, hl = card()
        hb = QHBoxLayout()
        self.h_metric = QComboBox()
        for label, key, _k in C.HISTORY_METRICS:
            self.h_metric.addItem(label, key)
        self.h_metric.currentIndexChanged.connect(self.render_history)
        hb.addWidget(self.h_metric)
        hb.addStretch()
        hl.addLayout(hb)
        self.h_table = grid.table(stick_right=True)
        hl.addWidget(self.h_table, 1)
        hl.addWidget(grid.note("By fiscal year (multiples at each year-end price), then LTM at today's price (each "
                               "company's LTM end differs: hover a cell). The CV column is each company's own "
                               "variation over the fiscal years shown (LTM left out): how stable its valuation or "
                               "metric has been."))
        p_h = self.add_panel("history", "HISTORY", hc, below=p_g)

        # transactions
        tc, tl = card()
        self.t_table = grid.table(editable=True)
        self.t_table.itemChanged.connect(self._txn_edited)
        tl.addWidget(self.t_table, 1)
        tb = QHBoxLayout()
        a = QPushButton("Add deal")
        a.clicked.connect(self._add_txn)
        d = QPushButton("Delete selected")
        d.clicked.connect(self._del_txn)
        tb.addWidget(a)
        tb.addWidget(d)
        tb.addStretch()
        tl.addLayout(tb)
        tl.addWidget(grid.note("You fill this in (override by design): EV and the target's LTM figures at "
                               "announcement, in $mm. Multiples, stats and implied values are calculated. "
                               "Saved with this company."))
        p_t = self.add_panel("transactions", "COMPARABLE TRANSACTIONS", tc, below=p_g)

        # trends vs peers
        rc, rl = card()
        rb = QHBoxLayout()
        self.r_metric = QComboBox()
        for label, key, _k in C.HISTORY_METRICS:
            self.r_metric.addItem(label, key)
        self.r_metric.currentIndexChanged.connect(self.render_trends)
        rb.addWidget(self.r_metric)
        rb.addStretch()
        rl.addLayout(rb)
        self.r_summary = QLabel("")
        self.r_summary.setWordWrap(True)
        self.r_summary.setStyleSheet(f"color: {theme.TEXT};")
        rl.addWidget(self.r_summary)
        self.r_chart = TrendChart()
        rl.addWidget(self.r_chart, 1)
        self.r_table = grid.table(stick_right=True)
        rl.addWidget(self.r_table, 1)
        rl.addWidget(grid.note("Years where the subject and 2+ peers reported, then LTM (each company's latest "
                               "twelve months, multiples at today's price). Gap = subject minus median (points for "
                               "%). Rank 1 = highest. Description only; what it means is your call."))
        rl.addWidget(grid.note("Reminder: read what each peer's management says about market share, margins and "
                               "pricing, and compare it with these numbers and with each other.", theme.AMBER))
        p_r = self.add_panel("trends", "TRENDS VS PEERS", rc, below=p_g)
        # Implied value gets the full width (its settings and bridge columns need it); History, Trends and
        # Transactions sit behind it as tabs (drag one out to see it side by side).
        for d in (p_h, p_r, p_t):
            self.tabifyDockWidget(p_i, d)
        p_i.raise_()
        self.resizeDocks([p_peers, p_g], [250, 1300], Qt.Horizontal)
        self.resizeDocks([p_g, p_i], [330, 520], Qt.Vertical)
        self._p_peers, self._p_g, self._p_i = p_peers, p_g, p_i
        from .panels import layout_settings
        self._size_on_show = not layout_settings().value(self.page_key)
        self.finish_layout()

    def showEvent(self, e):
        super().showEvent(e)
        if self._size_on_show:
            # Docks split by proportion of the size at build time; set the peer list's width once at the real size.
            self._size_on_show = False
            self._default_sizes()

    def _default_sizes(self):
        self.resizeDocks([self._p_peers, self._p_g], [250, max(self.width() - 250, 600)], Qt.Horizontal)
        g = max(int(self.height() * 0.38), 220)
        self.resizeDocks([self._p_g, self._p_i], [g, max(self.height() - g, 300)], Qt.Vertical)

    def reset_layout(self):
        super().reset_layout()
        self._default_sizes()

    # ----- data in -----
    def set_companies(self, others: list[tuple[str, str]]):
        """[(cik, ticker)] of other companies that have a saved peer list."""
        self.copy_box.clear()
        for cik, t in others:
            self.copy_box.addItem(t, cik)

    def set_subject(self, ticker: str, statements, body: dict | None):
        self.set = C.CompsSet.from_body(body)
        self.subject = [ticker, statements, None, None]
        self._loading_imp = True
        self.i_basis.setCurrentIndex(max(self.i_basis.findData(self.set.basis), 0))
        self.i_stat.setCurrentIndex(max(self.i_stat.findData(self.set.stat), 0))
        self.ifrs_box.setChecked(self.set.exclude_ifrs)
        other = "US GAAP" if C.is_ifrs(statements) else "IFRS"
        self.ifrs_box.setText(f"Leave {other} peers out of peer stats")
        self._loading_imp = False
        self._refresh_list()
        self._render_txns()
        self._load([t for t in self.set.peers if t not in self.cache])
        self.render()

    def set_subject_market(self, price, beta):
        if self.subject:
            self.subject[2], self.subject[3] = price, beta
            self.render()

    def set_peers(self, peers: list[str]):
        self.set.peers = []
        self._add_list(peers)

    # ----- peers -----
    def _add_list(self, tickers):
        new = []
        for t in tickers:
            t = t.strip().upper()
            if t and t not in self.set.peers and (not self.subject or t != self.subject[0]):
                self.set.peers.append(t)
                new.append(t)
        self._refresh_list()
        self._save()
        self._load([t for t in new if t not in self.cache])
        self.render()

    def _add_peers(self):
        text = self.peer_in.text().replace(",", " ")
        self.peer_in.clear()
        self._add_list(text.split())

    def _remove_peer(self):
        for it in self.peer_list.selectedItems():
            t = it.data(Qt.UserRole)
            if t in self.set.peers:
                self.set.peers.remove(t)
        self._refresh_list()
        self._save()
        self.render()

    def _refresh_list(self):
        self.peer_list.clear()
        for t in self.set.peers:
            p = self.cache.get(t)
            text = t if p is None else (f"{t}  ·  {p.name[:22]}" if not p.error else f"{t}  ·  failed")
            self.peer_list.addItem(text)
            it = self.peer_list.item(self.peer_list.count() - 1)
            it.setData(Qt.UserRole, t)
            if p is not None and p.error:
                it.setForeground(theme_brush(theme.RED))
                it.setToolTip(p.error)
            elif p is not None and C.basis_tip(p.statements):
                it.setBackground(theme_brush(IFRS_BG))
                it.setForeground(theme_brush(IFRS_FG))
                it.setToolTip(C.basis_tip(p.statements))
            elif p is None:
                it.setForeground(theme_brush(theme.MUTED))
                it.setToolTip("Loading…")

    def _load(self, tickers, force: bool = False):
        if not tickers or self.load_peer is None:
            return
        if force:
            for t in tickers:
                self.cache.pop(t, None)
            self._refresh_list()
        self.status.setText(f"Loading {len(tickers)} peer(s) from SEC and Yahoo…")
        th = QThread(self)
        w = PeerLoader(tickers, self.load_peer)
        w.moveToThread(th)
        th.started.connect(w.run)
        w.loaded.connect(self._peer_loaded)
        w.finished.connect(th.quit)
        w.finished.connect(lambda: self.status.setText(""))
        th.finished.connect(lambda: self._threads.remove((th, w)) if (th, w) in self._threads else None)
        self._threads.append((th, w))
        th.start()

    def _peer_loaded(self, peer):
        self.cache[peer.ticker] = peer
        # Lookups can normalize a ticker (BRK.B -> BRK-B); keep the list in step.
        self._refresh_list()
        self.render()

    def wait(self):
        for th, _w in list(self._threads):
            th.quit()
            th.wait(5000)

    # ----- rows -----
    def _rows(self):
        """[(ticker, 'subject' | 'peer', peer_row dict)]; each row also carries '_st' (its statements) and
        '_out' (True when left out of the peer stats: accounting differs from the subject's)."""
        from .. import market
        out = []
        subj_st = self.subject[1] if self.subject else None
        if self.subject and self.subject[1] is not None:
            t, st, price, beta = self.subject
            r = C.peer_row(st, price, beta)
            r["_st"], r["_out"] = st, False
            out.append((t, "subject", r))
        for t in self.set.peers:
            p = self.cache.get(t)
            if p is None or p.statements is None:
                continue
            price = p.market.price if p.market else None
            r = C.peer_row(p.statements, price, market.five_year_beta(p.market))
            r["_st"], r["_out"] = p.statements, C.left_out(p.statements, subj_st, self.set.exclude_ifrs)
            out.append((t, "peer", r))
        return out

    def _stat_peers(self, rows=None) -> list[dict]:
        """Peer rows that count in the statistics (left-out IFRS peers dropped)."""
        rows = self._rows() if rows is None else rows
        return [r for _t, kind, r in rows if kind == "peer" and not r.get("_out")]

    def _ifrs_toggled(self, on):
        if self._loading_imp:
            return
        self.set.exclude_ifrs = bool(on)
        self._save()
        self.render()

    def render(self):
        rows = self._rows()
        peers = self._stat_peers(rows)
        metrics = C.PEER_METRICS
        flagged = [t for t, kind, r in rows if C.basis_tip(r.get("_st"))]
        n_out = sum(1 for _t, kind, r in rows if r.get("_out"))
        self.ifrs_note.setText(f"{n_out} left out of the stats" if n_out else
                               (f"{len(flagged)} flagged, included in the stats" if flagged else ""))
        labels = [t + ("  (subject)" if kind == "subject" else "") + (f"  ({r.get('accounting')})"
                                                                     if C.basis_tip(r.get("_st")) else "")
                  for t, kind, r in rows] + [s[0] for s in STAT_ROWS]
        grid.reset(self.g_table, labels, [m[0] for m in metrics])
        stats = {m[1]: C.stats([r.get(m[1]) for r in peers]) for m in metrics}
        for i, (_t, kind, r) in enumerate(rows):
            tip = C.basis_tip(r.get("_st"))
            for j, (_l, key, k, _mult) in enumerate(metrics):
                it = grid.item(grid.fmt(r.get(key), k), self.mono,
                               color=theme.ACCENT if kind == "subject" else (theme.MUTED if r.get("_out") else None),
                               tip=tip)
                if tip:
                    it.setBackground(theme_brush(IFRS_BG))
                self.g_table.setItem(i, j, it)
            head = self.g_table.verticalHeaderItem(i)
            if kind == "subject":
                head.setForeground(theme_brush(theme.ACCENT))
            else:
                head.setToolTip(f"LTM period: {r.get('period')}")
            if tip:
                head.setForeground(theme_brush(IFRS_FG))
                status = ("Left out of the peer stats and implied values (setting above)." if r.get("_out")
                          else ("Included in the peer stats." if kind == "peer" else "Subject."))
                head.setToolTip(f"LTM period: {r.get('period')}\n{status}\n\n{tip}" +
                                (f"\n{r['note']}" if r.get("note") else ""))
        base = len(rows)
        for si, (_label, skey) in enumerate(STAT_ROWS):
            self.g_table.verticalHeaderItem(base + si).setForeground(theme_brush(theme.AMBER))
            for j, (_l, key, k, _mult) in enumerate(metrics):
                v = stats[key][skey]
                if skey == "cv" and k == "$":
                    self.g_table.setItem(base + si, j, grid.item(""))
                elif skey == "cv":
                    word = C.cv_word(v)
                    self.g_table.setItem(base + si, j, grid.item(grid.fmt(v, "n"), self.mono, color=CV_COLOR.get(word),
                                                                 tip=f"{word} spread across {stats[key]['n']} peers" if word else ""))
                else:
                    self.g_table.setItem(base + si, j, grid.item(grid.fmt(v, k), self.mono, color=theme.MUTED))
        theme.fit_columns(self.g_table)
        self._render_implied(stats)
        self.render_history()
        self.render_trends()

    def _implied_rows(self, stats=None):
        """(peer rows, deal rows) from C.implied with this company's settings; each row has a 'label'."""
        if not (self.subject and self.subject[1] is not None):
            return [], []
        if stats is None:
            stats = C.peer_stats(self._stat_peers(), C.IMPLIED)
        names = {m[1]: m[0] for m in C.PEER_METRICS}
        st, price, sset = self.subject[1], self.subject[2], self.set
        norm = {C.IMPLIED[k][0]: v for k, v in sset.normalized_raw().items()}
        figs = C.basis_figures(st, self._subject_md(), norm)
        kw = dict(basis=sset.basis, overrides=sset.overrides, figures=figs)
        pk = [k for k in C.IMPLIED if k in stats]
        prow = C.implied(st, {k: stats[k][sset.stat] for k in pk}, price, **kw)
        for r in prow:
            r.update(label=names[r["key"]], cv=stats[r["key"]]["cv"], n=stats[r["key"]]["n"], group="peer",
                     figures={b: figs.get(b, {}).get(C.IMPLIED[r["key"]][0]) for b, _ in C.BASES})
        tstats = self._txn_stats()
        drow = C.implied(st, {k: tstats[k][sset.stat] for _l, k, _b in C.TXN_MULTIPLES}, price, **kw) \
            if self.set.transactions else []
        for r in drow:
            r.update(label=names[r["key"]], cv=tstats[r["key"]]["cv"], n=tstats[r["key"]]["n"], group="deal",
                     figures={b: figs.get(b, {}).get(C.IMPLIED[r["key"]][0]) for b, _ in C.BASES})
        return prow, drow

    def implied_summary(self) -> list[dict]:
        """What the Summary tab's comps value uses: the ticked peer rows, on this tab's settings."""
        try:
            prow, _d = self._implied_rows()
        except Exception:  # noqa: BLE001
            return []
        stat = dict(C.PEER_STATS)[self.set.stat].lower()
        return [dict(r, label=f"{r['label']} ({stat} x {C.BASIS_SHORT.get(r['basis'], r['basis'])})")
                for r in prow if r["key"] not in self.set.excluded]

    def _render_implied(self, stats):
        self._loading_imp = True
        try:
            prow, drow = self._implied_rows(stats)
            self._fill_implied(prow, drow)
        finally:
            self._loading_imp = False

    def _fill_implied(self, prow, drow):
        sset, t = self.set, self.i_table
        stat_name = dict(C.PEER_STATS)[sset.stat]
        rows = [("", r) for r in prow] + [("Deals: ", r) for r in drow]
        cols = ["Multiple", "Basis", "Applied to", "Yours", stat_name, "CV", "EV", "Equity", "Per share", "vs price"]
        grid.reset(t, ["" for _ in rows], cols)
        tips = {"Multiple": "Peer multiples, then deal multiples. Tick = included in the blend below.",
                "Basis": "What the multiple is applied to for this row. 'Default' follows the setting above.",
                "Applied to": "The subject's figure the multiple is applied to, $mm (hover a cell for every basis)",
                "Yours": "Your normalized figure for this metric, $mm. Used when the basis is Normalized.",
                stat_name: f"The {stat_name.lower()} of the peer (or deal) multiples",
                "CV": "Coefficient of variation of the peer (or deal) multiples",
                "EV": "Multiple x figure, for EV multiples, $mm",
                "Equity": "EV minus net debt (EV multiples), or multiple x figure (equity multiples), $mm",
                "Per share": "Equity value / diluted shares (latest)"}
        for j, c in enumerate(cols):
            if c in tips:
                t.horizontalHeaderItem(j).setToolTip(tips[c])
        default_short = C.BASIS_SHORT[sset.basis]
        for i, (prefix, r) in enumerate(rows):
            peer = r["group"] == "peer"
            ex_key = r["key"] if peer else "deal:" + r["key"]
            name = QTableWidgetItem(prefix + r["label"])
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            name.setCheckState(Qt.Unchecked if ex_key in sset.excluded else Qt.Checked)
            name.setData(Qt.UserRole, ex_key)
            name.setToolTip(f"{r['n']} {'peers' if peer else 'deals'} with this multiple. Untick to leave it out "
                            "of the blend" + (" and the Summary tab." if peer else "."))
            t.setItem(i, 0, name)
            # basis
            if peer:
                cb = QComboBox()
                cb.addItem(f"{default_short} (default)", "")
                for k, _label in C.BASES:
                    cb.addItem(C.BASIS_SHORT[k], k)
                cb.setCurrentIndex(max(cb.findData(sset.overrides.get(r["key"], "")), 0))
                cb.setToolTip(t.horizontalHeaderItem(1).toolTip())
                cb.currentIndexChanged.connect(lambda _i, k=r["key"], c=cb: self._override_edited(k, c.currentData()))
                t.setCellWidget(i, 1, cb)
                t.setItem(i, 1, ro(grid.item("")))
            else:
                t.setItem(i, 1, ro(grid.item(C.BASIS_SHORT[r["basis"]], color=theme.MUTED,
                                             tip="Follows the peer row's basis for this multiple")))
            fig_tip = "\n".join(f"{C.BASIS_NAMES[b]}: {grid.fmt(v, '$') or 'n/a'}" for b, v in r["figures"].items())
            if r["metric"] is None:
                t.setItem(i, 2, ro(grid.item("n/a", self.mono, color=theme.FAINT, tip=r["note"] + "\n\n" + fig_tip)))
            else:
                t.setItem(i, 2, ro(grid.item(grid.fmt(r["metric"], "$"), self.mono,
                                             tip=(r["note"] + "\n\n" if r["note"] else "") + fig_tip)))
            yours = sset.normalized.get(r["key"])
            y = grid.item("" if yours is None else f"{yours:,.1f}", self.mono, color=theme.BLUE,
                          tip=tips["Yours"])
            if not peer:
                y = ro(grid.item("" if yours is None else f"{yours:,.1f}", self.mono, color=theme.MUTED,
                                 tip="Typed on the peer row"))
            t.setItem(i, 3, y)
            word = C.cv_word(r["cv"])
            ps, up = r["per_share"], r["upside"]
            bridge = ""
            if ps is not None:
                bridge = (f"{grid.fmt(r['multiple'], 'x')} x {grid.fmt(r['metric'], '$')} = "
                          + (f"EV {grid.fmt(r['ev'], '$')} - net debt {grid.fmt(r['net_debt'], '$')} = " if r["is_ev"]
                             else "") + f"equity {grid.fmt(r['equity'], '$')} ($mm) / "
                          f"{r['shares'] / 1e6:,.1f}mm diluted shares = ${ps:,.2f}")
            vals = [(grid.fmt(r["multiple"], "x"), None, ""), (grid.fmt(r["cv"], "n"), CV_COLOR.get(word), ""),
                    (grid.fmt(r["ev"], "$"), None, bridge), (grid.fmt(r["equity"], "$"), None, bridge),
                    (f"${ps:,.2f}" if ps is not None else "", theme.TEXT, bridge or r["note"]),
                    (grid.fmt(up, "%"), None if up is None else (theme.ACCENT if up > 0 else theme.RED), "")]
            for j, (text, color, tip) in enumerate(vals):
                t.setItem(i, 4 + j, ro(grid.item(text, self.mono, color=color, tip=tip)))
        theme.fit_columns(t)
        combos = [t.cellWidget(i, 1) for i in range(t.rowCount()) if t.cellWidget(i, 1) is not None]
        if combos:
            fm = combos[0].fontMetrics()
            need = max(fm.horizontalAdvance(combos[0].itemText(k)) for k in range(combos[0].count())) + 46
            t.setColumnWidth(1, max(t.columnWidth(1), need))
        price = self.subject[2] if self.subject else None

        def line(name, rs, prefix):
            b = C.blended(rs, {k[len(prefix):] for k in sset.excluded if k.startswith(prefix)} if prefix
                          else {k for k in sset.excluded if ":" not in k})
            if not b["n"]:
                return f"{name}: nothing ticked with a value."
            vs = (lambda v: f" ({v / price - 1:+.0%} vs price)") if price else (lambda v: "")
            return (f"<b>{name}</b> ({b['n']} ticked): median <b>${b['median']:,.2f}</b>{vs(b['median'])}, "
                    f"average ${b['mean']:,.2f}{vs(b['mean'])}")
        parts = [line("Peer blend", prow, "")] if prow else []
        if drow:
            parts.append(line("Deal blend", drow, "deal:"))
        if prow:
            r0 = prow[0]
            parts[0] += (f"<span style='color:{theme.FAINT}'>  ·  {stat_name.lower()} x {C.BASIS_SHORT[sset.basis]}"
                         + (" (some rows overridden)" if sset.overrides else "")
                         + f"  ·  net debt {grid.fmt(r0['net_debt'], '$')}, "
                         + (f"{r0['shares'] / 1e6:,.1f}mm diluted shares" if r0["shares"] else "no share count")
                         + "</span>")
        self.i_blend.setText("<br>".join(parts))

    def _implied_settings_edited(self, *_):
        if self._loading_imp:
            return
        self.set.basis = self.i_basis.currentData() or "ltm"
        self.set.stat = self.i_stat.currentData() or "median"
        self._save()
        self.render()

    def _override_edited(self, key, basis):
        if self._loading_imp:
            return
        if basis:
            self.set.overrides[key] = basis
        else:
            self.set.overrides.pop(key, None)
        self._save()
        self.render()

    def _implied_item_edited(self, it):
        if self._loading_imp:
            return
        if it.column() == 0:
            k = it.data(Qt.UserRole)
            ex = it.checkState() != Qt.Checked
            if ex and k not in self.set.excluded:
                self.set.excluded.append(k)
            elif not ex and k in self.set.excluded:
                self.set.excluded.remove(k)
        elif it.column() == 3:
            key = (self.i_table.item(it.row(), 0).data(Qt.UserRole) or "")
            if key.startswith("deal:"):
                return
            v = C._num(it.text())
            if v is None:
                self.set.normalized.pop(key, None)
            else:
                self.set.normalized[key] = v
        else:
            return
        self._save()
        # rebuild after Qt finishes the edit / check toggle
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self.render)

    def render_history(self, *_):
        key = self.h_metric.currentData()
        kind = next(k for _l, kk, k in C.HISTORY_METRICS if kk == key)
        subj, peers = self._trend_inputs()
        series = ([(self.subject[0] + "  (subject)", subj)] if self.subject and self.subject[1] is not None else []) \
            + list(peers.items())
        sts = {t: self.cache[t].statements for t in peers if t in self.cache}
        if self.subject and self.subject[1] is not None:
            sts[self.subject[0] + "  (subject)"] = self.subject[1]
        years = sorted({C.fiscal_year(lab) for _n, h in series for lab in h if lab != C.LTM})[-10:]
        grid.reset(self.h_table, [n for n, _ in series], years + [C.LTM, "CV"])
        self.h_table.horizontalHeaderItem(len(years)).setToolTip(
            "Each company's latest twelve months (ends differ: hover a cell), multiples at today's price")
        self.h_table.horizontalHeaderItem(len(years) + 1).setToolTip("Over the fiscal years shown; LTM left out")
        for i, (n, h) in enumerate(series):
            by_year = {C.fiscal_year(lab): v for lab, v in h.items() if lab != C.LTM}
            vals = []
            for j, y in enumerate(years):
                v = by_year.get(y, {}).get(key)
                if v is not None:
                    vals.append(v)
                self.h_table.setItem(i, j, grid.item(grid.fmt(v, kind), self.mono))
            lt = h.get(C.LTM) or {}
            self.h_table.setItem(i, len(years), grid.item(grid.fmt(lt.get(key), kind), self.mono, color=theme.TEXT,
                                                          tip=ltm_tip(lt)))
            cv = statistics.stdev(vals) / abs(statistics.fmean(vals)) if len(vals) > 2 and statistics.fmean(vals) else None
            self.h_table.setItem(i, len(years) + 1, grid.item(grid.fmt(cv, "n"), self.mono,
                                                              color=CV_COLOR.get(C.cv_word(cv))))
            if "(subject)" in n:
                self.h_table.verticalHeaderItem(i).setForeground(theme_brush(theme.ACCENT))
            tip = C.basis_tip(sts.get(n))
            if tip:
                self.h_table.verticalHeaderItem(i).setForeground(theme_brush(IFRS_FG))
                self.h_table.verticalHeaderItem(i).setToolTip(tip)
                for j in range(len(years) + 2):
                    it = self.h_table.item(i, j)
                    if it is not None:
                        it.setBackground(theme_brush(IFRS_BG))
                        if not it.toolTip():
                            it.setToolTip(tip)
        theme.fit_columns(self.h_table)

    def _trend_inputs(self, stats_only: bool = False):
        """History dicts (fiscal years + LTM at the current price) for the subject and each loaded peer.
        stats_only: drop the peers left out of the peer stats (the trend median uses this)."""
        subj = C.history(self.subject[1], self._subject_md(), ltm=True, price=self.subject[2]) \
            if self.subject and self.subject[1] is not None else {}
        peers = {}
        subj_st = self.subject[1] if self.subject else None
        for t in self.set.peers:
            p = self.cache.get(t)
            if stats_only and p is not None and C.left_out(p.statements, subj_st, self.set.exclude_ifrs):
                continue
            if p is not None and p.statements is not None:
                peers[t] = C.history(p.statements, p.market, ltm=True,
                                     price=p.market.price if p.market else None)
        return subj, peers

    def render_trends(self, *_):
        key = self.r_metric.currentData()
        label, kind = next((l, k) for l, kk, k in C.HISTORY_METRICS if kk == key)
        subj, peers = self._trend_inputs(stats_only=True)
        tr = C.trends(subj, peers, key, years=11) if peers else {"rows": [], "summary": {"years": 0}}
        rows = tr["rows"]
        n_out = sum(1 for t in self.set.peers if t in self.cache and C.left_out(
            self.cache[t].statements, self.subject[1] if self.subject else None, self.set.exclude_ifrs))
        self.r_summary.setText(trend_sentence(label, kind, tr["summary"], len(peers))
                               + (f" {n_out} peer{'s' if n_out != 1 else ''} with different accounting (IFRS vs "
                                  "US GAAP) left out of the median." if n_out else ""))
        name = self.subject[0] if self.subject else "Subject"
        self.r_chart.set_data(rows, kind, name)
        cols = [r["year"] for r in rows]
        lines = [(name, "subject"), ("Peer median", "median"), ("Gap vs median", "gap"), ("Rank", "rank"),
                 ("Peer 25th pct", "p25"), ("Peer 75th pct", "p75")]
        grid.reset(self.r_table, [l for l, _ in lines], cols)
        if C.LTM in cols:
            self.r_table.horizontalHeaderItem(cols.index(C.LTM)).setToolTip(
                "Each company's latest twelve months (their LTM ends differ), multiples at today's price")
        better = (lambda g: g < 0) if key in C.LOWER_IS_BETTER else (lambda g: g > 0)
        for j, r in enumerate(rows):
            for i, (_l, f) in enumerate(lines):
                v = r[f]
                color = None
                if f == "gap":
                    text = "" if v is None else (f"{v * 100:+,.1f} pts" if kind == "%" else f"{v:+,.2f}x" if kind == "x"
                                                 else f"{v:+,.2f}")
                    if v:
                        color = theme.ACCENT if better(v) else theme.RED
                elif f == "rank":
                    text = f"{v} of {r['of']}" if v is not None else ""
                else:
                    text = grid.fmt(v, kind)
                self.r_table.setItem(i, j, grid.item(text, self.mono, color=color))
        if lines:
            self.r_table.verticalHeaderItem(0).setForeground(theme_brush(theme.ACCENT))
        theme.fit_columns(self.r_table)

    def _subject_md(self):
        return getattr(self, "subject_md", None)

    # ----- transactions -----
    def _render_txns(self):
        self._loading_txn = True
        fields = C.TXN_FIELDS
        cols = [f[1] for f in fields] + [m[0] for m in C.TXN_MULTIPLES]
        txns = self.set.transactions
        stats = self._txn_stats()
        labels = [str(i + 1) for i in range(len(txns))] + ["Median", "Mean", "Coeff. of variation"]
        grid.reset(self.t_table, labels, cols)
        for i, t in enumerate(txns):
            for j, (k, _l) in enumerate(fields):
                it = QTableWidgetItem(str(t.get(k, "") or ""))
                it.setForeground(theme_brush(theme.BLUE))
                if k in ("ev", "revenue", "ebitda", "ebit"):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    it.setFont(self.mono)
                self.t_table.setItem(i, j, it)
            m = C.txn_multiples(t)
            for j, (_l, key, _b) in enumerate(C.TXN_MULTIPLES):
                self.t_table.setItem(i, len(fields) + j, ro(grid.item(grid.fmt(m[key], "x"), self.mono)))
        n = len(txns)
        for si, skey in enumerate(("median", "mean", "cv")):
            for j in range(len(cols)):
                self.t_table.setItem(n + si, j, ro(grid.item("")))
            self.t_table.verticalHeaderItem(n + si).setForeground(theme_brush(theme.AMBER))
            for j, (_l, key, _b) in enumerate(C.TXN_MULTIPLES):
                v = stats[key][skey]
                color = CV_COLOR.get(C.cv_word(v)) if skey == "cv" else theme.MUTED
                self.t_table.setItem(n + si, len(fields) + j, ro(grid.item(grid.fmt(v, "n" if skey == "cv" else "x"),
                                                                           self.mono, color=color)))
        theme.fit_columns(self.t_table)
        self._loading_txn = False

    def _txn_stats(self):
        ms = [C.txn_multiples(t) for t in self.set.transactions]
        return {key: C.stats([m[key] for m in ms]) for _l, key, _b in C.TXN_MULTIPLES}

    def _txn_edited(self, it):
        if self._loading_txn or it.row() >= len(self.set.transactions) or it.column() >= len(C.TXN_FIELDS):
            return
        self.set.transactions[it.row()][C.TXN_FIELDS[it.column()][0]] = it.text().strip()
        self._save()
        self._render_txns()
        self.render()

    def _add_txn(self):
        self.set.transactions.append({k: "" for k, _l in C.TXN_FIELDS})
        self._save()
        self._render_txns()

    def _del_txn(self):
        rows = sorted({i.row() for i in self.t_table.selectedItems() if i.row() < len(self.set.transactions)},
                      reverse=True)
        for r in rows:
            del self.set.transactions[r]
        if rows:
            self._save()
            self._render_txns()
            self.render()

    def _save(self):
        self.changed.emit(self.set.body())

    def body(self) -> dict:
        return self.set.body()


def ltm_tip(lt: dict) -> str:
    if not lt:
        return "No LTM figures"
    per, end = lt.get("_period", ""), lt.get("_end", "")
    if per.startswith("FY"):
        return f"LTM = {per} (no quarter filed since; ends {end}), multiples at today's price"
    return f"{per} (ends {end}), multiples at today's price"


def ro(it):
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


def theme_brush(c):
    from PySide6.QtGui import QBrush, QColor
    return QBrush(QColor(c))


def _gap_text(v, kind):
    if kind == "%":
        return f"{v * 100:+,.1f} pts"
    if kind == "x":
        return f"{v:+,.2f}x"
    return f"{v:+,.2f}"


def trend_sentence(label: str, kind: str, s: dict, n_peers: int) -> str:
    """Plain description of the trend summary. No verdict."""
    if not n_peers:
        return "Add peers and load them to see trends."
    if not s.get("years"):
        return f"{label}: no overlapping years between the subject and its peers."
    f, l = s["first"], s["last"]
    side = "below" if s["lower_is_better"] else "above"
    out = (f"{label}: {_gap_text(f['gap'], kind)} vs peer median in {f['year']}, "
           f"{_gap_text(l['gap'], kind)} in {l['year']}")
    if s["years"] > 1:
        out += f" ({s['direction']})"
    unit = "periods (fiscal years + LTM)" if l["year"] == C.LTM else "years"
    out += f". Better than median ({side} it) in {s['better_years']} of {s['years']} {unit}"
    if s.get("peer_change") is not None:
        out += f"; peer median moved {_gap_text(s['peer_change'], kind)} over the period"
    out += f". {n_peers} peer{'s' if n_peers != 1 else ''}."
    if s["lower_is_better"]:
        out += " Lower is better for this metric."
    return out


class TrendChart(QWidget):
    """Subject line over the peer median, interquartile band and full range."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(110)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.rows, self.kind, self.name = [], "%", ""

    def set_data(self, rows, kind, name):
        self.rows, self.kind, self.name = rows, kind, name
        self.update()

    def _fmt(self, v):
        t = f"{v * 100:.0f}%" if self.kind == "%" else f"{v:.1f}x" if self.kind == "x" else f"{v:.1f}"
        return t[1:] if t in ("-0%", "-0.0x", "-0.0") else t

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect().adjusted(44, 20, -52, -20))
        rows = self.rows
        vals = [v for x in rows for v in (x["subject"], x["low"], x["high"]) if v is not None]
        if len(rows) < 2 or not vals:
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "Not enough overlapping years yet")
            return
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.06 or abs(hi) * 0.1 or 1.0
        lo, hi = lo - pad, hi + pad
        n = len(rows)
        x_of = lambda i: r.left() + i / (n - 1) * r.width()
        y_of = lambda v: r.bottom() - (v - lo) / (hi - lo) * r.height()
        p.setFont(theme.mono_font(8))
        # grid + axis labels
        for k in range(5):
            v = lo + (hi - lo) * k / 4
            y = y_of(v)
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DotLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(theme.FAINT))
            p.drawText(QRectF(0, y - 7, r.left() - 6, 14), Qt.AlignRight | Qt.AlignVCenter, self._fmt(v))
        if lo < 0 < hi:
            p.setPen(QPen(QColor(theme.MUTED), 1))
            p.drawLine(QPointF(r.left(), y_of(0)), QPointF(r.right(), y_of(0)))

        def band(lo_k, hi_k, alpha):
            pts = [(i, x[lo_k], x[hi_k]) for i, x in enumerate(rows) if x[lo_k] is not None and x[hi_k] is not None]
            if len(pts) < 2:
                return
            path = QPainterPath(QPointF(x_of(pts[0][0]), y_of(pts[0][2])))
            for i, _a, b in pts[1:]:
                path.lineTo(QPointF(x_of(i), y_of(b)))
            for i, a, _b in reversed(pts):
                path.lineTo(QPointF(x_of(i), y_of(a)))
            path.closeSubpath()
            c = QColor(theme.MUTED)
            c.setAlpha(alpha)
            p.fillPath(path, c)

        def line(k, pen):
            path, started = QPainterPath(), False
            for i, x in enumerate(rows):
                if x[k] is None:
                    started = False
                    continue
                pt = QPointF(x_of(i), y_of(x[k]))
                path.lineTo(pt) if started else path.moveTo(pt)
                started = True
            p.setPen(pen)
            p.drawPath(path)

        band("low", "high", 35)
        band("p25", "p75", 80)
        line("median", QPen(QColor(theme.TEXT), 1.3, Qt.DashLine))
        line("subject", QPen(QColor(theme.ACCENT), 2.2))
        # end labels (median label pushed clear of the subject's when they'd overlap)
        used = None
        for k, color in (("subject", theme.ACCENT), ("median", theme.TEXT)):
            last = next(((i, x[k]) for i, x in reversed(list(enumerate(rows))) if x[k] is not None), None)
            if last:
                y = y_of(last[1]) + 4
                if used is not None and abs(y - used) < 12:
                    y = used + (12 if y >= used else -12)
                used = y if used is None else used
                p.setPen(QColor(color))
                p.drawText(QPointF(r.right() + 5, y), self._fmt(last[1]))
        # years
        p.setPen(QColor(theme.FAINT))
        step = max(1, n // 10)
        for i in range(0, n, step):
            t = str(rows[i]["year"])
            w = p.fontMetrics().horizontalAdvance(t)
            p.drawText(QPointF(x_of(i) - w / 2, r.bottom() + 15), t)
        # legend
        lx = r.left()
        for text, color in ((f"— {self.name}", theme.ACCENT), ("- - peer median", theme.TEXT),
                            ("▮ middle half", theme.MUTED), ("▯ full range", theme.FAINT)):
            p.setPen(QColor(color))
            p.drawText(QPointF(lx, 13), text)
            lx += p.fontMetrics().horizontalAdvance(text) + 16
