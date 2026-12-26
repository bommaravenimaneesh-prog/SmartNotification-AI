"""
test_state_sync.py - Offline Pytest Suite for GitHub Actions State Sync
-----------------------------------------------------------------------
Covers:
1. Meaningful SHA-256 fingerprint ignores last_checked / updated_at timestamps.
2. Fingerprint detects new notices, content/status edits, and bot_state changes.
3. Safe SQLite online backup and restore round-trip.
4. Preservation of all 23 existing sent notices and status_message_id (read-only copy).
5. Missing, zero-byte, corrupt, empty, and under-threshold DB protection.
6. main.py --once --require-existing-db protection and exit codes (0 vs non-zero).
7. Unchanged state produces zero Git commits in a temporary git repository.
8. Conflict-safe merge preserves sent notices and never downgrades delivery status.
9. Workflow YAML security/structure validation.

Safety:
- 100% offline. Never runs live scraping or sends Telegram messages.
- Never modifies the local production 'notices.db'.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import database
import main
import state_sync


@pytest.fixture
def temp_db(tmp_path) -> str:
    """Creates a fresh isolated SQLite DB seeded with 2 notices and status_message_id."""
    db_file = str(tmp_path / "notices.db")
    database.init_db(db_file)
    batch = [
        {
            "title": "Notice Alpha",
            "publication_date": "Oct 01, 2026",
            "official_notice_url": "https://ssc.gov.in/alpha.pdf",
            "document_url": "https://ssc.gov.in/alpha.pdf",
            "source_page_url": "https://ssc.gov.in/",
        },
        {
            "title": "Notice Beta",
            "publication_date": "Oct 02, 2026",
            "official_notice_url": "https://ssc.gov.in/beta.pdf",
            "document_url": "https://ssc.gov.in/beta.pdf",
            "source_page_url": "https://ssc.gov.in/",
        },
    ]
    database.process_notices(batch, db_path=db_file)
    for row in database.get_all_notices(db_file):
        database.mark_as_notified(row["notice_id"], status="sent", db_path=db_file)
    database.set_state("status_message_id", "6", db_path=db_file)
    return db_file


def test_fingerprint_ignores_last_checked_and_updated_at(temp_db):
    fp_before = state_sync.compute_state_fingerprint(temp_db)

    with database.get_connection(temp_db) as conn:
        conn.execute("UPDATE notices SET last_checked = '2099-01-01 00:00:00'")
        conn.execute("UPDATE bot_state SET updated_at = '2099-01-01 00:00:00'")

    fp_after = state_sync.compute_state_fingerprint(temp_db)
    assert fp_before == fp_after


def test_fingerprint_changes_on_meaningful_updates(temp_db):
    base_fp = state_sync.compute_state_fingerprint(temp_db)

    # 1. New notice added
    database.save_notice(
        title="Brand New Notice",
        link="https://ssc.gov.in/gamma.pdf",
        published_date="Oct 03, 2026",
        notification_status="pending",
        db_path=temp_db,
    )
    new_fp = state_sync.compute_state_fingerprint(temp_db)
    assert new_fp != base_fp

    # 2. Delivery status changed from pending -> sent
    nid = database.compute_notice_id("https://ssc.gov.in/gamma.pdf")
    database.mark_as_notified(nid, status="sent", db_path=temp_db)
    sent_fp = state_sync.compute_state_fingerprint(temp_db)
    assert sent_fp != new_fp

    # 3. Persistent Telegram status_message_id changed
    database.set_state("status_message_id", "99", db_path=temp_db)
    state_fp = state_sync.compute_state_fingerprint(temp_db)
    assert state_fp != sent_fp


def test_backup_and_restore_round_trip(temp_db, tmp_path):
    backup_file = str(tmp_path / "backup" / "notices.bak.db")
    restored_file = str(tmp_path / "restored" / "notices.db")

    fp_orig = state_sync.compute_state_fingerprint(temp_db)
    state_sync.backup_database(temp_db, backup_file)
    stats = state_sync.restore_database(backup_file, restored_file, min_notices=2)

    assert stats["notices_count"] == 2
    assert stats["sent_count"] == 2
    assert stats["status_message_id"] == "6"
    assert state_sync.compute_state_fingerprint(restored_file) == fp_orig


def test_preserves_all_23_existing_notices_and_status_id_on_copy(tmp_path):
    real_db = Path("notices.db")
    assert real_db.exists(), "Local notices.db backup is expected for read-only copy test."

    copy_path = str(tmp_path / "notices_copy.db")
    fp_real_before = state_sync.compute_state_fingerprint(str(real_db))

    # Online read-only backup INTO tmp_path (never writes to real notices.db)
    state_sync.backup_database(str(real_db), copy_path)
    stats = state_sync.validate_database(
        copy_path, min_notices=23, require_status_message_id=True
    )

    assert stats["notices_count"] == 23
    assert stats["distinct_notice_ids"] == 23
    assert stats["sent_count"] == 23
    assert stats["has_status_message_id"] is True
    assert stats["status_message_id"] == "6"

    # Timestamp-only update on copy must NOT change fingerprint
    with database.get_connection(copy_path) as conn:
        conn.execute("UPDATE notices SET last_checked = '2099-12-31 23:59:59'")
    assert state_sync.compute_state_fingerprint(copy_path) == fp_real_before

    # Confirm real notices.db remained untouched
    assert state_sync.compute_state_fingerprint(str(real_db)) == fp_real_before


def test_missing_empty_corrupt_and_under_threshold_db_protection(tmp_path):
    # 1. Missing file
    missing = str(tmp_path / "missing.db")
    with pytest.raises(FileNotFoundError):
        state_sync.validate_database(missing, min_notices=1)

    # 2. Zero-byte file
    zero_file = tmp_path / "zero.db"
    zero_file.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        state_sync.validate_database(str(zero_file), min_notices=1)

    # 3. Corrupt file
    corrupt_file = tmp_path / "corrupt.db"
    corrupt_file.write_bytes(b"this is not a valid sqlite database")
    with pytest.raises(ValueError, match="corrupted|not a database"):
        state_sync.validate_database(str(corrupt_file), min_notices=1)

    # 4. Schema exists, 0 rows
    empty_db = str(tmp_path / "empty.db")
    database.init_db(empty_db)
    with pytest.raises(ValueError, match="only 0 notice"):
        state_sync.validate_database(empty_db, min_notices=1)

    # 5. Missing status_message_id when required
    one_row_db = str(tmp_path / "one.db")
    database.init_db(one_row_db)
    database.save_notice(
        title="Single Notice",
        link="https://ssc.gov.in/single.pdf",
        notification_status="sent",
        db_path=one_row_db,
    )
    with pytest.raises(ValueError, match="status_message_id"):
        state_sync.validate_database(one_row_db, min_notices=1, require_status_message_id=True)


def test_main_require_existing_db_refuses_missing_and_does_not_create_db(tmp_path):
    missing_db = tmp_path / "should_not_be_created.db"
    lock_file = str(tmp_path / "bot.lock")

    with patch.object(main, "DEFAULT_DB_PATH", str(missing_db)), \
         patch.object(main.config, "LOCK_FILE", lock_file), \
         patch.object(sys, "argv", ["main.py", "--once", "--require-existing-db"]), \
         patch("main.run_pipeline_cycle") as mock_cycle:
        with pytest.raises(SystemExit) as exc_info:
            main.main()

    assert exc_info.value.code == 2
    assert not missing_db.exists()
    mock_cycle.assert_not_called()


@pytest.mark.parametrize(
    "cycle_status,expected_exit",
    [
        ("up_to_date", None),
        ("alerts_processed", None),
        ("check_failed", 1),
        ("database_error", 1),
    ],
)
def test_main_once_exit_codes(temp_db, tmp_path, cycle_status, expected_exit):
    lock_file = str(tmp_path / "bot.lock")
    mock_clf = MagicMock()
    mock_clf.load_model.return_value = True
    mock_clf.model_path = "fake.joblib"
    mock_clf.categories = ["Result"]

    with patch.object(main, "DEFAULT_DB_PATH", temp_db), \
         patch.object(main.config, "LOCK_FILE", lock_file), \
         patch("main.NoticeClassifier", return_value=mock_clf), \
         patch("main.run_pipeline_cycle", return_value={"status": cycle_status}), \
         patch.object(sys, "argv", ["main.py", "--once", "--require-existing-db"]):
        if expected_exit is None:
            main.main()
        else:
            with pytest.raises(SystemExit) as exc_info:
                main.main()
            assert exc_info.value.code == expected_exit


def test_unchanged_state_produces_no_git_commit(temp_db, tmp_path):
    repo_dir = tmp_path / "state_repo"
    repo_dir.mkdir()
    db_in_repo = str(repo_dir / "notices.db")
    state_sync.backup_database(temp_db, db_in_repo)

    subprocess.run(["git", "init", "-b", "state"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "add", "notices.db"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "Seed state"], cwd=repo_dir, check=True, capture_output=True)

    pre_hash = state_sync.compute_state_fingerprint(db_in_repo)

    # Simulate an unchanged check cycle touching only last_checked
    with database.get_connection(db_in_repo) as conn:
        conn.execute("UPDATE notices SET last_checked = '2099-05-05 05:05:05'")

    post_hash = state_sync.compute_state_fingerprint(db_in_repo)
    assert pre_hash == post_hash

    if pre_hash != post_hash:
        subprocess.run(["git", "add", "notices.db"], cwd=repo_dir, check=True)
        subprocess.run(["git", "commit", "-m", "Should not happen"], cwd=repo_dir, check=True)

    commit_count = subprocess.run(
        ["git", "rev-list", "--count", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True
    ).stdout.strip()
    assert commit_count == "1"


def test_merge_database_state_preserves_remote_and_sent_status(temp_db, tmp_path):
    remote_db = str(tmp_path / "remote.db")
    local_db = str(tmp_path / "local.db")
    state_sync.backup_database(temp_db, remote_db)
    state_sync.backup_database(temp_db, local_db)

    # Remote received a brand new notice R1 (already sent)
    database.save_notice(
        title="Remote Notice R1",
        link="https://ssc.gov.in/r1.pdf",
        notification_status="sent",
        db_path=remote_db,
    )
    # Local received a different new notice L1 (sent)
    database.save_notice(
        title="Local Notice L1",
        link="https://ssc.gov.in/l1.pdf",
        notification_status="sent",
        db_path=local_db,
    )

    state_sync.merge_database_state(target_db_path=remote_db, source_db_path=local_db)

    all_urls = {r["official_url"] for r in database.get_all_notices(remote_db)}
    assert "https://ssc.gov.in/alpha.pdf" in all_urls
    assert "https://ssc.gov.in/beta.pdf" in all_urls
    assert "https://ssc.gov.in/r1.pdf" in all_urls
    assert "https://ssc.gov.in/l1.pdf" in all_urls
    assert state_sync.validate_database(remote_db, min_notices=4)["sent_count"] == 4


def test_workflow_file_safety_and_requirements():
    wf = Path(".github/workflows/ssc-notifier.yml")
    assert wf.exists()
    content = wf.read_text(encoding="utf-8")

    assert 'cron: "*/5 * * * *"' in content
    assert "workflow_dispatch:" in content
    assert "pull_request" not in content
    assert "cancel-in-progress: false" in content
    assert "contents: write" in content
    assert "secrets.TELEGRAM_BOT_TOKEN" in content
    assert "secrets.TELEGRAM_CHAT_ID" in content
    assert "python -u main.py --once --require-existing-db" in content
    assert "if: always() && steps.pre_state.outcome == 'success'" in content
    assert "--min-notices 23" in content
    assert "--require-status-id" in content
    assert "mcr.microsoft.com/playwright/python:v1.66.0-noble" in content
    assert "git push origin HEAD:state" in content
    assert "force" not in content.lower()
