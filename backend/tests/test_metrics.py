"""Tests for metrics.py. Run with: pytest backend/tests -v"""
import json
import sqlite3
from datetime import date

import pytest

import metrics
from balance_sheet import ensure_table, load_sheet, set_balance
from db_builder import TABLES

GROUPS = {"Income": ["Salary"], "Bills": ["Rent", "Phone"], "Food": ["Groceries"],
          "Internal Transfer": ["Between Accounts"]}
CATEGORIES = {c: g for g, names in GROUPS.items() for c in names}
LAYOUT = {"assets": {"Banks": [{"name": "Current"},
                               {"name": "ISA", "savings": True, "items": [{"name": "ETF"}, {"name": "Cash"}]},
                               {"name": "Pot", "savings": True}]},
          "liabilities": {"Loans": [{"name": "Loan"}]}}


@pytest.fixture
def con(tmp_path):
    con = sqlite3.connect(":memory:")
    con.executescript(TABLES)
    ensure_table(con)
    metrics.ensure_tables(con)
    return con


def add(con, rows):          # rows: (date, pounds, category)
    con.executemany("INSERT INTO transactions (txn_id, date, description, amount_pence, account, category) "
                    "VALUES (?, ?, 'x', ?, 'bank', ?)",
                    [(f"t{i}", d, round(p * 100), c) for i, (d, p, c) in enumerate(rows)])


def sheet(tmp_path, layout=LAYOUT):
    path = tmp_path / "bs.json"
    path.write_text(json.dumps(layout))
    return load_sheet(path)


# ---------- the default month ----------

def test_default_through_is_the_last_completed_month():
    today = date(2026, 3, 15)
    assert metrics.default_through(2025, today) == 12
    assert metrics.default_through(2026, today) == 2
    assert metrics.default_through(2027, today) == 1
    assert metrics.default_through(2026, date(2026, 1, 20)) == 1      # nothing completed yet: show January


# ---------- spending ----------

def test_totals_and_average_through_a_chosen_month(con):
    add(con, [("2026-01-01", 2000, "Salary"), ("2026-02-01", 2000, "Salary"), ("2026-03-01", 2000, "Salary"),
              ("2026-01-02", -800, "Rent"), ("2026-02-02", -800, "Rent"), ("2026-03-02", -800, "Rent"),
              ("2026-01-10", -100, "Groceries"), ("2026-02-10", -50, "Groceries"), ("2026-03-10", -300, "Groceries"),
              ("2026-01-15", -20, None), ("2026-02-15", -5, "Typo"),
              ("2026-01-20", -500, "Between Accounts"), ("2026-01-20", 500, "Between Accounts"),
              ("2025-12-31", -999, "Rent")])
    d = metrics.expenses(con, GROUPS, CATEGORIES, 2026, through=2)
    by = {g["group"]: g for g in d["groups"]}
    assert list(by) == ["Income", "Bills", "Food"]                         # transfers left out
    rent = by["Bills"]["rows"][0]
    assert rent == {"category": "Rent", "ytd": -160000, "average": -80000}   # Jan + Feb only
    groceries = by["Food"]["rows"][0]
    assert groceries == {"category": "Groceries", "ytd": -15000, "average": -7500}
    assert by["Bills"]["fixed"] is True and by["Food"]["fixed"] is False
    assert by["Bills"]["average"] == -80000 and by["Income"]["kind"] == "income"
    assert d["income"] == {"ytd": 400000, "average": 200000}
    assert d["expenses"] == {"ytd": -175000, "average": -87500}
    assert d["fixed"] == {"ytd": -160000, "average": -80000}                 # Bills
    assert d["discretionary"] == {"ytd": -15000, "average": -7500}           # everything else
    assert d["net"] == {"ytd": 225000, "average": 112500}
    assert d["uncategorised"] == {"ytd": -2000, "average": -1000}
    assert d["unrecognised"] == {"ytd": -500, "average": -250}

    march = metrics.expenses(con, GROUPS, CATEGORIES, 2026, through=3)
    assert march["expenses"] == {"ytd": -285000, "average": -95000}
    assert metrics.expenses(con, GROUPS, CATEGORIES, 2026, through=1)["expenses"]["average"] == -90000


