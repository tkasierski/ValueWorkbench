"""Keeps your work the same on the PC app and the browser version.

The PC does the calling (the cloud can't reach into your house): it fetches what is new on the server,
merges it, then sends what is new here. Only your own work travels: assumptions, versions, notes, overrides,
mappings, news edits and library documents. SEC and Yahoo downloads don't: each side can fetch those itself.

Every save is a new row with a time stamp, so merging is mostly "add the rows the other side has". When the same
analysis was edited on both sides since the last sync, the two are merged field by field against the copy they
started from (merge3). A field changed on both sides takes the newer edit; long text keeps the lines of both.

This file has the merge and the calls. The server's half is web/sync_http.py; the app's timers are ui/syncer.py.
"""
from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .config import data_dir
from .store import Store, identity

PROTOCOL = 1
BATCH_ROWS = 500
BATCH_BYTES = 4_000_000
MAX_FILE = 100 * 1024 * 1024
OTHER = "From your other device:"
VERSIONED = {"buffett", "model", "moat", "where_to_care"}        # these pages list named versions
COLUMNS = {
    "assumptions": ("cik", "analysis", "body", "created_at"),
    "overrides": ("cik", "line_key", "period_label", "value", "note", "created_at"),
    "tag_map": ("cik", "concept", "line_key", "note", "created_at"),
    "notes": ("cik", "topic", "body", "created_at"),
    "news_edits": ("cik", "key", "body", "override", "threshold", "created_at"),
    "documents": ("cik", "path", "title", "kind", "source", "doc_date", "text", "added_at"),
    "deletions": ("tbl", "ident", "created_at"),
}
DOC_ID = ("cik", "title", "kind", "source", "added_at")
AUTO = ("updated", "price")
_MISSING = object()


# ----- merging two edits of the same thing -----
@dataclass
class Clash:
    fields: list = field(default_factory=list)       # changed on both sides; the newer one won


def merge3(base, old, new, clash: Clash | None = None, path: str = ""):
    """`old` and `new` were both edited from `base`; keep both edits, and the newer where they collide."""
    if old == new or old == base:
        return new
    if new == base:
        return old
    if isinstance(old, dict) and isinstance(new, dict):
        b = base if isinstance(base, dict) else {}
        out = {}
        for k in list(new) + [k for k in old if k not in new]:
            if k.startswith("_") or k in AUTO:                   # filled in by the app, not typed by you
                v = new.get(k, _MISSING)
            else:
                v = merge3(b.get(k, _MISSING), old.get(k, _MISSING), new.get(k, _MISSING), clash, f"{path}/{k}")
            if v is not _MISSING:
                out[k] = v
        return out
    if isinstance(old, list) and isinstance(new, list) and isinstance(base, list):
        n = len(base)
        if n == len(old) == len(new):
            return [merge3(x, y, z, clash, f"{path}/{i}") for i, (x, y, z) in enumerate(zip(base, old, new))]
        if not any(isinstance(x, (int, float)) for x in old + new):      # lists of entries, not number series
            if old[:n] == base:                                  # only added to: keep the additions
                return new + [x for x in old[n:] if x not in new]
            if new[:n] == base:
                return old + [x for x in new[n:] if x not in old]
    if clash is not None:
        clash.fields.append(path)
    if isinstance(old, str) and isinstance(new, str) and max(len(old), len(new)) > 60:
        extra = lost_lines(base if isinstance(base, str) else "", old, new)
        return new.rstrip() + f"\n\n{OTHER}\n" + "\n".join(extra) if extra else new
    return old if new is _MISSING else new


def lost_lines(base: str, old: str, new: str) -> list[str]:
    """Lines written in `old` that `new` doesn't have (lines that were already in `base` were deleted on purpose)."""
    have = {ln.strip() for ln in (base + "\n" + new).splitlines()} | {OTHER}
    return [ln for ln in old.splitlines() if ln.strip() and ln.strip() not in have]


