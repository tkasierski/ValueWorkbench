"""Has a new filing come out since you last touched your work on a company?

A reminder, never a verdict: a 10-Q filed after your Model was last saved doesn't make the Model wrong, it only
means you haven't looked at it with that 10-Q in hand. Only work you actually saved is compared (a page you never
saved can't be out of date), and each filing is compared with each piece of work on its own: once you save the
Model again after the 10-Q, the 10-Q stops nagging about the Model but can still point at an untouched Moat.

Pieces:
  * relevant(filing)      which filings matter and which work they touch (10-K/10-Q/20-F/40-F, 8-K items 2.02,
                          1.01, 2.01, 5.02, DEF 14A, 6-K)
  * stale_work(...)       pure logic: saved times + filings + what you marked reviewed -> Staleness or None
  * work_times(...)       when you last changed each piece of work (saves that only refreshed computed results or
                          the price, keys starting "_" / sync.AUTO, don't count)
  * cache helpers         the relevant filings per company, kept in <data folder>/cache/staleness.json with the
                          time each company was last checked, so SEC is asked at most once a day per name
  * fetch_filings(...)    reads SEC submissions through EdgarClient (its pacing, user agent and cache); with
                          VALUEWORKBENCH_OFFLINE=1 it only reads what is already cached
  * acked / ack(...)      "I've reviewed this filing", saved as the analysis "staleness_ack" so it syncs between the
                          PC and the browser version (assumptions table): {"acked": ["0000084839-26-000030", ...]}.
                          The list is only ever appended to, so edits on both devices merge into the union.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import data_dir

ACK = "staleness_ack"
CHECK_EVERY = 86400          # seconds: SEC is asked about a saved name at most once a day
RETRY_AFTER = 3600           # after a failed check (offline, SEC down) try again an hour later
KEEP = 60                    # relevant filings kept per company in the cache

# Work saved under these analysis names -> the tab it lives on and how it is called.
TAB_OF = {"buffett": "BUFFETT STYLE", "model": "MODEL", "where_to_care": "WHERE TO CARE",
          "reverse_dcf": "REVERSE DCF", "comps": "COMPS", "theoretical_loss": "THEORETICAL LOSS",
          "moat": "MOAT", "factors": "CRITICAL FACTORS", "management": "MANAGEMENT", "base_rates": "BASE RATES",
          "valuation_summary": "SUMMARY"}
LABEL = {"buffett": "Buffett Style", "model": "Model (DCF)", "where_to_care": "Where to Care",
         "reverse_dcf": "Reverse DCF", "comps": "Comps", "theoretical_loss": "Theoretical Loss",
         "moat": "Moat proof", "factors": "Critical Factors", "management": "Management",
         "base_rates": "Base Rates", "valuation_summary": "Summary"}

PERIODIC = ("buffett", "model", "where_to_care", "reverse_dcf", "comps", "theoretical_loss", "moat", "factors",
            "base_rates", "valuation_summary")
PERIODIC_FORMS = ("10-K", "10-Q", "20-F", "40-F")
ITEMS_8K = {"2.02": ("Results", ("where_to_care", "factors", "model")),
            "1.01": ("Material agreement", ("where_to_care", "factors", "model", "moat")),
            "2.01": ("Acquisition / disposition", ("where_to_care", "factors", "model", "moat", "buffett")),
            "5.02": ("Officer / director change", ("management",))}
CURRENT_REPORT = ("where_to_care", "factors", "model")      # 6-K, or an 8-K whose items SEC didn't list


def relevant(filing: dict) -> tuple[str, tuple[str, ...]] | None:
    """(short label, analyses it touches) for a filing that matters, else None."""
    form = str(filing.get("form") or "").strip().upper()
    base = form[:-2] if form.endswith("/A") else form
    if base in PERIODIC_FORMS:
        return form, PERIODIC
    if form == "DEF 14A":
        return form, ("management",)
    if form == "6-K":
        return form, CURRENT_REPORT
    if form == "8-K":
        raw = str(filing.get("items") or "")
        items = [i.strip() for i in raw.split(",") if i.strip()]
        if not items:
            return form, CURRENT_REPORT
        hit = [i for i in ITEMS_8K if i in items]
        if not hit:
            return None
        touched: list[str] = []
        for i in hit:
            touched += [a for a in ITEMS_8K[i][1] if a not in touched]
        return f"8-K {'/'.join(hit)}", tuple(touched)
    return None


@dataclass
class StaleFiling:
    label: str              # "10-Q", "8-K 2.02", "DEF 14A"
    form: str
    filed: str              # YYYY-MM-DD
    report: str             # period, when SEC gives one
    accn: str
    url: str
    index: str
    items: str
    affects: list[str]      # analysis names saved before this filing came out

    @property
    def what(self) -> str:
        names = {"2.02": "results", "1.01": "material agreement", "2.01": "acquisition / disposition",
                 "5.02": "officer / director change"}
        extra = ", ".join(names[i] for i in names if i in self.items) if self.form == "8-K" else ""
        per = f", period {self.report}" if self.report and self.form.removesuffix("/A") in PERIODIC_FORMS else ""
        return f"{self.label} filed {self.filed}{per}" + (f" ({extra})" if extra else "")


@dataclass
class Staleness:
    filings: list[StaleFiling] = field(default_factory=list)       # newest first
    data_behind: bool = False     # the SEC numbers in the app were fetched before the newest 10-K/10-Q

    @property
    def newest(self) -> StaleFiling:
        return self.filings[0]

    @property
    def affects(self) -> list[str]:
        out: list[str] = []
        for f in self.filings:
            out += [a for a in f.affects if a not in out]
        return out

    @property
    def headline(self) -> StaleFiling:
        """The one to name on the chip: the newest 10-K/10-Q/20-F/40-F if there is one (it touches the most
        work), else the newest filing."""
        return next((f for f in self.filings if f.form.removesuffix("/A") in PERIODIC_FORMS), self.newest)

    def marker(self) -> str:
        h = self.headline
        return "8-K" if h.form == "8-K" else h.label

    def summary(self) -> str:
        lines = ["New since you last saved this work (a reminder, not a verdict):"]
        for f in self.filings[:6]:
            lines.append(f"  {f.what}: {', '.join(LABEL.get(a, a) for a in f.affects)}")
        if len(self.filings) > 6:
            lines.append(f"  …and {len(self.filings) - 6} more")
        if self.data_behind:
            lines.append("The SEC numbers here were fetched before it: Refresh SEC to pull them in.")
        return "\n".join(lines)


def _day(stamp: str | None) -> str:
    return str(stamp or "")[:10]


def stale_work(saved: dict[str, str], filings: list[dict] | None, acked=(), facts_fetched: str | None = None
               ) -> Staleness | None:
    """saved: analysis -> last save (UTC ISO, as Store.saved_analyses). filings: SEC rows (form, filed, report,
    accn, items, url, index), any order. A filing counts for a piece of work when it was filed on a later day than
    that work was last saved (same day: assume you saw it). Returns None when nothing is new."""
    acked = set(acked or ())
    out = []
    for f in filings or []:
        rel = relevant(f)
        if rel is None or not f.get("accn") or f["accn"] in acked or not f.get("filed"):
            continue
        label, touches = rel
        filed = _day(f["filed"])
        affects = [a for a in touches if a in saved and _day(saved[a]) and _day(saved[a]) < filed]
        if not affects:
            continue
        out.append(StaleFiling(label, str(f.get("form", "")).upper(), filed, str(f.get("report") or ""), f["accn"],
                               f.get("url", ""), f.get("index", ""), str(f.get("items") or ""), affects))
    if not out:
        return None
    out.sort(key=lambda s: (s.filed, s.accn), reverse=True)
    periodic = [s.filed for s in out if s.form.removesuffix("/A") in PERIODIC_FORMS]
    behind = bool(facts_fetched and periodic and _day(facts_fetched) < max(periodic))
    return Staleness(out, behind)


# ----- what you marked reviewed (synced) -----
def acked(store, cik: str) -> list[str]:
    return list((store.load_assumptions(cik, ACK) or {}).get("acked", []))


def ack(store, cik: str, accns) -> None:
    """Mark filings reviewed. Appends only, so the two devices' lists merge into the union when synced."""
    have = acked(store, cik)
    new = [a for a in accns if a and a not in have]
    if new:
        store.save_assumptions(cik, ACK, {"acked": have + new})


