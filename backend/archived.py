"""
archived.py - rows hidden from the P&L and Balance Sheet screens.

Archiving only hides a row on screen: its values stay in the database and still count in
every total. The list lives in config/archived.json, written by the app's Archive buttons
and safe to edit by hand:

    {"pnl": ["Old gym"], "balance_sheet": ["Closed current account"]}

    pnl             category names from categories.json
    balance_sheet   item names from balance_sheet.json (archiving a parent hides its children)

A missing file means nothing is archived. Names no longer in the layout are ignored.
"""
import json
from pathlib import Path

from categorise import CONFIG_DIR

ARCHIVED_FILE = CONFIG_DIR / "archived.json"
TABS = ("pnl", "balance_sheet")


def load(path=ARCHIVED_FILE):
    """Read archived.json -> {"pnl": [...], "balance_sheet": [...]}."""
    path = Path(path)
    if not path.exists():
        return {tab: [] for tab in TABS}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    problems = []
    if not isinstance(raw, dict):
        problems.append('must be an object like {"pnl": [...], "balance_sheet": [...]}')
        raw = {}
    for key in sorted(set(raw) - set(TABS)):
        problems.append(f"unknown key '{key}' (allowed: {list(TABS)})")
    for tab in TABS:
        names = raw.get(tab, [])
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            problems.append(f"'{tab}' must be a list of names")
    if problems:
        raise ValueError(f"Problems in {path.name}:\n  - " + "\n  - ".join(problems))
    return {tab: list(raw.get(tab, [])) for tab in TABS}


def set_archived(path, tab, name, archived):
    """Archive or unarchive one row and save the file. Returns the new list for that tab."""
    lists = load(path)
    names = [n for n in lists[tab] if n != name]
    if archived:
        names.append(name)
    lists[tab] = sorted(names, key=str.lower)
    Path(path).write_text(json.dumps(lists, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
    return lists[tab]
