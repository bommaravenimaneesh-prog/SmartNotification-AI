"""
test_integration.py - Pytest End-to-End Pipeline Integration Suite
------------------------------------------------------------------
Verifies integration across:
1. Database change detection (database.py)
2. Machine learning classification (classifier.py)
3. Telegram alert formatting and delivery lifecycle (main.py)
4. Full cycle orchestration with mocked external services

Safety Notice:
- Uses pytest's tmp_path fixture for isolated temporary databases.
- Trains a tiny self-contained model inside a temporary directory so tests
  do not depend on any git-ignored '.joblib' file on disk.
- Mocks Playwright scraping and Telegram delivery so zero real network
  requests or Telegram messages are sent.
"""

from unittest.mock import patch

import joblib
import pytest

import database
import main
from classifier import NoticeClassifier
from train_model import build_pipeline


HISTORICAL_BATCH = [
    {
        "title": "Tentative Annual Calendar of Examinations for Year 2026",
        "publication_date": "Oct 01, 2026",
        "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/calendar.pdf",
        "document_url": "https://ssc.gov.in/api/attachment/uploads/calendar.pdf",
        "source_page_url": "https://ssc.gov.in/",
    },
    {
        "title": "Admit Card for Document Verification of CHSL Exam 2025",
        "publication_date": "Oct 05, 2026",
        "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/chsl_admit.pdf",
        "document_url": "https://ssc.gov.in/api/attachment/uploads/chsl_admit.pdf",
        "source_page_url": "https://ssc.gov.in/",
    },
]

CONTROLLED_NOTICE = {
    "title": "Combined Graduate Level Examination 2026 - Declaration of Final Results",
    "publication_date": "Oct 23, 2026",
    "official_notice_url": "https://ssc.gov.in/api/attachment/uploads/cgl_results_2026.pdf",
    "document_url": "https://ssc.gov.in/api/attachment/uploads/cgl_results_2026.pdf",
    "source_page_url": "https://ssc.gov.in/",
}


@pytest.fixture(scope="module")
def integration_classifier(tmp_path_factory) -> NoticeClassifier:
    """Trains a small self-contained test model in a temporary directory."""
    texts = [
        "Declaration of Final Result of Combined Graduate Level Examination",
        "Junior Engineer Examination Declaration of Written Exam Results",
        "Multi Tasking Staff Examination Final Result and Marks",
        "Notice of Examination Apply Online Recruitment Notification",
        "Schedule of Computer Based Examination Tentative Calendar",
        "Uploading of Tentative Answer Keys and Response Sheets",
        "Download Admit Card E-Admission Certificate Hall Ticket",
        "Detailed Scheme and Indicative Syllabus of Examination",
        "Corrigendum regarding change of examination centre",
    ]
    labels = [
        "Result",
        "Result",
        "Result",
        "Recruitment",
        "Exam Schedule",
        "Answer Key",
        "Admit Card",
        "Syllabus",
        "Other",
    ]

    pipeline = build_pipeline()
    pipeline.fit(texts, labels)

    model_file = tmp_path_factory.mktemp("integration_model") / "test_integration.joblib"
    joblib.dump(pipeline, model_file)

    clf = NoticeClassifier(model_path=str(model_file))
    assert clf.load_model() is True
    assert clf.is_fallback is False
    return clf


@pytest.fixture
def db_path(tmp_path) -> str:
    """Provides a fresh isolated SQLite file path for each integration test."""
    path = str(tmp_path / "test_integration.db")
    database.init_db(path)
    return path


def test_baseline_run_establishes_history_without_alerts(db_path):
    baseline_res = database.process_notices(HISTORICAL_BATCH, db_path=db_path)

    assert baseline_res["is_baseline"] is True
    assert len(baseline_res["new"]) == 0
    assert len(baseline_res["unchanged"]) == 2


def test_new_notice_detected_after_baseline(db_path):
    database.process_notices(HISTORICAL_BATCH, db_path=db_path)

    current_scrape = list(HISTORICAL_BATCH) + [CONTROLLED_NOTICE]
    detection_res = database.process_notices(current_scrape, db_path=db_path)

    assert detection_res["is_baseline"] is False
    assert len(detection_res["new"]) == 1
    assert len(detection_res["unchanged"]) == 2
    assert detection_res["new"][0]["title"] == CONTROLLED_NOTICE["title"]


def test_new_notice_classified_and_formatted_as_html(db_path, integration_classifier):
    database.process_notices(HISTORICAL_BATCH, db_path=db_path)
    detection_res = database.process_notices(
        list(HISTORICAL_BATCH) + [CONTROLLED_NOTICE],
        db_path=db_path,
    )

    new_item = detection_res["new"][0]
    category, confidence, _ = integration_classifier.predict_with_confidence(new_item["title"])

    assert category == "Result"
    assert confidence > 0.0

    formatted_msg = main.format_alert_message(new_item, category, confidence, is_update=False)
    assert "📢 <b>[NEW SSC NOTIFICATION]</b>" in formatted_msg
    assert "Result" in formatted_msg
    assert new_item["title"] in formatted_msg
    assert new_item["document_url"] in formatted_msg


