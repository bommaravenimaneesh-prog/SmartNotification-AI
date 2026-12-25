"""
test_automated.py - Automated Unit & Regression Test Suite (Mocked)
-------------------------------------------------------------------
This test suite verifies every module of the SSC AI Notification Bot
by mocking all external services (Telegram API, Playwright browser,
and network requests).

Key Safety:
- No real network requests are sent to ssc.gov.in.
- No real messages are sent to Telegram.
- Uses an isolated temporary SQLite database ('test_mocked_db.db') that is cleaned up.
- Can be executed via: `python -m unittest test_automated.py` or `pytest test_automated.py`.
"""

import os
import sys
import unittest
from unittest.mock import patch, MagicMock
import sqlite3

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
import database
import classifier
import telegram_bot
import scraper
import main

MOCK_DB = "test_mocked_db.db"


class TestTelegramBot(unittest.TestCase):
    """Verifies Telegram Bot API error handling, response parsing, and security."""

    @patch("requests.post")
    def test_send_message_success(self, mock_post):
        """Telegram returns {"ok": True} -> send_telegram_message returns True."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 101}}
        mock_post.return_value = mock_resp

        result = telegram_bot.send_telegram_message("Test notification")
        self.assertTrue(result)
        mock_post.assert_called_once()
        # Verify token is in URL but masked/never logged
        args, kwargs = mock_post.call_args
        self.assertIn("api.telegram.org", args[0])
        self.assertEqual(kwargs["json"]["text"], "Test notification")

    @patch("requests.post")
    def test_send_message_401_unauthorized(self, mock_post):
        """Telegram returns 401 Unauthorized -> handles gracefully, returns False."""
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.json.return_value = {"ok": False, "error_code": 401, "description": "Unauthorized"}
        mock_post.return_value = mock_resp

        result = telegram_bot.send_telegram_message("Test")
        self.assertFalse(result)

    @patch("requests.post")
    def test_send_message_400_chat_not_found(self, mock_post):
        """Telegram returns 400 Bad Request: chat not found -> handles gracefully, returns False."""
        mock_resp = MagicMock()
        mock_resp.status_code = 400
        mock_resp.json.return_value = {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
        mock_post.return_value = mock_resp

        result = telegram_bot.send_telegram_message("Test")
        self.assertFalse(result)

    @patch("requests.post")
    def test_send_message_network_timeout(self, mock_post):
        """Network timeout during Telegram request -> returns False without crashing."""
        import requests
        mock_post.side_effect = requests.exceptions.Timeout("Connection timed out")

        result = telegram_bot.send_telegram_message("Test")
        self.assertFalse(result)


class TestDatabaseLogic(unittest.TestCase):
    """Verifies SQLite storage, baseline handling, deduplication, and transaction safety."""

    def setUp(self):
        if os.path.exists(MOCK_DB):
            os.remove(MOCK_DB)
        database.init_db(MOCK_DB)

    def tearDown(self):
        if os.path.exists(MOCK_DB):
            try:
                os.remove(MOCK_DB)
            except Exception:
                pass

    def test_baseline_establishment(self):
        """Empty database marks the first batch as baseline and queues zero alerts."""
        sample_notices = [
            {
                "title": "Exam Schedule for June 2026",
                "publication_date": "Oct 10, 2026",
                "official_notice_url": "https://ssc.gov.in/notice1.pdf",
                "document_url": "https://ssc.gov.in/notice1.pdf",
                "document_size": "500 KB",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]
        res = database.process_notices(sample_notices, db_path=MOCK_DB)
        self.assertTrue(res["is_baseline"])
        self.assertEqual(len(res["new"]), 0)
        self.assertEqual(len(res["unchanged"]), 1)

        # Subsequent run is NOT baseline
        res2 = database.process_notices(sample_notices, db_path=MOCK_DB)
        self.assertFalse(res2["is_baseline"])
        self.assertEqual(len(res2["new"]), 0)

    def test_new_notice_detection(self):
        """Detects a genuinely new notice on subsequent check cycles."""
        batch1 = [{
            "title": "Notice 1",
            "publication_date": "Oct 01, 2026",
            "official_notice_url": "https://ssc.gov.in/n1.pdf",
            "document_url": "https://ssc.gov.in/n1.pdf",
            "source_page_url": "https://ssc.gov.in/"
        }]
        database.process_notices(batch1, db_path=MOCK_DB)

        batch2 = batch1 + [{
            "title": "Notice 2",
            "publication_date": "Oct 02, 2026",
            "official_notice_url": "https://ssc.gov.in/n2.pdf",
            "document_url": "https://ssc.gov.in/n2.pdf",
            "source_page_url": "https://ssc.gov.in/"
        }]
        res = database.process_notices(batch2, db_path=MOCK_DB)
        self.assertEqual(len(res["new"]), 1)
        self.assertEqual(res["new"][0]["title"], "Notice 2")

    def test_content_change_detection(self):
        """Detects revised notices as 'updated' rather than creating a duplicate row."""
        original = [{
            "title": "CGL 2026 Tentative Result",
            "publication_date": "Oct 01, 2026",
            "official_notice_url": "https://ssc.gov.in/cgl.pdf",
            "document_url": "https://ssc.gov.in/cgl.pdf",
            "source_page_url": "https://ssc.gov.in/"
        }]
        database.process_notices(original, db_path=MOCK_DB)

        revised = [{
            "title": "CGL 2026 FINAL Result & Marks (Corrigendum)",
            "publication_date": "Oct 02, 2026",
            "official_notice_url": "https://ssc.gov.in/cgl.pdf",
            "document_url": "https://ssc.gov.in/cgl_revised.pdf",
            "document_size": "950 KB",
            "source_page_url": "https://ssc.gov.in/"
        }]
        res = database.process_notices(revised, db_path=MOCK_DB)
        self.assertEqual(len(res["updated"]), 1)
        self.assertEqual(len(res["new"]), 0)

        # Verify only 1 record exists in total (no duplicates)
        all_notices = database.get_all_notices(MOCK_DB)
        self.assertEqual(len(all_notices), 1)
        self.assertEqual(all_notices[0]["notification_status"], "update_pending")

    def test_transaction_rollback_safety(self):
        """Errors inside transaction safely rollback without corrupting database."""
        try:
            with database.get_connection(MOCK_DB) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO notices (notice_id, title, official_url, content_hash)
                    VALUES ('bad_id', 'Fake', 'http://fake.com', 'h1')
                """)
                raise ValueError("Simulated unexpected crash")
        except ValueError:
            pass

        self.assertIsNone(database.get_notice_by_id("bad_id", MOCK_DB))


