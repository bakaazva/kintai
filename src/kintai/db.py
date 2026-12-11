"""SQLite 接続とスキーマ。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS employees (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    clock_in    TEXT NOT NULL,
    clock_out   TEXT,
    note        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS breaks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id   INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    break_start TEXT NOT NULL,
    break_end   TEXT
);

CREATE INDEX IF NOT EXISTS idx_records_emp_in ON records(employee_id, clock_in);
CREATE INDEX IF NOT EXISTS idx_breaks_record ON breaks(record_id);
"""


def connect(path: str) -> sqlite3.Connection:
    """DB に接続し、スキーマを(なければ)作成して返す。"""
    if path != ":memory:":
        Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        path = str(Path(path).expanduser())
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn
