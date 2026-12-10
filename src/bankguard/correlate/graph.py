"""Link unique alerts and group them into incidents with bounded, explained merges."""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable
from itertools import combinations

import networkx as nx
from pydantic import BaseModel, Field

from ..core import ids, timeutil
from ..core.models import AlertGroup, Event, EventType
from ..core.settings import load_config

EXACT = ("same_payment", "same_session", "same_order")
MAX_WEAK_PER_GROUP = 4


class Reason(BaseModel):
    kind: str
    key: str
    value: str
    weight: float
    note: str


class Link(BaseModel):
    link_id: str
    a: str
    b: str
    weight: float
    reasons: list[Reason]
    status: str = "weak"  # joined | weak | blocked
    blocked_by: str | None = None

    @property
    def exact(self) -> bool:
        return any(r.kind in EXACT for r in self.reasons)


class Cluster(BaseModel):
    groups: list[AlertGroup] = Field(default_factory=list)


def correlate(
    groups: list[AlertGroup], events: Iterable[Event], config: dict | None = None
) -> tuple[list[Cluster], list[Link]]:
    config = config or load_config("rules")
    events = list(events)
    groups = _with_payment_context(groups, events)
    links = _candidates(groups, _hub_sizes(events), config["links"])
    clusters = _merge(groups, links, config)
    return clusters, links


def _with_payment_context(groups: list[AlertGroup], events: list[Event]) -> list[AlertGroup]:
    """A dispute names only a payment. Resolve that payment's session, device and order by exact ID."""
    context: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        if e.payment_id and e.type is not EventType.DISPUTE_OPENED:
            context[e.payment_id].append(e)
    out = []
    for g in groups:
        rows = [e for p in g.payment_ids for e in context.get(p, []) if e.user_id == g.user_id]
        out.append(g.model_copy(update={
            "session_ids": sorted({*g.session_ids, *(e.session_id for e in rows if e.session_id)}),
            "device_ids": sorted({*g.device_ids, *(e.device_id for e in rows if e.device_id)}),
            "order_ids": sorted({*g.order_ids, *(e.order_id for e in rows if e.order_id)}),
        }))
    return out


def _hub_sizes(events: list[Event]) -> dict[str, int]:
    """Distinct customers seen on each device and IP, read off a customer-to-entity graph."""
    graph = nx.Graph()
    for e in events:
        for prefix, value in (("device", e.device_id), ("ip", e.ip)):
            if value:
                graph.add_edge(("user", e.user_id), (prefix, value))
    return {f"{n[0]}:{n[1]}": d for n, d in graph.degree() if n[0] != "user"}


def _hub_factor(size: int) -> float:
    return 1 / (1 + math.log2(max(size, 1)))


def _candidates(groups: list[AlertGroup], hubs: dict[str, int], cfg: dict) -> list[Link]:
    pairs: set[tuple[str, str]] = set()
    by_id = {g.group_id: g for g in groups}

    exact: dict[str, list[AlertGroup]] = defaultdict(list)
    near: dict[str, list[AlertGroup]] = defaultdict(list)
    for g in sorted(groups, key=lambda g: (g.first_at, g.group_id)):
        for name, values in (("p", g.payment_ids), ("s", g.session_ids), ("o", g.order_ids)):
            for v in values:
                exact[f"{name}:{v}"].append(g)
        if g.rule_id == "dispute.opened":
            continue  # a dispute is filed long after the fact, so time closeness means nothing for it
        near[f"user:{g.user_id}"].append(g)
        for name, values in (("device", g.device_ids), ("ip", g.ips)):
            for v in values:
                near[f"{name}:{v}"].append(g)

    limit = cfg["exact_window_days"] * 1440
    for members in exact.values():
        for a, b in combinations(members, 2):
            if abs(timeutil.minutes_between(a.first_at, b.first_at)) <= limit:
                pairs.add(tuple(sorted((a.group_id, b.group_id))))
    for key, members in near.items():
        starts = [m.first_at for m in members]
        for i, a in enumerate(members):
            end = bisect_right(starts, timeutil.shift(a.last_at, minutes=cfg["window_minutes"]))
            start = max(i + 1, bisect_left(starts, a.first_at))
            window = members[start:end]
            if key.startswith("ip:"):
                window = window[:MAX_WEAK_PER_GROUP]  # hubs only need enough links to explain the separation
            pairs.update(tuple(sorted((a.group_id, b.group_id))) for b in window)

    links = []
    for a_id, b_id in sorted(pairs):
        reasons = _reasons(by_id[a_id], by_id[b_id], hubs, cfg)
        if reasons:
            weight = round(min(1.0, sum(r.weight for r in reasons)), 3)
            links.append(Link(link_id=f"lnk_{ids.digest(a_id, b_id, length=12)}", a=a_id, b=b_id,
                              weight=weight, reasons=reasons))
    return links


