"""Tests for server.py (the API). Run with: pytest -v"""
import json
from datetime import date
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from db_builder import TABLES  # noqa: E402
import server  # noqa: E402
from server import create_app  # noqa: E402

CATS = {"Income": ["Salary"], "Bills": ["Rent", "Phone"], "Food": ["Groceries", "Eating out"],
        "Transfers": ["Between accounts"]}
SHEET = {"assets": {"Banks": [{"name": "Bank"}, {"name": "ISA", "savings": True, "items": [{"name": "ETF", "unit": "shares"}]}]},
         "liabilities": {"Loans": [{"name": "Loan"}]}}


def setup(tmp_path, rows):
    """rows: (date, description, pounds, account[, category])"""
    paths = {"db": tmp_path / "f.db", "cats": tmp_path / "categories.json",
             "rules": tmp_path / "rules.json", "bank": tmp_path / "bank.json",
             "sheet": tmp_path / "balance_sheet.json", "archived": tmp_path / "archived.json"}
    paths["cats"].write_text(json.dumps(CATS))
    paths["sheet"].write_text(json.dumps(SHEET))
    paths["rules"].write_text("[]")
    paths["bank"].write_text("{}")
    con = sqlite3.connect(paths["db"])
    con.executescript(TABLES)
    for i, (day, desc, amount, account, *cat) in enumerate(rows):
        con.execute("INSERT INTO transactions (txn_id, date, description, amount_pence, account, category) "
                    "VALUES (?, ?, ?, ?, ?, ?)", (f"t{i}", day, desc, round(amount * 100), account, cat[0] if cat else None))
    con.commit()
    con.close()
    return paths


def client_for(paths):
    return TestClient(create_app(paths["db"], paths["cats"], paths["rules"], paths["bank"], paths["sheet"],
                                 paths["archived"]))


@pytest.fixture
def pnl_client(tmp_path):
    paths = setup(tmp_path, [
        ("2026-01-05", "SALARY", 2000, "barclays", "Salary"),
        ("2026-01-02", "LANDLORD", -800, "barclays", "Rent"),
        ("2026-01-10", "TESCO", -50, "barclays", "Groceries"),
        ("2026-02-10", "TESCO", -30, "barclays", "Groceries"),
        ("2026-01-15", "MYSTERY", -20, "barclays"),
        ("2026-01-20", "AMEX PAYMENT", -100, "barclays", "Between accounts"),
        ("2026-01-20", "PAYMENT RECEIVED", 100, "amex", "Between accounts"),
        ("2026-03-01", "ODD", -5, "barclays", "Typo"),
        ("2025-12-31", "LANDLORD", -800, "barclays", "Rent"),
    ])
    return client_for(paths)


# ---------- meta and the screen ----------

def test_meta(pnl_client):
    m = pnl_client.get("/api/meta").json()
    assert [g["group"] for g in m["groups"]] == ["Income", "Bills", "Food", "Transfers"]
    assert m["accounts"] == ["amex", "barclays"]
    assert m["years"] == [2026, 2025]
    assert m["coverage"] == {"total": 9, "uncategorised": 1}


def test_home_page_is_served(pnl_client):
    r = pnl_client.get("/")
    assert r.status_code == 200 and "<title>Materiality" in r.text and 'src="app.js"' in r.text


def test_ui_files_are_served_but_nothing_else(pnl_client):
    for path in ["/app.js", "/shared/util.js", "/shared/base.css", "/pages/pnl/pnl.js", "/pages/pnl/pnl.html"]:
        r = pnl_client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
    assert "javascript" in pnl_client.get("/app.js").headers["content-type"]       # needed for ES modules
    for path in ["/analysis_app.py", "/pages/nope.js", "/../backend/server.py", "/%2e%2e/backend/server.py"]:
        assert pnl_client.get(path).status_code == 404, path
    assert pnl_client.get("/api/nope").status_code == 404


