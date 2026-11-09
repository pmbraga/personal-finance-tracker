"""
db_builder.py - turn your bank statement CSVs into one SQLite database.

WHERE THINGS LIVE (all found automatically, so you can run this from any folder)
    config/data_schema.json                  describes the CSV columns of each account
    data/statements/                         put your CSV exports here
    data/database/transaction_db.db          created / updated for you

FILE NAMING
    Each CSV's filename must START with an account name from data_schema.json,
    e.g.  barclays_2026-10.csv   Amex-jan.csv   starling.csv
    (upper/lower case doesn't matter)

USAGE (from the project folder)
    python backend/data_management/db_builder.py

It is safe to run as often as you like. Files already ingested are skipped, and
rows that appear in two overlapping exports are only stored once.
"""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]      # the personal-finance-tracker/ folder
SCHEMA_FILE = PROJECT_ROOT / "config" / "data_schema.json"
STATEMENTS_DIR = PROJECT_ROOT / "data" / "statements"
DB_FILE = PROJECT_ROOT / "data" / "database" / "transaction_db.db"

# Names allowed on the right-hand side of "column_map" in data_schema.json
REQUIRED_FIELDS = {"date", "vendor", "amount"}
ALLOWED_FIELDS = REQUIRED_FIELDS | {"category", "misc", "account"}

TABLES = """
CREATE TABLE IF NOT EXISTS transactions (
    txn_id        TEXT PRIMARY KEY,  -- fingerprint of the transaction (stops duplicates)
    date          TEXT NOT NULL,     -- YYYY-MM-DD
    description   TEXT NOT NULL,     -- merchant / vendor
    amount_pence  INTEGER NOT NULL,  -- money out is negative, money in is positive
    account       TEXT NOT NULL,     -- barclays / starling / amex
    category      TEXT,              -- YOUR category (leave empty; filled in later)
    bank_category TEXT,              -- category the bank supplied, kept separately
    misc          TEXT,              -- memo / reference / extended details
    source_file   TEXT               -- hash of the file the row first came from
);
CREATE TABLE IF NOT EXISTS ingested_files (
    file_hash   TEXT PRIMARY KEY,    -- fingerprint of the file's contents
    filename    TEXT NOT NULL,
    account     TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    rows_read   INTEGER,
    rows_added  INTEGER
);
"""


# ---------------------------------------------------------------------------
# FUNCTION 1: read data_schema.json
# ---------------------------------------------------------------------------
def load_schema(schema_file=SCHEMA_FILE):
    """Read the JSON and return {account: {"direction": ..., "column_map": {...}}}.

    "column_map" says which CSV column holds which piece of information.
    "direction" is the sign convention of that account's export:
        "positive" -> already right: money out is negative, money in is positive
        "negative" -> inverted (e.g. Amex): the sign gets flipped on import
    Typos in the JSON are reported here, before any file is touched.
    """
    with open(schema_file, encoding="utf-8") as f:
        schema = json.load(f)

    problems = []
    for account, cfg in schema.items():
        if cfg.get("direction") not in ("positive", "negative"):
            problems.append(f"{account}: direction must be 'positive' or 'negative'")
        fields = list(cfg.get("column_map", {}).values())
        for field in fields:
            if field not in ALLOWED_FIELDS:
                problems.append(f"{account}: unknown field '{field}' "
                                f"(allowed: {sorted(ALLOWED_FIELDS)})")
        for field in sorted(REQUIRED_FIELDS - set(fields)):
            problems.append(f"{account}: no column is mapped to '{field}'")
    if problems:
        raise ValueError("Problems in data_schema.json:\n  - " + "\n  - ".join(problems))
    return schema


