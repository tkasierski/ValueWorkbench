"""Loads a company end to end: SEC lookup -> fetch/cache -> store -> statements -> your overrides."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import Settings
from .edgar import facts as factmod
from .edgar.client import EdgarClient
from .edgar.checks import Check, run_checks
from .edgar.mapping import map_rows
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
    filed: pd.DataFrame | None = None       # mapped face-statement rows
    unmapped: pd.DataFrame | None = None    # filed rows we couldn't place (latest filings)
    checks: list[Check] | None = None
    segments: pd.DataFrame | None = None    # segment / product / geography facts from 10-Ks
    profile: dict | None = None             # SEC submissions profile: sic, sicDescription, ...
    filings: list | None = None             # recent filings index (form, filed, items, url), newest first


def apply_overrides(statements: StatementSet, overrides: dict) -> None:
    for (key, period), (value, _note, _created) in overrides.items():
        cell = statements.cells.get((key, period))
        if cell is not None:
            cell.override = value


def unmapped_rows(filed: pd.DataFrame) -> pd.DataFrame:
    """Filed lines from the latest 10-K and latest 10-Q that match none of our lines."""
    if filed is None or filed.empty:
        return pd.DataFrame()
    latest = []
    for prefix in ("10-K", "10-Q"):
        f = filed[filed["form"].astype(str).str.startswith(prefix)]
        if not f.empty:
            latest.append(f[f["filed"] == f["filed"].max()])
    if not latest:
        return pd.DataFrame()
    u = pd.concat(latest)
    u = u[u["line_key"].isna() & (u["value"].abs() > 0)]
    return u


def rebuild(data: "CompanyData", settings: Settings, store: Store) -> None:
    """Re-run mapping, statements and checks (after you change a mapping or override)."""
    rows = store.filing_rows(data.cik)
    data.filed = map_rows(rows, store.tag_map(data.cik)) if not rows.empty else None
    data.statements = build(data.facts, data.cik, data.name, years=settings.history_years,
                            include_leases_in_debt=settings.include_operating_leases_in_debt, filed=data.filed)
    apply_overrides(data.statements, store.current_overrides(data.cik))
    data.unmapped = unmapped_rows(data.filed) if data.filed is not None else None
    data.checks = run_checks(data.statements, data.unmapped, data.filed)


def load_company(ticker_or_cik: str, settings: Settings, store: Store, refresh: bool = False,
                 client: EdgarClient | None = None, filings_fetcher=None, progress=None) -> CompanyData:
    """filings_fetcher(cik, identity, years, known_accns, progress) -> rows; defaults to EdgarTools.
    Pass filings_fetcher=False to skip reading filings (companyfacts only)."""
    client = client or EdgarClient(settings.sec_user_agent)
    cik, ticker, name = client.lookup(ticker_or_cik)
    raw = client.company_facts(cik, refresh=refresh)
    name = name or raw.payload.get("entityName", "")
    facts = factmod.flatten(raw.payload)
    store.upsert_company(cik, ticker, name)
    store.save_facts(cik, facts, raw.fetched_at, raw.url, raw.sha256)
    if filings_fetcher is not False and settings.read_filings:
        if filings_fetcher is None:
            from .edgar.filings import fetch_filing_data
            new_rows, seg_rows = fetch_filing_data(cik, settings.sec_user_agent, settings.history_years,
                                                   store.known_accns(cik), store.segment_accns(cik), progress)
            store.save_segment_rows(cik, seg_rows)
        else:
            new_rows = filings_fetcher(cik, settings.sec_user_agent, settings.history_years,
                                       store.known_accns(cik), progress)
        store.save_filing_rows(cik, new_rows)
    data = CompanyData(cik, ticker, name, raw.fetched_at, raw.from_cache, facts, None,
                       factmod.tag_labels(raw.payload))
    rebuild(data, settings, store)
    data.segments = store.segment_rows(cik)
    try:
        data.filings = client.filings(cik, max_age_days=0 if refresh else 0.5)
        data.profile = client.profile(cik)
    except Exception:
        data.profile = data.profile or None
    return data


@dataclass
class Peer:
    ticker: str
    cik: str
    name: str
    statements: StatementSet | None
    market: object | None
    error: str = ""


def load_peer(ticker: str, settings: Settings, client: EdgarClient | None = None, with_market: bool = True) -> Peer:
    """A guideline company: SEC companyfacts + Yahoo price, NOT saved to your NAMES list.
    Companies that file in IFRS (20-F/40-F filers) have no us-gaap facts and come back empty."""
    t = ticker.strip().upper()
    try:
        client = client or EdgarClient(settings.sec_user_agent)
        cik, t2, name = client.lookup(t)
        raw = client.company_facts(cik)
        facts = factmod.flatten(raw.payload)
        st = build(facts, cik, name or raw.payload.get("entityName", ""), years=settings.history_years,
                   include_leases_in_debt=settings.include_operating_leases_in_debt)
        if not st.periods:
            return Peer(t, cik, name, None, None, "No US GAAP annual data (IFRS filer?)")
    except Exception as e:  # noqa: BLE001 - shown to the user per peer
        return Peer(t, "", "", None, None, str(e))
    md = None
    if with_market:
        from . import market
        try:
            md = market.load(t2 or t, cik=cik)
        except Exception:
            md = None
    return Peer(t2 or t, cik, name, st, md)
