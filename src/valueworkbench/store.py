"""Local SQLite store: every pull, every fact, and every user override, with dates.

One file (workbench.db in the data folder). Raw facts are kept per fetch so a
number shown months ago can still be traced to exactly what SEC served then.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from .config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    cik TEXT PRIMARY KEY,
    ticker TEXT,
    name TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS fetches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    source TEXT NOT NULL,       -- e.g. 'sec-companyfacts'
    url TEXT,
    fetched_at TEXT NOT NULL,   -- when SEC served it (UTC)
    sha256 TEXT,
    UNIQUE (cik, source, sha256)
);
CREATE TABLE IF NOT EXISTS facts (
    fetch_id INTEGER NOT NULL REFERENCES fetches(id),
    taxonomy TEXT, tag TEXT, unit TEXT,
    start TEXT, "end" TEXT, val REAL,
    form TEXT, fy INTEGER, fp TEXT, filed TEXT, accn TEXT, frame TEXT
);
CREATE INDEX IF NOT EXISTS facts_by_tag ON facts (fetch_id, tag);
CREATE TABLE IF NOT EXISTS overrides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    line_key TEXT NOT NULL,
    period_label TEXT NOT NULL,
    value REAL,                 -- NULL = override removed
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS filing_rows (
    cik TEXT NOT NULL,
    accn TEXT, form TEXT, filed TEXT, statement TEXT, concept TEXT, label TEXT,
    standard_concept TEXT, parent_concept TEXT, "end" TEXT, ptype TEXT, value REAL,
    saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS filing_rows_by_cik ON filing_rows (cik, accn);
CREATE TABLE IF NOT EXISTS segment_facts (
    cik TEXT NOT NULL,
    accn TEXT, form TEXT, filed TEXT, axis TEXT, member TEXT, member_label TEXT, concept TEXT,
    start TEXT, "end" TEXT, ptype TEXT, value REAL, decimals REAL,
    saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS segment_facts_by_cik ON segment_facts (cik, axis);
CREATE TABLE IF NOT EXISTS tag_map (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    concept TEXT NOT NULL,      -- e.g. msft_DepreciationAmortizationAndOther
    line_key TEXT,              -- NULL = mapping removed
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assumptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    analysis TEXT NOT NULL,     -- e.g. 'buffett'
    body TEXT NOT NULL,         -- JSON; every save is kept, latest wins
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    path TEXT NOT NULL,         -- file in the library folder
    title TEXT NOT NULL,
    kind TEXT,                  -- 'file', '10-K', '8-K Ex 99.1', ...
    source TEXT,                -- URL it came from, if any
    doc_date TEXT,
    text TEXT,                  -- extracted text, for search
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_items (
    cik TEXT NOT NULL,
    key TEXT NOT NULL,          -- dedupe key (normalised headline, or the 8-K URL)
    body TEXT NOT NULL,         -- JSON: title, url, date, sources, summary, kind, items
    override TEXT,              -- JSON: his zone / size / unit / factor / verdict
    threshold REAL,             -- materiality in force when he last edited it
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (cik, key)
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    topic TEXT NOT NULL,        -- e.g. 'journal', 'moat', 'critical-factor'
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL,
    key TEXT NOT NULL,          -- news_items.key
    body TEXT NOT NULL,         -- the item itself, so another device can show it
    override TEXT,              -- NULL = edit removed
    threshold REAL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deletions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tbl TEXT NOT NULL,
    ident TEXT NOT NULL,        -- JSON of the columns that identify the deleted row
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS deletions_by_ident ON deletions (tbl, ident);
CREATE TABLE IF NOT EXISTS sync_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS assumptions_by_key ON assumptions (cik, analysis, created_at);
"""

