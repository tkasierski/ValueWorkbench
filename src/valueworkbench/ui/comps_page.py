"""COMPS tab: guideline public companies (a peer list per company) and comparable transactions.

Peers load in the background from SEC + Yahoo and are cached for the session. Transactions
are typed in by you; the app only does the arithmetic.
"""
from __future__ import annotations

import statistics

from PySide6.QtCore import QObject, QPointF, QRectF, QThread, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QSizePolicy, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..analysis import comps as C
from . import grid, theme
from .buffett_page import card
from .panels import PanelPage

CV_COLOR = {"tight": theme.ACCENT, "moderate": theme.AMBER, "wide": theme.RED}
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
    page_key = "comps"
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
        self.g_table = grid.table()
        gl.addWidget(self.g_table, 1)
        gl.addWidget(grid.note(
            "LTM figures from each company's filings; current prices. Stats exclude the subject. Coefficient of "
            "variation = standard deviation / mean across peers: green under 0.25 (peers agree, the multiple is a "
            "reliable yardstick), amber 0.25-0.5, red above 0.5 (the median hides a wide spread). IFRS filers "
            "(20-F/40-F) have no US GAAP data and can't be pulled."))
        p_g = self.add_panel("guideline", "GUIDELINE PUBLIC COMPANIES", gc, right_of=p_peers)

        # implied values
        ic, il = card()
        self.i_table = grid.table()
        il.addWidget(self.i_table, 1)
        il.addWidget(grid.note("Median multiple x the subject's LTM metric. EV multiples subtract net debt; "
                               "per diluted share. Upside vs the current price."))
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
        hl.addWidget(grid.note("By fiscal year (multiples at each year-end price). The CV column is each company's "
                               "own variation over the years shown: how stable its valuation or metric has been."))
        p_h = self.add_panel("history", "HISTORY", hc, right_of=p_i)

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
        p_t = self.add_panel("transactions", "COMPARABLE TRANSACTIONS", tc, right_of=p_i)
        self.tabifyDockWidget(p_t, p_h)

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
        rl.addWidget(grid.note("Years where the subject and 2+ peers reported. Gap = subject minus median "
                               "(points for %). Rank 1 = highest. Description only; what it means is your call."))
        rl.addWidget(grid.note("Reminder: read what each peer's management says about market share, margins and "
                               "pricing, and compare it with these numbers and with each other.", theme.AMBER))
        p_r = self.add_panel("trends", "TRENDS VS PEERS", rc, right_of=p_i)
        self.tabifyDockWidget(p_t, p_r)
        p_h.raise_()
        self.resizeDocks([p_peers, p_g], [260, 1300], Qt.Horizontal)
        self.resizeDocks([p_g, p_i, p_r], [380, 460, 460], Qt.Vertical)
        self.resizeDocks([p_i, p_h], [780, 520], Qt.Horizontal)
        self.finish_layout()

    # ----- data in -----
    def set_companies(self, others: list[tuple[str, str]]):
        """[(cik, ticker)] of other companies that have a saved peer list."""
        self.copy_box.clear()
        for cik, t in others:
            self.copy_box.addItem(t, cik)

    def set_subject(self, ticker: str, statements, body: dict | None):
        self.set = C.CompsSet.from_body(body)
        self.subject = [ticker, statements, None, None]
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
        from .. import market
        out = []
        if self.subject and self.subject[1] is not None:
            t, st, price, beta = self.subject
            out.append((t, "subject", C.peer_row(st, price, beta)))
        for t in self.set.peers:
            p = self.cache.get(t)
            if p is None or p.statements is None:
                continue
            price = p.market.price if p.market else None
            out.append((t, "peer", C.peer_row(p.statements, price, market.five_year_beta(p.market))))
        return out

    def render(self):
        rows = self._rows()
        peers = [r for _, kind, r in rows if kind == "peer"]
        metrics = C.PEER_METRICS
        labels = [t + ("  (subject)" if kind == "subject" else "") for t, kind, _ in rows] + [s[0] for s in STAT_ROWS]
        grid.reset(self.g_table, labels, [m[0] for m in metrics])
        stats = {m[1]: C.stats([r.get(m[1]) for r in peers]) for m in metrics}
        for i, (_t, kind, r) in enumerate(rows):
            for j, (_l, key, k, _mult) in enumerate(metrics):
                self.g_table.setItem(i, j, grid.item(grid.fmt(r.get(key), k), self.mono,
                                                     color=theme.ACCENT if kind == "subject" else None))
            if kind == "subject":
                self.g_table.verticalHeaderItem(i).setForeground(theme_brush(theme.ACCENT))
            else:
                self.g_table.verticalHeaderItem(i).setToolTip(f"LTM period: {r.get('period')}")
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

    def _render_implied(self, stats):
        names = {m[1]: m[0] for m in C.PEER_METRICS}
        rows = []
        if self.subject and self.subject[1] is not None:
            st, price = self.subject[1], self.subject[2]
            med = {k: stats[k]["median"] for k in C.IMPLIED}
            for r in C.implied(st, med, price):
                rows.append(("Peers: " + names[r["key"]], r, stats[r["key"]]["cv"]))
            tstats = self._txn_stats()
            tmed = {k: tstats[k]["median"] for _, k, _b in C.TXN_MULTIPLES}
            for r in C.implied(st, tmed, price):
                rows.append(("Deals: " + names[r["key"]], r, tstats[r["key"]]["cv"]))
        cols = ["Median multiple", "CV", "Subject LTM ($mm)", "Implied / share", "vs price"]
        grid.reset(self.i_table, [r[0] for r in rows], cols)
        for i, (_l, r, cv) in enumerate(rows):
            word = C.cv_word(cv)
            vals = [(grid.fmt(r["multiple"], "x"), None), (grid.fmt(cv, "n"), CV_COLOR.get(word)),
                    (grid.fmt(r["metric"], "$"), None), (f"${r['per_share']:,.2f}" if r["per_share"] else "", theme.TEXT),
                    (grid.fmt(r["upside"], "%"), None if r["upside"] is None else
                     (theme.ACCENT if r["upside"] > 0 else theme.RED))]
            for j, (text, color) in enumerate(vals):
                self.i_table.setItem(i, j, grid.item(text, self.mono, color=color))
        theme.fit_columns(self.i_table)

    def render_history(self, *_):
        key = self.h_metric.currentData()
        kind = next(k for _l, kk, k in C.HISTORY_METRICS if kk == key)
        series = []
        if self.subject and self.subject[1] is not None:
            series.append((self.subject[0] + "  (subject)", C.history(self.subject[1], self._subject_md())))
        for t in self.set.peers:
            p = self.cache.get(t)
            if p is not None and p.statements is not None:
                series.append((t, C.history(p.statements, p.market)))
        years = sorted({C.fiscal_year(lab) for _n, h in series for lab in h})[-10:]
        grid.reset(self.h_table, [n for n, _ in series], years + ["CV"])
        for i, (n, h) in enumerate(series):
            by_year = {C.fiscal_year(lab): v for lab, v in h.items()}
            vals = []
            for j, y in enumerate(years):
                v = by_year.get(y, {}).get(key)
                if v is not None:
                    vals.append(v)
                self.h_table.setItem(i, j, grid.item(grid.fmt(v, kind), self.mono))
            cv = statistics.stdev(vals) / abs(statistics.fmean(vals)) if len(vals) > 2 and statistics.fmean(vals) else None
            self.h_table.setItem(i, len(years), grid.item(grid.fmt(cv, "n"), self.mono,
                                                          color=CV_COLOR.get(C.cv_word(cv))))
            if "(subject)" in n:
                self.h_table.verticalHeaderItem(i).setForeground(theme_brush(theme.ACCENT))
        theme.fit_columns(self.h_table)

    def _trend_inputs(self):
        subj = C.history(self.subject[1], self._subject_md()) if self.subject and self.subject[1] is not None else {}
        peers = {}
        for t in self.set.peers:
            p = self.cache.get(t)
            if p is not None and p.statements is not None:
                peers[t] = C.history(p.statements, p.market)
        return subj, peers

    def render_trends(self, *_):
        key = self.r_metric.currentData()
        label, kind = next((l, k) for l, kk, k in C.HISTORY_METRICS if kk == key)
        subj, peers = self._trend_inputs()
        tr = C.trends(subj, peers, key) if peers else {"rows": [], "summary": {"years": 0}}
        rows = tr["rows"]
        self.r_summary.setText(trend_sentence(label, kind, tr["summary"], len(peers)))
        name = self.subject[0] if self.subject else "Subject"
        self.r_chart.set_data(rows, kind, name)
        cols = [r["year"] for r in rows]
        lines = [(name, "subject"), ("Peer median", "median"), ("Gap vs median", "gap"), ("Rank", "rank"),
                 ("Peer 25th pct", "p25"), ("Peer 75th pct", "p75")]
        grid.reset(self.r_table, [l for l, _ in lines], cols)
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
    out += f". Better than median ({side} it) in {s['better_years']} of {s['years']} years"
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
