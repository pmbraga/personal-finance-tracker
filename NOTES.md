# First day configurations

You will need to set up a four configuration files before you can start using Materiality. Ths cofigurations will allow the software to analyse you data more efficiently.

(Note: I plan to make this automated in the future.)

## Configuring your banks

Everything lives in `config/`. All five files are validated
before anything touches the database, and problems are reported with a "did you mean"
hint.

### `data_schema.json`: defines a common data schema for all your bank statements.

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


### `categories.json`: defines your own categories based on what makes sense to you. 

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

### `rules.json`: set of conditions for rules based categorisation, thought to deal with the bulk of high-frequency/high-amount transactions that don't change often (like bills and salary)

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
| 5 | `ml`       | ML based categorised built on your own transactions. |
| 6 | none       | Left empty for you to label. |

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

### App tabs

**P&L tab.** A 12-month table for a chosen year. Rows are your categories, grouped as in
`categories.json`, with totals for income, fixed expenses, discretionary expenses and net
cash flow. Below the totals, for checking only: uncategorised spend, anything labelled
with a category that is no longer in `categories.json`, and transfers between your
accounts.

**Transactions tab.** Search, filter by account, month and category, sort, and page
through results.

**Dashboard tab.** For quick comparisons of expcted expenditure and actual expenditure for 
different time frames. Pick a year and a "through" month; every figure covers January to that
month inclusive, and the month defaults to the last completed one. The Bills card also 
has an **Expected** column you can click to enter what each bill should cost per month, 
and a **Diff** column  comparing the average to it. On the right, a notes panel keeps
dated notes with titles: pick one from the dropdown, create or delete, and edits save 
as you type.

**Budget tab.** To set up a target budget for each category either as an absolute amount or
as a percentage of the net income you specify at the top. The net income is left as an input
so you can also experiment and test other scenarious.

**Analysis tab.** Provides analytics and insights into your spending, saving and investments. It
was purposefully built using Streamlit to be modular and easy to modify/expand for your specific
needs.

```bash
streamlit run frontend/analysis_app.py      # then open http://127.0.0.1:8501
```

**Balance Sheet tab.** Lists total assets, total liabilities, net assets and the change from
the previous month. Thought to be filled through the UI each month, with the data being saved
in the database every time a new value/asset/liability is included.

### Extra UI functionalities

**Re-run rules** re-applies transfer detection, rules and the bank map without touching
your manual labels. Use it after editing `rules.json`.

**Export to Excel** downloads `finance-<year>.xlsx` with a "P&L" sheet and a "Balance
Sheet" sheet laid out like the two tabs, for the year shown on the Balance Sheet tab when
that is open and the P&L year otherwise. The same export from the command line:

```bash
python backend/export.py                     # latest year -> data/exports/finance-<year>.xlsx
python backend/export.py --year 2025 --out ~/Desktop/finance-2025.xlsx
```

### Development mode

```bash
python backend/server.py --dev
```

The page reloads when any UI file (`.html`, `.js`, `.css` under `frontend/`) is saved and
the server restarts when a Python file changes.