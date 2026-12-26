"""
database.py - SQLite Database Storage & Notice Detection Module
---------------------------------------------------------------
This module manages the local SQLite database for the SSC AI Notification Bot.

Key Responsibilities:
1. Schema Management: Creates and manages the 'notices' table with stable identifiers.
2. Deduplication: Ensures notices already seen are never duplicated.
3. Update Detection: Compares content fingerprints (hashes) to detect when an existing
   notice has been updated or amended, without treating it as a completely new notice.
4. Baseline Establishing: On the very first run, records historical notices as 'baseline'
   so that the user is not flooded with dozens of old notifications.
5. Transaction Safety: Guarantees ACID compliance with commit on success and rollback on error.
"""

import os
import sqlite3
import hashlib
from contextlib import contextmanager
from typing import Optional, List, Dict, Any, Generator, Tuple

# Ensure UTF-8 output encoding on Windows consoles
import sys
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config

DEFAULT_DB_PATH = config.DATABASE_PATH


@contextmanager
def get_connection(db_path: str = DEFAULT_DB_PATH) -> Generator[sqlite3.Connection, None, None]:
    """
    Context manager yielding an SQLite connection with transaction management.
    - Creates missing parent directories automatically (e.g. /var/data/notices.db).
    - Automatically commits changes if the block succeeds.
    - Automatically rolls back changes if an exception occurs.
    - Always closes the connection in the finally block (prevents Windows file lock errors).
    """
    if db_path and db_path != ":memory:" and not str(db_path).startswith("file:"):
        parent_dir = os.path.dirname(os.path.abspath(db_path))
        if parent_dir and not os.path.exists(parent_dir):
            os.makedirs(parent_dir, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row  # Enables column access by name (dict-like)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def compute_notice_id(official_url: str, document_url: Optional[str] = None) -> str:
    """
    Generates a deterministic, stable unique identifier for a notice.
    Uses official_url as the primary stable locator, falling back to document_url.
    Returns a clean 16-character hexadecimal hash.
    """
    primary = (official_url or document_url or "").strip().lower()
    return hashlib.sha256(primary.encode("utf-8")).hexdigest()[:16]


def compute_content_hash(
    title: str,
    document_url: Optional[str] = None,
    publication_date: Optional[str] = None,
    document_size: Optional[str] = None
) -> str:
    """
    Computes a SHA-256 fingerprint of the notice's actual content.
    If SSC updates the title, attaches a revised PDF, alters the date, or changes
    the document filesize, this fingerprint will change while the notice_id remains the same.
    """
    raw_payload = f"{(title or '').strip()}|{(document_url or '').strip()}|{(publication_date or '').strip()}|{(document_size or '').strip()}"
    return hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    """
    Initializes the SQLite database and creates the 'notices' table and indexes
    if they do not already exist.

    Table Schema:
      - id: Auto-increment primary key
      - notice_id: Stable unique string identifier (indexed)
      - title: Notice headline text
      - publication_date: Extracted or displayed publication date
      - official_url: URL to the notice page on ssc.gov.in
      - document_url: Direct link to official PDF attachment if present
      - source_page_url: The page where notice was scraped from
      - category: Classification tag (e.g., 'Result', 'Admit Card')
      - content_hash: SHA-256 fingerprint for change detection
      - notification_status: 'baseline', 'pending', 'sent', or 'update_pending'
      - first_seen: Timestamp when first detected
      - last_checked: Timestamp of the latest check cycle
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS notices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                notice_id TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                publication_date TEXT,
                official_url TEXT NOT NULL,
                document_url TEXT,
                source_page_url TEXT,
                category TEXT DEFAULT 'Unclassified',
                content_hash TEXT NOT NULL,
                notification_status TEXT NOT NULL DEFAULT 'pending',
                first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_checked TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Create indexes for fast lookup and query performance
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notices_notice_id ON notices(notice_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notices_official_url ON notices(official_url)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notices_status ON notices(notification_status)")

        # Key-value state table (persists status_message_id across restarts)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

    print(f"[Database] Initialized schema successfully at '{db_path}'.")


def get_state(key: str, db_path: str = DEFAULT_DB_PATH) -> Optional[str]:
    """Retrieves a persisted string value from the 'bot_state' table."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM bot_state WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row["value"] if row else None


def set_state(key: str, value: str, db_path: str = DEFAULT_DB_PATH) -> None:
    """Stores or updates a persisted string value in the 'bot_state' table."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO bot_state (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = CURRENT_TIMESTAMP
        """, (key, str(value)))


