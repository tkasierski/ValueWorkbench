# Moat Scorecard: Design Spec (draft v2, 2026-12-18)

Companion to [moat-research.md](moat-research.md), which has the source-by-source research, the cross-source matrix and citations. This file is the design to react to before anything gets built.

## 1. What every credible source agrees on

1. A moat is a **structural mechanism** that stops rivals from competing away returns. Returns above the cost of capital are the **evidence**; the mechanism is the **cause**. You need both.
2. **Durability is the point.** Morningstar frames it as confidence over time: narrow = excess returns more likely than not for 10 years; wide = very likely for 10 and more likely than not for 20.
3. **Not moats on their own:** size, market share, a great product, efficiency, great management, brand awareness without pricing power (Morningstar/Dorsey, Buffett, Porter, Helmer).
4. **Scale only counts if it's relative and usually paired with customer captivity** (Greenwald, Helmer, Munger).
5. **Disruption and fast-changing industries are the main moat killers**, and base rates are harsh: roughly 28% of firms earn above their cost of capital (Damodaran), and few top performers keep their edge for long (BCG, Mauboussin).

Graham and Klarman barely talk about moats; their contribution is stability tests and keeping the moat score separate from price. Sources split on whether management belongs in a moat score. This design treats management only as *stewardship of the moat* (does it reinvest in and protect the barrier), not as a moat source.

## 2. The scorecard: 4 pillars, 10 criteria, 100 points

