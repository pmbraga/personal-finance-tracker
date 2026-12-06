"""
categorise.py - give every transaction in the database a category.

Run it after db_builder.py, as often as you like:

    python backend/categorise.py                   categorise everything and print a report
    python backend/categorise.py bank-categories   list the categories your banks use, and which are mapped

HOW A CATEGORY IS CHOSEN (the first one that applies wins)
    1. manual     a category you set yourself. This script never changes it.
    2. transfer   the same money leaving one account and arriving in another
    3. rule       a rule in rules.json
    4. bank_map   the bank's own category, translated by bank_category_map.json
    5. ml         a machine-learning model's guess, if one is linked in ML_MODEL below
                  and it is at least ML_MIN_CONFIDENCE sure
    6. (nothing)  left empty, for you to review

Everything except manual categories is recalculated on every run, so editing a rule
and re-running is always safe.

FILES (in the config/ folder)
    categories.json          your groups and categories
    rules.json               your matching rules (format below)
    bank_category_map.json   {"BANK CATEGORY": "Your category"}

RULES FORMAT - rules.json is a list; only "pattern" and "category" are required:
    {"pattern": "Tesco Mobile", "category": "Phone"}
    {"pattern": "Bob", "min_amount": 500, "category": "Rent"}      # only payments of 500 or more
    {"pattern": "HT Digital", "direction": "in", "category": "ht.digital"}
    {"pattern": "Uber", "account": "amex", "category": "Taxi"}

    pattern     whole word(s) to look for in the description. Case, punctuation and
                apostrophes are ignored: "Sainsbury's" matches "SAINSBURYS LOCAL 1234".
                "Tesco" matches "TESCO STORES" but not "TESCOS".
    direction   "in" (money in) or "out" (money out)
    account     only apply to this account (a key from data_schema.json)
    min_amount  only apply to amounts at least this big, in pounds (money in or out)
    max_amount  only apply to amounts at most this big, in pounds
    category    must exist in categories.json

    If several rules match, the one with the LONGEST pattern wins ("Tesco Mobile" beats
    "Tesco"). If patterns are the same length, the one with MORE conditions wins.
"""
import argparse
import difflib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]      # the personal-finance-tracker/ folder
BACKEND_DIR = Path(__file__).resolve().parent
DB_FILE = PROJECT_ROOT / "data" / "database" / "transaction_db.db"
CONFIG_DIR = PROJECT_ROOT / "config"
CATEGORIES_FILE = CONFIG_DIR / "categories.json"
RULES_FILE = CONFIG_DIR / "rules.json"
BANK_MAP_FILE = CONFIG_DIR / "bank_category_map.json"

TRANSFER_CATEGORY = "Between accounts"   # given to automatically detected transfers (any capitalisation
                                         # in categories.json is fine; its group is excluded from spending)
TRANSFER_WINDOW_DAYS = 4                 # how far apart the two halves of a transfer may be

# The machine-learning model used last. Train and compare models with ml/ml_categoriser.py, then
# paste the path of the one you pick here (relative to the project folder). None = no ML step.
ML_MODEL = "/Users/pedrobraga/Documents/personal-finance-tracker/data/ml_models/2026-12-06_152303/tf_idf__gradient_boosted_tree.joblib"
ML_MIN_CONFIDENCE = 0.6                  # below this the transaction stays uncategorised for you to review

# Columns this script adds to the transactions table (db_builder.py doesn't need to know)
NEW_COLUMNS = {"merchant": "TEXT", "category_source": "TEXT", "matched_rule": "TEXT"}

# Text banks and payment processors put in front of the merchant name
PREFIXES = ["CARD PAYMENT TO ", "DIRECT DEBIT TO ", "PAYMENT TO ", "SQ ", "SUMUP ",
            "ZETTLE ", "PAYPAL ", "PP ", "SP ", "CRV ", "IZ ", "TST "]

RULE_KEYS = {"pattern", "category", "account", "direction", "min_amount", "max_amount"}
SOURCES = ["manual", "transfer", "rule", "bank_map", "ml", "uncategorised"]


# ---------------------------------------------------------------------------
# Step 1: categories and database preparation
# ---------------------------------------------------------------------------
def load_categories(path=CATEGORIES_FILE):
    """Read categories.json and return {category: group}, e.g. {"Rent": "Bills", ...}."""
    with open(path, encoding="utf-8") as f:
        groups = json.load(f)
    lookup = {}
    for group, names in groups.items():
        for name in names:
            if name in lookup:
                raise ValueError(f"categories.json: '{name}' is in both '{lookup[name]}' and '{group}'")
            lookup[name] = group
    return lookup


