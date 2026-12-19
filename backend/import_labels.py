"""
import_labels.py - copy categories from your old spreadsheet (exported as a CSV) onto the
matching transactions in the database.

CSV COLUMNS (any order, any capitalisation):   Date, Memo, Amount, Category, Account

USAGE (from the project folder)
    python backend/import_labels.py data/labels/2026.csv            PREVIEW: shows what would happen
    python backend/import_labels.py data/labels/2026.csv --apply    save the labels (backs up the database first)

    --days N      accept a date up to N days away (default 0 = exact date only)
    --loose       also accept a transaction that matches on date + amount + account when the
                  memo is different, but only if there is exactly one such transaction
    --overwrite   replace a category you set by hand that differs from the CSV (default: keep yours)
    --flip-sign   use this if your spreadsheet shows spending as positive

Keep the CSV out of data/statements/, because db_builder.py reads everything in that folder.
Put it in data/labels/ instead.

HOW A CSV ROW FINDS ITS TRANSACTION
    It must have the same AMOUNT, the same DATE (or within --days), the same ACCOUNT, and a
    similar MEMO (compared with the transaction's description and its memo/reference).
    Each transaction is used at most once, so two identical coffees need two CSV rows.
    The Account column may be a longer name: "Amex Gold" matches the account "amex".
    If your names are different, add them to ACCOUNT_ALIASES below.

WHAT HAPPENS TO A MATCH
    The category is saved as a MANUAL label, so categorise.py will never change it.
    Run categorise.py afterwards to handle everything the CSV didn't cover.
"""
import argparse
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd

from categorise import (CATEGORIES_FILE, DB_FILE, clean_merchant, ensure_schema, find_category,
                        load_categories, money, normalise, set_manual)

# If your spreadsheet calls an account something the database doesn't, map it here (lower case):
#     "current account": "barclays",
ACCOUNT_ALIASES = { "Barclays": "barclays", "Amex": "amex", "Starling": "starling"
}

REQUIRED = ["date", "memo", "amount", "category", "account"]


# ---------------------------------------------------------------------------
# Reading the CSV
# ---------------------------------------------------------------------------
def read_labels(csv_file):
    # sep=None lets pandas detect commas, tabs or semicolons; utf-8-sig removes a hidden BOM
    raw = pd.read_csv(csv_file, dtype=str, sep=None, engine="python",
                      encoding="utf-8-sig", keep_default_na=False)
    raw.columns = raw.columns.str.strip().str.lower()
    missing = [c for c in REQUIRED if c not in raw.columns]
    if missing:
        raise ValueError(f"{Path(csv_file).name}: missing column(s) {missing}; "
                         f"the file has {list(raw.columns)}")
    return raw


def parse_day(text):
    """'04/03/2026' -> 4 March 2026 (day first, like UK banks). ISO dates also work."""
    day = pd.to_datetime(text.strip(), dayfirst=True, errors="coerce")
    return None if pd.isna(day) else day.date()


def parse_pence(text):
    """'(12.40)', '-12.40', '£1,234.56' -> whole pence. Brackets mean negative, like your sheet."""
    s = text.strip()
    negative = s.startswith("(") and s.endswith(")")
    try:
        pence = round(float(re.sub(r"[£,\s()]", "", s)) * 100)
    except ValueError:
        return None
    return -abs(pence) if negative else pence


def resolve_account(label, known_accounts):
    """Database account for a spreadsheet label. '*' = label is blank (any account). None = unknown."""
    label = normalise(label)
    if not label:
        return "*"
    aliases = {normalise(k): v for k, v in ACCOUNT_ALIASES.items()}
    if label in aliases:
        return aliases[label]
    hits = [a for a in known_accounts if f" {normalise(a)} " in f" {label} "]
    return max(hits, key=len) if hits else None


def parse_rows(raw, categories, known_accounts, flip_sign):
    rows = []
    for i, rec in enumerate(raw.to_dict("records")):
        row = {"line": i + 2, "memo": rec["memo"].strip(), "status": "pending", "match": None,
               "loose": False, "detail": ""}               # line 1 is the header
        day, pence = parse_day(rec["date"]), parse_pence(rec["amount"])
        category = find_category(rec["category"], categories)
        account = resolve_account(rec["account"], known_accounts)
        if day is None or pence is None:
            row.update(status="unreadable", detail=f"date {rec['date']!r}, amount {rec['amount']!r}")
        elif not rec["category"].strip():
            row["status"] = "blank_category"
        elif category is None:
            row.update(status="bad_category", detail=rec["category"].strip())
        elif account is None:
            row.update(status="bad_account", detail=rec["account"].strip())
        else:
            row.update(date=day, amount=-pence if flip_sign else pence, category=category, account=account)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Matching CSV rows to database transactions
