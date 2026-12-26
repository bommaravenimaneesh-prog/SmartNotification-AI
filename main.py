"""
main.py - SSC AI Notification Bot Orchestrator & Entry Point
------------------------------------------------------------
This is the master control script coordinating all modules:
1. scraper.py: Fetches live notices from https://ssc.gov.in/ via Playwright.
2. database.py: Identifies new, updated, and historical notices using SQLite.
3. classifier.py: Predicts the subject category using TF-IDF + Logistic Regression.
4. telegram_bot.py: Dispatches formatted real-time alerts to your Telegram chat.

Execution Modes:
- Continuous Monitoring: Runs periodically (default: every 300s) -> `python main.py`
- Single Check Cycle: Runs once and exits -> `python main.py --once`
- Safe Test Mode (Dry Run): Scrapes, classifies, but sends NO real alerts -> `python main.py --test-mode`
- Force Baseline Mode: Sets current notices as baseline without alerts -> `python main.py --baseline`
"""

import os
import sys
import time
import signal
import logging
import argparse
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
import database
from classifier import NoticeClassifier
from telegram_bot import (
    send_telegram_message,
    send_telegram_message_with_id,
    edit_telegram_message,
    get_no_new_notices_status_message,
    get_check_failed_status_message,
    get_alerts_sent_status_message,
    STATUS_CHECK_FAILED,
)
import scraper

DEFAULT_DB_PATH = config.DATABASE_PATH
DEFAULT_MODEL_PATH = config.MODEL_PATH
DEFAULT_INTERVAL = config.CHECK_INTERVAL_SECONDS
DEFAULT_LOCK_FILE = config.LOCK_FILE
MIN_POLLING_INTERVAL = 60  # Minimum 60 seconds to avoid server rate-limiting
STATUS_MESSAGE_ID_KEY = "status_message_id"


class SingleInstanceLock:
    """
    Guarantees that only one instance of the monitoring loop runs at a time.
    Uses cross-platform file locking (msvcrt on Windows, fcntl on Unix).
    """
    def __init__(self, lock_file: str = DEFAULT_LOCK_FILE):
        self.lock_file = lock_file
        self.fp = None

    def acquire(self) -> bool:
        try:
            lock_dir = os.path.dirname(os.path.abspath(self.lock_file))
            if lock_dir and not os.path.exists(lock_dir):
                os.makedirs(lock_dir, exist_ok=True)
            self.fp = open(self.lock_file, "w")
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fp.write(str(os.getpid()))
            self.fp.flush()
            return True
        except (IOError, OSError):
            if self.fp:
                try:
                    self.fp.close()
                except Exception:
                    pass
                self.fp = None
            return False

    def release(self):
        if self.fp:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fp.seek(0)
                    msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fp.fileno(), fcntl.LOCK_UN)
                self.fp.close()
            except Exception:
                pass
            finally:
                self.fp = None
                if os.path.exists(self.lock_file):
                    try:
                        os.remove(self.lock_file)
                    except Exception:
                        pass


def setup_logging(log_file: str = config.LOG_FILE) -> logging.Logger:
    """
    Configures structured logging to both terminal console and local log file.
    """
    logger = logging.getLogger("ssc_notifier")
    log_level = getattr(logging, config.LOG_LEVEL, logging.INFO)
    logger.setLevel(log_level)

    # Avoid duplicate handlers if re-initialized
    if not logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )

        # Console handler
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

        # File handler
        try:
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except Exception as e:
            print(f"[Logging Warning] Could not open log file '{log_file}': {e}")

    return logger


logger = setup_logging()


