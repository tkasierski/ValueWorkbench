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
    elif os.name == "nt" and os.environ.get("APPDATA"):
        root = Path(os.environ["APPDATA"]) / "ValueWorkbench"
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
        p = cls.path()
        if not p.exists():
            return cls()
        raw = json.loads(p.read_text(encoding="utf-8"))
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        return cls(**known)

    def save(self) -> None:
        self.path().write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
