"""Fixed evidence bundles over a read-only connection. No other query can be run by an investigation."""

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ..core import ids, timeutil
from ..core.db import event_from_row
from ..core.models import Event, EventType, Source
from ..core.settings import load_config
from .budget import Budget

BundleId = Literal[
    "session_history", "device_enrollment", "payment_lifecycle", "customer_confirmation", "related_scope"
]
Answer = Literal["approved", "denied", "removed"]

_SCOPED = "ingested_at <= :as_of AND occurred_at >= :since"
_TAIL = "ORDER BY occurred_at, event_id LIMIT :limit"

# id -> (SQL, parameters that must be present in the case)
QUERIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "case_payment": (f"SELECT * FROM events WHERE payment_id=:payment AND user_id=:user AND type LIKE 'payment_%' AND {_SCOPED} {_TAIL}", ("payment",)),
    "case_dispute": (f"SELECT * FROM events WHERE payment_id=:payment AND user_id=:user AND type='dispute_opened' AND {_SCOPED} {_TAIL}", ("payment",)),
    "session_events": (f"SELECT * FROM events WHERE session_id=:session AND user_id=:user AND {_SCOPED} {_TAIL}", ("session",)),
    "login_failures": (f"SELECT * FROM events WHERE user_id=:user AND type='login_failure' AND occurred_at>=:hour_before AND occurred_at<:payment_at AND {_SCOPED} {_TAIL}", ()),
    "earlier_logins": (f"SELECT * FROM events WHERE user_id=:user AND type='login_success' AND occurred_at<:payment_at AND {_SCOPED} {_TAIL}", ()),
    "device_registry": (f"SELECT * FROM events WHERE user_id=:user AND device_id=:device AND type IN ('device_enrolled','device_removed') AND {_SCOPED} {_TAIL}", ("device",)),
    "device_use": (f"SELECT * FROM events WHERE user_id=:user AND device_id=:device AND type='login_success' AND occurred_at<:payment_at AND {_SCOPED} {_TAIL}", ("device",)),
    "payment_records": (f"SELECT * FROM events WHERE payment_id=:payment AND user_id=:user AND type LIKE 'payment_%' AND {_SCOPED} {_TAIL}", ("payment",)),
    "order_settlements": (f"SELECT * FROM events WHERE order_id=:order AND user_id=:user AND type='payment_settled' AND {_SCOPED} {_TAIL}", ("order",)),
    "payment_confirmations": (f"SELECT * FROM events WHERE payment_id=:payment AND user_id=:user AND type='customer_confirmation' AND {_SCOPED} {_TAIL}", ("payment",)),
    "other_confirmations": (f"SELECT * FROM events WHERE user_id=:user AND payment_id<>:payment AND type='customer_confirmation' AND {_SCOPED} {_TAIL}", ("payment",)),
    "device_other_disputes": (f"""SELECT DISTINCT d.* FROM events p JOIN events d ON d.payment_id=p.payment_id AND d.type='dispute_opened'
        WHERE p.device_id=:device AND p.user_id<>:user AND p.type='payment_initiated'
        AND d.{_SCOPED.replace(' AND ', ' AND d.')} ORDER BY d.occurred_at, d.event_id LIMIT :limit""", ("device",)),
    "payee_other_disputes": (f"""SELECT DISTINCT d.* FROM events p JOIN events d ON d.payment_id=p.payment_id AND d.type='dispute_opened'
        WHERE p.payee_id=:payee AND p.user_id<>:user AND p.type='payment_initiated'
        AND d.{_SCOPED.replace(' AND ', ' AND d.')} ORDER BY d.occurred_at, d.event_id LIMIT :limit""", ("payee",)),
}

BUNDLES: dict[str, dict] = {
    "session_history": {"title": "Session history", "queries": ("session_events", "login_failures", "earlier_logins"),
                        "about": "Logins, devices and addresses around the payment session"},
    "device_enrollment": {"title": "Device enrolment", "queries": ("device_registry", "device_use"),
                          "about": "How and when the payment device was enrolled, and whether it was used before"},
    "payment_lifecycle": {"title": "Payment lifecycle", "queries": ("payment_records", "order_settlements"),
                          "about": "Settlement records for the payment and its order"},
    "customer_confirmation": {"title": "Customer confirmation", "queries": ("payment_confirmations", "other_confirmations"),
                              "about": "Whether the customer approved or denied this exact payment"},
    "related_scope": {"title": "Related accounts", "queries": ("device_other_disputes", "payee_other_disputes"),
                      "about": "Other customers' disputes on the same device or payee"},
}
INTAKE = ("case_payment", "case_dispute")


class Scope(BaseModel):
    """The only identifiers an investigation may query. Taken from the case, never from a model."""

    model_config = ConfigDict(frozen=True)

    incident_id: str
    user: str
    payment: str
    session: str | None = None
    device: str | None = None
    order: str | None = None
    payee: str | None = None
    payment_at: str
    as_of: str


class QueryLog(BaseModel):
    query_id: str
    bundle: str
    template: str
    params: dict[str, str]
    status: Literal["ok", "empty", "skipped_missing_field", "row_limit_reached"]
    event_ids: list[str]
    elapsed_ms: float
    note: str = ""