def format_alert_message(
    notice: Dict[str, Any],
    category: str,
    confidence: float,
    is_update: bool = False
) -> str:
    """
    Constructs an HTML notification message for Telegram including:
    - Title
    - Category & ML Confidence
    - Publication Date (if available)
    - Official Notice Link
    - Direct PDF Document Download Link (if available)
    - Source Page Link (when useful)
    """
    prefix = "⚠️ <b>[SSC UPDATE / CORRIGENDUM]</b>" if is_update else "📢 <b>[NEW SSC NOTIFICATION]</b>"
    category_str = category if category else "Unclassified"
    conf_str = f" (Confidence: {confidence * 100:.1f}%)" if confidence > 0 else ""
    date_line = f"\n📅 <b>Published Date:</b> {notice.get('publication_date')}" if notice.get('publication_date') else ""
    
    notice_url = notice.get('official_notice_url') or notice.get('official_url') or "https://ssc.gov.in/"
    doc_url = notice.get('document_url')
    doc_line = f"\n📄 <a href='{doc_url}'>Download Official Document (PDF)</a>" if doc_url else ""
    source_url = notice.get('source_page_url') or "https://ssc.gov.in/"
    source_line = f"\n🌐 <a href='{source_url}'>Source Page: {source_url}</a>"

    return (
        f"{prefix}\n\n"
        f"🏷️ <b>Category:</b> {category_str}{conf_str}\n"
        f"📝 <b>Title:</b> {notice.get('title')}"
        f"{date_line}\n\n"
        f"🔗 <a href='{notice_url}'>View Official Notice Link</a>"
        f"{doc_line}"
        f"{source_line}"
    )


def update_persistent_status_message(
    message: str,
    db_path: str = DEFAULT_DB_PATH,
    test_mode: bool = False,
) -> bool:
    """
    Maintains exactly one persistent Telegram status message:
    - Reads 'status_message_id' from SQLite (bot_state table).
    - If present, edits that existing message in place via editMessageText.
    - On transient edit failure, logs a warning and does NOT send a duplicate.
    - Only sends a new message when no ID exists yet or the old message was deleted/uneditable.
    """
    if test_mode:
        logger.info(f"[TEST MODE] Would update persistent Telegram status message:\n{message}")
        return True

    saved_raw = None
    try:
        saved_raw = database.get_state(STATUS_MESSAGE_ID_KEY, db_path=db_path)
    except Exception as e:
        logger.warning(f"Could not read saved status_message_id from database: {e}")

    saved_id = None
    if saved_raw and str(saved_raw).strip().isdigit():
        saved_id = int(str(saved_raw).strip())

    if saved_id is not None:
        try:
            edit_result = edit_telegram_message(saved_id, message)
        except Exception as e:
            logger.warning(f"Error editing persistent status message: {e}")
            edit_result = "failed"

        if edit_result in ("edited", "not_modified"):
            logger.info(f"Updated persistent Telegram status message (ID: {saved_id}, result: {edit_result}).")
            return True

        if edit_result == "failed":
            logger.warning(
                f"Failed to edit persistent status message (ID: {saved_id}). "
                "Keeping stored ID and skipping new message to avoid duplicates."
            )
            return False

        # edit_result == "not_found": fall through to create a single replacement
        logger.info(f"Previous status message (ID: {saved_id}) was unavailable. Creating one replacement.")

    try:
        new_id = send_telegram_message_with_id(message)
    except Exception as e:
        logger.warning(f"Error sending persistent status message: {e}")
        return False

    if isinstance(new_id, int):
        try:
            database.set_state(STATUS_MESSAGE_ID_KEY, str(new_id), db_path=db_path)
        except Exception as e:
            logger.warning(f"Sent status message (ID: {new_id}) but failed to persist ID: {e}")
        logger.info(f"Created persistent Telegram status message (ID: {new_id}).")
        return True

    logger.warning("Failed to create persistent Telegram status message.")
    return False


