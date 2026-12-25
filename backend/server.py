"""
server.py - the web app: a small API plus the screen (frontend/index.html and its pages).

    python backend/server.py          then open  http://127.0.0.1:8000
                                      (also starts the Analysis page, a Streamlit app, on port 8501;
                                      add --no-analysis to skip it)
    python backend/server.py --dev    same, but the page refreshes itself when you save a
                                      file of the UI, and the server restarts when you
                                      save a .py file (for when you are editing the app)

It only listens on your own computer (127.0.0.1), so nobody else can see your data.
It reads and writes the same transaction_db.db as the other scripts. Run db_builder.py and
categorise.py first so there is something to show.

WHAT THE API OFFERS (the screen uses these; you can also open them in a browser)
    GET   /api/meta                  categories, accounts, years, how many are uncategorised
    GET   /api/pnl?year=2026         the profit & loss table, as numbers
    GET   /api/transactions?...      the raw transactions, with filters and paging
    PATCH /api/transactions/{id}     change one transaction's category (a manual label)
    POST  /api/recategorise          re-apply rules.json and transfer detection
    GET   /api/balance_sheet?year=   the balance sheet, as numbers (layout from balance_sheet.json)
    PUT   /api/balances/{item}/{month}   set (or clear) one balance-sheet cell
    PUT   /api/archived/{tab}        hide or show a P&L or Balance Sheet row (tab: pnl, balance_sheet)
    POST  /api/orphans/{action}      move (to a renamed line) or delete the entries of an old line
    GET   /api/dashboard?year=&through=  totals and averages Jan..through, budgets, savings, notes
    PUT   /api/budgets/{category}    expected monthly amount for a Bills category (null clears)
    GET/POST /api/notes, GET/PUT/DELETE /api/notes/{id}   dated notes with a title
    GET   /api/budget?start=&end=&month=   target share of net income per category vs actual spend
    PUT   /api/budget/net_income     monthly net income the targets are a share of
    PUT   /api/budget/targets/{category}   target percent OR amount for one expense category (both null clears)
    GET   /api/export.xlsx?year=     the P&L and Balance Sheet as an Excel workbook (download)

All money is sent as whole pence. Spending is negative, income is positive.
"""
import argparse
import atexit
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import date
from contextlib import contextmanager
from pathlib import Path
from typing import Optional
import threading
import webbrowser

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

import archived
import balance_sheet
import categorise
import export
import metrics
from io import BytesIO
from archived import ARCHIVED_FILE
from balance_sheet import SHEET_FILE
from import_labels import backup_database
from categorise import (BANK_MAP_FILE, CATEGORIES_FILE, DB_FILE, PROJECT_ROOT, RULES_FILE,
                        clean_merchant, ensure_schema, find_category, load_categories, set_manual)

UI_FILE = PROJECT_ROOT / "frontend" / "index.html"   # the page; app.js, shared/ and pages/ sit next to it
UI_TYPES = (".html", ".js", ".css")   # the only files served from frontend/ (not analysis_app.py or notebooks)
ANALYSIS_APP = PROJECT_ROOT / "frontend" / "analysis_app.py"
ANALYSIS_PORT = 8501             # must match ANALYSIS_PORT in frontend/pages/analysis/analysis.js
UNCATEGORISED = "__none__"       # filter value meaning "no category yet"
SORTS = {"date_desc": "date DESC, rowid DESC", "date_asc": "date ASC, rowid ASC",
         "amount_asc": "amount_pence ASC",       # biggest spending first
         "amount_desc": "amount_pence DESC"}     # biggest income first


# Development mode only: added to the page so it reloads itself when the version changes
DEV_SCRIPT = """<script>
(() => { let last; setInterval(async () => {
  try { const v = (await (await fetch('/api/dev/version')).json()).version;
        if (last && v !== last) location.reload(); last = v; } catch (e) {}   // server restarting: try again
}, 700); })();
</script>
"""


class CategoryUpdate(BaseModel):
    category: Optional[str] = None       # null/empty = remove my label and go back to automatic
    apply_to_merchant: bool = False      # also label other uncategorised ones from the same merchant


