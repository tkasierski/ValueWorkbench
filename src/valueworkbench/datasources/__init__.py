"""DATA mode: free industry and macro series (FRED, BLS, BEA, Census, EIA).

Search asks the sources live; only series you pin are downloaded. What you pin, and which companies
and Critical Factors each is linked to, is your work: it is saved as one assumptions row
("_global", "data_series") and syncs between the PC app and the browser version like everything else.
The downloaded values are a cache (data folder/cache/series), never synced: each device refetches.

Pinned body: {"pinned": [{"source", "id", "title", "units", "frequency", "added_at",
                          "links": {"ciks": [...], "factors": [{"cik", "factor"}]}}]}
"""
from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone

from ..config import data_dir, load_data_keys
from .base import Client, Hit, NeedKey, Offline, Series, SourceError, now_iso
from .bea import Bea
from .bls import Bls
from .census import Census
from .eia import Eia
from .fred import Fred

SOURCES: dict[str, type[Client]] = {"fred": Fred, "bls": Bls, "bea": Bea, "census": Census, "eia": Eia}
LABELS = {"fred": "FRED", "bls": "BLS", "bea": "BEA", "census": "Census", "eia": "EIA"}
ANALYSIS = "data_series"
CACHE_HOURS = 12

__all__ = ["SOURCES", "LABELS", "Hit", "Series", "SourceError", "NeedKey", "Offline", "client", "search",
           "fetch", "cached", "add_pin", "remove_pin", "link", "unlink", "linked_to", "yoy", "key_status"]


def client(source: str, keys: dict | None = None, session=None) -> Client:
    keys = load_data_keys() if keys is None else keys
    return SOURCES[source](keys.get(source, ""), session)


def key_status(keys: dict | None = None) -> list[tuple[str, str]]:
    """[(source label, plain-words status)] for the window's key note. Never shows a key."""
    keys = load_data_keys() if keys is None else keys
    out = []
    for s, cls in SOURCES.items():
        if keys.get(s):
            out.append((LABELS[s], "key set"))
        elif cls.needs_key is True:
            out.append((LABELS[s], f"needs a free {cls.key_name}: {cls.signup}"))
        elif cls.needs_key == "fetch":
            out.append((LABELS[s], f"search works without a key; downloading needs a free {cls.key_name}: {cls.signup}"))
        else:
            out.append((LABELS[s], "works without a key; " + cls.key_name))
    return out


def search(query: str, sources=None, keys: dict | None = None, session=None) -> tuple[list[Hit], list[str]]:
    """Ask each source; a source that fails (no key, offline) adds a message instead of stopping the rest."""
    keys = load_data_keys() if keys is None else keys
    hits, errors = [], []
    for s in sources or list(SOURCES):
        try:
            hits.extend(client(s, keys, session).search(query))
        except SourceError as e:
            errors.append(str(e))
    return hits, errors


# ----- cache of downloaded observations (not synced) -----
def _cache_path(source: str, sid: str):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)[:80]
    h = hashlib.sha1(sid.encode()).hexdigest()[:8]
    d = data_dir() / "cache" / "series" / source
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{safe}-{h}.json"


def cached(source: str, sid: str) -> Series | None:
    p = _cache_path(source, sid)
    try:
        return Series.from_dict(json.loads(p.read_text(encoding="utf-8"))) if p.exists() else None
    except Exception:  # noqa: BLE001
        return None


def fetch(source: str, sid: str, keys: dict | None = None, refresh: bool = False, session=None) -> Series:
    """Cached copy when fresh; otherwise download. A failed download falls back to the last good copy
    (and still raises when there is none)."""
    old = cached(source, sid)
    if old and not refresh:
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(old.fetched_at)
            if age.total_seconds() < CACHE_HOURS * 3600:
                return old
        except ValueError:
            pass
    try:
        s = client(source, keys, session).fetch(sid)
    except SourceError:
        if old:
            return old
        raise
    s.fetched_at = s.fetched_at or now_iso()
    _cache_path(source, sid).write_text(json.dumps(s.to_dict()), encoding="utf-8")
    return s


# ----- the pinned list (your work; synced) -----
def pins(body: dict | None) -> list[dict]:
    return [dict(p, links={"ciks": list((p.get("links") or {}).get("ciks", [])),
                           "factors": [dict(f) for f in (p.get("links") or {}).get("factors", [])]})
            for p in (body or {}).get("pinned", []) if p.get("source") and p.get("id")]


