# Personal Finance Tracker

A self-hosted, local-only personal finance tracker. Drop in the CSV exports from your
bank and card accounts, and get a categorised transaction database, a monthly profit &
loss view, and a small web app for reviewing and labelling spending.

No cloud, no accounts, no API keys. Your data never leaves your machine.

- **Any bank, any CSV.** Describe each account's export format in one JSON file.
- **Idempotent imports.** Re-run as often as you like. Duplicate files and overlapping
  exports are detected and skipped.
- **Layered categorisation.** Your manual labels, then automatic transfer detection, then
  keyword rules, then the bank's own categories. Manual labels are never overwritten.
- **Monthly P&L.** Income, fixed and discretionary expenses by category, with transfers
  between your own accounts excluded.
- **Balance sheet.** Monthly snapshots of what you own and owe, laid out the way you
  choose, entered cell by cell with totals, net assets and month-on-month change.
- **Budget.** A target share of net income per category, what that is in pounds, the
  monthly average over any period you choose, and the actual spend in any month.
- **Analysis.** Charts written in Python with Streamlit and Plotly: monthly spending by
  group against income, and any category's trend with a rolling average.
- **Dashboard.** Totals and monthly averages per category for any January-to-month range,
  expected amounts for your bills with a sense check, net savings paid into your investment
  account, net assets from the latest balance sheet, and dated notes.
- **Fast labelling.** Edit categories inline, and apply a label to every uncategorised
  transaction from the same merchant in one click.
- **Excel export.** The P&L and Balance Sheet for any year as one workbook, one sheet each.
- **Plain SQLite.** Query it with anything you like.

---

## Requirements

- Python 3.10 or newer
- CSV exports from your bank(s)

## Installation

```bash
git clone https://github.com/<you>/personal-finance-tracker.git
cd personal-finance-tracker
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r reqs.txt
cp -r config.example config       # then edit for your own accounts (see below)
cp -r data.example data           # folders for statements and the database, with an example statement
```

`data.example/statements/` has a made-up Barclays statement (Jan to Mar 2026) that works with
the example config, so you can try the app before adding your own. Delete
`data/statements/barclays-example-2026.csv` when you switch to real statements.

## Quick start

```bash
# 1. Describe your accounts (see "Configuring your banks" below)
#    config/data_schema.json

# 2. Copy the data folder (once; skip if you did it during installation)
cp -r data.example data

# 3. Put your CSV exports in data/statements/
#    Each filename must start with an account name from data_schema.json,
#    e.g. barclays_2026-10.csv, amex-jan.csv, starling.csv

# 4. Build the database
python backend/data_management/db_builder.py

# 5. Categorise transactions and print a coverage report
python backend/categorise.py

# 6. Start the app
python backend/server.py
```

Open <http://127.0.0.1:8000>. The **Transactions** tab lets you label anything that is
still uncategorised. The **P&L** tab shows the monthly picture. The **Balance Sheet** tab
is where you enter each month's balances. The **Dashboard** sums it up.

Whenever you download new statements, repeat steps 3 to 5, or just steps 3 and 4 followed
by the **Re-run rules** button in the app.

---

## Configuring your banks

Everything lives in `config/`, which is git-ignored because it tends to accumulate
personal information. Start from `config.example/` and edit. All five files are validated
before anything touches the database, and problems are reported with a "did you mean"
hint.

### `data_schema.json`: how to read each account's CSV

One entry per account. The key is the account name, and it is also the filename prefix
the importer looks for.

```json
{
  "barclays": {
    "direction": "positive",
    "date_format": "%d/%m/%Y",
    "column_map": {
      "Date":   "date",
      "Memo":   "vendor",
      "Amount": "amount",
      "Subcategory": "misc"
    }
  },
  "amex": {
    "direction": "negative",
    "date_format": "%d/%m/%Y",
    "column_map": {
      "Date": "date",
      "Description": "vendor",
      "Amount": "amount"
    }
  }
}
```