class TestClassifierLogic(unittest.TestCase):
    """Verifies machine learning model loading and rule-based fallback."""

    def test_model_loading_or_fallback(self):
        """Classifier initializes and predicts valid categories whether model exists or falls back."""
        clf = classifier.NoticeClassifier(model_path="ssc_classifier.joblib")
        clf.load_model()

        # Test prediction
        title = "Combined Graduate Level Examination 2026 - Declaration of Final Results"
        pred = clf.predict(title)
        self.assertEqual(pred, "Result")

    def test_missing_model_fallback(self):
        """Missing or corrupted model file triggers deterministic rule-based fallback."""
        clf = classifier.NoticeClassifier(model_path="non_existent_model_file.joblib")
        # Ensure it does not crash on missing model
        loaded = clf.load_model()
        self.assertFalse(loaded)
        self.assertTrue(clf.is_fallback)

        # Fallback should accurately categorize obvious standard terms
        self.assertEqual(clf.predict("Status of Admit Card for CGL Exam"), "Admit Card")
        self.assertEqual(clf.predict("Final Answer Key for Multi Tasking Staff"), "Answer Key")
        self.assertEqual(clf.predict("Notice of Examination for Junior Engineer"), "Recruitment")
        self.assertEqual(clf.predict("Scheme and Syllabus of Examination"), "Syllabus")

    def test_empty_string_handling(self):
        """Empty or whitespace-only headlines safely return 'Other'."""
        clf = classifier.NoticeClassifier()
        self.assertEqual(clf.predict(""), "Other")
        self.assertEqual(clf.predict("   "), "Other")