def _find(lst, source, sid):
    return next((p for p in lst if p["source"] == source and p["id"] == sid), None)


def add_pin(body: dict | None, hit, cik: str | None = None) -> dict:
    """Pin a hit (Hit or Series); links it to `cik` when given. Pinning twice keeps one copy."""
    lst = pins(body)
    p = _find(lst, hit.source, hit.id)
    if p is None:
        p = {"source": hit.source, "id": hit.id, "title": hit.title, "units": hit.units,
             "frequency": hit.frequency, "added_at": date.today().isoformat(), "links": {"ciks": [], "factors": []}}
        lst.append(p)
    if cik and cik not in p["links"]["ciks"]:
        p["links"]["ciks"].append(cik)
    return {"pinned": lst}


def update_meta(body: dict | None, s: Series) -> dict:
    """After a download: keep the pin's title/units/frequency in line with what the source says."""
    lst = pins(body)
    p = _find(lst, s.source, s.id)
    if p is not None:
        for k in ("title", "units", "frequency"):
            v = getattr(s, k)
            if v and not (k == "title" and v == s.id and p.get(k)):     # a bare ID never replaces a real title
                p[k] = v
    return {"pinned": lst}


def remove_pin(body: dict | None, source: str, sid: str) -> dict:
    return {"pinned": [p for p in pins(body) if not (p["source"] == source and p["id"] == sid)]}


def link(body: dict | None, source: str, sid: str, cik: str, factor: str | None = None) -> dict:
    lst = pins(body)
    p = _find(lst, source, sid)
    if p is not None:
        if cik not in p["links"]["ciks"]:
            p["links"]["ciks"].append(cik)
        if factor:
            f = {"cik": cik, "factor": factor}
            if f not in p["links"]["factors"]:
                p["links"]["factors"].append(f)
    return {"pinned": lst}


def unlink(body: dict | None, source: str, sid: str, cik: str) -> dict:
    """Drop this company and its factor links from one series."""
    lst = pins(body)
    p = _find(lst, source, sid)
    if p is not None:
        p["links"]["ciks"] = [c for c in p["links"]["ciks"] if c != cik]
        p["links"]["factors"] = [f for f in p["links"]["factors"] if f.get("cik") != cik]
    return {"pinned": lst}


def linked_to(body: dict | None, cik: str) -> list[dict]:
    return [p for p in pins(body) if cik in p["links"]["ciks"] or any(f.get("cik") == cik for f in p["links"]["factors"])]


def factor_titles(factors_body: dict | None) -> list[str]:
    """Critical Factors (saved "factors" body) -> the factor texts, critical (top 3 by T, or pinned) first."""
    items = [f for f in (factors_body or {}).get("factors", []) if (f.get("text") or "").strip()]

    def t(f):
        try:
            return sum(int(f.get(k) or 0) for k in ("E", "P", "I", "C"))
        except (TypeError, ValueError):
            return 0
    ranked = sorted(items, key=lambda f: (not f.get("pinned"), -t(f)))
    return [f["text"].strip() for f in ranked]


# ----- arithmetic -----
def yoy(obs: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Change vs the value a year earlier. Monthly/quarterly/annual match the same date last year;
    daily and weekly use the last value on or before that date, if it is within 10 days."""
    if not obs:
        return []
    dates = [date.fromisoformat(d) for d, _ in obs]
    vals = [v for _, v in obs]
    by = {d: v for d, v in zip(dates, vals)}
    out = []
    for d, v in zip(dates, vals):
        try:
            back = d.replace(year=d.year - 1)
        except ValueError:                     # 29 Feb
            back = d.replace(year=d.year - 1, day=28)
        prev = by.get(back)
        if prev is None:
            i = bisect_right(dates, back) - 1
            if i >= 0 and (back - dates[i]) <= timedelta(days=10):
                prev = vals[i]
        if prev not in (None, 0):
            out.append((d.isoformat(), v / prev - 1))
    return out


def since(obs, years: int | None):
    if not years or not obs:
        return list(obs)
    end = date.fromisoformat(obs[-1][0])
    cut = end.replace(year=end.year - years, day=min(end.day, 28)).isoformat()
    return [o for o in obs if o[0] >= cut]
