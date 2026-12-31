"""App settings and data locations.

Everything lives in one folder so it is easy to back up:
%APPDATA%/ValueWorkbench on Windows, ~/.valueworkbench elsewhere.
Override with the VALUEWORKBENCH_HOME environment variable.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path


def data_dir() -> Path:
    override = os.environ.get("VALUEWORKBENCH_HOME")
    if override:
        root = Path(override)
    elif os.name == "nt":
        # Fall back to the standard location if APPDATA isn't set (e.g. started from another program).
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "ValueWorkbench"
    else:
        root = Path.home() / ".valueworkbench"
    root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass
class Settings:
    # SEC asks automated clients to identify themselves: "Name email@example.com".
    sec_user_agent: str = ""
    # Include operating lease liabilities in total debt (mirrors the template's EDGAR!D6).
    include_operating_leases_in_debt: bool = False
    # How many fiscal years of history to show.
    history_years: int = 10
    # Read each 10-K/10-Q's own statements (slower first load, catches company-specific tags).
    read_filings: bool = True
    # Daily backups of the database and library. Empty folder = <data folder>/backups.
    backups_enabled: bool = True
    backup_dir: str = ""
    extra: dict = field(default_factory=dict)

    @classmethod
    def path(cls) -> Path:
        return data_dir() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        raw = {}
        for p in (cls.path(), Path.home() / ".valueworkbench" / "settings.json"):
            try:
                if p.exists():
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    break
            except (OSError, ValueError):
                continue
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        s = cls(**known)
        if not s.sec_user_agent:
            s.sec_user_agent = _remembered_ua()     # second copy, in case the settings file went missing
            if s.sec_user_agent and not os.environ.get("VALUEWORKBENCH_HOME"):
                s.save()
        return s

    def save(self) -> None:
        self.path().write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        if not os.environ.get("VALUEWORKBENCH_HOME"):
            _remember_ua(self.sec_user_agent)


def _qsettings():
    try:
        from PySide6.QtCore import QSettings
        return QSettings("ValueWorkbench", "ValueWorkbench")    # Windows registry, per user
    except Exception:
        return None


def _remembered_ua() -> str:
    q = _qsettings()
    return str(q.value("sec_user_agent", "") or "") if q is not None else ""


def _remember_ua(ua: str) -> None:
    q = _qsettings()
    if q is not None and ua:
        q.setValue("sec_user_agent", ua)
        q.sync()


# ----- free data-source keys (DATA window) -----
# Kept in their own file, not settings.json, so backups (which copy settings.json) never carry them.
# On the browser server they can also come from environment variables (VWB_FRED_KEY, ...).
DATA_KEY_SOURCES = ("fred", "bls", "bea", "census", "eia")


def _data_keys_path() -> Path:
    return data_dir() / "data_keys.json"


def load_data_keys() -> dict:
    keys = {}
    try:
        p = _data_keys_path()
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            keys = {k: str(raw.get(k) or "").strip() for k in DATA_KEY_SOURCES if raw.get(k)}
    except (OSError, ValueError):
        keys = {}
    for k in DATA_KEY_SOURCES:
        env = os.environ.get(f"VWB_{k.upper()}_KEY", "").strip()
        if env and not keys.get(k):
            keys[k] = env
    return keys


def save_data_keys(keys: dict) -> None:
    clean = {k: str(keys.get(k) or "").strip() for k in DATA_KEY_SOURCES if str(keys.get(k) or "").strip()}
    p = _data_keys_path()
    p.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
