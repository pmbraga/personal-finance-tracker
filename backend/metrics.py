"""
metrics.py - the numbers on the Dashboard tab.

Reads the transactions and balances tables and returns whole pence (spending negative,
income positive). Also owns two small tables of things typed on the dashboard:

    budgets   the expected monthly amount for each category in the Bills group
    notes     dated notes with a title

Totals and averages cover January up to a chosen month inclusive ("through"). The
dashboard defaults it to the last completed month, so a half-finished month never drags
the average down, and you can pick any other month from the dropdown.
"""
from collections import defaultdict
from datetime import date, datetime, timezone

from categorise import transfer_group

INCOME_GROUP = "Income"          # the group summed as income
FIXED_GROUPS = {"Bills"}         # summed as fixed expenses; everything else is discretionary
BUDGET_GROUP = "Bills"           # the only group with expected monthly amounts
SAVINGS_ACCOUNTS = ("trading212",)   # "savings" = money moved into these accounts and not taken out again

TABLES = """
CREATE TABLE IF NOT EXISTS budgets (
    category      TEXT PRIMARY KEY,
    monthly_pence INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    note_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def ensure_tables(con):
    con.executescript(TABLES)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Spending
# ---------------------------------------------------------------------------
def default_through(year, today=None):
    """The month the dashboard shows by default: the last completed month of `year` (1 to 12).
    In January of the current year, or for a future year, that is January itself."""
    today = today or date.today()
    if year < today.year:
        return 12
    return max(1, today.month - 1) if year == today.year else 1


def expenses(con, groups, categories, year, through):
    """Totals and monthly averages from January to month `through` (1-12) inclusive, per
    category and per group.

    groups:     {"Bills": ["Rent", ...], ...} in file order.   categories: {category: group}.
    Returns {"groups": [...], "income", "expenses", "fixed", "discretionary", "net", "uncategorised",
    "unrecognised"} where every line is {"ytd": pence, "average": pence}. Transfers are left out.
    """
    if not 1 <= through <= 12:
        raise ValueError(f"through must be a month number from 1 to 12, got {through!r}")
    by_category, uncategorised, unrecognised = defaultdict(lambda: [0] * 12), [0] * 12, [0] * 12
    for month, category, total in con.execute(
            "SELECT substr(date, 6, 2), category, SUM(amount_pence) FROM transactions "
            "WHERE substr(date, 1, 4) = ? GROUP BY 1, 2", (str(year),)):
        target = uncategorised if category is None else by_category[category] if category in categories else unrecognised
        target[int(month) - 1] += total

    def add(lines):
        return [sum(v) for v in zip(*lines)] if lines else [0] * 12

    def line(months):
        total = sum(months[:through])
        return {"ytd": total, "average": round(total / through)}

    transfers, result = transfer_group(categories), []
    income, fixed, discretionary = [0] * 12, [0] * 12, [0] * 12
    for group, names in groups.items():
        if group == transfers:
            continue
        months = add([by_category[n] for n in names])
        kind = "income" if group == INCOME_GROUP else "expense"
        result.append({"group": group, "kind": kind, "fixed": group in FIXED_GROUPS,
                       "rows": [{"category": n, **line(by_category[n])} for n in names], **line(months)})
        if kind == "income":
            income = add([income, months])
        elif group in FIXED_GROUPS:
            fixed = add([fixed, months])
        else:
            discretionary = add([discretionary, months])
    spend = add([fixed, discretionary])
    return {"groups": result, "income": line(income), "expenses": line(spend),
            "fixed": line(fixed), "discretionary": line(discretionary),
            "net": line(add([income, spend])), "uncategorised": line(uncategorised),
            "unrecognised": line(unrecognised)}


# ---------------------------------------------------------------------------
# Budgets: expected monthly amount per Bills category
# ---------------------------------------------------------------------------
def budgets(con):
    return {c: p for c, p in con.execute("SELECT category, monthly_pence FROM budgets")}


def set_budget(con, categories, category, monthly_pence):
    """Save the expected amount for a Bills category. None removes it."""
    if categories.get(category) != BUDGET_GROUP:
        raise ValueError(f"'{category}' is not in the {BUDGET_GROUP} group of categories.json")
    with con:
        if monthly_pence is None:
            con.execute("DELETE FROM budgets WHERE category = ?", (category,))
        else:
            con.execute("INSERT OR REPLACE INTO budgets VALUES (?, ?)", (category, int(monthly_pence)))


# ---------------------------------------------------------------------------
# Savings: net deposits into the savings accounts
# ---------------------------------------------------------------------------
def savings(con, categories, year, through):
    """Everything transferred into SAVINGS_ACCOUNTS minus everything withdrawn, from the
    start of the data to the end of month `through` of `year`.

    Counted from the savings account's own statement: its transactions in the transfer
    group (deposits positive, withdrawals negative). Buys, sells, interest and dividends
    inside the account are not transfers, so they do not move the figure.
    """
    transfers = transfer_group(categories)
    names = [c for c, g in categories.items() if g == transfers]
    marks = ", ".join("?" * len(names))
    total = con.execute(
        f"SELECT COALESCE(SUM(amount_pence), 0) FROM transactions WHERE account IN ({', '.join('?' * len(SAVINGS_ACCOUNTS))}) "
        f"AND date <= ? AND category IN ({marks})",
        (*SAVINGS_ACCOUNTS, f"{year}-{through:02d}-31", *names)).fetchone()[0]
    return {"amount": total, "through": f"{year}-{through:02d}", "accounts": list(SAVINGS_ACCOUNTS)}


# ---------------------------------------------------------------------------
# Net assets: the latest balance sheet snapshot
# ---------------------------------------------------------------------------
def latest_savings(con, sheet):
    """For the most recent month with any balance entry: savings (lines flagged in
    balance_sheet.json) and net assets. All None when nothing has been entered."""
    month = con.execute("SELECT MAX(month) FROM balances").fetchone()[0]
    if month is None:
        return {"month": None, "savings": None, "net": None}
    savings = net = 0
    for item, value in con.execute("SELECT item, value_pence FROM balances WHERE month = ?", (month,)):
        leaf = sheet["leaves"].get(item)
        if leaf is None:                       # no longer in the layout
            continue
        signed = value if leaf["side"] == "assets" else -value
        net += signed
        savings += signed if leaf["savings"] else 0
    return {"month": month, "savings": savings, "net": net}


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------
def list_notes(con):
    """Newest first, without bodies (the dropdown only needs titles and dates)."""
    return [dict(zip(("note_id", "title", "created_at", "updated_at"), r)) for r in con.execute(
        "SELECT note_id, title, created_at, updated_at FROM notes ORDER BY created_at DESC, note_id DESC")]


def get_note(con, note_id):
    row = con.execute("SELECT note_id, title, body, created_at, updated_at FROM notes "
                      "WHERE note_id = ?", (note_id,)).fetchone()
    return dict(zip(("note_id", "title", "body", "created_at", "updated_at"), row)) if row else None


def add_note(con, title, body=""):
    """Returns the new note's id."""
    if not title.strip():
        raise ValueError("a note needs a title")
    now = _now()
    with con:
        return con.execute("INSERT INTO notes (title, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
                           (title.strip(), body, now, now)).lastrowid


