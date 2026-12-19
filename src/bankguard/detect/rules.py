"""Versioned detection rules and repeat collapse. Every rule sees prior records only."""

from collections.abc import Iterable
from dataclasses import dataclass

from ..core import ids, money, timeutil
from ..core.models import Alert, AlertGroup, Event, EventType
from ..core.settings import load_config
from ..ml.features import FeatureRow, distinct_payments, payment_features, robust_z
from .history import History, hour_share, in_arrival_order


@dataclass
class Detection:
    alerts: list[Alert]
    features: dict[str, FeatureRow]  # keyed by payment_id, first initiation only


def detect(events: Iterable[Event], config: dict | None = None) -> Detection:
    config = config or load_config("rules")
    history, alerts, features = History(), [], {}
    for event in in_arrival_order(events):
        alerts.extend(_evaluate(event, history, config))
        if event.type is EventType.PAYMENT_INITIATED and event.payment_id not in features:
            features[event.payment_id] = payment_features(event, history)
        history.add(event)
    return Detection(alerts, features)


def _evaluate(e: Event, history: History, config: dict) -> list[Alert]:
    rules, version, found = config["rules"], config["version"], []

    def fire(rule_id: str, entity: str, detail: str, evidence: Iterable[Event] = ()) -> None:
        related = [*evidence, e]
        found.append(Alert(
            alert_id=ids.alert_id(rule_id, version, e.event_id), rule_id=rule_id, rule_version=version,
            trigger_event_id=e.event_id, evidence_event_ids=sorted({x.event_id for x in related}),
            occurred_at=e.occurred_at, user_id=e.user_id, session_id=e.session_id, device_id=e.device_id,
            ip=e.ip, payment_ids=sorted({x.payment_id for x in related if x.payment_id}),
            order_id=e.order_id, entity_key=entity, detail=detail,
        ))

    if e.type is EventType.LOGIN_FAILURE:
        rule = rules["auth.failed_burst"]
        recent = history.prior(e.user_id, e.type, e.occurred_at, rule["window_minutes"])
        if len(recent) + 1 >= rule["threshold"]:
            fire("auth.failed_burst", e.user_id,
                 f"{len(recent) + 1} failed logins within {rule['window_minutes']} minutes", recent)

    elif e.type is EventType.LOGIN_SUCCESS:
        prior = history.prior(e.user_id, e.type, e.occurred_at)
        rule = rules["auth.new_device_login"]
        if (e.device_id and len(prior) >= rule["min_history_logins"]
                and e.device_id not in {p.device_id for p in prior}):
            fire("auth.new_device_login", f"{e.user_id}|{e.device_id}",
                 f"Device not used in any of the {len(prior)} earlier logins on record")
        rule = rules["auth.unusual_hour"]
        share = hour_share(e, prior)
        if len(prior) >= rule["min_history_logins"] and share <= rule["max_hour_share"]:
            fire("auth.unusual_hour", e.user_id,
                 f"{share:.0%} of {len(prior)} earlier logins were within an hour of this time of day")

    elif e.type is EventType.PAYMENT_INITIATED:
        rule = rules["device.enrolled_before_payment"]
        enrolled = [
            d for d in history.prior(e.user_id, EventType.DEVICE_ENROLLED, e.occurred_at, rule["window_minutes"])
            if e.device_id and d.device_id == e.device_id
        ]
        if enrolled:
            gap = timeutil.minutes_between(enrolled[-1].occurred_at, e.occurred_at)
            fire("device.enrolled_before_payment", f"{e.user_id}|{e.device_id}",
                 f"Payment came {gap:.0f} minutes after this device was enrolled", enrolled)

        rule = rules["payment.amount_outlier"]
        amounts = [p.amount_paise for p in
                   distinct_payments(history.prior(e.user_id, e.type, e.occurred_at)) if p.amount_paise]
        if len(amounts) >= rule["min_history_payments"]:
            z = robust_z(e.amount_paise or 1, amounts)
            if z >= rule["robust_z"]:
                fire("payment.amount_outlier", e.user_id,
                     f"{money.show(e.amount_paise)} is {z:.1f} robust deviations above {len(amounts)} earlier payments")
        elif (e.amount_paise or 0) >= rule["cold_start_amount_paise"]:
            fire("payment.amount_outlier", e.user_id,
                 f"{money.show(e.amount_paise)} is over the fixed limit used when history is short "
                 f"({len(amounts)} earlier payments)")

        rule = rules["payment.payee_fan_in"]
        prior_payments = distinct_payments(history.prior(e.user_id, e.type, e.occurred_at))
        if (e.payee_id and len(prior_payments) >= rule["min_history_payments"]
                and e.payee_id not in {p.payee_id for p in prior_payments}):
            first = history.first_payers(e.payee_id, e.occurred_at)
            since = timeutil.shift(e.occurred_at, days=-rule["window_days"])
            others = [u for u, at in first.items() if u != e.user_id and at >= since]
            debut = min(first.values(), default=None)
            # Only a payee that was absent for the first `quiet_days` on record counts as new to the bank.
            quiet = debut and history.start and timeutil.minutes_between(history.start, debut) >= rule["quiet_days"] * 1440
            if quiet and len(others) >= rule["other_new_payers"] and len(others) == len(first):
                # Other customers' records stay out of the evidence, so an incident never mixes customers.
                # Keyed per customer: repeats collapse for one person, never across two who share a payee.
                fire("payment.payee_fan_in", f"{e.user_id}|{e.payee_id}",
                     f"First payment to a payee new to the bank: {len(others)} other customers started paying it "
                     f"in the previous {rule['window_days']} days")

        rule = rules["payment.velocity"]
        recent = history.prior(e.user_id, e.type, e.occurred_at, rule["window_minutes"])
        distinct = {p.payment_id for p in recent} | {e.payment_id}
        if len(distinct) >= rule["threshold"]:
            fire("payment.velocity", e.user_id,
                 f"{len(distinct)} payments within {rule['window_minutes']} minutes", recent)

    elif e.type is EventType.PAYMENT_SETTLED and e.order_id:
        rule = rules["payment.duplicate_settlement"]
        twins = [
            p for p in history.prior(e.user_id, e.type, e.occurred_at, rule["window_minutes"])
            if p.order_id == e.order_id and p.payment_id != e.payment_id
        ]
        if twins:
            fire("payment.duplicate_settlement", e.order_id,
                 f"Order {e.order_id} has {len({t.payment_id for t in twins}) + 1} settled payments", twins)

    elif e.type is EventType.DISPUTE_OPENED:
        fire("dispute.opened", e.payment_id or e.event_id,
             f"Dispute reason: {e.attrs.get('reason', 'not given').replace('_', ' ')}")
    return found


