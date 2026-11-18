"""SQLite storage. Timestamps are stored as UTC epoch seconds."""

import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    id              INTEGER PRIMARY KEY,
    ts              INTEGER NOT NULL,          -- UTC epoch seconds
    ok              INTEGER NOT NULL,          -- 1 = success, 0 = failed run (drawn as a gap)
    download_mbps   REAL,
    upload_mbps     REAL,
    ping_ms         REAL,
    jitter_ms       REAL,
    packet_loss     REAL,
    server_id       INTEGER,
    server_name     TEXT,
    server_location TEXT,
    isp             TEXT,
    result_url      TEXT,
    error           TEXT
);
CREATE INDEX IF NOT EXISTS idx_results_ts ON results(ts);
"""

COLUMNS = (
    "ts",
    "ok",
    "download_mbps",
    "upload_mbps",
    "ping_ms",
    "jitter_ms",
    "packet_loss",
    "server_id",
    "server_name",
    "server_location",
    "isp",
    "result_url",
    "error",
)


def connect(path: str) -> sqlite3.Connection:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(SCHEMA)
    return conn


def insert_result(conn: sqlite3.Connection, result: dict) -> None:
    values = [result.get(c) for c in COLUMNS]
    conn.execute(
        f"INSERT INTO results ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
        values,
    )
    conn.commit()


def purge_older_than(
    conn: sqlite3.Connection, days: int, now: float | None = None
) -> int:
    cutoff = int((now if now is not None else time.time()) - days * 86400)
    cur = conn.execute("DELETE FROM results WHERE ts < ?", (cutoff,))
    conn.commit()
    return cur.rowcount


def rows_between(
    conn: sqlite3.Connection, start_ts: int, end_ts: int
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM results WHERE ts >= ? AND ts < ? ORDER BY ts", (start_ts, end_ts)
    ).fetchall()


def recent(
    conn: sqlite3.Connection, limit: int = 24, offset: int = 0
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM results ORDER BY ts DESC LIMIT ? OFFSET ?", (limit, offset)
    ).fetchall()
