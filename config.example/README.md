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

Run `python backend/categorise.py` after editing. Problems in these files are reported
with line-by-line hints before anything in the database changes.