| Pillar | Criterion | Weight |
|---|---|---|
| **Mechanism (35)** | M1. Primary moat source: pick one (switching costs, network effects, intangibles, cost advantage, efficient scale, cornered resource/process). Must name the **benefit** (higher price or lower cost) and the **barrier** (why rivals can't copy it). | 22 |
| | M2. Second independent source: would it survive if M1 disappeared? If no, max grade 1. | 8 |
| | M3. Replication test: could a rational, well-funded rival win meaningful share at similar returns within 5-10 years? | 5 |
| **Threats (25)** | T1. Industry structure: rivalry, entry/exit history, buyer and supplier power, capacity discipline. | 10 |
| | T2. Disruption and substitution resilience: technology, AI, new business models the incumbent can't copy without hurting itself. | 10 |
| | T3. Fragility: regulation, litigation, key person, customer concentration. | 5 |
| **Trajectory (15)** | J1. Moat stewardship: reinvests in the barrier, shares scale gains with customers, no over-harvesting of price, sensible M&A, incentives tied to returns. | 8 |
| | J2. Moat trend over the last 3-5 years: is the named mechanism getting stronger or weaker? | 7 |
| **Proof (25)** | P1. Excess returns: full-cycle ROIC minus WACC, level and persistence, incremental ROIC. **Fed by the existing returns panel.** | 15 |
| | P2. Position stability: market share, gross/operating margin stability, demonstrated pricing power. | 10 |

Why this weighting: mechanism is causal and forward-looking, so it's heaviest. Proof is backward-looking, so it's lighter but gets veto power through the gates below. Threats weigh as much as proof because durability is the definition. Trajectory is lightest because sources disagree on it.

Proof is listed last on purpose: it's filled in last (see section 5).

## 3. Grades (0-5) and anchors

Generic scale used everywhere:

| Grade | Meaning |
|---|---|
| 0 | Absent, or the evidence points the other way |
| 1 | Weak or transient; copyable within ~3 years |
| 2 | Real but modest or contestable; ~5-10 years |
| 3 | Clear and evidenced; more likely than not to last 10+ years (narrow) |
| 4 | Strong and hard to copy; very likely 10 years, plausibly 20 (wide) |
| 5 | Exceptional and self-reinforcing; no credible attack path visible |

Criterion-specific anchors (0 / 3 / 5):

- **M1:** no source can be named / barrier is clear and backed by at least one observable (retention, price premium, unit-cost gap) / barrier feeds on itself (network or shared scale) and nobody has dented it.
- **M2:** none, or just M1 restated / a real second barrier with its own evidence / two barriers that each would stand alone.
- **M3:** a funded entrant would succeed within 3 years / would take 10+ years and burn a lot of capital / has been tried by big players and failed.
- **T1:** price wars, excess capacity, powerful customers or suppliers / rational pricing, stable leaders, limited buyer power / few players, disciplined, fragmented customers and suppliers.
- **T2:** a substitute or new model is already taking share / plausible threats exist but none is winning / no visible substitute and the incumbent leads any shift.
- **T3:** one license, one customer, or one person carries the business / normal regulatory exposure, top customer under ~10% / diversified, nothing political about its profits.
- **J1:** harvesting the moat (cutting brand/R&D to hit EPS, price hikes without value, empire-building M&A) / reinvests at a steady rate, M&A inside the circle / visibly widens the moat each year (scale shared, "capacity to suffer").
- **J2:** mechanism clearly eroding / stable / clearly strengthening.
- **P1:** ROIC below WACC on average / spread ≥3 pts in 8 of 10 years including a downturn / spread ≥15 pts for 10+ years, incremental ROIC holding, cash conversion ≥80%.
- **P2:** share and margins swing with the cycle, price cuts to hold volume / share moved ≤2 pts over 5 years, margins held through a cost shock / price above inflation for years without losing volume.

## 4. From grades to a 0-100 score

**Step 1. Raw score** = sum of (weight × grade / 5). All 5s = 100.

**Step 2. Confidence.** Each grade gets a High / Medium / Low tag. Low confidence (narrative, no primary evidence) **caps that criterion at 3**. I simplified this from the research file's statistical shrinkage formula because a cap is easier to audit and only stops unsupported optimism, which is the real risk.

**Step 3. Gate warnings (Thomas's call: warnings only, the score is never changed).** These flag when one strong pillar is carrying a weak story. The score stays as graded; each triggered gate shows a warning beside it naming the trigger and the level the research suggests the score shouldn't exceed, e.g. "72 ⚠ No proof: P1 = 1. Sources suggest ≤ 40."

| Gate | Trigger | Warning level |
|---|---|---|
| No proof | P1 ≤ 1 | 40 (55 if he ticks "emerging moat" and writes why, e.g. young firm or expensed intangibles) |
| No mechanism | M1 ≤ 1 | 35 |
| Disruption | T2 ≤ 1 | 50 (35 if T2 = 0) |
| Eroding | J2 ≤ 1 | 75 |
| Wide gate | Score ≥ 80 needs P1 ≥ 4 with 10+ years of data, M1 ≥ 4, T2 ≥ 3, none of those Low confidence | 79 |
| Exceptional gate | Score ≥ 90 also needs M2 ≥ 3 and M3 ≥ 4 | 89 |

**Step 4. Bands** (rough Morningstar mapping, as a sanity check):

| Score | Label |
|---|---|
| 85-100 | Wide, very high confidence |
| 70-84 | Wide |
| 50-69 | Narrow |
| 30-49 | Marginal advantage, no reliable moat |
| 10-29 | No moat |
| 0-9 | Commoditized |

**No double counting:** only M1 and M2 score mechanism. The app can still show a profile of all seven sources (0-5) as a thinking aid, but those don't enter the score.

## 5. Workflow in the Moat tab (anti-halo design)

The biggest risk in any moat score is the halo effect: great recent returns make every qualitative answer look great. So the order matters.

1. **Mechanism → Threats → Trajectory** first, with the returns panel collapsed (confirmed by Thomas). It opens when he reaches Proof. Each grade needs a one-line evidence note, an "evidence against" note, and a confidence tag.
2. **Moat-trap prompts** sit beside M1: "Is this just a great product / size / market share / good management / brand awareness?"
3. **Then reveal Proof.** The returns panel opens (ROIC vs WACC, RI, DuPont), he grades P1 and P2. If proof contradicts his mechanism grades, the app flags the gap, e.g. "M1 = 4 but P1 = 1: returns don't confirm the barrier yet."
4. **Score, band and gate warnings** appear only at the end, with a breakdown bar per pillar.
5. **History:** each completed scorecard is saved with a date, so he can see how his view of the moat changed over time (feeds J2 next time and ties into the Journal tab).
6. **Base-rate check across the watchlist:** if far more than ~15-20% of his names score 70+, the app says so. It doesn't change any score.

## 6. What stays outside the score

- **Reinvestment runway** (how much capital it can put to work at high returns): shown as a separate unscored field. Great moats can have small runways (See's Candies).
- **Price.** The moat score is not a valuation. Buffett Style and the model tabs handle that.
- **Optional link to valuation:** the band could show a *reference* competitive advantage period (e.g. wide 15-20 years, narrow ~10, none 0-5) next to the reverse DCF on the backlog. He sets the actual number.

## 7. Calibration anchors (illustrative, my judgment)

| ~Score | Example | Why |
|---|---|---|
| 95 | Visa | Two-sided network plus acceptance scale, very high returns for 15+ years, rational duopoly; only regulation and new payment rails dent it |
| 80 | Coca-Cola | Brand with pricing power plus distribution scale, decades of proof; held down by slow volume risk |
| 60 | Nike | Real brand premium, but fashion-cycle exposure and recent share losses show a contestable barrier |
| 40 | Intel | Lost its process lead; returns now below WACC, eroding trend; the proof gate bites |
| 20 | Ford | Big scale in a big, open, cyclical market with no captivity; ROIC ≈ WACC through the cycle |
| 5 | High-cost tanker owner | Pure price-taker; excess returns only at cyclical peaks |

## 8. Decisions (Thomas, 2026-12-18)

- Weights 35/25/15/25 confirmed.
- Returns panel stays collapsed until the Proof step.
- Gates are warnings only, never caps.
- Open: management as stewardship only (current design) vs its own scored line.
