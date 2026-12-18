"""Loads a company end to end: SEC lookup -> fetch/cache -> store -> statements -> your overrides."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import Settings
from .edgar import facts as factmod
from .edgar.client import EdgarClient
from .edgar.statements import StatementSet, build
from .store import Store


@dataclass
class CompanyData:
    cik: str
    ticker: str
    name: str
    fetched_at: str
    from_cache: bool
    facts: pd.DataFrame
    statements: StatementSet
    tag_labels: dict[str, str]


def apply_overrides(statements: StatementSet, overrides: dict) -> None:
    for (key, period), (value, _note, _created) in overrides.items():
        cell = statements.cells.get((key, period))
        if cell is not None:
            cell.override = value


def load_company(ticker_or_cik: str, settings: Settings, store: Store, refresh: bool = False,
                 client: EdgarClient | None = None) -> CompanyData:
    client = client or EdgarClient(settings.sec_user_agent)
    cik, ticker, name = client.lookup(ticker_or_cik)
    raw = client.company_facts(cik, refresh=refresh)
    name = name or raw.payload.get("entityName", "")
    facts = factmod.flatten(raw.payload)
    store.upsert_company(cik, ticker, name)
    store.save_facts(cik, facts, raw.fetched_at, raw.url, raw.sha256)
    statements = build(facts, cik, name, years=settings.history_years,
                       include_leases_in_debt=settings.include_operating_leases_in_debt)
    apply_overrides(statements, store.current_overrides(cik))
    return CompanyData(cik, ticker, name, raw.fetched_at, raw.from_cache, facts, statements,
                       factmod.tag_labels(raw.payload))
