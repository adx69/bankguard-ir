"""Prior-only customer history.

Feed events in ingestion order. A lookup for event e then sees only records that had already
arrived, and `before=e.occurred_at` removes anything that happened at or after e.
"""

from bisect import bisect_left, insort
from collections import defaultdict
from collections.abc import Iterable

from ..core import timeutil
from ..core.models import Event, EventType

ACTIVITY = (EventType.LOGIN_SUCCESS, EventType.PAYMENT_INITIATED)


class History:
    def __init__(self) -> None:
        self._by_type: dict[tuple[str, EventType], list[tuple[str, str]]] = defaultdict(list)
        self._events: dict[str, Event] = {}
        self._payee: dict[str, list[tuple[str, str]]] = defaultdict(list)  # payee -> (occurred_at, user_id)
        self.start: str | None = None  # earliest record on file

    def add(self, event: Event) -> None:
        self._events[event.event_id] = event
        self.start = min(self.start or event.occurred_at, event.occurred_at)
        insort(self._by_type[event.user_id, event.type], (event.occurred_at, event.event_id))
        if event.type is EventType.PAYMENT_INITIATED and event.payee_id:
            insort(self._payee[event.payee_id], (event.occurred_at, event.user_id))

    def first_payers(self, payee: str, before: str) -> dict[str, str]:
        """Each customer's first payment to `payee` strictly before `before`, oldest first."""
        rows = self._payee.get(payee, [])
        first: dict[str, str] = {}
        for at, user in rows[:bisect_left(rows, (before, ""))]:
            first.setdefault(user, at)
        return first

    def prior(self, user: str, kind: EventType, before: str, minutes: float | None = None) -> list[Event]:
        """Events of one type strictly before `before`, optionally limited to a trailing window."""
        rows = self._by_type.get((user, kind), [])
        end = bisect_left(rows, (before, ""))
        start = bisect_left(rows, (timeutil.shift(before, minutes=-minutes), "")) if minutes else 0
        return [self._events[event_id] for _, event_id in rows[start:end]]

    def activity(self, event: Event) -> list[Event]:
        """Prior logins and payments outside the current session."""
        found = [e for kind in ACTIVITY for e in self.prior(event.user_id, kind, event.occurred_at)]
        return [e for e in found if event.session_id is None or e.session_id != event.session_id]


def in_arrival_order(events: Iterable[Event]) -> list[Event]:
    return sorted(events, key=lambda e: (e.ingested_at, e.occurred_at, e.event_id))


def local_hour(event: Event) -> float:
    at = timeutil.local(event.occurred_at, event.source_tz)
    return at.hour + at.minute / 60


def hour_share(event: Event, prior: list[Event]) -> float | None:
    """Share of prior events within one hour of this event's local time of day, wrapping midnight."""
    if not prior:
        return None
    hour = local_hour(event)
    near = sum(1 for p in prior if min(abs(local_hour(p) - hour), 24 - abs(local_hour(p) - hour)) <= 1)
    return near / len(prior)