def redact(value: str | None) -> str:
    return "none" if value is None else f"…{value[-4:]}"


@dataclass
class EvidenceTools:
    conn: sqlite3.Connection
    scope: Scope
    budget: Budget
    overlay: Answer | None = None
    log: list[QueryLog] = field(default_factory=list)
    events: dict[str, Event] = field(default_factory=dict)  # everything this run may cite
    replay_events: list[Event] = field(default_factory=list)

    def intake(self) -> dict[str, list[Event]]:
        return {t: self._run("intake", t) for t in INTAKE}

    def collect(self, bundle: str) -> dict[str, list[Event]]:
        if bundle not in BUNDLES:
            raise ValueError(f"unknown evidence bundle {bundle!r}")
        self.budget.open_bundle(bundle)
        return {t: self._run(bundle, t) for t in BUNDLES[bundle]["queries"]}

    def _run(self, bundle: str, template: str) -> list[Event]:
        sql, needed = QUERIES[template]
        cfg, s = load_config("contracts")["limits"], self.scope
        params = {
            "user": s.user, "payment": s.payment, "session": s.session, "device": s.device, "order": s.order,
            "payee": s.payee, "payment_at": s.payment_at, "as_of": s.as_of, "limit": cfg["row_limit"],
            "since": timeutil.shift(s.payment_at, days=-cfg["history_days"]),
            "hour_before": timeutil.shift(s.payment_at, hours=-1),
        }
        query_id = f"qry_{len(self.log) + 1:02d}"
        shown = {k: redact(params[k]) for k in ("user", *needed)}
        absent = [k for k in needed if params[k] is None]
        if absent:
            self.log.append(QueryLog(query_id=query_id, bundle=bundle, template=template, params=shown,
                                     status="skipped_missing_field", event_ids=[], elapsed_ms=0,
                                     note=f"The payment record has no {absent[0]} reference"))
            return []
        self.budget.spend_tool_call()
        start = self.budget.clock()
        self.conn.set_progress_handler(lambda: int(self.budget.expired()), 20_000)
        try:
            rows = [event_from_row(r) for r in self.conn.execute(sql, params)]
        finally:
            self.conn.set_progress_handler(None, 0)
        note = ""
        if template == "payment_confirmations" and self.overlay:
            rows, note = self._replayed(rows)
        status = "empty" if not rows else "row_limit_reached" if len(rows) >= cfg["row_limit"] else "ok"
        self.events.update({e.event_id: e for e in rows})
        self.log.append(QueryLog(query_id=query_id, bundle=bundle, template=template, params=shown, status=status,
                                 event_ids=[e.event_id for e in rows], note=note,
                                 elapsed_ms=round((self.budget.clock() - start) * 1000, 2)))
        return rows

    def _replayed(self, rows: list[Event]) -> tuple[list[Event], str]:
        """Swap the confirmation for this run only. Stored records are not touched."""
        if self.overlay == "removed":
            return [], f"Replay: {len(rows)} confirmation record(s) hidden for this run"
        s = self.scope
        at = rows[0].occurred_at if rows else timeutil.shift(s.payment_at, minutes=30)
        event = Event(
            event_id=f"evt_replay_{ids.digest(s.payment, self.overlay, length=10)}", source=Source.PAYMENT,
            source_record_id="replay", type=EventType.CUSTOMER_CONFIRMATION, occurred_at=at, ingested_at=at,
            source_tz="Asia/Kolkata", user_id=s.user, payment_id=s.payment,
            attrs={"response": self.overlay, "channel": "replay", "hypothetical": True},
        )
        self.replay_events = [event]
        return [event], f"Replay: confirmation set to '{self.overlay}' for this run"


def build_scope(conn: sqlite3.Connection, incident_id: str, payment: str | None = None) -> Scope:
    row = conn.execute("SELECT * FROM incidents WHERE incident_id=?", (incident_id,)).fetchone()
    if row is None:
        raise LookupError(f"No incident {incident_id}")
    disputed = json.loads(row["score_body"])["disputed_payments"]
    if not disputed:
        raise ValueError("This incident has no disputed payment, so there is nothing to test")
    payment = payment or disputed[0]
    if payment not in disputed:
        raise ValueError("That payment is not a disputed payment in this incident")
    as_of = conn.execute("SELECT value FROM meta WHERE key='as_of'").fetchone()["value"]
    rows = [event_from_row(r) for r in conn.execute(
        "SELECT * FROM events WHERE payment_id=? ORDER BY occurred_at, event_id", (payment,))]
    dispute = next(e for e in rows if e.type is EventType.DISPUTE_OPENED)
    own = [e for e in rows if e.user_id == dispute.user_id and e.type.value.startswith("payment_")]

    def first(name: str) -> str | None:
        return next((getattr(e, name) for e in own if getattr(e, name)), None)

    return Scope(incident_id=incident_id, user=dispute.user_id, payment=payment, session=first("session_id"),
                 device=first("device_id"), order=first("order_id"), payee=first("payee_id"), as_of=as_of,
                 payment_at=own[0].occurred_at if own else dispute.occurred_at)
