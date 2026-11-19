"""
metrics.py - the numbers on the Dashboard tab.

Reads the transactions and balances tables and returns whole pence (spending negative,
income positive). Also owns two small tables of things typed on the dashboard:

    budgets   the expected monthly amount for each category in the Bills group
    notes     dated notes with a title
    targets   the Budget tab: what share of net income each expense category should get
    settings  single values such as monthly net income

Totals and averages cover January up to a chosen month inclusive ("through"). The
dashboard defaults it to the last completed month, so a half-finished month never drags
the average down, and you can pick any other month from the dropdown.
"""
import re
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
CREATE TABLE IF NOT EXISTS targets (
    category     TEXT PRIMARY KEY,
    percent      REAL,               -- share of monthly net income, 0 to 100 ...
    amount_pence INTEGER             -- ... or a fixed amount. Exactly one is set; the other is derived.
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
NET_INCOME_KEY = "net_income_pence"
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def ensure_tables(con):
    con.executescript(TABLES)
    # The first version of `targets` had only a NOT NULL percent. Rebuild it so a fixed
    # amount can be stored on its own, keeping any targets already entered.
    columns = {r[1]: r for r in con.execute("PRAGMA table_info(targets)")}
    if "amount_pence" not in columns or columns["percent"][3]:        # [3] = NOT NULL flag
        con.executescript("""
            CREATE TABLE targets_new (category TEXT PRIMARY KEY, percent REAL, amount_pence INTEGER);
            INSERT INTO targets_new (category, percent) SELECT category, percent FROM targets;
            DROP TABLE targets;
            ALTER TABLE targets_new RENAME TO targets;
        """)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# P&L: every category's 12 months for one year (the P&L tab and the Excel export)
# ---------------------------------------------------------------------------
def pnl(con, groups, categories, year):
    """{"year", "sections": [...], "totals": {...}}; every line is {"months": [12 x pence], "total"}.

    A section per group (transfers left out) with its categories. Totals: income, fixed,
    discretionary, expenses, uncategorised, unrecognised (a category not in categories.json),
    transfers, and net (income + expenses + uncategorised + unrecognised).
    """
    transfers_group = transfer_group(categories)
    by_category = defaultdict(lambda: [0] * 12)
    uncategorised, unrecognised = [0] * 12, [0] * 12
    for month, category, total in con.execute(
            "SELECT substr(date, 6, 2), category, SUM(amount_pence) FROM transactions "
            "WHERE substr(date, 1, 4) = ? GROUP BY 1, 2", (str(year),)):
        i = int(month) - 1
        if category is None:
            uncategorised[i] += total
        elif category in categories:
            by_category[category][i] += total
        else:
            unrecognised[i] += total

    def add(arrays):                      # element-wise sum of several 12-month lists
        return [sum(v) for v in zip(*arrays)] if arrays else [0] * 12

    def line(months):
        return {"months": months, "total": sum(months)}

    sections = []
    for group, names in groups.items():
        if group == transfers_group:
            continue
        sections.append({
            "group": group, "kind": "income" if group == INCOME_GROUP else "expense",
            "fixed": group in FIXED_GROUPS,
            "rows": [{"category": n, **line(by_category[n])} for n in names],
            "total": line(add([by_category[n] for n in names]))})

    def total_of(pick):
        return line(add([s["total"]["months"] for s in sections if pick(s)]))

    fixed = total_of(lambda s: s["kind"] == "expense" and s["fixed"])
    discretionary = total_of(lambda s: s["kind"] == "expense" and not s["fixed"])
    income = total_of(lambda s: s["kind"] == "income")
    expenses = line(add([fixed["months"], discretionary["months"]]))
    transfers = line(add([by_category[n] for n in groups.get(transfers_group, [])]))
    return {"year": year, "sections": sections,
            "totals": {"income": income, "fixed": fixed, "discretionary": discretionary,
                       "expenses": expenses, "uncategorised": line(uncategorised),
                       "unrecognised": line(unrecognised), "transfers": transfers,
                       "net": line(add([income["months"], expenses["months"], uncategorised, unrecognised]))}}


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
# Budget: target share of net income per expense category
# ---------------------------------------------------------------------------
def get_setting(con, key, default=None):
    row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(con, key, value):
    with con:
        con.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, str(value)))


def net_income(con):
    return int(get_setting(con, NET_INCOME_KEY, 0))


