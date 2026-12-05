"""
balance_sheet.py - monthly balance-sheet snapshots: layout, storage and totals.

The layout (sides, sections, line items) lives in config/balance_sheet.json. Values are
entered month by month in the app and kept in the `balances` table of the transactions
database. A snapshot is keyed by month (YYYY-MM) and stamped with the first business day
of that month as its "as of" date.

Money is whole pence. Liabilities are entered and shown as positive numbers but stored
negative, so the sign in the table says which side a value is on and a plain SUM is net assets.
A month with no entry is blank (None), never zero.
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

from categorise import CONFIG_DIR

SHEET_FILE = CONFIG_DIR / "balance_sheet.json"
SIDES = ("assets", "liabilities")
ITEM_KEYS = {"name", "items", "unit", "memo_currency", "ticker", "savings", "trading"}
FLAG_KEYS = ("savings", "trading")      # optional true/false keys
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

TABLE = """
CREATE TABLE IF NOT EXISTS balances (
    item        TEXT NOT NULL,      -- line item name from balance_sheet.json
    month       TEXT NOT NULL,      -- YYYY-MM, one snapshot per month
    as_of       TEXT NOT NULL,      -- YYYY-MM-DD, first business day of that month
    value_pence INTEGER NOT NULL,   -- assets positive, liabilities negative
    quantity    REAL,               -- e.g. number of shares (display only)
    memo_amount REAL,               -- amount in the item's memo_currency (display only)
    PRIMARY KEY (item, month)
);
"""


# ---------------------------------------------------------------------------
# Layout: balance_sheet.json
# ---------------------------------------------------------------------------
def load_sheet(path=SHEET_FILE):
    """Read and validate balance_sheet.json.

    Returns {"assets": [section, ...], "liabilities": [...], "leaves": {name: item}} where a
    section is {"name", "subsections": [{"name", "items": [...]}]}. A section written as a
    plain list becomes one subsection with an empty name. "leaves" are the items that hold
    values (a parent with "items" is a computed subtotal); each carries its "side" and
    whether it counts as "savings" (a flag on a parent covers its children).
    """
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    problems, seen, leaves, sheet = [], set(), {}, {}
    if set(raw) != set(SIDES):
        problems.append(f"top-level keys must be exactly {list(SIDES)}, got {list(raw)}")

    def check(item, side, where, depth=0, savings=False):
        if not isinstance(item, dict) or not str(item.get("name", "")).strip():
            problems.append(f"{where}: every item needs a non-empty 'name'")
            return
        name = item["name"]
        for key in sorted(set(item) - ITEM_KEYS):
            problems.append(f"{where} / {name}: unknown key '{key}' (allowed: {sorted(ITEM_KEYS)})")
        for flag in FLAG_KEYS:
            if not isinstance(item.get(flag, False), bool):
                problems.append(f"{where} / {name}: '{flag}' must be true or false")
        if name in seen:
            problems.append(f"'{name}' appears more than once; names must be unique")
        seen.add(name)
        savings = savings or item.get("savings") is True
        if "items" in item:
            if depth:
                problems.append(f"{where} / {name}: 'items' can only nest one level deep")
            for child in item["items"]:
                check(child, side, f"{where} / {name}", depth + 1, savings)
        else:
            leaves[name] = {**item, "side": side, "savings": savings}

    for side in SIDES:
        sheet[side] = []
        for section, body in raw.get(side, {}).items():
            subsections = {"": body} if isinstance(body, list) else body
            sheet[side].append({"name": section, "subsections": [
                {"name": sub, "items": items} for sub, items in subsections.items()]})
            for sub, items in subsections.items():
                for item in items:
                    check(item, side, " / ".join(p for p in (side, section, sub) if p))
    if problems:
        raise ValueError(f"Problems in {Path(path).name}:\n  - " + "\n  - ".join(problems))
    sheet["leaves"] = leaves
    return sheet


def item_names(sheet):
    """Every line in the layout, subtotals (parents) as well as the items that hold values."""
    return {i["name"] for side in SIDES for section in sheet[side] for sub in section["subsections"]
            for item in sub["items"] for i in (item, *item.get("items", []))}


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
def ensure_table(con, sheet_file=SHEET_FILE):
    """Create the balances table, and upgrade one from before liabilities were stored negative."""
    old = con.execute("SELECT sql FROM sqlite_master WHERE name = 'balances'").fetchone()
    if old and "liabilities positive" in old[0]:
        liabilities = [n for n, leaf in load_sheet(sheet_file)["leaves"].items() if leaf["side"] == "liabilities"]
        con.execute("ALTER TABLE balances RENAME TO balances_old")
        con.executescript(TABLE)
        con.execute("INSERT INTO balances SELECT * FROM balances_old")
        con.executemany("UPDATE balances SET value_pence = -value_pence WHERE item = ?",
                        [(n,) for n in liabilities])
        con.execute("DROP TABLE balances_old")
        con.commit()
    con.executescript(TABLE)


def _stored(sheet, item, value_pence):
    """Liabilities flip sign between the screen (positive) and the table (negative)."""
    return -value_pence if sheet["leaves"][item]["side"] == "liabilities" else value_pence


def first_business_day(year, month):
    """The first Monday to Friday of the month. Bank holidays are not considered."""
    day = date(year, month, 1)
    while day.weekday() > 4:
        day += timedelta(days=1)
    return day


def set_balance(con, sheet, item, month, value_pence, quantity=None, memo_amount=None):
    """Save one snapshot, replacing any earlier value for the same item and month.
    value_pence is as shown on screen: liabilities positive (stored negative)."""
    if item not in sheet["leaves"]:
        raise ValueError(f"'{item}' is not a line item in balance_sheet.json")
    if not MONTH_RE.match(month):
        raise ValueError(f"month must be YYYY-MM, got {month!r}")
    as_of = first_business_day(int(month[:4]), int(month[5:])).isoformat()
    with con:
        con.execute("INSERT OR REPLACE INTO balances VALUES (?, ?, ?, ?, ?, ?)",
                    (item, month, as_of, _stored(sheet, item, int(value_pence)), quantity, memo_amount))


def delete_balance(con, item, month):
    with con:
        con.execute("DELETE FROM balances WHERE item = ? AND month = ?", (item, month))


# ---------------------------------------------------------------------------
# Orphans: entries for a line that was renamed or removed in balance_sheet.json
# ---------------------------------------------------------------------------
def orphans(con, sheet):
    """One entry per old name: {"item", "entries", "first", "last"} (months as YYYY-MM)."""
    return [{"item": i, "entries": n, "first": first, "last": last} for i, n, first, last in con.execute(
        "SELECT item, COUNT(*), MIN(month), MAX(month) FROM balances GROUP BY item ORDER BY item")
        if i not in sheet["leaves"]]


def check_orphan_action(con, sheet, old, new=None):
    """Raise ValueError unless `old` is an orphan with entries and, when moving, `new` can take them.
    Values move as stored (liabilities negative), so the new line must be on the same side."""
    if old in sheet["leaves"]:
        raise ValueError(f"'{old}' is still a line in balance_sheet.json")
    signs = con.execute("SELECT MIN(value_pence), MAX(value_pence) FROM balances WHERE item = ?", (old,)).fetchone()
    if signs[0] is None:
        raise ValueError(f"There are no entries for '{old}'")
    if new is None:
        return
    if new not in sheet["leaves"]:
        raise ValueError(f"'{new}' is not a line item in balance_sheet.json")
    liability = sheet["leaves"][new]["side"] == "liabilities"
    if (liability and signs[1] > 0) or (not liability and signs[1] < 0):    # all negative = it was a liability
        raise ValueError(f"'{old}' looks like it was on the other side of the sheet from '{new}'")


def move_orphan(con, sheet, old, new):
    """Give an old line's entries to `new` (after a rename). Months `new` already has a value for
    are left under the old name. Returns (moved, left)."""
    check_orphan_action(con, sheet, old, new)
    with con:
        moved = con.execute("UPDATE balances SET item = ? WHERE item = ? AND month NOT IN "
                            "(SELECT month FROM balances WHERE item = ?)", (new, old, new)).rowcount
    left = con.execute("SELECT COUNT(*) FROM balances WHERE item = ?", (old,)).fetchone()[0]
    return moved, left


def delete_orphan(con, sheet, old):
    """Delete every entry of an old line. Returns how many were deleted."""
    check_orphan_action(con, sheet, old)
    with con:
        return con.execute("DELETE FROM balances WHERE item = ?", (old,)).rowcount


# ---------------------------------------------------------------------------
# The sheet for one year, as numbers
# ---------------------------------------------------------------------------
def _add(lines):
    """Element-wise sum of 12-month lists. A month stays blank only if blank in every line."""
    out = [None] * 12
    for line in lines:
        for i, v in enumerate(line):
            if v is not None:
                out[i] = (out[i] or 0) + v
    return out


def default_year(con, today=None):
    """The year the Balance Sheet opens on: the latest year with any entry, or the current
    year if that is later, so a new year can be filled in from its first day."""
    today = today or date.today()
    latest = con.execute("SELECT MAX(substr(month, 1, 4)) FROM balances").fetchone()[0]
    return max(int(latest), today.year) if latest else today.year


def build_sheet(con, sheet, year, today=None):
    """Everything the Balance Sheet screen needs for one year (pence, blanks as None).
    Liabilities come back positive, as shown on screen; net assets subtract them.
    The years offered always include the current one, even before it has any entries."""
    today = today or date.today()
    months = [f"{year}-{m:02d}" for m in range(1, 13)]
    last_december = f"{year - 1}-12"
    entries = {(i, m): (v, q, memo) for i, m, v, q, memo in con.execute(
        "SELECT item, month, value_pence, quantity, memo_amount FROM balances "
        "WHERE month BETWEEN ? AND ?", (last_december, months[-1]))}

    def leaf(item):
        cells = [entries.get((item["name"], m)) for m in months]
        row = {"item": item["name"], "months": [_stored(sheet, item["name"], c[0]) if c else None for c in cells]}
        if "unit" in item:
            row["unit"], row["quantity"] = item["unit"], [c[1] if c else None for c in cells]
        if "memo_currency" in item:
            row["memo_currency"], row["memo"] = item["memo_currency"], [c[2] if c else None for c in cells]
        return row

    def row(item):
        if "items" not in item:
            return leaf(item)
        children = [leaf(c) for c in item["items"]]
        return {"item": item["name"], "months": _add([c["months"] for c in children]), "children": children}

    sides = {}
    for side in SIDES:
        sections = []
        for section in sheet[side]:
            subs = []
            for sub in section["subsections"]:
                rows = [row(i) for i in sub["items"]]
                subs.append({"name": sub["name"], "rows": rows, "months": _add([r["months"] for r in rows])})
            sections.append({"name": section["name"], "subsections": subs,
                             "months": _add([s["months"] for s in subs])})
        sides[side] = {"sections": sections, "months": _add([s["months"] for s in sections])}

    def net_for(month):            # stored values are signed; items no longer in the layout are ignored
        total = None
        for (item, m), (value, _, _) in entries.items():
            if m == month and item in sheet["leaves"]:
                total = (total or 0) + value
        return total

    net = [net_for(m) for m in months]
    previous = [net_for(last_december)] + net[:-1]
    change = [None if n is None or p is None else n - p for n, p in zip(net, previous)]

    years = {int(y) for (y,) in con.execute("SELECT DISTINCT substr(month, 1, 4) FROM balances")}
    return {"year": year, "years": sorted(years | {year, today.year}, reverse=True),
            "as_of": [first_business_day(year, m).isoformat() for m in range(1, 13)],
            "assets": sides["assets"], "liabilities": sides["liabilities"],
            "net": net, "change": change, "orphans": orphans(con, sheet)}