def find_category(name, categories):
    """Case-insensitive lookup. Returns the category as spelled in categories.json, or None."""
    wanted = str(name).strip().lower()
    return next((c for c in categories if c.lower() == wanted), None)


def transfer_category(categories):
    """The transfer category as spelled in categories.json, or a clear error if it is missing."""
    canonical = find_category(TRANSFER_CATEGORY, categories)
    if canonical is None:
        raise ValueError(f"categories.json must contain a '{TRANSFER_CATEGORY}' category (in any group) "
                         f"so transfers between your accounts can be excluded from spending")
    return canonical


def transfer_group(categories):
    """The group that holds the transfer category. Everything in it is left out of spending figures."""
    return categories[transfer_category(categories)]


def _hint(name, categories):
    close = difflib.get_close_matches(str(name), list(categories), n=1)
    return f" (did you mean '{close[0]}'?)" if close else ""


def ensure_schema(con):
    """Add the columns this script needs to the transactions table (safe to repeat)."""
    existing = {row[1] for row in con.execute("PRAGMA table_info(transactions)")}
    if not existing:
        raise RuntimeError("No transactions table found. Run db_builder.py first.")
    for column, kind in NEW_COLUMNS.items():
        if column not in existing:
            con.execute(f"ALTER TABLE transactions ADD COLUMN {column} {kind}")
    # A category you typed in yourself (e.g. with an UPDATE) counts as manual
    con.execute("UPDATE transactions SET category_source = 'manual' "
                "WHERE category IS NOT NULL AND category_source IS NULL")


def set_manual(con, txn_ids, category, categories):
    """Set a category by hand. It is never overwritten by later runs."""
    canonical = find_category(category, categories)
    if canonical is None:
        raise ValueError(f"'{category}' is not in categories.json{_hint(category, categories)}")
    with con:
        con.executemany(
            "UPDATE transactions SET category = ?, category_source = 'manual', "
            "matched_rule = NULL WHERE txn_id = ?",
            [(canonical, t) for t in txn_ids])


# ---------------------------------------------------------------------------
# Step 4a: cleaning merchant names
# ---------------------------------------------------------------------------
def normalise(text):
    """UPPERCASE, apostrophes removed, anything that isn't a letter, digit or & becomes a space."""
    text = text.upper().replace("'", "").replace("\u2019", "")
    return re.sub(r"[^A-Z0-9&]+", " ", text).strip()


def clean_merchant(description):
    """'SQ *COFFEE SHOP 8821' -> 'COFFEE SHOP'.  Used to group transactions by merchant."""
    text = normalise(description)
    stripped = True
    while stripped:                          # remove prefixes like "SQ " or "PAYPAL "
        stripped = False
        for prefix in PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix):]
                stripped = True
    # drop store numbers and reference codes: all-digit words, or words with 3+ digits
    words = [w for w in text.split() if not (w.isdigit() or sum(c.isdigit() for c in w) >= 3)]
    return " ".join(words) or normalise(description)


def update_merchants(con):
    rows = con.execute("SELECT txn_id, description, merchant FROM transactions").fetchall()
    changes = [(new, t) for t, d, m in rows if (new := clean_merchant(d)) != m]
    con.executemany("UPDATE transactions SET merchant = ? WHERE txn_id = ?", changes)


# ---------------------------------------------------------------------------
# Step 3: transfers between your own accounts
# ---------------------------------------------------------------------------
def find_transfer_pairs(rows, window_days=TRANSFER_WINDOW_DAYS):
    """rows: (txn_id, account, date, amount_pence). Returns (pairs, ambiguous).

    A pair is money leaving one account and the SAME amount arriving in a DIFFERENT account
    within a few days. If there is more than one possible partner we don't guess: those
    payments are returned in `ambiguous` and left for you to review.
    """
    outs = [r for r in rows if r[3] < 0]
    ins_by_amount = defaultdict(list)
    for r in rows:
        if r[3] > 0:
            ins_by_amount[r[3]].append(r)

    def close(a, b):
        gap = abs((date.fromisoformat(a[2]) - date.fromisoformat(b[2])).days)
        return a[1] != b[1] and gap <= window_days

    candidates = {o[0]: [i for i in ins_by_amount.get(-o[3], []) if close(o, i)] for o in outs}
    claimed_by = defaultdict(list)           # incoming txn -> outgoing txns that could match it
    for o in outs:
        for i in candidates[o[0]]:
            claimed_by[i[0]].append(o[0])

    pairs, ambiguous = [], []
    for o in outs:
        options = candidates[o[0]]
        if not options:
            continue
        if len(options) == 1 and len(claimed_by[options[0][0]]) == 1:
            pairs.append((o[0], options[0][0]))
        else:
            ambiguous.append(o)
    return pairs, ambiguous