def run_pipeline_cycle(
    classifier: NoticeClassifier,
    db_path: str = DEFAULT_DB_PATH,
    test_mode: bool = False,
    force_baseline: bool = False,
    interval_seconds: int = DEFAULT_INTERVAL,
    send_status_messages: bool = config.SEND_STATUS_MESSAGES
) -> Dict[str, Any]:
    """
    Executes a single end-to-end check cycle:
    1. Scrapes latest notices from ssc.gov.in.
    2. Validates that the scrape succeeded (does not treat empty scrape as 'no notices').
    3. Identifies new, updated, or baseline notices against SQLite.
    4. Predicts notice categories using ML.
    5. Dispatches separate alerts for each new/updated notice to Telegram (or simulates in test_mode).
    6. Edits the single persistent Telegram status message after the cycle (if enabled).
    7. Confirms delivery before marking as notified in the database.
    """
    start_time = datetime.now()
    start_str = start_time.strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 65)
    logger.info(f"SSC Check Cycle Started at {start_str} {'[TEST MODE - DRY RUN]' if test_mode else ''}")
    logger.info("=" * 65)

    # 1. Scrape latest notices from ssc.gov.in
    logger.info("Fetching latest notices from https://ssc.gov.in/ via Playwright...")
    scraper_error_occurred = False
    error_msg = ""
    scraped_notices = []
    try:
        scraped_notices = scraper.fetch_notices(max_items=15)
    except Exception as e:
        scraper_error_occurred = True
        error_msg = f"{type(e).__name__}: {e}"
        logger.error(f"Scraper execution error: {error_msg}")

    # Guard against treating empty scrapes as zero notices (failure / incomplete results)
    if scraper_error_occurred or not scraped_notices:
        logger.error(
            "SSC website check failed or returned 0 notices. "
            "Skipping database updates to protect historical records."
        )
        end_time = datetime.now()
        end_str = end_time.strftime("%Y-%m-%d %H:%M:%S")
        if send_status_messages:
            fail_msg = get_check_failed_status_message(last_checked=end_str)
            update_persistent_status_message(fail_msg, db_path=db_path, test_mode=test_mode)

        duration = (end_time - start_time).total_seconds()
        logger.info(f"SSC Check Cycle Completed at {end_str} (Duration: {duration:.1f}s)")
        return {"status": "check_failed", "error": error_msg or "0 notices returned"}

    logger.info(f"Successfully scraped {len(scraped_notices)} notices from official portal.")

    # 2. Database Comparison & Change Detection
    logger.info(f"Processing notices against SQLite database at '{db_path}'...")
    try:
        if test_mode:
            detection_results = database.process_notices(scraped_notices, db_path=db_path, force_baseline=False)
        else:
            detection_results = database.process_notices(scraped_notices, db_path=db_path, force_baseline=force_baseline)
    except Exception as e:
        logger.error(f"Database operation failed: {type(e).__name__}: {e}")
        end_time = datetime.now()
        end_str = end_time.strftime("%Y-%m-%d %H:%M:%S")
        if not test_mode and send_status_messages:
            fail_msg = get_check_failed_status_message(last_checked=end_str)
            update_persistent_status_message(fail_msg, db_path=db_path, test_mode=False)
        duration = (end_time - start_time).total_seconds()
        logger.info(f"SSC Check Cycle Completed at {end_str} (Duration: {duration:.1f}s)")
        return {"status": "database_error", "error": str(e)}

    # 3. Handle Initial Baseline Run
    if detection_results["is_baseline"]:
        baseline_count = len(detection_results["unchanged"])
        logger.info(f"Initial baseline established with {baseline_count} historical notices.")
        logger.info("No individual alerts dispatched to avoid flooding your Telegram.")

        end_time = datetime.now()
        end_str = end_time.strftime("%Y-%m-%d %H:%M:%S")
        if not test_mode and not force_baseline and send_status_messages:
            status_msg = get_no_new_notices_status_message(interval_seconds, last_checked=end_str)
            update_persistent_status_message(status_msg, db_path=db_path, test_mode=False)

        duration = (end_time - start_time).total_seconds()
        logger.info(f"SSC Check Cycle Completed at {end_str} (Duration: {duration:.1f}s)")
        return {"status": "baseline_established", "count": baseline_count}

    # 4. Handle New & Updated Notices
    new_notices = detection_results["new"]
    updated_notices = detection_results["updated"]
    total_alerts = len(new_notices) + len(updated_notices)

    logger.info(
        f"Detection Summary: {len(new_notices)} new, {len(updated_notices)} updated, "
        f"{len(detection_results['unchanged'])} unchanged."
    )

    if total_alerts == 0:
        logger.info("All notices are up-to-date. No new SSC notifications found in this check.")
        end_time = datetime.now()
        end_str = end_time.strftime("%Y-%m-%d %H:%M:%S")
        if send_status_messages:
            status_msg = get_no_new_notices_status_message(interval_seconds, last_checked=end_str)
            update_persistent_status_message(status_msg, db_path=db_path, test_mode=test_mode)

        duration = (end_time - start_time).total_seconds()
        logger.info(f"SSC Check Cycle Completed at {end_str} (Duration: {duration:.1f}s)")
        return {"status": "up_to_date", "notices_checked": len(scraped_notices)}

    logger.info(f"Classifying and dispatching {total_alerts} alert(s)...")
    dispatched_count = 0

    # Helper function to process an alert batch (always sends separate alert messages)
    def process_alert_item(notice: Dict[str, Any], is_update: bool):
        nonlocal dispatched_count
        title = notice.get("title", "")
        notice_id = notice.get("notice_id", "")

        # ML Classification
        try:
            category, confidence, _ = classifier.predict_with_confidence(title)
        except Exception as e:
            logger.warning(f"Classification failed for '{title[:30]}...': {e}. Using fallback 'Unclassified'.")
            category, confidence = "Unclassified", 0.0

        label_type = "[UPDATE]" if is_update else "[NEW]"
        logger.info(f"  • {label_type} '{title[:50]}...' -> {category} ({confidence*100:.1f}%)")

        msg = format_alert_message(notice, category, confidence, is_update=is_update)

        if test_mode:
            logger.info("    [TEST MODE] Alert formatted successfully. Real Telegram send skipped.")
            dispatched_count += 1
            return

        # Deliver separate alert to Telegram
        try:
            delivered = send_telegram_message(msg)
        except Exception as e:
            logger.error(f"    Telegram API request failed: {e}")
            delivered = False

        # ONLY mark as notified if Telegram confirmed success
        if delivered:
            database.mark_as_notified(notice_id, status="sent", db_path=db_path)
            dispatched_count += 1
            logger.info(f"    Delivered and marked notice '{notice_id}' as 'sent'.")
        else:
            logger.warning(f"    Failed delivery for notice '{notice_id}'. Leaving as 'pending' for retry.")

    # Dispatch New Notices
    for notice in new_notices:
        process_alert_item(notice, is_update=False)

    # Dispatch Updated Notices
    for notice in updated_notices:
        process_alert_item(notice, is_update=True)

    end_time = datetime.now()
    end_str = end_time.strftime("%Y-%m-%d %H:%M:%S")
    if send_status_messages:
        status_msg = get_alerts_sent_status_message(
            dispatched=dispatched_count,
            total=total_alerts,
            interval_seconds=interval_seconds,
            last_checked=end_str,
        )
        update_persistent_status_message(status_msg, db_path=db_path, test_mode=test_mode)

    duration = (end_time - start_time).total_seconds()
    logger.info(f"SSC Check Cycle Completed at {end_str} (Duration: {duration:.1f}s)")
    return {"status": "alerts_processed", "dispatched": dispatched_count, "total": total_alerts}