def test_missing_database_gives_503(tmp_path):
    paths = setup(tmp_path, [])
    paths["db"].unlink()
    r = client_for(paths).get("/api/meta")
    assert r.status_code == 503 and "db_builder.py" in r.json()["detail"]


# ---------- P&L ----------

def test_pnl_rows_and_totals(pnl_client):
    d = pnl_client.get("/api/pnl").json()      # defaults to the latest year
    assert d["year"] == 2026
    by_group = {s["group"]: s for s in d["sections"]}
    assert "Transfers" not in by_group                           # excluded from the table
    assert by_group["Bills"]["fixed"] is True and by_group["Food"]["fixed"] is False
    rent = next(r for r in by_group["Bills"]["rows"] if r["category"] == "Rent")
    assert rent["months"][0] == -80000 and rent["total"] == -80000
    groceries = next(r for r in by_group["Food"]["rows"] if r["category"] == "Groceries")
    assert groceries["months"][:2] == [-5000, -3000] and groceries["total"] == -8000
    t = d["totals"]
    assert t["income"]["months"][0] == 200000
    assert t["fixed"]["months"][0] == -80000
    assert t["discretionary"]["months"][:2] == [-5000, -3000]
    assert t["expenses"]["months"][0] == -85000
    assert t["uncategorised"]["months"][0] == -2000
    assert t["unrecognised"]["months"][2] == -500                # category not in categories.json
    assert t["transfers"]["months"][0] == 0                      # the pair cancels out
    assert t["net"]["months"][0] == 200000 - 85000 - 2000


def test_pnl_year_selection(pnl_client):
    d = pnl_client.get("/api/pnl?year=2025").json()
    rent = next(r for s in d["sections"] for r in s["rows"] if r["category"] == "Rent")
    assert rent["months"][11] == -80000 and rent["total"] == -80000
    assert d["totals"]["income"]["total"] == 0


# ---------- listing transactions ----------

def test_transactions_filters_sort_and_paging(pnl_client):
    def get(**params):
        return pnl_client.get("/api/transactions", params=params).json()
    assert get()["total"] == 9
    assert get(search="tesco")["total"] == 2
    assert get(account="amex")["total"] == 1
    assert get(month="2026-02")["total"] == 1
    assert get(category="Groceries")["total"] == 2
    assert get(category="__none__")["total"] == 1
    assert get(category="Rent", month="2026-01")["rows"][0]["description"] == "LANDLORD"
    assert get(sort="amount_asc")["rows"][0]["amount_pence"] == -80000     # biggest spending first
    assert get(sort="date_asc")["rows"][0]["date"] == "2025-12-31"
    page = get(limit=4, offset=4)
    assert len(page["rows"]) == 4 and page["total"] == 9


# ---------- editing categories ----------

def patch(client, txn_id, **body):
    return client.patch(f"/api/transactions/{txn_id}", json=body)


def test_label_a_transaction(tmp_path):
    paths = setup(tmp_path, [("2026-01-01", "MYSTERY", -20, "barclays")])
    c = client_for(paths)
    r = patch(c, "t0", category="eating out").json()          # case-insensitive
    assert r["transaction"]["category"] == "Eating out" and r["transaction"]["source"] == "manual"
    assert r["updated"] == 1 and r["coverage"]["uncategorised"] == 0


def test_manual_label_survives_recategorise(tmp_path):
    paths = setup(tmp_path, [("2026-01-01", "TESCO", -20, "barclays")])
    c = client_for(paths)
    patch(c, "t0", category="Rent")
    paths["rules"].write_text(json.dumps([{"pattern": "Tesco", "category": "Groceries"}]))
    c.post("/api/recategorise")
    row = c.get("/api/transactions").json()["rows"][0]
    assert (row["category"], row["source"]) == ("Rent", "manual")


def test_unknown_category_and_unknown_id_are_rejected(tmp_path):
    c = client_for(setup(tmp_path, [("2026-01-01", "X", -1, "barclays")]))
    assert patch(c, "t0", category="Grocerys").status_code == 422
    assert patch(c, "nope", category="Rent").status_code == 404