def test_through_must_be_a_month(con):
    for bad in (0, 13):
        with pytest.raises(ValueError, match="1 to 12"):
            metrics.expenses(con, GROUPS, CATEGORIES, 2026, through=bad)


# ---------- budgets ----------

def test_budgets_only_for_bills(con):
    metrics.set_budget(con, CATEGORIES, "Rent", 80000)
    metrics.set_budget(con, CATEGORIES, "Rent", 82000)                     # replace
    assert metrics.budgets(con) == {"Rent": 82000}
    with pytest.raises(ValueError, match="Bills"):
        metrics.set_budget(con, CATEGORIES, "Groceries", 1)
    with pytest.raises(ValueError):
        metrics.set_budget(con, CATEGORIES, "Nope", 1)
    metrics.set_budget(con, CATEGORIES, "Rent", None)
    assert metrics.budgets(con) == {}


# ---------- savings ----------

def test_savings_flag_is_inherited_and_must_be_boolean(tmp_path):
    s = sheet(tmp_path)
    assert {n: leaf["savings"] for n, leaf in s["leaves"].items()} == {
        "Current": False, "ETF": True, "Cash": True, "Pot": True, "Loan": False}
    with pytest.raises(ValueError, match="true or false"):
        sheet(tmp_path, {"assets": {"S": [{"name": "X", "savings": "yes"}]}, "liabilities": {}})


def test_latest_savings_uses_the_newest_month(con, tmp_path):
    s = sheet(tmp_path)
    assert metrics.latest_savings(con, s) == {"month": None, "savings": None, "net": None}
    for item, month, value in [("Current", "2026-01", 100), ("ETF", "2026-01", 500),
                               ("Current", "2026-02", 150), ("ETF", "2026-02", 600), ("Cash", "2026-02", 50),
                               ("Pot", "2026-02", 25), ("Loan", "2026-02", 300)]:
        set_balance(con, s, item, month, value)
    con.execute("INSERT INTO balances VALUES ('Gone', '2026-02', '2026-02-02', 9999, NULL, NULL)")
    assert metrics.latest_savings(con, s) == {"month": "2026-02", "savings": 675, "net": 525}


# ---------- notes ----------

def test_notes_crud_and_order(con, monkeypatch):
    clock = iter(["2026-01-01T10:00:00+00:00", "2026-01-02T10:00:00+00:00", "2026-01-03T10:00:00+00:00"])
    monkeypatch.setattr(metrics, "_now", lambda: next(clock))
    a = metrics.add_note(con, "  First  ", "hello")
    b = metrics.add_note(con, "Second")
    assert [n["title"] for n in metrics.list_notes(con)] == ["Second", "First"]      # newest first
    assert "body" not in metrics.list_notes(con)[0]
    assert metrics.get_note(con, a)["body"] == "hello"
    assert metrics.update_note(con, a, body="changed") is True
    note = metrics.get_note(con, a)
    assert (note["title"], note["body"], note["updated_at"]) == ("First", "changed", "2026-01-03T10:00:00+00:00")
    assert note["created_at"] == "2026-01-01T10:00:00+00:00"
    assert metrics.update_note(con, 999) is False
    with pytest.raises(ValueError, match="title"):
        metrics.add_note(con, "   ")
    assert metrics.delete_note(con, b) is True and metrics.delete_note(con, b) is False
    assert metrics.get_note(con, b) is None


