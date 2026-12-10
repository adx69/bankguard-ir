"""One behavioural feature row per payment, built from prior records only."""

import math
from dataclasses import dataclass
from statistics import median

from ..core.models import Event, EventType
from ..detect.history import History, hour_share

FEATURE_VERSION = "features-1.0.0"
COLD_START_PAYMENTS = 5
MODEL_FEATURES = (
    "hour_rarity", "device_novel", "device_missing", "ip_novel", "payee_novel",
    "amount_z", "payments_1h", "payments_24h", "failed_logins_1h",
)


@dataclass(frozen=True)
class FeatureRow:
    event_id: str
    payment_id: str
    user_id: str
    occurred_at: str
    prior_payments: int
    values: dict[str, float]
    missing: tuple[str, ...]

    @property
    def cold_start(self) -> bool:
        return self.prior_payments < COLD_START_PAYMENTS


def distinct_payments(events: list[Event]) -> list[Event]:
    """Repeated log lines for one payment count once."""
    return list({e.payment_id: e for e in events}.values())


def robust_z(amount: int, prior: list[int]) -> float | None:
    """Deviation of log(amount) from the customer's median, in robust standard deviations."""
    if not prior:
        return None
    logs = [math.log(a) for a in prior]
    centre = median(logs)
    spread = 1.4826 * median(abs(x - centre) for x in logs)
    return (math.log(amount) - centre) / max(spread, 0.15)  # floor stops tiny histories exploding


def payment_features(event: Event, history: History) -> FeatureRow:
    user, at = event.user_id, event.occurred_at
    payments = distinct_payments(history.prior(user, EventType.PAYMENT_INITIATED, at))
    activity = history.activity(event)
    missing: list[str] = []

    share = hour_share(event, activity)
    if share is None:
        missing.append("hour_rarity")
    # Smoothed towards the 1/12 share that a flat day would give a two-hour window.
    n = len(activity)
    rarity = -math.log(((share or 0) * n + 1) / (n + 12))

    def novelty(name: str, value: str | None, known: set[str | None]) -> float:
        if value is None or not known:
            missing.append(name)
            return 0.0
        return float(value not in known)

    devices = {e.device_id for e in activity if e.device_id}
    ips = {e.ip for e in activity if e.ip}
    payees = {e.payee_id for e in payments if e.payee_id}
    z = robust_z(event.amount_paise or 1, [p.amount_paise for p in payments if p.amount_paise])
    if z is None:
        missing.append("amount_z")

    def recent(minutes: int) -> float:
        rows = history.prior(user, EventType.PAYMENT_INITIATED, at, minutes)
        return float(len({r.payment_id for r in rows} - {event.payment_id}))

    values = {
        "hour_rarity": rarity,
        "device_novel": novelty("device_novel", event.device_id, devices),
        "device_missing": float(event.device_id is None),
        "ip_novel": novelty("ip_novel", event.ip, ips),
        "payee_novel": novelty("payee_novel", event.payee_id, payees),
        "amount_z": max(-6.0, min(12.0, z or 0.0)),
        "payments_1h": recent(60),
        "payments_24h": recent(1440),
        "failed_logins_1h": float(len(history.prior(user, EventType.LOGIN_FAILURE, at, 60))),
    }
    return FeatureRow(
        event_id=event.event_id, payment_id=event.payment_id or "", user_id=user, occurred_at=at,
        prior_payments=len(payments), values=values, missing=tuple(sorted(missing)),
    )