def test_clearing_a_label_falls_back_to_the_rules(tmp_path):
    paths = setup(tmp_path, [("2026-01-01", "TESCO", -20, "barclays")])
    paths["rules"].write_text(json.dumps([{"pattern": "Tesco", "category": "Groceries"}]))
    c = client_for(paths)
    patch(c, "t0", category="Rent")
    r = patch(c, "t0", category=None).json()["transaction"]
    assert (r["category"], r["source"]) == ("Groceries", "rule")


def test_clearing_a_label_with_no_matching_rule_leaves_it_uncategorised(tmp_path):
    c = client_for(setup(tmp_path, [("2026-01-01", "MYSTERY", -20, "barclays")]))
    patch(c, "t0", category="Rent")
    r = patch(c, "t0", category="").json()
    assert r["transaction"]["category"] is None and r["coverage"]["uncategorised"] == 1


def test_apply_to_merchant_only_touches_uncategorised_same_direction(tmp_path):
    c = client_for(setup(tmp_path, [
        ("2026-01-01", "SQ *COFFEE 1", -3, "barclays"),        # t0: the one I label
        ("2026-01-02", "COFFEE 22", -4, "barclays"),           # t1: same merchant -> labelled too
        ("2026-01-03", "COFFEE", 3, "barclays"),               # t2: money in (a refund) -> left alone
        ("2026-01-04", "COFFEE", -2, "barclays", "Groceries"),  # t3: already has a category -> left alone
        ("2026-01-05", "TESCO", -9, "barclays"),               # t4: different merchant -> left alone
    ]))
    r = patch(c, "t0", category="Eating out", apply_to_merchant=True).json()
    assert r["updated"] == 2
    rows = {x["txn_id"]: x for x in c.get("/api/transactions").json()["rows"]}
    assert rows["t0"]["category"] == rows["t1"]["category"] == "Eating out"
    assert rows["t2"]["category"] is None
    assert rows["t3"]["category"] == "Groceries"
    assert rows["t4"]["category"] is None


def test_without_the_checkbox_only_one_transaction_changes(tmp_path):
    c = client_for(setup(tmp_path, [("2026-01-01", "COFFEE", -3, "barclays"),
                                    ("2026-01-02", "COFFEE", -4, "barclays")]))
    assert patch(c, "t0", category="Eating out").json()["updated"] == 1
    assert c.get("/api/meta").json()["coverage"]["uncategorised"] == 1


def test_recategorise_applies_new_rules(tmp_path):
    paths = setup(tmp_path, [("2026-01-01", "TESCO", -20, "barclays")])
    c = client_for(paths)
    paths["rules"].write_text(json.dumps([{"pattern": "Tesco", "category": "Groceries"}]))
    r = c.post("/api/recategorise").json()
    assert r["coverage"]["uncategorised"] == 0 and r["by_source"]["rule"] == 1


def test_descriptions_with_html_are_returned_as_plain_text(tmp_path):
    c = client_for(setup(tmp_path, [("2026-01-01", "<img src=x onerror=alert(1)>", -1, "barclays")]))
    assert c.get("/api/transactions").json()["rows"][0]["description"] == "<img src=x onerror=alert(1)>"


# ---------- development mode (auto-refresh) ----------