# ---------------------------------------------------------------------------
# Helper: read ONE csv into a clean table using one account's schema
# ---------------------------------------------------------------------------
def read_statement(path, cfg):
    """Return a DataFrame with: date, description, amount_pence, bank_category, misc."""
    # Read everything as text first; utf-8-sig removes the hidden marker some banks add
    raw = pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    raw.columns = raw.columns.str.strip()

    column_map = cfg["column_map"]
    date_format = cfg["date_format"]
    missing = [col for col in column_map if col not in raw.columns]
    if missing:
        raise ValueError(f"expected column(s) {missing} but the file has {list(raw.columns)}")

    # Keep only the mapped columns and rename them to our standard names
    df = raw[list(column_map)].rename(columns=column_map)

    # Convert dates (day-first, UK style) and amounts; stop loudly if any row is unreadable
    if date_format in ["%d/%m/%Y %H:%M:%S", "%d/%m/%Y"]:
        dates = pd.to_datetime(df["date"].str.strip(), dayfirst=True, errors="coerce")

    elif date_format in ["%Y-%m-%d"]:
        dates = pd.to_datetime(df["date"].str.strip(), errors="coerce")

    amounts = pd.to_numeric(df["amount"].str.replace(r"[£,\s]", "", regex=True), errors="coerce")
    bad = dates.isna() | amounts.isna()
    if bad.any():
        lines = [int(i) + 2 for i in df.index[bad][:5]]  # +2: header is line 1
        raise ValueError(f"{int(bad.sum())} row(s) have an unreadable date or amount "
                         f"(first ones on CSV lines {lines})")

    # Store money as whole pence (no float rounding problems) and fix the sign
    pence = (amounts * 100).round().astype("int64")
    if cfg["direction"] == "negative":
        pence = -pence

    return pd.DataFrame({
        "date": dates.dt.strftime("%Y-%m-%d"),
        "description": df["vendor"].str.strip(),
        "amount_pence": pence,
        "bank_category": df["category"].str.strip() if "category" in df else "",
        "misc": df["misc"].str.strip() if "misc" in df else "",
    })


# ---------------------------------------------------------------------------
# FUNCTION 2: loop over data/statements, ingest each file, build the database
# ---------------------------------------------------------------------------
def build_database(schema_file=SCHEMA_FILE, statements_dir=STATEMENTS_DIR, db_file=DB_FILE):
    schema = load_schema(schema_file)

    Path(db_file).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_file)
    con.executescript(TABLES)  # creates the tables the first time, does nothing after

    for path in sorted(Path(statements_dir).iterdir()):
        # Ignore folders and hidden files (.DS_Store etc.). Anything else that isn't
        # a CSV is reported, never silently ignored. ".CSV" counts as a CSV.
        if path.is_dir() or path.name.startswith("."):
            continue
        if path.suffix.lower() != ".csv":
            print(f"SKIPPED  {path.name}: not a .csv file")
            continue

        # 1. Which account is this file? Match the start of the filename to the schema.
        account = next((a for a in schema if path.name.lower().startswith(a.lower())), None)
        if account is None:
            print(f"SKIPPED  {path.name}: filename doesn't start with {list(schema)}")
            continue

        # 2. Have we ingested this exact file before? (compares contents, not the name)
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        earlier = con.execute("SELECT filename FROM ingested_files WHERE file_hash = ?",
                              (file_hash,)).fetchone()
        if earlier:
            same = earlier[0] == path.name
            print(f"SKIPPED  {path.name}: " + ("already ingested" if same else
                  f"identical contents to {earlier[0]}, which was already ingested"))
            continue

        try:
            df = read_statement(path, schema[account])
        except Exception as e:  # one bad file shouldn't stop the others
            print(f"FAILED   {path.name}: {e}")
            continue
        if df.empty:
            print(f"SKIPPED  {path.name}: no transactions in the file (headers only)")
            continue

        # 3. Give every row a fingerprint. If a row's fingerprint is already in the
        #    database (e.g. it appeared in an earlier, overlapping export) it's ignored.
        #    The counter keeps two genuinely identical rows (two £2.50 coffees on the
        #    same day) apart: they become occurrence 1 and occurrence 2.
        rows, seen = [], {}
        for r in df.to_dict("records"):
            key = f"{account}|{r['date']}|{r['description']}|{r['amount_pence']}"
            seen[key] = seen.get(key, 0) + 1
            txn_id = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()
            rows.append((txn_id, r["date"], r["description"], r["amount_pence"], account,
                         r["bank_category"] or None, r["misc"] or None, file_hash))

        # 4. Save the rows and the file record together: all or nothing.
        with con:
            before = con.total_changes
            con.executemany(
                """INSERT OR IGNORE INTO transactions
                   (txn_id, date, description, amount_pence, account,
                    bank_category, misc, source_file)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", rows)
            added = con.total_changes - before
            con.execute("INSERT INTO ingested_files VALUES (?, ?, ?, ?, ?, ?)",
                        (file_hash, path.name, account,
                         datetime.now(timezone.utc).isoformat(), len(rows), added))
        print(f"INGESTED {path.name} ({account}): {len(rows)} rows read, "
              f"{added} added, {len(rows) - added} duplicates skipped")

    total = con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    con.close()
    print(f"\nDatabase: {db_file}  ({total} transactions)")


if __name__ == "__main__":
    build_database()