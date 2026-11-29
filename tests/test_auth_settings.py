from __future__ import annotations

import json
import os
import tempfile

import pytest


@pytest.fixture(autouse=True)
def reset_auth_db():
    """Reset auth module state before each test."""
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["HOMELAB_AUTH_DATABASE_PATH"] = db_path

    from homelab.auth import settings as auth_settings
    auth_settings._db = None

    yield

    if "_db" in dir(auth_settings) and auth_settings._db is not None:
        auth_settings._db.close()
    auth_settings._db = None
    if "HOMELAB_AUTH_DATABASE_PATH" in os.environ:
        del os.environ["HOMELAB_AUTH_DATABASE_PATH"]


def test_upsert_user_and_retrieve(reset_auth_db):
    from homelab.auth.settings import get_connection, init_db, upsert_user

    init_db()
    upsert_user(username="testuser", email="test@example.com", groups=["admin", "users"])

    conn = get_connection()
    cursor = conn.execute("SELECT username, email, groups FROM users WHERE username = ?", ("testuser",))
    row = cursor.fetchone()
    assert row is not None
    assert row["username"] == "testuser"
    assert row["email"] == "test@example.com"
    groups = json.loads(row["groups"])
    assert groups == ["admin", "users"]


def test_upsert_user_updates_existing(reset_auth_db):
    from homelab.auth.settings import get_connection, init_db, upsert_user

    init_db()
    upsert_user(username="testuser", email="test@example.com", groups=["admin"])
    upsert_user(username="testuser", email="updated@example.com", groups=["admin", "users"])

    conn = get_connection()
    cursor = conn.execute("SELECT email, groups FROM users WHERE username = ?", ("testuser",))
    row = cursor.fetchone()
    assert row["email"] == "updated@example.com"
    groups = json.loads(row["groups"])
    assert groups == ["admin", "users"]


def test_upsert_user_empty_username_skipped(reset_auth_db):
    from homelab.auth.settings import get_connection, init_db, upsert_user

    init_db()
    upsert_user(username="", email="test@example.com", groups=["admin"])

    conn = get_connection()
    cursor = conn.execute("SELECT COUNT(*) as cnt FROM users")
    row = cursor.fetchone()
    assert row["cnt"] == 0


def test_clear_all(reset_auth_db):
    from homelab.auth.settings import clear_all, get_connection, init_db, upsert_user

    init_db()
    upsert_user(username="user1", email="user1@example.com", groups=["group1"])
    upsert_user(username="user2", email="user2@example.com", groups=["group2"])

    clear_all()

    conn = get_connection()
    cursor = conn.execute("SELECT COUNT(*) as cnt FROM users")
    row = cursor.fetchone()
    assert row["cnt"] == 0


def test_delete_user(reset_auth_db):
    from homelab.auth.settings import delete_user, get_connection, init_db, upsert_user

    init_db()
    upsert_user(username="testuser", email="test@example.com", groups=["admin"])
    delete_user("testuser")

    conn = get_connection()
    cursor = conn.execute("SELECT COUNT(*) as cnt FROM users WHERE username = ?", ("testuser",))
    row = cursor.fetchone()
    assert row["cnt"] == 0