def is_database_empty(db_path: str = DEFAULT_DB_PATH) -> bool:
    """
    Checks if the 'notices' table contains any records.
    Returns True if empty, False if at least one notice exists.
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS count FROM notices")
        row = cursor.fetchone()
        return row["count"] == 0


def get_notice_by_id(notice_id: str, db_path: str = DEFAULT_DB_PATH) -> Optional[Dict[str, Any]]:
    """
    Retrieves a single notice by its stable notice_id.
    Returns dictionary of fields or None if not found.
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM notices WHERE notice_id = ?", (notice_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_notice_by_url(url: str, db_path: str = DEFAULT_DB_PATH) -> Optional[Dict[str, Any]]:
    """
    Retrieves a notice by either its official_url or document_url.
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM notices 
            WHERE official_url = ? OR document_url = ?
            LIMIT 1
        """, (url, url))
        row = cursor.fetchone()
        return dict(row) if row else None


def is_notice_seen(url_or_id: str, db_path: str = DEFAULT_DB_PATH) -> bool:
    """
    Checks if a notice is already present in the database by ID or URL.
    Maintains backward compatibility with earlier project code.
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 1 FROM notices 
            WHERE notice_id = ? OR official_url = ? OR document_url = ?
            LIMIT 1
        """, (url_or_id, url_or_id, url_or_id))
        return cursor.fetchone() is not None


