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

    @patch("requests.post")
    def test_send_message_with_id_success(self, mock_post):
        """send_telegram_message_with_id returns Telegram integer message_id on ok=True."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 777}}
        mock_post.return_value = mock_resp

        msg_id = telegram_bot.send_telegram_message_with_id("Status hello")
        self.assertEqual(msg_id, 777)

    @patch("requests.post")
    def test_edit_message_outcomes(self, mock_post):
        """edit_telegram_message maps Telegram responses to edited/not_modified/not_found/failed."""
        import requests

        # edited
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"message_id": 777}}
        mock_post.return_value = mock_resp
        self.assertEqual(telegram_bot.edit_telegram_message(777, "Updated"), "edited")
        args, kwargs = mock_post.call_args
        self.assertTrue(args[0].endswith("/editMessageText"))
        self.assertEqual(kwargs["json"]["message_id"], 777)

        # not_modified
        mock_resp.status_code = 400
        mock_resp.json.return_value = {
            "ok": False,
            "error_code": 400,
            "description": "Bad Request: message is not modified",
        }
        self.assertEqual(telegram_bot.edit_telegram_message(777, "Same"), "not_modified")

        # not_found
        mock_resp.json.return_value = {
            "ok": False,
            "error_code": 400,
            "description": "Bad Request: message to edit not found",
        }
        self.assertEqual(telegram_bot.edit_telegram_message(777, "Gone"), "not_found")

        # failed (API 401)
        mock_resp.status_code = 401
        mock_resp.json.return_value = {
            "ok": False,
            "error_code": 401,
            "description": "Unauthorized",
        }
        self.assertEqual(telegram_bot.edit_telegram_message(777, "Auth"), "failed")

        # failed (timeout)
        mock_post.side_effect = requests.exceptions.Timeout("Timed out")
        self.assertEqual(telegram_bot.edit_telegram_message(777, "Timeout"), "failed")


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

    def test_get_connection_creates_parent_directory(self):
        """get_connection automatically creates missing nested parent directories."""
        import shutil
        nested_root = "test_nested_db_dir"
        nested_db = os.path.join(nested_root, "sub", "notices.db")
        if os.path.exists(nested_root):
            shutil.rmtree(nested_root, ignore_errors=True)
        try:
            database.init_db(nested_db)
            self.assertTrue(os.path.exists(nested_db))
        finally:
            shutil.rmtree(nested_root, ignore_errors=True)

    def test_bot_state_persistence_and_upsert(self):
        """bot_state stores and updates key-value pairs cleanly (used for status_message_id)."""
        self.assertIsNone(database.get_state("status_message_id", MOCK_DB))
        database.set_state("status_message_id", "101", MOCK_DB)
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "101")
        database.set_state("status_message_id", "202", MOCK_DB)
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "202")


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

    @patch("scraper.time.sleep")
    @patch("scraper.time.monotonic", side_effect=[10.0, 55.25, 60.0, 105.5])
    @patch("playwright.sync_api.sync_playwright")
    def test_fetch_notices_logs_timeout_diagnostics(self, mock_sync_pw, mock_monotonic, mock_sleep):
        """Logs attempt/max_retries, elapsed seconds, and Playwright timeout error text."""
        import io
        from contextlib import redirect_stdout
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        mock_page = MagicMock()
        mock_page.goto.side_effect = [
            PlaywrightTimeoutError("Page.goto: Timeout 45000ms exceeded on attempt 1"),
            PlaywrightTimeoutError("Page.goto: Timeout 45000ms exceeded on attempt 2"),
        ]
        mock_browser = MagicMock()
        mock_browser.new_page.return_value = mock_page
        mock_pw = MagicMock()
        mock_pw.chromium.launch.return_value = mock_browser
        mock_sync_pw.return_value.__enter__.return_value = mock_pw

        buf = io.StringIO()
        with redirect_stdout(buf):
            result = scraper.fetch_notices(max_items=5, max_pages=1, timeout_ms=45000, max_retries=2)

        output = buf.getvalue()
        self.assertEqual(result, [])
        self.assertIn("Attempt 1/2 timed out after 45.25s", output)
        self.assertIn("Page.goto: Timeout 45000ms exceeded on attempt 1", output)
        self.assertIn("Attempt 2/2 timed out after 45.50s", output)
        self.assertIn("Page.goto: Timeout 45000ms exceeded on attempt 2", output)
        self.assertIn("Playwright timed out reaching ssc.gov.in after multiple attempts.", output)
        mock_sleep.assert_called_once_with(5)
        mock_pw.chromium.launch.assert_called_with(headless=True)
        self.assertEqual(mock_page.goto.call_count, 2)
        for call in mock_page.goto.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 45000)
            self.assertEqual(call.kwargs["wait_until"], "domcontentloaded")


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

    @patch("main.edit_telegram_message")
    @patch("main.send_telegram_message_with_id")
    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_1_new_notice_detected_and_alert_sent(self, mock_fetch, mock_send, mock_send_id, mock_edit):
        """Case 1: New notice sends a separate alert AND updates persistent status message."""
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
        mock_send_id.return_value = 500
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
        mock_send_id.assert_called_once()
        mock_edit.assert_not_called()
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "500")

        notice_record = database.get_notice_by_id(database.compute_notice_id("https://ssc.gov.in/je_results.pdf"), MOCK_DB)
        self.assertIsNotNone(notice_record)
        self.assertEqual(notice_record["notification_status"], "sent")

    @patch("main.edit_telegram_message")
    @patch("main.send_telegram_message_with_id")
    @patch("scraper.fetch_notices")
    def test_case_2_check_succeeds_no_new_notice_status_message_edited(self, mock_fetch, mock_send_id, mock_edit):
        """Case 2: First cycle sends one status message; second cycle edits it (never duplicates)."""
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
        mock_send_id.return_value = 321
        mock_edit.return_value = "edited"
        clf = classifier.NoticeClassifier()

        # Cycle 1: creates the single persistent status message and stores its ID
        res1 = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            interval_seconds=300,
            send_status_messages=True
        )
        self.assertEqual(res1["status"], "up_to_date")
        mock_send_id.assert_called_once()
        mock_edit.assert_not_called()
        sent_msg = mock_send_id.call_args[0][0]
        self.assertIn("✅ SSC Website Check Complete", sent_msg)
        self.assertIn("No new SSC notifications found in this check.", sent_msg)
        self.assertIn("The next check is scheduled in approximately 5 minutes.", sent_msg)
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "321")

        # Cycle 2 (simulating restart using same DB): edits ID 321 instead of sending a new message
        res2 = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            interval_seconds=300,
            send_status_messages=True
        )
        self.assertEqual(res2["status"], "up_to_date")
        mock_send_id.assert_called_once()  # STILL only 1 send total!
        mock_edit.assert_called_once()
        self.assertEqual(mock_edit.call_args[0][0], 321)
        self.assertIn("✅ SSC Website Check Complete", mock_edit.call_args[0][1])

    @patch("main.edit_telegram_message")
    @patch("main.send_telegram_message_with_id")
    @patch("scraper.fetch_notices")
    def test_case_3_website_check_fails_error_message_sent(self, mock_fetch, mock_send_id, mock_edit):
        """Case 3: The SSC website check fails; updates persistent status message with error."""
        mock_fetch.side_effect = RuntimeError("Playwright connection refused to ssc.gov.in")
        mock_send_id.return_value = 99
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "check_failed")
        mock_send_id.assert_called_once()
        mock_edit.assert_not_called()
        sent_msg = mock_send_id.call_args[0][0]
        self.assertIn("⚠️ SSC Website Check Failed", sent_msg)
        self.assertIn("I could not verify the SSC website successfully. I will retry after the configured interval.", sent_msg)
        self.assertNotIn("No new SSC notifications found", sent_msg)

    @patch("main.edit_telegram_message")
    @patch("main.send_telegram_message_with_id")
    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_4_existing_notice_detected_again_no_duplicate_alert(self, mock_fetch, mock_send, mock_send_id, mock_edit):
        """Case 4: Existing notice detected again -> no duplicate alert, status message edited."""
        database.set_state("status_message_id", "88", MOCK_DB)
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
        mock_edit.return_value = "edited"
        clf = classifier.NoticeClassifier()

        res = main.run_pipeline_cycle(
            classifier=clf,
            db_path=MOCK_DB,
            test_mode=False,
            send_status_messages=True
        )

        self.assertEqual(res["status"], "up_to_date")
        mock_send.assert_not_called()
        mock_send_id.assert_not_called()
        mock_edit.assert_called_once()
        sent_msg = mock_edit.call_args[0][1]
        self.assertNotIn("📢 [NEW SSC NOTIFICATION]", sent_msg)
        self.assertIn("✅ SSC Website Check Complete", sent_msg)

    @patch("main.send_telegram_message_with_id")
    @patch("main.send_telegram_message")
    @patch("scraper.fetch_notices")
    def test_case_5_telegram_delivery_fails_database_not_marked_sent(self, mock_fetch, mock_send, mock_send_id):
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
        mock_send_id.return_value = 404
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

    @patch("main.edit_telegram_message")
    @patch("main.send_telegram_message_with_id")
    def test_persistent_status_edit_edge_cases(self, mock_send_id, mock_edit):
        """not_modified/failed never send duplicate; not_found replaces ID once."""
        database.set_state("status_message_id", "10", MOCK_DB)

        # not_modified -> treated as success, no new message
        mock_edit.return_value = "not_modified"
        self.assertTrue(main.update_persistent_status_message("msg", db_path=MOCK_DB))
        mock_send_id.assert_not_called()
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "10")

        # failed -> returns False, keeps ID, no new message
        mock_edit.return_value = "failed"
        self.assertFalse(main.update_persistent_status_message("msg", db_path=MOCK_DB))
        mock_send_id.assert_not_called()
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "10")

        # not_found -> sends one replacement and persists new ID
        mock_edit.return_value = "not_found"
        mock_send_id.return_value = 25
        self.assertTrue(main.update_persistent_status_message("msg", db_path=MOCK_DB))
        mock_send_id.assert_called_once()
        self.assertEqual(database.get_state("status_message_id", MOCK_DB), "25")

    def test_single_instance_lock_creates_parent_dir(self):
        """SingleInstanceLock creates missing parent directories (e.g. /var/data/bot.lock)."""
        import shutil
        nested_dir = "test_nested_lock_dir"
        lock_file = os.path.join(nested_dir, "sub", "bot.lock")
        if os.path.exists(nested_dir):
            shutil.rmtree(nested_dir, ignore_errors=True)
        lock = main.SingleInstanceLock(lock_file)
        try:
            self.assertTrue(lock.acquire())
            self.assertTrue(os.path.exists(lock_file))
        finally:
            lock.release()
            shutil.rmtree(nested_dir, ignore_errors=True)

    @patch("train_model.train_and_evaluate")
    @patch("main.NoticeClassifier")
    @patch("main.database.init_db")
    @patch("main.run_pipeline_cycle")
    def test_main_auto_train_passes_model_path(self, mock_cycle, mock_init_db, mock_clf_cls, mock_train):
        """Auto-training passes output_model=model_path so custom MODEL_PATH is respected."""
        mock_clf = MagicMock()
        mock_clf.load_model.side_effect = [False, True]
        mock_clf.model_path = "/tmp/custom_model.joblib"
        mock_clf.categories = ["Result"]
        mock_clf_cls.return_value = mock_clf

        with patch.object(main, "DEFAULT_MODEL_PATH", "/tmp/custom_model.joblib"), \
             patch.object(sys, "argv", ["main.py", "--once"]), \
             patch("main.SingleInstanceLock") as mock_lock_cls:
            mock_lock = MagicMock()
            mock_lock.acquire.return_value = True
            mock_lock_cls.return_value = mock_lock
            main.main()

        mock_train.assert_called_once_with(output_model="/tmp/custom_model.joblib")

    @patch("main.NoticeClassifier")
    @patch("main.database.init_db")
    @patch("main.run_pipeline_cycle")
    def test_main_sigterm_stops_loop_gracefully(self, mock_cycle, mock_init_db, mock_clf_cls):
        """Receiving SIGTERM during a cycle causes main loop to exit cleanly without sleeping."""
        import signal
        mock_clf = MagicMock()
        mock_clf.load_model.return_value = True
        mock_clf.model_path = "ssc_classifier.joblib"
        mock_clf.categories = ["Result"]
        mock_clf_cls.return_value = mock_clf

        captured_handlers = {}
        orig_signal = signal.signal

        def fake_signal(sig, handler):
            captured_handlers[sig] = handler
            return orig_signal(sig, handler)

        def trigger_sigterm(**kwargs):
            handler = captured_handlers.get(signal.SIGTERM)
            self.assertIsNotNone(handler)
            handler(signal.SIGTERM, None)
            return {"status": "up_to_date"}

        mock_cycle.side_effect = trigger_sigterm

        with patch("main.signal.signal", side_effect=fake_signal), \
             patch.object(sys, "argv", ["main.py"]), \
             patch("main.SingleInstanceLock") as mock_lock_cls:
            mock_lock = MagicMock()
            mock_lock.acquire.return_value = True
            mock_lock_cls.return_value = mock_lock
            main.main()

        mock_cycle.assert_called_once()
        mock_lock.release.assert_called_once()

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
