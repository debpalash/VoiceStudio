"""Saved voices and projects stay readable when the disk is full.

SQLite deletes its ``-wal`` and ``-shm`` files with the last connection and
creates them for the next one. Every request opened its own, so on a full disk
even listing voices failed with "unable to open database file", and nothing said
that the disk was full.

App modules are resolved per test: other suites reload them.
"""
from __future__ import annotations

import importlib
import os
import sqlite3

import pytest


@pytest.fixture
def db(tmp_path, monkeypatch):
    module = importlib.import_module("core.db")
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setattr(module, "DB_PATH", str(folder / "omnivoice.db"))
    module.init_db()
    yield module
    module.release_open()


def _names(module):
    with module.db_conn() as conn:
        return [row["name"] for row in conn.execute("SELECT name FROM voice_profiles")]


def _files(module):
    return {suffix for suffix in ("-wal", "-shm") if os.path.exists(module.DB_PATH + suffix)}


def test_the_helper_files_outlive_each_request_until_shutdown(db):
    assert _names(db) == []
    assert _files(db) == set()
    db.hold_open()
    assert _names(db) == []
    assert _files(db) == {"-wal", "-shm"}
    db.release_open()
    assert _files(db) == set()
    db.release_open()  # A startup that never got this far releases too.


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                    reason="needs a folder that refuses new files")
def test_voices_are_listed_when_no_new_file_can_be_created(db):
    with db.db_conn() as conn:
        conn.execute("INSERT INTO voice_profiles (id, name) VALUES ('v1', 'Ada')")
    folder = os.path.dirname(db.DB_PATH)
    os.chmod(folder, 0o555)
    try:
        with pytest.raises(sqlite3.OperationalError):
            _names(db)
    finally:
        os.chmod(folder, 0o755)
    db.hold_open()
    os.chmod(folder, 0o555)
    try:
        assert _names(db) == ["Ada"]
    finally:
        os.chmod(folder, 0o755)


def test_the_held_connection_blocks_neither_writes_nor_checkpoints(db):
    db.hold_open()
    with db.db_conn() as conn:
        conn.execute("INSERT INTO voice_profiles (id, name) VALUES ('v1', 'Ada')")
    with db.db_conn() as conn:
        busy, *_ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    assert busy == 0
    assert _names(db) == ["Ada"]


def test_the_running_app_holds_the_database_open_and_lets_go(tmp_path):
    from fastapi.testclient import TestClient

    main = importlib.import_module("main")
    module = importlib.import_module("core.db")
    with TestClient(main.app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/profiles").status_code == 200
        assert _files(module) == {"-wal", "-shm"}
    assert module._held_open is None


def test_a_full_database_disk_is_named(tmp_path):
    failure = importlib.import_module("core.failure")
    conn = sqlite3.connect(tmp_path / "small.db")
    try:
        conn.execute("CREATE TABLE t (x BLOB)")
        conn.execute("PRAGMA max_page_count=3")  # SQLite answers as on a full disk.
        with pytest.raises(sqlite3.OperationalError) as error:
            conn.execute("INSERT INTO t VALUES (zeroblob(100000))")
    finally:
        conn.close()
    assert failure.classify(error.value) == "DISK_FULL"