def test_savings_is_net_deposits_into_the_savings_account(con):
    con.executemany("INSERT INTO transactions (txn_id, date, description, amount_pence, account, category) "
                    "VALUES (?, ?, ?, ?, ?, ?)", [
        ("a", "2025-11-01", "Deposit", 50000, "trading212", "Between Accounts"),     # earlier year still counts
        ("b", "2026-01-05", "Deposit", 20000, "trading212", "Between Accounts"),
        ("c", "2026-02-05", "Withdrawal", -5000, "trading212", "Between Accounts"),
        ("d", "2026-02-06", "Market buy", -15000, "trading212", None),                 # inside the account: ignored
        ("e", "2026-02-07", "Interest on cash", 120, "trading212", "Salary"),          # income, not a transfer
        ("f", "2026-01-05", "TRADING FT", -20000, "bank", "Between Accounts"),         # the bank side: not double counted
        ("g", "2026-03-01", "Deposit", 99999, "trading212", "Between Accounts"),       # after the chosen month
    ])
    assert metrics.savings(con, CATEGORIES, 2026, 2) == {"amount": 65000, "through": "2026-02", "accounts": ["trading212"]}
    assert metrics.savings(con, CATEGORIES, 2026, 3)["amount"] == 164999
    assert metrics.savings(con, CATEGORIES, 2025, 10)["amount"] == 0


# ---------- the whole dashboard ----------

def test_dashboard_merges_budgets_into_bills(con, tmp_path):
    add(con, [("2026-01-02", -800, "Rent"), ("2026-01-03", -20, "Phone"), ("2026-02-02", -800, "Rent")])
    metrics.set_budget(con, CATEGORIES, "Rent", 80000)
    d = metrics.dashboard(con, GROUPS, CATEGORIES, sheet(tmp_path), 2026, today=date(2026, 3, 1))
    assert d["through"] == 2                                               # defaults to the last completed month
    assert metrics.dashboard(con, GROUPS, CATEGORIES, sheet(tmp_path), 2026, through=1)["through"] == 1
    bills = next(g for g in d["groups"] if g["group"] == "Bills")
    assert [(r["category"], r["expected"]) for r in bills["rows"]] == [("Rent", 80000), ("Phone", None)]
    assert bills["expected"] == 80000
    assert "expected" not in next(g for g in d["groups"] if g["group"] == "Food")
    assert d["balance_sheet"]["month"] is None and d["savings"]["amount"] == 0 and d["notes"] == []


# ---------- budget ----------

def test_month_range():
    assert metrics.month_range("2025-11", "2026-02") == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert metrics.month_range("2026-03", "2026-03") == ["2026-03"]
    with pytest.raises(ValueError, match="starts"):
        metrics.month_range("2026-04", "2026-03")
    with pytest.raises(ValueError, match="YYYY-MM"):
        metrics.month_range("2026-13", "2026-12")


def test_targets_and_net_income(con):
    assert metrics.net_income(con) == 0
    metrics.set_setting(con, metrics.NET_INCOME_KEY, 300000)
    assert metrics.net_income(con) == 300000
    metrics.set_target(con, CATEGORIES, "Rent", percent=30)
    metrics.set_target(con, CATEGORIES, "Rent", percent=32.5)
    assert metrics.targets(con) == {"Rent": {"percent": 32.5, "amount_pence": None}}
    metrics.set_target(con, CATEGORIES, "Rent", amount_pence=95000)                 # switching to a fixed amount
    assert metrics.targets(con) == {"Rent": {"percent": None, "amount_pence": 95000}}
    for bad, msg in [("Salary", "expense"), ("Between Accounts", "expense"), ("Nope", "expense")]:
        with pytest.raises(ValueError, match=msg):
            metrics.set_target(con, CATEGORIES, bad, percent=10)
    with pytest.raises(ValueError, match="0 and 100"):
        metrics.set_target(con, CATEGORIES, "Rent", percent=101)
    with pytest.raises(ValueError, match="not both"):
        metrics.set_target(con, CATEGORIES, "Rent", percent=10, amount_pence=100)
    with pytest.raises(ValueError, match="negative"):
        metrics.set_target(con, CATEGORIES, "Rent", amount_pence=-1)
    metrics.set_target(con, CATEGORIES, "Rent")
    assert metrics.targets(con) == {}


