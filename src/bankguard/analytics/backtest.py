"""Rule backtesting: rerun detection over the stored records with one rule's parameters changed.

Nothing is saved. Features stay prior-only, because detection replays records in arrival order exactly as the
pipeline does. A dispute that follows an alert is a customer's claim, not proof, and an alert with no dispute
after it is not shown to be a false alarm: missing is not evidence.
"""

import copy
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

from ..core import timeutil
from ..core.db import all_events
from ..core.models import Alert, Event, EventType
from ..core.settings import load_config
from ..detect.rules import detect

FIXED = ("title", "points", "behavioural")  # scoring and wording are not detection parameters
MAX_LISTED = 25


def tunable(rule_id: str) -> dict[str, int | float]:
    spec = load_config("rules")["rules"][rule_id]
    return {k: v for k, v in spec.items() if k not in FIXED and isinstance(v, int | float) and not isinstance(v, bool)}


def parse(rule_id: str, given: dict[str, str]) -> tuple[dict[str, int | float], list[str]]:
    """The variant's parameters and any problems. Integers stay integers; each value stays within the factors."""
    cfg = load_config("analytics")["backtest"]
    values, problems = {}, []
    for name, current in tunable(rule_id).items():
        text = (given.get(name) or "").strip()
        if not text:
            values[name] = current
            continue
        try:
            value = int(text) if isinstance(current, int) else float(text)
        except ValueError:
            problems.append(f"{name}: '{text}' is not a {'whole number' if isinstance(current, int) else 'number'}")
            continue
        low, high = current * cfg["min_factor"], current * cfg["max_factor"]
        if not low <= value <= high:
            problems.append(f"{name}: {value} is outside {low:g} to {high:g} ({cfg['min_factor']:g}x to "
                            f"{cfg['max_factor']:g}x the current {current})")
            continue
        values[name] = value
    return values, problems


@dataclass
class Side:
    alerts: int = 0
    customers: int = 0
    followed: int = 0  # the same customer disputed a payment soon after

    @property
    def not_followed(self) -> int:
        return self.alerts - self.followed


@dataclass
class Listed:
    alert: Alert
    followed: bool


@dataclass
class Backtest:
    rule_id: str
    title: str
    current_params: dict
    variant_params: dict
    current: Side
    variant: Side
    added: list[Listed] = field(default_factory=list)
    removed: list[Listed] = field(default_factory=list)
    added_total: int = 0
    removed_total: int = 0
    days: list[tuple[str, int, int]] = field(default_factory=list)
    window_days: int = 3
    events: int = 0


def _disputes(events: list[Event]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for e in events:
        if e.type == EventType.DISPUTE_OPENED:
            out.setdefault(e.user_id, []).append(e.occurred_at)
    return out


def run(conn: sqlite3.Connection, rule_id: str, variant_params: dict) -> Backtest:
    rules = load_config("rules")
    window = load_config("analytics")["backtest"]["dispute_window_days"]
    events = all_events(conn)
    variant_cfg = copy.deepcopy(rules)
    variant_cfg["rules"][rule_id].update(variant_params)
    keyed = lambda alerts: {(a.rule_id, a.trigger_event_id): a for a in alerts if a.rule_id == rule_id}  # noqa: E731
    current = keyed(detect(events, rules).alerts)
    variant = current if variant_params == tunable(rule_id) else keyed(detect(events, variant_cfg).alerts)
    disputes = _disputes(events)

    def followed(a: Alert) -> bool:
        until = timeutil.shift(a.occurred_at, days=window)
        return any(a.occurred_at <= at <= until for at in disputes.get(a.user_id, []))

    def side(alerts: dict) -> Side:
        return Side(len(alerts), len({a.user_id for a in alerts.values()}), sum(followed(a) for a in alerts.values()))

    added = sorted((variant[k] for k in variant.keys() - current.keys()), key=lambda a: a.occurred_at)
    removed = sorted((current[k] for k in current.keys() - variant.keys()), key=lambda a: a.occurred_at)
    per_day_cur = Counter(a.occurred_at[:10] for a in current.values())
    per_day_var = Counter(a.occurred_at[:10] for a in variant.values())
    days = sorted(per_day_cur.keys() | per_day_var.keys())
    return Backtest(rule_id=rule_id, title=rules["rules"][rule_id]["title"], current_params=tunable(rule_id),
                    variant_params=variant_params, current=side(current), variant=side(variant),
                    added=[Listed(a, followed(a)) for a in added[:MAX_LISTED]],
                    removed=[Listed(a, followed(a)) for a in removed[:MAX_LISTED]],
                    added_total=len(added), removed_total=len(removed),
                    days=[(d, per_day_cur[d], per_day_var[d]) for d in days], window_days=window, events=len(events))
