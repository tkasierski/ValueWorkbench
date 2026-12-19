"""Map filed statement rows onto our line items.

Priority for each row (lower rank wins inside one filing):
  0     your saved choice for this company (concept -> line), set in the app
  1..n  our curated us-gaap tags (taxonomy.py), in list order
  100   EdgarTools' standard concept, as a fallback
Rows that match nothing stay "unmapped" and are shown with the filing's own
label, so nothing disappears silently.
"""
from __future__ import annotations

import pandas as pd

from .taxonomy import INSTANT, STATEMENTS, LineItem

HOME = {"Income statement": "IS", "Balance sheet": "BS", "Cash flow": "CF"}

# EdgarTools standard concept -> our line key. Only one-to-one, unambiguous pairs.
STANDARD_TO_KEY = {
    "Revenue": "Revenue",
    "CostOfGoodsAndServicesSold": "CostOfRevenue",
    "GrossProfit": "GrossProfit",
    "ResearchAndDevelopmentExpenses": "RD",
    "OperatingIncomeLoss": "EBIT",
    "InterestExpense": "InterestExpense",
    "PretaxIncomeLoss": "PretaxIncome",
    "IncomeTaxes": "IncomeTax",
    "NetIncome": "NetIncome",
    "SharesFullyDilutedAverage": "DilutedShares",
    "Assets": "Assets",
    "CurrentAssetsTotal": "CurrentAssets",
    "TradeReceivables": "Receivables",
    "Inventories": "Inventory",
    "PlantPropertyEquipmentNet": "NetPPE",
    "Goodwill": "Goodwill",
    "IntangibleAssets": "Intangibles",
    "OperatingLeaseRightOfUseAsset": "OperatingLeaseROU",
    "Liabilities": "Liabilities",
    "CurrentLiabilitiesTotal": "CurrentLiabilities",
    "TradePayables": "AccountsPayable",
    "CurrentPortionOfLongTermDebt": "CurrentDebt",
    "LongTermDebt": "LTDebt",
    "OperatingLeaseCurrentDebtEquivalent": "OperatingLeasesCurrent",
    "OperatingLeaseNonCurrentDebtEquivalent": "OperatingLeasesNoncurrent",
    "PreferredStock": "PreferredStock",
    "CommonEquity": "Equity",
    "NetCashFromOperatingActivities": "CFO",
    "DepreciationAmortizationCF": "DA",
    "StockBasedCompensationCF": "SBC",
    "ChangeInReceivables": "ChgReceivables",
    "ChangeInInventory": "ChgInventory",
    "ChangeInPayables": "ChgPayables",
    "ChangeInDeferredRevenue": "ChgDeferredRevenue",
    "ChangeInAccruedLiabilities": "ChgAccrued",
    "CapitalExpenses": "Capex",
    "AcquisitionsNet": "Acquisitions",
    "CommonDividendsPaid": "Dividends",
    "StockRepurchasePayments": "Buybacks",
    "NetCashFromInvestingActivities": "CFI",
    "NetCashFromFinancingActivities": "CFF",
}


def line_homes() -> dict[str, tuple[LineItem, str]]:
    out = {}
    for section, roots in STATEMENTS.items():
        if section not in HOME:
            continue
        for root in roots:
            for item in root.walk():
                out[item.key] = (item, HOME[section])
    return out


def strip_prefix(concept: str) -> tuple[str, str]:
    """'us-gaap_Revenues' -> ('us-gaap', 'Revenues'); 'msft_Foo' -> ('msft', 'Foo')."""
    if "_" in concept:
        prefix, name = concept.split("_", 1)
        return prefix, name
    if ":" in concept:
        prefix, name = concept.split(":", 1)
        return prefix, name
    return "", concept


def map_rows(rows: pd.DataFrame, company_map: dict[str, str] | None = None) -> pd.DataFrame:
    """Add line_key, map_rank and map_source columns to filed rows."""
    company_map = company_map or {}
    homes = line_homes()
    tag_rank: dict[tuple[str, str], tuple[str, int]] = {}  # (statement, us-gaap tag) -> (key, rank)
    for key, (item, home) in homes.items():
        for i, tag in enumerate(item.tags):
            tag_rank.setdefault((home, tag), (key, 1 + i))

    keys, ranks, sources = [], [], []
    for r in rows.itertuples(index=False):
        hit = None
        if r.concept in company_map:
            hit = (company_map[r.concept], 0, "your mapping")
        else:
            prefix, name = strip_prefix(r.concept)
            if prefix == "us-gaap" and (r.statement, name) in tag_rank:
                k, rank = tag_rank[(r.statement, name)]
                hit = (k, rank, "curated tag")
            elif r.standard_concept in STANDARD_TO_KEY:
                k = STANDARD_TO_KEY[r.standard_concept]
                if k in homes and homes[k][1] == r.statement:
                    hit = (k, 100, "EdgarTools standard concept")
        if hit and hit[0] in homes:
            item = homes[hit[0]][0]
            # Instants only from balance-sheet columns, durations only from period columns.
            if (item.kind == INSTANT) != (r.ptype == "I"):
                hit = None
        keys.append(hit[0] if hit else None)
        ranks.append(hit[1] if hit else None)
        sources.append(hit[2] if hit else None)
    out = rows.copy()
    out["line_key"] = keys
    out["map_rank"] = ranks
    out["map_source"] = sources
    return out


def pick(mapped: pd.DataFrame, key: str) -> pd.DataFrame:
    """For one line: the winning row per (end, ptype): latest filing first, then best rank."""
    m = mapped[mapped["line_key"] == key]
    if m.empty:
        return m
    m = m.sort_values(["filed", "map_rank"], ascending=[False, True])
    if key not in SUM_KEYS:
        return m.groupby(["end", "ptype"], sort=False).head(1)
    # "Other" buckets collect several filed lines: add up the distinct lines of the latest filing
    out = []
    for _k, g in m.groupby(["end", "ptype"], sort=False):
        g = g[g["accn"] == g.iloc[0]["accn"]].drop_duplicates("concept")
        row = g.iloc[0].copy()
        if len(g) > 1:
            row["value"] = float(g["value"].astype(float).sum())
            row["label"] = " + ".join(str(x) for x in g["label"])
        out.append(row)
    return pd.DataFrame(out)


# Lines that are buckets: every filed row mapped to them is added up (not just the best one).
SUM_KEYS = {"OtherNoncash", "OtherOperatingExpense", "OtherNonOperating", "OtherNoncurrentAssets",
            "OtherNoncurrentLiabilities", "OtherCurrentLiabilities", "OtherCurrentAssets", "OtherInvesting",
            "OtherFinancing", "ImpairmentsCF", "GainOnSales", "AccruedLiabilities"}
