"""DATA window: search free industry and macro series, pin the ones you track, link them to names and factors.

Opened from the header's Data button (non-modal, one per main window). Search asks FRED, BLS, BEA,
Census and EIA live; nothing is downloaded until you pin a series. Pins and links are saved as
assumptions ("_global", "data_series") so they sync; the values are a per-device cache.
"""
from __future__ import annotations

import math
import threading
from datetime import date

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QPushButton, QSizePolicy, QWidget,
)

from .. import datasources as DS
from ..config import DATA_KEY_SOURCES, load_data_keys, save_data_keys
from . import grid, theme
from .buffett_page import card
from .metric_chart import PALETTE, nice_step
from .panels import PanelPage

ROLE = Qt.UserRole
RANGES = [("5 years", 5), ("10 years", 10), ("20 years", 20), ("All", None)]


def fmt_value(v, pct: bool = False) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    if pct:
        return f"{v * 100:+.1f}%"
    a = abs(v)
    if a >= 1000:
        return f"{v:,.0f}"
    if a >= 100:
        return f"{v:,.1f}"
    if a >= 1:
        return f"{v:,.2f}"
    return f"{v:,.3f}"


class _Relay(QObject):
    done = Signal(object, object, object)       # callback, result, error text


class Runner:
    """Runs network calls off the UI thread (or inline, for tests) and hands the result back on it."""

    def __init__(self, inline: bool = False):
        self.inline = inline
        self.relay = _Relay()
        self.relay.done.connect(lambda cb, res, err: cb(res, err))

    def run(self, fn, cb):
        def work():
            try:
                res, err = fn(), None
            except DS.SourceError as e:
                res, err = None, str(e)
            except Exception as e:  # noqa: BLE001  (type only: a message could hold a URL with a key)
                res, err = None, f"Something went wrong ({type(e).__name__})."
            if self.inline:
                cb(res, err)
            else:
                self.relay.done.emit(cb, res, err)
        if self.inline:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()