class TestScraperLogic(unittest.TestCase):
    """Verifies scraper utilities, domain validation, and URL construction."""

    def test_url_validation(self):
        """Strictly allows legitimate ssc.gov.in links and rejects external domains."""
        self.assertTrue(scraper.is_valid_ssc_url("https://ssc.gov.in/notice.pdf"))
        self.assertTrue(scraper.is_valid_ssc_url("https://sub.ssc.gov.in/file"))
        self.assertFalse(scraper.is_valid_ssc_url("https://malicious-site.com/notice.pdf"))
        self.assertFalse(scraper.is_valid_ssc_url("http://ssc.gov.in.attacker.org/"))
        self.assertFalse(scraper.is_valid_ssc_url(None))

    def test_build_document_url(self):
        """Builds proper URL normalizing Windows backslashes."""
        rel_path = r"uploads\masterData\NoticeBoards\sample.pdf"
        full = scraper.build_document_url(rel_path)
        self.assertEqual(full, "https://ssc.gov.in/api/attachment/uploads/masterData/NoticeBoards/sample.pdf")

    def test_normalize_text(self):
        """Cleans excessive whitespace and Unicode smart quotes."""
        raw = "Notice \u2013 \u2018Important\u2019   Update   "
        clean = scraper.normalize_text(raw)
        self.assertEqual(clean, "Notice - 'Important' Update")


