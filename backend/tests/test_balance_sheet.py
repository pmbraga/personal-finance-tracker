"""Tests for balance_sheet.py. Run with: pytest backend/tests -v"""
import json
import sqlite3
from datetime import date

import pytest

from balance_sheet import (build_sheet, default_year, delete_balance, delete_orphan, first_business_day,
                           load_sheet, ensure_table, move_orphan, set_balance)

LAYOUT = {
    "assets": {
        "Current assets": {
            "Banks": [{"name": "Bank A"}, {"name": "Bank B"}],
            "Trading": [{"name": "Cash ISA"},
                        {"name": "ISA", "items": [{"name": "ETF", "unit": "shares"}]}],
        },
        "Non-current assets": [{"name": "Deposit", "memo_currency": "EUR"}],
    },
    "liabilities": {"Loans": [{"name": "Loan"}]},
}


def sheet_for(tmp_path, layout=LAYOUT):
    path = tmp_path / "balance_sheet.json"
    path.write_text(json.dumps(layout))
    return load_sheet(path)


@pytest.fixture
def con():
    con = sqlite3.connect(":memory:")
    ensure_table(con)
    return con


# ---------- layout ----------

def test_layout_is_normalised(tmp_path):
    s = sheet_for(tmp_path)
    assert [sec["name"] for sec in s["assets"]] == ["Current assets", "Non-current assets"]
    assert [sub["name"] for sub in s["assets"][0]["subsections"]] == ["Banks", "Trading"]
    assert s["assets"][1]["subsections"][0]["name"] == ""          # plain list -> one unnamed subsection
    assert set(s["leaves"]) == {"Bank A", "Bank B", "Cash ISA", "ETF", "Deposit", "Loan"}  # ISA is a subtotal
    assert s["leaves"]["Loan"]["side"] == "liabilities"


def test_trading_flag_is_allowed(tmp_path):
    s = sheet_for(tmp_path, {"assets": {"S": [{"name": "ISA", "trading": True, "items": [
        {"name": "ETF", "ticker": "VUSA.L"}]}]}, "liabilities": {}})
    assert set(s["leaves"]) == {"ETF"}


@pytest.mark.parametrize("layout, message", [
    ({"assets": {}}, "top-level keys"),
    ({"assets": {"S": [{"name": "X"}, {"name": "X"}]}, "liabilities": {}}, "more than once"),
    ({"assets": {"S": [{"name": "X", "colour": 1}]}, "liabilities": {}}, "unknown key 'colour'"),
    ({"assets": {"S": [{"title": "X"}]}, "liabilities": {}}, "non-empty 'name'"),
    ({"assets": {"S": [{"name": "A", "items": [{"name": "B", "items": [{"name": "C"}]}]}]},
      "liabilities": {}}, "one level deep"),
    ({"assets": {"S": [{"name": "X", "trading": "yes"}]}, "liabilities": {}}, "'trading' must be true or false"),
])
def test_layout_problems_are_reported(tmp_path, layout, message):
    with pytest.raises(ValueError, match=message):
        sheet_for(tmp_path, layout)


# ---------- dates and storage ----------

def test_first_business_day():
    assert first_business_day(2026, 1) == date(2026, 1, 1)     # Thursday
    assert first_business_day(2026, 8) == date(2026, 8, 3)     # 1st is a Saturday
    assert first_business_day(2026, 11) == date(2026, 11, 2)   # 1st is a Sunday


def test_set_replace_and_delete(tmp_path, con):
    s = sheet_for(tmp_path)
    set_balance(con, s, "Bank A", "2026-03", 1000)
    set_balance(con, s, "Bank A", "2026-03", 1500, quantity=None)
    assert con.execute("SELECT value_pence, as_of FROM balances").fetchall() == [(1500, "2026-03-02")]
    delete_balance(con, "Bank A", "2026-03")
    assert con.execute("SELECT COUNT(*) FROM balances").fetchone()[0] == 0


def test_liabilities_are_stored_negative(tmp_path, con):
    s = sheet_for(tmp_path)
    set_balance(con, s, "Bank A", "2026-03", 1000)
    set_balance(con, s, "Loan", "2026-03", 400)                  # entered positive, as on screen
    assert dict(con.execute("SELECT item, value_pence FROM balances")) == {"Bank A": 1000, "Loan": -400}
    d = build_sheet(con, s, 2026)
    assert d["liabilities"]["months"][2] == 400 and d["net"][2] == 600


def test_old_table_is_upgraded_once(tmp_path):
    path = tmp_path / "balance_sheet.json"
    path.write_text(json.dumps(LAYOUT))
    con = sqlite3.connect(":memory:")
    con.executescript("""CREATE TABLE balances (item TEXT NOT NULL, month TEXT NOT NULL, as_of TEXT NOT NULL,
        value_pence INTEGER NOT NULL,   -- liabilities positive; subtracted in the totals
        quantity REAL, memo_amount REAL, PRIMARY KEY (item, month));""")
    con.executemany("INSERT INTO balances VALUES (?, '2026-01', '2026-01-01', ?, NULL, NULL)",
                    [("Bank A", 1000), ("Loan", 400), ("Gone", 50)])
    ensure_table(con, path)
    ensure_table(con, path)                                      # a second run changes nothing
    assert dict(con.execute("SELECT item, value_pence FROM balances")) == {"Bank A": 1000, "Loan": -400, "Gone": 50}


def test_set_rejects_unknown_item_and_bad_month(tmp_path, con):
    s = sheet_for(tmp_path)
    with pytest.raises(ValueError, match="not a line item"):
        set_balance(con, s, "ISA", "2026-01", 1)                 # a subtotal, not a leaf
    with pytest.raises(ValueError, match="YYYY-MM"):
        set_balance(con, s, "Bank A", "2026-13", 1)


