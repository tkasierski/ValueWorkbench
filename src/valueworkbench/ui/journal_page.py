"""JOURNAL tab: thesis, kill criteria (checked against the app's numbers), inversion + pre-mortem, track record,
dated log.

Saved as three analyses: "journal" (thesis, status, kill criteria), "journal_log" (status / target changes with
the price at the time; append-only) and "inversion" (pre-mortem, checklist, snapshots). They are kept apart so an
older app on your other device, which only knows "journal", can't drop the newer fields when it re-saves.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTableWidgetItem,
)

from ..analysis import journal as J
from . import grid, theme
from .buffett_page import card
from .inversion_panel import InversionPanel
from .panels import PanelPage

TRACK_COLS = ["When", "What", "Change", "Price then", "Stock since", "SPY since", "vs SPY", "Your names"]
REVIEW_STATUSES = ("Sold", "Passed")

COLS = ["Kill if… (your words)", "Metric", "Op", "Threshold", "Now", "Status", "Note"]
STATE_COLOR = {"OK": theme.ACCENT, "TRIPPED": theme.RED, "WATCH": theme.AMBER, "NO DATA": theme.FAINT,
               "SET A THRESHOLD": theme.FAINT}


class JournalPage(PanelPage):
    page_key = "journal_v2"
    changed = Signal(dict)
    entry_added = Signal(str)
    flags_changed = Signal(int)       # number of tripped criteria
    log_changed = Signal(dict)        # "journal_log" body
    inversion_changed = Signal(dict)  # "inversion" body
    problems_changed = Signal(list)   # inversion checklist Problems not ticked as addressed

    def __init__(self):
        super().__init__()
        self.mono = theme.mono_font(10)
        self.body_: dict = {}
        self.criteria: list[dict] = []
        self.metrics: dict = {}
        self._loading = False
        self.log_body: dict = {"events": []}
        self.md = None
        self._status_prev = None
        self._peer_cache: dict[str, dict] = {}
        self._peers_pending = False
        # set by the main window: () -> {"factors", "where_to_care", "moat", "reverse_dcf", "management",
        # "wtc_lines", "peers": [tickers of your other saved names]}
        self.context = lambda: {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._save)

        tc, tl = card()
        form = QFormLayout()
        self.status = QComboBox()
        self.status.addItems(J.STATUSES)
        self.status.currentIndexChanged.connect(self._status_changed)
        form.addRow("Status", self.status)
        tl.addLayout(form)
        self.offer = QHBoxLayout()
        self.offer_lbl = grid.note("", theme.AMBER)
        self.offer_btn = QPushButton("Snapshot for review")
        self.offer_btn.clicked.connect(self._snapshot)
        self.offer.addWidget(self.offer_lbl, 1)
        self.offer.addWidget(self.offer_btn)
        self.offer_lbl.hide()
        self.offer_btn.hide()
        tl.addLayout(self.offer)
        self.thesis = QPlainTextEdit()
        self.thesis.setPlaceholderText("The thesis in 3-5 sentences: what the business is worth, why, and why the "
                                       "price is wrong.")
        self.variant = QPlainTextEdit()
        self.variant.setPlaceholderText("Variant perception: what you believe that the market doesn't, and what "
                                        "would prove you right (and when).")
        for lab, w in (("THESIS", self.thesis), ("WHERE I DIFFER FROM THE MARKET", self.variant)):
            l = QLabel(lab)
            l.setStyleSheet(f"color: {theme.MUTED}; font-weight: 600; background: transparent;")
            tl.addWidget(l)
            tl.addWidget(w, 1)
            w.textChanged.connect(self._dirty)
        self.since = grid.note("")
        tl.addWidget(self.since)
        tc.setMinimumWidth(380)
        tc.setMaximumWidth(560)
        p_t = self.add_panel("thesis", "THESIS  ·  YOURS", tc, Qt.LeftDockWidgetArea)

        kc, kl = card()
        self.table = grid.table(editable=True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._edited)
        kl.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, slot in (("Add criterion", self._add), ("Delete selected", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        kl.addLayout(row)
        self.flag = grid.note("")
        kl.addWidget(self.flag)
        kl.addWidget(grid.note(
            "Write each one as the condition that would make you sell or pass. Pick a metric to have the app check "
            "it on every load (percent thresholds typed as percent, $mm in millions); leave it Manual and set the "
            "status yourself for anything qualitative."))
        p_k = self.add_panel("kill", "KILL CRITERIA", kc, right_of=p_t)

        lc, ll = card()
        self.entry = QPlainTextEdit()
        self.entry.setPlaceholderText("New entry: what changed, what you did, what you expect next.")
        self.entry.setMaximumHeight(90)
        ll.addWidget(self.entry)
        b = QPushButton("Add entry")
        b.clicked.connect(self._add_entry)
        ll.addWidget(b, 0, Qt.AlignLeft)
        self.log = grid.table()
        self.log.verticalHeader().setVisible(False)
        self.log.setWordWrap(True)
        ll.addWidget(self.log, 1)

        ic, il = card()
        self.inv = InversionPanel()
        self.inv.changed.connect(self.inversion_changed)
        self.inv.to_kill.connect(self._warning_to_kill)
        self.inv.problems_changed.connect(self.problems_changed)
        self.inv.snap_btn.clicked.connect(self._snapshot)
        self.inv.status_now = lambda: self.status.currentText()
        self.inv.returns_for = self._returns_for
        il.addWidget(self.inv, 1)
        ic.setMinimumHeight(420)
        p_i = self.add_panel("inversion", "INVERSION  ·  PRE-MORTEM  ·  YOURS", ic, below=p_k)

        rc, rl = card()
        self.track_sum = grid.note("", theme.TEXT)
        self.track_sum.setFont(self.mono)
        rl.addWidget(self.track_sum)
        self.track = grid.table()
        self.track.verticalHeader().setVisible(False)
        self.track.setMinimumHeight(140)
        rl.addWidget(self.track, 1)
        rl.addWidget(grid.note("Every status change and every change to your price / buy target is logged with the "
                               "price at the time. Returns are total returns (dividends in) to the latest close; "
                               "'Your names' is the plain average of your other saved names that have price history "
                               "on this PC."))
        p_r = self.add_panel("track", "TRACK RECORD", rc, below=p_t)
        p_l = self.add_panel("log", "LOG", lc, below=p_r)
        self.tabifyDockWidget(p_r, p_l)
        p_r.raise_()
        self.resizeDocks([p_t, p_k], [500, 860], Qt.Horizontal)
        self.resizeDocks([p_k, p_i], [300, 520], Qt.Vertical)
        self.resizeDocks([p_t, p_r], [430, 390], Qt.Vertical)
        self.finish_layout()
        self._unelide()

    def _unelide(self):
        """Docked-panel tabs (Track record / Log) were elided to 'TRACK RECO...'; show their full titles."""
        from PySide6.QtWidgets import QTabBar
        for tb in self.findChildren(QTabBar):
            if tb.parent() is self:
                tb.setElideMode(Qt.ElideNone)
                tb.setExpanding(False)

    def showEvent(self, e):
        super().showEvent(e)
        self._unelide()

    # ----- data -----
    def set_data(self, body: dict | None, entries: list[tuple] | None):
        self._loading = True
        self.body_ = dict(body or {})
        self.status.setCurrentIndex(max(0, self.status.findText(self.body_.get("status", "Researching"))))
        self._status_prev = self.status.currentText()
        self.offer_lbl.hide()
        self.offer_btn.hide()
        self.thesis.setPlainText(self.body_.get("thesis", ""))
        self.variant.setPlainText(self.body_.get("variant", ""))
        self.criteria = [dict(J.blank(), **c) for c in self.body_.get("criteria", [])]
        self.since.setText(f"Started {self.body_['started']}." if self.body_.get("started") else "")
        self._loading = False
        self.set_entries(entries)
        self.render()

    def set_metrics(self, metrics: dict):
        self.metrics = metrics or {}
        self.render()
        self._refresh_context()

    def _refresh_context(self):
        try:
            ctx = self.context() or {}
        except Exception:  # noqa: BLE001
            ctx = {}
        self.inv.set_context(self.metrics, ctx)

    def set_inversion(self, body: dict | None):
        self.inv.set_body(body)
        self._refresh_context()

    def set_log(self, body: dict | None):
        self.log_body = {"events": [dict(e) for e in (body or {}).get("events", []) if isinstance(e, dict)]}
        self.render_track()

    def set_market(self, md):
        """Daily total-return series for the stock and SPY (market.MarketData), or None."""
        self.md = md
        self.render_track()
        self.inv._show_review()

    def record_event(self, kind: str, frm, to, price: float | None = None):
        """Append to the track record (status / price_target / buy_target) and save it."""
        if price is None:
            price = self.metrics.get("price") or (self.md.price if self.md is not None else None)
        self.log_body = J.log_event(self.log_body, kind, frm, to, price)
        self.log_changed.emit(self.log_body)
        self.render_track()

    def set_entries(self, entries):
        rows = list(reversed(entries or []))
        grid.reset(self.log, [""] * len(rows), ["When", "Entry"])
        for i, (_topic, body, when) in enumerate(rows):
            self.log.setItem(i, 0, grid.item(when[:16].replace("T", " "), self.mono, color=theme.MUTED, right=False))
            self.log.setItem(i, 1, grid.item(body, right=False))
        self.log.setColumnWidth(0, 150)
        self.log.horizontalHeader().setStretchLastSection(True)
        self.log.resizeRowsToContents()

    def body(self) -> dict:
        b = dict(self.body_)
        b.update(status=self.status.currentText(), thesis=self.thesis.toPlainText(),
                 variant=self.variant.toPlainText(), criteria=[dict(c) for c in self.criteria])
        if not b.get("started") and (b["thesis"].strip() or b["criteria"]):
            b["started"] = J.today()
        b["_result"] = {"tripped": len(J.tripped(self.criteria, self.metrics)), "status": b["status"]}
        return b

    def _dirty(self, *_):
        if not self._loading:
            self._timer.start()

    def _status_changed(self, *_):
        if self._loading:
            return
        new, old = self.status.currentText(), self._status_prev
        self._status_prev = new
        self._save()
        if new != old:
            self.record_event("status", old, new)
            self.inv._show_review()
        offer = new in REVIEW_STATUSES
        self.offer_lbl.setText(f"Status is now {new}. Take a snapshot of your pre-mortem and thesis to review "
                               "against what happens next?" if offer else "")
        self.offer_lbl.setVisible(offer)
        self.offer_btn.setVisible(offer)

    def _snapshot(self):
        price = self.metrics.get("price") or (self.md.price if self.md is not None else None)
        self.inv.take_snapshot(self.thesis.toPlainText(), self.variant.toPlainText(), self.status.currentText(),
                               price, J.now_iso())
        self.offer_lbl.hide()
        self.offer_btn.hide()
        self.dock_raise("inversion")

    def dock_raise(self, key: str):
        for d in self.panels:
            if d.objectName().endswith("." + key):
                d.show()
                d.raise_()

    def _warning_to_kill(self, sign: str, note: str):
        if any((c.get("text") or "").strip() == sign.strip() for c in self.criteria):
            return
        self.criteria.append(dict(J.blank(), text=sign, note=note))
        self._save()
        self.render()

    # ----- track record -----
    def _peer_dailies(self) -> list[dict]:
        return [d for d in self._peer_cache.values() if d]

    def _load_peers(self):
        """Your other saved names' cached price history (never fetched here)."""
        self._peers_pending = False
        from .. import market
        try:
            tickers = list((self.context() or {}).get("peers") or [])
        except Exception:  # noqa: BLE001
            tickers = []
        changed = False
        for t in tickers:
            if t not in self._peer_cache:
                md = market.cached(t)
                self._peer_cache[t] = dict(md.daily) if md and md.daily else {}
                changed = True
        for t in [t for t in self._peer_cache if t not in tickers]:
            del self._peer_cache[t]
            changed = True
        if changed:
            self.render_track(load_peers=False)
            self.inv._show_review()

    def _returns_for(self, day: str) -> dict:
        md = self.md
        if not day:
            return {}
        r = J.returns_since([{"at": day}], md.daily if md else None, md.bench_daily if md else None,
                            peer_dailies=self._peer_dailies())
        return r[0] if r else {}

    def render_track(self, load_peers: bool = True):
        if load_peers and not self._peers_pending:
            self._peers_pending = True
            QTimer.singleShot(0, self._load_peers)
        md = self.md
        daily, bench = (md.daily, md.bench_daily) if md is not None else (None, None)
        events = sorted(self.log_body.get("events", []), key=lambda e: e.get("at") or "", reverse=True)
        rows = J.returns_since(events, daily, bench, peer_dailies=self._peer_dailies())
        grid.reset(self.track, [""] * len(rows), TRACK_COLS)

        def money(v):
            return f"${v:,.2f}" if isinstance(v, (int, float)) and v else "—"

        for i, r in enumerate(rows):
            kind = r.get("kind")
            change = f"{r.get('from') or '—'} → {r.get('to') or '—'}" if kind == "status" else \
                f"{money(r.get('from'))} → {money(r.get('to'))}"
            cells = [grid.item(str(r.get("at") or "")[:10], self.mono, theme.MUTED, right=False,
                               tip=str(r.get("at") or "") + " UTC"),
                     grid.item(J.EVENT_KINDS.get(kind, kind or ""), right=False),
                     grid.item(change, right=False),
                     grid.item(money(r.get("price")), self.mono)]
            for key in ("stock", "spy", "excess", "peers"):
                v = r.get(key)
                col = None if key != "excess" or v is None else (theme.ACCENT if v >= 0 else theme.RED)
                tip = f"Average of {r['n_peers']} of your other names" if key == "peers" and r.get("n_peers") else ""
                cells.append(grid.item(_pct(v), self.mono, col, tip=tip))
            for j, it in enumerate(cells):
                self.track.setItem(i, j, it)
        theme.fit_columns(self.track)
        self.track.horizontalHeader().setStretchLastSection(True)

        last = J.latest_status_event(self.log_body.get("events", []))
        status = self.status.currentText()
        if last is None and self.body_.get("started"):
            last, label = {"at": self.body_["started"]}, f"Since you started ({self.body_['started']})"
        elif last is not None:
            label = f"Since status became {last.get('to')} ({J.event_date(last)})"
        else:
            self.track_sum.setText("No status changes or target changes logged yet. From now on each one is "
                                   "logged with the price at the time.")
            return
        if md is None or not daily:
            self.track_sum.setText(f"{label}: no price history loaded yet (status now {status}).")
            return
        r = J.returns_since([last], daily, bench, peer_dailies=self._peer_dailies())[0]
        peers = f"{_pct(r['peers'])} (avg of {r['n_peers']})" if r.get("peers") is not None else "—"
        self.track_sum.setText(f"{label}\nStock {_pct(r['stock']) or '—'}  ·  SPY {_pct(r['spy']) or '—'}  ·  "
                               f"vs SPY {_pct(r['excess']) or '—'}  ·  your other names {peers}")

    def _save(self):
        b = self.body()
        self.body_ = b
        self.changed.emit(b)

    # ----- criteria -----
    def _add(self):
        self.criteria.append(J.blank())
        self._save()
        self.render()

    def _delete(self):
        rows = sorted({i.row() for i in self.table.selectedItems()}, reverse=True)
        for r in rows:
            if r < len(self.criteria):
                del self.criteria[r]
        if rows:
            self._save()
            self.render()

    def _edited(self, it: QTableWidgetItem):
        if self._loading or it.row() >= len(self.criteria):
            return
        c = self.criteria[it.row()]
        col = it.column()
        if col == 0:
            c["text"] = it.text().strip()
        elif col == 3:
            try:
                c["threshold"] = float(it.text().replace(",", "").replace("%", "").replace("$", "").replace("x", "")) \
                    if it.text().strip() else None
            except ValueError:
                c["threshold"] = None
        elif col == 6:
            c["note"] = it.text().strip()
        else:
            return
        self._save()
        self.render()

    def _combo(self, row, col, key, options, labels=None):
        box = QComboBox()
        box.setStyleSheet("QComboBox { padding: 0px 4px; border: none; background: transparent; }")
        for o in options:
            box.addItem((labels or {}).get(o, o), o)
        box.setCurrentIndex(max(0, box.findData(self.criteria[row].get(key))))

        def changed(_i, r=row, k=key, b=box):
            if self._loading or r >= len(self.criteria):
                return
            self.criteria[r][k] = b.currentData()
            if k == "manual":
                self.criteria[r]["checked"] = J.today()
            self._save()
            self.render()
        box.currentIndexChanged.connect(changed)
        self.table.setCellWidget(row, col, box)

    def render(self):
        self._loading = True
        grid.reset(self.table, [""] * len(self.criteria), COLS)
        labels = {J.MANUAL: "Manual (you judge)", **{k: v[0] for k, v in J.METRICS.items()}}
        for r, c in enumerate(self.criteria):
            ev = J.evaluate(c, self.metrics)
            kind = J.METRICS.get(c.get("metric"), ("", ""))[1]
            cells = [QTableWidgetItem(c.get("text", "")), QTableWidgetItem(""), QTableWidgetItem(""),
                     QTableWidgetItem("" if c.get("threshold") is None or not ev["auto"] else
                                      f"{c['threshold']:g}" + ("%" if kind == "%" else "")),
                     grid.item(ev["text"], self.mono), None,
                     QTableWidgetItem(c.get("note", ""))]
            if ev["auto"]:
                cells[5] = grid.item(ev["status"], self.mono, color=STATE_COLOR.get(ev["status"]), right=False,
                                     bold=ev["status"] == "TRIPPED")
            else:
                cells[5] = QTableWidgetItem("")
            for j, it in enumerate(cells):
                if j in (1, 2, 4, 5):
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if j == 3:
                    it.setFont(self.mono)
                    it.setForeground(grid.QBrush(grid.QColor(theme.BLUE)))
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if not ev["auto"]:
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, j, it)
            self._combo(r, 1, "metric", [J.MANUAL] + list(J.METRICS), labels)
            if ev["auto"]:
                self._combo(r, 2, "op", J.OPS)
            else:
                self._combo(r, 5, "manual", J.MANUAL_STATES)
        theme.fit_columns(self.table)
        self.table.setColumnWidth(0, max(self.table.columnWidth(0), 300))
        self.table.setColumnWidth(1, 250)
        self.table.setColumnWidth(2, 64)
        self.table.setColumnWidth(5, max(self.table.columnWidth(5), 110))
        n = len(J.tripped(self.criteria, self.metrics))     # auto and manual
        self.flag.setText(f"⚑ {n} kill criteri{'on' if n == 1 else 'a'} tripped. Re-read the thesis." if n else
                          ("No criteria tripped." if self.criteria else "No kill criteria yet."))
        self.flag.setStyleSheet(f"color: {theme.RED if n else theme.MUTED}; background: transparent; font-weight: 600;")
        self._loading = False
        self.flags_changed.emit(n)

    # ----- log -----
    def _add_entry(self):
        t = self.entry.toPlainText().strip()
        if t:
            self.entry_added.emit(t)
            self.entry.clear()


def _pct(v) -> str:
    return "" if v is None else f"{v * 100:+.1f}%"
