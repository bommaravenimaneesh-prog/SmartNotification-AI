"""
test_classifier.py - Pytest Suite for Notice Classification
------------------------------------------------------------
Verifies the NoticeClassifier wrapper, ML pipeline training/loading,
probability outputs, edge cases, and deterministic rule-based fallback.

Isolation:
- Trains a temporary test model in pytest's temp directory so tests do not
  depend on any git-ignored '.joblib' file on disk.
- Makes zero network or Telegram calls.
"""

import joblib
import pytest

from classifier import NoticeClassifier, predict_notice_category, rule_based_classify
from train_model import build_pipeline, load_and_validate_data

EXPECTED_CATEGORIES = {
    "Admit Card",
    "Answer Key",
    "Exam Schedule",
    "Other",
    "Recruitment",
    "Result",
    "Syllabus",
}


@pytest.fixture(scope="module")
def trained_model_path(tmp_path_factory) -> str:
    """Trains a temporary TF-IDF + Logistic Regression model from training_data.csv."""
    df = load_and_validate_data("training_data.csv")
    pipeline = build_pipeline()
    pipeline.fit(df["text"], df["category"])

    model_file = tmp_path_factory.mktemp("classifier_model") / "test_classifier.joblib"
    joblib.dump(pipeline, model_file)
    return str(model_file)


@pytest.fixture(scope="module")
def loaded_classifier(trained_model_path) -> NoticeClassifier:
    """Returns a NoticeClassifier loaded with the temporary test model."""
    clf = NoticeClassifier(model_path=trained_model_path)
    loaded = clf.load_model()
    assert loaded is True
    return clf


def test_load_valid_model_succeeds(loaded_classifier):
    assert loaded_classifier.is_fallback is False
    assert set(loaded_classifier.categories) == EXPECTED_CATEGORIES


@pytest.mark.parametrize(
    "title,expected_category",
    [
        ("Combined Graduate Level Examination 2026 - Declaration of Tier-I Written Exam Results", "Result"),
        ("Uploading of Tentative Answer Keys and Response Sheets for Junior Engineer Examination 2026", "Answer Key"),
        ("Important Notice: Schedule of Computer Based Examination for Sub-Inspector in Delhi Police", "Exam Schedule"),
        ("Download Admission Certificate / E-Admit Card for Multi Tasking Staff Exam 2026", "Admit Card"),
        ("Notice of Combined Higher Secondary (10+2) Level Examination 2026 - Apply Online", "Recruitment"),
        ("Scheme of Examination and Detailed Indicative Syllabus for Stenographer Grade C and D", "Syllabus"),
        ("Corrigendum regarding change of examination center in Northern Region", "Other"),
    ],
)
def test_predict_expected_categories(loaded_classifier, title, expected_category):
    predicted = loaded_classifier.predict(title)
    assert predicted == expected_category


def test_predict_with_confidence_returns_valid_distribution(loaded_classifier):
    title = "Uploading of Tentative Answer Keys and Response Sheets for Junior Engineer Examination 2026"
    category, confidence, prob_dict = loaded_classifier.predict_with_confidence(title)

    assert category in EXPECTED_CATEGORIES
    assert 0.0 <= confidence <= 1.0
    assert set(prob_dict.keys()) == EXPECTED_CATEGORIES
    assert sum(prob_dict.values()) == pytest.approx(1.0, abs=1e-2)
    assert confidence == pytest.approx(max(prob_dict.values()), abs=1e-3)


@pytest.mark.parametrize("empty_input", ["", "   ", "\n\t"])
def test_empty_and_whitespace_input_returns_other(loaded_classifier, empty_input):
    assert loaded_classifier.predict(empty_input) == "Other"
    category, confidence, prob_dict = loaded_classifier.predict_with_confidence(empty_input)
    assert category == "Other"
    assert confidence == 1.0
    assert prob_dict == {"Other": 1.0}


def test_unseen_gibberish_input_returns_valid_category(loaded_classifier):
    category, confidence, prob_dict = loaded_classifier.predict_with_confidence(
        "asdkjhasd random text qwerty"
    )
    assert category in EXPECTED_CATEGORIES
    assert 0.0 <= confidence <= 1.0
    assert category in prob_dict


def test_missing_model_activates_rule_fallback(tmp_path):
    missing_path = str(tmp_path / "does_not_exist.joblib")
    clf = NoticeClassifier(model_path=missing_path)

    loaded = clf.load_model()
    assert loaded is False
    assert clf.is_fallback is True

    assert clf.predict("Status of E-Admit Card for CGL Exam") == "Admit Card"
    assert clf.predict("Final Answer Key and Response Sheet") == "Answer Key"
    assert clf.predict("Declaration of Final Result and Marks") == "Result"
    assert clf.predict("Detailed Indicative Syllabus of Examination") == "Syllabus"
    assert clf.predict("Tentative Schedule of Computer Based Examination") == "Exam Schedule"
    assert clf.predict("Notice of Examination - Apply Online") == "Recruitment"
    assert clf.predict("Change of headquarters address") == "Other"


def test_corrupted_model_activates_rule_fallback(tmp_path):
    corrupt_path = tmp_path / "corrupt.joblib"
    corrupt_path.write_bytes(b"not a valid joblib pickle payload")

    clf = NoticeClassifier(model_path=str(corrupt_path))
    loaded = clf.load_model()

    assert loaded is False
    assert clf.is_fallback is True
    assert clf.predict("Download Admit Card for MTS Exam") == "Admit Card"


def test_rule_based_classify_direct_cases():
    assert rule_based_classify("Hall Ticket Released") == "Admit Card"
    assert rule_based_classify("Unrelated announcement") == "Other"


def test_predict_notice_category_convenience_helper(trained_model_path):
    result = predict_notice_category(
        "Combined Graduate Level Exam Tier-I Final Result",
        model_path=trained_model_path,
    )
    assert result == "Result"
