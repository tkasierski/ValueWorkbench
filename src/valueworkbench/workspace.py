"""Loads a company end to end: SEC lookup -> fetch/cache -> store -> statements -> your overrides."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import Settings
from .edgar import facts as factmod
from .edgar import successor
from .edgar.client import EdgarClient
from .edgar.checks import Check, run_checks
from .edgar.mapping import map_rows
from .edgar.segments import one_date_per_year
from .edgar.statements import StatementSet, build, detect_basis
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
    adr_ratio: float | None = None          # ordinary shares per ADR (20-F filers whose ticker is the ADR)
    adr_info: dict | None = None            # what the 20-F cover said (ratio, symbol, text, url)
    predecessor: dict | None = None         # the company this one took over from (edgar/successor.py)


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
                            include_leases_in_debt=settings.include_operating_leases_in_debt, filed=data.filed,
                            adr_ratio=data.adr_ratio)
    adr_notes(data.statements, data.ticker, data.adr_ratio, data.adr_info)
    apply_overrides(data.statements, store.current_overrides(data.cik))
    data.unmapped = unmapped_rows(data.filed) if data.filed is not None else None
    data.checks = run_checks(data.statements, data.unmapped, data.filed)
    if data.predecessor:
        text = successor.note(data.predecessor, data.name, data.statements.ltm_end)
        data.statements.basis_notes.append(text)
        data.checks.insert(0, Check("Company", "New SEC record", "warn", text))


def with_predecessor(client, raw, settings: Settings, refresh: bool = False):
    """(facts including those of the company it took over from, that company) when a listed company moved to a new
    CIK and its own annual reports don't cover the years shown. Otherwise (raw, None)."""
    if not hasattr(client, "filings") or not successor.is_short(raw.payload, settings.history_years):
        return raw, None
    try:
        prev = successor.find(client, raw.cik)
        return (successor.merged(raw, client.company_facts(prev["cik"], refresh=refresh)), prev) if prev else (raw, None)
    except Exception:  # noqa: BLE001 - offline or an odd filing: carry on with what the company itself filed
        return raw, None


def load_company(ticker_or_cik: str, settings: Settings, store: Store, refresh: bool = False,
                 client: EdgarClient | None = None, filings_fetcher=None, progress=None) -> CompanyData:
    """filings_fetcher(cik, identity, years, known_accns, progress) -> rows; defaults to EdgarTools.
    Pass filings_fetcher=False to skip reading filings (companyfacts only)."""
    client = client or EdgarClient(settings.sec_user_agent)
    cik, ticker, name = client.lookup(ticker_or_cik)
    raw = client.company_facts(cik, refresh=refresh)
    name = name or raw.payload.get("entityName", "")
    raw, prev = with_predecessor(client, raw, settings, refresh)
    facts = factmod.flatten(raw.payload)
    if prev:
        store.adopt(prev["cik"], cik)
    store.upsert_company(cik, ticker, name)
    store.save_facts(cik, facts, raw.fetched_at, raw.url, raw.sha256)
    if filings_fetcher is not False and settings.read_filings:
        if filings_fetcher is None:
            from .edgar.filings import fetch_filing_data
            new_rows, seg_rows = fetch_filing_data(cik, settings.sec_user_agent, settings.history_years,
                                                   store.known_accns(cik), store.segment_accns(cik), progress)
            store.save_segment_rows(cik, seg_rows)
            if prev:
                store.save_filing_rows(cik, new_rows)
                new_rows, seg_rows = fetch_filing_data(prev["cik"], settings.sec_user_agent, settings.history_years,
                                                       store.known_accns(cik), store.segment_accns(cik), progress)
                store.save_segment_rows(cik, seg_rows)
        else:
            new_rows = filings_fetcher(cik, settings.sec_user_agent, settings.history_years,
                                       store.known_accns(cik), progress)
        store.save_filing_rows(cik, new_rows)
    data = CompanyData(cik, ticker, name, raw.fetched_at, raw.from_cache, facts, None,
                       factmod.tag_labels(raw.payload), predecessor=prev)
    data.adr_ratio, data.adr_info = adr_ratio(client, cik, ticker, facts)
    rebuild(data, settings, store)
    data.segments = one_date_per_year(store.segment_rows(cik), data.statements)
    try:
        data.filings = client.filings(cik, max_age_days=0 if refresh else 0.5)
        if prev:
            have = {f["accn"] for f in data.filings}
            data.filings = sorted(data.filings + [f for f in client.filings(prev["cik"]) if f["accn"] not in have],
                                  key=lambda f: f["filed"], reverse=True)
        data.profile = client.profile(cik)
    except Exception:
        data.profile = data.profile or None
    return data