def test_dev_mode_adds_reload_script_and_reports_file_changes(tmp_path, monkeypatch):
    page = tmp_path / "index.html"
    page.write_text("<html><body>hello</body></html>")
    monkeypatch.setattr(server, "UI_FILE", page)
    p = setup(tmp_path, [])
    c = TestClient(create_app(p["db"], p["cats"], p["rules"], p["bank"], dev=True))
    r = c.get("/")
    assert "hello" in r.text and "/api/dev/version" in r.text and r.headers["cache-control"] == "no-store"
    before = c.get("/api/dev/version").json()["version"]
    assert c.get("/api/dev/version").json()["version"] == before          # stable until something changes
    page.write_text("<html><body>edited</body></html>")
    ns = page.stat().st_mtime_ns + 5_000_000_000                         # force a visibly newer timestamp
    os.utime(page, ns=(ns, ns))
    assert c.get("/api/dev/version").json()["version"] != before
    script = tmp_path / "pages" / "x.js"                                  # a page's script counts too
    script.parent.mkdir()
    script.write_text("// x")
    os.utime(script, ns=(ns, ns))
    before = c.get("/api/dev/version").json()["version"]
    ns += 5_000_000_000
    os.utime(script, ns=(ns, ns))
    assert c.get("/api/dev/version").json()["version"] != before


def test_normal_mode_has_no_reload_script_or_dev_endpoint(tmp_path, monkeypatch):
    page = tmp_path / "index.html"
    page.write_text("<html><body>hello</body></html>")
    monkeypatch.setattr(server, "UI_FILE", page)
    p = setup(tmp_path, [])
    c = TestClient(create_app(p["db"], p["cats"], p["rules"], p["bank"]))
    r = c.get("/")
    assert "hello" in r.text and "dev/version" not in r.text and r.headers["cache-control"] == "no-cache"
    assert c.get("/api/dev/version").status_code == 404

# ---------- transfer group is found from categories.json, whatever it is called ----------

def test_transfer_group_named_differently_is_still_excluded_from_spending(tmp_path):
    paths = setup(tmp_path, [
        ("2026-01-05", "SALARY", 1000, "barclays", "Salary"),
        ("2026-01-10", "TESCO", -50, "barclays", "Groceries"),
        ("2026-01-20", "AMEX PAYMENT", -300, "barclays", "Between Accounts"),
        ("2026-01-20", "PAYMENT RECEIVED", 300, "amex", "Between Accounts"),
        ("2026-01-25", "T212", -200, "barclays", "Investment"),
    ])
    paths["cats"].write_text(json.dumps({"Income": ["Salary"], "Food": ["Groceries"],
                                         "Internal Transfer": ["Between Accounts", "Investment"]}))
    c = client_for(paths)
    d = c.get("/api/pnl").json()
    assert [s["group"] for s in d["sections"]] == ["Income", "Food"]
    assert d["totals"]["discretionary"]["months"][0] == -5000          # transfers are not spending
    assert d["totals"]["unrecognised"]["months"][0] == 0               # nor are they "unknown"
    assert d["totals"]["transfers"]["months"][0] == -20000             # the pair cancels; investment remains
    assert d["totals"]["net"]["months"][0] == 100000 - 5000

    # auto-detected transfers get the spelling from categories.json
    con = sqlite3.connect(paths["db"])
    con.execute("UPDATE transactions SET category = NULL WHERE txn_id IN ('t2', 't3')")
    con.commit(); con.close()
    c.post("/api/recategorise")
    rows = {x["txn_id"]: x for x in c.get("/api/transactions").json()["rows"]}
    assert (rows["t2"]["category"], rows["t2"]["source"]) == ("Between Accounts", "transfer")
    assert rows["t3"]["category"] == "Between Accounts"


# ---------- balance sheet ----------

def put(client, item, month, **body):
    return client.put(f"/api/balances/{item}/{month}", json=body)