def merge_notes(base: dict | None, old: dict, new: dict, clash: Clash | None = None) -> dict:
    """The NOTES tab stores a web page plus its plain text, so its text is merged by line."""
    base = base or {}
    if old.get("html") == base.get("html"):
        out = dict(new)
    elif new.get("html") == base.get("html"):
        out = dict(new, html=old.get("html", ""), text=old.get("text", ""), collapsed=old.get("collapsed", []))
    else:
        out = dict(new)
        cut = [str(d.get("text") or "").split("\nOpen questions:\n")[0] for d in (base, old, new)]
        extra = lost_lines(*cut)
        if extra:
            if clash is not None:
                clash.fields.append("notes")
            add = "".join(f"<p>{html.escape(x)}</p>" for x in [OTHER] + extra)
            page = out.get("html") or ""
            out["html"] = page.replace("</body>", add + "</body>") if "</body>" in page else page + add
            out["text"] = "\n".join([cut[2].rstrip(), "", OTHER] + extra)
    bq, oq, nq = ({q.get("text"): q for q in d.get("questions") or []} for d in (base, old, new))
    qs = []
    for t, q in list(nq.items()) + [(t, q) for t, q in oq.items() if t not in nq]:
        v = merge3(bq.get(t, _MISSING), oq.get(t, _MISSING), nq.get(t, _MISSING))
        if v is not _MISSING:
            qs.append(v)
    out["questions"] = qs
    return out


# ----- rows out, rows in -----
def prepare(store: Store):
    """News edits made before sync existed get a row of their own, once."""
    if store.meta("news_edits_ready"):
        return
    store.db.execute("INSERT INTO news_edits (cik, key, body, override, threshold, created_at) "
                     "SELECT cik, key, body, override, threshold, fetched_at FROM news_items n WHERE override IS NOT NULL "
                     "AND NOT EXISTS (SELECT 1 FROM news_edits e WHERE e.cik = n.cik AND e.key = n.key)")
    store.db.commit()
    store.set_meta("news_edits_ready", True)


def last_ids(store: Store) -> dict[str, int]:
    seq = dict(store.db.execute("SELECT name, seq FROM sqlite_sequence").fetchall())
    return {t: seq.get(t, 0) for t in COLUMNS}


def outgoing(store: Store, peer: str | None, since: dict) -> tuple[dict, dict, bool]:
    """Rows after `since` that didn't come from `peer` (None = all of them): (rows, new since, more to come)."""
    out, after, n, size = {}, {t: int(since.get(t, 0)) for t in COLUMNS}, 0, 0
    for t, cols in COLUMNS.items():
        top = store.db.execute(f"SELECT MAX(id) FROM {t}").fetchone()[0] or 0
        q = f"SELECT id, {', '.join(cols)} FROM {t} WHERE id > ?" + (" AND origin IS NOT ?" if peer else "")
        for r in store.db.execute(q + " ORDER BY id", (after[t], peer) if peer else (after[t],)):
            row = list(r[1:])
            if t == "documents":
                row[1] = re.split(r"[\\/]", row[1])[-1]           # just the file name: folders differ per device
            size += sum(len(x) for x in row if isinstance(x, str))
            out.setdefault(t, []).append(row)
            after[t], n = r[0], n + 1
            if n >= BATCH_ROWS or size >= BATCH_BYTES:
                return out, after, True
        after[t] = max(after[t], top)
    return out, after, False


@dataclass
class Merged:
    added: int = 0
    changed: set = field(default_factory=set)         # (cik, analysis or table) that now reads differently
    clashes: list = field(default_factory=list)       # (cik, analysis) edited on both sides


def merge(store: Store, rows: dict, companies: list, peer: str, seen: dict, full: bool = False) -> Merged:
    """Add `peer`'s rows. `seen` = the last row id of each table here that the peer already has."""
    out = Merged()
    _check(rows, companies)
    try:
        _merge(store, rows, companies, peer, seen, full, out)
        store.db.commit()
    except Exception:
        store.db.rollback()
        raise
    return out