def adr_ratio(client, cik: str, ticker: str, facts: pd.DataFrame) -> tuple[float | None, dict | None]:
    """(ordinary shares per ADR to put share figures on, what the 20-F cover said) for 20-F / 40-F filers.

    Yahoo quotes an ADR's price per ADR (RTO = 5 Rentokil ordinary shares) while the filings count
    ordinary shares, so price x shares would be 5x the market cap. The ratio is read from the latest
    20-F / 40-F cover and applied only when the ticker is the ADR's own symbol there (an OTC line of the
    ordinary shares, RKLIF, is priced per share). US filers: (None, None), nothing is read."""
    if not detect_basis(facts).foreign:
        return None, None
    fn = getattr(client, "adr_info", None)
    if fn is None:
        return None, None
    try:
        info = fn(cik) or {}
    except Exception as e:  # noqa: BLE001 - flagged on the statements instead
        info = {"ratio": None, "error": str(e)}
    r, sym = info.get("ratio"), (info.get("symbol") or "").upper()
    if r and (not sym or not ticker or sym == ticker.upper()):
        return float(r), info
    return None, info


def adr_notes(st: StatementSet, ticker: str, ratio: float | None, info: dict | None) -> None:
    """Say on the statements how share figures relate to the price (20-F / 40-F filers only)."""
    if st is None or st.annual_form == "10-K" or ratio:
        return
    info = info or {}
    if info.get("ratio") and info.get("symbol"):
        st.basis_notes.append(f"{ticker} is not the ADR on the {info.get('form', '20-F')} cover ({info['symbol']}, "
                              f"1 ADR = {info['ratio']:g} shares): figures are per ordinary share, as filed.")
    elif info.get("error"):
        st.basis_notes.append("Couldn't read the ADR ratio from the 20-F cover (" + str(info["error"])[:80] +
                              "): share figures are per ordinary share as filed. If the price is an ADR's, "
                              "market cap and price multiples are off by the ADR ratio.")
    else:
        st.basis_notes.append("No ADR ratio on the annual report's cover: share figures are per ordinary share as "
                              "filed (right when the shares trade directly, as most 40-F filers' do).")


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
    20-F / 40-F filers (IFRS or US GAAP) load from their own taxonomy and currency; the statements say so
    (accounting, currency, basis_notes) and ADR tickers are put on a per-ADR share basis."""
    t = ticker.strip().upper()
    try:
        client = client or EdgarClient(settings.sec_user_agent)
        cik, t2, name = client.lookup(t)
        raw, prev = with_predecessor(client, client.company_facts(cik), settings)
        facts = factmod.flatten(raw.payload)
        ratio, info = adr_ratio(client, cik, t2 or t, facts)
        st = build(facts, cik, name or raw.payload.get("entityName", ""), years=settings.history_years,
                   include_leases_in_debt=settings.include_operating_leases_in_debt, adr_ratio=ratio)
        adr_notes(st, t2 or t, ratio, info)
        if prev:
            st.basis_notes.append(successor.note(prev, name or raw.payload.get("entityName", ""), st.ltm_end))
        if not st.periods:
            return Peer(t, cik, name, None, None, "No annual XBRL data (10-K, 20-F or 40-F) in SEC companyfacts")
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