def test_budget_table(con):
    add(con, [("2026-01-02", -800, "Rent"), ("2026-02-02", -800, "Rent"), ("2026-03-02", -850, "Rent"),
              ("2026-01-10", -100, "Groceries"), ("2026-03-10", -300, "Groceries"),
              ("2026-02-01", 2000, "Salary"), ("2026-02-03", -500, "Between Accounts"), ("2026-02-15", -20, None)])
    metrics.set_setting(con, metrics.NET_INCOME_KEY, 200000)
    metrics.set_target(con, CATEGORIES, "Rent", percent=40)
    metrics.set_target(con, CATEGORIES, "Groceries", amount_pence=25000)        # a fixed amount: 12.5% of 2,000
    d = metrics.budget(con, GROUPS, CATEGORIES, "2026-01", "2026-02", "2026-03")
    assert (d["months"], d["net_income"]) == (2, 200000)
    assert [g["group"] for g in d["groups"]] == ["Bills", "Food"]              # no income, no transfers
    rent, phone = d["groups"][0]["rows"]
    assert rent == {"category": "Rent", "percent": 40, "target": 80000, "mode": "percent", "average": -80000,
                    "month": -85000, "diff": -5000, "diff_percent": -6.25}                     # 50 over budget
    assert phone == {"category": "Phone", "percent": None, "target": None, "mode": None, "average": 0, "month": 0,
                     "diff": None, "diff_percent": None}                                       # no target, no diff
    assert d["groups"][0]["percent"] == 40 and d["groups"][0]["target"] == 80000
    groceries = d["groups"][1]["rows"][0]
    assert (groceries["percent"], groceries["target"], groceries["mode"]) == (12.5, 25000, "amount")
    assert (groceries["average"], groceries["month"]) == (-5000, -30000)      # Jan only in the period; March chosen
    assert (groceries["diff"], groceries["diff_percent"]) == (-5000, -20.0)
    assert (d["groups"][0]["diff"], d["groups"][0]["diff_percent"]) == (-5000, -6.25)
    assert d["total"] == {"percent": 52.5, "target": 105000, "average": -85000, "month": -115000,
                          "diff": -10000, "diff_percent": -9.52}
    assert d["unallocated"] == {"percent": 47.5, "target": 95000}
    metrics.set_setting(con, metrics.NET_INCOME_KEY, 0)                          # no income: amounts stay, shares unknown
    d = metrics.budget(con, GROUPS, CATEGORIES, "2026-01", "2026-02", "2026-03")
    assert (d["groups"][1]["rows"][0]["percent"], d["groups"][1]["rows"][0]["target"]) == (None, 25000)
    assert rent["target"] == 80000 and d["groups"][0]["rows"][0]["target"] == 0
    metrics.set_target(con, CATEGORIES, "Rent"); metrics.set_target(con, CATEGORIES, "Groceries")
    d = metrics.budget(con, GROUPS, CATEGORIES, "2026-01", "2026-02", "2026-03")
    assert d["total"]["percent"] is None and d["unallocated"] is None


def test_targets_table_from_the_first_version_is_upgraded():
    con = sqlite3.connect(":memory:")
    con.executescript(TABLES)
    con.execute("CREATE TABLE targets (category TEXT PRIMARY KEY, percent REAL NOT NULL)")
    con.execute("INSERT INTO targets VALUES ('Rent', 30)")
    metrics.ensure_tables(con)
    metrics.ensure_tables(con)                                                   # a second run changes nothing
    assert metrics.targets(con) == {"Rent": {"percent": 30.0, "amount_pence": None}}
    metrics.set_target(con, CATEGORIES, "Phone", amount_pence=1500)             # used to fail: percent was NOT NULL
    assert metrics.targets(con)["Phone"] == {"percent": None, "amount_pence": 1500}
