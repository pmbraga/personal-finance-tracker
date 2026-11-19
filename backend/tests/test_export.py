"""Tests for export.py and the download endpoint. Run with: pytest backend/tests -v"""
import json
import sqlite3
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import export
from balance_sheet import ensure_table, load_sheet, set_balance
from db_builder import TABLES
from server import create_app

GROUPS = {"Income": ["Salary"], "Bills": ["Rent"], "Food": ["Groceries"], "Internal Transfer": ["Between Accounts"]}
CATEGORIES = {c: g for g, names in GROUPS.items() for c in names}
LAYOUT = {"assets": {"Current assets": {"Banks": [{"name": "Bank"}],
                                        "Trading": [{"name": "ISA", "items": [{"name": "ETF", "unit": "shares"}]}]}},
          "liabilities": {"Loans": [{"name": "Loan"}]}}


@pytest.fixture
def setup(tmp_path):
    (tmp_path / "bs.json").write_text(json.dumps(LAYOUT))
    sheet = load_sheet(tmp_path / "bs.json")
    con = sqlite3.connect(tmp_path / "f.db")
    con.executescript(TABLES)
    ensure_table(con)
    con.executemany("INSERT INTO transactions (txn_id, date, description, amount_pence, account, category) "
                    "VALUES (?, ?, 'x', ?, 'bank', ?)", [
                        ("a", "2026-01-25", 250000, "Salary"), ("b", "2026-01-02", -95000, "Rent"),
                        ("c", "2026-02-10", -4321, "Groceries"), ("d", "2026-02-11", -999, None),
                        ("e", "2026-01-20", -30000, "Between Accounts")])
    set_balance(con, sheet, "Bank", "2026-01", 150000)
    set_balance(con, sheet, "ETF", "2026-02", 254488, quantity=28.71731687)
    set_balance(con, sheet, "Loan", "2026-02", 0)
    con.commit()
    return con, sheet, tmp_path


def rows_by_label(ws):
    return {r[0].value: r for r in ws.iter_rows() if r[0].value is not None}


def test_workbook_has_both_sheets_laid_out_like_the_app(setup):
    con, sheet, _ = setup
    wb = export.build_workbook(con, GROUPS, CATEGORIES, sheet, 2026)
    assert wb.sheetnames == ["P&L", "Balance Sheet"]

    pnl = rows_by_label(wb["P&L"])
    assert [c.value for c in wb["P&L"][3]][:3] == ["Category", "Jan", "Feb"] and wb["P&L"][3][13].value == "Year to date"
    assert pnl["Rent"][1].value == -950 and pnl["Rent"][13].value == -950          # pounds, spending negative
    assert pnl["Rent"][1].number_format == export.MONEY                           # shown as (950.00)
    assert pnl["Rent"][0].alignment.indent == 1
    assert pnl["Bills"][0].font.bold and pnl["Total Expenses"][1].font.bold
    assert pnl["Total Expenses"][13].value == pytest.approx(-993.21)
    assert pnl["Uncategorised (still to label)"][2].value == pytest.approx(-9.99)
    assert "Internal Transfer" not in pnl and "Between Accounts" not in pnl       # transfers only as a memo line
    assert pnl["Transfers between accounts (should be near zero)"][1].value == -300
    assert wb["P&L"].freeze_panes == "B4"

    bs = rows_by_label(wb["Balance Sheet"])
    assert bs["As at"][1].value == "01/01" and bs["As at"][2].value == "02/02"
    assert bs["Bank"][1].value == 1500 and bs["Bank"][2].value is None            # blank stays blank
    assert bs["ISA"][2].value == pytest.approx(2544.88) and bs["ETF"][0].alignment.indent == 3
    assert bs["shares"][2].value == pytest.approx(28.71731687)
    assert bs["Loan"][2].value == 0                                               # an entered zero stays zero
    assert bs["Total Trading"][2].value == pytest.approx(2544.88)
    assert bs["Net assets"][1].value == 1500 and bs["Net assets"][2].value == pytest.approx(2544.88)
    assert bs["Change from previous month"][2].value == pytest.approx(1044.88)


def test_export_to_a_path_and_to_a_buffer(setup):
    con, sheet, tmp_path = setup
    path = export.export_xlsx(con, GROUPS, CATEGORIES, sheet, 2026, tmp_path / "out.xlsx")
    assert load_workbook(path).sheetnames == ["P&L", "Balance Sheet"]
    buffer = export.export_xlsx(con, GROUPS, CATEGORIES, sheet, 2026, BytesIO())
    assert load_workbook(BytesIO(buffer.getvalue()))["P&L"]["A1"].value == "P&L 2026"


def test_download_endpoint(setup):
    con, _, tmp_path = setup
    con.close()
    (tmp_path / "categories.json").write_text(json.dumps(GROUPS))
    (tmp_path / "rules.json").write_text("[]")
    (tmp_path / "bank.json").write_text("{}")
    c = TestClient(create_app(tmp_path / "f.db", tmp_path / "categories.json", tmp_path / "rules.json",
                              tmp_path / "bank.json", tmp_path / "bs.json"))
    r = c.get("/api/export.xlsx?year=2026")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert r.headers["content-disposition"] == 'attachment; filename="finance-2026.xlsx"'
    wb = load_workbook(BytesIO(r.content))
    assert wb.sheetnames == ["P&L", "Balance Sheet"] and wb["Balance Sheet"]["A1"].value == "Balance Sheet 2026"
    assert c.get("/api/export.xlsx").headers["content-disposition"].endswith('finance-2026.xlsx"')   # latest year