class BalanceUpdate(BaseModel):
    value_pence: Optional[int] = None    # null = clear the cell
    quantity: Optional[float] = None     # e.g. number of shares
    memo_amount: Optional[float] = None  # amount in the item's memo currency


class OrphanAction(BaseModel):
    item: str                            # a name with balance entries that is no longer in balance_sheet.json
    to: Optional[str] = None             # move only: the line that takes over its entries
    year: Optional[int] = None           # the year on screen, sent back redrawn


class ArchiveUpdate(BaseModel):
    name: str                            # a category (P&L) or a balance-sheet line
    archived: bool                       # false = show it again


class BudgetUpdate(BaseModel):
    monthly_pence: Optional[int] = None  # null = no expected amount


class NoteCreate(BaseModel):
    title: str
    body: str = ""


class NoteUpdate(BaseModel):
    title: Optional[str] = None          # only the fields given are changed
    body: Optional[str] = None


class NetIncomeUpdate(BaseModel):
    net_income_pence: int


class TargetUpdate(BaseModel):
    percent: Optional[float] = None      # a share of net income ...
    amount_pence: Optional[int] = None   # ... or a fixed amount; both null = no target

def _open_browser():
    webbrowser.open("http://127.0.0.1:8000")


def create_app(db_file=DB_FILE, categories_file=CATEGORIES_FILE, rules_file=RULES_FILE,
               bank_map_file=BANK_MAP_FILE, sheet_file=SHEET_FILE, archived_file=ARCHIVED_FILE, dev=False):
    app = FastAPI(title="Finance")
    started = time.time_ns()     # changes whenever the server restarts

    @contextmanager
    def db():
        if not Path(db_file).exists():
            raise HTTPException(503, f"{db_file} not found. Run db_builder.py first.")
        con = sqlite3.connect(db_file)
        con.row_factory = sqlite3.Row
        try:
            try:
                ensure_schema(con)
                balance_sheet.ensure_table(con, sheet_file)
                metrics.ensure_tables(con)
                con.commit()
            except RuntimeError as e:
                raise HTTPException(503, str(e))
            yield con
        finally:
            con.close()

    def groups():                       # {"Bills": ["Rent", ...], ...} in file order
        with open(categories_file, encoding="utf-8") as f:
            return json.load(f)

    def coverage(con):
        total, uncategorised = con.execute(
            "SELECT COUNT(*), SUM(category IS NULL) FROM transactions").fetchone()
        return {"total": total, "uncategorised": uncategorised or 0}

    def latest_year(con):
        row = con.execute("SELECT MAX(substr(date, 1, 4)) FROM transactions").fetchone()[0]
        return int(row) if row else date.today().year

    def fetch(con, txn_id):
        row = con.execute("SELECT txn_id, date, account, description, amount_pence, category, "
                          "category_source AS source, bank_category, misc "
                          "FROM transactions WHERE txn_id = ?", (txn_id,)).fetchone()
        return dict(row) if row else None

    @app.get("/")
    def home():
        # "no-cache": the browser always checks for a newer copy, so a plain refresh shows your edits
        if not dev:
            return FileResponse(UI_FILE, headers={"Cache-Control": "no-cache"})
        html = UI_FILE.read_text(encoding="utf-8").replace("</body>", DEV_SCRIPT + "</body>")
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    if dev:
        @app.get("/api/dev/version")
        def dev_version():       # changes when a UI file is saved or the server restarts
            newest = max(f.stat().st_mtime_ns for f in UI_FILE.parent.rglob("*") if f.suffix in UI_TYPES)
            return {"version": f"{newest}-{started}"}

    @app.get("/api/meta")
    def meta():
        with db() as con:
            return {
                "groups": [{"group": g, "categories": names} for g, names in groups().items()],
                "accounts": [r[0] for r in con.execute("SELECT DISTINCT account FROM transactions ORDER BY 1")],
                "years": [int(r[0]) for r in con.execute(
                    "SELECT DISTINCT substr(date, 1, 4) FROM transactions ORDER BY 1 DESC")],
                "coverage": coverage(con),
            }

    @app.get("/api/pnl")
    def pnl(year: Optional[int] = None):
        known = load_categories(categories_file)
        with db() as con:
            years = [int(r[0]) for r in con.execute(
                "SELECT DISTINCT substr(date, 1, 4) FROM transactions ORDER BY 1 DESC")]
            year = year or (years[0] if years else date.today().year)
            return {**metrics.pnl(con, groups(), known, year), "years": years, "coverage": coverage(con),
                    "archived": archived_rows()["pnl"]}

    @app.get("/api/transactions")
    def transactions(search: str = "", account: str = "", month: str = "", category: str = "",
                     sort: str = "date_desc", limit: int = 100, offset: int = 0):
        where, params = [], []
        if search:
            like = f"%{search.lower()}%"
            where.append("(LOWER(description) LIKE ? OR LOWER(COALESCE(merchant, '')) LIKE ?)")
            params += [like, like]
        if account:
            where.append("account = ?")
            params.append(account)
        if month:
            where.append("substr(date, 1, 7) = ?")
            params.append(month)
        if category == UNCATEGORISED:
            where.append("category IS NULL")
        elif category:
            where.append("category = ?")
            params.append(category)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        limit = max(1, min(limit, 500))
        with db() as con:
            total = con.execute(f"SELECT COUNT(*) FROM transactions {clause}", params).fetchone()[0]
            rows = con.execute(
                f"SELECT txn_id, date, account, description, amount_pence, category, "
                f"category_source AS source, bank_category, misc FROM transactions {clause} "
                f"ORDER BY {SORTS.get(sort, SORTS['date_desc'])} LIMIT ? OFFSET ?",
                params + [limit, max(0, offset)]).fetchall()
        return {"total": total, "rows": [dict(r) for r in rows]}

    @app.patch("/api/transactions/{txn_id}")
    def set_category(txn_id: str, body: CategoryUpdate):
        categories = load_categories(categories_file)
        with db() as con:
            target = fetch(con, txn_id)
            if target is None:
                raise HTTPException(404, "No such transaction")
            if body.category:
                canonical = find_category(body.category, categories)
                if canonical is None:
                    raise HTTPException(422, f"'{body.category}' is not in categories.json")
                ids = [txn_id]
                if body.apply_to_merchant:
                    # same cleaned merchant, same direction (in/out), and still uncategorised
                    merchant, incoming = clean_merchant(target["description"]), target["amount_pence"] > 0
                    ids += [r["txn_id"] for r in con.execute(
                        "SELECT txn_id, description, amount_pence FROM transactions "
                        "WHERE category IS NULL AND txn_id != ?", (txn_id,))
                        if clean_merchant(r["description"]) == merchant and (r["amount_pence"] > 0) == incoming]
                set_manual(con, ids, canonical, categories)
            else:
                ids = [txn_id]
                with con:
                    con.execute("UPDATE transactions SET category = NULL, category_source = NULL, "
                                "matched_rule = NULL WHERE txn_id = ?", (txn_id,))
        if not body.category:   # fall back to whatever the rules say about it
            categorise.run(db_file, categories_file, rules_file, bank_map_file, verbose=False)
        with db() as con:
            return {"updated": len(ids), "transaction": fetch(con, txn_id), "coverage": coverage(con)}

    @app.post("/api/recategorise")
    def recategorise():
        stats = categorise.run(db_file, categories_file, rules_file, bank_map_file, verbose=False)
        with db() as con:
            return {"by_source": stats["by_source"], "transfer_pairs": stats["transfer_pairs"],
                    "coverage": coverage(con)}

    def sheet_layout():                 # a broken balance_sheet.json is reported, not a crash
        try:
            return balance_sheet.load_sheet(sheet_file)
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(503, str(e))

    def archived_rows():                # a broken archived.json is reported, not a crash
        try:
            return archived.load(archived_file)
        except ValueError as e:
            raise HTTPException(503, str(e))

    def sheet_for(con, layout, year):   # the sheet plus which of its lines are archived
        return {**balance_sheet.build_sheet(con, layout, year), "archived": archived_rows()["balance_sheet"]}

    @app.get("/api/balance_sheet")
    def get_balance_sheet(year: Optional[int] = None):
        layout = sheet_layout()
        with db() as con:
            return sheet_for(con, layout, year or balance_sheet.default_year(con))

    @app.get("/api/export.xlsx")
    def export_excel(year: Optional[int] = None):
        layout, known = sheet_layout(), load_categories(categories_file)
        with db() as con:
            year = year or latest_year(con)
            data = export.export_xlsx(con, groups(), known, layout, year, BytesIO()).getvalue()
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="finance-{year}.xlsx"'})

    @app.put("/api/balances/{item}/{month}")
    def put_balance(item: str, month: str, body: BalanceUpdate):
        layout = sheet_layout()
        if item not in layout["leaves"]:
            raise HTTPException(422, f"'{item}' is not a line item in balance_sheet.json")
        if not balance_sheet.MONTH_RE.match(month):
            raise HTTPException(422, f"month must be YYYY-MM, got '{month}'")
        with db() as con:
            if body.value_pence is None:
                balance_sheet.delete_balance(con, item, month)
            else:
                balance_sheet.set_balance(con, layout, item, month, body.value_pence,
                                          body.quantity, body.memo_amount)
            return sheet_for(con, layout, int(month[:4]))

    @app.post("/api/orphans/{action}")
    def orphan_action(action: str, body: OrphanAction):
        """Move an old line's entries to the line it was renamed to, or delete them. Backs up first."""
        if action not in ("move", "delete"):
            raise HTTPException(404, "action must be 'move' or 'delete'")
        if action == "move" and not body.to:
            raise HTTPException(422, "say which line to move the entries to")
        layout = sheet_layout()
        with db() as con:
            try:
                balance_sheet.check_orphan_action(con, layout, body.item, body.to if action == "move" else None)
            except ValueError as e:
                raise HTTPException(422, str(e))
            backup = backup_database(db_file)
            if action == "move":
                moved, left = balance_sheet.move_orphan(con, layout, body.item, body.to)
                message = f"Moved {moved} month(s) from '{body.item}' to '{body.to}'"
                if left:
                    message += f". {left} month(s) '{body.to}' already had were left under the old name"
            else:
                message = f"Deleted {balance_sheet.delete_orphan(con, layout, body.item)} entries for '{body.item}'"
            return {**sheet_for(con, layout, body.year or balance_sheet.default_year(con)),
                    "message": message, "backup": backup.name}

    @app.put("/api/archived/{tab}")
    def put_archived(tab: str, body: ArchiveUpdate):
        """Hide (or show again) a row on the P&L or Balance Sheet. Totals are not affected."""
        if tab == "pnl":
            name = find_category(body.name, load_categories(categories_file))
        elif tab == "balance_sheet":
            name = body.name if body.name in balance_sheet.item_names(sheet_layout()) else None
        else:
            raise HTTPException(404, f"tab must be one of {list(archived.TABS)}")
        if name is None:
            raise HTTPException(422, f"'{body.name}' is not a row on that tab")
        archived_rows()                 # refuse to overwrite a file with problems in it
        return {"archived": archived.set_archived(archived_file, tab, name, body.archived)}

    @app.get("/api/dashboard")
    def get_dashboard(year: Optional[int] = None, through: Optional[int] = None):
        if through is not None and not 1 <= through <= 12:
            raise HTTPException(422, "through must be a month number from 1 to 12")
        layout, known = sheet_layout(), load_categories(categories_file)
        with db() as con:
            return metrics.dashboard(con, groups(), known, layout, year or latest_year(con), through)

    @app.put("/api/budgets/{category}")
    def put_budget(category: str, body: BudgetUpdate):
        known = load_categories(categories_file)
        canonical = find_category(category, known)
        if canonical is None or known[canonical] != metrics.BUDGET_GROUP:
            raise HTTPException(422, f"'{category}' is not a category in the {metrics.BUDGET_GROUP} group")
        with db() as con:
            metrics.set_budget(con, known, canonical, body.monthly_pence)
            return {"budgets": metrics.budgets(con)}

    @app.get("/api/notes")
    def list_notes():
        with db() as con:
            return {"notes": metrics.list_notes(con)}

    @app.post("/api/notes", status_code=201)
    def create_note(body: NoteCreate):
        if not body.title.strip():
            raise HTTPException(422, "a note needs a title")
        with db() as con:
            return metrics.get_note(con, metrics.add_note(con, body.title, body.body))

    @app.get("/api/notes/{note_id}")
    def read_note(note_id: int):
        with db() as con:
            note = metrics.get_note(con, note_id)
        if note is None:
            raise HTTPException(404, "No such note")
        return note

    @app.put("/api/notes/{note_id}")
    def edit_note(note_id: int, body: NoteUpdate):
        if body.title is not None and not body.title.strip():
            raise HTTPException(422, "a note needs a title")
        with db() as con:
            if not metrics.update_note(con, note_id, body.title, body.body):
                raise HTTPException(404, "No such note")
            return metrics.get_note(con, note_id)

    @app.delete("/api/notes/{note_id}")
    def remove_note(note_id: int):
        with db() as con:
            if not metrics.delete_note(con, note_id):
                raise HTTPException(404, "No such note")
        return {"deleted": note_id}

    @app.get("/api/budget")
    def get_budget(start: Optional[str] = None, end: Optional[str] = None, month: Optional[str] = None):
        known = load_categories(categories_file)
        with db() as con:
            year = latest_year(con)
            end = end or f"{year}-{metrics.default_through(year):02d}"   # default: this year to the last completed month
            start, month = start or f"{end[:4]}-01", month or end
            try:
                return metrics.budget(con, groups(), known, start, end, month)
            except ValueError as e:
                raise HTTPException(422, str(e))

    @app.put("/api/budget/net_income")
    def put_net_income(body: NetIncomeUpdate):
        if body.net_income_pence < 0:
            raise HTTPException(422, "net income cannot be negative")
        with db() as con:
            metrics.set_setting(con, metrics.NET_INCOME_KEY, body.net_income_pence)
            return {"net_income": metrics.net_income(con)}

    @app.put("/api/budget/targets/{category}")
    def put_target(category: str, body: TargetUpdate):
        known = load_categories(categories_file)
        canonical = find_category(category, known)
        if canonical is None:
            raise HTTPException(422, f"'{category}' is not in categories.json")
        with db() as con:
            try:
                metrics.set_target(con, known, canonical, body.percent, body.amount_pence)
            except ValueError as e:
                raise HTTPException(422, str(e))
            return {"targets": metrics.targets(con)}

    # Last, so it never shadows an API route: app.js and the files under shared/ and pages/
    @app.get("/{path:path}")
    def ui_file(path: str):
        root = UI_FILE.parent.resolve()
        file = (root / path).resolve()
        if file.suffix not in UI_TYPES or not file.is_relative_to(root) or not file.is_file():
            raise HTTPException(404, "Not found")
        return FileResponse(file, headers={"Cache-Control": "no-cache"})   # always check for a newer copy

    return app