def test_delivery_acknowledgment_marks_notice_sent(db_path):
    database.process_notices(HISTORICAL_BATCH, db_path=db_path)
    database.process_notices(list(HISTORICAL_BATCH) + [CONTROLLED_NOTICE], db_path=db_path)

    pending_alerts = database.get_pending_notifications(db_path)
    assert len(pending_alerts) == 1

    database.mark_as_notified(pending_alerts[0]["notice_id"], status="sent", db_path=db_path)
    assert len(database.get_pending_notifications(db_path)) == 0


def test_restart_deduplication_ignores_already_processed_notices(db_path):
    current_scrape = list(HISTORICAL_BATCH) + [CONTROLLED_NOTICE]
    database.process_notices(HISTORICAL_BATCH, db_path=db_path)
    database.process_notices(current_scrape, db_path=db_path)

    restart_res = database.process_notices(current_scrape, db_path=db_path)
    assert len(restart_res["new"]) == 0
    assert len(restart_res["updated"]) == 0
    assert len(restart_res["unchanged"]) == 3


def test_corrigendum_revision_detected_as_update_not_new(db_path):
    database.process_notices(HISTORICAL_BATCH, db_path=db_path)
    database.process_notices(list(HISTORICAL_BATCH) + [CONTROLLED_NOTICE], db_path=db_path)

    updated_notice = dict(CONTROLLED_NOTICE)
    updated_notice["title"] = (
        "Combined Graduate Level Examination 2026 - REVISED Final Results and Cut-Off Marks"
    )
    updated_notice["document_url"] = (
        "https://ssc.gov.in/api/attachment/uploads/cgl_results_revised.pdf"
    )

    update_res = database.process_notices(
        list(HISTORICAL_BATCH) + [updated_notice],
        db_path=db_path,
    )
    assert len(update_res["updated"]) == 1
    assert len(update_res["new"]) == 0

    update_msg = main.format_alert_message(update_res["updated"][0], "Result", 0.95, is_update=True)
    assert "⚠️ <b>[SSC UPDATE / CORRIGENDUM]</b>" in update_msg


@patch("main.edit_telegram_message")
@patch("main.send_telegram_message_with_id")
@patch("main.send_telegram_message")
@patch("scraper.fetch_notices")
def test_full_pipeline_cycle_with_mocked_scraper_and_telegram(
    mock_fetch,
    mock_send,
    mock_send_id,
    mock_edit,
    db_path,
    integration_classifier,
):
    database.process_notices(HISTORICAL_BATCH, db_path=db_path)
    mock_send.return_value = True
    mock_send_id.return_value = 9001
    mock_edit.return_value = "edited"

    # Cycle 1: new notice arrives -> separate alert sent, 1 persistent status message created
    combined_scrape = list(HISTORICAL_BATCH) + [CONTROLLED_NOTICE]
    mock_fetch.return_value = combined_scrape
    cycle_1 = main.run_pipeline_cycle(
        classifier=integration_classifier,
        db_path=db_path,
        test_mode=False,
        send_status_messages=True,
    )
    assert cycle_1["status"] == "alerts_processed"
    assert cycle_1["dispatched"] == 1
    mock_send.assert_called_once()
    sent_alert = mock_send.call_args[0][0]
    assert "Result" in sent_alert
    assert CONTROLLED_NOTICE["title"] in sent_alert
    mock_send_id.assert_called_once()
    mock_edit.assert_not_called()
    assert database.get_state("status_message_id", db_path=db_path) == "9001"
    assert len(database.get_pending_notifications(db_path)) == 0

    # Cycle 2: identical scrape -> no duplicate alert, existing status message EDITED in place
    mock_send.reset_mock()
    mock_send_id.reset_mock()
    mock_edit.reset_mock()
    cycle_2 = main.run_pipeline_cycle(
        classifier=integration_classifier,
        db_path=db_path,
        test_mode=False,
        interval_seconds=300,
        send_status_messages=True,
    )
    assert cycle_2["status"] == "up_to_date"
    mock_send.assert_not_called()
    mock_send_id.assert_not_called()
    mock_edit.assert_called_once()
    assert mock_edit.call_args[0][0] == 9001
    status_msg = mock_edit.call_args[0][1]
    assert "✅ SSC Website Check Complete" in status_msg
    assert "📢 [NEW SSC NOTIFICATION]" not in status_msg