def collapse(alerts: Iterable[Alert], config: dict | None = None) -> list[AlertGroup]:
    """Fold repeats into the first alert of the window. Windows do not slide, so groups stay bounded."""
    window = (config or load_config("rules"))["collapse"]["window_minutes"]
    open_groups: dict[tuple[str, str], list[Alert]] = {}
    closed: list[list[Alert]] = []
    for alert in sorted(alerts, key=lambda a: (a.occurred_at, a.alert_id)):
        key = (alert.rule_id, alert.entity_key)
        members = open_groups.get(key)
        if members and timeutil.minutes_between(members[0].occurred_at, alert.occurred_at) <= window:
            members.append(alert)
        else:
            open_groups[key] = [alert]
            closed.append(open_groups[key])
    return [_group(members) for members in closed]


def _group(members: list[Alert]) -> AlertGroup:
    first = members[0]

    def gather(values: Iterable[str | None]) -> list[str]:
        return sorted({v for v in values if v})

    repeat = f" (repeated {len(members)} times)" if len(members) > 1 else ""
    return AlertGroup(
        group_id=ids.group_id(first.rule_id, first.entity_key, first.alert_id), rule_id=first.rule_id,
        entity_key=first.entity_key, first_at=first.occurred_at, last_at=members[-1].occurred_at,
        user_id=first.user_id, alert_ids=[m.alert_id for m in members],
        event_ids=gather(x for m in members for x in m.evidence_event_ids),
        session_ids=gather(m.session_id for m in members), device_ids=gather(m.device_id for m in members),
        ips=gather(m.ip for m in members), payment_ids=gather(p for m in members for p in m.payment_ids),
        order_ids=gather(m.order_id for m in members), detail=members[-1].detail + repeat,
    )