def apply_transfers(con, categories):
    category = transfer_category(categories)
    rows = con.execute("SELECT txn_id, account, date, amount_pence FROM transactions "
                       "WHERE category IS NULL").fetchall()
    pairs, ambiguous = find_transfer_pairs(rows)
    con.executemany("UPDATE transactions SET category = ?, category_source = 'transfer' "
                    "WHERE txn_id = ?",
                    [(category, t) for pair in pairs for t in pair])
    return len(pairs), ambiguous


# ---------------------------------------------------------------------------
# Step 4b: the rules engine
# ---------------------------------------------------------------------------
def load_rules(path=RULES_FILE, categories=None):
    """Read rules.json. Returns the rules sorted most specific first."""
    path = Path(path)
    if not path.exists():
        print(f"NOTE     {path} not found, so no rules were applied")
        return []
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)

    rules, problems = [], []
    for n, r in enumerate(raw):
        label = f"rule {n + 1} ({r.get('pattern', '?')})"
        for key in sorted(set(r) - RULE_KEYS):
            problems.append(f"{label}: unknown key '{key}' (allowed: {sorted(RULE_KEYS)})")
        pattern = normalise(str(r.get("pattern", "")))
        if not pattern:
            problems.append(f"{label}: 'pattern' is missing or empty")
        category = find_category(r.get("category", ""), categories)
        if category is None:
            problems.append(f"{label}: category {r.get('category')!r} is not in "
                            f"categories.json{_hint(r.get('category', ''), categories)}")
        if r.get("direction") not in (None, "in", "out"):
            problems.append(f"{label}: direction must be 'in' or 'out'")
        for key in ("min_amount", "max_amount"):
            if key in r and not isinstance(r[key], (int, float)):
                problems.append(f"{label}: {key} must be a number (pounds)")
        if any(label in p for p in problems):
            continue

        conditions = {
            "account": r["account"].lower() if r.get("account") else None,
            "direction": r.get("direction"),
            "min_pence": round(r["min_amount"] * 100) if "min_amount" in r else None,
            "max_pence": round(r["max_amount"] * 100) if "max_amount" in r else None,
        }
        rules.append({"pattern": pattern, "shown": r["pattern"], "category": category,
                      "order": n, "n_conditions": sum(v is not None for v in conditions.values()),
                      **conditions})
    if problems:
        raise ValueError(f"Problems in {path.name}:\n  - " + "\n  - ".join(problems))
    rules.sort(key=lambda r: (-len(r["pattern"]), -r["n_conditions"], r["order"]))
    return rules


def rule_matches(rule, account, amount_pence, text):
    if rule["account"] and rule["account"] != account.lower():
        return False
    if rule["direction"] == "in" and amount_pence <= 0:
        return False
    if rule["direction"] == "out" and amount_pence >= 0:
        return False
    size = abs(amount_pence)
    if rule["min_pence"] is not None and size < rule["min_pence"]:
        return False
    if rule["max_pence"] is not None and size > rule["max_pence"]:
        return False
    return f" {rule['pattern']} " in f" {text} "     # whole-word match


def apply_rules(con, rules):
    rows = con.execute("SELECT txn_id, account, amount_pence, description FROM transactions "
                       "WHERE category IS NULL").fetchall()
    updates = []
    for txn_id, account, amount, description in rows:
        text = normalise(description)
        rule = next((r for r in rules if rule_matches(r, account, amount, text)), None)
        if rule:
            updates.append((rule["category"], rule["shown"], txn_id))
    con.executemany("UPDATE transactions SET category = ?, category_source = 'rule', "
                    "matched_rule = ? WHERE txn_id = ?", updates)


