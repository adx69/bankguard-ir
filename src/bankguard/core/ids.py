"""Stable identifiers: the same input always yields the same ID."""

import hashlib


def digest(*parts: object, length: int = 16) -> str:
    joined = "\x1f".join("" if p is None else str(p) for p in parts)
    return hashlib.sha256(joined.encode()).hexdigest()[:length]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def event_id(source: str, record_id: str) -> str:
    return f"evt_{digest(source, record_id)}"


def alert_id(rule_id: str, rule_version: str, trigger_event_id: str) -> str:
    return f"alr_{digest(rule_id, rule_version, trigger_event_id)}"


def group_id(rule_id: str, entity_key: str, first_alert_id: str) -> str:
    return f"grp_{digest(rule_id, entity_key, first_alert_id)}"


def incident_id(anchor: str) -> str:
    return f"inc_{digest(anchor, length=12)}"


def finding_id(run_id: str, predicate: str, event_ids: list[str]) -> str:
    return f"fnd_{digest(run_id, predicate, *sorted(event_ids), length=12)}"


def run_id(incident: str, ordinal: int, mode: str, overlay: str, snapshot: str) -> str:
    return f"run_{digest(incident, ordinal, mode, overlay, snapshot, length=12)}"
