# Management Tab: Design Spec (draft v1, 2026-12-18)

Companion to [moat-scorecard-spec.md](moat-scorecard-spec.md). Management does **not** add to the moat score. This tab judges management on its own, borrowing from Akre (integrity, talent, owner orientation) and Klarman (alignment, honesty, capital allocation skill).

The app computes the record. He makes the judgment. Every section ends in his own 0-5 grade with an evidence note, the same way the Moat tab works.

## Where the data lives

| Source | What it gives | How the app gets it |
|---|---|---|
| **10-K financial statements + notes** | Impairments, M&A spend, buybacks, dividends, stock-based comp expense, share count, option and RSU activity, restructuring charges | XBRL company facts (already pulled for EDGAR tabs) |
| **Proxy statement (DEF 14A)** | Named-executive pay, pay mix, incentive metrics, pay vs performance, CEO pay ratio, say-on-pay, ownership, related-party deals | Pay vs performance table is XBRL-tagged (SEC "ecd" taxonomy, since 2022). The Summary Compensation Table is not tagged, so it's parsed from HTML on a best-effort basis, with manual entry as the fallback |
| **8-K items** | Executive departures (Item 5.02), auditor changes (4.01), restatements (4.02) | Filing index, automatic flags |
| **Form 4 / 13F** | Insider buying and selling, ownership | Ties into the insider item on the backlog |
| **Outside the app** | Controversies, interviews, old letters | He researches; logs in the Journal, linked to this tab |

Note: the 10-K notes cover company-wide stock comp. Executive pay specifically is in the proxy.

## Section 1. Capital allocation record (mostly automated)

- **Where the cash went, 10 years:** operating cash flow split into maintenance capex, growth capex, M&A, buybacks, dividends, debt change. Stacked bar plus table.
- **Acquisition scorecard:** cumulative M&A spend vs later goodwill and intangible impairments and write-downs. Impairment as % of what was paid. Goodwill as % of assets over time.
- **Returns on what was retained:** incremental ROIC; residual income trend (already in the Moat panel, linked here).
- **Buyback quality:** average price paid per year vs that year's price range and vs his intrinsic value at the time where one is logged. Flags buying heavily at highs.
- **Recurring "one-time" charges:** restructuring and special items by year. Flag if present in most years.

Grade: *Capital allocation skill* (0-5).

## Section 2. Compensation (fulsome look)

**Materiality**
- Named executives' total pay as % of net income and of free cash flow.
- Company-wide stock comp as % of revenue, net income and FCF.
- Net dilution: gross shares issued from stock comp vs shares bought back. Shows how much of the buyback just offsets comp.
- Cash spent on buybacks that only offset stock comp, as an "effective pay cost."
- CEO pay ratio (vs median employee) and its trend.

**Composition**
- Mix by year per named executive: salary, bonus, stock awards, option awards, non-equity incentive, pension change, all other. Fixed vs variable %.
- Equity split: performance-based vs time-based vesting.
- Perks worth a look (aircraft use, security, tax gross-ups), severance and change-of-control payouts.
- One-off mega grants or "retention" grants.

**Incentive design (Munger's test)**
- The metrics that drive annual bonus and long-term awards: EPS, revenue, adjusted EBITDA, TSR vs ROIC, per-share FCF or economic profit.
- Does management define its own "adjusted" metric? How far is it from GAAP?
- Pay vs performance: compensation actually paid vs TSR and net income over 5 years (tagged data, so it charts automatically).
- Say-on-pay vote result. Flag below ~80% support.
- Clawback, stock ownership guidelines, hedging or pledging bans.

Grade: *Alignment through pay* (0-5).

## Section 3. Accounting and candor

- Beneish M (already planned for Summary), restatements, material weaknesses, auditor changes, late filings.
- GAAP vs adjusted earnings gap over time.
- **Candor test (manual):** read letters and calls from ~5 years ago. Compare what they said they'd do with what happened. Do they admit mistakes?
- **Guidance record (manual, or from transcripts):** sandbag, hit, or overpromise?

Grade: *Honesty and candor* (0-5).

## Section 4. Ownership and governance

- Insider ownership in dollars and as a multiple of salary; open-market buying vs selling.
- Founder-led or long-tenured; succession depth.
- Dual-class shares, staggered board, board independence, related-party transactions.
- Executive turnover from 8-K Item 5.02 (CFO turnover is the one to watch).

Grade: *Owner orientation* (0-5).

## Section 5. Controversies and judgment log

- Research outside the app; log in the Journal with a link back here.
- The app adds automatic flags only: 8-K departures, auditor changes, restatements. The planned News tab can watch key executives' names.

## Summary strip

Four grades (capital allocation, alignment, candor, owner orientation) plus his one-line verdict. No 0-100 score unless he wants one later, because management quality is less additive than a moat and one red flag (integrity) can outweigh everything.

## Open question

Should an integrity red flag (e.g. a restatement or a related-party issue) show as a prominent warning across the whole name, not just in this tab?
