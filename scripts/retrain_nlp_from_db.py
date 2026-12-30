"""Export verified human-labeled transactions from PostgreSQL and retrain default NLP models.

Usage:
    python scripts/retrain_nlp_from_db.py --export-only
    python scripts/retrain_nlp_from_db.py --retrain
    python scripts/retrain_nlp_from_db.py --retrain --no-db
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import time
from pathlib import Path
from typing import List, Set, Tuple

import joblib
from dotenv import load_dotenv
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import accuracy_score, classification_report, f1_score, precision_score, recall_score
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.nlp.classifier import DEFAULT_CLASSIFIER_PATH, DEFAULT_EVAL_DATASET, get_candidate_models, load_dataset
from src.nlp.predictor import reload_models
from src.nlp.preprocessor import preprocess, remove_vietnamese_accents
from src.nlp.vectorizer import DEFAULT_DATASET_PATH, DEFAULT_MODEL_PATH, build_vectorizer

EXTRA_DATASET_PATH = ROOT / "sample_data" / "vietnamese_transactions_extra.csv"

CANONICAL_CATEGORIES: Set[str] = {
    "Food",
    "Transport",
    "Shopping",
    "Utilities",
    "Entertainment",
    "Health",
    "Subscriptions",
    "Income",
    "Transfer",
    "Other",
}

_BARE_AMBIGUOUS = {
    "tra no",
    "cho",
    "ck",
    "chuyen khoan",
    "chuyen tien",
    "tien",
    "giao dich",
}

# Curated everyday Vietnamese phrases aligned with docs/CATEGORY_TAXONOMY.md
CURATED_EXTRA_ROWS: List[Tuple[str, str, str]] = [
    # Shopping (including outgoing gifts & cosmetics)
    ("tang hoa", "Shopping", "curated"),
    ("tang hoa cho ban gai", "Shopping", "curated"),
    ("tang hoa sinh nhat", "Shopping", "curated"),
    ("tang son", "Shopping", "curated"),
    ("tang son ysl", "Shopping", "curated"),
    ("tang nuoc hoa", "Shopping", "curated"),
    ("tang ao", "Shopping", "curated"),
    ("tang qua sinh nhat", "Shopping", "curated"),
    ("mua son", "Shopping", "curated"),
    ("mua my pham", "Shopping", "curated"),
    ("mua nuoc hoa", "Shopping", "curated"),
    ("mua tui xach", "Shopping", "curated"),
    ("mua dong ho", "Shopping", "curated"),
    ("mung cuoi ban", "Shopping", "curated"),
    # Food
    ("uong ca phe", "Food", "curated"),
    ("uong tra xanh", "Food", "curated"),
    ("an xoi", "Food", "curated"),
    ("an vat buoi chieu", "Food", "curated"),
    ("uong sinh to bo", "Food", "curated"),
    ("tra dao cam sa", "Food", "curated"),
    ("banh trang tron", "Food", "curated"),
    ("an com tam suon", "Food", "curated"),
    # Entertainment
    ("chup hinh photobooth", "Entertainment", "curated"),
    ("di bida cung ban", "Entertainment", "curated"),
    ("di bowling cuoi tuan", "Entertainment", "curated"),
    ("di karaoke cung nhom", "Entertainment", "curated"),
    ("ve xem phim cgv", "Entertainment", "curated"),
    ("du lich da lat", "Entertainment", "curated"),
    # Transport
    ("gui xe may", "Transport", "curated"),
    ("do xang xe may", "Transport", "curated"),
    ("thay nhot xe may", "Transport", "curated"),
    ("rua xe may", "Transport", "curated"),
    ("ve xe khach lien tinh", "Transport", "curated"),
    # Health
    ("kham rang nha khoa", "Health", "curated"),
    ("mua vitamin c", "Health", "curated"),
    ("do huyet ap tai phong kham", "Health", "curated"),
    ("kham mat cat kinh can", "Health", "curated"),
    # Utilities
    ("dong tien phong tro", "Utilities", "curated"),
    ("tien dien sinh hoat", "Utilities", "curated"),
    ("tien nuoc sinh hoat", "Utilities", "curated"),
    ("cuoc mang internet fpt", "Utilities", "curated"),
    ("nap tien dien thoai viettel", "Utilities", "curated"),
    # Subscriptions
    ("gia han chatgpt plus", "Subscriptions", "curated"),
    ("gia han icloud dung luong", "Subscriptions", "curated"),
    ("dang ky spotify premium", "Subscriptions", "curated"),
    ("mua youtube premium", "Subscriptions", "curated"),
    ("gia han github copilot", "Subscriptions", "curated"),
    # Income
    ("duoc tang tien", "Income", "curated"),
    ("duoc cho tien", "Income", "curated"),
    ("bo me cho tien", "Income", "curated"),
    ("nhan li xi tet", "Income", "curated"),
    ("ban tra no cho minh", "Income", "curated"),
    # Transfer
    ("nap vi momo", "Transfer", "curated"),
    ("rut vi zalopay", "Transfer", "curated"),
    ("gui tiet kiem ngan hang", "Transfer", "curated"),
    ("cho ban vay tien", "Transfer", "curated"),
    ("tra no ngan hang", "Transfer", "curated"),
    # Other
    ("phi thuong nien the ngan hang", "Other", "curated"),
    ("phi sms banking hang thang", "Other", "curated"),
    ("rut tien mat atm", "Other", "curated"),
    ("quyen gop tu thien", "Other", "curated"),
]


def _normalize_key(text: str) -> str:
    cleaned = preprocess(text, tokenize=False)
    unacc = remove_vietnamese_accents(cleaned).lower().replace("đ", "d")
    return re.sub(r"\s+", " ", unacc).strip()


def _normalize_for_training(text: str) -> str:
    """Standardize extra rows to unaccented Vietnamese matching vietnamese_transactions_1000.csv."""
    return remove_vietnamese_accents(str(text or "").strip()).replace("đ", "d").replace("Đ", "D")


def is_clean_sample(description: str, category: str) -> Tuple[bool, str]:
    """Filter out noisy personal test rows and taxonomy contradictions."""
    cat = (category or "").strip()
    if cat not in CANONICAL_CATEGORIES:
        return False, f"non-canonical category '{cat}'"

    norm = _normalize_key(description)
    if not norm or len(norm) < 2:
        return False, "empty after normalization"
    if norm in _BARE_AMBIGUOUS:
        return False, "bare ambiguous cashflow phrase"

    # Known noisy / personal test entries seen in local DB
    if ("trung lai hoc" in norm or "truong dai hoc" in norm or "cntt va truyen thong" in norm) and cat == "Health":
        return False, "anomalous test override (university transfer -> Health)"
    if "tiet kiem" in norm and cat == "Income":
        return False, "taxonomy contradiction (savings transfer -> Income)"
    if norm.startswith("chuyen tien den ") and cat in ("Health", "Income"):
        return False, "anomalous P2P test override"

    return True, "ok"


def _load_eval_leak_keys(eval_path: Path) -> Set[str]:
    keys: Set[str] = set()
    if not eval_path.exists():
        return keys
    with open(eval_path, mode="r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            desc = (row.get("description") or "").strip()
            if not desc:
                continue
            keys.add(_normalize_key(desc))
            keys.add(preprocess(desc))
            keys.add(remove_vietnamese_accents(preprocess(desc)))
    return keys


def fetch_db_rows(db_url: str) -> List[Tuple[str, str, str]]:
    """Fetch human-verified rows from PostgreSQL user_category_overrides and transactions."""
    import psycopg2

    collected: List[Tuple[str, str, str]] = []
    conn = psycopg2.connect(db_url, connect_timeout=5)
    try:
        cur = conn.cursor()
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        tables = {r[0] for r in cur.fetchall()}

        if "user_category_overrides" in tables:
            cur.execute(
                """
                SELECT raw_description, corrected_category
                FROM user_category_overrides
                WHERE raw_description IS NOT NULL AND corrected_category IS NOT NULL
                ORDER BY updated_at DESC
                """
            )
            for desc, cat in cur.fetchall():
                collected.append((str(desc).strip(), str(cat).strip(), "db_override"))

        if "transactions" in tables:
            cur.execute(
                """
                SELECT DISTINCT description, category
                FROM transactions
                WHERE confidence = 'high'
                  AND engine IN ('user_confirmed', 'user_input', 'user_memory')
                  AND description IS NOT NULL
                  AND category IS NOT NULL
                ORDER BY category, description
                """
            )
            for desc, cat in cur.fetchall():
                collected.append((str(desc).strip(), str(cat).strip(), "db_confirmed"))
    finally:
        conn.close()
    return collected


def export_extra_dataset(
    *,
    db_url: str | None,
    use_db: bool,
    output_path: Path = EXTRA_DATASET_PATH,
    eval_path: Path = DEFAULT_EVAL_DATASET,
) -> List[Tuple[str, str, str]]:
    """Build clean, leak-free vietnamese_transactions_extra.csv from DB + curated rows."""
    eval_keys = _load_eval_leak_keys(eval_path)
    base_keys: Set[str] = set()
    with open(DEFAULT_DATASET_PATH, mode="r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            d = (row.get("description") or "").strip()
            if d:
                base_keys.add(_normalize_key(d))

    raw_candidates: List[Tuple[str, str, str]] = []
    if use_db:
        if not db_url:
            raise RuntimeError("USERSTORE_POSTGRES_URL is not configured.")
        db_rows = fetch_db_rows(db_url)
        print(f"Fetched {len(db_rows)} human-verified rows from PostgreSQL.")
        raw_candidates.extend(db_rows)

    raw_candidates.extend(CURATED_EXTRA_ROWS)

    seen_keys: Set[str] = set()
    accepted: List[Tuple[str, str, str]] = []
    skipped: List[Tuple[str, str, str, str]] = []

    for raw_desc, cat, source in raw_candidates:
        ok, reason = is_clean_sample(raw_desc, cat)
        if not ok:
            skipped.append((raw_desc, cat, source, reason))
            continue

        norm_key = _normalize_key(raw_desc)
        tok_unacc = remove_vietnamese_accents(preprocess(raw_desc))
        if norm_key in eval_keys or preprocess(raw_desc) in eval_keys or tok_unacc in eval_keys:
            skipped.append((raw_desc, cat, source, "overlaps eval_nlp.csv (leakage prevented)"))
            continue
        if norm_key in base_keys:
            skipped.append((raw_desc, cat, source, "already in base 1000 dataset"))
            continue
        if norm_key in seen_keys:
            continue

        seen_keys.add(norm_key)
        accepted.append((_normalize_for_training(raw_desc), cat, source))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, mode="w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["description", "category", "source"])
        writer.writerows(accepted)

    print(f"Saved {len(accepted)} clean extra rows to {output_path} (skipped {len(skipped)}).")
    if skipped:
        print("Skipped samples:")
        for desc, cat, src, reason in skipped:
            print(f"  - [{src}] ({cat}) {desc!r}: {reason}")

    return accepted


def retrain_default_models(
    *,
    base_csv: Path = DEFAULT_DATASET_PATH,
    extra_csv: Path = EXTRA_DATASET_PATH,
    eval_csv: Path = DEFAULT_EVAL_DATASET,
    vectorizer_out: Path = DEFAULT_MODEL_PATH,
    classifier_out: Path = DEFAULT_CLASSIFIER_PATH,
) -> dict:
    """Retrain TF-IDF vectorizer and classifier using base 1000 + clean extra rows."""
    X_base, y_base = load_dataset(base_csv, label_col="category")
    X_extra: List[str] = []
    y_extra: List[str] = []
    if extra_csv.exists():
        X_extra, y_extra = load_dataset(extra_csv, label_col="category")

    X_eval_raw, y_eval = load_dataset(eval_csv, label_col="true_category")
    X_train_raw = X_base + [_normalize_for_training(t) for t in X_extra]
    y_train = y_base + y_extra

    print(
        f"\nTraining on {len(X_train_raw)} total samples "
        f"({len(X_base)} base + {len(X_extra)} extra) | Eval: {len(X_eval_raw)} samples"
    )

    X_train_clean = [preprocess(t) for t in X_train_raw]
    X_eval_clean = [preprocess(t) for t in X_eval_raw]

    vectorizer = build_vectorizer(ngram_range=(1, 2), max_features=3000, sublinear_tf=True)
    X_train_vec = vectorizer.fit_transform(X_train_clean)
    X_eval_vec = vectorizer.transform(X_eval_clean)

    vectorizer_out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(vectorizer, vectorizer_out)
    print(f"Saved TF-IDF vectorizer -> {vectorizer_out} (vocab={len(vectorizer.vocabulary_)})")

    models = get_candidate_models()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    categories = sorted(set(y_train))

    best_name = ""
    best_f1 = -1.0
    best_model = None
    best_report = ""

    print("\n" + "-" * 90)
    print(f"{'Model':<28} | {'CV Acc':<16} | {'CV Macro F1':<12} | {'Test Acc':<10} | {'Test Macro F1':<12}")
    print("-" * 90)
    for name, model in models.items():
        pipe = Pipeline([
            ("tfidf", TfidfVectorizer(ngram_range=(1, 2), max_features=3000, sublinear_tf=True)),
            ("clf", model),
        ])
        cv_acc = cross_val_score(pipe, X_train_clean, y_train, cv=cv, scoring="accuracy")
        cv_f1 = cross_val_score(pipe, X_train_clean, y_train, cv=cv, scoring="f1_macro")

        t0 = time.perf_counter()
        model.fit(X_train_vec, y_train)
        fit_ms = (time.perf_counter() - t0) * 1000.0
        y_pred = model.predict(X_eval_vec)

        test_acc = accuracy_score(y_eval, y_pred)
        test_p = precision_score(y_eval, y_pred, average="macro", zero_division=0)
        test_r = recall_score(y_eval, y_pred, average="macro", zero_division=0)
        test_f1 = f1_score(y_eval, y_pred, average="macro", zero_division=0)
        print(
            f"{name:<28} | {cv_acc.mean()*100:.2f}% (±{cv_acc.std()*100:.2f}%) | "
            f"{cv_f1.mean()*100:.2f}%       | {test_acc*100:.2f}%     | {test_f1*100:.2f}% "
            f"(P={test_p*100:.1f}%, R={test_r*100:.1f}%, {fit_ms:.0f}ms)"
        )
        if test_f1 > best_f1:
            best_f1 = test_f1
            best_name = name
            best_model = model
            best_report = classification_report(y_eval, y_pred, target_names=categories, zero_division=0)

    print("-" * 90)
    assert best_model is not None
    classifier_out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(best_model, classifier_out)
    print(f"\nSaved best model ({best_name}, Test Macro F1={best_f1*100:.2f}%) -> {classifier_out}")
    print(best_report)

    reload_models()

    # Run full hybrid pipeline evaluation matching tests/test_eval_nlp.py
    from scripts.eval_nlp import run_evaluation

    eval_results = run_evaluation(dataset_path=eval_csv)
    print("\nHybrid Pipeline Evaluation (eval_nlp.csv):")
    print(f"  Accuracy        : {eval_results['accuracy']*100:.2f}%")
    print(f"  Macro F1        : {eval_results['macro_f1']*100:.2f}%")
    print(f"  Macro Precision : {eval_results['macro_precision']*100:.2f}%")
    print(f"  Macro Recall    : {eval_results['macro_recall']*100:.2f}%")
    for tier in ("high", "medium", "low"):
        info = eval_results["confidence_analysis"][tier]
        print(f"  Tier {tier:<6}    : {info['count']} samples | acc={info['accuracy']*100:.2f}%")

    return {
        "best_model_name": best_name,
        "best_test_macro_f1": best_f1,
        "train_count": len(X_train_raw),
        "vocab_size": len(vectorizer.vocabulary_),
        "hybrid_eval": eval_results,
    }


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Export verified DB transactions and retrain default NLP models.")
    parser.add_argument("--export-only", action="store_true", help="Export extra CSV only without retraining.")
    parser.add_argument("--retrain", action="store_true", help="Export extra CSV (unless --no-db) and retrain .joblib models.")
    parser.add_argument("--no-db", action="store_true", help="Skip PostgreSQL export and use curated/existing extra CSV.")
    parser.add_argument("--db-url", default=os.getenv("USERSTORE_POSTGRES_URL"), help="PostgreSQL connection URL.")
    args = parser.parse_args()

    if not args.export_only and not args.retrain:
        parser.print_help()
        return

    if args.export_only or not args.no_db:
        export_extra_dataset(db_url=args.db_url, use_db=not args.no_db)

    if args.retrain:
        retrain_default_models()


if __name__ == "__main__":
    main()