def get_all_notices(db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    """
    Retrieves all notices currently stored in the database, sorted newest first.
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM notices ORDER BY id DESC")
        rows = cursor.fetchall()
        return [dict(r) for r in rows]


def get_pending_notifications(db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    """
    Retrieves all notices that require Telegram alerts:
    - 'pending': Brand new notice
    - 'update_pending': Existing notice with changed content
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM notices 
            WHERE notification_status IN ('pending', 'update_pending')
            ORDER BY id ASC
        """)
        rows = cursor.fetchall()
        return [dict(r) for r in rows]


def mark_as_notified(notice_identifier: Any, status: str = "sent", db_path: str = DEFAULT_DB_PATH) -> None:
    """
    Updates the notification_status of a notice.
    Accepts either an integer primary key (id) or string notice_id.
    """
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        if isinstance(notice_identifier, int) or str(notice_identifier).isdigit():
            cursor.execute("""
                UPDATE notices 
                SET notification_status = ?, last_checked = CURRENT_TIMESTAMP 
                WHERE id = ?
            """, (status, int(notice_identifier)))
        else:
            cursor.execute("""
                UPDATE notices 
                SET notification_status = ?, last_checked = CURRENT_TIMESTAMP 
                WHERE notice_id = ?
            """, (status, str(notice_identifier)))


def save_notice(
    title: str,
    link: str,
    published_date: Optional[str] = None,
    category: Optional[str] = "Unclassified",
    document_url: Optional[str] = None,
    source_page_url: Optional[str] = None,
    notification_status: str = "pending",
    db_path: str = DEFAULT_DB_PATH
) -> int:
    """
    Inserts a single notice into the database using parameterized queries.
    Returns the newly created row ID.
    Maintains backward compatibility with earlier project code.
    """
    notice_id = compute_notice_id(link, document_url)
    content_hash = compute_content_hash(title, document_url, published_date)

    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO notices (
                notice_id, title, publication_date, official_url,
                document_url, source_page_url, category, content_hash, notification_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            notice_id, title, published_date, link,
            document_url, source_page_url, category, content_hash, notification_status
        ))
        return cursor.lastrowid


def process_notices(
    scraped_notices: List[Dict[str, Any]],
    db_path: str = DEFAULT_DB_PATH,
    force_baseline: bool = False
) -> Dict[str, Any]:
    """
    The core detection engine:
    1. Checks if the database is empty (establishing baseline if first run).
    2. Identifies:
       - 'new': Completely new notice never recorded before.
       - 'updated': Notice exists, but title, PDF, or date changed.
       - 'unchanged': Notice already recorded with identical content.
    3. Persists records to SQLite safely using parameterized SQL.

    Returns:
        Dict[str, Any]:
          {
            "is_baseline": bool,
            "new": List[Dict],
            "updated": List[Dict],
            "unchanged": List[Dict],
            "total_processed": int
          }
    """
    init_db(db_path)
    is_baseline = is_database_empty(db_path) or force_baseline

    new_notices = []
    updated_notices = []
    unchanged_notices = []

    with get_connection(db_path) as conn:
        cursor = conn.cursor()

        for notice in scraped_notices:
            title = (notice.get("title") or "").strip()
            if not title:
                continue

            pub_date = notice.get("publication_date")
            official_url = (notice.get("official_notice_url") or notice.get("link") or "").strip()
            doc_url = notice.get("document_url")
            doc_size = notice.get("document_size")
            source_url = notice.get("source_page_url") or "https://ssc.gov.in/"
            category = notice.get("category") or "Unclassified"

            notice_id = compute_notice_id(official_url, doc_url)
            content_hash = compute_content_hash(title, doc_url, pub_date, doc_size)

            # Check if this notice already exists in our database by ID or official URL
            cursor.execute("SELECT * FROM notices WHERE notice_id = ? OR official_url = ?", (notice_id, official_url))
            existing = cursor.fetchone()

            if existing is None:
                # NOTICE NOT IN DATABASE
                if is_baseline:
                    # Baseline establishment: Mark as baseline, no alert needed
                    status = "baseline"
                    cursor.execute("""
                        INSERT INTO notices (
                            notice_id, title, publication_date, official_url,
                            document_url, source_page_url, category, content_hash,
                            notification_status, first_seen, last_checked
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """, (notice_id, title, pub_date, official_url, doc_url, source_url, category, content_hash, status))
                    unchanged_notices.append({
                        "notice_id": notice_id,
                        "title": title,
                        "status": "baseline"
                    })
                else:
                    # Brand new notice detected!
                    status = "pending"
                    cursor.execute("""
                        INSERT INTO notices (
                            notice_id, title, publication_date, official_url,
                            document_url, source_page_url, category, content_hash,
                            notification_status, first_seen, last_checked
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """, (notice_id, title, pub_date, official_url, doc_url, source_url, category, content_hash, status))
                    new_notices.append({
                        "notice_id": notice_id,
                        "title": title,
                        "official_url": official_url,
                        "document_url": doc_url,
                        "publication_date": pub_date,
                        "category": category,
                        "status": "new"
                    })

            else:
                # NOTICE ALREADY EXISTS IN DATABASE - CHECK FOR UPDATES
                existing_dict = dict(existing)
                matched_id = existing_dict["notice_id"]

                if existing_dict["content_hash"] != content_hash:
                    # Content has changed! (e.g. Revised PDF, corrected date, updated title)
                    cursor.execute("""
                        UPDATE notices
                        SET title = ?,
                            publication_date = ?,
                            document_url = ?,
                            content_hash = ?,
                            notification_status = 'update_pending',
                            last_checked = CURRENT_TIMESTAMP
                        WHERE notice_id = ?
                    """, (title, pub_date, doc_url, content_hash, matched_id))
                    updated_notices.append({
                        "notice_id": matched_id,
                        "title": title,
                        "old_title": existing_dict["title"],
                        "official_url": official_url,
                        "document_url": doc_url,
                        "status": "updated"
                    })
                else:
                    # Content is identical - just update the last_checked timestamp
                    cursor.execute("""
                        UPDATE notices
                        SET last_checked = CURRENT_TIMESTAMP
                        WHERE notice_id = ?
                    """, (matched_id,))
                    unchanged_notices.append({
                        "notice_id": matched_id,
                        "title": title,
                        "status": "unchanged"
                    })

    if is_baseline:
        print(f"[Database] First run detected. Established baseline with {len(unchanged_notices)} existing notices. No alerts queued.")
    else:
        print(f"[Database] Processed {len(scraped_notices)} notices: {len(new_notices)} new, {len(updated_notices)} updated, {len(unchanged_notices)} unchanged.")

    return {
        "is_baseline": is_baseline,
        "new": new_notices,
        "updated": updated_notices,
        "unchanged": unchanged_notices,
        "total_processed": len(scraped_notices)
    }


def get_database_stats(db_path: str = DEFAULT_DB_PATH) -> Dict[str, Any]:
    """
    Returns high-level statistics for reporting and diagnostics.
    """
    init_db(db_path)
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS total FROM notices")
        total = cursor.fetchone()["total"]

        cursor.execute("SELECT notification_status, COUNT(*) AS count FROM notices GROUP BY notification_status")
        status_counts = {row["notification_status"]: row["count"] for row in cursor.fetchall()}

        return {
            "total_notices": total,
            "status_breakdown": status_counts
        }


if __name__ == "__main__":
    print("Testing database module setup directly...")
    test_db = "test_self_check.db"
    init_db(test_db)
    stats = get_database_stats(test_db)
    print(f"Stats on fresh db: {stats}")
    if os.path.exists(test_db):
        os.remove(test_db)
    print("Self-check completed successfully.")