def _check(rows: dict, companies: list):
    for t, rs in rows.items():
        if t not in COLUMNS or any(not isinstance(r, list) or len(r) != len(COLUMNS[t]) for r in rs):
            raise ValueError("The two copies of the app don't match. Update both.")
        if t != "deletions" and any(not re.fullmatch(r"\w{1,20}", str(r[0])) for r in rs):
            raise ValueError("Bad company id.")
    if any(len(c) != 4 for c in companies):
        raise ValueError("Bad company list.")


def _merge(store, rows, companies, peer, seen, full, out):
    db = store.db
    for cik, ticker, name, when in companies:
        cur = db.execute("INSERT INTO companies (cik, ticker, name, updated_at) VALUES (?,?,?,?) ON CONFLICT(cik) DO "
                         "UPDATE SET ticker=excluded.ticker, name=excluded.name, updated_at=excluded.updated_at "
                         "WHERE excluded.updated_at > updated_at", (cik, ticker, name, when))
        if cur.rowcount:
            out.changed.add((cik, "companies"))
    gone = set(db.execute("SELECT tbl, ident FROM deletions").fetchall())

    # assumptions: what each analysis said before, and whether both sides edited it
    theirs: dict[tuple, tuple] = {}
    before, ours, base = {}, {}, {}
    known: set[int] = set()                           # rows here the peer also sent: it has seen those
    new_rows = []
    for cik, analysis, body, when in rows.get("assumptions", []):
        if ("assumptions", identity(cik=cik, analysis=analysis, created_at=when, body=body)) in gone:
            continue
        dup = db.execute("SELECT id FROM assumptions WHERE cik=? AND analysis=? AND created_at=? AND body=?",
                         (cik, analysis, when, body)).fetchone()
        if dup:
            known.add(dup[0])
            continue
        new_rows.append((cik, analysis, body, when, peer))
        k = (cik, analysis)
        if not analysis.endswith(":version") and (k not in theirs or when >= theirs[k][0]):
            theirs[k] = (when, body)
    for k in theirs:
        for i, when, body, origin in db.execute("SELECT id, created_at, body, origin FROM assumptions WHERE cik=? AND "
                                                "analysis=? ORDER BY created_at DESC, id DESC", k):
            before.setdefault(k, body)
            shared = origin == peer or i in known or (not full and i <= int(seen.get("assumptions", 0)))
            if shared:
                base[k] = (when, body)
                break
            ours.setdefault(k, (when, body))
    db.executemany("INSERT INTO assumptions (cik, analysis, body, created_at, origin) VALUES (?,?,?,?,?)", new_rows)
    out.added += len(new_rows)
    for k in {(r[0], r[1]) for r in new_rows if r[1].endswith(":version")}:
        out.changed.add(k)
    for k, them in theirs.items():
        cik, analysis = k
        us = ours.get(k)
        if us and us[1] != them[1]:
            old, new = sorted((us, them), key=lambda x: x[0])
            b = json.loads(base[k][1]) if k in base else _untouched(analysis)
            o, n, clash = json.loads(old[1]), json.loads(new[1]), Clash()
            both = merge_notes(b, o, n, clash) if analysis == "notes" else merge3(b, o, n, clash)
            if both != n:
                _add(store, cik, analysis, both)
            if clash.fields:
                out.clashes.append(k)
                if analysis in VERSIONED:
                    _add(store, cik, analysis + ":version",
                         dict(o, _version_note="Kept by sync: the older of two edits made on both devices"))
                    out.changed.add((cik, analysis + ":version"))
        now = db.execute("SELECT body FROM assumptions WHERE cik=? AND analysis=? ORDER BY created_at DESC, id DESC "
                         "LIMIT 1", k).fetchone()[0]
        if now != before.get(k):
            out.changed.add(k)

    for t in ("overrides", "tag_map", "notes", "news_edits"):
        cols = COLUMNS[t]
        for r in rows.get(t, []):
            if db.execute(f"SELECT 1 FROM {t} WHERE " + " AND ".join(f"{c} IS ?" for c in cols), r).fetchone():
                continue
            db.execute(f"INSERT INTO {t} ({', '.join(cols)}, origin) VALUES ({','.join('?' * (len(cols) + 1))})",
                       (*r, peer))
            out.added += 1
            out.changed.add((r[0], t))
    for cik, key in {(r[0], r[1]) for r in rows.get("news_edits", [])}:
        body, ov, thr = db.execute("SELECT body, override, threshold FROM news_edits WHERE cik=? AND key=? "
                                   "ORDER BY created_at DESC, id DESC LIMIT 1", (cik, key)).fetchone()
        db.execute("INSERT INTO news_items (cik, key, body, override, threshold, fetched_at) VALUES (?,?,?,?,?,?) "
                   "ON CONFLICT(cik, key) DO UPDATE SET override=excluded.override, threshold=excluded.threshold",
                   (cik, key, body, ov, thr, store._stamp("news_edits", "0")))

    for r in rows.get("documents", []):
        d = dict(zip(COLUMNS["documents"], r))
        ident = {c: d[c] for c in DOC_ID}
        if ("documents", identity(**ident)) in gone or db.execute(
                "SELECT 1 FROM documents WHERE " + " AND ".join(f"{c} IS ?" for c in DOC_ID),
                [d[c] for c in DOC_ID]).fetchone():
            continue
        if d["source"] and re.match(r"https?://", d["source"]) and store.has_document_source(d["cik"], d["source"]):
            continue                                  # the same SEC filing, saved on each device
        d["path"] = str(_free_path(store, d["cik"], d["path"]))
        db.execute(f"INSERT INTO documents ({', '.join(d)}, origin) VALUES ({','.join('?' * (len(d) + 1))})",
                   (*d.values(), peer))
        out.added += 1
        out.changed.add((d["cik"], "documents"))

    for t, ident, when in rows.get("deletions", []):
        if t not in ("assumptions", "documents") or (t, ident) in gone:
            continue
        db.execute("INSERT INTO deletions (tbl, ident, created_at, origin) VALUES (?,?,?,?)", (t, ident, when, peer))
        want = json.loads(ident)
        if t == "documents" and re.match(r"https?://", want.get("source") or ""):
            cur = db.execute("DELETE FROM documents WHERE cik IS ? AND source IS ? AND added_at <= ?",
                             (want["cik"], want["source"], when))      # each device may have its own copy of a filing
            if cur.rowcount:
                out.changed.add((want["cik"], t))
            continue
        cols = DOC_ID if t == "documents" else ("cik", "analysis", "created_at")
        for i, *vals in db.execute(f"SELECT id, {', '.join(cols)}" + (", body" if t == "assumptions" else "")
                                   + f" FROM {t} WHERE " + " AND ".join(f"{c} IS ?" for c in cols),
                                   [want.get(c) for c in cols]).fetchall():
            names = cols + (("body",) if t == "assumptions" else ())
            if identity(**dict(zip(names, vals))) == ident:
                db.execute(f"DELETE FROM {t} WHERE id=?", (i,))
                out.changed.add((want["cik"], want.get("analysis", t)))