app = create_app(dev=os.environ.get("FINANCE_DEV") == "1")


def start_analysis():
    """Run the Streamlit Analysis page alongside this server, and stop it when we stop."""
    if importlib.util.find_spec("streamlit") is None:
        print("Analysis tab disabled: streamlit is not installed (pip install -r reqs.txt)")
        return
    process = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ANALYSIS_APP),
         "--server.port", str(ANALYSIS_PORT), "--server.address", "127.0.0.1"],
        cwd=PROJECT_ROOT, stdout=subprocess.DEVNULL)   # cwd: picks up .streamlit/config.toml
    atexit.register(process.terminate)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the finance app")
    parser.add_argument("--dev", action="store_true",
                        help="auto-refresh the page and restart the server when files are saved")
    parser.add_argument("--no-analysis", action="store_true", help="don't start the Streamlit Analysis page")
    args = parser.parse_args()
    if not args.no_analysis:
        start_analysis()

    threading.Timer(1, _open_browser).start()  
    print("If the page does not open automatically, \nopen http://127.0.0.1:8000 in your browser (Ctrl+C to stop)")
    if args.dev:
        os.environ["FINANCE_DEV"] = "1"       # read by the restarted server process above
        here = str(Path(__file__).resolve().parent)
        uvicorn.run("server:app", app_dir=here, reload=True, reload_dirs=[here],
                    host="127.0.0.1", port=8000, log_level="warning")
    else:
        uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")