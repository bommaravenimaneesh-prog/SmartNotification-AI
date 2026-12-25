"""
test_database.py - Pytest Suite for SQLite Storage & Detection Engine
----------------------------------------------------------------------
Verifies SQLite schema initialization, baseline establishment, deduplication,
content update detection, status transitions, transaction rollback, and
unique constraint enforcement.

Safety Guarantee:
- Uses pytest's tmp_path fixture for every test so each runs against a fresh,
  isolated temporary database.
- Your real production database ('notices.db') is never touched or modified.
"""

import os
import sqlite3

import pytest

import database


SAMPLE_BATCH_1 = [
    {
        "title": "Combined Graduate Level Examination 2026 - Notice",
        "publication_date": "Oct 10, 2026",
        "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026.pdf",
        "document_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026.pdf",
        "source_page_url": "https://ssc.gov.in/",
    },
    {
        "title": "Multi Tasking Staff 2025 - Exam Date Schedule",
        "publication_date": "Oct 08, 2026",
        "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/mts2025.pdf",
        "document_url": "https://ssc.gov.in/api/attachment/uploads/mts2025.pdf",
        "source_page_url": "https://ssc.gov.in/",
    },
]


@pytest.fixture
def db_path(tmp_path) -> str:
    """Provides a fresh isolated SQLite file path inside pytest's temp directory."""
    return str(tmp_path / "test_notices.db")


@pytest.fixture
def seeded_db_path(db_path) -> str:
    """Provides a temporary database pre-seeded with an initial baseline of 2 notices."""
    database.process_notices(SAMPLE_BATCH_1, db_path=db_path)
    return db_path


def test_schema_initialization_and_columns(db_path):
    database.init_db(db_path)
    assert os.path.exists(db_path)

    with database.get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(notices)")
        columns = {row["name"]: row["type"] for row in cursor.fetchall()}

    required_columns = [
        "notice_id",
        "title",
        "publication_date",
        "official_url",
        "document_url",
        "first_seen",
        "last_checked",
        "content_hash",
        "notification_status",
    ]
    for col in required_columns:
        assert col in columns, f"Required column '{col}' missing from notices table!"


def test_baseline_establishment_on_first_run(db_path):
    result = database.process_notices(SAMPLE_BATCH_1, db_path=db_path)

    assert result["is_baseline"] is True
    assert len(result["new"]) == 0
    assert len(result["unchanged"]) == 2

    all_notices = database.get_all_notices(db_path)
    assert len(all_notices) == 2
    for notice in all_notices:
        assert notice["notification_status"] == "baseline"


def test_subsequent_run_with_unchanged_notices_deduplicates(seeded_db_path):
    result = database.process_notices(SAMPLE_BATCH_1, db_path=seeded_db_path)

    assert result["is_baseline"] is False
    assert len(result["new"]) == 0
    assert len(result["updated"]) == 0
    assert len(result["unchanged"]) == 2


def test_new_notice_detection_sets_pending_status(seeded_db_path):
    new_notice = {
        "title": "Junior Engineer Exam 2026 - Final Results Declared",
        "publication_date": "Oct 15, 2026",
        "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/je_results.pdf",
        "document_url": "https://ssc.gov.in/api/attachment/uploads/je_results.pdf",
        "source_page_url": "https://ssc.gov.in/",
    }
    batch_2 = list(SAMPLE_BATCH_1) + [new_notice]

    result = database.process_notices(batch_2, db_path=seeded_db_path)

    assert len(result["new"]) == 1
    assert result["new"][0]["title"] == new_notice["title"]
    assert len(result["unchanged"]) == 2

    pending = database.get_pending_notifications(seeded_db_path)
    assert len(pending) == 1
    assert pending[0]["title"] == new_notice["title"]
    assert pending[0]["notification_status"] == "pending"


def test_content_update_detection_marks_update_pending_without_duplicate(seeded_db_path):
    revised_batch = [
        {
            "title": "Combined Graduate Level Examination 2026 - REVISED Notice & Corrigendum",
            "publication_date": "Oct 16, 2026",
            "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026.pdf",
            "document_url": "https://ssc.gov.in/api/attachment/uploads/cgl2026_corrigendum.pdf",
            "source_page_url": "https://ssc.gov.in/",
        }
    ]

    result = database.process_notices(revised_batch, db_path=seeded_db_path)

    assert len(result["updated"]) == 1
    assert len(result["new"]) == 0
    assert result["updated"][0]["status"] == "updated"

    updated_in_db = database.get_notice_by_id(result["updated"][0]["notice_id"], db_path=seeded_db_path)
    assert updated_in_db is not None
    assert updated_in_db["notification_status"] == "update_pending"
    assert "REVISED" in updated_in_db["title"]
    assert len(database.get_all_notices(seeded_db_path)) == 2


def test_mark_as_notified_transitions_status_to_sent(seeded_db_path):
    new_notice = {
        "title": "Junior Engineer Exam 2026 - Final Results Declared",
        "publication_date": "Oct 15, 2026",
        "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/je_results.pdf",
        "document_url": "https://ssc.gov.in/api/attachment/uploads/je_results.pdf",
        "source_page_url": "https://ssc.gov.in/",
    }
    database.process_notices(list(SAMPLE_BATCH_1) + [new_notice], db_path=seeded_db_path)

    pending_list = database.get_pending_notifications(seeded_db_path)
    assert len(pending_list) == 1

    for item in pending_list:
        database.mark_as_notified(item["notice_id"], status="sent", db_path=seeded_db_path)

    remaining_pending = database.get_pending_notifications(seeded_db_path)
    assert len(remaining_pending) == 0


def test_transaction_rollback_on_failure(seeded_db_path):
    count_before = len(database.get_all_notices(seeded_db_path))

    with pytest.raises(RuntimeError, match="Simulated mid-transaction failure"):
        with database.get_connection(seeded_db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO notices (
                    notice_id, title, official_url, content_hash
                ) VALUES ('test_rollback_id', 'Fake Notice', 'https://fake.url', 'fakehash')
                """
            )
            raise RuntimeError("Simulated mid-transaction failure!")

    count_after = len(database.get_all_notices(seeded_db_path))
    assert count_before == count_after
    assert database.get_notice_by_id("test_rollback_id", seeded_db_path) is None


def test_unique_constraint_prevents_duplicate_notice_id(seeded_db_path):
    existing_id = database.get_all_notices(seeded_db_path)[0]["notice_id"]

    with pytest.raises(sqlite3.IntegrityError):
        with database.get_connection(seeded_db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO notices (notice_id, title, official_url, content_hash)
                VALUES (?, 'Duplicate', 'http://dup.com', 'duphash')
                """,
                (existing_id,),
            )