def test_balance_sheet_round_trip(tmp_path):
    c = client_for(setup(tmp_path, []))
    r = put(c, "Bank", "2026-02", value_pence=12345).json()         # saving returns the year's sheet
    assert r["year"] == 2026 and r["assets"]["months"][1] == 12345
    put(c, "ETF", "2026-02", value_pence=5000, quantity=2.5)
    put(c, "Loan", "2026-02", value_pence=3000)
    put(c, "Bank", "2026-01", value_pence=10000)
    d = c.get("/api/balance_sheet?year=2026").json()
    assert d["year"] == 2026 and d["as_of"][1] == "2026-02-02"
    banks = d["assets"]["sections"][0]["subsections"][0]
    assert [row["item"] for row in banks["rows"]] == ["Bank", "ISA"]
    assert banks["rows"][1]["months"][1] == 5000 and banks["rows"][1]["children"][0]["quantity"][1] == 2.5
    assert d["liabilities"]["months"][1] == 3000
    assert d["net"][:3] == [10000, 14345, None] and d["change"][1] == 4345
    assert c.get("/api/balance_sheet?year=2030").json()["net"] == [None] * 12
    d = c.get("/api/balance_sheet").json()                           # defaults to the current year (or later)
    assert d["year"] == max(2026, date.today().year) and date.today().year in d["years"]


def test_clearing_a_balance_cell(tmp_path):
    c = client_for(setup(tmp_path, []))
    put(c, "Bank", "2026-03", value_pence=100)
    d = put(c, "Bank", "2026-03", value_pence=None).json()
    assert d["assets"]["months"][2] is None


def test_balance_sheet_rejects_bad_item_or_month(tmp_path):
    c = client_for(setup(tmp_path, []))
    assert put(c, "ISA", "2026-01", value_pence=1).status_code == 422       # a subtotal, not a line
    assert put(c, "Nope", "2026-01", value_pence=1).status_code == 422
    assert put(c, "Bank", "2026-13", value_pence=1).status_code == 422
    assert put(c, "Bank", "2026-01", value_pence="lots").status_code == 422


def test_broken_layout_gives_503(tmp_path):
    paths = setup(tmp_path, [])
    paths["sheet"].write_text(json.dumps({"assets": {"S": [{"name": "X"}, {"name": "X"}]}, "liabilities": {}}))
    r = client_for(paths).get("/api/balance_sheet")
    assert r.status_code == 503 and "more than once" in r.json()["detail"]


# ---------- orphans ----------

def test_orphan_move_and_delete_back_up_first(tmp_path):
    paths = setup(tmp_path, [])
    c = client_for(paths)
    put(c, "Bank", "2026-01", value_pence=500)
    put(c, "Loan", "2026-01", value_pence=70)
    renamed = json.loads(json.dumps(SHEET).replace('"Bank"', '"Main bank"').replace('"Loan"', '"Mortgage"'))
    paths["sheet"].write_text(json.dumps(renamed))
    assert [o["item"] for o in c.get("/api/balance_sheet?year=2026").json()["orphans"]] == ["Bank", "Loan"]

    assert c.post("/api/orphans/move", json={"item": "Bank", "to": "Mortgage"}).status_code == 422   # other side
    assert c.post("/api/orphans/move", json={"item": "Bank"}).status_code == 422                     # no target
    assert c.post("/api/orphans/delete", json={"item": "Main bank"}).status_code == 422              # not an orphan
    assert c.post("/api/orphans/rename", json={"item": "Bank"}).status_code == 404
    assert not (tmp_path / "backups").exists()                     # nothing changed, so no backup either

    r = c.post("/api/orphans/move", json={"item": "Bank", "to": "Main bank", "year": 2026}).json()
    assert r["assets"]["months"][0] == 500 and [o["item"] for o in r["orphans"]] == ["Loan"]
    assert "Moved 1 month" in r["message"] and (tmp_path / "backups" / r["backup"]).exists()
    r = c.post("/api/orphans/delete", json={"item": "Loan", "year": 2026}).json()
    assert r["orphans"] == [] and r["liabilities"]["months"][0] is None
    assert len(list((tmp_path / "backups").glob("*.db"))) == 2


# ---------- archived rows ----------

def archive(client, tab, name, on=True):
    return client.put(f"/api/archived/{tab}", json={"name": name, "archived": on})