def _untouched(analysis: str) -> dict | None:
    """What a page saves by itself the first time it opens. With no shared copy to compare against, this is the
    starting point: defaults saved a minute ago must not beat work you did last week."""
    if analysis == "buffett":
        from .analysis.buffett import BuffettAssumptions
        return BuffettAssumptions().to_dict()
    return None


def _add(store, cik, analysis, body):
    store.db.execute("INSERT INTO assumptions (cik, analysis, body, created_at) VALUES (?,?,?,?)",
                     (cik, analysis, json.dumps(body, sort_keys=True),
                      store._stamp("assumptions", "cik=? AND analysis=?", (cik, analysis))))


# ----- library files -----
def doc_key(cik, title, kind, source, added_at) -> str:
    return hashlib.sha1(json.dumps([cik, title, kind, source, added_at]).encode()).hexdigest()


def _free_path(store, cik: str, name: str) -> Path:
    from .library import folder
    name = re.sub(r"[^\w.\- ()&,']", "_", re.split(r"[\\/]", str(name))[-1]).strip(". ")[-150:] or "file"
    p, n = folder(cik) / name, 1
    while p.exists() or store.db.execute("SELECT 1 FROM documents WHERE path=?", (str(p),)).fetchone():
        p = folder(cik) / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return p


def documents(store: Store) -> dict[str, Path]:
    """Every library document's file, by a key both devices agree on."""
    return {doc_key(*r[1:]): Path(r[0]) for r in
            store.db.execute(f"SELECT path, {', '.join(DOC_ID)} FROM documents").fetchall()}


