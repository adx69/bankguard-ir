"""Start, store and load runs. Runs are append-only."""

import json
import sqlite3
from contextlib import closing

from ..core import ids
from ..core.db import connect_readonly, event_from_row, session
from ..core.models import Event
from ..core.settings import Settings
from .agent import ModelClient, OllamaModel
from .engine import Investigation, Mode, Run
from .evidence import Answer, build_scope
from .validate import validate_run


def configured_model(settings: Settings) -> ModelClient | None:
    return OllamaModel(settings.ollama_url, settings.ollama_model) if settings.ollama_model else None


def start_run(settings: Settings, incident_id: str, *, payment: str | None = None, mode: Mode = "deterministic",
              overlay: Answer | None = None, parent: str | None = None, model: ModelClient | None = None) -> Run:
    """Evidence is read through a read-only connection; only the finished run is written."""
    with closing(connect_readonly(settings.db_path)) as conn:
        scope = build_scope(conn, incident_id, payment)
        row = conn.execute("SELECT rule_ids, score_body FROM incidents WHERE incident_id=?", (incident_id,)).fetchone()
        ordinal = conn.execute("SELECT COUNT(*) FROM runs WHERE incident_id=?", (incident_id,)).fetchone()[0] + 1
        snapshot = ids.digest(scope.as_of, *json.loads(row["score_body"])["event_ids"])
        run = Investigation(
            conn, scope, json.loads(row["rule_ids"]), ordinal=ordinal, parent_run_id=parent, mode=mode,
            run_id=ids.run_id(incident_id, ordinal, mode, overlay or "", snapshot), overlay=overlay,
            model=(model or configured_model(settings)) if mode == "local_agent" else None,
        ).run()
    with session(settings.db_path) as conn:
        conn.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)", (
            run.run_id, incident_id, ordinal, parent, run.created_at, mode, run.mode_actual, run.outcome,
            run.model_dump_json()))
    return run


def load_run(conn: sqlite3.Connection, run_id: str) -> Run:
    row = conn.execute("SELECT body FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        raise LookupError(f"No run {run_id}")
    return Run.model_validate_json(row["body"])


def list_runs(conn: sqlite3.Connection, incident_id: str) -> list[Run]:
    rows = conn.execute("SELECT body FROM runs WHERE incident_id=? ORDER BY ordinal", (incident_id,))
    return [Run.model_validate_json(r["body"]) for r in rows]


def case_events(conn: sqlite3.Connection, run: Run) -> dict[str, Event]:
    """Re-read the records a run was allowed to cite, straight from the stored events."""
    wanted = sorted({e for q in run.queries for e in q.event_ids})
    found = {e.event_id: e for e in run.replay_events}
    for i in range(0, len(wanted), 500):
        part = wanted[i:i + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(f"SELECT * FROM events WHERE event_id IN ({marks})", part):  # noqa: S608
            found[r["event_id"]] = event_from_row(r)
    return found


def recheck(conn: sqlite3.Connection, run: Run) -> list[str]:
    return validate_run(run, case_events(conn, run))
