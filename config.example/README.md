# Example configuration

Copy this folder to `config/` and edit it for your own accounts:

    cp -r config.example config

`config/` is git-ignored because `rules.json` usually ends up containing personal
information (your employer, your landlord, your own name for transfer detection).

| File | What to change |
|------|----------------|
| `data_schema.json` | One entry per account. The key is the filename prefix of that account's CSV exports. Set `column_map` to the exact column headers in the export. Included examples: Barclays, Starling, Amex, Revolut (Italian export), Trading 212. |
| `categories.json` | Your groups and categories. Keep a group called `Income`, a group called `Bills` (fixed expenses), and a category called `Between Accounts` somewhere (transfers). |
| `rules.json` | Keyword rules. Replace the `YOUR ...` placeholders at the bottom, or delete them. |
| `bank_category_map.json` | Only needed if one of your banks includes a category column. |
| `balance_sheet.json` | The lines of your balance sheet, in display order. See below. |

## `balance_sheet.json`

Two top-level keys, `assets` and `liabilities`. Under each, a section name maps either
to a list of line items, or to named subsections that each hold a list:

```json
"assets": {
  "Current assets": {
    "Banks":   [{"name": "Current account"}],
    "Trading": [{"name": "Stocks & Shares ISA", "items": [
                  {"name": "S&P 500 ETF", "ticker": "XLON:VUSA", "unit": "shares"}]}]
  },
  "Non-current assets": [{"name": "Car"}]
}
```

A line item is an object with:

| Key | Meaning |
|-----|---------|
| `name` | Required. Shown in the sheet and used as the key for stored values, so renaming it orphans old entries. Move them onto the new name (or delete them) from the list under the Balance Sheet tab. |
| `items` | Optional. Child items. The parent becomes a computed subtotal and has no value of its own. One level only. |
| `unit` | Optional, e.g. `"shares"`. Adds a quantity sub-row under the item. |
| `memo_currency` | Optional ISO code, e.g. `"EUR"`. Adds a sub-row for the amount in that currency. Display only; totals use the GBP value. |
| `savings` | Optional `true`. Counts this line (and its children) towards the "savings" figure on the Dashboard. |
| `trading` | Optional `true` on a parent line. The Analysis tab fetches prices for the `ticker` of each of its children. |
| `ticker` | Optional. Not used yet; reserved for automatic pricing. |

Values are entered month by month in the app's Balance Sheet tab. Liabilities are entered
as positive numbers and subtracted. A missing value shows as blank, not zero.

## `archived.json` (optional)

Rows hidden from the P&L and Balance Sheet tabs. The app's **Archive** buttons write it, and
you can edit it by hand. Archived rows still count in every total, and "Show archived" brings
them back on screen. Archiving a balance-sheet parent hides its children too.

```json
{"pnl": ["Old gym"], "balance_sheet": ["Closed current account"]}
```

Run `python backend/categorise.py` after editing. Problems in these files are reported
with line-by-line hints before anything in the database changes.