# ---------- the sheet ----------

def test_totals_net_and_change(tmp_path, con):
    s = sheet_for(tmp_path)
    put = lambda item, month, value, **kw: set_balance(con, s, item, month, value, **kw)
    put("Bank A", "2025-12", 10000); put("Loan", "2025-12", 4000)          # last December: net 6000
    put("Bank A", "2026-01", 12000); put("Bank B", "2026-01", 0)
    put("Cash ISA", "2026-01", 5000); put("ETF", "2026-01", 3000, quantity=2.5)
    put("Deposit", "2026-01", 7000, memo_amount=8000.0)
    put("Loan", "2026-01", 4000)
    put("Bank A", "2026-02", 13000); put("Loan", "2026-02", 3000)
    con.execute("INSERT INTO balances VALUES ('Gone', '2026-02', '2026-02-02', 999, NULL, NULL)")  # no longer in the layout

    d = build_sheet(con, s, 2026, today=date(2026, 3, 1))
    current, non_current = d["assets"]["sections"]
    banks, trading = current["subsections"]
    assert banks["rows"][1]["months"][0] == 0                     # entered zero stays zero
    assert banks["rows"][1]["months"][1] is None                  # no entry is blank
    assert banks["months"][:2] == [12000, 13000]
    isa = trading["rows"][1]
    assert isa["months"][0] == 3000 and isa["children"][0]["quantity"][0] == 2.5
    assert trading["months"][0] == 8000
    assert current["months"][0] == 20000
    assert non_current["subsections"][0]["rows"][0]["memo"][0] == 8000.0
    assert d["assets"]["months"][0] == 27000
    assert d["liabilities"]["months"][:2] == [4000, 3000]
    assert d["net"][:3] == [23000, 10000, None]                  # orphan "Gone" is ignored
    assert d["change"][:3] == [23000 - 6000, 10000 - 23000, None]
    assert d["orphans"] == [{"item": "Gone", "entries": 1, "first": "2026-02", "last": "2026-02"}]
    assert d["years"] == [2026, 2025]
    assert d["as_of"][7] == "2026-08-03"


def test_empty_year_is_all_blank(tmp_path, con):
    d = build_sheet(con, sheet_for(tmp_path), 2030, today=date(2026, 3, 1))
    assert d["net"] == [None] * 12 and d["change"] == [None] * 12
    assert d["assets"]["months"] == [None] * 12 and d["years"] == [2030, 2026]


def test_new_year_is_offered_before_it_has_entries(tmp_path, con):
    s = sheet_for(tmp_path)
    set_balance(con, s, "Bank A", "2026-12", 10000)
    new_year = date(2027, 1, 1)
    assert default_year(con, today=new_year) == 2027
    assert default_year(con, today=date(2026, 12, 31)) == 2026
    d = build_sheet(con, s, 2027, today=new_year)
    assert d["years"] == [2027, 2026]
    assert d["net"][0] is None and d["change"][0] is None          # nothing entered for January yet
    set_balance(con, s, "Bank A", "2027-01", 12000)
    assert build_sheet(con, s, 2027, today=new_year)["change"][0] == 2000   # compared with last December


def test_default_year_with_no_entries_or_entries_ahead(tmp_path, con):
    assert default_year(con, today=date(2026, 5, 1)) == 2026
    set_balance(con, sheet_for(tmp_path), "Bank A", "2028-01", 1)
    assert default_year(con, today=date(2026, 5, 1)) == 2028


# ---------- orphans: entries for renamed or removed lines ----------

def rename(tmp_path, con, old, new):
    """Store entries under `old`, then return the layout with that line renamed to `new`."""
    set_balance(con, sheet_for(tmp_path), old, "2026-01", 100)
    set_balance(con, sheet_for(tmp_path), old, "2026-02", 200)
    return sheet_for(tmp_path, json.loads(json.dumps(LAYOUT).replace(f'"{old}"', f'"{new}"')))


def test_move_orphan_after_a_rename(tmp_path, con):
    s = rename(tmp_path, con, "Cash ISA", "T212 Cash ISA")
    set_balance(con, s, "T212 Cash ISA", "2026-02", 999)            # already entered under the new name
    assert move_orphan(con, s, "Cash ISA", "T212 Cash ISA") == (1, 1)  # Jan moved, Feb left alone
    d = build_sheet(con, s, 2026, today=date(2026, 3, 1))
    assert d["assets"]["sections"][0]["subsections"][1]["rows"][0]["months"][:2] == [100, 999]
    assert d["orphans"] == [{"item": "Cash ISA", "entries": 1, "first": "2026-02", "last": "2026-02"}]
    assert delete_orphan(con, s, "Cash ISA") == 1
    assert build_sheet(con, s, 2026, today=date(2026, 3, 1))["orphans"] == []


def test_liabilities_move_with_their_sign(tmp_path, con):
    s = rename(tmp_path, con, "Loan", "Car loan")
    move_orphan(con, s, "Loan", "Car loan")
    assert build_sheet(con, s, 2026, today=date(2026, 3, 1))["liabilities"]["months"][:2] == [100, 200]


@pytest.mark.parametrize("old, new, message", [
    ("Bank A", "Bank B", "still a line"),                 # not an orphan
    ("Nothing", None, "no entries"),
    ("Cash ISA", "Nope", "not a line item"),
    ("Cash ISA", "Loan", "other side"),                   # an asset's entries onto a liability
])
def test_orphan_actions_are_checked(tmp_path, con, old, new, message):
    s = rename(tmp_path, con, "Cash ISA", "T212 Cash ISA")
    with pytest.raises(ValueError, match=message):
        move_orphan(con, s, old, new) if new else delete_orphan(con, s, old)