def main():
    parser = argparse.ArgumentParser(
        description="SSC AI Notification Bot - Real-Time Monitor for ssc.gov.in"
    )
    parser.add_argument("--once", action="store_true", help="Execute a single check cycle and exit")
    parser.add_argument("--test-mode", "--dry-run", dest="test_mode", action="store_true", help="Simulate pipeline without sending Telegram messages")
    parser.add_argument("--baseline", action="store_true", help="Force current notices as baseline without sending alerts")
    parser.add_argument(
        "--require-existing-db",
        action="store_true",
        help="Refuse to start if DATABASE_PATH is missing, corrupt, or empty (used by GitHub Actions)",
    )
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL, help=f"Check interval in seconds (min: {MIN_POLLING_INTERVAL}s, default: {DEFAULT_INTERVAL}s)")
    args = parser.parse_args()

    logger.info("=" * 70)
    logger.info("SSC AI NOTIFICATION BOT - INITIALIZING")
    logger.info("=" * 70)

    # 0. Check for required packages
    missing_packages = []
    for pkg_name in ["playwright", "bs4", "pandas", "sklearn"]:
        try:
            __import__(pkg_name)
        except ImportError:
            missing_packages.append(pkg_name)

    if missing_packages:
        logger.error(
            f"Missing required Python package(s): {', '.join(missing_packages)}!\n"
            f"Active Python interpreter: {sys.executable}\n"
            f"Please ensure you activate your virtual environment:\n"
            f"   .\\.venv\\Scripts\\Activate.ps1\n"
            f"   python main.py\n"
            f"Or install dependencies in this environment:\n"
            f"   pip install -r requirements.txt"
        )
        sys.exit(1)

    # 1. Enforce single-instance lock to prevent overlapping monitoring loops
    lock = SingleInstanceLock(lock_file=config.LOCK_FILE)
    if not lock.acquire():
        logger.error(
            "Another instance of SSC AI Notification Bot is already running! "
            "Only one monitoring process is permitted at a time."
        )
        sys.exit(1)

    stop_event = threading.Event()

    def handle_shutdown_signal(signum, frame):
        try:
            sig_name = signal.Signals(signum).name
        except Exception:
            sig_name = str(signum)
        if not stop_event.is_set():
            logger.info(
                f"\n[Shutdown] Received signal {sig_name}. "
                "Finishing any active step and shutting down cleanly..."
            )
            stop_event.set()

    signal.signal(signal.SIGINT, handle_shutdown_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_shutdown_signal)

    try:
        # 2. Enforce safe polling interval to avoid excessive requests
        if args.interval < MIN_POLLING_INTERVAL and not args.once and not args.test_mode:
            logger.warning(
                f"Interval of {args.interval}s is too short and risks being blocked. "
                f"Clamping to minimum safe interval of {MIN_POLLING_INTERVAL}s."
            )
            interval = MIN_POLLING_INTERVAL
        else:
            interval = args.interval

        # 3. Validate/Initialize Database
        db_path = DEFAULT_DB_PATH
        if args.require_existing_db:
            try:
                from state_sync import validate_database
                stats = validate_database(db_path, min_notices=1)
                logger.info(
                    f"Existing database verified: {stats['notices_count']} notice(s) "
                    f"({stats['sent_count']} sent)."
                )
            except Exception as e:
                logger.error(
                    f"Fatal: --require-existing-db check failed for '{db_path}': {e}. "
                    "Refusing to initialize a fresh database."
                )
                sys.exit(2)

        try:
            database.init_db(db_path)
        except Exception as e:
            logger.error(f"Fatal error initializing database at '{db_path}': {e}")
            sys.exit(1)

        # 4. Initialize ML Classifier
        model_path = DEFAULT_MODEL_PATH
        classifier = NoticeClassifier(model_path=model_path)
        if not classifier.load_model():
            logger.warning(f"Model file '{model_path}' not found. Training model automatically...")
            try:
                from train_model import train_and_evaluate
                train_and_evaluate(output_model=model_path)
                classifier.load_model()
            except Exception as e:
                logger.error(f"Failed to train fallback model: {e}. Classifier will use heuristic fallback.")

        logger.info(f"Database: '{db_path}'")
        logger.info(f"Lock File: '{config.LOCK_FILE}'")
        logger.info(f"Classifier: '{classifier.model_path}' ({len(classifier.categories)} categories)")
        logger.info(f"Check Interval: {interval}s")
        logger.info(f"Send Status Messages: {config.SEND_STATUS_MESSAGES}")

        # 5. Single-run or Test-mode execution
        if args.once or args.test_mode or args.baseline:
            mode_label = "Test Mode (Dry Run)" if args.test_mode else ("Baseline Establishment" if args.baseline else "Single Run")
            logger.info(f"Execution Mode: {mode_label}")
            cycle_result = run_pipeline_cycle(
                classifier=classifier,
                db_path=db_path,
                test_mode=args.test_mode,
                force_baseline=args.baseline,
                interval_seconds=interval,
                send_status_messages=config.SEND_STATUS_MESSAGES
            )
            status = cycle_result.get("status") if isinstance(cycle_result, dict) else None
            if status in ("database_error", "check_failed"):
                logger.error(f"Execution finished with failure status: {status}")
                sys.exit(1)
            logger.info("Execution complete. Exiting cleanly.")
            return

        # 6. Continuous Monitoring Loop
        logger.info("Execution Mode: Continuous Real-Time Monitoring")
        logger.info("Press Ctrl+C or send SIGTERM at any time to safely stop the bot.\n")

        check_number = 1
        while not stop_event.is_set():
            logger.info(f"--- Starting SSC Check #{check_number} ---")
            run_pipeline_cycle(
                classifier=classifier,
                db_path=db_path,
                test_mode=False,
                force_baseline=False,
                interval_seconds=interval,
                send_status_messages=config.SEND_STATUS_MESSAGES
            )
            if stop_event.is_set():
                break
            next_check_time = datetime.now() + timedelta(seconds=interval)
            logger.info(
                f"Next check scheduled in approximately {interval} seconds "
                f"(at {next_check_time.strftime('%Y-%m-%d %H:%M:%S')}). Sleeping...\n"
            )
            check_number += 1
            # Wakes up immediately if SIGTERM or SIGINT arrives
            stop_event.wait(timeout=interval)

        logger.info("[Shutdown] Bot stopped cleanly. Goodbye!")

    except KeyboardInterrupt:
        logger.info("\n[Shutdown] Received interrupt signal (Ctrl+C). Bot stopped cleanly. Goodbye!")
    finally:
        lock.release()


if __name__ == "__main__":
    main()