def _reasons(a: AlertGroup, b: AlertGroup, hubs: dict[str, int], cfg: dict) -> list[Reason]:
    out: list[Reason] = []

    def common(left: list[str], right: list[str]) -> list[str]:
        return sorted(set(left) & set(right))

    def add(kind: str, key: str, value: str, weight: float, note: str) -> None:
        out.append(Reason(kind=kind, key=key, value=value, weight=round(weight, 3), note=note))

    if v := common(a.payment_ids, b.payment_ids):
        add("same_payment", "payment_id", v[0], cfg["same_payment"], "Both alerts cite this payment")
    if v := common(a.session_ids, b.session_ids):
        add("same_session", "session_id", v[0], cfg["same_session"], "Both alerts belong to this session")
    if v := common(a.order_ids, b.order_ids):
        add("same_order", "order_id", v[0], cfg["same_order"], "Both alerts cite this order")
    if out:
        return out
    if "dispute.opened" in (a.rule_id, b.rule_id):
        return []

    devices, addresses = common(a.device_ids, b.device_ids), common(a.ips, b.ips)
    if a.user_id == b.user_id:
        if devices:
            add("same_user_device", "user_id + device_id", f"{a.user_id} + {devices[0]}",
                cfg["same_user_device"], "Same customer on the same device")
        else:
            add("same_user", "user_id", a.user_id, cfg["same_user"], "Same customer, different or unknown device")
    elif devices:
        n = hubs.get(f"device:{devices[0]}", 1)
        add("same_device_other_user", "device_id", devices[0], cfg["same_device_other_user"] * _hub_factor(n),
            f"Device used by {n} customers, so it counts for less")
    if addresses:
        n = hubs.get(f"ip:{addresses[0]}", 1)
        add("same_ip", "ip", addresses[0], cfg["same_ip"] * _hub_factor(n),
            f"Address used by {n} customer{'s' if n != 1 else ''}; an address alone never joins incidents")
    if any(r.kind != "same_ip" for r in out):
        first, second = sorted((a, b), key=lambda g: g.first_at)
        gap = max(0.0, timeutil.minutes_between(first.last_at, second.first_at))
        closeness = cfg["proximity"] * max(0.0, 1 - gap / cfg["window_minutes"])
        if closeness > 0:
            add("proximity", "occurred_at", f"{gap:.0f} min apart", closeness, "Close in time")
    return out


def _merge(groups: list[AlertGroup], links: list[Link], config: dict) -> list[Cluster]:
    """Strongest links first. Each merge must pass every guard; refusals are kept with the reason."""
    threshold, guards = config["links"]["join_threshold"], config["guards"]
    parent = {g.group_id: g.group_id for g in groups}
    members = {g.group_id: [g] for g in groups}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    graph = nx.Graph()
    graph.add_nodes_from(parent)
    for link in sorted(links, key=lambda x: (-x.weight, x.link_id)):
        if link.weight < threshold or all(r.kind == "same_ip" for r in link.reasons):
            continue
        a, b = root(link.a), root(link.b)
        if a != b:
            blocked = _guard([*members[a], *members[b]], link, guards)
            if blocked:
                link.status, link.blocked_by = "blocked", blocked
                continue
            parent[b] = a
            members[a] = [*members[a], *members.pop(b)]
        link.status = "joined"
        graph.add_edge(link.a, link.b, weight=link.weight)

    by_id = {g.group_id: g for g in groups}
    components = [
        Cluster(groups=sorted((by_id[i] for i in c), key=lambda g: (g.first_at, g.group_id)))
        for c in nx.connected_components(graph)
    ]
    return sorted(components, key=lambda c: (c.groups[0].first_at, c.groups[0].group_id))


def _guard(merged: list[AlertGroup], link: Link, guards: dict) -> str | None:
    users = {g.user_id for g in merged}
    if len(users) > guards["max_users_without_exact_link"] and not link.exact:
        return "Different customers with no shared payment, session or order"
    sessions = {s for g in merged for s in g.session_ids}
    if len(sessions) > guards["max_sessions"]:
        return f"Would span {len(sessions)} sessions; the limit is {guards['max_sessions']}"
    timed = [g for g in merged if g.rule_id != "dispute.opened"]
    if timed and not any(r.kind in ("same_payment", "same_order") for r in link.reasons):
        span = timeutil.minutes_between(min(g.first_at for g in timed), max(g.last_at for g in timed))
        if span > guards["max_span_minutes"]:
            return f"Would span {span / 60:.1f} hours; the limit is {guards['max_span_minutes'] / 60:.0f}"
    return None
