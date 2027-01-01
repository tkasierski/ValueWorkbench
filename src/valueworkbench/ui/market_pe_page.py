"""P/E VS MARKET tab: the stock's trailing P/E beside the S&P 500's and Russell 2000's, month by month for ten years,
and the ratio between them now against its own history. Descriptive only: it doesn't call anything cheap.

All of it refreshes itself (index_data.py); there is nothing to paste or download."""
from __future__ import annotations

import time
from datetime import date

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel

from .. import index_data as D
from ..analysis import index_pe as X
from ..analysis import metric_series as MS
from . import grid, theme
from .buffett_page import card
from .metric_chart import MetricPlot
from .panels import PanelPage

RELOAD_AFTER = 6 * 3600
COLS = ["Now", "5Y median", "5Y low", "5Y high", "vs 5Y med.", "10Y median", "10Y low", "10Y high", "vs 10Y med.", "Months"]


class IndexLoader(QObject):
    """First what's already on disk or quick to fetch, then any new quarter from SEC (about half a minute, 4x a year)."""
    ready = Signal(object)
    progress = Signal(str)
    finished = Signal()

    def __init__(self, user_agent: str):
        super().__init__()
        self.user_agent = user_agent

    def run(self):
        try:
            src = D.load()
            self.ready.emit(src)
            if "@" in (self.user_agent or ""):
                from ..edgar.client import EdgarClient
                before = (len(src["sp"]), len(src["r2k"]))
                problems = D.update_from_sec(EdgarClient(self.user_agent), progress=self.progress.emit)
                sp, r2k = D.snapshots("sp"), D.snapshots("r2k")
                if problems or (len(sp), len(r2k)) != before or sp != src["sp"] or r2k != src["r2k"]:
                    self.ready.emit(dict(src, sp=sp, r2k=r2k, problems=problems))
        except Exception as e:  # noqa: BLE001 - say it on the page, never crash the app
            self.ready.emit({"error": str(e)})
        finally:
            self.progress.emit("")
            self.finished.emit()


def statement_shares(st):
    """end date -> diluted shares from the app's statements, for companies that only file a count per share class."""
    rows = [(p.end.date(), st.value("DilutedShares", p.label)) for p in st.periods if p.end is not None]
    rows = [(e, v) for e, v in rows if v]

    def at(end: str):
        d = X._d(end)
        near = min(rows, key=lambda r: abs((r[0] - d).days), default=None)
        return near[1] if near and abs((near[0] - d).days) <= 200 else None
    return at