def _yours(v):
    """A saved body without what the app fills in by itself (computed results, today's price): see sync.AUTO."""
    from .sync import AUTO
    if isinstance(v, dict):
        return {k: _yours(x) for k, x in v.items() if not str(k).startswith("_") and k not in AUTO}
    if isinstance(v, list):
        return [_yours(x) for x in v]
    return v


def work_times(store, cik: str) -> dict[str, str]:
    """analysis -> when you last changed it. Like Store.saved_analyses, but a save that only refreshed what the
    page computes (Buffett Style re-saves its result with the new price each time you open the company) doesn't
    count as touching the work."""
    names = tuple(TAB_OF)
    rows = store.db.execute(f"SELECT analysis, body, created_at FROM assumptions WHERE cik=? AND analysis IN "
                            f"({','.join('?' * len(names))}) ORDER BY analysis, created_at, id", (cik, *names))
    out: dict[str, str] = {}
    last: dict[str, object] = {}
    for analysis, body, at in rows:
        try:
            mine = _yours(json.loads(body))
        except ValueError:
            continue
        if analysis not in last or mine != last[analysis]:
            out[analysis] = at
        last[analysis] = mine
    return out


def for_company(store, cik: str, filings: list[dict] | None) -> Staleness | None:
    """Everything put together for one company from the store (work times, acks, facts fetch time)."""
    if not filings:
        return None
    fetch = store.latest_fetch(cik)
    return stale_work(work_times(store, cik), filings, acked(store, cik), fetch[1] if fetch else None)