# ---------------------------------------------------------------------------
# Step 2: the banks' own categories
# ---------------------------------------------------------------------------
def load_bank_map(path=BANK_MAP_FILE, categories=None):
    """Read bank_category_map.json -> {BANK CATEGORY (upper case): your category}."""
    path = Path(path)
    if not path.exists():
        print(f"NOTE     {path} not found, so the banks' own categories were not used")
        return {}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    mapping, problems = {}, []
    for bank_category, target in raw.items():
        category = find_category(target, categories)
        if category is None:
            problems.append(f"'{bank_category}' maps to '{target}', which is not in "
                            f"categories.json{_hint(target, categories)}")
        else:
            mapping[bank_category.strip().upper()] = category
    if problems:
        raise ValueError(f"Problems in {path.name}:\n  - " + "\n  - ".join(problems))
    return mapping


def apply_bank_map(con, bank_map):
    rows = con.execute("SELECT txn_id, bank_category FROM transactions "
                       "WHERE category IS NULL AND bank_category IS NOT NULL").fetchall()
    updates = [(bank_map[b.strip().upper()], t) for t, b in rows if b.strip().upper() in bank_map]
    con.executemany("UPDATE transactions SET category = ?, category_source = 'bank_map' "
                    "WHERE txn_id = ?", updates)


def list_bank_categories(db_file=DB_FILE, categories_file=CATEGORIES_FILE, bank_map_file=BANK_MAP_FILE):
    """Show every category your banks use, how much it covers, and whether it is mapped yet."""
    categories = load_categories(categories_file)
    bank_map = load_bank_map(bank_map_file, categories)
    con = sqlite3.connect(db_file)
    rows = con.execute(
        "SELECT account, bank_category, COUNT(*), "
        "       -SUM(CASE WHEN amount_pence < 0 THEN amount_pence ELSE 0 END) AS money_out "
        "FROM transactions WHERE bank_category IS NOT NULL "
        "GROUP BY account, bank_category ORDER BY money_out DESC").fetchall()
    con.close()
    print(f"{'account':<10} {'bank category':<28} {'txns':>5} {'money out':>12}   mapped to")
    for account, bank_category, n, out in rows:
        target = bank_map.get(bank_category.strip().upper(), "(not mapped)")
        print(f"{account:<10} {bank_category:<28} {n:>5} {money(out):>12}   {target}")


# ---------------------------------------------------------------------------
# Step 5: the machine-learning model (see ml/ml_categoriser.py)
# ---------------------------------------------------------------------------
_loaded = {}     # path -> (modified time, saved model), so the server doesn't reload it on every run


def load_ml_model(path):
    """The dict ml_categoriser.py saved: {"model": pipeline, "name": ..., scores...}."""
    path = Path(path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if not path.exists():
        raise FileNotFoundError(f"ML_MODEL {path} not found. Run ml/ml_categoriser.py, then link one of its models.")
    stamp = path.stat().st_mtime
    if path not in _loaded or _loaded[path][0] != stamp:
        import joblib                              # only needed once a model is linked
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))   # a model may need ml.features to load
        _loaded[path] = (stamp, joblib.load(path))
    return _loaded[path][1]


def apply_ml(con, saved, categories, min_confidence=ML_MIN_CONFIDENCE):
    """Give each still-uncategorised transaction the model's category, if it is sure enough and
    the category is still in categories.json. matched_rule records the model and its confidence."""
    rows = con.execute("SELECT txn_id, description FROM transactions "
                       "WHERE category IS NULL AND description IS NOT NULL").fetchall()
    if not rows:
        return
    model, texts = saved["model"], [d for _, d in rows]
    guesses = model.predict(texts)
    sure = model.predict_proba(texts).max(axis=1) if hasattr(model, "predict_proba") else [None] * len(rows)
    updates = []
    for (txn_id, _), guess, p in zip(rows, guesses, sure):
        category = find_category(guess, categories)
        if category is None or (p is not None and p < min_confidence):
            continue
        shown = saved.get("name", "ml") + (f" ({p:.2f})" if p is not None else "")
        updates.append((category, shown, txn_id))
    con.executemany("UPDATE transactions SET category = ?, category_source = 'ml', "
                    "matched_rule = ? WHERE txn_id = ?", updates)


