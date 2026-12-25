"""
classifier.py - Machine Learning Classification Inference Module
-----------------------------------------------------------------
This module loads the trained scikit-learn pipeline ('ssc_classifier.joblib')
and predicts the category for any given SSC notification headline.

Reliability Features:
- Safe Loading: Handles missing, unreadable, or outdated model files without crashing.
- Fallback Rule Classifier: If the ML model is absent or corrupted, uses a rule-based
  heuristic based on official SSC terminology so the bot never halts.
- Probabilistic Output: Outputs confidence percentages alongside predicted tags.
- Strict Scope: Only predicts category tags; never invents dates or official facts.
"""

import os
import sys
from typing import Optional, Dict, Tuple, Any, List

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config

DEFAULT_MODEL_PATH = config.MODEL_PATH


def rule_based_classify(title: str) -> str:
    """
    Deterministic keyword classifier used as a fallback if the ML model is absent.
    Covers the 7 standard SSC categories.
    """
    t = (title or "").lower()
    if any(k in t for k in ["admit card", "hall ticket", "admission certificate", "call letter", "e-admit"]):
        return "Admit Card"
    if any(k in t for k in ["answer key", "response sheet", "challenge system", "tentative key"]):
        return "Answer Key"
    if any(k in t for k in ["result", "marks", "cutoff", "cut-off", "shortlist", "qualified", "selected candidates"]):
        return "Result"
    if any(k in t for k in ["syllabus", "scheme of examination", "curriculum", "indicative syllabus"]):
        return "Syllabus"
    if any(k in t for k in ["schedule", "calendar", "date of examination", "cbe date", "rescheduling"]):
        return "Exam Schedule"
    if any(k in t for k in ["notice of examination", "recruitment", "apply online", "application", "vacancy"]):
        return "Recruitment"
    return "Other"


class NoticeClassifier:
    """
    Production-safe wrapper around the trained TF-IDF + Logistic Regression pipeline
    with seamless heuristic fallback.
    """

    def __init__(self, model_path: str = DEFAULT_MODEL_PATH):
        self.model_path = model_path
        self.pipeline = None
        self._is_loaded = False
        self._fallback_active = False

    def load_model(self) -> bool:
        """
        Safely loads the trained joblib model pipeline from disk.
        Returns True if successful, False if using heuristic fallback.
        """
        target_path = self.model_path

        # If designated path doesn't exist and matches default/standard names, search candidates
        if not os.path.exists(target_path):
            if target_path in (DEFAULT_MODEL_PATH, "ssc_classifier.joblib", "notice_classifier.joblib", ""):
                candidates = ["ssc_classifier.joblib", "notice_classifier.joblib"]
                for cand in candidates:
                    if os.path.exists(cand):
                        target_path = cand
                        break

        if not os.path.exists(target_path):
            self._fallback_active = True
            return False

        try:
            import joblib
            self.pipeline = joblib.load(target_path)
            self.model_path = target_path
            self._is_loaded = True
            self._fallback_active = False
            return True
        except Exception as e:
            print(f"[Classifier Warning] Could not load model from '{target_path}': {e}. Using rule fallback.")
            self.pipeline = None
            self._is_loaded = False
            self._fallback_active = True
            return False

    def predict(self, title: str) -> str:
        """
        Predicts the category of a notice title.
        Returns one of: 'Recruitment', 'Result', 'Exam Schedule', 'Answer Key',
                        'Admit Card', 'Syllabus', or 'Other'.
        """
        if not title or not title.strip():
            return "Other"

        clean_title = title.strip()

        # Try ML model if loaded
        if self._is_loaded and self.pipeline is not None:
            try:
                prediction = self.pipeline.predict([clean_title])
                return str(prediction[0])
            except Exception as e:
                print(f"[Classifier Warning] ML prediction failed: {e}. Falling back to rules.")

        # Fallback to rule classifier
        return rule_based_classify(clean_title)

    def predict_with_confidence(self, title: str) -> Tuple[str, float, Dict[str, float]]:
        """
        Predicts category along with confidence score and class probability distribution.
        Returns:
            Tuple: (predicted_category, confidence_score_float, probabilities_dict)
        """
        if not title or not title.strip():
            return ("Other", 1.0, {"Other": 1.0})

        clean_title = title.strip()

        # Try ML model if loaded
        if self._is_loaded and self.pipeline is not None:
            try:
                pred = str(self.pipeline.predict([clean_title])[0])
                if hasattr(self.pipeline, "predict_proba"):
                    probs = self.pipeline.predict_proba([clean_title])[0]
                    classes = self.pipeline.classes_
                    prob_dict = {cls: round(float(prob), 4) for cls, prob in zip(classes, probs)}
                    confidence = float(max(probs))
                    return (pred, confidence, prob_dict)
                else:
                    return (pred, 1.0, {pred: 1.0})
            except Exception:
                pass

        # Fallback heuristic
        fallback_pred = rule_based_classify(clean_title)
        return (fallback_pred, 0.70, {fallback_pred: 0.70, "Other": 0.30})

    @property
    def categories(self) -> List[str]:
        """Returns list of categories known by the model."""
        if self._is_loaded and self.pipeline is not None and hasattr(self.pipeline, "classes_"):
            return list(self.pipeline.classes_)
        return ["Admit Card", "Answer Key", "Exam Schedule", "Other", "Recruitment", "Result", "Syllabus"]

    @property
    def is_fallback(self) -> bool:
        """Returns True if operating under heuristic rule fallback."""
        return self._fallback_active or not self._is_loaded


# Module-level convenience singleton
_default_classifier = None


def predict_notice_category(title: str, model_path: str = DEFAULT_MODEL_PATH) -> str:
    """Convenience helper function for quick classification anywhere in the project."""
    global _default_classifier
    if _default_classifier is None or _default_classifier.model_path != model_path:
        _default_classifier = NoticeClassifier(model_path=model_path)
        _default_classifier.load_model()
    return _default_classifier.predict(title)


if __name__ == "__main__":
    print("Testing classifier module interface...")
    clf = NoticeClassifier()
    loaded = clf.load_model()
    print(f"ML Model Loaded: {loaded} (Fallback Active: {clf.is_fallback})")
    print(f"Categories: {clf.categories}")
    sample = "Combined Graduate Level Exam Tier-I Final Result"
    print(f"Prediction for '{sample}': {clf.predict(sample)}")