# ---------------------------------------------------------------------------
def load_db_rows(con):
    """Return ({amount_pence: [transactions]}, {account names})."""
    by_amount, accounts = defaultdict(list), set()
    for txn_id, day, account, description, misc, amount, category, source in con.execute(
            "SELECT txn_id, date, account, description, misc, amount_pence, category, category_source "
            "FROM transactions ORDER BY date, rowid"):
        by_amount[amount].append({"txn_id": txn_id, "date": datetime.strptime(day, "%Y-%m-%d").date(),
                                  "account": account, "texts": [description, misc or ""],
                                  "category": category, "source": source, "description": description})
        accounts.add(account)
    return by_amount, accounts


def text_score(a, b):
    """How alike two memos are: 3 identical, 2 one contains the other, 1 close, 0 different."""
    a, b = normalise(a), normalise(b)
    if not a or not b:
        return 0
    if a == b:
        return 3
    if a in b or b in a:
        return 2
    ca, cb = clean_merchant(a), clean_merchant(b)       # ignore store numbers and card prefixes
    return 1 if ca == cb or SequenceMatcher(None, ca, cb).ratio() >= 0.8 else 0


def memo_score(memo, txn):
    return max(text_score(memo, t) for t in txn["texts"])


def candidates(row, by_amount, used, distance):
    return [t for t in by_amount.get(row["amount"], [])
            if t["txn_id"] not in used
            and abs((t["date"] - row["date"]).days) == distance
            and row["account"] in ("*", t["account"])]


def match_rows(rows, by_amount, loose, days):
    """Give each CSV row at most one transaction, and each transaction to at most one row."""
    used = set()
    for need_memo in (True, False):          # first the careful matches, then (optionally) the loose ones
        for distance in range(days + 1):     # exact dates before nearby dates
            for row in rows:
                if row["status"] != "pending":
                    continue
                found = candidates(row, by_amount, used, distance)
                if need_memo:
                    scored = [(memo_score(row["memo"], t), t) for t in found]
                    scored = [pair for pair in scored if pair[0] > 0]
                    pick = max(scored, key=lambda pair: pair[0])[1] if scored else None
                else:
                    pick = found[0] if len(found) == 1 else None   # never guess between several
                if pick:
                    used.add(pick["txn_id"])
                    row.update(match=pick, loose=not need_memo,
                               status="matched" if (need_memo or loose) else "possible")
    for row in rows:
        if row["status"] == "pending":
            row["status"] = "not_found"
    return used


def classify(rows, overwrite):
    """Decide what to do with each matched row: label it, leave it, or flag a conflict."""
    for row in rows:
        if row["status"] != "matched":
            continue
        txn = row["match"]
        current, manual = txn["category"], txn["source"] == "manual"
        if current == row["category"] and manual:
            row["status"] = "unchanged"
        elif current and manual and not overwrite:
            row["status"] = "conflict"
        else:
            row["status"] = "label"
            row["was"] = "uncategorised" if current is None else ("manual" if manual else "automatic")


def count_matches_if_flipped(rows, by_amount, used, days):
    """How many unmatched rows would match if their sign were reversed?"""
    n = 0
    for row in rows:
        if row["status"] != "not_found":
            continue
        n += any(t["txn_id"] not in used and abs((t["date"] - row["date"]).days) <= days
                 and row["account"] in ("*", t["account"]) and memo_score(row["memo"], t) > 0
                 for t in by_amount.get(-row["amount"], []))
    return n


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------
def backup_database(db_file):
    folder = Path(db_file).parent / "backups"
    folder.mkdir(exist_ok=True)
    base = f"{Path(db_file).stem}-{datetime.now():%Y%m%d-%H%M%S}"
    target, n = folder / f"{base}.db", 1
    while target.exists():               # two backups in the same second must not overwrite each other
        n += 1
        target = folder / f"{base}-{n}.db"
    source, copy = sqlite3.connect(db_file), sqlite3.connect(target)
    with copy:
        source.backup(copy)
    source.close()
    copy.close()
    return target


