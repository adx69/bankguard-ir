"""Idempotent import: accept, count duplicates, or quarantine with a reason."""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic import ValidationError

from ..core import ids, timeutil
from ..core.db import insert_events
from ..core.models import Event, Source
from .adapters import ADAPTERS, BadRecord


@dataclass
class ImportResult:
    source: str
    lines: int = 0
    accepted: int = 0
    duplicates: int = 0
    quarantined: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


def parse_line(source: Source, line: str) -> Event:
    """Validate one raw line. Raises BadRecord with a stable reason code."""
    try:
        data = json.loads(line)
    except json.JSONDecodeError as exc:
        raise BadRecord("invalid_json", f"not valid JSON: {exc.msg} at column {exc.colno}") from exc
    if not isinstance(data, dict):
        raise BadRecord("invalid_json", "line is not a JSON object")
    try:
        return ADAPTERS[source].model_validate(data).to_event()
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "record"
        raise BadRecord("schema_error", f"{where}: {first['msg']}") from exc


def import_lines(conn: sqlite3.Connection, source: Source, lines: Iterable[str], label: str) -> ImportResult:
    result = ImportResult(source=source.value)
    seen = {
        row["source_record_id"]: row["sha256"]
        for row in conn.execute("SELECT source_record_id, sha256 FROM raw_records WHERE source=?", (source,))
    }
    known_bad = {r["quarantine_id"] for r in conn.execute("SELECT quarantine_id FROM quarantine")}
    import_id = conn.execute(
        "INSERT INTO imports (source,label,imported_at,lines,accepted,duplicates,quarantined) VALUES (?,?,?,0,0,0,0)",
        (source, label, timeutil.now_utc()),
    ).lastrowid
    raws, events, bad = [], [], []
    for line_no, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        result.lines += 1
        sha = ids.sha256_text(line)
        try:
            event = parse_line(source, line)
            previous = seen.get(event.source_record_id)
            if previous == sha:
                result.duplicates += 1
                continue
            if previous is not None:
                raise BadRecord(
                    "conflicting_record_id",
                    f"record {event.source_record_id} was already imported with different content",
                )
        except BadRecord as exc:
            quarantine_id = f"qrn_{ids.digest(source, line)}"
            if quarantine_id in known_bad:
                result.duplicates += 1
                continue
            known_bad.add(quarantine_id)
            bad.append((quarantine_id, source, label, line_no, line, exc.code, str(exc), import_id))
            result.quarantined += 1
            continue
        seen[event.source_record_id] = sha
        raws.append((f"raw_{ids.digest(source, event.source_record_id)}", source, event.source_record_id,
                     label, line_no, line, sha, import_id))
        events.append(event)
        result.accepted += 1
    conn.executemany("INSERT INTO raw_records VALUES (?,?,?,?,?,?,?,?)", raws)
    conn.executemany("INSERT INTO quarantine VALUES (?,?,?,?,?,?,?,?)", bad)
    insert_events(conn, events)
    conn.execute(
        "UPDATE imports SET lines=?,accepted=?,duplicates=?,quarantined=? WHERE import_id=?",
        (result.lines, result.accepted, result.duplicates, result.quarantined, import_id),
    )
    return result


def import_dir(conn: sqlite3.Connection, directory: Path) -> list[ImportResult]:
    """Import auth.ndjson, device.ndjson, payment.ndjson and dispute.ndjson when present."""
    results = []
    for source in Source:
        path = directory / f"{source.value}.ndjson"
        if path.exists():
            with path.open(encoding="utf-8") as handle:
                results.append(import_lines(conn, source, handle, path.name))
    return results
