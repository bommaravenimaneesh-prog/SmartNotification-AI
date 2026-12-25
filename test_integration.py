"""
test_integration.py - End-to-End Pipeline Integration Test Suite
----------------------------------------------------------------
This test verifies the entire integration between:
1. Database change detection (database.py)
2. Machine learning classification (classifier.py)
3. Telegram alert formatting and delivery confirmation (telegram_bot.py logic)
4. Pipeline lifecycle management (main.py logic)

Safety Notice:
- Uses an isolated temporary database ('test_integration_flow.db').
- DOES NOT send real messages to Telegram (simulates API responses).
- Real production database ('notices.db') is never modified.
"""

import os
import sys

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import database
from classifier import NoticeClassifier
from main import format_alert_message

TEST_DB = "test_integration_flow.db"


def cleanup():
    if os.path.exists(TEST_DB):
        try:
            os.remove(TEST_DB)
        except Exception:
            pass


def run_integration_tests():
    print("=" * 70)
    print("🧪 SSC AI Notification Bot - Full Pipeline Integration Test Suite")
    print("=" * 70)
    print(f"Isolated Test Database: '{TEST_DB}'\n")

    cleanup()

    try:
        # Step 1: Initialize Database & Classifier
        print("[Step 1] Initializing database and ML classifier...")
        database.init_db(TEST_DB)
        classifier = NoticeClassifier(model_path="ssc_classifier.joblib")
        assert classifier.load_model(), "Failed to load trained model!"
        print(f"  -> Model loaded with {len(classifier.categories)} categories.\n")

        # Step 2: Establish Initial Baseline with 2 Historical Notices
        print("[Step 2] Simulating initial run (Baseline Establishment)...")
        historical_batch = [
            {
                "title": "Tentative Annual Calendar of Examinations for Year 2026",
                "publication_date": "Oct 01, 2026",
                "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/calendar.pdf",
                "document_url": "https://ssc.gov.in/api/attachment/uploads/calendar.pdf",
                "source_page_url": "https://ssc.gov.in/"
            },
            {
                "title": "Admit Card for Document Verification of CHSL Exam 2025",
                "publication_date": "Oct 05, 2026",
                "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/chsl_admit.pdf",
                "document_url": "https://ssc.gov.in/api/attachment/uploads/chsl_admit.pdf",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]

        baseline_res = database.process_notices(historical_batch, db_path=TEST_DB)
        assert baseline_res["is_baseline"] is True, "First run was not identified as baseline!"
        assert len(baseline_res["new"]) == 0, "Baseline run should queue 0 alerts!"
        assert len(baseline_res["unchanged"]) == 2, "Historical notices should be stored as baseline!"
        print("  -> PASSED: Baseline properly established without generating alerts.\n")

        # Step 3: Introduce a Controlled New Notice
        print("[Step 3] Introducing controlled new test notice into pipeline...")
        controlled_notice = {
            "title": "Combined Graduate Level Examination 2026 - Declaration of Final Results",
            "publication_date": "Oct 23, 2026",
            "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/cgl_results_2026.pdf",
            "document_url": "https://ssc.gov.in/api/attachment/uploads/cgl_results_2026.pdf",
            "source_page_url": "https://ssc.gov.in/"
        }

        # New scrape contains the 2 historical notices + 1 new notice
        current_scrape = list(historical_batch) + [controlled_notice]

        detection_res = database.process_notices(current_scrape, db_path=TEST_DB)
        assert detection_res["is_baseline"] is False, "Subsequent run should not be baseline!"
        assert len(detection_res["new"]) == 1, f"Expected 1 new notice, got {len(detection_res['new'])}"
        assert len(detection_res["unchanged"]) == 2, "Historical notices should remain unchanged!"
        print("  -> PASSED: Detection engine recognized the new notice.\n")

        # Step 4: AI Classification & Message Formatting
        print("[Step 4] Testing ML classification and alert formatting...")
        new_item = detection_res["new"][0]
        category, confidence, prob_dict = classifier.predict_with_confidence(new_item["title"])

        print(f"  • Title:      {new_item['title']}")
        print(f"  • Predicted:  {category} (Confidence: {confidence*100:.1f}%)")

        assert category == "Result", f"Expected 'Result', but got '{category}'"
        assert confidence > 0.0, "Confidence score must be greater than 0"

        formatted_msg = format_alert_message(new_item, category, confidence, is_update=False)
        assert "📢 <b>[NEW SSC NOTIFICATION]</b>" in formatted_msg
        assert "Result" in formatted_msg
        assert new_item["title"] in formatted_msg
        assert new_item["document_url"] in formatted_msg
        print("  -> PASSED: Machine learning classified notice as 'Result' with valid HTML template.\n")

        # Step 5: Telegram Delivery Acknowledgment Test
        print("[Step 5] Testing Telegram delivery status lifecycle...")
        pending_alerts = database.get_pending_notifications(TEST_DB)
        assert len(pending_alerts) == 1, "There should be exactly 1 pending alert."
        notice_id = pending_alerts[0]["notice_id"]

        # Simulate Telegram confirmation: mark as sent
        database.mark_as_notified(notice_id, status="sent", db_path=TEST_DB)

        # Verify notice is no longer pending
        remaining = database.get_pending_notifications(TEST_DB)
        assert len(remaining) == 0, "Notice should no longer be pending after confirmation."
        print("  -> PASSED: Notice successfully transitioned to 'sent' upon delivery.\n")

        # Step 6: Deduplication Re-test (Bot Restart Simulation)
        print("[Step 6] Simulating bot restart (Deduplication Check)...")
        restart_res = database.process_notices(current_scrape, db_path=TEST_DB)
        assert len(restart_res["new"]) == 0, "No notices should be flagged as new on restart!"
        assert len(restart_res["updated"]) == 0, "No notices should be updated!"
        assert len(restart_res["unchanged"]) == 3, "All 3 notices should be unchanged!"
        print("  -> PASSED: Bot restart does not re-alert existing notices.\n")

        # Step 7: Content Update / Corrigendum Detection
        print("[Step 7] Testing Corrigendum / Content revision detection...")
        updated_controlled_notice = dict(controlled_notice)
        updated_controlled_notice["title"] = "Combined Graduate Level Examination 2026 - REVISED Final Results and Cut-Off Marks"
        updated_controlled_notice["document_url"] = "https://ssc.gov.in/api/attachment/uploads/cgl_results_revised.pdf"

        revised_scrape = list(historical_batch) + [updated_controlled_notice]
        update_res = database.process_notices(revised_scrape, db_path=TEST_DB)

        assert len(update_res["updated"]) == 1, "Modified notice should be detected as updated!"
        assert len(update_res["new"]) == 0, "Modified notice must NOT be treated as a brand new notice!"

        updated_item = update_res["updated"][0]
        update_msg = format_alert_message(updated_item, "Result", 0.95, is_update=True)
        assert "⚠️ <b>[SSC UPDATE / CORRIGENDUM]</b>" in update_msg
        print("  -> PASSED: Successfully detected revision as 'update' with corrigendum template.\n")

        print("=" * 70)
        print("🎉 ALL 7 PIPELINE INTEGRATION TESTS PASSED PERFECTLY!")
        print("=" * 70)

    finally:
        cleanup()
        print(f"Cleaned up temporary integration test database '{TEST_DB}'.\n")


if __name__ == "__main__":
    run_integration_tests()
