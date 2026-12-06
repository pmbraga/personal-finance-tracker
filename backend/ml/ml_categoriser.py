"""
ml_categoriser.py - train, compare and save machine-learning categorisers.

A run writes one folder:

    data/ml_models/<date_time>/
        training.log            what this script printed, plus a per-category report per model
        results.json            the scores of every model
        <model>.joblib          one file per model

Read the log, pick a model, and link it in categorise.py:

    ML_MODEL = "data/ml_models/<date_time>/<model>.joblib"

categorise.py then uses it for whatever the manual labels, transfers, rules and bank map
left uncategorised.

ADDING A TECHNIQUE: add an entry to REPRESENTATIONS or CLASSIFIERS. The value is a function
returning a fresh scikit-learn-compatible step (fit/transform for a representation, fit/predict
for a classifier, predict_proba too if it can say how sure it is). A step that needs code of
its own goes in ml/features.py, so categorise.py can load it.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from time import time

import joblib
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.svm import SVC

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # backend/, so ml.features and categorise import
from categorise import DB_FILE, PROJECT_ROOT                   # noqa: E402
from ml.features import SentenceEmbedder                       # noqa: E402

MODELS_DIR = PROJECT_ROOT / "data" / "ml_models"

# Labels the models learn from. Not 'ml' (a model would learn its own mistakes) and not
# 'transfer' (those come from pairing accounts, not from the description).
TRAINING_SOURCES = ("manual", "rule", "bank_map")

#-----------------------------------------------------------------------
# Techniques: name -> function(args) returning a new, unfitted step
#-----------------------------------------------------------------------

REPRESENTATIONS = {
    'TF-IDF': lambda args: TfidfVectorizer(min_df=2, stop_words='english'),
    'LLM Embeddings': lambda args: SentenceEmbedder("all-MiniLM-L6-v2"),
}

CLASSIFIERS = {
    'Logistic Regression': lambda args: LogisticRegression(max_iter=1000, random_state=args.class_random_state),
    'Random Forest': lambda args: RandomForestClassifier(n_estimators=100, random_state=args.class_random_state),
    'SVM': lambda args: SVC(kernel='linear', probability=True, random_state=args.class_random_state),
    'Gradient Boosted Tree': lambda args: GradientBoostingClassifier(n_estimators=100, max_depth=3, random_state=args.class_random_state)
}


def slug(text):
    return "".join(c if c.isalnum() else "_" for c in text.lower()).strip("_")


def build(representation, classifier, args):
    return Pipeline([("features", REPRESENTATIONS[representation](args)),
                     ("classifier", CLASSIFIERS[classifier](args))])


def confidence(model, X):
    """How sure the model is of each prediction (0 to 1), or None if it can't say."""
    if not hasattr(model, "predict_proba"):
        return None
    return model.predict_proba(X).max(axis=1)


class Log:
    """Prints to the console and to the run's training.log; detail() goes to the log only."""

    def __init__(self, path):
        self.file = open(path, "w", encoding="utf-8")

    def __call__(self, *parts):
        text = " ".join(str(p) for p in parts)
        print(text)
        self.file.write(text + "\n")

    def detail(self, text):
        self.file.write(text + "\n")

    def close(self):
        self.file.close()

#-----------------------------------------------------------------------
# Data Preparation - Data import
#-----------------------------------------------------------------------

def load_data(db_file, log):
    import sqlite3
    con = sqlite3.connect(Path(db_file).resolve().as_uri() + "?mode=ro", uri=True)   # read-only
    marks = ", ".join("?" * len(TRAINING_SOURCES))
    df = pd.read_sql_query(f"SELECT description, category FROM transactions "
                           f"WHERE category_source IN ({marks})", con, params=TRAINING_SOURCES)
    con.close()
    df = df.dropna(subset=["category", "description"])

    # Stratified splitting needs at least 2 samples per category
    category_counts = df["category"].value_counts()
    rare_categories = list(category_counts[category_counts < 2].index)
    df = df[~df["category"].isin(rare_categories)]

    log("Initialising Data Preparation")
    log("\n" + "-"*20)
    log(f"Dataset Imported: {db_file}")
    log(f"Labels used: category_source in {list(TRAINING_SOURCES)}")
    log(f"Number of samples: {len(df)}")
    log(f"Available categories: {list(df['category'].unique())}")
    log(f"Dropped categories (fewer than 2 samples): {rare_categories}")
    log(f"\nCategory distribution:")
    log(df["category"].value_counts().to_string())
    return df

#-----------------------------------------------------------------------
# Training, evaluation and saving
#-----------------------------------------------------------------------

