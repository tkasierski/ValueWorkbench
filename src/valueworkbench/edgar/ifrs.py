"""IFRS filers (foreign private issuers filing 20-F / 40-F with ifrs-full XBRL tags).

SEC companyfacts carries their numbers under the "ifrs-full" taxonomy, not "us-gaap", so the
curated us-gaap tag lists in taxonomy.py find nothing. This module maps ifrs-full concepts onto
the same line keys, so statements, ratios and comps work the same way. Choices, and what they
mean for comparisons with US GAAP companies:

* Annual forms are 20-F (and 40-F) and their amendments. These filers file no 10-Q and their 6-K
  interim reports carry no XBRL, so LTM is the last fiscal year.
* One currency per company: the currency of the latest annual filing (Rentokil switched its
  presentation currency from GBP to USD with the FY2025 20-F). Years filed only in another
  currency are left blank rather than converted or mixed.
* IFRS 16 puts nearly all leases on the balance sheet: lease costs show up as depreciation and
  interest, not operating expense, so EBITDA and EBIT are higher than under US GAAP, and lease
  principal payments are financing cash flows (CFO and FCF higher). Compare multiples with care.
* Cash-flow working-capital lines in ifrs-full are filed as the cash effect ("decrease
  (increase) in receivables"); our lines are filed as the increase, so those tags are negated.

Add new tags at the END of a list so existing results don't shift.
"""
from __future__ import annotations

import pandas as pd

IFRS = "ifrs-full"
ANNUAL_FORMS = ("20-F", "40-F")
FPI_ANNUAL_FORMS = ANNUAL_FORMS  # foreign private issuers, whatever their GAAP

# line key -> ifrs-full tags, priority order (first tag with a value for a period wins)
IFRS_TAGS: dict[str, list[str]] = {
    # income statement
    "Revenue": ["Revenue", "RevenueFromContractsWithCustomers", "RevenueFromRenderingOfServices",
                "RevenueFromSaleOfGoods"],
    "CostOfRevenue": ["CostOfSales"],
    "GrossProfit": ["GrossProfit"],
    "SellingMarketing": ["SellingExpense", "DistributionCosts"],
    "GeneralAdmin": ["AdministrativeExpense"],
    "RD": ["ResearchAndDevelopmentExpense"],
    "GoodwillImpairment": ["ImpairmentLossRecognisedInProfitOrLossGoodwill"],
    "EBIT": ["ProfitLossFromOperatingActivities"],
    "InterestExpense": ["FinanceCosts", "InterestExpense"],
    "InterestIncome": ["FinanceIncome", "InterestRevenueCalculatedUsingEffectiveInterestMethod"],
    "EquityIncome": ["ShareOfProfitLossOfAssociatesAndJointVenturesAccountedForUsingEquityMethod",
                     "ShareOfProfitLossOfAssociatesAccountedForUsingEquityMethod"],
    "PretaxIncome": ["ProfitLossBeforeTax", "ProfitLossFromContinuingOperationsBeforeTax"],
    "IncomeTax": ["IncomeTaxExpenseContinuingOperations"],
    "NetIncome": ["ProfitLossAttributableToOwnersOfParent", "ProfitLoss"],
    "MinorityInterestIncome": ["ProfitLossAttributableToNoncontrollingInterests"],
    "DilutedEPS": ["DilutedEarningsLossPerShare"],
    "BasicEPS": ["BasicEarningsLossPerShare"],
    "DilutedShares": ["AdjustedWeightedAverageShares"],
    "BasicShares": ["WeightedAverageShares"],
    "DividendsPerShare": ["DividendsPaidOrdinarySharesPerShare",
                          "DividendsRecognisedAsDistributionsToOwnersPerShare"],
    # balance sheet
    "Assets": ["Assets"],
    "CurrentAssets": ["CurrentAssets"],
    "Cash": ["CashAndCashEquivalents"],
    "STInvestments": ["CurrentInvestments", "ShorttermInvestments", "CurrentFinancialAssetsAtFairValueThroughProfitOrLoss"],
    "Receivables": ["TradeAndOtherCurrentReceivables", "CurrentTradeReceivables"],
    "Inventory": ["Inventories", "CurrentInventoriesHeldForSale"],
    "HeldForSale": ["NoncurrentAssetsOrDisposalGroupsClassifiedAsHeldForSale"],
    "NoncurrentAssets": ["NoncurrentAssets"],
    "NetPPE": ["PropertyPlantAndEquipment"],
    "OperatingLeaseROU": ["RightofuseAssets"],
    "Goodwill": ["Goodwill"],
    "Intangibles": ["IntangibleAssetsOtherThanGoodwill"],
    "EquityInvestments": ["InvestmentsAccountedForUsingEquityMethod",
                          "InvestmentsInAssociatesAccountedForUsingEquityMethod"],
    "LTReceivables": ["NoncurrentReceivables"],
    "DeferredTaxAssets": ["DeferredTaxAssets"],
    "Liabilities": ["Liabilities"],
    "CurrentLiabilities": ["CurrentLiabilities"],
    "AccountsPayable": ["TradeAndOtherCurrentPayables", "TradeAndOtherCurrentPayablesToTradeSuppliers"],
    "IncomeTaxesPayable": ["CurrentTaxLiabilitiesCurrent", "CurrentTaxLiabilities"],
    "DeferredRevenueCurrent": ["CurrentContractLiabilities"],
    "CurrentDebt": ["CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings",
                    "CurrentPortionOfLongtermBorrowings"],
    "OperatingLeasesCurrent": ["CurrentLeaseLiabilities"],
    "NoncurrentLiabilities": ["NoncurrentLiabilities"],
    "LTDebt": ["LongtermBorrowings", "NoncurrentPortionOfNoncurrentBorrowings"],
    "OperatingLeasesNoncurrent": ["NoncurrentLeaseLiabilities"],
    "DeferredTaxLiabilities": ["DeferredTaxLiabilities"],
    "Equity": ["EquityAttributableToOwnersOfParent", "Equity"],
    "CommonStockPar": ["IssuedCapital"],
    "APIC": ["SharePremium"],
    "RetainedEarnings": ["RetainedEarnings"],
    "TreasuryStock": ["TreasuryShares"],
    "MinorityInterest": ["NoncontrollingInterests"],
    "LiabilitiesAndEquity": ["EquityAndLiabilities"],
    "OperatingLeases": ["LeaseLiabilities"],
    "SharesOutstanding": ["NumberOfSharesOutstanding"],
    # cash flow
    "CFO": ["CashFlowsFromUsedInOperatingActivities"],
    "DA": ["DepreciationAndAmortisationExpense", "AdjustmentsForDepreciationAndAmortisationExpense",
           "DepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss",
           "AdjustmentsForDepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss"],
    "SBC": ["AdjustmentsForSharebasedPayments", "ExpenseFromSharebasedPaymentTransactionsWithEmployees"],
    "OtherNoncash": ["OtherAdjustmentsForNoncashItems"],
    "ChgReceivables": ["AdjustmentsForDecreaseIncreaseInTradeAndOtherReceivables",
                       "AdjustmentsForDecreaseIncreaseInTradeAccountReceivable"],
    "ChgInventory": ["AdjustmentsForDecreaseIncreaseInInventories"],
    "ChgPayables": ["AdjustmentsForIncreaseDecreaseInTradeAndOtherPayables",
                    "AdjustmentsForIncreaseDecreaseInTradeAccountPayable"],
    "CFI": ["CashFlowsFromUsedInInvestingActivities"],
    "Capex": ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
              "PurchaseOfPropertyPlantAndEquipment"],
    "Acquisitions": ["CashFlowsUsedInObtainingControlOfSubsidiariesOrOtherBusinessesClassifiedAsInvestingActivities"],
    "PPESales": ["ProceedsFromSalesOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    "Divestitures": ["CashFlowsFromLosingControlOfSubsidiariesOrOtherBusinessesClassifiedAsInvestingActivities"],
    "CFF": ["CashFlowsFromUsedInFinancingActivities"],
    "DebtIssued": ["ProceedsFromBorrowingsClassifiedAsFinancingActivities",
                   "ProceedsFromNoncurrentBorrowings"],
    "DebtRepaid": ["RepaymentsOfBorrowingsClassifiedAsFinancingActivities", "RepaymentsOfNoncurrentBorrowings"],
    "FinanceLeasePayments": ["PaymentsOfLeaseLiabilitiesClassifiedAsFinancingActivities"],
    "Dividends": ["DividendsPaidToEquityHoldersOfParentClassifiedAsFinancingActivities",
                  "DividendsPaidClassifiedAsFinancingActivities"],
    "Buybacks": ["PaymentsToAcquireOrRedeemEntitysShares"],
    "StockIssued": ["ProceedsFromIssuingShares", "ProceedsFromExerciseOfOptions"],
    "IncomeTaxesPaid": ["IncomeTaxesPaidRefundClassifiedAsOperatingActivities", "IncomeTaxesPaidRefund"],
    "InterestPaid": ["InterestPaidClassifiedAsOperatingActivities", "InterestPaidClassifiedAsFinancingActivities"],
    "FXEffect": ["EffectOfExchangeRateChangesOnCashAndCashEquivalents"],
    "NetChangeCash": ["IncreaseDecreaseInCashAndCashEquivalents",
                      "IncreaseDecreaseInCashAndCashEquivalentsBeforeEffectOfExchangeRateChanges"],
}

