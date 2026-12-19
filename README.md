# Materiality - Personal Finance Tracker

A self-hosted, local-only personal finance tracker. It uses no cloud storage and needs no API keys. It is meant to be a simple and expandable alternative to Microsoft Excel.

Summary:

- **Any bank, any CSV.** Describe each account's export format in one JSON file.
- **Idempotent imports.** Re-run as often as you like. Duplicate files and overlapping
  exports are detected and skipped.
- **Layered categorisation.** Transaction categorisation happens in steps, starting with a rules based categorisation, importing your bank's own categories, an ML-powered automatic categoriser, and finishing with manual inputs for transactions that couldn't be mapped.
- **Excel export.** The P&L and Balance Sheet for any year as one workbook, one sheet each.
- **Plain SQLite.** Data stored in a `.db` database for quick and modular querying.


User Interface:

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

---

## Requirements

- Python 3.10 or newer
- CSV exports from your bank(s)

## Installation

```bash
git clone https://github.com/<you>/personal-finance-tracker.git

chmod +x personal-finance-tracker/setup.sh
./personal-finance-tracker/setup.sh
```

This will install the nessary python libraries and create the `data` and `config` directories where you will put your own data.

## Quick start


1. Describe your accounts (see "Configuring your banks" below)
config/data_schema.json


2. Put your CSV exports in data/statements/
Each filename must start with an account name from data_schema.json,
e.g. barclays_2026-10.csv, amex-jan.csv, starling.csv

```bash
# 3. Build the database
python backend/data_management/db_builder.py

# 4. Categorise transactions and print a coverage report
python backend/categorise.py

# 5. Start the app
python backend/server.py
```

Open <http://127.0.0.1:8000>. The **Transactions** tab lets you label anything that is
still uncategorised. The **P&L** tab shows the monthly picture. The **Balance Sheet** tab
is where you enter each month's balances. The **Dashboard** sums it up.

Whenever you download new statements, repeat steps 3 to 5, or just steps 3 and 4 followed
by the **Re-run rules** button in the app.

## Set-up directions

Initial set up directions, including how to create your own bank categories, and set up your statements data schame and ML categoriser are available in `NOTES.md`.

Development notes written while building this project for further expansion are in `DEVELOPMENT_NOTES.md`.

## Running the tests

```bash
pytest backend/tests -v
```

The tests build a throwaway database in a temp folder. They never touch `data/`.

## License

No license file has been added yet. Until one is, all rights are reserved by the author.
