"""
state_sync.py - SQLite State Validation, Fingerprinting, Backup & Merge Helper
-------------------------------------------------------------------------------
Supports durable SQLite persistence across ephemeral GitHub Actions runs using
a dedicated `state` branch while avoiding unnecessary timestamp-only commits.

Key Guarantees:
- Read-only inspection (`mode=ro`) for validation and fingerprinting.
- SHA-256 fingerprint excludes `last_checked` and `updated_at` timestamps.
- Safe online backup/restore via SQLite's built-in backup API.
- Refuses missing, zero-byte, corrupt, or unexpectedly empty databases.
- Conflict-safe merge preserving sent notices and bot_state records.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _connect_readonly(db_path: str) -> sqlite3.Connection:
    """Opens an existing SQLite database strictly in read-only mode."""
    abs_path = Path(db_path).resolve()
    if not abs_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    if abs_path.stat().st_size == 0:
        raise ValueError(f"Database file is empty (0 bytes): {db_path}")
    uri = f"{abs_path.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _get_table_names(conn: sqlite3.Connection) -> List[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    return [row["name"] for row in rows]


def _read_meaningful_state(conn: sqlite3.Connection) -> Dict[str, Any]:
    """
    Extracts canonical database state excluding volatile check timestamps:
    - notices: all columns except `last_checked`, sorted by `notice_id`.
    - bot_state: all columns except `updated_at`, sorted by `key`.
    """
    tables = _get_table_names(conn)
    if "notices" not in tables:
        raise ValueError("Required table 'notices' is missing from database.")

    notice_cols = [
        row["name"]
        for row in conn.execute("PRAGMA table_info(notices)").fetchall()
        if row["name"] != "last_checked"
    ]
    if "notice_id" not in notice_cols:
        raise ValueError("Required column 'notice_id' is missing from 'notices' table.")

    col_sql = ", ".join(f'"{c}"' for c in notice_cols)
    notice_rows = [
        dict(row)
        for row in conn.execute(
            f"SELECT {col_sql} FROM notices ORDER BY notice_id ASC"
        ).fetchall()
    ]

    bot_state_rows: List[Dict[str, Any]] = []
    if "bot_state" in tables:
        state_cols = [
            row["name"]
            for row in conn.execute("PRAGMA table_info(bot_state)").fetchall()
            if row["name"] != "updated_at"
        ]
        state_col_sql = ", ".join(f'"{c}"' for c in state_cols)
        bot_state_rows = [
            dict(row)
            for row in conn.execute(
                f"SELECT {state_col_sql} FROM bot_state ORDER BY key ASC"
            ).fetchall()
        ]

    return {"notices": notice_rows, "bot_state": bot_state_rows}


def compute_state_fingerprint(db_path: str) -> str:
    """
    Computes a deterministic SHA-256 fingerprint of meaningful database state.
    Excludes `last_checked` and `updated_at` so unchanged polling runs do not
    trigger unnecessary Git commits.
    """
    conn = _connect_readonly(db_path)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"SQLite integrity check failed: {integrity}")
        payload = _read_meaningful_state(conn)
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Database appears corrupted or unreadable: {exc}") from exc
    finally:
        conn.close()

    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_database(
    db_path: str,
    min_notices: int = 1,
    require_status_message_id: bool = False,
) -> Dict[str, Any]:
    """
    Validates that the SQLite database exists, passes integrity check, contains
    at least `min_notices` rows, and optionally has a valid numeric status_message_id.
    """
    conn = _connect_readonly(db_path)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"SQLite integrity check failed: {integrity}")

        tables = _get_table_names(conn)
        if "notices" not in tables:
            raise ValueError("Required table 'notices' is missing.")

        notices_count = conn.execute("SELECT COUNT(*) FROM notices").fetchone()[0]
        distinct_ids = conn.execute("SELECT COUNT(DISTINCT notice_id) FROM notices").fetchone()[0]
        sent_count = conn.execute(
            "SELECT COUNT(*) FROM notices WHERE notification_status = 'sent'"
        ).fetchone()[0]

        if notices_count < min_notices:
            raise ValueError(
                f"Database has only {notices_count} notice(s); expected at least {min_notices}. "
                "Refusing to run against an empty or truncated database."
            )

        status_message_id: Optional[str] = None
        if "bot_state" in tables:
            row = conn.execute(
                "SELECT value FROM bot_state WHERE key = 'status_message_id'"
            ).fetchone()
            if row is not None:
                status_message_id = str(row["value"]).strip()

        has_valid_status_id = bool(status_message_id and status_message_id.isdigit())
        if require_status_message_id and not has_valid_status_id:
            raise ValueError(
                "Required bot_state entry 'status_message_id' is missing or not numeric."
            )

        payload = _read_meaningful_state(conn)
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        return {
            "notices_count": notices_count,
            "distinct_notice_ids": distinct_ids,
            "sent_count": sent_count,
            "has_status_message_id": has_valid_status_id,
            "status_message_id": status_message_id,
            "fingerprint": fingerprint,
        }
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Database appears corrupted or unreadable: {exc}") from exc
    finally:
        conn.close()


def backup_database(src_path: str, dest_path: str) -> str:
    """Creates a consistent snapshot of `src_path` at `dest_path` using SQLite backup API."""
    src_conn = _connect_readonly(src_path)
    dest_file = Path(dest_path)
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = dest_file.with_suffix(dest_file.suffix + ".tmp")

    try:
        if tmp_file.exists():
            tmp_file.unlink()
        dst_conn = sqlite3.connect(str(tmp_file))
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
        os.replace(tmp_file, dest_file)
    finally:
        src_conn.close()
        if tmp_file.exists():
            tmp_file.unlink()

    return str(dest_file)


def restore_database(backup_path: str, target_path: str, min_notices: int = 1) -> Dict[str, Any]:
    """Validates `backup_path` and restores it atomically to `target_path`."""
    stats = validate_database(backup_path, min_notices=min_notices)
    backup_database(backup_path, target_path)
    return stats


def merge_database_state(target_db_path: str, source_db_path: str) -> None:
    """
    Merges rows from `source_db_path` (local updated run) into `target_db_path`
    (newer remote state fetched during a push conflict) without dropping any
    remote notices or downgrading already-'sent' statuses.
    """
    validate_database(target_db_path, min_notices=0)
    validate_database(source_db_path, min_notices=0)

    src_conn = _connect_readonly(source_db_path)
    dst_conn = sqlite3.connect(target_db_path)
    dst_conn.row_factory = sqlite3.Row

    try:
        dst_conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        src_tables = _get_table_names(src_conn)
        src_notices = src_conn.execute("SELECT * FROM notices").fetchall()
        for row in src_notices:
            r = dict(row)
            existing = dst_conn.execute(
                "SELECT * FROM notices WHERE notice_id = ?", (r["notice_id"],)
            ).fetchone()
            if existing is None:
                dst_conn.execute(
                    """
                    INSERT INTO notices (
                        notice_id, title, publication_date, official_url,
                        document_url, source_page_url, category, content_hash,
                        notification_status, first_seen, last_checked
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["notice_id"],
                        r["title"],
                        r.get("publication_date"),
                        r["official_url"],
                        r.get("document_url"),
                        r.get("source_page_url"),
                        r.get("category", "Unclassified"),
                        r["content_hash"],
                        r["notification_status"],
                        r.get("first_seen"),
                        r.get("last_checked"),
                    ),
                )
            else:
                ex = dict(existing)
                # Never downgrade 'sent' back to 'pending' or 'baseline' on the same content hash
                if ex["content_hash"] == r["content_hash"]:
                    if ex["notification_status"] != "sent" and r["notification_status"] == "sent":
                        dst_conn.execute(
                            """
                            UPDATE notices
                            SET notification_status = 'sent', last_checked = ?
                            WHERE notice_id = ?
                            """,
                            (r.get("last_checked"), r["notice_id"]),
                        )

        if "bot_state" in src_tables:
            src_states = src_conn.execute("SELECT key, value, updated_at FROM bot_state").fetchall()
            for row in src_states:
                existing_state = dst_conn.execute(
                    "SELECT value FROM bot_state WHERE key = ?", (row["key"],)
                ).fetchone()
                if existing_state is None:
                    dst_conn.execute(
                        "INSERT INTO bot_state (key, value, updated_at) VALUES (?, ?, ?)",
                        (row["key"], row["value"], row["updated_at"]),
                    )

        dst_conn.commit()
    except Exception:
        dst_conn.rollback()
        raise
    finally:
        src_conn.close()
        dst_conn.close()


