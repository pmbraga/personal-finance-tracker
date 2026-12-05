"""
export.py - the P&L and the Balance Sheet for one year, as one Excel workbook with two sheets.

    python backend/export.py                      latest year -> data/exports/finance-<year>.xlsx
    python backend/export.py --year 2025 --out ~/Desktop/finance-2025.xlsx

The app's "Export to Excel" button calls the same function (GET /api/export.xlsx?year=).
The sheets mirror the P&L and Balance Sheet tabs: same rows, same totals, values in pounds.
The figures are values, not formulas, so they always match what the app shows.
"""
import argparse
import sqlite3
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

import balance_sheet
import metrics
from categorise import CATEGORIES_FILE, DB_FILE, PROJECT_ROOT, load_categories

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONEY = '#,##0.00;(#,##0.00);"–"'          # spending in brackets, zero as a dash, like the app
QUANTITY = "#,##0.########"
EXPORT_DIR = PROJECT_ROOT / "data" / "exports"   # inside data/, so exports stay out of git

BOLD = Font(bold=True)
MUTED = Font(italic=True, color="6B7280", size=9)
GROUP_FILL = PatternFill("solid", fgColor="F3F4F6")
TOTAL_BORDER = Border(top=Side(style="thin", color="1C1C1E"))


class _Writer:
    """Appends rows of label + 12 (+1) values with the app's styles."""

    def __init__(self, ws, title, header, extra_column=None):
        self.ws = ws
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=14)
        ws.append([])
        ws.append([header, *MONTHS] + ([extra_column] if extra_column else []))
        for cell in ws[3]:
            cell.font = BOLD
            cell.fill = GROUP_FILL
            if cell.column > 1:
                cell.alignment = Alignment(horizontal="right")
        ws.column_dimensions["A"].width = 38
        for col in range(2, 16):
            ws.column_dimensions[ws.cell(1, col).column_letter].width = 13
        ws.freeze_panes = "B4"

    def row(self, label, values=(), style=None, indent=0, number_format=MONEY):
        """values in pence (None = blank cell), or raw numbers when number_format isn't MONEY."""
        to_cell = (lambda v: None if v is None else v / 100) if number_format == MONEY else (lambda v: v)
        self.ws.append([label, *(to_cell(v) for v in values)])
        cells = self.ws[self.ws.max_row]
        cells[0].alignment = Alignment(indent=indent)
        for cell in cells[1:]:
            cell.number_format = number_format
        for cell in cells:
            if style == "group":
                cell.font, cell.fill = BOLD, GROUP_FILL
            elif style == "total":
                cell.font, cell.border = BOLD, TOTAL_BORDER
            elif style == "subtotal":
                cell.font = BOLD
            elif style == "muted":
                cell.font = MUTED

    def blank(self):
        self.ws.append([])


def _pnl_sheet(ws, data):
    w = _Writer(ws, f"P&L {data['year']}", "Category", "Year to date")
    line = lambda label, l, style=None, indent=0: w.row(label, [*l["months"], l["total"]], style, indent)
    sections, t = data["sections"], data["totals"]

    def section(s):
        line(s["group"], s["total"], "group")
        for r in s["rows"]:
            line(r["category"], r, indent=1)

    for s in sections:
        if s["kind"] == "income":
            section(s)
    for s in sections:
        if s["kind"] == "expense" and s["fixed"]:
            section(s)
    line("Total Fixed Expenses", t["fixed"], "total")
    for s in sections:
        if s["kind"] == "expense" and not s["fixed"]:
            section(s)
    line("Total Discretionary Expenses", t["discretionary"], "total")
    line("Total Expenses", t["expenses"], "total")
    line("Net cash flow", t["net"], "total")
    w.blank()
    w.row("For checking", style="muted")
    line("Uncategorised (still to label)", t["uncategorised"])
    if t["unrecognised"]["total"]:
        line("Category not in categories.json", t["unrecognised"])
    line("Transfers between accounts (should be near zero)", t["transfers"])


def _balance_sheet(ws, data):
    w = _Writer(ws, f"Balance Sheet {data['year']}", "Line")
    w.row("As at", [date.fromisoformat(d).strftime("%d/%m") for d in data["as_of"]], "muted",
          number_format="@")

    def leaf(r, indent):
        w.row(r["item"], r["months"], indent=indent)
        if "quantity" in r:
            w.row(r["unit"], r["quantity"], "muted", indent + 2, QUANTITY)
        if "memo" in r:
            w.row(r["memo_currency"], r["memo"], "muted", indent + 2, "#,##0.00")

    for side_name, side in (("Assets", data["assets"]), ("Liabilities", data["liabilities"])):
        w.blank()
        w.row(side_name, style="subtotal")
        for sec in side["sections"]:
            w.row(sec["name"], sec["months"], "group")
            for sub in sec["subsections"]:
                if sub["name"]:
                    w.row(sub["name"], style="subtotal", indent=1)
                for r in sub["rows"]:
                    if "children" in r:
                        w.row(r["item"], r["months"], indent=2)
                        for child in r["children"]:
                            leaf(child, 3)
                    else:
                        leaf(r, 2)
                if sub["name"]:
                    w.row(f"Total {sub['name']}", sub["months"], "subtotal", 1)
            w.row(f"Total {sec['name']}", sec["months"], "total")
        w.row(f"Total {side_name}", side["months"], "total")
    w.blank()
    w.row("Net assets", data["net"], "total")
    w.row("Change from previous month", data["change"], "muted")
    if data["orphans"]:
        w.blank()
        w.row("Entries for lines no longer in balance_sheet.json: " + ", ".join(o["item"] for o in data["orphans"]), style="muted")


def build_workbook(con, groups, categories, sheet, year):
    """The workbook for one year: a "P&L" sheet and a "Balance Sheet" sheet.

    groups: categories.json as loaded; categories: {category: group}; sheet: balance_sheet.load_sheet().
    """
    balance_sheet.ensure_table(con)
    wb = Workbook()
    _pnl_sheet(wb.active, metrics.pnl(con, groups, categories, year))
    wb.active.title = "P&L"
    _balance_sheet(wb.create_sheet("Balance Sheet"), balance_sheet.build_sheet(con, sheet, year))
    return wb


def export_xlsx(con, groups, categories, sheet, year, out):
    """Write the workbook to `out`, a file path or a file-like object (e.g. BytesIO). Returns out."""
    build_workbook(con, groups, categories, sheet, year).save(out)
    return out


def main():
    import json
    parser = argparse.ArgumentParser(description="Export the P&L and Balance Sheet to Excel")
    parser.add_argument("--year", type=int, help="default: the latest year with transactions")
    parser.add_argument("--out", type=Path, help="default: data/exports/finance-<year>.xlsx")
    args = parser.parse_args()
    groups = json.loads(Path(CATEGORIES_FILE).read_text(encoding="utf-8"))
    con = sqlite3.connect(DB_FILE)
    try:
        latest = con.execute("SELECT MAX(substr(date, 1, 4)) FROM transactions").fetchone()[0]
        year = args.year or (int(latest) if latest else date.today().year)
        out = args.out or EXPORT_DIR / f"finance-{year}.xlsx"
        out.parent.mkdir(parents=True, exist_ok=True)
        export_xlsx(con, groups, load_categories(CATEGORIES_FILE), balance_sheet.load_sheet(), year, out)
    finally:
        con.close()
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
