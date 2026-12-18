"""Payment rings: groups of customers who started paying the same payees new to the bank.

A ring is a lead for a person to review, never evidence. A newly opened shop forms rings too, so each ring
shows the signs that tell the two apart instead of a verdict.
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

import networkx as nx

from ..core import ids, timeutil
from .layout import Drawing, Edge, Node, columns
from .neighbourhood import data_start, is_new_to_bank, top_incident

MIN_CUSTOMERS = 3
SEED = 7  # community detection is randomised; a fixed seed keeps the page stable


@dataclass
class Ring:
    ring_id: str
    customers: list[str]
    payees: list[str]
    devices: list[str]  # devices that more than one ring customer paid from
    payments: int
    amount_paise: int
    disputed: list[str]  # customers who disputed a payment to a ring payee
    new_device: list[str]  # customers who paid a ring payee from a device first seen within a day
    first_at: str
    last_at: str
    pairs: list[tuple[str, str]] = field(default_factory=list)  # (customer, payee or device) actually seen
    incidents: dict[str, str] = field(default_factory=dict)


def rings(conn: sqlite3.Connection, min_customers: int = MIN_CUSTOMERS) -> list[Ring]:
    start = data_start(conn)
    candidates = [r["payee_id"] for r in conn.execute(
        "SELECT payee_id, MIN(occurred_at) AS debut, COUNT(DISTINCT user_id) AS payers FROM events "
        "WHERE type='payment_initiated' AND payee_id IS NOT NULL GROUP BY payee_id HAVING payers >= 2")
        if is_new_to_bank(r["debut"], start)]
    if not candidates:
        return []
    payments: dict[str, dict] = {}
    for i in range(0, len(candidates), 500):
        part = candidates[i:i + 500]
        for r in conn.execute(
                f"SELECT payment_id, user_id, payee_id, device_id, amount_paise, occurred_at FROM events "  # noqa: S608
                f"WHERE type='payment_initiated' AND payee_id IN ({','.join('?' * len(part))}) "
                f"ORDER BY occurred_at, event_id", part):
            payments.setdefault(r["payment_id"], dict(r))  # repeated log lines count once
    graph = nx.Graph()
    device_users: dict[str, set[str]] = defaultdict(set)
    for p in payments.values():
        a, b = f"c:{p['user_id']}", f"p:{p['payee_id']}"
        graph.add_edge(a, b, weight=graph.get_edge_data(a, b, {"weight": 0})["weight"] + 1)
        if p["device_id"]:
            device_users[p["device_id"]].add(p["user_id"])
    for device, users in device_users.items():
        if len(users) > 1:
            for u in users:
                graph.add_edge(f"c:{u}", f"d:{device}", weight=1)
    found = []
    for community in nx.community.louvain_communities(graph, weight="weight", seed=SEED):
        customers = sorted(n[2:] for n in community if n.startswith("c:"))
        if len(customers) >= min_customers:
            found.append(_summarise(conn, community, customers, payments))
    return sorted(found, key=lambda r: (-len(r.disputed), -len(r.new_device), -len(r.customers), r.ring_id))


def _summarise(conn: sqlite3.Connection, community: set[str], customers: list[str], payments: dict[str, dict]) -> Ring:
    payees = sorted(n[2:] for n in community if n.startswith("p:"))
    members = set(customers)
    mine = [p for p in payments.values() if p["payee_id"] in payees and p["user_id"] in members]
    disputed, fresh = set(), set()
    for p in mine:
        if conn.execute("SELECT 1 FROM events WHERE type='dispute_opened' AND payment_id=? LIMIT 1",
                        (p["payment_id"],)).fetchone():
            disputed.add(p["user_id"])
        if p["device_id"]:
            seen = conn.execute("SELECT MIN(occurred_at) FROM events WHERE user_id=? AND device_id=?",
                                (p["user_id"], p["device_id"])).fetchone()[0]
            if seen and timeutil.minutes_between(seen, p["occurred_at"]) < 1440:
                fresh.add(p["user_id"])
    times = [p["occurred_at"] for p in mine]
    devices = sorted(n[2:] for n in community if n.startswith("d:"))
    pairs = {(p["user_id"], f"p:{p['payee_id']}") for p in mine}
    pairs |= {(p["user_id"], f"d:{p['device_id']}") for p in payments.values()
              if p["user_id"] in members and p["device_id"] in devices}
    ring = Ring(
        ring_id=f"ring_{ids.digest(*payees, length=10)}", customers=customers, payees=payees, devices=devices,
        payments=len(mine), amount_paise=sum(p["amount_paise"] or 0 for p in mine), disputed=sorted(disputed),
        new_device=sorted(fresh), first_at=min(times), last_at=max(times), pairs=sorted(pairs),
    )
    ring.incidents = {u: i for u in customers if (i := top_incident(conn, u))}
    return ring


def draw(ring: Ring) -> Drawing:
    payees = [Node(f"p:{p}", "payee", p, focus=True) for p in ring.payees]
    devices = [Node(f"d:{d}", "device", d, focus=True, flags=["used by more than one ring customer"])
               for d in ring.devices]
    people = []
    for u in ring.customers:
        flags = (["disputed a payment"] if u in ring.disputed else []) + (
            ["paid from a device first seen that day"] if u in ring.new_device else [])
        people.append(Node(f"c:{u}", "customer", u, flags=flags,
                           href=f"/incidents/{ring.incidents[u]}" if u in ring.incidents else None))
    edges = [Edge(f"c:{u}", node, "alert" if u in ring.disputed and node.startswith("p:") else "context",
                  "paid" if node.startswith("p:") else "paid from") for u, node in ring.pairs]
    return columns([("Payees new to the bank", payees + devices), ("Customers", people)], edges, width=700)