def targets(con):
    """{category: {"percent": 12.5, "amount_pence": None}} - one of the two is set per category."""
    return {c: {"percent": p, "amount_pence": a}
            for c, p, a in con.execute("SELECT category, percent, amount_pence FROM targets")}


def set_target(con, categories, category, percent=None, amount_pence=None):
    """Save a category's target as a share of net income OR a fixed amount. Neither removes it."""
    group = categories.get(category)
    if group is None or group == INCOME_GROUP or group == transfer_group(categories):
        raise ValueError(f"'{category}' is not an expense category in categories.json")
    if percent is not None and amount_pence is not None:
        raise ValueError("give a percent or an amount, not both")
    if percent is not None and not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    if amount_pence is not None and amount_pence < 0:
        raise ValueError("amount cannot be negative")
    with con:
        if percent is None and amount_pence is None:
            con.execute("DELETE FROM targets WHERE category = ?", (category,))
        else:
            con.execute("INSERT OR REPLACE INTO targets VALUES (?, ?, ?)",
                        (category, None if percent is None else float(percent),
                         None if amount_pence is None else int(amount_pence)))


def month_range(start, end):
    """['2026-01', ..., '2026-04'] for start='2026-01', end='2026-04'."""
    for m in (start, end):
        if not MONTH_RE.match(m):
            raise ValueError(f"months must be YYYY-MM, got {m!r}")
    if start > end:
        raise ValueError(f"the period starts ({start}) after it ends ({end})")
    y, m = int(start[:4]), int(start[5:])
    months = []
    while f"{y}-{m:02d}" <= end:
        months.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def budget(con, groups, categories, start, end, month):
    """The Budget tab: per expense category, its target share of net income (and what that
    is in pence), the monthly average over start..end inclusive, the spend in `month`, and
    how that spend compares with the target ("diff" = target minus spend, "diff_percent" =
    that as a share of the target; positive means under budget).
    Spending is negative, as everywhere else."""
    months = month_range(start, end)
    if not MONTH_RE.match(month):
        raise ValueError(f"months must be YYYY-MM, got {month!r}")
    period, chosen = defaultdict(int), defaultdict(int)
    for ym, category, total in con.execute(
            "SELECT substr(date, 1, 7), category, SUM(amount_pence) FROM transactions "
            "WHERE category IS NOT NULL AND (substr(date, 1, 7) BETWEEN ? AND ? OR substr(date, 1, 7) = ?) "
            "GROUP BY 1, 2", (start, end, month)):
        if start <= ym <= end:
            period[category] += total
        if ym == month:
            chosen[category] += total
    income, saved, transfers = net_income(con), targets(con), transfer_group(categories)

    def resolve(name):            # (percent, amount, mode): the entered value and the one derived from it
        t = saved.get(name)
        if t is None:
            return None, None, None
        if t["percent"] is not None:
            return t["percent"], round(income * t["percent"] / 100), "percent"
        amount = t["amount_pence"]
        return (round(100 * amount / income, 2) if income else None), amount, "amount"

    def sums(rows, key):          # None only when no row has a value
        known = [r[key] for r in rows if r[key] is not None]
        return (round(sum(known), 2) if key == "percent" else sum(known)) if known else None

    def spend(names):
        return {"average": round(sum(period[n] for n in names) / len(months)),
                "month": sum(chosen[n] for n in names)}

    def vs(line):                 # target minus the month's spend: positive = under budget
        if line["target"] is None:
            return {**line, "diff": None, "diff_percent": None}
        diff = line["target"] + line["month"]          # month is negative spending
        return {**line, "diff": diff,
                "diff_percent": round(100 * diff / line["target"], 2) if line["target"] else None}

    result, all_rows = [], []
    for group, names in groups.items():
        if group in (INCOME_GROUP, transfers):
            continue
        rows = []
        for n in names:
            percent, amount, mode = resolve(n)
            rows.append(vs({"category": n, "percent": percent, "target": amount, "mode": mode, **spend([n])}))
        result.append(vs({"group": group, "rows": rows, "percent": sums(rows, "percent"),
                          "target": sums(rows, "target"), **spend(names)}))
        all_rows += rows
    total = vs({"percent": sums(all_rows, "percent"), "target": sums(all_rows, "target"),
                **spend([r["category"] for r in all_rows])})
    unallocated = None if total["target"] is None else {
        "percent": None if total["percent"] is None else round(100 - total["percent"], 2),
        "target": income - total["target"]}
    return {"start": start, "end": end, "months": len(months), "month": month,
            "net_income": income, "groups": result, "total": total, "unallocated": unallocated}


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
