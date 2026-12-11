"""Rebuild alerts, links, incidents and scores from stored events."""

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .core import ids, timeutil
from .core.db import all_events, get_meta, set_meta
from .core.models import AlertGroup, Event, EventType
from .core.settings import load_config
from .correlate.graph import Cluster, Link, correlate
from .detect.rules import Detection, collapse, detect
from .ml.model import AnomalyModel
from .ranking.score import IncidentContext, Score, priority


@dataclass
class Incident:
    incident_id: str
    groups: list[AlertGroup]
    context: IncidentContext
    score: Score
    disputed_payments: list[str]
    title: str


@dataclass
class Analysis:
    detection: Detection
    groups: list[AlertGroup]
    links: list[Link]
    incidents: list[Incident]
    as_of: str


@dataclass
class _Index:
    payment: dict[str, list[Event]] = field(default_factory=lambda: defaultdict(list))
    session: dict[str, list[Event]] = field(default_factory=lambda: defaultdict(list))
    enrolment: dict[tuple[str, str], list[Event]] = field(default_factory=lambda: defaultdict(list))
    payee: dict[tuple[str, str], list[Event]] = field(default_factory=lambda: defaultdict(list))
    by_id: dict[str, Event] = field(default_factory=dict)

    @classmethod
    def build(cls, events: list[Event]) -> "_Index":
        index = cls()
        for e in events:
            index.by_id[e.event_id] = e
            if e.payment_id:
                index.payment[e.payment_id].append(e)
            if e.session_id:
                index.session[e.session_id].append(e)
            if e.type is EventType.DEVICE_ENROLLED and e.device_id:
                index.enrolment[e.user_id, e.device_id].append(e)
            if e.type is EventType.PAYMENT_INITIATED and e.payee_id:
                index.payee[e.user_id, e.payee_id].append(e)
        return index


def excluded_payments(events: list[Event]) -> dict[str, str]:
    """Payments that must not be treated as ordinary reference behaviour."""
    out = {}
    for e in events:
        if e.type is EventType.DISPUTE_OPENED:
            out[e.payment_id] = "disputed"
        elif e.type is EventType.PAYMENT_REVERSED:
            out.setdefault(e.payment_id, "reversed")
    return out


def analyse(events: list[Event], model: AnomalyModel | None, model_status: str = "available",
            previous: dict[str, set[str]] | None = None) -> Analysis:
    """Pure function of its inputs: events in, ranked incidents out."""
    detection = detect(events)
    groups = collapse(detection.alerts)
    clusters, links = correlate(groups, events)
    as_of = max((e.ingested_at for e in events), default=timeutil.now_utc())
    index = _Index.build(events)
    ids_for = _incident_ids(clusters, previous or {})
    if model is None and model_status == "available":
        model_status = "No trained model is loaded. Rules still apply"
    incidents = [
        _incident(ids_for[i], c, index, detection, model, model_status, as_of) for i, c in enumerate(clusters)
    ]
    _attach_anomalies(incidents, detection, index, model)
    for incident in incidents:
        incident.score = priority(incident.context)
    return Analysis(detection, groups, links, incidents, as_of)


def _incident(incident_id: str, cluster: Cluster, index: _Index, detection: Detection,
              model: AnomalyModel | None, model_status: str, as_of: str) -> Incident:
    groups = cluster.groups
    users = {g.user_id for g in groups}
    events = {e: index.by_id[e] for g in groups for e in g.event_ids}
    sessions = {s for g in groups for s in g.session_ids}
    for s in sessions:
        events.update({e.event_id: e for e in index.session[s] if e.user_id in users})
    payments = {p for g in groups for p in g.payment_ids} | {e.payment_id for e in events.values() if e.payment_id}
    for p in payments:
        events.update({e.event_id: e for e in index.payment[p] if e.user_id in users})
    pairs = {(e.user_id, e.device_id) for e in events.values() if e.device_id}
    for pair in pairs:
        events.update({e.event_id: e for e in index.enrolment.get(pair, [])})
    ordered = sorted(events.values(), key=lambda e: (e.occurred_at, e.event_id))
    disputes = [g for g in groups if g.rule_id == "dispute.opened"]
    disputed = list(dict.fromkeys(p for g in disputes for p in g.payment_ids))
    main = next((e for e in ordered if e.payment_id and e.payee_id and e.payment_id in (disputed or payments)), None)
    earlier = 0
    if main:
        rows = index.payee.get((main.user_id, main.payee_id), [])
        earlier = len({r.payment_id for r in rows if r.occurred_at < main.occurred_at and r.payment_id not in payments})
    context = IncidentContext(groups=groups, events=ordered, earlier_payee_payments=earlier,
                              disputed=bool(disputed), as_of=as_of, anomalies=[], model_status=model_status)
    score = Score(version="", as_of=as_of, total=0, factors=[], deductions=[])
    return Incident(incident_id, groups, context, score, disputed, _title(groups, disputed))


def _attach_anomalies(incidents: list[Incident], detection: Detection, index: _Index,
                      model: AnomalyModel | None) -> None:
    """Score all incident payments in one batch."""
    wanted = []
    for incident in incidents:
        for payment in sorted({e.payment_id for e in incident.context.events if e.payment_id}):
            row = detection.features.get(payment)
            if row:
                wanted.append((incident, row))
    ready = [(i, r) for i, r in wanted if model and not r.cold_start]
    scored = model.score([r for _, r in ready], explain=True) if model else []
    results = {r.payment_id: a for (_, r), a in zip(ready, scored, strict=True)}
    for incident, row in wanted:
        incident.context.anomalies.append((row, results.get(row.payment_id)))


