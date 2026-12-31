"""What every data source shares: search hits, series, errors, dates, and a careful HTTP call.

Keys are secrets. They are passed to the HTTP call separately from the visible parameters, and every
error message is built here without the URL (requests puts the full URL, key included, in its
exception text), then scrubbed of the key once more in case a server echoed it back.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone

TIMEOUT = 25


class SourceError(Exception):
    """A message that is safe to show: no URL, no key."""


class NeedKey(SourceError):
    pass


class Offline(SourceError):
    pass


@dataclass
class Hit:
    source: str
    id: str
    title: str
    units: str = ""
    frequency: str = ""
    notes: str = ""
    kind: str = "series"      # "table": a BEA table; pick a line before pinning

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Series:
    source: str
    id: str
    title: str
    units: str = ""
    frequency: str = ""
    notes: str = ""
    observations: list = field(default_factory=list)    # [(iso date, float)], oldest first
    fetched_at: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["observations"] = [list(o) for o in self.observations]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Series":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        s = cls(**known)
        s.observations = [(str(a), float(b)) for a, b in d.get("observations", [])]
        return s

    @property
    def latest(self):
        return self.observations[-1] if self.observations else None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def number(v):
    """'1,234.5' -> 1234.5; '.', '', '(NA)', 'W' and friends -> None."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


_Q = {"1": 1, "2": 4, "3": 7, "4": 10}


def period_date(p: str) -> str | None:
    """Every source's period spelling -> ISO date of the period's first day.
    2024-03-15, 2024-03, 2024M03, 2024Q1, 2024-Q1, 2024 (annual)."""
    p = str(p).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", p)
    if m:
        return p
    m = re.fullmatch(r"(\d{4})-?M?(\d{2})", p)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(1)}-{m.group(2)}-01"
    m = re.fullmatch(r"(\d{4})-?Q([1-4])", p)
    if m:
        return f"{m.group(1)}-{_Q[m.group(2)]:02d}-01"
    m = re.fullmatch(r"(\d{4})", p)
    if m:
        return f"{p}-01-01"
    return None


def offline() -> bool:
    return bool(os.environ.get("VALUEWORKBENCH_OFFLINE"))


def _scrub(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "•••")
    return re.sub(r"(api_key|apikey|key|UserID|registrationkey)=[^&\s]+", r"\1=•••", text, flags=re.I)


class Http:
    """requests.Session wrapper. `secret` params are merged into the request but never into a message."""

    def __init__(self, name: str, session=None):
        self.name = name
        self.session = session

    def _s(self):
        if self.session is None:
            import requests
            self.session = requests.Session()
            self.session.headers["User-Agent"] = "ValueWorkbench (desktop research app)"
        return self.session

    def call(self, method: str, url: str, params=None, secret=None, json_body=None, want="json"):
        if offline():
            raise Offline(f"{self.name}: offline (VALUEWORKBENCH_OFFLINE is set).")
        secret = {k: v for k, v in (secret or {}).items() if v}
        hidden = list(secret.values())
        try:
            if json_body is not None:
                body = dict(json_body, **secret)
                r = self._s().request(method, url, params=params, json=body, timeout=TIMEOUT)
            else:
                r = self._s().request(method, url, params=dict(params or {}, **secret), timeout=TIMEOUT)
        except Exception as e:  # noqa: BLE001  (never show str(e): it holds the URL with the key)
            kind = type(e).__name__
            raise SourceError(f"{self.name}: could not reach the server ({kind}).") from None
        status = getattr(r, "status_code", 200)
        if status in (401, 403):
            raise NeedKey(f"{self.name}: the server refused the request (HTTP {status}). "
                          "Check the key in Settings.") from None
        if status == 429:
            raise SourceError(f"{self.name}: too many requests today (HTTP 429). Try again later.")
        if status >= 400:
            detail = ""
            try:
                j = r.json()
                detail = str(j.get("error_message") or j.get("message") or j.get("error") or "")[:200]
            except Exception:  # noqa: BLE001
                pass
            raise SourceError(_scrub(f"{self.name}: HTTP {status}. {detail}".strip(), hidden))
        if want == "text":
            return r.text
        try:
            return r.json()
        except Exception:  # noqa: BLE001
            txt = _scrub((r.text or "")[:160], hidden)
            raise SourceError(f"{self.name}: unexpected reply ({txt or 'empty'}).") from None


class Client:
    """search(query) -> [Hit]; fetch(id) -> Series. `needs_key`: True, False, "optional", or "fetch"
    (searching works without one, downloading needs it)."""
    name = ""
    key_name = ""          # what the user signs up for
    signup = ""            # where (no clickable link: plain words)
    needs_key: bool | str = False

    def __init__(self, key: str = "", session=None):
        self.key = (key or "").strip()
        self.http = Http(self.name, session)

    def need_key(self, fetching: bool = False):
        if (self.needs_key is True or (fetching and self.needs_key == "fetch")) and not self.key:
            raise NeedKey(f"{self.name}: add a free {self.key_name} in Settings ({self.signup}).")

    def search(self, query: str) -> list[Hit]:
        raise NotImplementedError

    def fetch(self, sid: str) -> Series:
        raise NotImplementedError


SYNONYMS = [("cpi", "consumer price index"), ("ppi", "producer price index"), ("eci", "employment cost index"),
            ("jolts", "job openings"), ("pce", "personal consumption expenditures"), ("gdp", "gross domestic product"),
            ("payrolls", "nonfarm employment"), ("payroll", "nonfarm"), ("unemployment", "jobless"),
            ("wti", "west texas intermediate"), ("m3", "factory orders"), ("marts", "retail sales"),
            ("capex", "capital goods"), ("housing starts", "new residential construction"), ("ip", "industrial production")]


def matches(query: str, *texts: str) -> bool:
    """Every word of the query appears in the texts. Common abbreviations count both ways (CPI = consumer price
    index), so "consumer price index" finds a series titled CPI-U."""
    words = [w for w in re.split(r"\s+", query.lower().strip()) if w]
    hay = " ".join(t or "" for t in texts).lower()
    extra = []
    for short, long in SYNONYMS:
        if re.search(rf"\b{re.escape(short)}\b", hay):
            extra.append(long)
        if long in hay:
            extra.append(short)
    hay = hay + " " + " ".join(extra)
    return bool(words) and all(w in hay for w in words)


def years_back(n: int) -> list[int]:
    y = date.today().year
    return list(range(y - n + 1, y + 1))
