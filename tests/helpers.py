"""Small event builder for unit tests. Times are minutes after a fixed UTC start."""

from itertools import count

from bankguard.core import ids, timeutil
from bankguard.core.models import Event, EventType, Source

T0 = "2026-03-10T06:00:00.000Z"
_n = count()

SOURCES = {
    EventType.DEVICE_ENROLLED: Source.DEVICE, EventType.DEVICE_REMOVED: Source.DEVICE,
    EventType.DISPUTE_OPENED: Source.DISPUTE,
}


def ev(kind: str, minute: float, user: str = "U1", *, late: float = 0.1, rid: str | None = None, **fields) -> Event:
    kind = EventType(kind)
    source = SOURCES.get(kind) or (Source.AUTH if kind.value.startswith(("log", "pass")) else Source.PAYMENT)
    rid = rid or f"r{next(_n)}"
    at = timeutil.shift(T0, minutes=minute)
    return Event(
        event_id=ids.event_id(source, rid), source=source, source_record_id=rid, type=kind, occurred_at=at,
        ingested_at=timeutil.shift(at, minutes=late), source_tz="Asia/Kolkata", user_id=user, **fields,
    )


def habit(user: str = "U1", days: int = 12, device: str = "D-home", ip: str = "10.0.0.1", amount: int = 50_000) -> list[Event]:
    """One login and one payment at the same hour each day before T0."""
    out = []
    for d in range(1, days + 1):
        s = f"{user}-S{d}"
        out.append(ev("login_success", -1440 * d, user, session_id=s, device_id=device, ip=ip))
        out.append(ev("payment_initiated", -1440 * d + 5, user, session_id=s, device_id=device, ip=ip,
                      payment_id=f"{user}-P{d}", payee_id="PY1", amount_paise=amount + d * 100))
    return out


def takeover(user: str = "U1", at: float = 0, session: str = "S-new", device: str = "D-new", ip: str = "203.0.113.5",
             payment: str = "P-bad") -> list[Event]:
    return [
        ev("login_success", at, user, session_id=session, device_id=device, ip=ip),
        ev("payment_initiated", at + 3, user, session_id=session, device_id=device, ip=ip, payment_id=payment,
           order_id=f"O-{payment}", payee_id="PY-new", amount_paise=4_999_900),
        ev("payment_settled", at + 4, user, session_id=session, device_id=device, ip=ip, payment_id=payment,
           order_id=f"O-{payment}", payee_id="PY-new", amount_paise=4_999_900),
    ]