# Filed as the cash effect (a decrease in receivables is positive); our lines are filed as the increase.
NEGATE = {"AdjustmentsForDecreaseIncreaseInTradeAndOtherReceivables",
          "AdjustmentsForDecreaseIncreaseInTradeAccountReceivable",
          "AdjustmentsForDecreaseIncreaseInInventories"}

# Lines worth deciding the reporting currency on (most filers tag these every year).
_CURRENCY_TAGS = IFRS_TAGS["Revenue"] + IFRS_TAGS["NetIncome"] + ["Assets", "Equity", "CurrentAssets"]

LEASE_NOTE = ("IFRS 16: lease costs sit below EBITDA (as depreciation and interest) and lease principal "
              "payments are financing cash flows, so EBITDA, EBIT, CFO and FCF run higher than under US GAAP "
              "and EV / EBITDA, EV / EBIT and P / FCF look cheaper than a US GAAP peer's.")


def ifrs_tags(key: str) -> list[str]:
    return list(IFRS_TAGS.get(key, []))


def _is_currency(unit: str) -> bool:
    return isinstance(unit, str) and len(unit) == 3 and unit.isalpha() and unit.isupper()


def reporting_currency(facts: pd.DataFrame, taxonomy: str, forms: tuple[str, ...],
                       tags: list[str] | None = None) -> str:
    """The currency of the latest annual filing's core lines (falls back to the most used currency)."""
    t = facts[(facts["taxonomy"] == taxonomy) & facts["form"].fillna("").astype(str).str.startswith(forms)]
    t = t[t["unit"].map(_is_currency)]
    if t.empty:
        return "USD"
    core = t[t["tag"].isin(tags or _CURRENCY_TAGS)]
    use = core if not core.empty else t
    latest = use[use["filed"] == use["filed"].max()]
    return str(latest["unit"].value_counts().index[0])
