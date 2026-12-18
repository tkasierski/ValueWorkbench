# Where to Care + Critical Factors + News filter: design spec

Status: FINAL, all choices decided by Thomas 2026-12-18. Design only. The build thread implements it after Comps.
Source: `first_pass_model.xlsx` (emailed 2026-12-18), tabs "Where to Care" and "TAP".

## 1. What the template does today

**Where to Care** turns "a 5% move in EPS" into dollar thresholds per line:

| Line | Template formula | Example (template numbers) |
|---|---|---|
| Base EPS | (Pre-tax income x (1 - 21%)) / shares | 1.145 |
| 5% move | EPS x 5% | 0.057 / share |
| Post-tax threshold | 5% move x shares | $27.4M |
| Pre-tax threshold | post-tax / (1 - tax) | $34.7M |
| Revenue, pricing | = pre-tax threshold (price falls straight to profit) | $34.7M |
| Revenue, volume | pre-tax threshold / operating margin | $231M |
| Buybacks / issuance | shares - NI / (EPS x 1.05) | 22.8M shares |

Below that, an "intrinsic value estimate": payout ratio, retention, ROE, intrinsic growth (ROE x retention), justified forward P/E = payout / (Ke - g), market-implied growth = Ke - payout / forward P/E, and the gap.

**TAP** lists 5-10 stock-specific newsworthy factors and scores each 1-5:
E (would it exceed the materiality threshold), Zone (V volume, P pricing, OC operating cost, O other, N none), P (probability), K / U-R / U-I (knowable / researchable / unknowable), Source, I (I could forecast it with moderate research), C (consensus is bad at it). T = E + P + I + C. Top 3 by T become Critical Factors.
Never-critical: macro, commodity prices, Fed / political events (but exploit overreactions to them).

## 2. Problems in the template the app should fix

1. Tax rate is a hard-coded 21%. The template's own numbers imply 24.2% (526 / 694), and net income on this tab (548) does not match the Model's (526).
2. Operating margin for the volume threshold is a hard-coded 15%; actual pre-tax margin in the same file is 17.4%.
3. The volume threshold divides by the average operating margin. Extra volume usually earns the incremental (contribution) margin, which is higher because fixed costs don't grow. Using the average margin overstates how much volume it takes, so real risks can look immaterial.
4. Base is last-fiscal-year earnings. The stock reacts to changes against forward expectations.
5. There's no explicit operating-cost row or tax / interest row, though TAP uses those zones.
6. Dividends, buybacks and forward P/E are typed in. When payout > 100% (debt-funded buybacks, as here at 135%), retention goes negative, so "intrinsic growth" (-12.6%) and justified P/E (6.4x) are meaningless. That should be flagged, not computed.

## 3. Where to Care tab (app)

### Inputs (saved per company, every save versioned like Buffett Style)
| Input | Default | Editable | Shown as a guide |
|---|---|---|---|
| EPS base | NTM consensus EPS (time-weighted FY0/FY1, as Overview does) | pick LTM GAAP / NTM consensus / my own number | all three side by side |
| Materiality % | 5% | yes | |
| Tax rate | 3y average effective rate (IncomeTax / PretaxIncome) | yes | last 5 years' effective rates |
| Shares | latest diluted | yes | |
| Incremental margin (volume) | 3y incremental EBIT margin (change in EBIT / change in revenue), capped 0-100% | yes, plus "use average margin" toggle | avg EBIT margin, 5y incremental margins per year |
| Price | latest | no | |

Implied pre-tax base = EPS base x shares / (1 - tax).

### Output: threshold table (one row per line it could hit)
| Line hit (zone) | Threshold | Also as % of | Formula shown on hover |
|---|---|---|---|
| Revenue: pricing (P) | pre-tax threshold $ | % of revenue (= % price change needed) | |
| Revenue: volume (V) | pre-tax threshold / incremental margin | % of revenue | |
| Operating costs (OC) | pre-tax threshold $ | % of opex | |
| Interest / other income (O) | pre-tax threshold $ | | |
| Tax rate (O) | 5% x (1 - t), in rate points | | |
| Share count (O) | shares - NI / (EPS x 1.05) | shares and $ at current price | |
| Per business segment (V, P) | volume threshold | % of that segment's revenue | uses SEGMENTS tab data |

The segment row is new: "a 5% EPS move needs Pest Control revenue to change by 7%" is easier to judge than a company-wide dollar figure.

