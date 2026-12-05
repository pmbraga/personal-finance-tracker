"""
analysis.py - the numbers behind the Analysis tab (frontend/analysis_app.py, a Streamlit page).

Every function takes an open connection and returns a pandas DataFrame, so the Streamlit
page only has to lay things out and draw. Add new analyses here, test them in
backend/tests/test_analysis.py, and call them from the page.

Unlike the rest of the backend, amounts here are in POUNDS (floats), because they go
straight into charts. Spending is shown as a positive amount, like a bar height.
"""
import sqlite3
import json
import yfinance as yf
from collections import defaultdict

import pandas as pd

import balance_sheet
from categorise import transfer_group
from metrics import INCOME_GROUP, month_range


def connect(db_file):
    """Open the database read-only: nothing on the Analysis page can change your data."""
    return sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)


def data_months(con):
    """Every month from the first to the last transaction, as 'YYYY-MM' strings."""
    first, last = con.execute(
        "SELECT MIN(substr(date, 1, 7)), MAX(substr(date, 1, 7)) FROM transactions").fetchone()
    return month_range(first, last) if first else []

def bs_months(con):
    """Every month from the first to the last balance sheet, as 'YYYY-MM' strings."""
    first, last = con.execute(
        "SELECT MIN(substr(date, 1, 7)), MAX(substr(date, 1, 7)) FROM balabces").fetchone()
    return month_range(first, last) if first else []


def monthly_by_group(con, groups, start, end):
    """One row per month per group: month, group, kind ('income' or 'expense'), amount.

    groups: {"Bills": ["Rent", ...], ...} as in categories.json. Transfers and
    uncategorised transactions are left out. Months with nothing in them are 0, not missing.
    """
    categories = {c: g for g, names in groups.items() for c in names}
    skip = transfer_group(categories)
    totals = defaultdict(int)
    for month, category, pence in con.execute(
            "SELECT substr(date, 1, 7), category, SUM(amount_pence) FROM transactions "
            "WHERE category IS NOT NULL AND substr(date, 1, 7) BETWEEN ? AND ? GROUP BY 1, 2",
            (start, end)):
        group = categories.get(category)
        if group is not None and group != skip:
            totals[(month, group)] += pence

    rows = []
    for month in month_range(start, end):
        for group in groups:
            if group == skip:
                continue
            kind = "income" if group == INCOME_GROUP else "expense"
            pence = totals[(month, group)]
            rows.append({"month": month, "group": group, "kind": kind,
                         "amount": (pence if kind == "income" else -pence) / 100})
    return pd.DataFrame(rows, columns=["month", "group", "kind", "amount"])


def month_by_category(con, groups, month):
    """One row per category with money in it in one month: group, category, kind, amount.

    Same rules as monthly_by_group (transfers and uncategorised left out, spending positive),
    but split down to categories, for the flow diagram.
    """
    categories = {c: g for g, names in groups.items() for c in names}
    skip = transfer_group(categories)
    rows = []
    for category, pence in con.execute(
            "SELECT category, SUM(amount_pence) FROM transactions "
            "WHERE category IS NOT NULL AND substr(date, 1, 7) = ? GROUP BY 1", (month,)):
        group = categories.get(category)
        if group is None or group == skip or not pence:
            continue
        kind = "income" if group == INCOME_GROUP else "expense"
        rows.append({"group": group, "category": category, "kind": kind,
                     "amount": (pence if kind == "income" else -pence) / 100})
    return pd.DataFrame(rows, columns=["group", "category", "kind", "amount"])


def shift_month(ym, n):
    """'2026-02' moved by n months: shift_month('2026-02', -3) == '2025-11'."""
    index = int(ym[:4]) * 12 + int(ym[5:]) - 1 + n
    return f"{index // 12}-{index % 12 + 1:02d}"


def category_trend(con, groups, category, start, end, window=3):
    """One row per month for one category: month, amount, rolling (the average of the last
    `window` months). The average looks back before `start` when earlier data exists, so it is
    only blank at the very beginning of your data."""
    is_income = category in groups.get(INCOME_GROUP, [])
    first = (data_months(con) or [start])[0]
    lookback = max(shift_month(start, -(window - 1)), min(first, start))
    by_month = dict(con.execute(
        "SELECT substr(date, 1, 7), SUM(amount_pence) FROM transactions "
        "WHERE category = ? AND substr(date, 1, 7) BETWEEN ? AND ? GROUP BY 1",
        (category, lookback, end)).fetchall())
    months = month_range(lookback, end)
    sign = 1 if is_income else -1
    df = pd.DataFrame({"month": months, "amount": [sign * by_month.get(m, 0) / 100 for m in months]})
    df["rolling"] = df["amount"].rolling(window, min_periods=window).mean()
    return df[df.month >= start].reset_index(drop=True)

def portfolio_instruments(config_file):
    with open(config_file) as f:
        data = json.load(f) 

    keys = [item['name'] for item in data["assets"]["Current assets"]["Savings"]]
    new_dict = dict(zip(keys, data["assets"]["Current assets"]["Savings"]))

    trading_accounts = [k for k in keys if new_dict[k].get("trading")]

    ticks = []

    for account in trading_accounts:
        for i in new_dict[account]["items"]:
            ticks.append(i["ticker"])

    return ticks

def fetch_historical_data(tickers):
    data = {}
    for ticker in tickers:
        stock_data = yf.download(ticker, period="5y")
        stock_data['Ticker'] = ticker
        stock_data.dropna(inplace=True) # drop missing data
        data[ticker] = stock_data.droplevel(1, axis=1)
    return data

def monthly_balance(con):
    return pd.read_sql_query("SELECT month, sum(value_pence/100.0) as total_value FROM balances GROUP BY month",
                             con).set_index("month")

def asset_balance(con):
    return pd.read_sql_query("SELECT month, sum(value_pence/100.0) as total_value FROM balances WHERE value_pence > 0 GROUP BY month",
                             con).set_index("month")

def liabilities_balance(con):
    return pd.read_sql_query("SELECT month, sum(value_pence/100.0) as total_value FROM balances WHERE value_pence < 0 GROUP BY month",
                             con).set_index("month")

def net_savings_contributions(con):
    return pd.read_sql_query("SELECT substr(date, 1, 7) as month, sum(amount_pence)/100.0 as net_contribution FROM transactions WHERE description IN ('Withdrawal', 'Deposit') GROUP BY month", 
                             con).set_index("month")


def asset_tree(con, sheet, month):
    """The assets side of the balance sheet for one month ('YYYY-MM'), as nested nodes for a
    treemap: [{"name", "value", "children": [...]}, ...] by section, subsection, line and
    sub-line. Values are pounds. Lines with no entry, zero or a negative value (e.g. an
    overdrawn account) are left out, since a treemap can only show positive areas."""
    i = int(month[5:]) - 1
    data = balance_sheet.build_sheet(con, sheet, int(month[:4]))

    def node(name, value, children=None):
        if children is not None:
            children = [c for c in children if c]
            return {"name": name, "value": sum(c["value"] for c in children), "children": children} if children else None
        return {"name": name, "value": value / 100} if value and value > 0 else None

    def line(r):
        if "children" in r:
            return node(r["item"], None, [line(c) for c in r["children"]])
        return node(r["item"], r["months"][i])

    sections = []
    for sec in data["assets"]["sections"]:
        subs = []
        for sub in sec["subsections"]:
            lines = [line(r) for r in sub["rows"]]
            subs.extend([node(sub["name"], None, lines)] if sub["name"] else lines)
        sections.append(node(sec["name"], None, subs))
    return [s for s in sections if s]

