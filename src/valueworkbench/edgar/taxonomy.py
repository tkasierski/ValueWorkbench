"""The line-item tree used to rebuild statements from XBRL tags.

Each line lists candidate us-gaap tags in priority order; for each period the
first tag that has a value wins (same rule as the Excel Power Query). Lines nest
so the UI can show a high-level view and let you expand into detail.

Keys that also exist in the Excel template's EDGAR_Raw tab (Revenue, EBIT,
PretaxIncome, ...) keep the same name and the same leading tags, so an export
from this app drops straight into the template. Add new tags at the END of a
list so existing results don't shift.

Sign convention: values are as filed. Cash-flow outflows such as capex,
dividends and buybacks are filed as positive "payments" amounts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

DURATION = "duration"  # income statement / cash flow: summed over a period
INSTANT = "instant"    # balance sheet: a point in time


@dataclass
class LineItem:
    key: str
    label: str
    tags: list[str] = field(default_factory=list)
    kind: str = DURATION
    unit: str = "USD"
    children: list["LineItem"] = field(default_factory=list)
    # Derived lines: list of (sign, key) terms summed together, e.g. [(+1, "CFO"), (-1, "Capex")].
    formula: list[tuple[int, str]] | None = None
    note: str = ""
    # For derived lines: terms that must be filed, or the result is left blank rather than misleading.
    required: list[str] = field(default_factory=list)

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


def L(key, label, tags=(), kind=DURATION, unit="USD", children=(), formula=None, note="", required=()):
    return LineItem(key, label, list(tags), kind, unit, list(children), formula, note, list(required))


INCOME_STATEMENT = [
    L("Revenue", "Revenue", [
        "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
        "SalesRevenueGoodsNet", "SalesRevenueServicesNet",
    ]),
    L("CostOfRevenue", "Cost of revenue", [
        "CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices",
    ]),
    L("GrossProfit", "Gross profit", ["GrossProfit"]),
    L("OperatingExpenses", "Operating expenses", ["OperatingExpenses", "CostsAndExpenses"], children=[
        L("SGA", "Selling, general & administrative", ["SellingGeneralAndAdministrativeExpense"]),
        L("SellingMarketing", "Selling & marketing", ["SellingAndMarketingExpense", "SellingExpense",
                                                     "MarketingAndAdvertisingExpense"]),
        L("GeneralAdmin", "General & administrative", ["GeneralAndAdministrativeExpense"]),
        L("RD", "Research & development", ["ResearchAndDevelopmentExpense"]),
        L("GoodwillImpairment", "Goodwill impairment", ["GoodwillImpairmentLoss"]),
        L("IntangibleImpairment", "Intangible impairment", [
            "ImpairmentOfIntangibleAssetsExcludingGoodwill",
            "ImpairmentOfIntangibleAssetsIndefinitelivedExcludingGoodwill",
            "ImpairmentOfIntangibleAssetsFinitelived",
        ]),
        L("Restructuring", "Restructuring charges", ["RestructuringCharges", "RestructuringCosts",
                                                     "RestructuringCostsAndAssetImpairmentCharges"]),
        L("AmortizationIntangibles", "Amortization of intangibles", ["AmortizationOfIntangibleAssets"]),
        L("DAOperating", "Depreciation & amortization (in operating expenses)",
          ["CostDepreciationAmortizationAndDepletion"]),
        L("AcquisitionCosts", "Acquisition-related costs", ["BusinessCombinationAcquisitionRelatedCosts"]),
        L("OtherOperatingExpense", "Other operating (income) expense", [
            "OtherCostAndExpenseOperating", "OtherOperatingIncomeExpenseNet", "OtherSellingGeneralAndAdministrativeExpense"]),
    ]),
    L("EBIT", "Operating income (EBIT)", ["OperatingIncomeLoss"]),
    L("InterestExpense", "Interest expense", [
        "InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt",
    ]),
    L("InterestIncome", "Interest & investment income", [
        "InvestmentIncomeInterest", "InvestmentIncomeInterestAndDividend", "InterestIncomeOther"]),
    L("EquityIncome", "Equity-method income", ["IncomeLossFromEquityMethodInvestments"]),
    L("OtherNonOperating", "Other non-operating income (expense)", [
        "NonoperatingIncomeExpense", "OtherNonoperatingIncomeExpense"],
      note="Filed as income: a negative number is an expense. Some companies bury interest expense here."),
    L("PretaxIncome", "Pre-tax income", [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ]),
    L("IncomeTax", "Income tax expense", ["IncomeTaxExpenseBenefit"]),
    L("NetIncome", "Net income", ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"]),
    L("MinorityInterestIncome", "Net income to noncontrolling interests",
      ["NetIncomeLossAttributableToNoncontrollingInterest"]),
    L("DilutedEPS", "Diluted EPS ($)", ["EarningsPerShareDiluted"], unit="USD/shares"),
    L("BasicEPS", "Basic EPS ($)", ["EarningsPerShareBasic"], unit="USD/shares"),
    L("DilutedShares", "Diluted shares (weighted avg.)", ["WeightedAverageNumberOfDilutedSharesOutstanding"], unit="shares"),
    L("BasicShares", "Basic shares (weighted avg.)", ["WeightedAverageNumberOfSharesOutstandingBasic"], unit="shares"),
    L("DividendsPerShare", "Dividends per share ($)", ["CommonStockDividendsPerShareDeclared",
                                                      "CommonStockDividendsPerShareCashPaid"], unit="USD/shares"),
]

BALANCE_SHEET = [
    L("Assets", "Total assets", ["Assets"], INSTANT, children=[
        L("CurrentAssets", "Current assets", ["AssetsCurrent"], INSTANT, children=[
            L("CashAndST", "Cash & short-term investments", ["CashCashEquivalentsAndShortTermInvestments"], INSTANT,
              children=[
                L("Cash", "Cash & equivalents", [
                    "CashAndCashEquivalentsAtCarryingValue",
                    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                ], INSTANT),
                L("STInvestments", "Short-term investments", [
                    "MarketableSecuritiesCurrent", "ShortTermInvestments",
                    "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "OtherShortTermInvestments", "MarketableSecurities",
                ], INSTANT),
            ]),
            L("Receivables", "Accounts receivable", ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"], INSTANT),
            L("OtherReceivables", "Other receivables", ["NontradeReceivablesCurrent", "OtherReceivablesNetCurrent",
                                                        "OtherReceivables"], INSTANT),
            L("Inventory", "Inventory", ["InventoryNet"], INSTANT),
            L("Prepaid", "Prepaid expenses", ["PrepaidExpenseCurrent", "PrepaidExpenseAndOtherAssetsCurrent"], INSTANT),
            L("HeldForSale", "Assets held for sale", ["AssetsOfDisposalGroupIncludingDiscontinuedOperationCurrent",
                                                      "AssetsHeldForSaleNotPartOfDisposalGroupCurrent",
                                                      "AssetsOfDisposalGroupIncludingDiscontinuedOperation"], INSTANT),
            L("OtherCurrentAssets", "Other current assets", ["OtherAssetsCurrent"], INSTANT),
        ]),
        L("NoncurrentAssets", "Non-current assets", ["AssetsNoncurrent"], INSTANT,
          note="When not filed, total assets - current assets.", children=[
        L("NetPPE", "Net PP&E", ["PropertyPlantAndEquipmentNet"], INSTANT, children=[
            L("GrossPPE", "Gross PP&E", ["PropertyPlantAndEquipmentGross"], INSTANT),
            L("AccumDepreciation", "Accumulated depreciation", [
                "AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment",
            ], INSTANT),
        ]),
        L("OperatingLeaseROU", "Operating lease right-of-use assets", ["OperatingLeaseRightOfUseAsset"], INSTANT),
        L("Goodwill", "Goodwill", ["Goodwill"], INSTANT),
        L("Intangibles", "Intangibles (ex. goodwill)", [
            "IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet",
        ], INSTANT),
        L("LTInvestments", "Long-term investments", ["LongTermInvestments", "MarketableSecuritiesNoncurrent",
                                                     "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent"], INSTANT),
        L("EquityInvestments", "Equity-method investments", ["EquityMethodInvestments"], INSTANT),
        L("LTReceivables", "Long-term receivables", ["NotesAndLoansReceivableNetNoncurrent",
                                                     "AccountsReceivableNoncurrent"], INSTANT),
        L("DeferredTaxAssets", "Deferred tax assets", ["DeferredIncomeTaxAssetsNet", "DeferredTaxAssetsNetNoncurrent"],
          INSTANT),
        L("OtherNoncurrentAssets", "Other non-current assets", ["OtherAssetsNoncurrent"], INSTANT),
        ]),
    ]),
    L("Liabilities", "Total liabilities", ["Liabilities"], INSTANT, children=[
        L("CurrentLiabilities", "Current liabilities", ["LiabilitiesCurrent"], INSTANT, children=[
            L("AccountsPayable", "Accounts payable", ["AccountsPayableCurrent"], INSTANT),
            L("AccruedLiabilities", "Accrued liabilities", ["AccruedLiabilitiesCurrent",
                                                            "AccruedLiabilitiesAndOtherLiabilitiesCurrent",
                                                            "OtherAccruedLiabilitiesCurrent"], INSTANT),
            L("AccruedComp", "Accrued compensation", ["EmployeeRelatedLiabilitiesCurrent"], INSTANT),
            L("AccruedInsurance", "Accrued insurance (current)", ["AccruedInsuranceCurrent"], INSTANT),
            L("DeferredRevenueCurrent", "Deferred revenue (current)", ["ContractWithCustomerLiabilityCurrent",
                                                                       "DeferredRevenueCurrent"], INSTANT),
            L("IncomeTaxesPayable", "Income taxes payable", ["AccruedIncomeTaxesCurrent", "TaxesPayableCurrent"], INSTANT),
            L("DividendsPayable", "Dividends payable", ["DividendsPayableCurrent"], INSTANT),
            L("CurrentDebt", "Current portion of long-term debt", [
                "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
            ], INSTANT),
            L("ShortTermBorrowings", "Short-term borrowings", ["CommercialPaper", "ShortTermBorrowings",
                                                               "NotesAndLoansPayable"], INSTANT),
            L("OperatingLeasesCurrent", "Operating lease liabilities (current)", ["OperatingLeaseLiabilityCurrent"], INSTANT),
            L("HeldForSaleLiabilities", "Liabilities held for sale", [
                "LiabilitiesOfDisposalGroupIncludingDiscontinuedOperationCurrent",
                "LiabilitiesOfDisposalGroupIncludingDiscontinuedOperation"], INSTANT),
            L("OtherCurrentLiabilities", "Other current liabilities", ["OtherLiabilitiesCurrent"], INSTANT),
        ]),
        L("NoncurrentLiabilities", "Non-current liabilities", ["LiabilitiesNoncurrent"], INSTANT,
          note="When not filed, total liabilities - current liabilities.", children=[
            L("LTDebt", "Long-term debt", ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"], INSTANT),
            L("OperatingLeasesNoncurrent", "Operating lease liabilities (noncurrent)",
              ["OperatingLeaseLiabilityNoncurrent"], INSTANT),
            L("DeferredRevenueNoncurrent", "Deferred revenue (non-current)", [
                "ContractWithCustomerLiabilityNoncurrent", "DeferredRevenueNoncurrent"], INSTANT),
            L("DeferredTaxLiabilities", "Deferred tax liabilities", ["DeferredIncomeTaxLiabilitiesNet",
                                                                     "DeferredTaxLiabilitiesNoncurrent"], INSTANT),
            L("LTIncomeTaxes", "Long-term income taxes payable", ["AccruedIncomeTaxesNoncurrent"], INSTANT),
            L("AccruedInsuranceNoncurrent", "Accrued insurance (non-current)", ["AccruedInsuranceNoncurrent"], INSTANT),
            L("PensionLiability", "Pension & post-retirement liabilities", [
                "PensionAndOtherPostretirementDefinedBenefitPlansLiabilitiesNoncurrent",
                "DefinedBenefitPensionPlanLiabilitiesNoncurrent",
            ], INSTANT),
            L("OtherNoncurrentLiabilities", "Other non-current liabilities", [
                "OtherLiabilitiesNoncurrent", "OtherAccruedLiabilitiesNoncurrent"], INSTANT),
        ]),
    ]),
    L("PreferredStock", "Preferred stock", ["PreferredStockValue"], INSTANT),
    L("Equity", "Shareholders' equity", [
        "StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ], INSTANT, children=[
        L("CommonStockAPIC", "Common stock & paid-in capital", ["CommonStocksIncludingAdditionalPaidInCapital"], INSTANT,
          children=[
            L("CommonStockPar", "Common stock (par)", ["CommonStockValue"], INSTANT),
            L("APIC", "Additional paid-in capital", ["AdditionalPaidInCapital", "AdditionalPaidInCapitalCommonStock"],
              INSTANT),
        ]),
        L("RetainedEarnings", "Retained earnings (accumulated deficit)", [
            "RetainedEarningsAccumulatedDeficit", "RetainedEarningsUnappropriated"], INSTANT),
        L("AOCI", "Accumulated other comprehensive income (loss)", [
            "AccumulatedOtherComprehensiveIncomeLossNetOfTax"], INSTANT),
        L("TreasuryStock", "Treasury stock (at cost)", ["TreasuryStockValue", "TreasuryStockCommonValue"], INSTANT,
          note="Filed as a positive cost; it reduces equity."),
        L("MinorityInterest", "Noncontrolling interests", ["MinorityInterest"], INSTANT),
    ]),
    L("LiabilitiesAndEquity", "Total liabilities & equity", ["LiabilitiesAndStockholdersEquity"], INSTANT,
      note="Should equal total assets."),
    L("OperatingLeases", "Operating lease liabilities (total, memo)", ["OperatingLeaseLiability"], INSTANT,
      note="Current + non-current lease liabilities; shown once here so the tree above doesn't count it twice."),
    L("SharesOutstanding", "Shares outstanding (period-end)", ["CommonStockSharesOutstanding"], INSTANT, unit="shares"),
]

CASH_FLOW = [
    L("CFO", "Cash from operations", [
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ], children=[
        L("DA", "Depreciation & amortization", [
            "DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
            "DepreciationAndAmortization", "Depreciation",
        ]),
        L("SBC", "Stock-based compensation", ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"]),
        L("DeferredTaxesCF", "Deferred income taxes", ["DeferredIncomeTaxExpenseBenefit", "DeferredIncomeTaxesAndTaxCredits"]),
        L("GainOnSales", "(Gain) loss on sales of businesses / assets", [
            "GainLossOnSaleOfBusiness", "GainLossOnSaleOfOtherAssets", "GainLossOnDispositionOfAssets",
            "GainLossOnDispositionOfAssets1", "GainLossOnSaleOfPropertyPlantEquipment",
            "DisposalGroupNotDiscontinuedOperationGainLossOnDisposal", "GainLossOnSalesOfAssetsAndAssetImpairmentCharges",
            "GainLossOnInvestments", "MarketableSecuritiesGainLoss"],
          note="Lines are added up. Check the filing's sign: most file a gain as a negative adjustment."),
        L("ImpairmentsCF", "Impairments & write-downs", ["AssetImpairmentCharges", "InventoryWriteDown",
                                                       "ImpairmentOfLongLivedAssetsHeldForUse",
                                                       "OtherAssetImpairmentCharges"]),
        L("CreditLossProvision", "Provision for credit losses", ["ProvisionForDoubtfulAccounts",
                                                                 "AccountsReceivableCreditLossExpenseReversal"]),
        L("OtherNoncash", "Other non-cash items", [
            "OtherNoncashIncomeExpense", "OtherOperatingActivitiesCashFlowStatement", "OtherNoncashExpense",
            "HostingArrangementServiceContractImplementationCostExpenseAmortization",
            "ForeignCurrencyTransactionGainLossBeforeTax",
            "IncomeLossFromEquityMethodInvestmentsNetOfDividendsOrDistributions",
            "IncreaseDecreaseInDerivativeAssetsAndLiabilities"], note="Several filed lines added up."),
        L("ChgReceivables", "(Increase) decrease in receivables", ["IncreaseDecreaseInAccountsReceivable"],
          note="Filed as the increase; a positive number used cash."),
        L("ChgInventory", "(Increase) decrease in inventory", ["IncreaseDecreaseInInventories"],
          note="Filed as the increase; a positive number used cash."),
        L("ChgPayables", "Increase (decrease) in payables", ["IncreaseDecreaseInAccountsPayable"]),
        L("ChgOtherAssets", "(Increase) decrease in other operating assets", [
            "IncreaseDecreaseInPrepaidDeferredExpenseAndOtherAssets", "IncreaseDecreaseInOtherOperatingAssets",
            "IncreaseDecreaseInOtherCurrentAssets",
        ], note="Filed as the increase; a positive number used cash."),
        L("ChgAccrued", "Increase (decrease) in accrued & other liabilities", [
            "IncreaseDecreaseInAccruedLiabilities", "IncreaseDecreaseInOtherOperatingLiabilities",
            "IncreaseDecreaseInOtherCurrentLiabilities", "IncreaseDecreaseInAccountsPayableAndAccruedLiabilities",
        ]),
        L("ChgDeferredRevenue", "Increase (decrease) in deferred revenue", [
            "IncreaseDecreaseInContractWithCustomerLiability", "IncreaseDecreaseInDeferredRevenue",
        ]),
        L("ChgIncomeTaxes", "Increase (decrease) in income taxes payable", [
            "IncreaseDecreaseInAccruedIncomeTaxesPayable", "IncreaseDecreaseInAccruedTaxesPayable",
            "IncreaseDecreaseInIncomeTaxesPayableNetOfIncomeTaxesReceivable", "IncreaseDecreaseInIncomeTaxes"]),
        L("ChgOtherNoncurrentAssets", "(Increase) decrease in other long-term assets", [
            "IncreaseDecreaseInOtherNoncurrentAssets", "IncreaseDecreaseInOtherNoncurrentAssetsAndLiabilitiesNet"],
          note="Filed as the increase; a positive number used cash."),
        L("ChgOtherNoncurrentLiabilities", "Increase (decrease) in other long-term liabilities", [
            "IncreaseDecreaseInOtherNoncurrentLiabilities"]),
        L("ChgOperatingCapital", "(Increase) decrease in operating capital, combined", [
            "IncreaseDecreaseInOperatingCapital"],
          note="Some companies (KO) file one combined line. Filed as the increase; a positive number used cash."),
    ]),
    L("CFI", "Cash from investing", ["NetCashProvidedByUsedInInvestingActivities",
                                      "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"], children=[
        L("Capex", "Capital expenditures", ["PaymentsToAcquirePropertyPlantAndEquipment",
                                            "PaymentsToAcquireProductiveAssets"]),
        L("Acquisitions", "Cash acquisitions", ["PaymentsToAcquireBusinessesNetOfCashAcquired",
                                               "PaymentsToAcquireBusinessTwoNetOfCashAcquired",
                                               "PaymentsToAcquireBusinessesNetOfCashAcquiredAndPurchasesOfIntangibleAndOtherAssets",
                                               "PaymentsToAcquireBusinessesGross"]),
        L("PPESales", "Proceeds from sale of PP&E", ["ProceedsFromSaleOfPropertyPlantAndEquipment",
                                                     "ProceedsFromSaleOfProductiveAssets",
                                                     "ProceedsFromSaleOfOtherProductiveAssets"]),
        L("Divestitures", "Proceeds from divestitures", ["ProceedsFromDivestitureOfBusinesses",
                                                         "ProceedsFromDivestitureOfBusinessesNetOfCashDivested"]),
        L("InvestmentPurchases", "Purchases of investments", [
            "PaymentsToAcquireInvestments", "PaymentsToAcquireAvailableForSaleSecuritiesDebt",
            "PaymentsToAcquireMarketableSecurities", "PaymentsToAcquireShortTermInvestments"]),
        L("InvestmentSales", "Sales / maturities of investments", [
            "ProceedsFromSaleMaturityAndCollectionsOfInvestments",
            "ProceedsFromMaturitiesPrepaymentsAndCallsOfAvailableForSaleSecurities",
            "ProceedsFromSaleOfAvailableForSaleSecuritiesDebt", "ProceedsFromSaleAndMaturityOfMarketableSecurities"]),
        L("OtherInvesting", "Other investing", ["PaymentsForProceedsFromOtherInvestingActivities",
                                                "PaymentsForProceedsFromHedgeInvestingActivities"],
          note="Filed as a payment; a positive number used cash."),
    ]),
    L("CFF", "Cash from financing", ["NetCashProvidedByUsedInFinancingActivities",
                                      "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations"], children=[
        L("DebtIssued", "Debt issued", ["ProceedsFromIssuanceOfLongTermDebt", "ProceedsFromIssuanceOfDebt",
                                        "ProceedsFromIssuanceOfSeniorLongTermDebt",
                                        "ProceedsFromDebtMaturingInMoreThanThreeMonths", "ProceedsFromConvertibleDebt"]),
        L("DebtRepaid", "Debt repaid", ["RepaymentsOfLongTermDebt", "RepaymentsOfDebt", "RepaymentsOfSeniorDebt",
                                        "RepaymentsOfDebtMaturingInMoreThanThreeMonths",
                                        "RepaymentsOfDebtAndCapitalLeaseObligations"]),
        L("FinanceLeasePayments", "Finance lease principal payments", ["FinanceLeasePrincipalPayments"]),
        L("RevolverDrawn", "Credit line borrowings", ["ProceedsFromLinesOfCredit", "ProceedsFromLongTermLinesOfCredit"]),
        L("RevolverRepaid", "Credit line repayments", ["RepaymentsOfLinesOfCredit", "RepaymentsOfLongTermLinesOfCredit"]),
        L("DebtCosts", "Debt issuance costs", ["PaymentsOfDebtIssuanceCosts"]),
        L("ShortDebtNet", "Short-term borrowings, net", ["ProceedsFromRepaymentsOfShortTermDebt",
                                                         "ProceedsFromRepaymentsOfCommercialPaper",
                                                         "ProceedsFromRepaymentsOfShortTermDebtMaturingInThreeMonthsOrLess"]),
        L("AcquisitionPaymentsFin", "Deferred / contingent acquisition payments",
          ["PaymentForContingentConsiderationLiabilityFinancingActivities"]),
        L("Dividends", "Dividends paid", ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"]),
        L("Buybacks", "Share repurchases", ["PaymentsForRepurchaseOfCommonStock"], children=[
            L("SharesRepurchased", "Shares repurchased (count)", ["StockRepurchasedDuringPeriodShares",
                                                                   "TreasuryStockSharesAcquired",
                                                                   "StockRepurchasedAndRetiredDuringPeriodShares"],
              unit="shares"),
        ]),
        L("StockIssued", "Stock issued (options, plans)", ["ProceedsFromIssuanceOfCommonStock",
                                                          "ProceedsFromStockOptionsExercised"]),
        L("TaxWithholding", "Taxes paid on stock comp withholding",
          ["PaymentsRelatedToTaxWithholdingForShareBasedCompensation"]),
        L("OtherFinancing", "Other financing", ["ProceedsFromPaymentsForOtherFinancingActivities",
                                                "PaymentsForHedgeFinancingActivities", "ProceedsFromMinorityShareholders"],
          note="Several filed lines added up; check signs against the filing."),
    ]),
    L("IncomeTaxesPaid", "Cash paid for income taxes (memo)", ["IncomeTaxesPaidNet", "IncomeTaxesPaid"]),
    L("InterestPaid", "Cash paid for interest (memo)", ["InterestPaidNet", "InterestPaid"]),
    L("FXEffect", "Effect of exchange rates on cash", [
        "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        "EffectOfExchangeRateOnCashAndCashEquivalents",
        "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsIncludingDisposalGroupAndDiscontinuedOperations"]),
    L("NetChangeCash", "Net change in cash", [
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect",
        "CashAndCashEquivalentsPeriodIncreaseDecrease",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseExcludingExchangeRateEffect"]),
]

DERIVED = [
    L("TotalDebt", "Total debt", kind=INSTANT,
      formula=[(1, "CurrentDebt"), (1, "ShortTermBorrowings"), (1, "LTDebt")],
      note="Current debt + short-term borrowings + long-term debt (+ operating leases if enabled in Settings)."),
    L("FCF", "Free cash flow (CFO - capex)", formula=[(1, "CFO"), (-1, "Capex")], required=["CFO", "Capex"]),
    L("WCCashEffect", "Cash effect of working-capital changes",
      formula=[(-1, "ChgReceivables"), (-1, "ChgInventory"), (1, "ChgPayables"), (-1, "ChgOtherAssets"),
               (1, "ChgAccrued"), (1, "ChgDeferredRevenue"), (1, "ChgIncomeTaxes"), (-1, "ChgOtherNoncurrentAssets"),
               (1, "ChgOtherNoncurrentLiabilities"), (-1, "ChgOperatingCapital")],
      note="Positive = working capital released cash. Uses the mapped change lines only; check vs the filing."),
    L("TotalCapex", "Total capex incl. acquisitions", formula=[(1, "Capex"), (1, "Acquisitions")], required=["Capex"],
      note="Starting point for maintenance capex = total capex - growth capex."),
]

STATEMENTS: dict[str, list[LineItem]] = {
    "Income statement": INCOME_STATEMENT,
    "Balance sheet": BALANCE_SHEET,
    "Cash flow": CASH_FLOW,
    "Derived": DERIVED,
}


def all_items() -> list[LineItem]:
    return [item for roots in STATEMENTS.values() for root in roots for item in root.walk()]


def by_key() -> dict[str, LineItem]:
    items = all_items()
    keys = [i.key for i in items]
    dupes = {k for k in keys if keys.count(k) > 1}
    if dupes:
        raise ValueError(f"Duplicate line keys: {dupes}")
    return {i.key: i for i in items}