class TimePlot(QWidget):
    """Dated lines on a shared axis (x proportional to time), hover readout. Same look as the metric chart."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.lines: list[tuple[str, list, str]] = []      # (label, [(iso, v)], color)
        self.pct = False
        self.empty = "Pick a pinned series to chart it"
        self.hover_x: float | None = None

    def set_lines(self, lines, pct: bool, empty: str = ""):
        self.lines = [(lab, [(date.fromisoformat(d).toordinal(), v) for d, v in obs], c) for lab, obs, c in lines]
        self.pct = pct
        self.empty = empty or self.empty
        self.update()

    def _rect(self):
        return QRectF(self.rect()).adjusted(70, 26, -16, -26)

    def mouseMoveEvent(self, e):
        self.hover_x = e.position().x()
        self.update()

    def leaveEvent(self, _):
        self.hover_x = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        p.setFont(theme.mono_font(8))
        fm = p.fontMetrics()
        pts = [pt for _, obs, _ in self.lines for pt in obs]
        if not pts:
            p.setPen(QColor(theme.FAINT))
            p.drawText(self.rect().adjusted(10, 0, -10, 0), Qt.AlignCenter | Qt.TextWordWrap, self.empty)
            return
        r = self._rect()
        x0, x1 = min(x for x, _ in pts), max(x for x, _ in pts)
        lo, hi = min(v for _, v in pts), max(v for _, v in pts)
        if self.pct or lo < 0 < hi:
            lo, hi = min(lo, 0.0), max(hi, 0.0)
        if hi == lo:
            pad = abs(hi) * 0.1 or 1.0
            lo, hi = lo - pad, hi + pad
        step = nice_step(hi - lo)
        lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
        xs = max(x1 - x0, 1)
        x_of = lambda x: r.left() + (x - x0) / xs * r.width()
        y_of = lambda v: r.bottom() - (v - lo) / (hi - lo) * r.height()

        t = lo
        while t <= hi + step / 2:
            y = y_of(t)
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DotLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(theme.FAINT))
            txt = f"{t * 100:,.0f}%" if self.pct and step >= 0.01 else (f"{t * 100:,.1f}%" if self.pct else fmt_value(t))
            p.drawText(QRectF(0, y - 8, r.left() - 6, 16), Qt.AlignRight | Qt.AlignVCenter, txt)
            t += step
        if lo < 0 < hi:
            p.setPen(QPen(QColor(theme.MUTED), 1.2))
            p.drawLine(QPointF(r.left(), y_of(0)), QPointF(r.right(), y_of(0)))

        # x axis: years, thinned to fit
        y_a, y_b = date.fromordinal(x0).year, date.fromordinal(x1).year
        years = list(range(y_a + (date.fromordinal(x0) > date(y_a, 1, 1)), y_b + 1))
        every = max(1, math.ceil(len(years) * (fm.horizontalAdvance("2026") + 14) / max(r.width(), 1)))
        p.setPen(QColor(theme.FAINT))
        for k, yr in enumerate(years):
            if (len(years) - 1 - k) % every:
                continue
            x = x_of(date(yr, 1, 1).toordinal())
            p.drawLine(QPointF(x, r.bottom()), QPointF(x, r.bottom() + 3))
            p.drawText(QRectF(x - 30, r.bottom() + 5, 60, 16), Qt.AlignHCenter | Qt.AlignTop, str(yr))

        for _lab, obs, color in self.lines:
            path = QPainterPath()
            for k, (x, v) in enumerate(obs):
                pt = QPointF(x_of(x), y_of(v))
                path.lineTo(pt) if k else path.moveTo(pt)
            p.setPen(QPen(QColor(color), 1.8))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            if len(obs) <= 60:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(color))
                for x, v in obs:
                    p.drawEllipse(QPointF(x_of(x), y_of(v)), 2.2, 2.2)

        x = 8.0
        for lab, _obs, color in self.lines:
            text = f"— {lab}"
            w = fm.horizontalAdvance(text)
            if x + w > self.width() - 8:
                text = fm.elidedText(text, Qt.ElideRight, int(self.width() - 8 - x))
                w = fm.horizontalAdvance(text)
            p.setPen(QColor(color))
            p.drawText(QPointF(x, 15), text)
            x += w + 16
            if x > self.width() - 30:
                break

        if self.hover_x is not None and r.left() <= self.hover_x <= r.right():
            target = x0 + (self.hover_x - r.left()) / max(r.width(), 1) * xs
            rows = []
            for lab, obs, color in self.lines:
                near = min(obs, key=lambda o: abs(o[0] - target))
                rows.append((near, lab, color))
            hx = x_of(rows[0][0][0])
            p.setPen(QPen(QColor(theme.MUTED), 1, Qt.DotLine))
            p.drawLine(QPointF(hx, r.top()), QPointF(hx, r.bottom()))
            lines = [date.fromordinal(rows[0][0][0]).isoformat()]
            for (xv, v), lab, color in rows:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(color))
                p.drawEllipse(QPointF(x_of(xv), y_of(v)), 3.5, 3.5)
                lines.append(f"{fm.elidedText(lab, Qt.ElideRight, 260)}  {fmt_value(v, self.pct)}")
            w = max(fm.horizontalAdvance(s) for s in lines) + 16
            h = 15 * len(lines) + 8
            bx = hx + 10 if hx + 10 + w < r.right() else max(r.left(), hx - 10 - w)
            box = QRectF(bx, r.top() + 2, w, h)
            p.setBrush(QColor(theme.BG))
            p.setPen(QColor(theme.BORDER))
            p.drawRoundedRect(box, 6, 6)
            for k, s in enumerate(lines):
                p.setPen(QColor(theme.TEXT if k == 0 else rows[k - 1][2]))
                p.drawText(QPointF(box.left() + 8, box.top() + 15 * (k + 1)), s)


class KeysDialog(QDialog):
    """Free keys for the data sources. Stored in data_keys.json in the data folder (not in backups, not synced)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Data source keys")
        keys = load_data_keys()
        form = QFormLayout(self)
        intro = QLabel("All five sources are free. A key is a short code you get by signing up on the source's own "
                       "site. Keys stay on this device (data_keys.json in your data folder); they are not synced "
                       "or backed up, so enter them on each device.")
        intro.setWordWrap(True)
        intro.setObjectName("Meta")
        intro.setMinimumWidth(520)
        form.addRow(intro)
        self.boxes = {}
        for s in DATA_KEY_SOURCES:
            cls = DS.SOURCES[s]
            box = QLineEdit(keys.get(s, ""))
            box.setEchoMode(QLineEdit.Password)
            need = "required" if cls.needs_key is True else ("needed to download" if cls.needs_key == "fetch" else "optional")
            box.setPlaceholderText(f"{need}  ·  {cls.signup}")
            box.setToolTip(f"{cls.key_name}. Where: {cls.signup}.")
            self.boxes[s] = box
            form.addRow(f"{DS.LABELS[s]} ({need})", box)
        show = QCheckBox("Show keys")
        show.toggled.connect(lambda on: [b.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
                                         for b in self.boxes.values()])
        form.addRow(show)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self):
        save_data_keys({s: b.text() for s, b in self.boxes.items()})
        super().accept()