def import_labels(csv_file, db_file=DB_FILE, categories_file=CATEGORIES_FILE, apply=False,
                  loose=False, days=0, overwrite=False, flip_sign=False, verbose=True):
    categories = load_categories(categories_file)
    raw = read_labels(csv_file)
    if not Path(db_file).exists():
        raise FileNotFoundError(f"{db_file} not found. Run db_builder.py first.")

    con = sqlite3.connect(db_file)
    try:
        with con:
            ensure_schema(con)
        by_amount, accounts = load_db_rows(con)
        rows = parse_rows(raw, categories, accounts, flip_sign)
        used = match_rows(rows, by_amount, loose, days)
        classify(rows, overwrite)
        counts = Counter(r["status"] for r in rows)
        flipped = count_matches_if_flipped(rows, by_amount, used, days)

        backup = None
        if apply:
            to_label = defaultdict(list)
            for r in rows:
                if r["status"] == "label":
                    to_label[r["category"]].append(r["match"]["txn_id"])
            if to_label:
                backup = backup_database(db_file)
                for category, ids in to_label.items():
                    set_manual(con, ids, category, categories)

        result = {"counts": counts, "rows": rows, "flipped": flipped, "applied": apply,
                  "backup": backup, "csv": Path(csv_file).name}
        if verbose:
            report(result)
        return result
    finally:
        con.close()


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------
def report(result):
    rows, c = result["rows"], result["counts"]
    was = Counter(r["was"] for r in rows if r["status"] == "label")
    skipped = c["blank_category"] + c["bad_category"] + c["bad_account"] + c["unreadable"]
    print(f"\nRead {len(rows)} rows from {result['csv']}\n")
    print(f"{'Saved' if result['applied'] else 'Will label':<18}{c['label']:>5}   "
          f"({was['uncategorised']} were uncategorised, {was['automatic']} replace an automatic "
          f"category, {was['manual']} replace your manual one)")
    print(f"{'Already correct':<18}{c['unchanged']:>5}")
    print(f"{'Conflicts':<18}{c['conflict']:>5}   your manual label is different (kept unless --overwrite)")
    print(f"{'Possible matches':<18}{c['possible']:>5}   date, amount and account match but the memo differs (add --loose)")
    print(f"{'Not found':<18}{c['not_found']:>5}   no unused transaction with that date, amount and account")
    print(f"{'Skipped':<18}{skipped:>5}   (blank category {c['blank_category']}, unknown category "
          f"{c['bad_category']}, unknown account {c['bad_account']}, unreadable {c['unreadable']})")

    def show(title, status, text, limit=10):
        chosen = [r for r in rows if r["status"] == status]
        if chosen:
            print(f"\n{title}")
            for r in chosen[:limit]:
                print(f"  line {r['line']:<4} {text(r)}")
            if len(chosen) > limit:
                print(f"  ... and {len(chosen) - limit} more")

    row_text = lambda r: f"{r['date']}  {money(r['amount']):>10}  {r['account']:<9} {r['memo'][:40]}"
    show("Conflicts (CSV says -> database has):", "conflict",
         lambda r: f"{r['memo'][:30]}: {r['category']} -> {r['match']['category']}")
    show("Possible matches (memo differs):", "possible",
         lambda r: f"{row_text(r)}   vs   {r['match']['description'][:30]}")
    show("Not found:", "not_found", row_text)
    show("Unreadable rows:", "unreadable", lambda r: r["detail"])
    for title, status in (("Unknown categories (not in categories.json)", "bad_category"),
                          ("Unknown accounts (add to ACCOUNT_ALIASES?)", "bad_account")):
        names = Counter(r["detail"] for r in rows if r["status"] == status)
        if names:
            print(f"\n{title}:")
            for name, n in names.most_common(10):
                print(f"  {n:>4} x {name}")
    if result["flipped"] and result["flipped"] >= max(1, c["label"] + c["unchanged"] + c["conflict"]):
        print(f"\nHINT: {result['flipped']} unmatched rows would match with the sign reversed. "
              f"Your spreadsheet probably shows spending as positive: re-run with --flip-sign.")

    print()
    if result["applied"]:
        print(f"Saved {c['label']} label(s)." + (f" Backup: {result['backup']}" if result["backup"] else ""))
        print("Next: run backend/categorise.py to categorise everything the CSV didn't cover.")
    else:
        print("PREVIEW ONLY - nothing was saved. Re-run with --apply to save these labels.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Copy categories from a spreadsheet CSV onto the database")
    parser.add_argument("csv", type=Path)
    parser.add_argument("--apply", action="store_true", help="save the labels (default is a preview)")
    parser.add_argument("--days", type=int, default=0, help="accept dates up to this many days apart")
    parser.add_argument("--loose", action="store_true", help="accept date+amount+account matches with a different memo")
    parser.add_argument("--overwrite", action="store_true", help="replace differing manual labels")
    parser.add_argument("--flip-sign", action="store_true", help="the CSV shows spending as positive")
    a = parser.parse_args()
    import_labels(a.csv, apply=a.apply, loose=a.loose, days=a.days, overwrite=a.overwrite, flip_sign=a.flip_sign)