# ----- cache of relevant filings per company (per device, not synced) -----
def cache_path() -> Path:
    p = data_dir() / "cache"
    p.mkdir(parents=True, exist_ok=True)
    return p / "staleness.json"


def load_cache() -> dict:
    try:
        raw = json.loads(cache_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(cache: dict) -> None:
    path = cache_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache), encoding="utf-8")
    os.replace(tmp, path)


def trim(filings: list[dict]) -> list[dict]:
    keep = ("form", "filed", "report", "accn", "items", "url", "index")
    rows = [{k: f.get(k, "") for k in keep} for f in filings or [] if relevant(f)]
    rows.sort(key=lambda f: f["filed"], reverse=True)
    return rows[:KEEP]


def record(cache: dict, cik: str, filings: list[dict] | None, ok: bool = True, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    entry = dict(cache.get(cik) or {})
    if ok:
        entry.update(filings=trim(filings or []), checked=now)
    entry["tried"] = now
    cache[cik] = entry
    return cache


def due(cache: dict, cik: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    e = cache.get(cik) or {}
    return now - float(e.get("checked") or 0) >= CHECK_EVERY and now - float(e.get("tried") or 0) >= RETRY_AFTER


def cached_filings(cache: dict, cik: str) -> list[dict]:
    return list((cache.get(cik) or {}).get("filings") or [])


def offline() -> bool:
    return bool(os.environ.get("VALUEWORKBENCH_OFFLINE"))


def fetch_filings(cik: str, user_agent: str, client=None) -> list[dict] | None:
    """Recent filings from SEC submissions (EdgarClient: its pacing, user agent and day-old cache). Offline, or
    without a user agent, only what the client already has on disk. None when nothing could be read."""
    from .edgar.client import EdgarClient, normalize_cik
    if client is None:
        try:
            client = EdgarClient(user_agent if user_agent and "@" in user_agent else "ValueWorkbench user@example.com")
        except Exception:
            return None
    if offline() or not (user_agent and "@" in user_agent):
        path = client.cache_dir / f"CIK{normalize_cik(cik)}.filings.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    try:
        return client.filings(cik, max_age_days=1)
    except Exception:
        return None
