"""Tests for analysis.py and a smoke test of the Streamlit page. Run with: pytest backend/tests -v"""
import json
import sqlite3
from pathlib import Path

import pytest

import analysis
from db_builder import TABLES

GROUPS = {"Income": ["Salary"], "Bills": ["Rent"], "Food": ["Groceries", "Eating out"],
          "Internal Transfer": ["Between Accounts"]}
ROWS = [("2026-01-05", 2000, "Salary"), ("2026-01-02", -800, "Rent"), ("2026-01-10", -50, "Groceries"),
        ("2026-02-10", -30, "Groceries"), ("2026-02-12", -20, "Eating out"),
        ("2026-03-02", -800, "Rent"), ("2026-03-10", -70, "Groceries"),
        ("2026-02-20", -500, "Between Accounts"), ("2026-02-21", -9, None)]


@pytest.fixture
def db_file(tmp_path):
    path = tmp_path / "t.db"
    con = sqlite3.connect(path)
    con.executescript(TABLES)
    con.executemany("INSERT INTO transactions (txn_id, date, description, amount_pence, account, category) "
                    "VALUES (?, ?, 'x', ?, 'bank', ?)",
                    [(f"t{i}", d, round(p * 100), c) for i, (d, p, c) in enumerate(ROWS)])
    con.commit()
    con.close()
    return path


def test_connection_is_read_only(db_file):
    con = analysis.connect(db_file)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        con.execute("DELETE FROM transactions")


def test_data_months(db_file):
    assert analysis.data_months(analysis.connect(db_file)) == ["2026-01", "2026-02", "2026-03"]


def test_monthly_by_group(db_file):
    df = analysis.monthly_by_group(analysis.connect(db_file), GROUPS, "2026-01", "2026-03")
    assert list(df.columns) == ["month", "group", "kind", "amount"]
    assert set(df.group) == {"Income", "Bills", "Food"}                 # no transfers
    assert len(df) == 3 * 3                                              # every month x group, zeros included
    get = lambda m, g: df[(df.month == m) & (df.group == g)].amount.item()
    assert get("2026-01", "Income") == 2000 and get("2026-01", "Bills") == 800    # spending is positive
    assert get("2026-02", "Food") == 50 and get("2026-02", "Bills") == 0
    assert df[df.kind == "income"].group.unique().tolist() == ["Income"]


def test_category_trend_and_rolling_average(db_file):
    con = analysis.connect(db_file)
    df = analysis.category_trend(con, GROUPS, "Groceries", "2026-01", "2026-04", window=2)
    assert df.amount.tolist() == [50, 30, 70, 0]
    assert df["rolling"].isna().tolist() == [True, False, False, False]  # blank until 2 months are in
    assert df["rolling"].tolist()[1:] == [40, 50, 35]
    later = analysis.category_trend(con, GROUPS, "Groceries", "2026-02", "2026-03", window=2)
    assert later.month.tolist() == ["2026-02", "2026-03"]
    assert later["rolling"].tolist() == [40, 50]                          # looks back to January for February
    salary = analysis.category_trend(con, GROUPS, "Salary", "2026-01", "2026-01", window=1)
    assert salary.amount.tolist() == [2000]                              # income stays positive


def test_month_by_category(db_file):
    con = analysis.connect(db_file)
    df = analysis.month_by_category(con, GROUPS, "2026-01")
    assert list(df.columns) == ["group", "category", "kind", "amount"]
    get = lambda c: df[df.category == c].amount.item()
    assert get("Salary") == 2000 and get("Rent") == 800 and get("Groceries") == 50   # spending is positive
    feb = analysis.month_by_category(con, GROUPS, "2026-02")
    assert set(feb.category) == {"Groceries", "Eating out"}                        # no transfers, no uncategorised
    assert analysis.month_by_category(con, GROUPS, "2026-04").empty


def test_shift_month():
    assert analysis.shift_month("2026-02", -3) == "2025-11"
    assert analysis.shift_month("2025-12", 1) == "2026-01"
    assert analysis.shift_month("2026-05", 0) == "2026-05"


def test_streamlit_page_runs(db_file, tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    (tmp_path / "categories.json").write_text(json.dumps(GROUPS))
    monkeypatch.setenv("FINANCE_DB", str(db_file))
    monkeypatch.setenv("FINANCE_CONFIG", str(tmp_path))
    page = Path(__file__).resolve().parents[2] / "frontend" / "analysis_app.py"
    at = testing.AppTest.from_file(str(page), default_timeout=30).run()
    assert not at.exception
    assert [m.label for m in at.metric] == ["Spending", "Average spending per month",
                                            "Average income per month", "Months"]
    assert at.metric[0].value == "£1,770.00"                             # 800 + 50 + 30 + 20 + 800 + 70
    assert [s.value for s in at.subheader] == ["Monthly spending by group", "Category trend"]