class MarketPePage(PanelPage):
    page_key = "market_pe"

    def __init__(self, user_agent: str = ""):
        super().__init__()
        self.user_agent = user_agent
        self.mono = theme.mono_font(10)
        self.src, self.loaded_at = None, 0.0
        self.ticker, self.facts, self.st, self.md, self.cik = "", None, None, None, ""
        self._thread = self._loader = None
        self.result: dict = {}

        c, lay = card()
        top = QHBoxLayout()
        self.headline = QLabel("")
        self.headline.setWordWrap(True)
        self.headline.setStyleSheet(f"color: {theme.TEXT}; font-size: 15px; font-weight: 600; background: transparent;")
        top.addWidget(self.headline, 1)
        self.years = QComboBox()
        self.years.addItem("Charts: 10 years", 10)
        self.years.addItem("Charts: 5 years", 5)
        self.years.currentIndexChanged.connect(self._draw)
        top.addWidget(self.years, 0, Qt.AlignTop)
        lay.addLayout(top)
        self.warn = grid.note("", theme.AMBER)
        lay.addWidget(self.warn)
        self.table = grid.table()
        self.table.setMinimumHeight(190)
        lay.addWidget(self.table, 1)
        self.status = grid.note("")
        lay.addWidget(self.status)
        p_t = self.add_panel("table", "TRAILING P/E VS THE MARKET", c)

        self.pe_plot, self.rel_plot = MetricPlot(), MetricPlot()
        for plot in (self.pe_plot, self.rel_plot):
            plot.hovered.connect(self._hover)
            plot.setMinimumHeight(190)
        a, al = card()
        al.addWidget(self.pe_plot, 1)
        self.cut_note = grid.note("")
        al.addWidget(self.cut_note)
        p_a = self.add_panel("pe", "TRAILING P/E", a, below=p_t)
        b, bl = card()
        bl.addWidget(self.rel_plot, 1)
        bl.addWidget(grid.note("1.0x = same multiple as the index. 1.3x = a 30% premium. Dashes in the table mean a "
                               "loss, or earnings so close to zero that the ratio says nothing."))
        p_b = self.add_panel("relative", "P/E RELATIVE TO THE INDEX", b, right_of=p_a)

        n, nl = card()
        self.method = grid.note("", theme.MUTED)
        nl.addWidget(self.method)
        nl.addStretch()
        p_n = self.add_panel("method", "WHERE THESE COME FROM", n, right_of=p_t)
        self.resizeDocks([p_t, p_n], [1000, 380], Qt.Horizontal)
        self.resizeDocks([p_t, p_a], [330, 380], Qt.Vertical)
        self.finish_layout()

    # ----- data in -----
    def set_company(self, cik: str, ticker: str, facts, statements):
        if cik != self.cik:            # an override reloads the same company: its prices still stand
            self.md = None
        self.cik, self.ticker, self.facts, self.st = cik, ticker or "", facts, statements
        self.refresh()

    def set_market(self, md):
        self.md = md
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        self.load()
        self.refresh()

    def load(self):
        if self._thread is not None or (self.src and time.time() - self.loaded_at < RELOAD_AFTER):
            return
        self._thread = QThread(self)
        self._loader = IndexLoader(self.user_agent)
        self._loader.moveToThread(self._thread)
        self._thread.started.connect(self._loader.run)
        self._loader.ready.connect(self._loaded)
        self._loader.progress.connect(self.status.setText)
        self._loader.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._done)
        self._thread.start()

    def _loaded(self, src):
        if "error" in src and self.src:
            return
        self.src, self.loaded_at = src, time.time()
        self.refresh()

    def _done(self):
        self._thread = self._loader = None
        self.refresh()

    def wait(self):
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(5000)

    # ----- compute + draw -----
    def compute(self) -> dict:
        if not self.src or "error" in self.src or not self.md or not self.md.raw_daily or self.facts is None:
            return {}
        when = X.months(X._d(max(self.md.raw_daily)))
        shares = statement_shares(self.st) if self.st is not None else None
        eps = X.company_eps(self.facts, self.md.splits, shares)
        if int(self.cik or 0) == X.BERKSHIRE and self.ticker.upper().endswith("B"):
            eps = [dict(r, eps=r["eps"] / 1500) for r in eps]
        stock, why = X.stock_series(eps, self.md.raw_daily, when)
        idx = D.index_history(self.src, when)
        return {"when": [d.isoformat() for d in when], "eps": eps, "stock": stock, "why": why, **idx,
                "rel_sp": X.relative(stock, idx["sp"]), "rel_r2k": X.relative(stock, idx["r2k"])}

    def refresh(self):
        if not self.isVisible():
            return
        r = self.result = self.compute()
        self.warn.setText("")
        if not r:
            self.table.setRowCount(0)
            for p in (self.pe_plot, self.rel_plot):
                p.set_lines([], [], "x")
            self.headline.setText("Couldn't load the market's P/E history." if self.src and "error" in self.src
                                  else "Loading…" if self._thread is not None or (self.facts is not None and not self.md)
                                  else "Load a company to compare its P/E with the market.")
            return
        self._text(r)
        self._table(r)
        self._draw()

    def _text(self, r):
        t, last = self.ticker, r["when"][-1]
        if not r["eps"] or r["why"].get(last) == "no earnings filed":
            self.headline.setText(f"No trailing P/E for {t}: SEC has no single share count or US GAAP earnings to build it "
                                  "from. That's the case for IFRS filers, and for companies like Berkshire that report "
                                  "shares only by class.")
        elif r["stock"][last] is None:
            self.headline.setText(f"{t} has no meaningful trailing P/E right now ({r['why'].get(last, 'n/a')}).")
        else:
            bits = []
            for key, name in (("rel_sp", "the S&P 500's"), ("rel_r2k", "the Russell 2000's")):
                s = X.summarize(r[key], 5)
                if s.get("now"):
                    med = f" (5-year median {s['median']:.2f}x)" if s.get("median") else ""
                    bits.append(f"{s['now']:.2f}x {name}{med}")
            self.headline.setText(f"{t} trades at {r['stock'][last]:.1f}x trailing earnings: " + " and ".join(bits) + ".")
        warn = [X.earnings_flag(r["eps"])] + list(self.src.get("problems") or [])
        self.warn.setText("  ".join(w for w in warn if w))
        snap = self.src["r2k"][-1] if self.src["r2k"] else None
        eps_q = r["eps"][-1]["end"] if r["eps"] else "n/a"
        if self._thread is None:
            self.status.setText(f"Prices through {last}. Earnings through: {t} {eps_q}, S&P 500 {r['sp_eps_through']}, "
                                f"Russell 2000 {snap['quarter'] if snap else 'n/a'}. Updates itself.")
        losers = f"{snap['loss_weight']:.0%}" if snap else "about a third"
        allin = r["r2k_all"][last]
        self.method.setText(
            f"<b>S&P 500:</b> GAAP earnings and index level from {r['sp_source']}. Losses count.<br><br>"
            "<b>Russell 2000:</b> nobody publishes a free history, so the app builds it from SEC filings: what the iShares "
            "Russell 2000 ETF (IWM) held each quarter, and each holding's reported net income. <b>Profitable companies "
            f"only</b>, the usual convention. Companies losing money are {losers} of the index by value. With their losses "
            f"counted, the P/E is {f'{allin:,.0f}x' if allin else 'not meaningful'}, and it swings too wildly to compare "
            "against.<br><br>"
            f"So {t or 'the stock'} looks a little cheaper against the S&P and a little dearer against the Russell than one "
            "shared definition would show. Compare each ratio with its own history, not with each other.<br><br>"
            "<b>Timing:</b> each month uses only earnings known by then: the company's from the day it filed, the indexes' "
            "from two months after quarter end. GAAP, trailing four quarters, diluted.<br><br>"
            "A low relative P/E can also mean the business got worse.")

    def _table(self, r):
        t = self.ticker or "Stock"
        rows = [(f"{t} P/E", "stock", 1), ("S&P 500 P/E", "sp", 1), ("Russell 2000 P/E (profitable)", "r2k", 1),
                (f"{t} ÷ S&P 500", "rel_sp", 2), (f"{t} ÷ Russell 2000", "rel_r2k", 2)]
        grid.reset(self.table, [x[0] for x in rows], COLS)
        for i, (_lab, key, dp) in enumerate(rows):
            s5, s10 = X.summarize(r[key], 5), X.summarize(r[key], 10)
            x = lambda v, dp=dp: "–" if v is None else f"{v:,.{dp}f}x"
            pct = lambda v: "–" if v is None else f"{v:+.0%}"
            vals = [x(s5.get("now"))]
            for s in (s5, s10):
                vals += [x(s.get("median")), x(s.get("low")), x(s.get("high")), pct(s.get("vs_median"))]
            vals.append(f"{s10.get('n', 0)}/{s10.get('months', 0)}")
            for j, v in enumerate(vals):
                tip = ""
                if j in (4, 8):
                    rk = (s5 if j == 4 else s10).get("rank")
                    tip = f"Higher than {rk:.0%} of months in the window" if rk is not None else ""
                if j == 9:
                    tip = "Months with a meaningful ratio, out of the last ten years"
                self.table.setItem(i, j, grid.item(v, self.mono, theme.TEXT if j == 0 else None, tip=tip, bold=j == 0))
        theme.fit_columns(self.table)

    def _draw(self, *_):
        r = self.result
        if not r:
            return
        n = 12 * self.years.currentData() + 1
        keys = r["when"][-n:]
        labels = [k[:7] for k in keys]
        line = lambda key, name: MS.Series(key, "", name, "x", dict(zip(labels, (r[key][k] for k in keys))))
        pe = [(line("stock", self.ticker), theme.ACCENT), (line("sp", "S&P 500"), theme.BLUE),
              (line("r2k", "Russell 2000"), theme.AMBER)]
        vals = sorted(v for s, _ in pe for v in s.values.values() if v is not None)
        cap = max(50.0, 3 * vals[len(vals) // 2]) if vals else 50.0
        cut = sum(v is not None and v > cap for s, _ in pe for v in s.values.values())
        for s, _ in pe:
            s.values = {k: v if v is None or v <= cap else None for k, v in s.values.items()}
        self.cut_note.setText(f"{cut} month{'s' if cut != 1 else ''} above {cap:.0f}x left off the chart (still in the "
                              "table)." if cut else "")
        self.pe_plot.set_lines(labels, pe, "x")
        rel = [(line("rel_sp", "vs S&P 500"), theme.BLUE), (line("rel_r2k", "vs Russell 2000"), theme.AMBER)]
        self.rel_plot.set_lines(labels, rel, "x")

    def _hover(self, i):
        self.pe_plot.set_hover(i)
        self.rel_plot.set_hover(i)
