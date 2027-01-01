# ValueWorkbench

A Windows desktop workbench for value-investing research. It's built to help you do
the thinking, not to do it for you: it pulls the numbers, shows exactly where each
one came from, and leaves every judgment call to you.

**Phase 1 (this version):** the SEC EDGAR engine.

- Type a ticker (or CIK) and it pulls SEC's XBRL "company facts". This is the same
  source your Excel Power Query uses.
- It rebuilds the income statement, balance sheet and cash flow for 10 fiscal years
  plus LTM, as a tree you can collapse to a summary or expand into detail.
- Click any number to see its filing: form, accession number, filed date, XBRL tag
  and period.
- Override any number with a note. The original value and every override (with a
  timestamp) are kept.
- Export to Excel: an `EDGAR_Raw` sheet in the same layout as `first_pass_model.xlsx`,
  plus `Statements` and `Sources` sheets.

**Company-specific tags (Phase 2a).** The app also reads each 10-K and 10-Q's own
statements (parsed with [EdgarTools](https://github.com/dgunning/edgartools), MIT).
That keeps company-made tags and the filing's own labels. Lines are matched in this order:

1. your saved choice for that company ("Filed lines not mapped" panel, then "Map to line…")
2. our curated us-gaap tags (`edgar/taxonomy.py`)
3. EdgarTools' standard concepts, as a fallback

Anything still unmatched is listed with the filing's label, so nothing disappears.
**Checks** then confirm the statements hang together: essential lines present,
assets = liabilities + equity, gross profit and net income tie, and the face statement
agrees with SEC companyfacts. It also warns when a key line came from a note while the
statement shows a different, unmapped line (for example, MSFT's
"Depreciation, amortization, and other"). Each filing is downloaded once and stored.

The rules for picking values (10-K only for annual, latest filing wins, tag priority,
LTM = FY + YTD - prior YTD) match the template's Power Query. The test suite checks
the results against your ROL template.

## Install (home PC, one time)

1. Install Python 3.12 from python.org. Tick **"Add python.exe to PATH"**.
2. Open PowerShell in this folder and run:

   ```powershell
   py -m venv .venv
   .venv\Scripts\pip install -e ".[dev]"
   ```

3. Start it with `run.bat`, or with `.venv\Scripts\valueworkbench`. The first run puts a ValueWorkbench shortcut with the app icon on your Desktop (`make_shortcut.bat` redoes it).

On first launch it asks for your SEC User-Agent (your name and email). SEC requires
this from any tool that pulls its data.

To build a standalone `.exe`, run `build_exe.bat`. It writes
`dist\ValueWorkbench\ValueWorkbench.exe`.

## Use it in a browser (iPad, travel)

The same app can also run on a small cloud server and sync with this one. See [docs/browser.md](docs/browser.md).

## Where data lives

`%APPDATA%\ValueWorkbench\` contains:

- `workbench.db`: SQLite with every fetch, fact, override and note.
- `cache\edgar\`: raw SEC JSON with its fetch time.
- `settings.json`

Back up that folder and you've backed up everything.

## Base rates (VALUATION > BASE RATES)

The outside view from Mauboussin, Callahan & Majd, *The Base Rate Book* (Credit Suisse, Sept 2016):
before trusting a forecast, look at how often companies of the same size actually did it.
The tab shows the spread of 1/3/5/10-year revenue CAGRs, net income CAGRs, or operating-margin
changes for a reference class you choose (starting size in 2025 dollars, optionally the same SIC
division or 2-digit SIC, starting margin band), and places this company's own history, your
Model and the Reverse DCF's implied path in it. It lists the companies that did at least as well,
so you can check whether they grew organically or by acquisition. It shows the 2016 book's figure
for the same size bucket beside ours.

The book used Credit Suisse HOLT data (top 1,000 global companies, 1950-2015). The update here is
rebuilt from SEC XBRL "frames": every US filer, fiscal years CY2009-CY2025, about 90k company-years
shipped in `src/valueworkbench/data/base_rates.csv.gz`. Rebuild it any time (a few minutes):

```powershell
.venv\Scripts\python scripts\build_base_rates.py --user-agent "Your Name you@example.com" --submissions-zip submissions.zip
```

`submissions.zip` is SEC's bulk file (www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip,
~1.6 GB) and is only used for industry codes. Leave it out and the script asks SEC per company instead
(slower). The build log lists every revenue value dropped as a tagging error (a lone year 10x off both
neighbours).

## P/E vs market (VALUATION > P/E VS MARKET)

The stock's trailing GAAP P/E beside the S&P 500's and Russell 2000's, monthly for ten years, and the ratio
between them now against its own 5- and 10-year median and range. It keeps itself current; nothing is pulled by hand.

- **S&P 500:** Robert Shiller's index level and trailing GAAP earnings, from the public-domain monthly copy at
  [datasets/s-and-p-500](https://github.com/datasets/s-and-p-500).
- **Russell 2000:** no free history exists, so it's built from SEC filings: the iShares Russell 2000 ETF's quarterly
  holdings (Form N-PORT, earlier N-Q) and each holding's reported net income. Profitable companies only; with losses
  counted the figure is often enormous or negative. The same method run on the S&P 500 fund lands 4% from
  Shiller's figure on average over 29 quarters (worst: 15%, March 2021), so read the Russell figure as an estimate.

2016 onward ships in `data/index_pe.csv.gz`. When the fund files a new quarter (about two months after it ends), the
app works that quarter out from SEC in the background, in about half a minute. To rebuild the whole history:
`python scripts/build_index_pe.py --user-agent "Your Name you@example.com" --companyfacts-zip companyfacts.zip`.

## Layout

```
src/valueworkbench/
  edgar/client.py      SEC fetch + cache (ticker -> CIK, companyfacts)
  edgar/facts.py       flatten JSON -> one table of facts
  edgar/taxonomy.py    the line-item tree (edit here to add lines/tags)
  edgar/filings.py     each filing's own statements (EdgarTools), stored by accession
  edgar/mapping.py     filed line -> our line (yours > curated > EdgarTools)
  edgar/checks.py      tie-out checks
  edgar/statements.py  FY + LTM reconstruction with provenance
  ui/theme.py          dark terminal theme
  store.py             SQLite
  workspace.py         load a company end to end
  export.py            Excel export
  ui/main_window.py    desktop window (PySide6)
tests/                 pytest; fixtures rebuilt from the ROL template
```

To add a line item, add it to `taxonomy.py` with its candidate tags in priority order.
Add new tags at the end of an existing list so current results don't shift.

## Roadmap

1. EDGAR engine (this version)
2. Buffett Style (owner earnings; maintenance capex = total capex incl. acquisitions minus growth capex), Theoretical Loss, Summary
3. Qualitative-first workflow: expanded moat scorecard, critical factors (TAP), Where to Care, catalysts, sources of insight, decision journal
4. Morningstar screen import, comps, relative P/E, portfolio risk
5. Investor wisdom library
