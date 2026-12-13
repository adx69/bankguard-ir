"""Read models and analyst decisions shared by the CLI, the web app and the evidence pack."""

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Literal

from .core import timeutil
from .core.db import event_from_row
from .core.models import Event

DecisionAction = Literal["approve", "override", "request_more_evidence"]
ACTIONS: dict[str, str] = {
    "approve": "Approve the drafted response",
    "override": "Override the outcome",
    "request_more_evidence": "Request more evidence",
}
OUTCOMES = ("unauthorized_use", "legitimate_device_change", "processing_error", "inconclusive")
SORTS = {"score": "score DESC, incident_id", "time": "first_at DESC, incident_id", "amount": "amount_paise DESC, score DESC"}
LATE_MINUTES = 60


@dataclass
class QueueFilter:
    disputed: bool = False
    rule: str | None = None
    min_score: float = 0.0
    sort: str = "score"
    limit: int = 200


@dataclass
class TimelineRow:
    event: Event
    shown_at: str
    late_minutes: float | None
    in_alerts: bool


@dataclass
class Incident:
    row: sqlite3.Row
    score: dict
    rule_ids: list[str]
    user_ids: list[str]
    timeline: list[TimelineRow]
    links: list[dict]
    groups: list[dict]
    entities: dict[str, list[str]] = field(default_factory=dict)

    @property
    def incident_id(self) -> str:
        return self.row["incident_id"]

    @property
    def disputed_payments(self) -> list[str]:
        return self.score.get("disputed_payments", [])


def queue(conn: sqlite3.Connection, f: QueueFilter) -> list[sqlite3.Row]:
    where, params = ["score >= ?"], [f.min_score]
    if f.disputed:
        where.append("disputed = 1")
    if f.rule:
        where.append("EXISTS (SELECT 1 FROM json_each(incidents.rule_ids) WHERE value = ?)")
        params.append(f.rule)
    order = SORTS.get(f.sort, SORTS["score"])
    sql = f"SELECT * FROM incidents WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?"  # noqa: S608
    return conn.execute(sql, [*params, f.limit]).fetchall()


def rule_ids(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT rule_id FROM alert_groups ORDER BY rule_id")]


def events_by_id(conn: sqlite3.Connection, event_ids: list[str]) -> dict[str, Event]:
    found: dict[str, Event] = {}
    for i in range(0, len(event_ids), 500):
        part = event_ids[i:i + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(f"SELECT * FROM events WHERE event_id IN ({marks})", part):  # noqa: S608
            found[r["event_id"]] = event_from_row(r)
    return found


def raw_record(conn: sqlite3.Connection, event: Event) -> dict | None:
    row = conn.execute("SELECT * FROM raw_records WHERE source=? AND source_record_id=?",
                       (event.source.value, event.source_record_id)).fetchone()
    return dict(row) if row else None


def load_incident(conn: sqlite3.Connection, incident_id: str) -> Incident:
    row = conn.execute("SELECT * FROM incidents WHERE incident_id=?", (incident_id,)).fetchone()
    if row is None:
        raise LookupError(f"No incident {incident_id}")
    score = json.loads(row["score_body"])
    alerting = {e for g in conn.execute("SELECT body FROM alert_groups WHERE incident_id=?", (incident_id,))
                for e in json.loads(g["body"])["event_ids"]}
    events = events_by_id(conn, score["event_ids"])
    ordered = sorted(events.values(), key=lambda e: (e.occurred_at, e.event_id))
    timeline = []
    for e in ordered:
        delay = timeutil.minutes_between(e.occurred_at, e.ingested_at)
        timeline.append(TimelineRow(e, timeutil.show(e.occurred_at, e.source_tz),
                                    delay if delay >= LATE_MINUTES else None, e.event_id in alerting))
    links = []
    for r in conn.execute("SELECT * FROM links WHERE a_incident=? OR b_incident=? ORDER BY status, weight DESC",
                          (incident_id, incident_id)):
        other = r["b_incident"] if r["a_incident"] == incident_id else r["a_incident"]
        links.append({**dict(r), "other_incident": None if other == incident_id else other,
                      "reasons": json.loads(r["reasons"])})
    groups = [json.loads(g["body"]) | {"incident_id": incident_id}
              for g in conn.execute("SELECT body FROM alert_groups WHERE incident_id=? ORDER BY first_at", (incident_id,))]
    entities: dict[str, list[str]] = {}
    for key, attr in (("customers", "user_id"), ("sessions", "session_id"), ("devices", "device_id"),
                      ("addresses", "ip"), ("payments", "payment_id"), ("orders", "order_id"), ("payees", "payee_id")):
        entities[key] = sorted({getattr(e, attr) for e in ordered if getattr(e, attr)})
    return Incident(row=row, score=score, rule_ids=json.loads(row["rule_ids"]), user_ids=json.loads(row["user_ids"]),
                    timeline=timeline, links=links, groups=groups, entities=entities)


# --- analyst decisions: append-only; they never change a run or an event -------------------------------------
@dataclass
class Decision:
    decision_id: int
    incident_id: str
    run_id: str | None
    action: str
    outcome: str | None
    reason: str
    analyst: str
    decided_at: str

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def record_decision(conn: sqlite3.Connection, incident_id: str, run_id: str | None, action: str, reason: str,
                    analyst: str, outcome: str | None = None) -> Decision:
    reason, analyst = reason.strip(), analyst.strip()
    if action not in ACTIONS:
        raise ValueError(f"Unknown action {action!r}")
    if not reason:
        raise ValueError("A reason is required for every decision")
    if len(reason) > 2000 or len(analyst) > 80:
        raise ValueError("Reason or analyst name is too long")
    if not analyst:
        raise ValueError("Enter the analyst's name")
    if action == "override":
        if outcome not in OUTCOMES:
            raise ValueError("An override needs the outcome the analyst chose")
    else:
        outcome = None
    if conn.execute("SELECT 1 FROM incidents WHERE incident_id=?", (incident_id,)).fetchone() is None:
        raise LookupError(f"No incident {incident_id}")
    if run_id is not None:
        owner = conn.execute("SELECT incident_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if owner is None or owner["incident_id"] != incident_id:
            raise ValueError("That run does not belong to this incident")
    at = timeutil.now_utc()
    cur = conn.execute(
        "INSERT INTO decisions (incident_id, run_id, action, outcome, reason, analyst, decided_at) VALUES (?,?,?,?,?,?,?)",
        (incident_id, run_id, action, outcome, reason, analyst, at))
    return Decision(cur.lastrowid, incident_id, run_id, action, outcome, reason, analyst, at)


def decisions(conn: sqlite3.Connection, incident_id: str) -> list[Decision]:
    rows = conn.execute("SELECT * FROM decisions WHERE incident_id=? ORDER BY decision_id", (incident_id,))
    return [Decision(**dict(r)) for r in rows]
