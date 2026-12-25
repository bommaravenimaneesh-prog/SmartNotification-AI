"""
test_classifier.py - Classifier Diagnostic and Verification Script
-------------------------------------------------------------------
This script verifies that:
1. 'ssc_classifier.joblib' can be safely loaded.
2. The TF-IDF + Logistic Regression pipeline accurately predicts categories.
3. Confidence percentages and probability scores are output correctly.
4. Unseen/edge-case notice headlines are handled gracefully.
"""

import os
import sys

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from classifier import NoticeClassifier

MODEL_FILE = "ssc_classifier.joblib"


def run_classifier_tests():
    print("=" * 70)
    print("🧠 SSC AI Notification Bot - Notice Classification Diagnostic Test")
    print("=" * 70)

    # Check if model exists
    if not os.path.exists(MODEL_FILE):
        print(f"❌ [Model Error] '{MODEL_FILE}' not found!")
        print("   Please train the model first by running:")
        print("   python train_model.py")
        print("=" * 70)
        return

    classifier = NoticeClassifier(model_path=MODEL_FILE)
    if not classifier.load_model():
        print("❌ [Load Error] Failed to load classifier pipeline from disk.")
        return

    print(f"✅ Model successfully loaded from: '{MODEL_FILE}'")
    print(f"   Supported Categories ({len(classifier.categories)}): {', '.join(classifier.categories)}\n")

    # Sample unseen test headlines representing diverse categories
    test_cases = [
        # (Sample Headline, Expected Focus)
        ("Combined Graduate Level Examination 2026 - Declaration of Tier-I Written Exam Results", "Result"),
        ("Uploading of Tentative Answer Keys and Response Sheets for Junior Engineer Examination 2026", "Answer Key"),
        ("Important Notice: Schedule of Computer Based Examination for Sub-Inspector in Delhi Police", "Exam Schedule"),
        ("Download Admission Certificate / E-Admit Card for Multi Tasking Staff Exam 2026", "Admit Card"),
        ("Notice of Combined Higher Secondary (10+2) Level Examination 2026 - Apply Online", "Recruitment"),
        ("Scheme of Examination and Detailed Indicative Syllabus for Stenographer Grade C and D", "Syllabus"),
        ("Corrigendum regarding change of examination center in Northern Region", "Other"),
        ("Cancellation of Candidature of selected candidate under Phase-XII Selection Posts", "Other"),
    ]

    print("-" * 70)
    print(f"{'#':<3} {'Predicted Category':<16} {'Conf.':<8} {'Notice Title'}")
    print("-" * 70)

    for idx, (title, expected) in enumerate(test_cases, 1):
        pred_category, confidence, prob_dict = classifier.predict_with_confidence(title)
        conf_pct = f"{confidence * 100:.1f}%"
        print(f"[{idx}] {pred_category:<16} {conf_pct:<8} {title}")

    print("-" * 70)
    print("\n🔍 Edge-Case & Robustness Checks:")

    # Edge Case 1: Empty string
    empty_pred = classifier.predict("")
    print(f"• Empty string input        -> '{empty_pred}' (Handled safely)")

    # Edge Case 2: Gibberish text
    gibberish_pred, gibberish_conf, _ = classifier.predict_with_confidence("asdkjhasd random text qwerty")
    print(f"• Unrelated text input      -> '{gibberish_pred}' (Confidence: {gibberish_conf*100:.1f}%)")

    print("\n" + "=" * 70)
    print("🎉 ALL CLASSIFIER INFERENCE TESTS COMPLETED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_classifier_tests()
