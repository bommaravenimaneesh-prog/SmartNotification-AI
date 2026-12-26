"""
train_model.py - Machine Learning Model Trainer Module
------------------------------------------------------
This script trains a Natural Language Processing (NLP) text classifier to categorize
SSC notification titles into specific domains:
  - Recruitment
  - Result
  - Exam Schedule
  - Answer Key
  - Admit Card
  - Syllabus
  - Other

Machine Learning Pipeline:
1. Data Ingestion & Validation: Cleans missing, null, or duplicate rows.
2. Train-Test Split: Evaluates on an unseen held-out validation set to check generalization.
3. Feature Extraction (TF-IDF): Converts words and word-pairs (n-grams) into numerical vectors.
4. Classification Model (Logistic Regression): Learns statistical weights linking word features to categories.
5. Metrics & Diagnostics: Computes precision, recall, F1-score, and confusion matrix.
6. Final Model Serialization: Fits on the full verified dataset and saves to 'ssc_classifier.joblib'.
"""

import os
import sys
import pandas as pd
import numpy as np

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from sklearn.model_selection import train_test_split
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.metrics import classification_report, confusion_matrix
import joblib

DATASET_FILE = "training_data.csv"
MODEL_OUTPUT_FILE = "ssc_classifier.joblib"


def load_and_validate_data(csv_path: str = DATASET_FILE) -> pd.DataFrame:
    """
    Loads and sanitizes the dataset:
    - Verifies file exists.
    - Handles comments/metadata headers.
    - Removes empty or null titles/categories.
    - Removes duplicate text records.
    - Checks for sufficient class representation.
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"Training dataset '{csv_path}' was not found.")

    print(f"[Dataset] Loading data from '{csv_path}'...")
    # comment='#' allows descriptive headers inside the CSV without parsing errors
    df = pd.read_csv(csv_path, comment="#")

    # 1. Check for expected columns
    if "text" not in df.columns or "category" not in df.columns:
        raise ValueError("Dataset CSV must contain 'text' and 'category' columns.")

    initial_count = len(df)

    # 2. Drop missing/null values
    df = df.dropna(subset=["text", "category"])

    # 3. Strip whitespace and remove empty strings
    df["text"] = df["text"].astype(str).str.strip()
    df["category"] = df["category"].astype(str).str.strip()
    df = df[(df["text"] != "") & (df["category"] != "")]

    # 4. Remove duplicate records
    df = df.drop_duplicates(subset=["text"])
    cleaned_count = len(df)

    print(f"[Dataset] Loaded {cleaned_count} valid records (filtered {initial_count - cleaned_count} duplicates/invalid rows).")

    # 5. Check class distribution
    class_counts = df["category"].value_counts()
    print("\n[Dataset] Class Distribution:")
    for category, count in class_counts.items():
        print(f"  • {category:<16}: {count} sample(s)")

    # Alert if any class has fewer than 2 examples (cannot be split for evaluation)
    sparse_classes = class_counts[class_counts < 2].index.tolist()
    if sparse_classes:
        print(f"\n[Warning] The following categories have fewer than 2 examples: {sparse_classes}")
        print("          Stratified train/test evaluation requires at least 2 samples per class.")

    return df


def build_pipeline() -> Pipeline:
    """
    Constructs an end-to-end NLP pipeline:
    - TfidfVectorizer: Converts titles to word n-grams (unigrams + bigrams),
      filtering English stopwords, converting to lowercase.
    - LogisticRegression: Linear probabilistic classifier well-suited for high-dimensional text.
    """
    return Pipeline([
        (
            "tfidf",
            TfidfVectorizer(
                ngram_range=(1, 2),        # Learns both single words ("admit", "card") and pairs ("admit card")
                stop_words="english",      # Removes common words like "the", "and", "of"
                lowercase=True,            # Case-insensitive
                min_df=1,                  # Keep words appearing at least once in training
                sublinear_tf=True          # Uses 1 + log(tf) scaling to dampen impact of frequent words
            )
        ),
        (
            "clf",
            LogisticRegression(
                C=1.0,                     # Regularization strength
                max_iter=1000,             # Sufficient iterations for convergence
                random_state=42            # Deterministic reproducibility
            )
        )
    ])


def train_and_evaluate(csv_path: str = DATASET_FILE, output_model: str = MODEL_OUTPUT_FILE) -> Pipeline:
    """
    Full training and evaluation workflow:
    1. Validates data.
    2. Performs train/test split.
    3. Evaluates held-out test data (Precision, Recall, F1, Confusion Matrix).
    4. Trains final model on full dataset.
    5. Saves pipeline to output_model.
    """
    print("=" * 70)
    print("🤖 SSC Notice AI Classifier - Model Training Routine")
    print("=" * 70)

    df = load_and_validate_data(csv_path)
    X = df["text"]
    y = df["category"]

    # Check if stratified split is possible (every class has >= 2 samples)
    min_class_count = df["category"].value_counts().min()
    can_stratify = min_class_count >= 2

    if len(df) >= 10 and can_stratify:
        print("\n" + "-" * 70)
        print("📊 Step 1: Held-out Test Set Evaluation (Preventing Data Leakage)")
        print("-" * 70)
        X_train, X_test, y_train, y_test = train_test_split(
            X, y,
            test_size=0.25,
            random_state=42,
            stratify=y
        )
        print(f"Training subset: {len(X_train)} samples | Test evaluation subset: {len(X_test)} samples")

        # Fit on training split ONLY
        eval_pipeline = build_pipeline()
        eval_pipeline.fit(X_train, y_train)

        # Predict on held-out test split
        y_pred = eval_pipeline.predict(X_test)

        print("\n📈 Classification Performance Report on Held-Out Test Data:")
        print(classification_report(y_test, y_pred, zero_division=0))

        labels = sorted(list(set(y_test) | set(y_pred)))
        cm = confusion_matrix(y_test, y_pred, labels=labels)
        print("Confusion Matrix:")
        print(f"{'':<16} " + " ".join(f"[{lbl[:4]}]" for lbl in labels))
        for idx, row in enumerate(cm):
            row_str = " ".join(f"{val:>6}" for val in row)
            print(f"{labels[idx]:<16} {row_str}")
    else:
        print("\n[Notice] Dataset is small for a statistically robust train/test split.")
        print("         Training directly on full available dataset.")

    # -------------------------------------------------------------
    # Step 2: Fit Final Model on All Available Data
    # -------------------------------------------------------------
    print("\n" + "-" * 70)
    print("💾 Step 2: Final Model Training & Serialization")
    print("-" * 70)

    final_pipeline = build_pipeline()
    final_pipeline.fit(X, y)

    # Save to disk (create parent directory if saving to e.g. /var/data/...)
    output_dir = os.path.dirname(os.path.abspath(output_model))
    if output_dir and not os.path.exists(output_dir):
        os.makedirs(output_dir, exist_ok=True)
    joblib.dump(final_pipeline, output_model)
    print(f"[Success] Trained pipeline saved to: '{output_model}'")
    print(f"Supported Categories ({len(final_pipeline.classes_)}): {list(final_pipeline.classes_)}")
    print("=" * 70)

    return final_pipeline


if __name__ == "__main__":
    train_and_evaluate()