class DataWindow(PanelPage):
    page_key = "data"

    def __init__(self, store, company=None, inline: bool = False, session=None):
        """company() -> (cik, ticker, saved factors body) of the open company, or None."""
        super().__init__()
        self.setWindowTitle("ValueWorkbench · Data")
        self.store, self.company_fn, self.session = store, company or (lambda: None), session
        self.runner = Runner(inline)
        self.mono = theme.mono_font(10)
        self.body: dict = {"pinned": []}
        self.hits: list = []
        self.series: dict[tuple, DS.Series] = {}
        self.errors: dict[tuple, str] = {}
        self._busy: set = set()
        self._gen = 0

        # ---- search ----
        sc, sl = card()
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search series (e.g. retail sales, CPI rent, diesel) or type a series ID")
        self.query.returnPressed.connect(self.search)
        self.query.setMinimumWidth(180)
        row.addWidget(self.query, 1)
        self.source = QComboBox()
        self.source.addItem("All sources", None)
        for s, lab in DS.LABELS.items():
            self.source.addItem(lab, s)
        row.addWidget(self.source)
        b = QPushButton("Search")
        b.setObjectName("Primary")
        b.clicked.connect(self.search)
        row.addWidget(b)
        kb = QPushButton("Keys…")
        kb.setToolTip("Free API keys for the sources (also in Settings)")
        kb.clicked.connect(self._keys)
        row.addWidget(kb)
        sl.addLayout(row)
        self.key_note = grid.note("")
        sl.addWidget(self.key_note)
        self.results = grid.table()
        self.results.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.results.verticalHeader().setVisible(False)
        self.results.setWordWrap(False)
        self.results.doubleClicked.connect(lambda *_: self.pin_selected())
        self.results.setMinimumHeight(160)
        sl.addWidget(self.results, 1)
        prow = QHBoxLayout()
        self.pin_btn = QPushButton("Pin selected")
        self.pin_btn.clicked.connect(lambda: self.pin_selected())
        self.pin_link_btn = QPushButton("Pin + link to company")
        self.pin_link_btn.clicked.connect(lambda: self.pin_selected(link=True))
        prow.addWidget(self.pin_btn)
        prow.addWidget(self.pin_link_btn)
        prow.addStretch()
        sl.addLayout(prow)
        self.search_note = grid.note("Search asks the sources live. Only the series you pin are downloaded. "
                                     "BLS and EIA have no search API: you get a list of popular series, or type any "
                                     "series ID from their sites.")
        sl.addWidget(self.search_note)
        p_s = self.add_panel("search", "SEARCH  ·  FRED · BLS · BEA · CENSUS · EIA", sc, Qt.LeftDockWidgetArea)

        # ---- pinned ----
        pc, pl = card()
        frow = QHBoxLayout()
        self.only_linked = QCheckBox("Only series linked to this company")
        self.only_linked.toggled.connect(self.render_pins)
        frow.addWidget(self.only_linked)
        frow.addStretch()
        rb = QPushButton("Refresh values")
        rb.setToolTip("Download the latest values of the selected series (all, if none selected)")
        rb.clicked.connect(self.refresh_selected)
        frow.addWidget(rb)
        pl.addLayout(frow)
        self.pinned = grid.table()
        self.pinned.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.pinned.verticalHeader().setVisible(False)
        self.pinned.setWordWrap(False)
        self.pinned.itemSelectionChanged.connect(self.render_chart)
        self.pinned.setMinimumHeight(160)
        pl.addWidget(self.pinned, 1)
        lrow = QHBoxLayout()
        self.link_btn = QPushButton("Link to company")
        self.link_btn.clicked.connect(lambda: self.link_selected())
        self.factor_btn = QPushButton("Link to a Critical Factor…")
        self.factor_btn.clicked.connect(self.link_factor)
        self.unlink_btn = QPushButton("Unlink company")
        self.unlink_btn.clicked.connect(self.unlink_selected)
        self.unpin_btn = QPushButton("Unpin")
        self.unpin_btn.clicked.connect(self.unpin_selected)
        for w in (self.link_btn, self.factor_btn, self.unlink_btn):
            lrow.addWidget(w)
        lrow.addStretch()
        lrow.addWidget(self.unpin_btn)
        pl.addLayout(lrow)
        self.pin_note = grid.note("")
        pl.addWidget(self.pin_note)
        p_p = self.add_panel("pinned", "PINNED SERIES  ·  YOURS", pc, below=p_s)

        # ---- chart ----
        cc, cl = card()
        crow = QHBoxLayout()
        self.yoy = QCheckBox("YoY % change")
        self.yoy.toggled.connect(self.render_chart)
        crow.addWidget(self.yoy)
        self.range = QComboBox()
        for lab, yrs in RANGES:
            self.range.addItem(lab, yrs)
        self.range.setCurrentIndex(1)
        self.range.currentIndexChanged.connect(self.render_chart)
        crow.addWidget(self.range)
        crow.addStretch()
        cl.addLayout(crow)
        self.chart_title = QLabel("")
        self.chart_title.setWordWrap(True)
        self.chart_title.setStyleSheet(f"color: {theme.TEXT}; font-weight: 600; background: transparent;")
        cl.addWidget(self.chart_title)
        self.plot = TimePlot()
        cl.addWidget(self.plot, 1)
        self.chart_meta = grid.note("")
        cl.addWidget(self.chart_meta)
        cc.setMinimumWidth(420)
        p_c = self.add_panel("chart", "CHART", cc, right_of=p_s)
        self.resizeDocks([p_s, p_c], [680, 640], Qt.Horizontal)
        self.resizeDocks([p_s, p_p], [430, 400], Qt.Vertical)
        self.finish_layout()
        self._show_keys()

    # ----- context -----
    def _company(self):
        try:
            return self.company_fn()
        except Exception:  # noqa: BLE001
            return None

    def _tickers(self) -> dict:
        try:
            return {c: (t or c) for c, t, _n, _u in self.store.companies()}
        except Exception:  # noqa: BLE001
            return {}

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._sync_company()

    def _sync_company(self):
        co = self._company()
        tick = co[1] if co else None
        for b, text in ((self.pin_link_btn, "Pin + link to {}"), (self.link_btn, "Link to {}"),
                        (self.unlink_btn, "Unlink {}")):
            b.setText(text.format(tick) if tick else text.format("company"))
            b.setEnabled(bool(co))
        self.factor_btn.setEnabled(bool(co))
        self.only_linked.setText(f"Only series linked to {tick}" if tick else "Only series linked to the open company")
        self.only_linked.setEnabled(bool(co))
        self.render_pins()

    def _show_keys(self):
        missing = [f"{lab}: {st}" for lab, st in DS.key_status() if st.startswith("needs")]
        self.key_note.setText(("Add a free key in Settings (Data source keys) for: " + "   ·   ".join(missing))
                              if missing else "Keys set for every source that needs one.")
        self.key_note.setStyleSheet(f"color: {theme.AMBER if missing else theme.FAINT}; background: transparent;")

    def _keys(self):
        if KeysDialog(self).exec() == QDialog.Accepted:
            self._show_keys()

    # ----- saved list -----
    def reload(self):
        self.body = {"pinned": DS.pins(self.store.load_assumptions("_global", DS.ANALYSIS))}
        for p in self.body["pinned"]:
            k = (p["source"], p["id"])
            if k not in self.series:
                c = DS.cached(*k)
                if c:
                    self.series[k] = c
        self._sync_company()
        self._fetch_missing()

    def _save(self, body):
        self.body = {"pinned": DS.pins(body)}
        self.store.save_assumptions("_global", DS.ANALYSIS, self.body)
        self.render_pins()

    # ----- search -----
    def search(self):
        q = self.query.text().strip()
        src = self.source.currentData()
        self._gen += 1
        gen = self._gen
        self.search_note.setText(f"Searching {DS.LABELS.get(src, 'all sources')}…")
        self.search_note.setStyleSheet(f"color: {theme.FAINT}; background: transparent;")
        keys = load_data_keys()
        self.runner.run(lambda: DS.search(q, [src] if src else None, keys, self.session),
                        lambda res, err: self._searched(gen, q, res, err))

    def _searched(self, gen, q, res, err):
        if gen != self._gen:
            return
        hits, errors = res if res else ([], [err] if err else [])
        self.hits = hits
        t = self.results
        cols = ["Source", "ID", "Title", "Units", "Freq"]
        grid.reset(t, [""] * len(hits), cols)
        for i, h in enumerate(hits):
            vals = [DS.LABELS.get(h.source, h.source), h.id, h.title, h.units, h.frequency]
            for c, v in enumerate(vals):
                it = grid.item(v, self.mono if c == 1 else None, right=False,
                               color=theme.MUTED if h.kind != "series" and c == 2 else None,
                               tip=(h.title + ("\n\n" + h.notes if h.notes else "")))
                if c == 0:
                    it.setData(ROLE, i)
                t.setItem(i, c, it)
        theme.fit_columns(t)
        t.setColumnWidth(2, min(t.columnWidth(2), 360))
        msg = f"{len(hits)} result{'s' if len(hits) != 1 else ''}" + (f" for “{q}”." if q else ".")
        if errors:
            msg += "  " + "  ".join(errors)
        self.search_note.setText(msg + ("  Double-click or Pin to track one." if hits else ""))
        self.search_note.setStyleSheet(f"color: {theme.AMBER if errors else theme.FAINT}; background: transparent;")

    def _selected_hits(self):
        rows = sorted({i.row() for i in self.results.selectedIndexes()})
        return [self.hits[self.results.item(r, 0).data(ROLE)] for r in rows if self.results.item(r, 0)]

    def pin_selected(self, link: bool = False, hits=None):
        hits = hits if hits is not None else self._selected_hits()
        if not hits:
            self.search_note.setText("Select a result first.")
            return
        co = self._company() if link else None
        body = self.body
        for h in hits:
            if h.kind == "route":
                self.search_note.setText("That is an EIA data area, not a series: find a series ID in EIA's API "
                                         "browser and type it in the search box.")
            elif h.kind == "series":
                body = DS.add_pin(body, h, co[0] if co else None)
        self._save(body)
        self._fetch_missing()
        for h in hits:
            if h.kind == "table":          # BEA: pick the line first (saves on its own)
                self._pick_bea_line(h, co)

    def _pick_bea_line(self, h, co):
        self.search_note.setText(f"Reading the lines of {h.id.split(':')[-1]}…")
        cl = DS.client("bea", load_data_keys(), self.session)
        self.runner.run(lambda: cl.lines(h.id), lambda res, err: self._bea_lines(h, co, res, err))

    def _bea_lines(self, h, co, res, err):
        if err or not res:
            self.search_note.setText(err or "BEA: no lines.")
            return
        freq, lines = res
        labels = [f"Line {n}: {d}" for n, d in lines]
        choice, ok = QInputDialog.getItem(self, "Pick a line", f"{h.title}\nWhich line do you want to track?",
                                          labels, 0, False)
        if not ok:
            return
        n, d = lines[labels.index(choice)]
        table = h.id.split(":")[-1]
        hit = DS.Hit("bea", f"NIPA:{table}:{n}:{freq}", f"{d} ({table} line {n})", "",
                     {"Q": "Quarterly", "A": "Annual", "M": "Monthly"}[freq])
        self._save(DS.add_pin(self.body, hit, co[0] if co else None))
        self._fetch_missing()

    # ----- values -----
    def _fetch_missing(self):
        todo = [(p["source"], p["id"]) for p in self.body["pinned"]
                if (p["source"], p["id"]) not in self.series and (p["source"], p["id"]) not in self._busy]
        self._download(todo, refresh=False)

    def _download(self, todo, refresh: bool):
        todo = [k for k in todo if k not in self._busy]
        if not todo:
            return
        self._busy.update(todo)
        keys = load_data_keys()
        self.pin_note.setText(f"Downloading {len(todo)} series…")

        def work():
            out = {}
            for k in todo:
                try:
                    out[k] = DS.fetch(k[0], k[1], keys, refresh=refresh, session=self.session)
                except DS.SourceError as e:
                    out[k] = str(e)
                except Exception as e:  # noqa: BLE001
                    out[k] = f"Something went wrong ({type(e).__name__})."
            return out
        self.runner.run(work, lambda res, err: self._downloaded(todo, res, err))

    def _downloaded(self, todo, res, err):
        self._busy.difference_update(todo)
        body = self.body
        for k, v in (res or {}).items():
            if isinstance(v, DS.Series):
                self.series[k] = v
                self.errors.pop(k, None)
                body = DS.update_meta(body, v)
            else:
                self.errors[k] = v
        if body != self.body:
            self._save(body)
        bad = [v for v in self.errors.values()]
        self.pin_note.setText(err or (" ".join(dict.fromkeys(bad))[:600] if bad else
                                      "Values are cached on this device and refresh when you press Refresh "
                                      "(or after 12 hours)."))
        self.pin_note.setStyleSheet(f"color: {theme.AMBER if (bad or err) else theme.FAINT}; background: transparent;")
        self.render_pins()

    def refresh_selected(self):
        keys = self._selected_keys() or [(p["source"], p["id"]) for p in self._visible_pins()]
        self._download(keys, refresh=True)

    # ----- pinned table -----
    def _visible_pins(self):
        co = self._company()
        if self.only_linked.isChecked() and co:
            return DS.linked_to(self.body, co[0])
        return self.body["pinned"]

    def _selected_keys(self):
        rows = sorted({i.row() for i in self.pinned.selectedIndexes()})
        out = []
        for r in rows:
            it = self.pinned.item(r, 0)
            if it is not None:
                out.append(tuple(it.data(ROLE)))
        return out

    def render_pins(self, *_):
        keep = self._selected_keys()
        t = self.pinned
        pins = self._visible_pins()
        tick = self._tickers()
        cols = ["Source", "ID", "Title", "Latest", "As of", "YoY", "Linked to"]
        t.blockSignals(True)
        grid.reset(t, [""] * len(pins), cols)
        for i, p in enumerate(pins):
            k = (p["source"], p["id"])
            s = self.series.get(k)
            last = s.latest if s else None
            ch = DS.yoy(s.observations) if s else []
            yv = ch[-1][1] if ch and last and ch[-1][0] == last[0] else None
            links = p["links"]
            names = [tick.get(c, c) for c in links["ciks"]]
            nf = len(links["factors"])
            linked = ", ".join(names) + (f"  (+{nf} factor{'s' if nf != 1 else ''})" if nf else "")
            ftips = "\n".join(f"{tick.get(f['cik'], f['cik'])}: {f['factor']}" for f in links["factors"])
            status = self.errors.get(k) or ("downloading…" if k in self._busy else "")
            vals = [DS.LABELS.get(p["source"], p["source"]), p["id"], p.get("title") or p["id"],
                    fmt_value(last[1]) if last else ("…" if k in self._busy else "—"), last[0] if last else "",
                    fmt_value(yv, True) if yv is not None else "", linked]
            for c, v in enumerate(vals):
                color = None
                if c == 5 and yv is not None:
                    color = theme.ACCENT if yv >= 0 else theme.RED
                if c == 3 and k in self.errors and not last:
                    color = theme.AMBER
                tip = "\n".join(x for x in (p.get("title"), p.get("units"), p.get("frequency"),
                                            ftips and "Factors:\n" + ftips, status) if x)
                it = grid.item(v, self.mono if c in (1, 3, 4, 5) else None, right=c in (3, 5), color=color, tip=tip)
                if c == 0:
                    it.setData(ROLE, list(k))
                t.setItem(i, c, it)
        theme.fit_columns(t)
        t.setColumnWidth(2, min(t.columnWidth(2), 340))
        t.setColumnWidth(6, min(t.columnWidth(6), 260))
        for r in range(t.rowCount()):
            if tuple(t.item(r, 0).data(ROLE)) in keep:
                t.selectRow(r)
        t.blockSignals(False)
        if not pins:
            co = self._company()
            self.pin_note.setText("Nothing linked to this company yet." if self.only_linked.isChecked() and co
                                  else "No pinned series yet: search, then Pin.")
        if t.rowCount() and not t.selectedIndexes():
            t.selectRow(0)
        self.render_chart()

    # ----- linking -----
    def _need_selection(self):
        keys = self._selected_keys()
        if not keys:
            self.pin_note.setText("Select a pinned series first.")
        return keys

    def link_selected(self, factor: str | None = None):
        co = self._company()
        keys = self._need_selection()
        if not co or not keys:
            return
        body = self.body
        for k in keys:
            body = DS.link(body, k[0], k[1], co[0], factor)
        self._save(body)

    def link_factor(self):
        co = self._company()
        if not co or not self._need_selection():
            return
        titles = DS.factor_titles(co[2])
        if not titles:
            self.pin_note.setText(f"No Critical Factors saved for {co[1]} yet. Add them on the CRITICAL FACTORS tab.")
            return
        short = [x if len(x) <= 110 else x[:107] + "…" for x in titles]
        choice, ok = QInputDialog.getItem(self, "Link to a Critical Factor", f"{co[1]}: which factor does this series "
                                          "help you track?", short, 0, False)
        if ok:
            self.link_selected(titles[short.index(choice)])

    def unlink_selected(self):
        co = self._company()
        keys = self._need_selection()
        if not co or not keys:
            return
        body = self.body
        for k in keys:
            body = DS.unlink(body, k[0], k[1], co[0])
        self._save(body)

    def unpin_selected(self):
        keys = self._need_selection()
        body = self.body
        for k in keys:
            body = DS.remove_pin(body, *k)
        self._save(body)

    # ----- chart -----
    def render_chart(self, *_):
        keys = self._selected_keys()[:6]
        pct = self.yoy.isChecked()
        yrs = self.range.currentData()
        lines, units, missing = [], set(), []
        for i, k in enumerate(keys):
            s = self.series.get(k)
            if not s or not s.observations:
                missing.append(k[1])
                continue
            obs = DS.yoy(s.observations) if pct else s.observations
            obs = DS.since(obs, yrs)
            if obs:
                lines.append((s.title or s.id, obs, PALETTE[i % len(PALETTE)], s))
                units.add(s.units)
        note = ""
        if not pct and len(units) > 1:
            lines = lines[:1]
            note = "Different units: showing the first. Tick YoY % change to compare them on one axis.  "
        self.plot.set_lines([(lab, obs, c) for lab, obs, c, _ in lines], pct,
                            "Downloading…" if missing and not lines else "Pick a pinned series to chart it")
        if not lines:
            self.chart_title.setText("")
            self.chart_meta.setText(note + (f"No values yet for {', '.join(missing)}." if missing else ""))
            return
        s = lines[0][3]
        last = s.latest
        self.chart_title.setText(s.title if len(lines) == 1 else f"{len(lines)} series, YoY % change")
        parts = [f"{DS.LABELS.get(s.source, s.source)} {s.id}", s.units, s.frequency,
                 f"latest {fmt_value(last[1])} on {last[0]}" if last else "",
                 f"downloaded {s.fetched_at[:16].replace('T', ' ')} UTC" if s.fetched_at else ""]
        meta = "  ·  ".join(x for x in parts if x)
        if s.notes:
            meta += "\n" + (s.notes if len(s.notes) < 400 else s.notes[:397] + "…")
        self.chart_meta.setText(note + meta)