| Field          | Meaning |
|----------------|---------|
| `column_map`   | `{"CSV column header": "field"}`. Fields: `date`, `vendor`, `amount` (required), `category` (the bank's own category), `misc` (memo or reference), `account`. |
| `direction`    | `positive` if money out is already negative in the export. `negative` if the export is inverted (common for credit cards), and the sign is flipped on import. |
| `date_format`  | One of `%d/%m/%Y`, `%d/%m/%Y %H:%M:%S`, `%Y-%m-%d`. |

Amounts may contain currency symbols, thousands separators and spaces; they are cleaned
on import and stored as whole pence (integers). Column headers in any language work, as
long as they match the CSV exactly.

### `categories.json`: your groups and categories

```json
{
  "Income":   ["Salary", "Interest"],
  "Bills":    ["Rent", "Council Tax", "Phone"],
  "Food":     ["Groceries", "Eating out"],
  "Transport": ["Train", "Taxi"],
  "Internal Transfer": ["Between accounts", "Investment"]
}
```

- Group order is the order shown in the P&L.
- The group named `Income` is summed as income. The group named `Bills` is summed as
  fixed expenses. Every other group is discretionary.
- One category must be called `Between accounts` (any capitalisation). Automatically
  detected transfers are labelled with it, and its whole group is excluded from spending
  totals and shown as a memo line instead.
- Category names are matched case-insensitively everywhere.

### `rules.json`: keyword rules

A list, applied to every transaction that does not already have a manual label or a
detected transfer. Only `pattern` and `category` are required.

```json
[
  {"pattern": "Tesco Mobile", "category": "Phone"},
  {"pattern": "Tesco",        "category": "Groceries"},
  {"pattern": "Uber Eats",    "category": "Delivery"},
  {"pattern": "Uber",         "category": "Taxi"},
  {"pattern": "ACME Ltd",     "direction": "in", "category": "Salary"},
  {"pattern": "Apple.com/bill", "min_amount": 8.99, "max_amount": 8.99, "category": "iCloud+"},
  {"pattern": "Amazon",       "account": "amex", "category": "Shopping"}
]
```

| Key           | Meaning |
|---------------|---------|
| `pattern`     | Whole word(s) to find in the description. Case, punctuation and apostrophes are ignored, so `Sainsbury's` matches `SAINSBURYS LOCAL 1234`. `Tesco` matches `TESCO STORES` but not `TESCOS`. |
| `direction`   | `in` (money in) or `out` (money out). |
| `account`     | Only apply to this account. |
| `min_amount`, `max_amount` | In pounds, applied to the absolute value. |

If several rules match, the longest pattern wins. Ties go to the rule with more conditions.

### `bank_category_map.json`: use the bank's own categories

Some banks include a category column. Map theirs to yours and it becomes the last
fallback before "uncategorised".

```json
{"EATING_OUT": "Eating out", "GROCERIES": "Groceries"}
```

Run `python backend/categorise.py bank-categories` to list every bank category in your
data and whether it is mapped yet.

### `balance_sheet.json`: the lines of your balance sheet

Two top-level keys, `assets` and `liabilities`. Under each, a section name maps either to
a list of line items or to named subsections holding lists.

```json
{
  "assets": {
    "Current assets": {
      "Banks":   [{"name": "Current account"}, {"name": "Savings account"}],
      "Trading": [{"name": "Cash ISA"},
                  {"name": "Stocks & Shares ISA", "items": [
                    {"name": "S&P 500 ETF", "ticker": "XLON:VUSA", "unit": "shares"}]}]
    },
    "Non-current assets": [{"name": "Overseas deposit", "memo_currency": "EUR"}]
  },
  "liabilities": {
    "Current liabilities": [{"name": "Credit card"}]
  }
}
```

| Key | Meaning |
|-----|---------|
| `name` | Required. Shown in the sheet and used as the key for stored values, so renaming a line orphans its history; the Balance Sheet tab lists orphans with **Move** (to the renamed line) and **Delete**, backing up the database first. |
| `items` | Optional child lines. The parent becomes a computed subtotal. One level only. |
| `unit` | Optional, e.g. `"shares"`. Adds a quantity sub-row under the line. |
| `memo_currency` | Optional ISO code. Adds a sub-row for the amount in that currency. Display only. |
| `savings` | Optional `true`. Marks this line (and its children) as savings; reserved for the Budget tab. |
| `ticker` | Optional. Reserved for automatic pricing; not used yet. |

---

## How categorisation works

Each transaction gets a category from the first of these that applies:

| Priority | Source      | Description |
|----------|-------------|-------------|
| 1 | `manual`   | Set by you in the app or via the label importer. Never changed automatically. |
| 2 | `transfer` | The same amount leaving one account and arriving in another within 4 days. If there is more than one possible partner, nothing is guessed and the payment is reported for review. |
| 3 | `rule`     | A match in `rules.json`. |
| 4 | `bank_map` | The bank's own category, translated via `bank_category_map.json`. |
| 5 | none       | Left empty for you to label. |

Everything except manual labels is recalculated from scratch on every run, so editing a
rule and re-running is always safe.

### Importing labels from a spreadsheet

If you already categorised past transactions in a spreadsheet, export it as a CSV with
columns `Date, Memo, Amount, Category, Account` and run:

```bash
python backend/import_lablels.py path/to/labels.csv            # preview only
python backend/import_lablels.py path/to/labels.csv --apply    # save (backs up the database first)
```

Rows are matched on amount, date, account and memo similarity. Matches are saved as
manual labels. See the script's docstring for `--days`, `--loose`, `--overwrite` and
`--flip-sign`. Keep the CSV outside `data/statements/`, or the importer will try to
ingest it as a statement.

---

## The web app

`python backend/server.py` serves a single-page app on `127.0.0.1:8000`. It binds to
localhost only.

**P&L tab.** A 12-month table for a chosen year. Rows are your categories, grouped as in
`categories.json`, with totals for income, fixed expenses, discretionary expenses and net
cash flow. Below the totals, for checking only: uncategorised spend, anything labelled
with a category that is no longer in `categories.json`, and transfers between your
accounts (which should net to roughly zero). Click a group to collapse it. Click an
amount to see the transactions behind it.

**Transactions tab.** Search, filter by account, month and category, sort, and page
through results. Change a category from the dropdown on each row. Tick the checkbox to
also apply that label to every other uncategorised transaction from the same merchant in
the same direction.

**Dashboard tab.** Pick a year and a "through" month; every figure covers January to that
month inclusive, and the month defaults to the last completed one. Tiles show income,
expenses, net cash flow, average monthly expenses, average discretionary expenses, savings
(everything transferred into your investment account minus withdrawals, up to the chosen
month; the account is `SAVINGS_ACCOUNTS` in `metrics.py`), and net assets as at the latest
balance sheet month. Below, one card per group
lists each category's total and monthly average. The Bills card also has an **Expected**
column you can click to enter what each bill should cost per month, and a **Diff** column
comparing the average to it. On the right, a notes panel keeps dated notes with titles:
pick one from the dropdown, create or delete, and edits save as you type.

**Budget tab.** Enter your monthly net income at the top, then click a category's
**Target %** or **Target £** to set its target, either as a share of net income or as a
fixed amount; the other column is worked out for you and shown in grey. A percentage
target moves when net income changes, a fixed amount does not. The table also shows, per
category and group, the monthly average over a period you pick (from and to month), the
actual spend in a month you pick, and how that month compares with the target in pounds
and as a percentage (green under budget, red over). A total row sums the targets, and an unallocated
line shows what is left for savings. Income and transfer groups are not shown.

**Analysis tab.** A Streamlit page (`frontend/analysis_app.py`) shown inside the app.
`python backend/server.py` starts it for you on port 8501; add `--no-analysis` to skip it.
Pick a period with the slider; the page shows totals, monthly spending stacked by group
with income as a line, and a chosen category's monthly spend with a rolling average. The
numbers come from `backend/analysis.py`, which reads the database read-only. To work on the
page on its own, with reload on save:

```bash
streamlit run frontend/analysis_app.py      # then open http://127.0.0.1:8501
```

**Balance Sheet tab.** A 12-month grid of the lines in `balance_sheet.json`, with
subtotals at every level, total assets, total liabilities, net assets and the change from
the previous month. Click a cell to enter a balance, Enter saves, Escape cancels, empty
clears. Liabilities are entered as positive numbers. Each snapshot is dated the first
business day of its month. Share counts and memo-currency amounts have their own sub-rows.

**Re-run rules** re-applies transfer detection, rules and the bank map without touching
your manual labels. Use it after editing `rules.json`.

**Export to Excel** downloads `finance-<year>.xlsx` with a "P&L" sheet and a "Balance
Sheet" sheet laid out like the two tabs, for the year shown on the Balance Sheet tab when
that is open and the P&L year otherwise. The same export from the command line:

```bash
python backend/export.py                     # latest year -> data/exports/finance-<year>.xlsx
python backend/export.py --year 2025 --out ~/Desktop/finance-2025.xlsx
```

### API

The page is driven by a small JSON API you can call directly. Money is in whole pence,
spending negative, income positive.

| Method | Path | Purpose |
|--------|------|---------|
| GET   | `/api/meta` | groups, accounts, years, coverage |
| GET   | `/api/pnl?year=2026` | the P&L as numbers |
| GET   | `/api/transactions` | `search`, `account`, `month` (YYYY-MM), `category` (`__none__` for uncategorised), `sort`, `limit`, `offset` |
| PATCH | `/api/transactions/{txn_id}` | body `{"category": "Groceries" or null, "apply_to_merchant": false}` |
| POST  | `/api/recategorise` | re-run categorisation |
| GET   | `/api/balance_sheet?year=2026` | the balance sheet as numbers; blanks are `null` |
| PUT   | `/api/balances/{item}/{month}` | body `{"value_pence": 123456, "quantity": null, "memo_amount": null}`; a null value clears the cell |
| POST  | `/api/orphans/move` or `/api/orphans/delete` | body `{"item": "Cash ISA", "to": "T212 Cash ISA", "year": 2026}` (`to` for move only); backs up the database first. Months the new line already has stay under the old name |
| GET   | `/api/dashboard?year=2026&through=10` | totals and averages Jan..through, budgets, latest savings, notes |
| PUT   | `/api/budgets/{category}` | body `{"monthly_pence": 95000}`; Bills categories only; null clears |
| GET, POST | `/api/notes` | list notes (newest first) / create one with `{"title", "body"}` |
| GET, PUT, DELETE | `/api/notes/{id}` | read / change `title` and-or `body` / delete |
| GET   | `/api/export.xlsx?year=2026` | the P&L and Balance Sheet as an Excel workbook (download) |
| GET   | `/api/budget?start=2026-01&end=2026-06&month=2026-06` | targets vs averages over the period and spend in the month |
| PUT   | `/api/budget/net_income` | body `{"net_income_pence": 250000}` |
| PUT   | `/api/budget/targets/{category}` | body `{"percent": 12.5}` or `{"amount_pence": 95000}`; expense categories only; `{}` clears |

### Development mode

```bash
python backend/server.py --dev
```

The page reloads when any UI file (`.html`, `.js`, `.css` under `frontend/`) is saved and
the server restarts when a Python file changes.

---

## Data model

Everything is in one SQLite file, `data/database/transaction_db.db`.

**`transactions`**

| Column | Notes |
|--------|-------|
| `txn_id` | Deterministic hash of account, date, description, amount and an occurrence counter. Two identical coffees on the same day get different ids; the same row in two overlapping exports gets the same id and is stored once. |
| `date` | `YYYY-MM-DD` |
| `description` | The vendor / memo text from the bank |
| `amount_pence` | Integer. Out negative, in positive. |
| `account` | Key from `data_schema.json` |
| `category` | Your category, or NULL |
| `category_source` | `manual`, `transfer`, `rule`, `bank_map`, or NULL |
| `matched_rule` | The rule pattern that fired, if any |
| `merchant` | Cleaned merchant name (card prefixes, store numbers and reference codes removed) |
| `bank_category` | The bank's own category, if the export had one |
| `misc` | Memo / reference / extended details |
| `source_file` | Hash of the file the row first came from |

**`ingested_files`** records every file ever imported by content hash, so re-running the
importer is a no-op for files it has already seen, even if they were renamed.

**`balances`** holds the balance sheet: one row per line item per month (`item`, `month`
as `YYYY-MM`, `as_of` date, `value_pence`, optional `quantity` and `memo_amount`).
Liabilities are stored negative, so `SUM(value_pence)` for a month is net assets; the app shows them positive. A missing row is a blank cell, not zero.

**`budgets`** holds the expected monthly amount per Bills category. **`notes`** holds the
dashboard notes with a title, body and timestamps. **`targets`** holds each category's
target, as a share of net income or a fixed amount, and **`settings`** holds single values
such as net income.

---

## Project layout

```
backend/
  data_management/db_builder.py   CSV -> SQLite
  categorise.py                   categorisation engine and CLI
  balance_sheet.py                balance sheet layout, storage and totals
  metrics.py                      dashboard numbers, budgets and notes
  analysis.py                     Analysis tab numbers (DataFrames, read-only)
  export.py                       Excel export of the P&L and Balance Sheet
  import_lablels.py               spreadsheet label importer
  server.py                       FastAPI app
  tests/                          API tests on a synthetic database
config.example/                   starter schema, categories, rules, bank map
config/                           your copy of the above (git-ignored)
frontend/index.html               the UI shell: header and one section per tab, no build step
frontend/app.js                   loads each page into its tab, tab switching, header buttons
frontend/shared/                  styles and helpers used by several pages
frontend/pages/<page>/            one folder per tab: <page>.html, <page>.js, <page>.css
frontend/analysis_app.py          the Analysis tab (Streamlit)
.streamlit/config.toml            Streamlit settings: light/dark themes, reload on save
data.example/                     folder layout and an example statement
data/                             your copy: statements and database (git-ignored)
```

## Running the tests

```bash
pytest backend/tests -v
```

The tests build a throwaway database in a temp folder. They never touch `data/`.

---

## Privacy

- The server listens on `127.0.0.1` only. Do not change this unless you understand the
  implications.
- `data/` and `config/` are git-ignored. Statements, the database, label exports and your
  rules (which tend to name your employer, landlord and yourself) stay local. Only
  `config.example/` is committed.

## Roadmap

See [NOTES.md](NOTES.md) for the original plan, current status and planned work:
visualisations, a savings calculator, suggested balances derived from transactions, an ML
categoriser, cash flow forecasting and portfolio tracking.

## Contributing

Issues and pull requests are welcome. Please:

- Keep money as integer pence in the database and API. Format only in the UI.
- Validate config up front and fail with a readable list of problems.
- Never let anything automatic overwrite a `manual` label.
- Add a test in `backend/tests/` for behaviour changes. Tests must not depend on real data.

## License

No license file has been added yet. Until one is, all rights are reserved by the author.