def _title(groups: list[AlertGroup], disputed: list[str]) -> str:
    rules = {g.rule_id for g in groups}
    config = load_config("rules")["rules"]
    others = sorted(rules - {"dispute.opened"}, key=lambda r: (-config[r]["points"], r))
    lead = config[others[0]]["title"] if others else None
    if disputed:
        return f"Disputed payment: {lead[0].lower() + lead[1:]}" if lead else "Disputed payment with no other alert"
    return lead or "Alert"


def _incident_ids(clusters: list[Cluster], previous: dict[str, set[str]]) -> list[str]:
    """Keep the earlier ID a rebuilt incident overlaps most; otherwise derive one from its anchor."""
    owner = {alert: incident for incident, alerts in previous.items() for alert in alerts}
    claims = []
    for i, c in enumerate(clusters):
        shared = Counter(owner[a] for g in c.groups for a in g.alert_ids if a in owner)
        claims += [(-n, incident, i) for incident, n in shared.items()]
    chosen: dict[int, str] = {}
    for _, incident, i in sorted(claims):
        if i not in chosen and incident not in chosen.values():
            chosen[i] = incident
    for i, c in enumerate(clusters):
        if i not in chosen:
            payment = next((p for g in c.groups if g.rule_id == "dispute.opened" for p in g.payment_ids), None)
            chosen[i] = ids.incident_id(f"payment:{payment}" if payment else f"alert:{c.groups[0].alert_ids[0]}")
    return [chosen[i] for i in range(len(clusters))]


def rebuild(conn: sqlite3.Connection, model: AnomalyModel | None, model_status: str = "available") -> Analysis:
    """Replace derived tables in one transaction. Runs and decisions are left alone."""
    previous: dict[str, set[str]] = defaultdict(set)
    for row in conn.execute("SELECT a.alert_id, g.incident_id FROM alerts a JOIN alert_groups g USING (group_id)"):
        previous[row["incident_id"]].add(row["alert_id"])
    result = analyse(all_events(conn), model, model_status, previous)
    owner = {g.group_id: i.incident_id for i in result.incidents for g in i.groups}
    group_of = {a: g.group_id for g in result.groups for a in g.alert_ids}
    for table in ("alerts", "alert_groups", "links", "incidents"):
        conn.execute(f"DELETE FROM {table}")  # noqa: S608
    conn.executemany("INSERT INTO alerts VALUES (?,?,?,?,?,?)", [
        (a.alert_id, group_of[a.alert_id], a.rule_id, a.occurred_at, a.user_id, a.model_dump_json())
        for a in result.detection.alerts])
    conn.executemany("INSERT INTO alert_groups VALUES (?,?,?,?,?)", [
        (g.group_id, i.incident_id, g.rule_id, g.first_at, g.model_dump_json())
        for i in result.incidents for g in i.groups])
    conn.executemany("INSERT INTO links VALUES (?,?,?,?,?,?,?,?,?)", [
        (x.link_id, x.a, x.b, owner[x.a], owner[x.b], x.weight, x.status,
         json.dumps([r.model_dump() for r in x.reasons]), x.blocked_by) for x in result.links])
    conn.executemany("INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [_row(i) for i in result.incidents])
    set_meta(conn, "as_of", result.as_of)
    set_meta(conn, "model_status", model_status if model else "No trained model is loaded")
    return result


def _row(i: Incident) -> tuple:
    events = i.context.events
    payment = i.disputed_payments[0] if i.disputed_payments else next(
        (e.payment_id for e in events if e.payment_id), None)
    amount = next((e.amount_paise for e in events if e.payment_id == payment and e.amount_paise), None)
    body = i.score.model_dump()
    body["disputed_payments"] = i.disputed_payments
    body["event_ids"] = [e.event_id for e in events]
    body["anomalies"] = [
        {"payment_id": row.payment_id, "values": row.values, "missing": row.missing,
         "prior_payments": row.prior_payments, "cold_start": row.cold_start,
         "anomaly": None if a is None else {"score": a.score, "threshold": a.threshold, "flagged": a.flagged,
                                            "drivers": a.drivers}}
        for row, a in i.context.anomalies]
    last = max(e.occurred_at for e in events)
    return (i.incident_id, i.title, events[0].occurred_at, last,
            json.dumps(sorted({e.user_id for e in events})), payment, amount, bool(i.disputed_payments),
            i.score.total, json.dumps(body), json.dumps(sorted({g.rule_id for g in i.groups})),
            sum(len(g.alert_ids) for g in i.groups))


def stage_counts(conn: sqlite3.Connection) -> dict[str, int]:
    one = lambda sql: conn.execute(sql).fetchone()[0] or 0  # noqa: E731
    return {
        "lines": one("SELECT SUM(lines) FROM imports"), "duplicates": one("SELECT SUM(duplicates) FROM imports"),
        "quarantined": one("SELECT COUNT(*) FROM quarantine"), "events": one("SELECT COUNT(*) FROM events"),
        "alerts": one("SELECT COUNT(*) FROM alerts"), "unique_alerts": one("SELECT COUNT(*) FROM alert_groups"),
        "incidents": one("SELECT COUNT(*) FROM incidents"),
        "disputed": one("SELECT COUNT(*) FROM incidents WHERE disputed=1"),
    }


__all__ = ["Analysis", "analyse", "excluded_payments", "get_meta", "rebuild", "stage_counts"]
