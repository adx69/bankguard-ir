"""Evidence pack: seven files and a manifest of checksums.

Checksums show accidental change or a damaged copy. They are not a signature, and nothing here is tamper-proof.
"""

import hashlib
import json
import sqlite3
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from .. import __version__, cases
from ..core import timeutil
from ..core.models import Event
from ..core.settings import Settings
from ..investigate.runs import case_events, load_run, recheck
from . import playbook

PACK_VERSION = "pack-1.0.0"
FILES = ("timeline.json", "findings.json", "entities.json", "audit.json", "playbook.md", "playbook.json")
NOTE = ("Checksums detect accidental change. They are not a signature; this pack is not tamper-proof and "
        "carries no regulatory certification. Synthetic data from a fictional bank.")


class ExportBlocked(RuntimeError):
    def __init__(self, problems: list[str]):
        super().__init__("Export blocked: " + "; ".join(problems))
        self.problems = problems


def _event_row(conn: sqlite3.Connection, e: Event, hypothetical: bool = False) -> dict:
    raw = None if hypothetical else cases.raw_record(conn, e)
    return {
        **e.model_dump(mode="json"),
        "occurred_local": timeutil.show(e.occurred_at, e.source_tz),
        "hypothetical_replay_record": hypothetical,
        "raw_record": None if raw is None else {"label": raw["label"], "line_no": raw["line_no"],
                                               "sha256": raw["sha256"], "content": raw["content"]},
    }


def contents(conn: sqlite3.Connection, settings: Settings, run_id: str) -> dict[str, str]:
    """Build every file's text and refuse when any link does not resolve."""
    run = load_run(conn, run_id)
    problems = recheck(conn, run)
    incident = cases.load_incident(conn, run.incident_id)
    replay = {e.event_id for e in run.replay_events}
    cited = case_events(conn, run)
    stored = {r.event.event_id: r.event for r in incident.timeline} | {k: v for k, v in cited.items() if k not in replay}
    timeline = sorted((_event_row(conn, e) for e in stored.values()), key=lambda r: (r["occurred_at"], r["event_id"]))
    timeline += [_event_row(conn, e, hypothetical=True) for e in run.replay_events]
    book = playbook.build(run)
    problems += playbook.check_links(book, run, {r["event_id"] for r in timeline})
    if problems:
        raise ExportBlocked(problems)
    decided = [d.as_dict() for d in cases.decisions(conn, run.incident_id)]
    meta_path = settings.model_dir / "metadata.json"
    model_meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else None
    files = {
        "timeline.json": {"incident_id": run.incident_id, "timezone_note": "Times are stored in UTC; occurred_local "
                          "uses each record's source timezone.", "events": timeline},
        "findings.json": {"run_id": run.run_id, "outcome": run.outcome, "headline": run.headline,
                          "needs_review": run.needs_review, "hypotheses": [h.model_dump() for h in run.hypotheses],
                          "findings": [f.model_dump() for f in run.findings],
                          "conflicts": [c.model_dump() for c in run.conflicts],
                          "unknowns": [u.model_dump() for u in run.unknowns]},
        "entities.json": {"incident_id": run.incident_id, "entities": incident.entities, "alert_groups": incident.groups,
                          "links": [{k: v for k, v in x.items()} for x in incident.links],
                          "score": incident.score},
        "audit.json": {"run_id": run.run_id, "parent_run_id": run.parent_run_id, "overlay": run.overlay,
                       "created_at": run.created_at, "mode_requested": run.mode_requested,
                       "mode_actual": run.mode_actual, "mode_reason": run.mode_reason, "model_name": run.model_name,
                       "counters": run.counters, "trace": [s.model_dump() for s in run.trace],
                       "queries": [q.model_dump() for q in run.queries], "scope": run.scope.model_dump(),
                       "citation_recheck": "passed", "analyst_decisions": decided,
                       "anomaly_model": model_meta},
        "playbook.json": book.model_dump(),
    }
    out = {name: json.dumps(body, indent=2, ensure_ascii=False, default=str) + "\n" for name, body in files.items()}
    out["playbook.md"] = playbook.markdown(book)
    return out


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export(conn: sqlite3.Connection, settings: Settings, run_id: str) -> Path:
    """Write a new folder and zip. Earlier exports are left as they were."""
    files = contents(conn, settings, run_id)
    run = load_run(conn, run_id)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder = settings.export_dir / f"{run_id}-{stamp}"
    folder.mkdir(parents=True)
    listing = {}
    for name in FILES:
        data = files[name].encode("utf-8")
        (folder / name).write_bytes(data)
        listing[name] = {"sha256": _sha(data), "bytes": len(data)}
    manifest = {
        "pack_version": PACK_VERSION, "app_version": __version__, "created_at": timeutil.now_utc(),
        "incident_id": run.incident_id, "run_id": run_id, "versions": {**run.versions,
        "policy": playbook.load_policy()["version"], "templates": playbook.TEMPLATE_VERSION},
        "files": listing, "note": NOTE,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with zipfile.ZipFile(folder.with_suffix(".zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for name in (*FILES, "manifest.json"):
            z.write(folder / name, f"{folder.name}/{name}")
    return folder


def verify(folder: Path) -> list[str]:
    """Recompute checksums against the manifest. Returns problems; empty means the copy matches."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    problems = []
    for name in FILES:
        if name not in manifest["files"]:
            problems.append(f"{name} is not listed in the manifest")
            continue
        path = folder / name
        if not path.exists():
            problems.append(f"{name} is missing")
        elif _sha(path.read_bytes()) != manifest["files"][name]["sha256"]:
            problems.append(f"{name} does not match its checksum")
    return problems
