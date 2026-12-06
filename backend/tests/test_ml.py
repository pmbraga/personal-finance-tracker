"""Tests for the machine-learning step of categorise.py, with a stand-in model (no training)."""
import json
import sqlite3

import numpy as np
import pytest

import categorise
from db_builder import TABLES  # noqa: E402

joblib = pytest.importorskip("joblib")

CATS = {"Food": ["Groceries", "Eating out"], "Bills": ["Phone"], "Transfers": ["Between accounts"]}


class KeywordModel:
    """Predicts from a word in the description, with a fixed confidence per word."""
    GUESSES = {"TESCO": ("Groceries", 0.9), "PIZZA": ("Eating out", 0.4), "ROCKET": ("Space travel", 0.99)}

    def predict(self, X):
        return np.array([self._guess(x)[0] for x in X])

    def predict_proba(self, X):     # only its max is used, one column is enough
        return np.array([[self._guess(x)[1]] for x in X])

    def _guess(self, x):
        return next((g for w, g in self.GUESSES.items() if w in x.upper()), ("Phone", 0.1))


class NoConfidenceModel:
    def predict(self, X):
        return np.array(["Groceries"] * len(X))


def setup(tmp_path, descriptions, rules=()):
    paths = {"db": tmp_path / "f.db", "cats": tmp_path / "categories.json",
             "rules": tmp_path / "rules.json", "bank": tmp_path / "bank.json"}
    paths["cats"].write_text(json.dumps(CATS))
    paths["rules"].write_text(json.dumps(list(rules)))
    paths["bank"].write_text("{}")
    con = sqlite3.connect(paths["db"])
    con.executescript(TABLES)
    for i, d in enumerate(descriptions):
        con.execute("INSERT INTO transactions (txn_id, date, description, amount_pence, account) "
                    "VALUES (?, '2026-01-0' || ?, ?, -1000, 'monzo')", (f"t{i}", i + 1, d))
    con.commit()
    con.close()
    return paths


def run(paths, model, **kw):
    path = paths["db"].parent / "model.joblib"
    joblib.dump({"name": "keywords", "model": model}, path)
    stats = categorise.run(paths["db"], paths["cats"], paths["rules"], paths["bank"],
                           verbose=False, ml_model=path, **kw)
    con = sqlite3.connect(paths["db"])
    rows = {t: (c, s, m) for t, c, s, m in con.execute(
        "SELECT txn_id, category, category_source, matched_rule FROM transactions")}
    con.close()
    return stats, rows


def test_model_fills_only_what_the_rules_left(tmp_path):
    paths = setup(tmp_path, ["TESCO STORES", "TESCO MOBILE"],
                  rules=[{"pattern": "Tesco Mobile", "category": "Phone"}])
    stats, rows = run(paths, KeywordModel())
    assert rows["t0"] == ("Groceries", "ml", "keywords (0.90)")
    assert rows["t1"][:2] == ("Phone", "rule")
    assert stats["by_source"]["ml"] == 1


def test_unsure_guesses_and_unknown_categories_stay_uncategorised(tmp_path):
    paths = setup(tmp_path, ["PIZZA PLACE", "ROCKET SHOP"])
    _, rows = run(paths, KeywordModel())
    assert rows["t0"][0] is None and rows["t1"][0] is None
    _, rows = run(paths, KeywordModel(), ml_min_confidence=0.3)
    assert rows["t0"][:2] == ("Eating out", "ml") and rows["t1"][0] is None


def test_model_without_confidence_labels_everything(tmp_path):
    paths = setup(tmp_path, ["ANYTHING"])
    _, rows = run(paths, NoConfidenceModel())
    assert rows["t0"] == ("Groceries", "ml", "keywords")


def test_ml_labels_are_recalculated_and_manual_ones_kept(tmp_path):
    paths = setup(tmp_path, ["TESCO STORES"])
    run(paths, KeywordModel())
    con = sqlite3.connect(paths["db"])
    categorise.set_manual(con, ["t0"], "Eating out", categorise.load_categories(paths["cats"]))
    con.close()
    _, rows = run(paths, KeywordModel())
    assert rows["t0"][:2] == ("Eating out", "manual")


def test_no_linked_model_means_no_ml_step(tmp_path):
    paths = setup(tmp_path, ["TESCO STORES"])
    stats = categorise.run(paths["db"], paths["cats"], paths["rules"], paths["bank"], verbose=False)
    assert stats["by_source"]["ml"] == 0


def test_missing_model_file_is_a_clear_error(tmp_path):
    paths = setup(tmp_path, ["TESCO STORES"])
    with pytest.raises(FileNotFoundError, match="ml_categoriser"):
        categorise.run(paths["db"], paths["cats"], paths["rules"], paths["bank"],
                       verbose=False, ml_model=tmp_path / "nope.joblib")
