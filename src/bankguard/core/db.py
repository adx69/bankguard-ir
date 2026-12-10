"""SQLite schema and connections."""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .models import Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imports (
  import_id INTEGER PRIMARY KEY, source TEXT NOT NULL, label TEXT NOT NULL, imported_at TEXT NOT NULL,
  lines INTEGER NOT NULL, accepted INTEGER NOT NULL, duplicates INTEGER NOT NULL, quarantined INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS raw_records (
  raw_id TEXT PRIMARY KEY, source TEXT NOT NULL, source_record_id TEXT NOT NULL, label TEXT NOT NULL,
  line_no INTEGER NOT NULL, content TEXT NOT NULL, sha256 TEXT NOT NULL, import_id INTEGER NOT NULL,
  UNIQUE (source, source_record_id));
CREATE TABLE IF NOT EXISTS quarantine (
  quarantine_id TEXT PRIMARY KEY, source TEXT NOT NULL, label TEXT NOT NULL, line_no INTEGER NOT NULL,
  content TEXT NOT NULL, reason_code TEXT NOT NULL, reason TEXT NOT NULL, import_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY, source TEXT NOT NULL, source_record_id TEXT NOT NULL, type TEXT NOT NULL,
  occurred_at TEXT NOT NULL, ingested_at TEXT NOT NULL, source_tz TEXT NOT NULL, user_id TEXT NOT NULL,
  session_id TEXT, device_id TEXT, ip TEXT, host TEXT, payment_id TEXT, order_id TEXT, payee_id TEXT,
  amount_paise INTEGER, attrs TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ev_user ON events (user_id, occurred_at);
CREATE INDEX IF NOT EXISTS ev_session ON events (session_id);
CREATE INDEX IF NOT EXISTS ev_device ON events (device_id, occurred_at);
CREATE INDEX IF NOT EXISTS ev_payment ON events (payment_id);
CREATE INDEX IF NOT EXISTS ev_order ON events (order_id);
CREATE INDEX IF NOT EXISTS ev_payee ON events (payee_id, occurred_at);

-- Derived tables: rebuilt from events by the pipeline.
CREATE TABLE IF NOT EXISTS alerts (
  alert_id TEXT PRIMARY KEY, group_id TEXT NOT NULL, rule_id TEXT NOT NULL, occurred_at TEXT NOT NULL,
  user_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS al_group ON alerts (group_id);
CREATE TABLE IF NOT EXISTS alert_groups (
  group_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, rule_id TEXT NOT NULL, first_at TEXT NOT NULL,
  body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ag_incident ON alert_groups (incident_id);
CREATE TABLE IF NOT EXISTS links (
  link_id TEXT PRIMARY KEY, a_group TEXT NOT NULL, b_group TEXT NOT NULL, a_incident TEXT NOT NULL,
  b_incident TEXT NOT NULL, weight REAL NOT NULL, status TEXT NOT NULL, reasons TEXT NOT NULL,
  blocked_by TEXT);
CREATE INDEX IF NOT EXISTS ln_a ON links (a_incident);
CREATE INDEX IF NOT EXISTS ln_b ON links (b_incident);
CREATE TABLE IF NOT EXISTS incidents (
  incident_id TEXT PRIMARY KEY, title TEXT NOT NULL, first_at TEXT NOT NULL, last_at TEXT NOT NULL,
  user_ids TEXT NOT NULL, payment_id TEXT, amount_paise INTEGER, disputed INTEGER NOT NULL,
  score REAL NOT NULL, score_body TEXT NOT NULL, rule_ids TEXT NOT NULL, alert_count INTEGER NOT NULL);

-- Append-only history: never touched by a rebuild.
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, ordinal INTEGER NOT NULL, parent_run_id TEXT,
  created_at TEXT NOT NULL, mode_requested TEXT NOT NULL, mode_actual TEXT NOT NULL, outcome TEXT NOT NULL,
  body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS rn_incident ON runs (incident_id, ordinal);
CREATE TABLE IF NOT EXISTS decisions (
  decision_id INTEGER PRIMARY KEY, incident_id TEXT NOT NULL, run_id TEXT, action TEXT NOT NULL,
  outcome TEXT, reason TEXT NOT NULL, analyst TEXT NOT NULL, decided_at TEXT NOT NULL);
"""

EVENT_COLUMNS = (
    "event_id", "source", "source_record_id", "type", "occurred_at", "ingested_at", "source_tz", "user_id",
    "session_id", "device_id", "ip", "host", "payment_id", "order_id", "payee_id", "amount_paise",
)


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Used by investigation tools. SQLite itself refuses writes on this connection."""
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


@contextmanager
def session(path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def event_from_row(row: sqlite3.Row) -> Event:
    data = {key: row[key] for key in EVENT_COLUMNS}
    return Event(**data, attrs=json.loads(row["attrs"]))


def insert_events(conn: sqlite3.Connection, events: Iterable[Event]) -> None:
    marks = ",".join("?" * (len(EVENT_COLUMNS) + 1))
    conn.executemany(
        f"INSERT INTO events ({','.join(EVENT_COLUMNS)},attrs) VALUES ({marks})",  # noqa: S608
        [
            (*(getattr(e, c) for c in EVENT_COLUMNS), json.dumps(e.attrs, sort_keys=True))
            for e in events
        ],
    )


def all_events(conn: sqlite3.Connection) -> list[Event]:
    rows = conn.execute("SELECT * FROM events ORDER BY ingested_at, occurred_at, event_id")
    return [event_from_row(r) for r in rows]


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)
    )
