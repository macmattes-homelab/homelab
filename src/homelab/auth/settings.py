from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_db: sqlite3.Connection | None = None


def _get_database_path() -> Path:
    path_str = os.environ.get("HOMELAB_AUTH_DATABASE_PATH", "/app/data/auth.db")
    return Path(path_str)


def _ensure_data_dir() -> None:
    db_path = _get_database_path()
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        fallback = Path(tempfile.mkdtemp()) / "auth.db"
        os.environ["HOMELAB_AUTH_DATABASE_PATH"] = str(fallback)
        fallback.parent.mkdir(parents=True, exist_ok=True)
        logger.warning("Auth DB: Permission denied on %s, falling back to %s", db_path.parent, fallback.parent)


def get_connection() -> sqlite3.Connection:
    global _db
    if _db is None:
        _ensure_data_dir()
        _db = sqlite3.connect(str(_get_database_path()), check_same_thread=False)
        _db.row_factory = sqlite3.Row
    return _db


def close_db() -> None:
    global _db
    if _db is not None:
        _db.close()
        _db = None


@contextmanager
def _cursor():
    conn = get_connection()
    cursor = conn.cursor()
    try:
        yield cursor
    finally:
        cursor.close()


def init_db() -> None:
    _ensure_data_dir()
    db_path = _get_database_path()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                email TEXT NOT NULL DEFAULT '',
                groups TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            )
        """)
        conn.commit()
        logger.info("Auth-DB initialisiert: %s", db_path)
    finally:
        conn.close()


def upsert_user(username: str, email: str = "", groups: list[str] | None = None) -> None:
    if not username:
        return
    if groups is None:
        groups = []
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO users (username, email, groups, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(username) DO UPDATE SET
            email = excluded.email,
            groups = excluded.groups,
            updated_at = excluded.updated_at
        """,
        (username, email, json.dumps(groups), datetime.now(UTC).isoformat()),
    )
    conn.commit()


def delete_user(username: str) -> None:
    if not username:
        return
    conn = get_connection()
    conn.execute("DELETE FROM users WHERE username = ?", (username,))
    conn.commit()


def clear_all() -> None:
    conn = get_connection()
    conn.execute("DELETE FROM users")
    conn.commit()
