"""One incident's neighbourhood: other customers who share its devices, network addresses or payees.

Read-only and as of the data cut-off. Nothing here feeds a score, a link or a contract.
"""

import sqlite3
from dataclasses import dataclass

from ..core import timeutil
from ..core.settings import load_config
from .layout import Drawing, Edge, Node, columns

MAX_OTHERS = 8  # per shared entity, most recent first
WINDOW_DAYS = 30

_SHARED = {  # entity kind -> (incident entity key, events column); columns are fixed names, never user input
    "device": ("devices", "device_id"),
    "address": ("addresses", "ip"),
}


@dataclass
class Neighbour:
    user_id: str
    via_kind: str
    via: str
    first_at: str
    payments: int
    disputed: bool
    incident_id: str | None


@dataclass
class Neighbourhood:
    drawing: Drawing | None
    neighbours: list[Neighbour]
    payee_notes: dict[str, str]
    truncated: list[str]
    max_others: int = MAX_OTHERS
    window_days: int = WINDOW_DAYS


def data_start(conn: sqlite3.Connection) -> str | None:
    return conn.execute("SELECT MIN(occurred_at) FROM events").fetchone()[0]


def payee_debut(conn: sqlite3.Connection, payee: str) -> str | None:
    return conn.execute("SELECT MIN(occurred_at) FROM events WHERE type='payment_initiated' AND payee_id=?",
                        (payee,)).fetchone()[0]


def is_new_to_bank(debut: str | None, start: str | None) -> bool:
    quiet = load_config("rules")["rules"]["payment.payee_fan_in"]["quiet_days"]
    return bool(debut and start and timeutil.minutes_between(start, debut) >= quiet * 1440)


def top_incident(conn: sqlite3.Connection, user: str) -> str | None:
    row = conn.execute("SELECT incident_id FROM incidents, json_each(incidents.user_ids) j WHERE j.value=? "
                       "ORDER BY score DESC, incident_id LIMIT 1", (user,)).fetchone()
    return row[0] if row else None


def neighbourhood(conn: sqlite3.Connection, entities: dict[str, list[str]], first_at: str) -> Neighbourhood:
    users = entities.get("customers", [])
    since = timeutil.shift(first_at, days=-WINDOW_DAYS)
    marks = ",".join("?" * len(users)) or "''"
    found: list[Neighbour] = []
    truncated: list[str] = []
    for kind, (key, column) in _SHARED.items():
        for value in entities.get(key, []):
            rows = conn.execute(
                f"SELECT user_id, MIN(occurred_at) AS first_at, COUNT(DISTINCT payment_id) AS payments, "  # noqa: S608
                f"MAX(EXISTS(SELECT 1 FROM events d WHERE d.type='dispute_opened' AND d.payment_id=e.payment_id)) "
                f"AS disputed FROM events e WHERE {column}=? AND occurred_at>=? AND user_id NOT IN ({marks}) "
                f"GROUP BY user_id ORDER BY MAX(occurred_at) DESC LIMIT ?",
                (value, since, *users, MAX_OTHERS + 1)).fetchall()
            if len(rows) > MAX_OTHERS:
                truncated.append(f"{kind} {value}")
            found += [Neighbour(r["user_id"], kind, value, r["first_at"], r["payments"], bool(r["disputed"]), None)
                      for r in rows[:MAX_OTHERS]]
    start = data_start(conn)
    notes = {}
    for payee in entities.get("payees", []):
        debut = payee_debut(conn, payee)
        if is_new_to_bank(debut, start):
            notes[payee] = f"new to the bank: first payment to it on {timeutil.show(debut)}"
        rows = conn.execute(
            f"SELECT user_id, MIN(occurred_at) AS first_at, COUNT(DISTINCT payment_id) AS payments, "  # noqa: S608
            f"MAX(EXISTS(SELECT 1 FROM events d WHERE d.type='dispute_opened' AND d.payment_id=p.payment_id)) "
            f"AS disputed FROM events p WHERE type='payment_initiated' AND payee_id=? AND user_id NOT IN ({marks}) "
            f"GROUP BY user_id ORDER BY MIN(occurred_at) DESC LIMIT ?", (payee, *users, MAX_OTHERS + 1)).fetchall()
        if len(rows) > MAX_OTHERS:
            truncated.append(f"payee {payee}")
        found += [Neighbour(r["user_id"], "payee", payee, r["first_at"], r["payments"], bool(r["disputed"]), None)
                  for r in rows[:MAX_OTHERS]]
    for n in found:
        n.incident_id = top_incident(conn, n.user_id)
    return Neighbourhood(_draw(entities, found, notes), found, notes, truncated)


def _draw(entities: dict[str, list[str]], found: list[Neighbour], notes: dict[str, str]) -> Drawing | None:
    if not found:
        return None
    shared = {(n.via_kind, n.via) for n in found}
    mine = [Node(f"c:{u}", "customer", u, focus=True) for u in entities.get("customers", [])]
    middle = []
    for kind, key in (("device", "devices"), ("address", "addresses"), ("payee", "payees")):
        for value in entities.get(key, []):
            if (kind, value) in shared:
                flags = [notes[value]] if kind == "payee" and value in notes else []
                if kind == "address":
                    flags.append("context only: an address alone never joins incidents")
                middle.append(Node(f"{kind[0]}:{value}", kind, value, focus=True, flags=flags))
    others: dict[str, Node] = {}
    edges = [Edge(c.node_id, m.node_id, "focus", "used by this incident") for c in mine for m in middle]
    for n in found:
        node = others.setdefault(n.user_id, Node(f"o:{n.user_id}", "customer", n.user_id,
                                                 href=f"/incidents/{n.incident_id}" if n.incident_id else None))
        if n.disputed and "disputed a payment" not in node.flags:
            node.flags.append("disputed a payment")
        verb = "paid" if n.via_kind == "payee" else "used"
        note = f"{verb} it from {timeutil.show(n.first_at)}" + (f", {n.payments} payments" if n.payments else "")
        edges.append(Edge(node.node_id, f"{n.via_kind[0]}:{n.via}", "alert" if n.disputed else "context", note))
    return columns([("This incident", mine), ("Shared", middle), ("Other customers", list(others.values()))], edges)