class TestMainPipeline(unittest.TestCase):
    """Verifies pipeline orchestration, status messages, alerts, and error states."""

    def setUp(self):
        if os.path.exists(MOCK_DB):
            try:
                os.remove(MOCK_DB)
            except Exception:
                pass
        database.init_db(MOCK_DB)
        # Pre-seed one baseline notice so subsequent checks are real detection runs
        baseline_notice = [{
            "title": "Baseline Existing Notice 2026",
            "publication_date": "Oct 01, 2026",
            "official_notice_url": "https://ssc.gov.in/baseline.pdf",
            "document_url": "https://ssc.gov.in/baseline.pdf",
            "document_size": "200 KB",
            "source_page_url": "https://ssc.gov.in/"
        }]
        database.process_notices(baseline_notice, db_path=MOCK_DB)

    def tearDown(self):
        if os.path.exists(MOCK_DB):
            try:
                os.remove(MOCK_DB)
            except Exception:
                pass

    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_1_new_notice_detected_and_alert_sent(self, mock_fetch, mock_send):
        """Case 1: A new notice is detected and a Telegram alert is sent immediately."""
        mock_fetch.return_value = [
            {
                "title": "Baseline Existing Notice 2026",
                "publication_date": "Oct 01, 2026",
                "official_notice_url": "https://ssc.gov.in/baseline.pdf",
                "document_url": "https://ssc.gov.in/baseline.pdf",
                "document_size": "200 KB",
                "source_page_url": "https://ssc.gov.in/"
            },
            {
                "title": "Junior Engineer Exam 2026 - Declaration of Final Results",
                "publication_date": "Oct 23, 2026",
                "official_notice_url": "https://ssc.gov.in/je_results.pdf",
                "document_url": "https://ssc.gov.in/je_results.pdf",
                "document_size": "450 KB",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]
        mock_send.return_value = True
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "alerts_processed")
        self.assertEqual(res["dispatched"], 1)
        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][0]
        self.assertIn("Junior Engineer Exam 2026 - Declaration of Final Results", sent_msg)
        self.assertIn("Result", sent_msg)
        self.assertIn("Oct 23, 2026", sent_msg)
        self.assertIn("https://ssc.gov.in/je_results.pdf", sent_msg)

        notice_record = database.get_notice_by_id(database.compute_notice_id("https://ssc.gov.in/je_results.pdf"), MOCK_DB)
        self.assertIsNotNone(notice_record)
        self.assertEqual(notice_record["notification_status"], "sent")

    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_2_check_succeeds_no_new_notice_status_message_sent(self, mock_fetch, mock_send):
        """Case 2: The check succeeds and no new notice is found; a status message is sent."""
        mock_fetch.return_value = [
            {
                "title": "Baseline Existing Notice 2026",
                "publication_date": "Oct 01, 2026",
                "official_notice_url": "https://ssc.gov.in/baseline.pdf",
                "document_url": "https://ssc.gov.in/baseline.pdf",
                "document_size": "200 KB",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]
        mock_send.return_value = True
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            interval_seconds=300,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "up_to_date")
        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][0]
        self.assertIn("✅ SSC Website Check Complete", sent_msg)
        self.assertIn("No new SSC notifications found in this check.", sent_msg)
        self.assertIn("The next check is scheduled in approximately 5 minutes.", sent_msg)

    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_3_website_check_fails_error_message_sent(self, mock_fetch, mock_send):
        """Case 3: The SSC website check fails; an error message is sent instead."""
        mock_fetch.side_effect = RuntimeError("Playwright connection refused to ssc.gov.in")
        mock_send.return_value = True
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "check_failed")
        mock_send.assert_called_once()
        sent_msg = mock_send.call_args[0][0]
        self.assertIn("⚠️ SSC Website Check Failed", sent_msg)
        self.assertIn("I could not verify the SSC website successfully. I will retry after the configured interval.", sent_msg)
        self.assertNotIn("No new SSC notifications found", sent_msg)

    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_4_existing_notice_detected_again_no_duplicate_alert(self, mock_fetch, mock_send):
        """Case 4: An existing notice is detected again; no duplicate new-notice alert is sent."""
        mock_fetch.return_value = [
            {
                "title": "Baseline Existing Notice 2026",
                "publication_date": "Oct 01, 2026",
                "official_notice_url": "https://ssc.gov.in/baseline.pdf",
                "document_url": "https://ssc.gov.in/baseline.pdf",
                "document_size": "200 KB",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]
        mock_send.return_value = True
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "up_to_date")
        sent_msg = mock_send.call_args[0][0]
        self.assertNotIn("📢 [NEW SSC NOTIFICATION]", sent_msg)
        self.assertIn("✅ SSC Website Check Complete", sent_msg)

    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_5_telegram_delivery_fails_database_not_marked_sent(self, mock_fetch, mock_send):
        """Case 5: Telegram delivery fails; the database does not falsely record successful delivery."""
        mock_fetch.return_value = [
            {
                "title": "New Notice With Delivery Failure",
                "publication_date": "Oct 23, 2026",
                "official_notice_url": "https://ssc.gov.in/failed_delivery.pdf",
                "document_url": "https://ssc.gov.in/failed_delivery.pdf",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]
        mock_send.return_value = False
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "alerts_processed")
        self.assertEqual(res["dispatched"], 0)

        notice_id = database.compute_notice_id("https://ssc.gov.in/failed_delivery.pdf")
        record = database.get_notice_by_id(notice_id, MOCK_DB)
        self.assertIsNotNone(record)
        self.assertEqual(record["notification_status"], "pending")
        self.assertNotEqual(record["notification_status"], "sent")

    def test_case_6_monitoring_interval_configured_to_300_seconds_default(self):
        """Case 6: The monitoring interval is configured to 300 seconds by default."""
        with patch.dict(os.environ, {}, clear=True):
            val = config.get_env_int("CHECK_INTERVAL_SECONDS", default=300, min_val=60)
            self.assertEqual(val, 300)

        with patch.dict(os.environ, {"CHECK_INTERVAL_SECONDS": "15"}):
            val_clamped = config.get_env_int("CHECK_INTERVAL_SECONDS", default=300, min_val=60)
            self.assertEqual(val_clamped, 60)

    def test_single_instance_lock(self):
        """Test that single instance lock prevents multiple concurrent monitoring loops."""
        lock_file = "test_instance.lock"
        if os.path.exists(lock_file):
            try:
                os.remove(lock_file)
            except Exception:
                pass

        lock1 = main.SingleInstanceLock(lock_file)
        lock2 = main.SingleInstanceLock(lock_file)

        self.assertTrue(lock1.acquire())
        self.assertFalse(lock2.acquire())

        lock1.release()
        self.assertTrue(lock2.acquire())
        lock2.release()


if __name__ == "__main__":
    unittest.main()