# ---------------------------------------------------------------------------
# The run: apply everything in priority order, then report
# ---------------------------------------------------------------------------
def run(db_file=DB_FILE, categories_file=CATEGORIES_FILE, rules_file=RULES_FILE,
        bank_map_file=BANK_MAP_FILE, verbose=True, ml_model=None, ml_min_confidence=None):
    """ml_model / ml_min_confidence default to ML_MODEL / ML_MIN_CONFIDENCE above."""
    categories = load_categories(categories_file)
    transfer_category(categories)                        # problems in the files stop us here,
    rules = load_rules(rules_file, categories)           # before anything in the database changes
    bank_map = load_bank_map(bank_map_file, categories)
    ml_model = ml_model or ML_MODEL
    saved = load_ml_model(ml_model) if ml_model else None
    if not Path(db_file).exists():
        raise FileNotFoundError(f"{db_file} not found. Run db_builder.py first.")

    con = sqlite3.connect(db_file)
    try:
        with con:  # one transaction: if anything fails, nothing changes
            ensure_schema(con)
            update_merchants(con)
            # forget everything except manual categories, then rebuild it from scratch
            con.execute("UPDATE transactions SET category = NULL, category_source = NULL, "
                        "matched_rule = NULL "
                        "WHERE category IS NULL OR COALESCE(category_source, '') != 'manual'")
            pairs, ambiguous = apply_transfers(con, categories)
            apply_rules(con, rules)
            apply_bank_map(con, bank_map)
            if saved:
                apply_ml(con, saved, categories,
                         ML_MIN_CONFIDENCE if ml_min_confidence is None else ml_min_confidence)
        stats = summarise(con, categories, pairs, ambiguous)
        if verbose:
            report(con, categories, stats)
        return stats
    finally:
        con.close()


def summarise(con, categories, pairs, ambiguous):
    by_source = {s: 0 for s in SOURCES}
    for source, n in con.execute("SELECT COALESCE(category_source, 'uncategorised'), COUNT(*) "
                                 "FROM transactions GROUP BY 1"):
        by_source[source] = n
    # money out, ignoring transfers: how much of it has a category?
    out_total = out_done = 0
    excluded = transfer_group(categories)
    for amount, category in con.execute("SELECT amount_pence, category FROM transactions "
                                        "WHERE amount_pence < 0"):
        if categories.get(category) == excluded:
            continue
        out_total += -amount
        out_done += -amount if category is not None else 0
    return {"total": sum(by_source.values()), "by_source": by_source,
            "transfer_pairs": pairs, "ambiguous": ambiguous,
            "money_out_total": out_total, "money_out_categorised": out_done}


def money(pence):
    return f"{'-' if pence < 0 else ''}£{abs(pence) / 100:,.2f}"


def report(con, categories, stats):
    src, total = stats["by_source"], stats["total"]
    done = total - src["uncategorised"]
    unknown = [c for (c,) in con.execute("SELECT DISTINCT category FROM transactions "
                                         "WHERE category IS NOT NULL") if c not in categories]
    if unknown:
        print(f"WARNING  these categories are used but not in categories.json: {unknown}")

    print(f"\nCategorised {done:,} of {total:,} transactions ({100 * done / max(total, 1):.1f}%)")
    print("  " + " | ".join(f"{s} {src[s]:,}" for s in SOURCES))
    if stats["money_out_total"]:
        pct = 100 * stats["money_out_categorised"] / stats["money_out_total"]
        print(f"Money out covered: {pct:.1f}% "
              f"({money(stats['money_out_categorised'])} of {money(stats['money_out_total'])}, "
              f"transfers excluded)")
    print(f"Transfers: {stats['transfer_pairs']} pair(s) matched between accounts")
    if stats["ambiguous"]:
        print(f"  {len(stats['ambiguous'])} outgoing payment(s) have several possible partners "
              f"and were left alone, e.g.:")
        for _id, account, day, amount in stats["ambiguous"][:5]:
            print(f"    {day}  {account:<10} {money(amount)}")

    n, amount = con.execute("SELECT COUNT(*), COALESCE(SUM(amount_pence), 0) FROM transactions "
                            "WHERE category IS NULL AND amount_pence > 0").fetchone()
    if n:
        print(f"Incoming payments still uncategorised: {n} ({money(amount)}) "
              f"- repayments, rent shares, gifts?")

    top = con.execute("SELECT merchant, COUNT(*), SUM(amount_pence), SUM(ABS(amount_pence)) AS volume "
                      "FROM transactions WHERE category IS NULL "
                      "GROUP BY merchant ORDER BY volume DESC LIMIT 15").fetchall()
    if top:
        print("\nTop uncategorised merchants (by total value):")
        print(f"  {'txns':>5} {'net amount':>12}  merchant")
        for merchant, count, net, _ in top:
            print(f"  {count:>5} {money(net):>12}  {merchant}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Categorise the transactions in the database")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "bank-categories"])
    args = parser.parse_args()
    if args.command == "bank-categories":
        list_bank_categories()
    else:
        run()