def test_archiving_hides_rows_but_keeps_totals(tmp_path):
    paths = setup(tmp_path, [("2026-01-02", "LANDLORD", -800, "barclays", "Rent")])
    c = client_for(paths)
    before = c.get("/api/pnl?year=2026").json()
    assert before["archived"] == [] and c.get("/api/balance_sheet").json()["archived"] == []

    assert archive(c, "pnl", "rent").json() == {"archived": ["Rent"]}      # spelled as in categories.json
    assert archive(c, "balance_sheet", "ISA").json() == {"archived": ["ISA"]}   # a parent line is allowed
    after = c.get("/api/pnl?year=2026").json()
    assert after["archived"] == ["Rent"] and after["totals"] == before["totals"]
    assert c.get("/api/balance_sheet").json()["archived"] == ["ISA"]
    assert put(c, "Bank", "2026-01", value_pence=1).json()["archived"] == ["ISA"]   # saving a cell keeps it
    assert json.loads(paths["archived"].read_text()) == {"pnl": ["Rent"], "balance_sheet": ["ISA"]}

    assert archive(c, "pnl", "Rent", on=False).json() == {"archived": []}
    assert archive(c, "pnl", "Rent", on=False).json() == {"archived": []}  # unarchiving twice is fine


def test_archiving_rejects_unknown_rows_and_tabs(tmp_path):
    c = client_for(setup(tmp_path, []))
    assert archive(c, "pnl", "Bank").status_code == 422                  # a balance-sheet line, not a category
    assert archive(c, "balance_sheet", "Nope").status_code == 422
    assert archive(c, "budget", "Rent").status_code == 404


def test_broken_archived_file_gives_503(tmp_path):
    paths = setup(tmp_path, [])
    paths["archived"].write_text(json.dumps({"pnl": "Rent"}))
    c = client_for(paths)
    r = c.get("/api/pnl")
    assert r.status_code == 503 and "'pnl' must be a list" in r.json()["detail"]
    assert archive(c, "pnl", "Rent").status_code == 503
    assert json.loads(paths["archived"].read_text()) == {"pnl": "Rent"}   # left alone for you to fix


# ---------- dashboard ----------

def test_dashboard_defaults_and_through(pnl_client):
    d = pnl_client.get("/api/dashboard?through=2").json()            # fixture: Jan salary 2000, rent 800,
    assert d["year"] == 2026 and d["through"] == 2                    # groceries 50 (Jan) + 30 (Feb)
    by = {g["group"]: g for g in d["groups"]}
    assert "Transfers" not in by
    assert by["Food"]["rows"][0] == {"category": "Groceries", "ytd": -8000, "average": -4000}
    assert d["income"] == {"ytd": 200000, "average": 100000}
    assert d["uncategorised"]["ytd"] == -2000 and d["unrecognised"]["ytd"] == 0   # "Typo" is in March
    assert d["balance_sheet"] == {"month": None, "savings": None, "net": None}
    assert d["savings"] == {"amount": 0, "through": "2026-02", "accounts": ["trading212"]}
    assert d["notes"] == []
    assert 1 <= pnl_client.get("/api/dashboard").json()["through"] <= 12         # a sensible default
    assert pnl_client.get("/api/dashboard?through=13").status_code == 422


def test_dashboard_merges_budgets_and_latest_savings(pnl_client):
    assert pnl_client.put("/api/budgets/rent", json={"monthly_pence": 80000}).json() == {"budgets": {"Rent": 80000}}
    put(pnl_client, "ETF", "2026-02", value_pence=5000)
    put(pnl_client, "Loan", "2026-02", value_pence=1000)
    put(pnl_client, "Bank", "2026-01", value_pence=99999)              # older month: ignored
    d = pnl_client.get("/api/dashboard?through=1").json()
    bills = next(g for g in d["groups"] if g["group"] == "Bills")
    assert [(r["category"], r.get("expected")) for r in bills["rows"]] == [("Rent", 80000), ("Phone", None)]
    assert bills["expected"] == 80000
    assert d["balance_sheet"] == {"month": "2026-02", "savings": 5000, "net": 4000}
    assert pnl_client.put("/api/budgets/Rent", json={"monthly_pence": None}).json() == {"budgets": {}}
    assert pnl_client.put("/api/budgets/Groceries", json={"monthly_pence": 1}).status_code == 422
    assert pnl_client.put("/api/budgets/Nope", json={"monthly_pence": 1}).status_code == 422