def _write_github_output(name: str, value: str) -> None:
    output_file = os.getenv("GITHUB_OUTPUT")
    if output_file:
        with open(output_file, "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="SQLite state validation and sync helper")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_val = subparsers.add_parser("validate", help="Validate DB integrity and minimum notice count")
    p_val.add_argument("--db", required=True)
    p_val.add_argument("--min-notices", type=int, default=1)
    p_val.add_argument("--require-status-id", action="store_true")

    p_fp = subparsers.add_parser("fingerprint", help="Print SHA-256 hash of meaningful DB state")
    p_fp.add_argument("--db", required=True)

    p_bk = subparsers.add_parser("backup", help="Create consistent SQLite backup")
    p_bk.add_argument("--src", required=True)
    p_bk.add_argument("--dest", required=True)

    p_rs = subparsers.add_parser("restore", help="Validate and restore SQLite backup")
    p_rs.add_argument("--src", required=True)
    p_rs.add_argument("--dest", required=True)
    p_rs.add_argument("--min-notices", type=int, default=1)

    p_mg = subparsers.add_parser("merge", help="Merge source DB updates into target DB safely")
    p_mg.add_argument("--target", required=True)
    p_mg.add_argument("--source", required=True)

    args = parser.parse_args()

    try:
        if args.command == "validate":
            stats = validate_database(
                args.db,
                min_notices=args.min_notices,
                require_status_message_id=args.require_status_id,
            )
            _write_github_output("fingerprint", stats["fingerprint"])
            _write_github_output("notices_count", str(stats["notices_count"]))
            print(
                f"Validated DB: {stats['notices_count']} notices "
                f"({stats['sent_count']} sent), "
                f"status_message_id_present={stats['has_status_message_id']}, "
                f"fingerprint={stats['fingerprint']}"
            )
        elif args.command == "fingerprint":
            fp = compute_state_fingerprint(args.db)
            _write_github_output("fingerprint", fp)
            print(fp)
        elif args.command == "backup":
            out = backup_database(args.src, args.dest)
            print(f"Backup created: {out}")
        elif args.command == "restore":
            stats = restore_database(args.src, args.dest, min_notices=args.min_notices)
            print(f"Restored DB: {stats['notices_count']} notices")
        elif args.command == "merge":
            merge_database_state(args.target, args.source)
            print(f"Merged updates from '{args.source}' into '{args.target}'.")
    except Exception as exc:
        print(f"[State Sync Error] {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