Every number has an audit trail: hover gives the formula with the actual inputs plugged in, and the source (filing accession or consensus pull date).

### Market-expectations panel (kept from the template, fixed)
Payout = (dividends + buybacks) / NI from cash-flow statements (3y average, not typed in). Ke from Model tab. Forward P/E = price / NTM EPS. Shows market-implied growth = Ke - payout / fwd P/E. Justified P/E and intrinsic growth are only shown when 0 <= retention <= 1; otherwise the panel says why they're blank.

### Storage
`assumptions` table, analysis = `where_to_care`, body = inputs + computed thresholds + as-of dates. Each news item stores the threshold version it was judged against, so old judgments stay auditable after estimates move.

## 4. Critical Factors tab (TAP in the app)

Same columns and scores as the template, but each factor gets a **sizing line** tied to Where to Care:
- Zone (dropdown: V, P, OC, O-tax, O-shares, O-interest, N) and optional segment.
- Size: one input, unit set by zone: % price, % volume or $ revenue, $ cost, tax points, shares or $ buyback.
- Recurring or one-time (one-time items are shown as EPS impact for that year only, labeled).
- The app computes **estimated EPS impact %** = size converted to pre-tax $ x (1 - t) / shares / EPS base, and shows it next to his E score.

E stays his. The app only flags disagreement, e.g. "E = 5 but your own sizing gives 2.1% EPS impact".
T = E + P + I + C, top 3 by T become Critical Factors (as TAP's TAKE / SORTBY). He can pin or unpin manually.
Each factor also holds keywords (auto-suggested from the factor text, editable) used by the News filter.
The "never critical" key and the process notes appear as a collapsible guide on the tab.

**Entering factors (DECIDED 2026-12-18: fully manual).** The app never generates factors. He types them in, or pastes a list:
- "Paste factors" box: one factor per line. Leading numbers or bullets are stripped. If a line is tab-separated (copied from Excel), columns are read in TAP order: factor, E, Zone, P, K/U-R/U-I, Source, I, C.
- This is the import path for the stock-newsworthy-factors skill, which he runs outside the app to research the list. Its output pastes straight in.
- Pasted rows land as drafts with blank scores. Nothing counts toward T until he scores it.

## 5. News tab, filtered by Where to Care

**Sources:** Google News RSS (ticker + company name), the company's IR press-release page or RSS feed (URL saved per name), and SEC 8-Ks via the submissions API (item codes and exhibit 99.1).

**Per item, the pipeline:**
1. Dedupe (same story from several outlets collapses to one, with all sources listed).
2. Tag zone + line hit, and link to a critical factor by keyword match.
3. Size it: extract the dollar, %, or share figure and the sentence it came from. 8-K item codes give priors (2.01 acquisition, 2.05 restructuring, 2.06 impairment, 1.01 / 1.02 material contract, 5.02 CEO / CFO change).
4. Convert with the same function the Critical Factors tab uses: est. EPS impact %.

**What he sees: three bins**
- **Material**: est. impact >= threshold. Sorted by impact.
- **Unsized but on a critical factor**: no number could be extracted, but it hits one of his top factors. These are never hidden, because "can't size it" is not "immaterial".
- **Below threshold**: collapsed, count shown ("41 items hidden"), one click to view.

**Each item card:** headline, source(s), date, link · zone and line hit · the size used and the sentence it came from (quoted) · est. EPS impact % with the formula on hover (e.g. "$60M volume x 31% incr. margin x (1 - 24%) / 479M sh = 0.030 = 2.6% of EPS") · linked critical factor · his controls: edit size or zone (recomputes), mark material / not material, add to Journal.
His edits are saved per item (`news_items` table: url, hash, fetched_at, auto tags, his overrides, threshold version).

## 6. Choices for Thomas

1. **How news items get sized**: DECIDED 2026-12-18, rules + number extraction only (no Claude API). Unsized items on a critical factor still show in their own bin; he sizes them by hand.
2. **Factor entry**: DECIDED, manual, with a paste import for the skill's output.
3. **EPS base default**: DECIDED, NTM consensus (LTM and own number still selectable).
4. **Volume threshold margin**: DECIDED, incremental margin.
5. **E score**: DECIDED, manual with a disagreement flag.
6. **Market-expectations panel**: DECIDED, stays on Where to Care.