def update_note(con, note_id, title=None, body=None):
    """Change the title and/or body. Returns False if there is no such note."""
    note = get_note(con, note_id)
    if note is None:
        return False
    title = note["title"] if title is None else title.strip()
    if not title:
        raise ValueError("a note needs a title")
    with con:
        con.execute("UPDATE notes SET title = ?, body = ?, updated_at = ? WHERE note_id = ?",
                    (title, note["body"] if body is None else body, _now(), note_id))
    return True


def delete_note(con, note_id):
    with con:
        return con.execute("DELETE FROM notes WHERE note_id = ?", (note_id,)).rowcount == 1


# ---------------------------------------------------------------------------
# Everything the Dashboard shows, in one call
# ---------------------------------------------------------------------------
def dashboard(con, groups, categories, sheet, year, through=None, today=None):
    through = through or default_through(year, today)
    spend = expenses(con, groups, categories, year, through)
    expected = budgets(con)
    for group in spend["groups"]:
        if group["group"] == BUDGET_GROUP:        # merge the expected amounts into the Bills rows
            for row in group["rows"]:
                row["expected"] = expected.get(row["category"])
            known = [row["expected"] for row in group["rows"] if row["expected"] is not None]
            group["expected"] = sum(known) if known else None
    return {"year": year, "through": through, **spend,
            "savings": savings(con, categories, year, through),
            "balance_sheet": latest_savings(con, sheet), "notes": list_notes(con)}
