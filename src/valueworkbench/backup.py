"""Automatic backups of everything you've typed into the app.

What is backed up (into <backup folder>/ValueWorkbench-backup/):
  db/workbench-YYYY-MM-DD.db   a consistent copy of the database (SQLite's own backup API, safe while the app runs)
  settings.json, layout.ini    as of the last backup
  library/                     your Documents library, mirrored (new or changed files only)
The cache (SEC and Yahoo downloads) is skipped: it can always be downloaded again.

When: once a day. The app checks at start-up, every hour while open, and when it closes, so a
machine that is off at night still gets one backup per day it is used.
Kept: the last 14 daily copies plus the first copy of each month for 12 months.
Point the folder at a Dropbox / OneDrive / Google Drive folder to get an off-machine copy.
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

from .config import data_dir

KEEP_DAILY = 14
KEEP_MONTHLY = 12
SUB = "ValueWorkbench-backup"


def target(folder: str | Path | None) -> Path:
    base = Path(folder) if folder else data_dir() / "backups"
    return base / SUB if base.name != SUB else base


def copies(folder) -> list[Path]:
    d = target(folder) / "db"
    return sorted(d.glob("workbench-*.db")) if d.exists() else []


def last_backup(folder) -> date | None:
    c = copies(folder)
    if not c:
        return None
    try:
        return date.fromisoformat(c[-1].stem.split("-", 1)[1])
    except ValueError:
        return None


def due(folder, today: date | None = None) -> bool:
    lb = last_backup(folder)
    return lb is None or lb < (today or date.today())


def run(folder=None, db_path: Path | None = None, today: date | None = None) -> dict:
    """Make today's backup (overwrites today's copy if run again). Returns a summary."""
    today = today or date.today()
    src_root = data_dir()
    out = target(folder)
    (out / "db").mkdir(parents=True, exist_ok=True)
    db_path = db_path or src_root / "workbench.db"
    dest = out / "db" / f"workbench-{today.isoformat()}.db"
    tmp = dest.with_suffix(".tmp")
    if db_path.exists():
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(tmp))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        tmp.replace(dest)
    for name in ("settings.json", "layout.ini"):
        p = src_root / name
        if p.exists():
            shutil.copy2(p, out / name)
    copied = _mirror(src_root / "library", out / "library")
    removed = prune(folder, today)
    (out / "LAST_BACKUP.txt").write_text(
        f"{datetime.now():%Y-%m-%d %H:%M}\nTo restore: close the app, copy db/workbench-<date>.db to "
        f"{src_root / 'workbench.db'} (and library/ back into {src_root / 'library'}), then reopen.\n",
        encoding="utf-8")
    return {"folder": str(out), "db": str(dest), "library_files": copied, "pruned": removed,
            "bytes": dest.stat().st_size if dest.exists() else 0}


def _mirror(src: Path, dst: Path) -> int:
    n = 0
    if not src.exists():
        return 0
    for f in src.rglob("*"):
        if not f.is_file():
            continue
        t = dst / f.relative_to(src)
        if not t.exists() or t.stat().st_size != f.stat().st_size or t.stat().st_mtime < f.stat().st_mtime - 1:
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, t)
            n += 1
    return n


def prune(folder, today: date | None = None) -> int:
    """Keep the newest KEEP_DAILY copies and the first copy of each of the last KEEP_MONTHLY months."""
    today = today or date.today()
    files = copies(folder)
    dated = []
    for f in files:
        try:
            dated.append((date.fromisoformat(f.stem.split("-", 1)[1]), f))
        except ValueError:
            continue
    keep = {f for _d, f in dated[-KEEP_DAILY:]}
    firsts: dict = {}
    for d, f in dated:
        firsts.setdefault((d.year, d.month), f)
    months = sorted(firsts)[-KEEP_MONTHLY:]
    keep |= {firsts[m] for m in months}
    removed = 0
    for _d, f in dated:
        if f not in keep:
            f.unlink()
            removed += 1
    return removed
