# Project notes

Working notes for this repository: how the pieces fit together, where the project stands
against the original five-part plan, the roadmap, and known issues. The public-facing
introduction and setup guide is [README.md](README.md).

---

## Contents

1. [Quick start](#quick-start)
2. [How it works](#how-it-works)
3. [Project layout](#project-layout)
4. [Configuration](#configuration)
5. [The web app and API](#the-web-app-and-api)
6. [Status against the original plan](#status-against-the-original-plan)
7. [Roadmap](#roadmap)
8. [Known issues](#known-issues)
9. [Development](#development)

---

## Quick start

```bash
# 1. Install dependencies (Python 3.10+)
python -m venv .venv && source .venv/bin/activate
pip install -r reqs.txt

# 2. Drop your CSV exports into data/statements/
#    Each filename must START with an account name from config/data_schema.json,
#    e.g. barclays_oct.csv, amex_ytd.csv, starling-august.csv

# 3. Build the database (safe to re-run; already-ingested files are skipped)
python backend/data_management/db_builder.py

# 4. Categorise everything and print a coverage report
python backend/categorise.py

# 5. Optional: copy categories from an old spreadsheet export
python backend/import_lablels.py data/labels/2026.csv          # preview
python backend/import_lablels.py data/labels/2026.csv --apply  # save (backs up the DB first)

# 6. Run the app and open http://127.0.0.1:8000
python backend/server.py
python backend/server.py --dev    # auto-reload on file save
```

---

## How it works

The pipeline has four stages. Each is a standalone script that finds the project root
automatically, so you can run them from any folder.

### 1. Ingest: `backend/data_management/db_builder.py`

- Reads every `.csv` in `data/statements/`. The filename prefix picks the account, and
  `config/data_schema.json` says which column is the date, vendor, amount, memo and
  bank category for that account.
- Amounts are stored as whole **pence** (integers) to avoid float rounding. Spending is
  negative, income is positive. Accounts whose export is inverted (Amex) are flagged with
  `"direction": "negative"` and flipped on import.
- Every file is fingerprinted by SHA-256 of its contents and recorded in `ingested_files`,
  so re-running is idempotent and a renamed copy of an old export is detected.
- Every row gets a deterministic `txn_id` (hash of account, date, description, amount and
  an occurrence counter). Rows that appear in two overlapping exports are stored once,
  while two genuinely identical transactions on the same day are kept apart.
- A bad file is reported and skipped. It never stops the other files.

### 2. Categorise: `backend/categorise.py`

Each transaction gets a category from the first of these that applies:

| Priority | Source       | Where it comes from                                                  |
|----------|--------------|----------------------------------------------------------------------|
| 1        | `manual`     | Set by you (web UI, label import, or a direct UPDATE). Never changed. |
| 2        | `transfer`   | Same amount leaving one account and arriving in another within 4 days. Ambiguous matches are left alone and reported. Written as the `Between accounts` category (any capitalisation) and the group holding it is excluded from spending totals. |
| 3        | `rule`       | A keyword rule in `config/rules.json`. Whole-word match on a normalised description. Longest pattern wins, then most conditions. |
| 4        | `bank_map`   | The bank's own category, translated via `config/bank_category_map.json`. |
| 5        | *(none)*     | Left empty for you to review.                                        |

Everything except manual labels is wiped and rebuilt on every run, so editing a rule and
re-running is always safe. The script also derives a cleaned `merchant` name per
transaction (strips `SQ *`, `PAYPAL`, store numbers, reference codes) and prints a report
of coverage and the top uncategorised merchants.

`python backend/categorise.py bank-categories` lists every category your banks use and
whether it is mapped yet.

### 3. Import old labels: `backend/import_lablels.py`

Copies categories from a spreadsheet export (columns `Date, Memo, Amount, Category,
Account`) onto matching database rows. A row matches on amount, date (optionally within
`--days N`), account, and memo similarity. Each transaction is used at most once. Matches
are saved as `manual` labels after backing up the database to `data/database/backups/`.
Flags: `--apply`, `--days`, `--loose`, `--overwrite`, `--flip-sign`.

### 4. Balance sheet: `backend/balance_sheet.py`

Monthly snapshots of each line in `config/balance_sheet.json`, entered in the app and
stored in the `balances` table (one row per item per month, stamped with the month's first
business day). `build_sheet()` rolls leaves into subsections, sections and sides, and
computes net assets and the change against the previous month (January against last
December). Blank and zero are distinct. Entries whose line was renamed or removed are
reported as orphans rather than dropped. The Balance Sheet tab can move an orphan's
entries onto a current line (same side only; months that line already has are left
alone) or delete them; both back up the database first (`backup_database()`).

### 5. Dashboard numbers: `backend/metrics.py`

Pure functions over the database. `expenses()` returns totals and monthly averages from
January to a chosen month for every category and group, plus income, fixed (Bills),
discretionary and net lines, with uncategorised and unrecognised spend kept separate.
`savings()` sums the transfer-group transactions on the savings accounts (`SAVINGS_ACCOUNTS`,
currently Trading 212) up to the chosen month: deposits minus withdrawals, as seen from that
account's own statement. `latest_savings()` reads the newest balance sheet month for net
assets (and the lines flagged `savings`, unused by the UI for now). The module also owns the `budgets` table (expected monthly
amount per Bills category) and the `notes` table. `dashboard()` assembles one payload. `budget()` serves the Budget tab: per expense category,
the target as entered (`targets` table holds either a percent of net income or a fixed
amount) with the other form derived from the net income stored in `settings`, the monthly
average over a chosen start..end period, the spend in a chosen month and its difference
from the target (pence and percent of target; positive = under budget), with group
totals, an overall total and the unallocated share.

### 6. Analysis: `backend/analysis.py` + `frontend/analysis_app.py`

A Streamlit page embedded in the Analysis tab through an iframe (the only HTML involved).
`analysis.py` returns pandas DataFrames in pounds from a read-only connection;
`analysis_app.py` lays out controls and Plotly charts. `server.py` starts Streamlit on port
8501 next to itself (`--no-analysis` to skip). `.streamlit/config.toml` sets separate light
and dark themes (a plain `[theme]` section would force light) and watches `backend/` so
edits to `analysis.py` reload the page. Current content: monthly spending by group with
income, and a category trend with a rolling average that looks back before the period.

### 7. Excel export: `backend/export.py`

`build_workbook()` makes a workbook with a "P&L" sheet (from `metrics.pnl()`, the same
function the P&L tab uses) and a "Balance Sheet" sheet (from `balance_sheet.build_sheet()`),
styled like the tabs: bold group and total rows, indented categories, money as
`#,##0.00;(#,##0.00);"–"`, blanks left empty. Values, not formulas. `export_xlsx()` writes to
a path or a buffer; the API streams it from `/api/export.xlsx`, the CLI writes to
`data/exports/` (git-ignored).

### 8. Serve: `backend/server.py` + `frontend/index.html`

A FastAPI app serving a single-page UI. See [The web app and API](#the-web-app-and-api).

The UI has no build step; the browser loads ES modules directly. `index.html` holds the
header and an empty `<section>` per tab. `app.js` fills each one from
`pages/<page>/<page>.html` and calls that page's module: `setup()` once to attach handlers,
`init(meta)` once `/api/meta` has loaded, and `show()` whenever the tab is opened.
Helpers shared between pages are in `shared/` (`util.js`, `state.js`, `archived.js`,
`base.css`). The server serves only `.html`, `.js` and `.css` files from `frontend/`.

---

## Project layout

```
personal-finance-tracker/
├── backend/
│   ├── data_management/
│   │   └── db_builder.py        CSV -> SQLite ingestion
│   ├── categorise.py            categorisation engine (manual / transfer / rules / bank map)
│   ├── balance_sheet.py         balance sheet layout, storage and totals
│   ├── metrics.py               dashboard numbers, budgets and notes
│   ├── analysis.py              Analysis tab numbers (DataFrames, read-only connection)
│   ├── export.py                Excel export: P&L and Balance Sheet sheets
│   ├── import_lablels.py        spreadsheet label importer (filename typo is known)
│   ├── server.py                FastAPI app + API
│   └── tests/
│       ├── conftest.py          makes backend/ importable from anywhere
│       ├── test_server.py       API tests on a synthetic database
│       ├── test_balance_sheet.py
│       ├── test_metrics.py
│       ├── test_analysis.py     includes a headless Streamlit smoke test
│       └── test_export.py
├── config.example/              committed starter config (generic, no personal data)
├── config/                      git-ignored, your copy of the above
│   ├── data_schema.json         per-account CSV column mapping, sign convention, date format
│   ├── categories.json          your groups -> categories (drives the P&L layout)
│   ├── rules.json               keyword rules
│   ├── bank_category_map.json   bank category -> your category
│   └── balance_sheet.json       balance sheet lines (sections, items, units, memo currencies)
├── frontend/
│   ├── index.html               the UI shell: header and one empty section per tab
│   ├── app.js                   loads the pages, switches tabs, runs the header buttons
│   ├── shared/                  base.css, util.js, state.js, archived.js
│   ├── pages/                   one folder per tab: dashboard, pnl, balance-sheet, budget,
│   │                            analysis (an iframe), transactions; each has .html/.js/.css
│   ├── analysis_app.py          the Analysis tab, a Streamlit page
│   └── temp_ui.ipynb            scratch notebook for data-integrity checks (read-only connection)
├── data/                        git-ignored
│   ├── statements/              put CSV exports here
│   ├── labels/                  spreadsheet exports for import_lablels.py
│   └── database/
│       ├── transaction_db.db
│       └── backups/
└── reqs.txt                     Python dependencies
```

### Database schema

`transactions`

| Column            | Notes                                                   |
|-------------------|---------------------------------------------------------|
| `txn_id`          | TEXT PK, deterministic fingerprint                      |
| `date`            | `YYYY-MM-DD`                                            |
| `description`     | raw vendor / memo from the bank                         |
| `amount_pence`    | INTEGER, out negative, in positive                      |
| `account`         | key from `data_schema.json`                             |
| `category`        | your category, or NULL                                  |
| `bank_category`   | the bank's own category, kept separately                |
| `misc`            | memo / reference / extended details                     |
| `source_file`     | hash of the file the row first came from                |
| `merchant`        | cleaned merchant name (added by `categorise.py`)        |
| `category_source` | `manual` / `transfer` / `rule` / `bank_map` / NULL      |
| `matched_rule`    | the rule pattern that fired, if any                     |

`ingested_files`: `file_hash`, `filename`, `account`, `ingested_at`, `rows_read`, `rows_added`.

`balances`: `item`, `month` (YYYY-MM), `as_of`, `value_pence`, `quantity`, `memo_amount`.
Primary key is item + month. Liabilities are stored negative (shown positive). No row means blank.

`budgets`: `category` (PK), `monthly_pence`. Bills categories only.

`targets`: `category` (PK), `percent`, `amount_pence` (exactly one set). Expense categories only.

`settings`: `key` (PK), `value`. Currently just `net_income_pence`.

`notes`: `note_id`, `title`, `body`, `created_at`, `updated_at`.

---

## Configuration

All config lives in `config/` (git-ignored; start from `config.example/`) and is validated
before anything touches the database.
Typos (unknown fields, a rule pointing at a category that does not exist) are reported
with a "did you mean" hint and abort the run.

**`data_schema.json`**: one entry per account. Required mapped fields are `date`, `vendor`,
`amount`; optional are `category`, `misc`, `account`. `direction` is `positive` or
`negative`. `date_format` is one of `%d/%m/%Y`, `%d/%m/%Y %H:%M:%S`, `%Y-%m-%d`.
Currently configured: `barclays`, `starling`, `amex`, `revolut`, `trading212`.

**`categories.json`**: `{"Group": ["Category", ...]}`. Group order is the P&L order.
The `Income` group is shown at the top and summed as income. The `Bills` group is summed
as fixed expenses. All other groups are discretionary. Category lookups are
case-insensitive everywhere.

**`rules.json`**: a list of `{"pattern", "category"}` with optional `direction`
(`in`/`out`), `account`, `min_amount`, `max_amount` (pounds).

**`bank_category_map.json`**: `{"BANK CATEGORY": "Your category"}`.

**`balance_sheet.json`**: `assets` and `liabilities`, each a map of section name to either
a list of items or named subsections of items. An item has `name`, and optionally `items`
(children, making it a subtotal), `unit`, `memo_currency`, `ticker`. Format documented in
`config.example/README.md`.

---

## The web app and API

The UI has six tabs. Analysis is a Streamlit page in an iframe; the rest are plain HTML/JS:

- **P&L**: a 12-month table for a chosen year, grouped as in `categories.json`, with
  totals for fixed, discretionary, total expenses and net cash flow. Uncategorised,
  unrecognised and transfer rows are shown below the totals for checking but excluded
  from them. Click a group to collapse it, click an amount to jump to those transactions.
- **Dashboard**: year and through-month selectors; tiles for income, expenses, net,
  average expenses, average discretionary, savings and net assets; one card per group in a
  fixed order (as many per row as fit, short last row centred, rows share a height so the
  total lines align); Bills card with click-to-edit expected amounts and a Diff column;
  dated notes panel with a dropdown, autosave and two-click delete.
- **Budget**: net income input, from/to month selectors for the average, a month selector
  for actual spend; P&L-style table with collapsible groups, click-to-edit target % or £
  (the other is derived and shown muted), group totals, overall total and an unallocated
  (savings) line.
- **Balance Sheet**: a 12-month grid of the lines in `balance_sheet.json`, with subtotals,
  net assets and month-on-month change. Click-to-edit cells save straight to the
  `balances` table; each save redraws the year from the server's response.
- **Transactions**: search, filter by account / month / category, sort, paginate, and
  change a category inline. A checkbox applies the label to every other uncategorised
  transaction from the same merchant in the same direction.

The header shows uncategorised coverage and a "Re-run rules" button.

| Method | Path                       | Purpose                                              |
|--------|----------------------------|------------------------------------------------------|
| GET    | `/`                        | the UI                                               |
| GET    | `/api/meta`                | groups, accounts, years, coverage                    |
| GET    | `/api/pnl?year=`           | P&L as numbers (pence)                               |
| GET    | `/api/transactions?...`    | `search, account, month, category, sort, limit, offset` |
| PATCH  | `/api/transactions/{id}`   | `{"category": str or null, "apply_to_merchant": bool}` |
| POST   | `/api/recategorise`        | re-run `categorise.py`                               |
| GET    | `/api/balance_sheet?year=` | the balance sheet as numbers (pence, blanks null)     |
| PUT    | `/api/balances/{item}/{month}` | `{"value_pence", "quantity", "memo_amount"}`, null value clears |
| POST   | `/api/orphans/{move,delete}` | `{"item", "to", "year"}`; backs up the database first |
| GET    | `/api/dashboard?year=&through=` | totals and averages Jan..through, budgets, savings, notes |
| PUT    | `/api/budgets/{category}` | `{"monthly_pence"}`, Bills only, null clears |
| GET/POST | `/api/notes` | list / create |
| GET/PUT/DELETE | `/api/notes/{id}` | read / change / delete |
| GET    | `/api/export.xlsx?year=` | P&L and Balance Sheet workbook (download) |
| GET    | `/api/budget?start=&end=&month=` | targets, averages over the period, spend in the month |
| PUT    | `/api/budget/net_income` | `{"net_income_pence"}` |
| PUT    | `/api/budget/targets/{category}` | `{"percent"}` or `{"amount_pence"}`, expense categories only, `{}` clears |
| GET    | `/api/dev/version`         | dev mode only, drives auto-reload                    |

---

## Status against the original plan

The project started from a five-part plan. Here is where each part stands.

### 1. Automated Expense & Bank Statement Analyser — **mostly done**

Planned: ingest messy CSVs, standardise merchant names, categorise, plot trends, then a
Streamlit dashboard.

| Piece                          | Status                                                                 |
|--------------------------------|------------------------------------------------------------------------|
| CSV ingestion                  | Done. Five accounts, idempotent, deduplicating.                        |
| Merchant standardisation       | Done. `clean_merchant()` in `categorise.py`.                           |
| Rule-based categorisation      | Done, plus transfer detection and bank-category mapping.               |
| Manual labelling workflow      | Done. Web UI inline editing, bulk-by-merchant, spreadsheet import.     |
| Plotting spending trends       | **Started.** Analysis tab (Streamlit + Plotly): spending by group, category trend. |
| Web interface                  | Done, but as FastAPI + vanilla HTML rather than Streamlit. This keeps the whole app in one process with no framework runtime and makes the API reusable by later stages. |

### 2. ML-Powered Transaction Categoriser — **not started, groundwork in place**

Planned: a text classifier (TF-IDF + MLP / Random Forest, or FinBERT) trained on
200–500 hand-labelled transactions.

What exists already: the `category_source` column separates human labels from automatic
ones, so the training set is simply `WHERE category_source = 'manual'`. The cleaned
`merchant` field and `normalise()` are ready-made features. The `import_lablels.py`
script exists specifically to bootstrap that labelled set from the old spreadsheet.

What is missing: the model itself, a fifth `category_source` value (e.g. `ml`) slotted
between `rule` and `bank_map` in the priority order, a confidence threshold below which
the transaction stays uncategorised, and a way to surface low-confidence predictions in
the UI for review.

### 3. Cash Flow & Expense Forecasting Engine — **not started**

Planned: time-series forecasting of balance and monthly spikes with Prophet / ARIMA /
statsmodels.

Nothing exists yet. The monthly P&L endpoint already produces the per-category monthly
series a forecaster would consume, and the balance sheet now stores a monthly net-assets
series to forecast against.

### 4. Investment Portfolio & Asset Allocator — **not started**

Planned: pull price data (yfinance), compute returns and volatility, Monte Carlo growth
simulation, efficient-frontier optimisation.

Trading 212 statements (cash ISA and stocks ISA) are already ingested as transactions,
so contributions and the `Investment` category exist. There is no holdings table, no
price data, and no analytics.

### Balance sheet (not in the original plan) — **done, manual entry**

Monthly snapshot balance sheet mirroring the old spreadsheet: configurable layout, entered
cell by cell in the app, totals and net assets computed server-side. Values are typed, not
derived. Next steps: suggest bank balances from an opening balance plus transactions, and
price ETF holdings from share counts (ties into item 4).

### Dashboard (not in the original plan) — **done**

Year and through-month selectors, summary tiles, per-group cards with totals and monthly
averages, expected amounts for bills with a sense check, net deposits into Trading 212 as
savings, net assets from the latest balance sheet, and dated notes. All numbers come from `metrics.py`; the page only
formats them.

### Budget tab (not in the original plan) — **done**

Target per category as a share of net income or a fixed amount (the other derived), the
average over any period and the spend in any month. The unallocated share is what is left for savings.

### 5. Automated Saving / Investment Calculator — **partly covered by the Dashboard and Budget**

Planned: from average monthly expenses derive the minimum emergency fund, a monthly
investment target, and the gap between what you should have saved and what the balance
sheet shows.

Not built as such, but the Dashboard now shows the pieces side by side: average monthly
expenses, average discretionary expenses, expected bills, and net savings paid into
Trading 212. An emergency-fund target and the gap to it would be a small addition on top of
`metrics.py`. The "Budget" and "Analysis" tabs are placeholders for the next steps.

---

## Roadmap

Rough order, each building on the one before.

1. **Stabilise what exists.** Fix the items in [Known issues](#known-issues), fill in
   `reqs.txt`, and get the test suite green.
2. **Finish plan item 1: visualisations.** Add a `Visualisations` tab with monthly
   spend by group, category trend lines, and a merchant breakdown, fed from the existing
   `/api/pnl` and `/api/transactions` endpoints. Plotly or Chart.js in the page, no new
   server dependency.
3. **Balance sheet.** Done as manual monthly snapshots. Follow-up: derive suggested bank
   balances from transactions and show them beside the entered value, so a mismatch flags
   a missing statement.
4. **Savings calculator (item 5).** Emergency fund = N months of expenses from the
   Dashboard averages, compared against savings, with the gap and a suggested monthly
   contribution. The Budget tab's unallocated share is the natural input.
5. **ML categoriser (item 2).** Start with scikit-learn TF-IDF over `merchant` +
   `description` + account + amount bucket, trained on manual labels. Add `ml` as a
   `category_source` with a confidence threshold. Review queue in the UI.
6. **Forecasting (item 3).** Per-category monthly forecast and a projected balance
   curve, with annual spikes detected from year-over-year recurrence.
7. **Portfolio tracker (item 4).** Holdings table, price history via yfinance, returns,
   volatility, Monte Carlo.

---

## Known issues

Found while reviewing the code. None are fixed yet.

- **P&L net line.** The P&L tab labels the bottom line "Net cash flow (income + expenses)"
  and says uncategorised spend is not in the totals, but `metrics.pnl()` includes
  uncategorised and unrecognised spend in `net`. The label or the sum needs to change.
- **Analysis port.** The Analysis iframe points at port 8501 on the same host. Behind
  `tailscale serve`, that port needs its own serve line too.
- **Bank holidays.** Balance snapshots are dated the first weekday of the month; UK bank
  holidays (notably 1 January) are not skipped.
- **Date format fall-through.** In `read_statement()`, a `date_format` outside the two
  hard-coded lists leaves `dates` undefined and raises `NameError`. Should validate in
  `load_schema()` or pass the format straight to `pd.to_datetime`.
- **Filename typo.** `import_lablels.py` should be `import_labels.py` (the docstring
  already uses the correct name).
- **Scratch notebook** contains an unfinished `INSERT` template cell. It runs on a
  read-only connection so it is harmless, but should be removed before the notebook is
  relied on.

---

## Development

```bash
# run the API tests
pytest backend/tests -v

# dev server: page reloads when a UI file under frontend/ is saved,
# server restarts when a .py file is saved
python backend/server.py --dev
```

Design conventions worth keeping:

- Money is always integer pence in the database and the API. Formatting happens in the UI.
- Config files are validated up front and abort with a readable list of problems.
- Manual labels are sacred. Nothing automatic ever overwrites `category_source = 'manual'`.
- Scripts find the project root from their own location, never from the working directory.
- The app is local-only. Do not bind to anything other than 127.0.0.1.