def main(args):

    # Prep - create output directory, load data and prepare log file
    run_dir = args.out / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    run_dir.mkdir(parents=True)
    log = Log(run_dir / "training.log")
    log(f"Run: {run_dir}")
    log(f"Arguments: {vars(args)}\n")

    df = load_data(args.db, log)

    # Data preprocessing - prepare vectors and perform train/test split
    X, y = df["description"].tolist(), df["category"].tolist()

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=args.test_size, random_state=args.dtset_random_state, stratify=y)
    
    log(f"\nTrain: {len(X_train)} | Test: {len(X_test)}")
    log(f"Acc@conf and Cover@conf: accuracy on, and share of, test predictions with confidence >= {args.min_confidence}")

    # Run - train each classifier-representation pair and validate the outputs based on the accuracy metrics
    results = []
    for representation in REPRESENTATIONS:
        log(f"\nTesting {representation}:")
        log("-"*20)
        for classifier in CLASSIFIERS:
            name = f"{slug(representation)}__{slug(classifier)}"
            model = build(representation, classifier, args)

            start = time()
            model.fit(X_train, y_train)
            train_time = time() - start
            start = time()
            y_pred = model.predict(X_test)
            predict_time = time() - start

            scores = {"accuracy": accuracy_score(y_test, y_pred),
                      "f1_weighted": f1_score(y_test, y_pred, average="weighted"),
                      "accuracy_at_confidence": None, "coverage_at_confidence": None}
            conf = confidence(model, X_test)
            if conf is not None:
                sure = conf >= args.min_confidence
                scores["coverage_at_confidence"] = float(sure.mean())
                if sure.any():
                    scores["accuracy_at_confidence"] = accuracy_score(
                        [t for t, s in zip(y_test, sure) if s], y_pred[sure])

            at = (f"Acc@conf: {scores['accuracy_at_confidence']:.3f} | Cover@conf: {scores['coverage_at_confidence']:.3f}"
                  if scores["accuracy_at_confidence"] is not None else "Acc@conf: n/a")
            log(f"   {classifier:20s} | Acc: {scores['accuracy']:.3f} | F1: {scores['f1_weighted']:.3f} | "
                f"{at} | Train: {train_time:.2f}s")
            log.detail(f"\n   {name}: per-category report on the test split\n"
                       + classification_report(y_test, y_pred, zero_division=0))

            # what gets saved is refitted on all the labelled data, the scores are from the split
            if not args.no_refit:
                model = build(representation, classifier, args)
                model.fit(X, y)
            path = run_dir / f"{name}.joblib"
            info = {"name": name, "representation": representation, "classifier": classifier,
                    **scores, "train_time": train_time, "predict_time": predict_time,
                    "trained_on": len(X) if not args.no_refit else len(X_train),
                    "path": str(path.relative_to(PROJECT_ROOT) if path.is_relative_to(PROJECT_ROOT) else path)}
            joblib.dump({**info, "model": model, "created": datetime.now().isoformat(timespec="seconds"),
                         "sklearn_version": sklearn.__version__}, path)
            results.append(info)

    results.sort(key=lambda r: r["f1_weighted"], reverse=True)
    (run_dir / "results.json").write_text(json.dumps(results, indent=2))

    log("\nRanked by F1:")
    log("-"*20)
    for r in results:
        log(f"   {r['f1_weighted']:.3f}  {r['path']}")
    log(f"\nSaved models were {'refitted on all ' + str(len(X)) if not args.no_refit else 'trained on the ' + str(len(X_train)) + ' training'} samples.")
    log("To use one, set in backend/categorise.py:")
    log(f'    ML_MODEL = "{results[0]["path"]}"')
    log(f"    ML_MIN_CONFIDENCE = {args.min_confidence}")
    log.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ML Classifier Training")
    parser.add_argument("--test_size", required=True, type=float, help="Percentage (in decimal) split between train/test sample number")
    parser.add_argument("--dtset_random_state", required=False, type=int, default=42, help="Dataset train/test split random seed")
    parser.add_argument("--class_random_state", required=False, type=int, default=42, help="Classifier random state seed")
    parser.add_argument("--min_confidence", required=False, type=float, default=0.6, help="Confidence threshold to report Acc@conf and Cover@conf for")
    parser.add_argument("--no_refit", action="store_true", help="Save the models trained on the training split instead of refitting on all data")
    parser.add_argument("--db", required=False, type=Path, default=DB_FILE, help="Database to train from")
    parser.add_argument("--out", required=False, type=Path, default=MODELS_DIR, help="Folder to save the run in")
    main(parser.parse_args())