# Your own work, as opposed to downloads: the tables sync.py shares between the PC and the browser version.
# Each row carries its origin (the device it came from; NULL = made here). Rows from two devices land in any
# order, so "latest" always means the latest created_at, never the highest id.
WORK_TABLES = ("assumptions", "overrides", "tag_map", "notes", "news_edits", "documents", "deletions")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def identity(**columns) -> str:
    """How two devices recognise the same version or document (used when one of them is deleted)."""
    import hashlib
    import json
    if columns.get("body") is not None:
        columns["body"] = hashlib.sha1(columns["body"].encode()).hexdigest()
    return json.dumps(columns, sort_keys=True)


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "workbench.db")
        self.db = sqlite3.connect(self.path, timeout=20)
        self.db.executescript(SCHEMA)
        for t in WORK_TABLES:
            if "origin" not in {r[1] for r in self.db.execute(f"PRAGMA table_info({t})")}:
                try:
                    self.db.execute(f"ALTER TABLE {t} ADD COLUMN origin TEXT")
                except sqlite3.OperationalError:      # a loading thread's connection got there first
                    pass
        self.listeners = []          # called after each save of your work (the "Saved" indicator)

    def close(self):
        self.db.close()

    def _stamp(self, table: str, where: str = "", args: tuple = ()) -> str:
        """Now, but always later than what this row replaces, even if another device's clock runs ahead."""
        now = datetime.now(timezone.utc)
        last = self.db.execute(f"SELECT MAX(created_at) FROM {table}" + (f" WHERE {where}" if where else ""),
                               args).fetchone()[0]
        if last:
            try:
                t = datetime.fromisoformat(last.replace("Z", "+00:00"))
                now = max(now, (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) + timedelta(milliseconds=1))
            except ValueError:
                pass
        return now.isoformat(timespec="milliseconds")

    def meta(self, key: str, default=None):
        import json
        row = self.db.execute("SELECT value FROM sync_meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key: str, value):
        import json
        self.db.execute("INSERT INTO sync_meta (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET "
                        "value=excluded.value", (key, json.dumps(value)))
        self.db.commit()

    def upsert_company(self, cik: str, ticker: str, name: str):
        self.db.execute(
            "INSERT INTO companies (cik, ticker, name, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(cik) DO UPDATE SET ticker=excluded.ticker, name=excluded.name, updated_at=excluded.updated_at",
            (cik, ticker, name, _now()),
        )
        self.db.commit()

    def adopt(self, old: str, new: str):
        """A company got a new CIK: carry your work on it over. Only where the new CIK has none yet, and the old rows
        stay. Time stamps are kept, so two synced devices doing this end up with the same rows."""
        done = 0
        for (analysis,) in self.db.execute("SELECT DISTINCT analysis FROM assumptions WHERE cik=?", (old,)).fetchall():
            if not self.db.execute("SELECT 1 FROM assumptions WHERE cik=? AND analysis=?", (new, analysis)).fetchone():
                done += self.db.execute(
                    "INSERT INTO assumptions (cik, analysis, body, created_at) SELECT ?, analysis, body, created_at "
                    "FROM assumptions WHERE cik=? AND analysis=? ORDER BY id", (new, old, analysis)).rowcount
        for table, cols in (("overrides", "line_key, period_label, value, note, created_at"),
                            ("tag_map", "concept, line_key, note, created_at"), ("notes", "topic, body, created_at"),
                            ("documents", "path, title, kind, source, doc_date, text, added_at")):
            if not self.db.execute(f"SELECT 1 FROM {table} WHERE cik=?", (new,)).fetchone():
                done += self.db.execute(f"INSERT INTO {table} (cik, {cols}) SELECT ?, {cols} FROM {table} WHERE cik=? "
                                        "ORDER BY id", (new, old)).rowcount
        self.db.commit()
        if done and (self.load_assumptions(old, "watch") or {}).get("saved"):
            self.save_assumptions(old, "watch", {"saved": False})        # one line in Names, not two

    def save_facts(self, cik: str, facts: pd.DataFrame, fetched_at: str, url: str, sha256: str,
                   source: str = "sec-companyfacts") -> int:
        """Store a fetch and its facts. Re-saving identical content is a no-op."""
        row = self.db.execute("SELECT id FROM fetches WHERE cik=? AND source=? AND sha256=?",
                              (cik, source, sha256)).fetchone()
        if row:
            return row[0]
        cur = self.db.execute("INSERT INTO fetches (cik, source, url, fetched_at, sha256) VALUES (?,?,?,?,?)",
                              (cik, source, url, fetched_at, sha256))
        fetch_id = cur.lastrowid

        def iso(v):
            return None if pd.isna(v) else pd.Timestamp(v).date().isoformat()

        records = [
            (fetch_id, r.taxonomy, r.tag, r.unit, iso(r.start), iso(r.end), r.val, r.form,
             None if pd.isna(r.fy) else int(r.fy), r.fp, iso(r.filed), r.accn, r.frame)
            for r in facts.itertuples(index=False)
        ]
        self.db.executemany("INSERT INTO facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", records)
        self.db.commit()
        return fetch_id

    def latest_fetch(self, cik: str, source: str = "sec-companyfacts") -> tuple[int, str] | None:
        return self.db.execute(
            "SELECT id, fetched_at FROM fetches WHERE cik=? AND source=? ORDER BY fetched_at DESC, id DESC LIMIT 1",
            (cik, source)).fetchone()

    def set_override(self, cik: str, line_key: str, period_label: str, value: float | None, note: str = ""):
        self.db.execute(
            "INSERT INTO overrides (cik, line_key, period_label, value, note, created_at) VALUES (?,?,?,?,?,?)",
            (cik, line_key, period_label, value, note, self._stamp("overrides", "cik=?", (cik,))))
        self.db.commit()
        self._notify()

    def current_overrides(self, cik: str) -> dict[tuple[str, str], tuple[float, str, str]]:
        """Latest override per (line, period); removed ones (value NULL) are dropped. History stays in the table."""
        rows = self.db.execute(
            "SELECT line_key, period_label, value, note, created_at FROM overrides WHERE cik=? "
            "ORDER BY created_at, id", (cik,)
        ).fetchall()
        out = {}
        for key, period, value, note, created in rows:
            if value is None:
                out.pop((key, period), None)
            else:
                out[(key, period)] = (value, note, created)
        return out

    # ----- filing-level statement rows -----
    def known_accns(self, cik: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT DISTINCT accn FROM filing_rows WHERE cik=?", (cik,))}

    def save_filing_rows(self, cik: str, rows: pd.DataFrame):
        if rows is None or rows.empty:
            return
        now = _now()
        recs = [(cik, r.accn, r.form, r.filed, r.statement, r.concept, r.label, r.standard_concept,
                 r.parent_concept, r.end, r.ptype, None if pd.isna(r.value) else float(r.value), now)
                for r in rows.itertuples(index=False)]
        self.db.executemany("INSERT INTO filing_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", recs)
        self.db.commit()

    def filing_rows(self, cik: str) -> pd.DataFrame:
        from .edgar.filings import ROW_COLUMNS
        df = pd.read_sql_query(
            "SELECT accn, form, filed, statement, concept, label, standard_concept, parent_concept, \"end\", ptype, value "
            "FROM filing_rows WHERE cik=? AND statement <> '' AND value IS NOT NULL", self.db, params=(cik,))
        return df[ROW_COLUMNS] if not df.empty else pd.DataFrame(columns=ROW_COLUMNS)

    # ----- segments -----
    def segment_accns(self, cik: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT DISTINCT accn FROM segment_facts WHERE cik=?", (cik,))}

    def save_segment_rows(self, cik: str, rows: pd.DataFrame):
        if rows is None or rows.empty:
            return
        now = _now()
        recs = [(cik, r.accn, r.form, r.filed, r.axis, r.member, r.member_label, r.concept, r.start, r.end,
                 r.ptype, None if pd.isna(r.value) else float(r.value), float(r.decimals), now)
                for r in rows.itertuples(index=False)]
        self.db.executemany("INSERT INTO segment_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", recs)
        self.db.commit()

    def segment_rows(self, cik: str) -> pd.DataFrame:
        from .edgar.segments import SEG_COLUMNS
        df = pd.read_sql_query(
            "SELECT accn, form, filed, axis, member, member_label, concept, start, \"end\", ptype, value, decimals "
            "FROM segment_facts WHERE cik=? AND axis <> '' AND value IS NOT NULL", self.db, params=(cik,))
        return df[SEG_COLUMNS] if not df.empty else pd.DataFrame(columns=SEG_COLUMNS)

    # ----- your per-company tag mappings -----
    def set_tag_map(self, cik: str, concept: str, line_key: str | None, note: str = ""):
        self.db.execute("INSERT INTO tag_map (cik, concept, line_key, note, created_at) VALUES (?,?,?,?,?)",
                        (cik, concept, line_key, note, self._stamp("tag_map", "cik=?", (cik,))))
        self.db.commit()
        self._notify()

    def tag_map(self, cik: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for concept, key in self.db.execute("SELECT concept, line_key FROM tag_map WHERE cik=? "
                                            "ORDER BY created_at, id", (cik,)):
            if key is None:
                out.pop(concept, None)
            else:
                out[concept] = key
        return out

    # ----- analysis assumptions (history kept) -----
    def save_assumptions(self, cik: str, analysis: str, body: dict):
        import json
        last = self.load_assumptions(cik, analysis)
        if last == body:
            return
        self.db.execute("INSERT INTO assumptions (cik, analysis, body, created_at) VALUES (?,?,?,?)",
                        (cik, analysis, json.dumps(body, sort_keys=True),
                         self._stamp("assumptions", "cik=? AND analysis=?", (cik, analysis))))
        self.db.commit()
        self._notify()

    def _notify(self):
        for fn in list(getattr(self, "listeners", [])):
            try:
                fn()
            except Exception:
                pass

    def save_version(self, cik: str, analysis: str, body: dict, note: str):
        """A named snapshot of your choices (kept alongside the running history)."""
        import json
        snap = dict(body, _version_note=note or "Saved version")
        self.db.execute("INSERT INTO assumptions (cik, analysis, body, created_at) VALUES (?,?,?,?)",
                        (cik, analysis + ":version", json.dumps(snap, sort_keys=True),
                         self._stamp("assumptions", "cik=? AND analysis=?", (cik, analysis + ":version"))))
        self.db.commit()
        self._notify()

    def versions(self, cik: str, analysis: str) -> list[tuple[str, str, dict]]:
        """Your saved versions plus the last state of each day you worked on it, newest first.

        Returns (kind, created_at, body) with kind "saved" or "auto". Each body carries
        "_version_ids" (the assumptions row ids that make up that entry, for delete_version) and
        the entry holding the current working copy carries "_current": True.
        """
        import json
        out = []
        for i, c, b in self.db.execute(
                "SELECT id, created_at, body FROM assumptions WHERE cik=? AND analysis=? "
                "ORDER BY created_at DESC, id DESC", (cik, analysis + ":version")):
            out.append(("saved", c, dict(json.loads(b), _version_ids=[i])))
        days: dict[str, tuple] = {}
        latest = None
        for i, c, b in self.db.execute("SELECT id, created_at, body FROM assumptions WHERE cik=? AND analysis=? "
                                       "ORDER BY created_at DESC, id DESC", (cik, analysis)):
            latest = i if latest is None else latest
            day = c[:10]
            if day not in days:
                days[day] = (c, json.loads(b), [i])
            else:
                days[day][2].append(i)          # earlier states that day: hidden, removed with the entry
        for c, body, ids in days.values():
            body = dict(body, _version_ids=ids)
            if latest in ids:
                body["_current"] = True
            out.append(("auto", c, body))
        return sorted(out, key=lambda x: x[1], reverse=True)

    def delete_version(self, cik: str, analysis: str, version_id: int) -> bool:
        """Delete one past version: the single assumptions row with this id (a named version or a
        past auto-saved state of this company's analysis). The current working copy (the latest
        state, which load_assumptions returns) is never deleted. Returns True if a row went."""
        latest = self.db.execute("SELECT id FROM assumptions WHERE cik=? AND analysis=? "
                                 "ORDER BY created_at DESC, id DESC LIMIT 1", (cik, analysis)).fetchone()
        if latest is not None and int(version_id) == latest[0]:
            return False
        row = self.db.execute("SELECT analysis, created_at, body FROM assumptions WHERE id=? AND cik=? "
                              "AND analysis IN (?, ?)", (int(version_id), cik, analysis, analysis + ":version")).fetchone()
        if row:
            self._bury("assumptions", identity(cik=cik, analysis=row[0], created_at=row[1], body=row[2]))
        cur = self.db.execute("DELETE FROM assumptions WHERE id=? AND cik=? AND analysis IN (?, ?)",
                              (int(version_id), cik, analysis, analysis + ":version"))
        self.db.commit()
        return bool(cur.rowcount)

    def _bury(self, table: str, ident: str):
        """Remember a deletion, so a synced copy on another device goes too (and doesn't come back)."""
        self.db.execute("INSERT INTO deletions (tbl, ident, created_at) VALUES (?,?,?)", (table, ident, _now()))

    def load_assumptions(self, cik: str, analysis: str) -> dict | None:
        import json
        row = self.db.execute("SELECT body FROM assumptions WHERE cik=? AND analysis=? "
                              "ORDER BY created_at DESC, id DESC LIMIT 1", (cik, analysis)).fetchone()
        return json.loads(row[0]) if row else None

    def saved_analyses(self, cik: str) -> dict[str, str]:
        """Each analysis saved for this company -> when its latest save happened (UTC ISO)."""
        rows = self.db.execute("SELECT analysis, MAX(created_at) FROM assumptions WHERE cik=? AND analysis NOT LIKE "
                               "'%:version' GROUP BY analysis", (cik,)).fetchall()
        return {a: t for a, t in rows}

    def companies(self) -> list[tuple[str, str, str, str]]:
        """Every company you've opened: (cik, ticker, name, last opened), most recent first."""
        return self.db.execute("SELECT cik, ticker, name, updated_at FROM companies ORDER BY updated_at DESC").fetchall()

    def add_note(self, cik: str, topic: str, body: str):
        self.db.execute("INSERT INTO notes (cik, topic, body, created_at) VALUES (?,?,?,?)",
                        (cik, topic, body, self._stamp("notes", "cik=?", (cik,))))
        self.db.commit()
        self._notify()

    def notes(self, cik: str, topic: str | None = None) -> list[tuple[str, str, str]]:
        q = "SELECT topic, body, created_at FROM notes WHERE cik=?"
        args: list = [cik]
        if topic:
            q += " AND topic=?"
            args.append(topic)
        return self.db.execute(q + " ORDER BY created_at, id", args).fetchall()

    # ----- documents library -----
    def add_document(self, cik: str, path: str, title: str, kind: str, source: str, doc_date: str, text: str) -> int:
        cur = self.db.execute(
            "INSERT INTO documents (cik, path, title, kind, source, doc_date, text, added_at) VALUES (?,?,?,?,?,?,?,?)",
            (cik, path, title, kind, source, doc_date, text, _now()))
        self.db.commit()
        self._notify()
        return cur.lastrowid

    def documents(self, cik: str, query: str = "") -> list[dict]:
        q = "SELECT id, path, title, kind, source, doc_date, added_at, text FROM documents WHERE cik = ?"
        args = [cik]
        if query.strip():
            q += " AND (lower(title) LIKE ? OR lower(text) LIKE ?)"
            like = f"%{query.strip().lower()}%"
            args += [like, like]
        rows = self.db.execute(q + " ORDER BY coalesce(doc_date, added_at) DESC", args).fetchall()
        keys = ["id", "path", "title", "kind", "source", "doc_date", "added_at", "text"]
        return [dict(zip(keys, r)) for r in rows]

    def remove_document(self, doc_id: int):
        row = self.db.execute("SELECT cik, title, kind, source, added_at FROM documents WHERE id = ?",
                              (doc_id,)).fetchone()
        if row:
            self._bury("documents", identity(**dict(zip(("cik", "title", "kind", "source", "added_at"), row))))
        self.db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        self.db.commit()
        self._notify()

    def has_document_source(self, cik: str, source: str) -> bool:
        return self.db.execute("SELECT 1 FROM documents WHERE cik = ? AND source = ?", (cik, source)).fetchone() is not None

    # ----- news -----
    def save_news(self, cik: str, items: list[dict]):
        import json
        for it in items:
            self.db.execute(
                "INSERT INTO news_items (cik, key, body, fetched_at) VALUES (?,?,?,?) "
                "ON CONFLICT(cik, key) DO UPDATE SET body = excluded.body",
                (cik, it["key"], json.dumps(it), _now()))
        self.db.commit()

    def news(self, cik: str) -> tuple[list[dict], dict]:
        """(items newest first, {key: override})."""
        import json
        rows = self.db.execute("SELECT body, override, threshold FROM news_items WHERE cik = ?", (cik,)).fetchall()
        items, ovs = [], {}
        for body, ov, thr in rows:
            it = json.loads(body)
            items.append(it)
            if ov:
                ovs[it["key"]] = dict(json.loads(ov), threshold=thr)
        items.sort(key=lambda x: x.get("date") or "", reverse=True)
        return items, ovs

    def set_news_override(self, cik: str, key: str, override: dict | None, threshold: float | None):
        import json
        ov = {k: v for k, v in (override or {}).items() if k != "threshold"}
        item = self.db.execute("SELECT body FROM news_items WHERE cik = ? AND key = ?", (cik, key)).fetchone()
        if item is None:
            return
        body = json.dumps(ov) if ov else None
        self.db.execute("UPDATE news_items SET override = ?, threshold = ? WHERE cik = ? AND key = ?",
                        (body, threshold, cik, key))
        self.db.execute("INSERT INTO news_edits (cik, key, body, override, threshold, created_at) VALUES (?,?,?,?,?,?)",
                        (cik, key, item[0], body, threshold,
                         self._stamp("news_edits", "cik=? AND key=?", (cik, key))))
        self.db.commit()
        self._notify()
