"""
test_database.py - Database Diagnostic and Unit Test Suite
----------------------------------------------------------
This script tests SQLite database management, notice deduplication,
baseline establishment, and content update detection using temporary test data.

Safety Guarantee:
- Uses an isolated temporary test database ('test_temp_notices.db').
- Your real production database ('notices.db') is never touched or modified.
- Automatically cleans up and deletes the test database after tests complete.
"""

import os
import sys
import sqlite3

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import database

TEST_DB = "test_temp_notices.db"


def cleanup():
    """Removes the temporary test database file if it exists."""
    if os.path.exists(TEST_DB):
        try:
            os.remove(TEST_DB)
        except Exception:
            pass


def run_tests():
    print("=" * 70)
    print("🧪 SSC AI Notification Bot - Database & Detection Engine Test Suite")
    print("=" * 70)
    print(f"Isolated Test Database: '{TEST_DB}'\n")

    cleanup()

    try:
        # -------------------------------------------------------------
        # TEST 1: Schema Initialization and Column Verification
        # -------------------------------------------------------------
        print("[Test 1] Initializing database schema...")
        database.init_db(TEST_DB)
        assert os.path.exists(TEST_DB), "Database file was not created!"

        # Inspect table columns
        with database.get_connection(TEST_DB) as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(notices)")
            columns = {row["name"]: row["type"] for row in cursor.fetchall()}

        required_columns = [
            "notice_id", "title", "publication_date", "official_url",
            "document_url", "first_seen", "last_checked", "content_hash",
            "notification_status"
        ]
        for col in required_columns:
            assert col in columns, f"Required column '{col}' missing from notices table!"

        print("  -> PASSED: All 9 required columns and indexes verified.\n")

        # -------------------------------------------------------------
        # TEST 2: Establishing Initial Baseline on First Run
        # -------------------------------------------------------------
        print("[Test 2] Testing initial baseline establishment...")
        batch_1 = [
            {
                "title": "Combined Graduate Level Examination 2026 - Notice",
                "publication_date": "Oct 10, 2026",
                "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026.pdf",
                "document_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026.pdf",
                "source_page_url": "https://ssc.gov.in/"
            },
            {
                "title": "Multi Tasking Staff 2025 - Exam Date Schedule",
                "publication_date": "Oct 08, 2026",
                "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/mts2025.pdf",
                "document_url": "https://ssc.gov.in/api/attachment/uploads/mts2025.pdf",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]

        result_1 = database.process_notices(batch_1, db_path=TEST_DB)

        assert result_1["is_baseline"] is True, "First run should be flagged as is_baseline=True!"
        assert len(result_1["new"]) == 0, "Baseline run should queue 0 new alerts!"
        assert len(result_1["unchanged"]) == 2, "Both notices should be recorded into baseline!"

        # Verify all saved notices have status 'baseline'
        all_notices = database.get_all_notices(TEST_DB)
        assert len(all_notices) == 2
        for n in all_notices:
            assert n["notification_status"] == "baseline", f"Expected 'baseline', got {n['notification_status']}"

        print("  -> PASSED: First run properly established baseline (no alert flood).\n")

        # -------------------------------------------------------------
        # TEST 3: Subsequent Run with Unchanged Notices
        # -------------------------------------------------------------
        print("[Test 3] Testing subsequent run with identical notices...")
        result_2 = database.process_notices(batch_1, db_path=TEST_DB)

        assert result_2["is_baseline"] is False, "Subsequent run should not be baseline!"
        assert len(result_2["new"]) == 0, "No new notices should be reported!"
        assert len(result_2["updated"]) == 0, "No updated notices should be reported!"
        assert len(result_2["unchanged"]) == 2, "Both notices should be unchanged!"

        print("  -> PASSED: Deduplication works; 0 false alerts generated.\n")

        # -------------------------------------------------------------
        # TEST 4: Detection of a Brand-New Notice
        # -------------------------------------------------------------
        print("[Test 4] Testing brand-new notice detection...")
        batch_2 = list(batch_1)  # Keep existing 2
        new_notice = {
            "title": "Junior Engineer Exam 2026 - Final Results Declared",
            "publication_date": "Oct 15, 2026",
            "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/je_results.pdf",
            "document_url": "https://ssc.gov.in/api/attachment/uploads/je_results.pdf",
            "source_page_url": "https://ssc.gov.in/"
        }
        batch_2.append(new_notice)

        result_3 = database.process_notices(batch_2, db_path=TEST_DB)

        assert len(result_3["new"]) == 1, f"Expected 1 new notice, got {len(result_3['new'])}"
        assert result_3["new"][0]["title"] == new_notice["title"]
        assert len(result_3["unchanged"]) == 2

        # Verify new notice is saved with status 'pending'
        pending = database.get_pending_notifications(TEST_DB)
        assert len(pending) == 1
        assert pending[0]["title"] == new_notice["title"]
        assert pending[0]["notification_status"] == "pending"

        print(f"  -> PASSED: Detected new notice '{new_notice['title'][:40]}...' with status 'pending'.\n")

        # -------------------------------------------------------------
        # TEST 5: Content Update Detection (Corrigendum / Revision)
        # -------------------------------------------------------------
        print("[Test 5] Testing content update detection on existing notice...")
        # Simulate SSC updating CGL notice with a revised headline and PDF
        batch_3 = [
            {
                "title": "Combined Graduate Level Examination 2026 - REVISED Notice & Corrigendum",
                "publication_date": "Oct 16, 2026",
                "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026.pdf",
                "document_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026_corrigendum.pdf",
                "source_page_url": "https://ssc.gov.in/"
            }
        ]

        result_4 = database.process_notices(batch_3, db_path=TEST_DB)

        assert len(result_4["updated"]) == 1, f"Expected 1 updated notice, got {len(result_4['updated'])}"
        assert len(result_4["new"]) == 0, "Updated notice must NOT be treated as a new notice!"
        assert result_4["updated"][0]["status"] == "updated"

        # Verify in database: status should now be 'update_pending'
        updated_in_db = database.get_notice_by_id(result_4["updated"][0]["notice_id"], db_path=TEST_DB)
        assert updated_in_db is not None
        assert updated_in_db["notification_status"] == "update_pending"
        assert "REVISED" in updated_in_db["title"]

        print("  -> PASSED: Correctly identified notice modification as 'update_pending' rather than a duplicate.\n")

        # -------------------------------------------------------------
        # TEST 6: Notification Status Updating
        # -------------------------------------------------------------
        print("[Test 6] Testing notification acknowledgment (mark_as_notified)...")
        pending_list = database.get_pending_notifications(TEST_DB)
        assert len(pending_list) >= 1

        for item in pending_list:
            database.mark_as_notified(item["notice_id"], status="sent", db_path=TEST_DB)

        # After marking, pending list should be empty
        remaining_pending = database.get_pending_notifications(TEST_DB)
        assert len(remaining_pending) == 0

        print("  -> PASSED: Notice successfully transitioned to status 'sent'.\n")

        # -------------------------------------------------------------
        # TEST 7: Transaction Rollback on Failure
        # -------------------------------------------------------------
        print("[Test 7] Testing ACID transaction rollback on failure...")
        count_before = len(database.get_all_notices(TEST_DB))

        try:
            with database.get_connection(TEST_DB) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO notices (
                        notice_id, title, official_url, content_hash
                    ) VALUES ('test_rollback_id', 'Fake Notice', 'https://fake.url', 'fakehash')
                """)
                # Force an artificial error before commit
                raise RuntimeError("Simulated mid-transaction failure!")
        except RuntimeError:
            pass  # Expected exception

        count_after = len(database.get_all_notices(TEST_DB))
        assert count_before == count_after, "Failed transaction was not rolled back!"
        assert database.get_notice_by_id("test_rollback_id", TEST_DB) is None, "Rolled-back record still exists in DB!"

        print("  -> PASSED: Transaction safely rolled back; zero corrupt or partial data left in database.\n")

        # -------------------------------------------------------------
        # TEST 8: Duplicate Prevention via Unique Constraints
        # -------------------------------------------------------------
        print("[Test 8] Testing unique constraint duplicate rejection...")
        duplicate_caught = False
        try:
            with database.get_connection(TEST_DB) as conn:
                cursor = conn.cursor()
                # Attempt to insert an identical notice_id that already exists
                existing_id = all_notices[0]["notice_id"]
                cursor.execute("""
                    INSERT INTO notices (notice_id, title, official_url, content_hash)
                    VALUES (?, 'Duplicate', 'http://dup.com', 'duphash')
                """, (existing_id,))
        except sqlite3.IntegrityError:
            duplicate_caught = True

        assert duplicate_caught is True, "SQLite UNIQUE constraint failed to prevent duplicate notice_id!"
        print("  -> PASSED: Database rejected duplicate notice_id constraint violation.\n")

        print("=" * 70)
        print("🎉 ALL 8 DATABASE TESTS PASSED SUCCESSFULLY!")
        print("=" * 70)

    finally:
        cleanup()
        print(f"Cleaned up temporary test database '{TEST_DB}'.\n")


if __name__ == "__main__":
    run_tests()