def test_notes_endpoints(pnl_client):
    c = pnl_client
    r = c.post("/api/notes", json={"title": " Plan ", "body": "save more"})
    assert r.status_code == 201
    note = r.json()
    assert note["title"] == "Plan" and note["body"] == "save more" and note["created_at"]
    second = c.post("/api/notes", json={"title": "Later"}).json()
    assert [n["title"] for n in c.get("/api/notes").json()["notes"]] == ["Later", "Plan"]
    assert c.get(f"/api/notes/{note['note_id']}").json()["body"] == "save more"
    edited = c.put(f"/api/notes/{note['note_id']}", json={"body": "save much more"}).json()
    assert (edited["title"], edited["body"]) == ("Plan", "save much more")
    assert c.put(f"/api/notes/{note['note_id']}", json={"title": "  "}).status_code == 422
    assert c.post("/api/notes", json={"title": ""}).status_code == 422
    assert c.delete(f"/api/notes/{second['note_id']}").json() == {"deleted": second["note_id"]}
    assert c.delete(f"/api/notes/{second['note_id']}").status_code == 404
    assert c.get("/api/notes/999").status_code == 404 and c.put("/api/notes/999", json={"body": "x"}).status_code == 404


# ---------- budget ----------

def test_budget_endpoints(pnl_client):
    c = pnl_client                                         # fixture: Jan rent 800, groceries 50 (Jan) + 30 (Feb)
    assert c.put("/api/budget/net_income", json={"net_income_pence": 250000}).json() == {"net_income": 250000}
    assert c.put("/api/budget/targets/rent", json={"percent": 32}).json() == {"targets": {"Rent": {"percent": 32.0, "amount_pence": None}}}
    d = c.get("/api/budget?start=2026-01&end=2026-02&month=2026-01").json()
    assert (d["months"], d["net_income"], d["month"]) == (2, 250000, "2026-01")
    assert [g["group"] for g in d["groups"]] == ["Bills", "Food"]
    rent = d["groups"][0]["rows"][0]
    assert rent == {"category": "Rent", "percent": 32.0, "target": 80000, "mode": "percent", "average": -40000,
                    "month": -80000, "diff": 0, "diff_percent": 0.0}
    c.put("/api/budget/targets/Phone", json={"amount_pence": 2500})                   # 1% of 250,000
    phone = c.get("/api/budget?start=2026-01&end=2026-02&month=2026-01").json()["groups"][0]["rows"][1]
    assert (phone["percent"], phone["target"], phone["mode"]) == (1.0, 2500, "amount")
    assert c.put("/api/budget/targets/Phone", json={"percent": 1, "amount_pence": 1}).status_code == 422
    c.put("/api/budget/targets/Phone", json={})
    groceries = d["groups"][1]["rows"][0]
    assert (groceries["average"], groceries["month"]) == (-4000, -5000)
    assert d["total"]["percent"] == 32.0 and d["unallocated"] == {"percent": 68.0, "target": 170000}
    assert c.get("/api/budget").status_code == 200                               # sensible defaults
    assert c.get("/api/budget?start=2026-03&end=2026-01").status_code == 422
    assert c.get("/api/budget?month=2026-13").status_code == 422
    assert c.put("/api/budget/targets/Salary", json={"percent": 5}).status_code == 422
    assert c.put("/api/budget/targets/Nope", json={"percent": 5}).status_code == 422
    assert c.put("/api/budget/targets/Rent", json={"percent": 150}).status_code == 422
    assert c.put("/api/budget/net_income", json={"net_income_pence": -1}).status_code == 422
    assert c.put("/api/budget/targets/Rent", json={"percent": None}).json() == {"targets": {}}