def missing_files(store: Store) -> list[str]:
    return [k for k, p in documents(store).items() if not p.is_file()]


# ----- the PC's side of the conversation -----
class SyncError(Exception):
    """Something to tell the user, in plain words."""


def clean_address(text: str) -> str:
    """'myapp.up.railway.app/' -> 'https://myapp.up.railway.app'."""
    t = text.strip().rstrip("/")
    if not t:
        return ""
    if "://" not in t:
        t = "https://" + t
    u = urlparse(t)
    if not u.hostname:
        raise SyncError("That web address doesn't look right.")
    local = u.hostname in ("localhost", "127.0.0.1")
    if u.scheme != "https" and not (local and u.scheme == "http"):
        raise SyncError("The address has to start with https://")
    return f"{u.scheme}://{u.netloc}"


@dataclass
class Link:
    """This device's connection to the browser version (sync.json: kept out of the backups, it holds a key)."""
    url: str = ""
    token: str = ""
    device: str = ""
    last: str = ""                                    # when the last sync finished (UTC ISO)

    @staticmethod
    def path() -> Path:
        return data_dir() / "sync.json"

    @classmethod
    def load(cls) -> "Link":
        try:
            raw = json.loads(cls.path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        lk = cls(**{k: str(raw[k]) for k in cls.__dataclass_fields__ if k in raw})
        if not lk.device:
            lk.device = "pc-" + secrets.token_hex(6)
        return lk

    def save(self):
        tmp = self.path().with_suffix(".tmp")
        tmp.write_text(json.dumps(self.__dict__, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path())

    @property
    def on(self) -> bool:
        return bool(self.url and self.token)


class Client:
    """One sync, start to finish. `on_db(fn)` runs fn(store) wherever the database may be used."""

    def __init__(self, link: Link, on_db, patience: float = 90, session=None, stop=lambda: False):
        import requests
        self.link, self.on_db, self.patience, self.stop = link, on_db, patience, stop
        self.http = session or requests.Session()

    # ----- http -----
    def sign_in(self, password: str):
        r = self._send("POST", "/login", json_body={"password": password, "device": True}, auth=False)
        self.link.token = r.json()["token"]

    def _send(self, method: str, path: str, json_body=None, data=None, auth: bool = True, raw_json=None):
        """One call. A sleeping server takes up to a minute to wake, so 'not there yet' answers are retried."""
        import requests
        headers = {"User-Agent": "ValueWorkbench-sync"}
        if auth:
            headers["Authorization"] = "Bearer " + self.link.token
        if raw_json is not None:
            data = gzip.compress(json.dumps(raw_json).encode(), 5)
            headers.update({"Content-Type": "application/json", "Content-Encoding": "gzip"})
        end, pause = time.monotonic() + self.patience, 1.0
        while True:
            if self.stop():
                raise SyncError("Sync stopped.")
            body = data() if callable(data) else data
            try:
                left = max(3.0, end - time.monotonic())
                r = self.http.request(method, self.link.url + path, json=json_body, data=body, headers=headers,
                                      timeout=(min(15, left), min(60, left)), allow_redirects=False)
                why = f"The browser version answered with error {r.status_code}."
                if r.status_code < 300:
                    return r
                if r.status_code in (401, 429) or (r.status_code < 500 and r.status_code != 404):
                    raise SyncError(self._said(r) or why)
                if r.status_code == 404:
                    raise SyncError("There's no ValueWorkbench at that address.")
            except requests.exceptions.SSLError as e:
                raise SyncError("Couldn't make a secure connection to that address.") from e
            except requests.exceptions.RequestException:
                why = "Couldn't reach the browser version. Check the address and your internet."
            finally:
                if hasattr(body, "close"):
                    body.close()
            if time.monotonic() + pause > end:
                raise SyncError(why)
            time.sleep(pause)
            pause = min(pause * 1.6, 6)

    @staticmethod
    def _said(r) -> str:
        try:
            return str(r.json().get("error", ""))
        except (ValueError, AttributeError):
            return ""

    def _api(self, what: str, **body) -> dict:
        r = self._send("POST", "/api/sync/" + what, raw_json=dict(body, device=self.link.device, protocol=PROTOCOL))
        try:
            return r.json()
        except ValueError as e:
            raise SyncError("There's no ValueWorkbench at that address.") from e

    # ----- the sync -----
    def run(self, on_merged=lambda m: None) -> dict:
        """Fetch, merge, send, then copy library files. Returns counts for the status line."""
        self.on_db(prepare)
        st = self.on_db(lambda s: s.meta("sync", {})) or {}
        hello = self._api("start")
        server, seq = hello["server"], hello["seq"]
        pulled, pushed = st.get("pulled", {}), st.get("pushed", {})
        # Start over if this is a new server, or if either database was put back from a backup.
        full = (st.get("server") != server or st.get("round") != hello.get("round")
                or any(int(pulled.get(t, 0)) > int(seq.get(t, 0)) for t in COLUMNS))
        if full:
            pulled, pushed = {}, {}
        rows: dict[str, list] = {}
        companies, more, got = [], True, 0
        while more:
            r = self._api("pull", since=pulled, full=full)
            for t, rs in r["rows"].items():
                rows.setdefault(t, []).extend(rs)
                got += len(rs)
            pulled, more, companies = r["since"], r["more"], r["companies"]

        def take(store):
            m = merge(store, rows, companies, server, pushed, full)
            on_merged(m)
            return m
        merged = self.on_db(take)

        sent, more = 0, True
        while more:
            def pack(store, since=pushed):
                return (*outgoing(store, None if full else server, since), store.companies() if not since else
                        [c for c in store.companies() if c[3] > (st.get("companies") or "")])
            out, after, more, comps = self.on_db(pack)
            n = sum(len(v) for v in out.values())
            if n or comps:
                self._api("push", rows=out, companies=comps, seen=pulled, full=full)
            pushed, sent = after, sent + n
            if comps:
                st["companies"] = max(c[3] for c in comps)
        files, skipped = self._files()
        num = int(hello.get("round") or 0) + 1
        self._api("finish", round=num)
        self.on_db(lambda s: s.set_meta("sync", {"server": server, "round": num, "pulled": pulled, "pushed": pushed,
                                                 "companies": st.get("companies")}))
        from datetime import datetime, timezone
        self.link.last = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.link.save()
        return {"received": merged.added, "sent": sent, "files": files, "skipped": skipped,
                "clashes": merged.clashes, "changed": merged.changed}

    def _files(self) -> tuple[int, list[str]]:
        here = self.on_db(documents)
        there = self._api("missing")["missing"]
        done, skipped = 0, []
        for key in there:
            p = here.get(key)
            if p is None or not p.is_file():
                continue
            if p.stat().st_size > MAX_FILE:
                skipped.append(p.name)
                continue
            self._send("PUT", "/api/sync/file/" + key, data=lambda p=p: open(p, "rb"))
            done += 1
        for key, p in here.items():
            if p.is_file() or key in there:
                continue
            r = self._send("GET", "/api/sync/file/" + key)
            if r.status_code == 200:
                write_file(p, r.content)
                done += 1
        return done, skipped


def write_file(p: Path, raw: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".part")
    tmp.write_bytes(raw)
    tmp.replace(p)
