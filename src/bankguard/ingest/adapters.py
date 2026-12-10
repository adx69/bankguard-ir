"""Four typed adapters. Each maps one source's own record shape to an Event.

Unknown fields are rejected, so a label or generator flag cannot ride along unnoticed.
"""

import ipaddress
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from ..core import ids, money, timeutil
from ..core.models import Event, EventType, Source

Ident = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]{1,64}$")]
MAX_CLOCK_SKEW = timedelta(minutes=5)


def _ip(value: str) -> str:
    return str(ipaddress.ip_address(value))


def _zone(value: str) -> str:
    if not timeutil.valid_zone(value):
        raise ValueError(f"unknown timezone {value!r}")
    return value


Ip = Annotated[str, AfterValidator(_ip)]
Zone = Annotated[str, AfterValidator(_zone)]


class BadRecord(ValueError):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code


class _Raw(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AuthRecord(_Raw):
    rid: Ident
    collected_at: str
    ts: str
    tz: Zone
    evt: Literal["LOGIN", "LOGOUT", "PWD_RESET"]
    outcome: Literal["SUCCESS", "FAILURE"]
    cust: Ident
    sess: Ident | None = None
    dev: Ident | None = None
    ip: Ip | None = None
    host: Ident | None = None
    method: Literal["password", "password_otp", "biometric"] | None = None

    def to_event(self) -> Event:
        kinds = {
            ("LOGIN", "SUCCESS"): EventType.LOGIN_SUCCESS,
            ("LOGIN", "FAILURE"): EventType.LOGIN_FAILURE,
            ("LOGOUT", "SUCCESS"): EventType.LOGOUT,
            ("PWD_RESET", "SUCCESS"): EventType.PASSWORD_RESET,
        }
        kind = kinds.get((self.evt, self.outcome))
        if kind is None:
            raise BadRecord("schema_error", f"{self.evt} cannot have outcome {self.outcome}")
        occurred, ingested = _times(self.ts, self.collected_at)
        return Event(
            event_id=ids.event_id(Source.AUTH, self.rid), source=Source.AUTH, source_record_id=self.rid,
            type=kind, occurred_at=occurred, ingested_at=ingested, source_tz=self.tz, user_id=self.cust,
            session_id=self.sess, device_id=self.dev, ip=self.ip, host=self.host,
            attrs=_drop_none(method=self.method),
        )


class DeviceRecord(_Raw):
    id: Ident
    received: str
    at_ms: int
    zone: Zone
    action: Literal["ENROLL", "REMOVE"]
    customer_id: Ident
    device_id: Ident
    session_id: Ident | None = None
    platform: Literal["android", "ios", "web"] | None = None
    verification: Literal["old_device_approval", "branch_kyc", "sms_otp"] | None = None
    ip: Ip | None = None

    def to_event(self) -> Event:
        try:
            at = datetime.fromtimestamp(self.at_ms / 1000, UTC).isoformat()
        except (OverflowError, OSError, ValueError) as exc:
            raise BadRecord("bad_timestamp", f"at_ms out of range: {self.at_ms}") from exc
        occurred, ingested = _times(at, self.received)
        return Event(
            event_id=ids.event_id(Source.DEVICE, self.id), source=Source.DEVICE, source_record_id=self.id,
            type=EventType.DEVICE_ENROLLED if self.action == "ENROLL" else EventType.DEVICE_REMOVED,
            occurred_at=occurred, ingested_at=ingested, source_tz=self.zone, user_id=self.customer_id,
            session_id=self.session_id, device_id=self.device_id, ip=self.ip,
            attrs=_drop_none(platform=self.platform, verification=self.verification),
        )


class Confirmation(_Raw):
    response: Literal["approved", "denied"]
    channel: Literal["callback", "in_app"]


class PaymentRecord(_Raw):
    entry_id: Ident
    recorded_at: str
    event_at: str
    tz: Zone
    state: Literal["INITIATED", "AUTHORIZED", "SETTLED", "FAILED", "REVERSED", "CONFIRMATION"]
    payment_ref: Ident
    order_ref: Ident | None = None
    amount: str
    currency: str
    customer: Ident
    payee: Ident | None = None
    session: Ident | None = None
    device: Ident | None = None
    ip: Ip | None = None
    processor_ref: Ident | None = None
    confirmation: Confirmation | None = None

    def to_event(self) -> Event:
        if self.currency != "INR":
            raise BadRecord("unsupported_currency", f"only INR is supported, got {self.currency!r}")
        try:
            paise = money.rupees_to_paise(self.amount)
        except ValueError as exc:
            raise BadRecord("bad_amount", str(exc)) from exc
        if (self.state == "CONFIRMATION") != (self.confirmation is not None):
            raise BadRecord("schema_error", "confirmation body must appear exactly on CONFIRMATION records")
        kind = {
            "INITIATED": EventType.PAYMENT_INITIATED,
            "AUTHORIZED": EventType.PAYMENT_AUTHORIZED,
            "SETTLED": EventType.PAYMENT_SETTLED,
            "FAILED": EventType.PAYMENT_FAILED,
            "REVERSED": EventType.PAYMENT_REVERSED,
            "CONFIRMATION": EventType.CUSTOMER_CONFIRMATION,
        }[self.state]
        occurred, ingested = _times(self.event_at, self.recorded_at)
        extra = self.confirmation.model_dump() if self.confirmation else {}
        return Event(
            event_id=ids.event_id(Source.PAYMENT, self.entry_id), source=Source.PAYMENT,
            source_record_id=self.entry_id, type=kind, occurred_at=occurred, ingested_at=ingested,
            source_tz=self.tz, user_id=self.customer, session_id=self.session, device_id=self.device,
            ip=self.ip, payment_id=self.payment_ref, order_id=self.order_ref, payee_id=self.payee,
            amount_paise=paise, attrs=_drop_none(processor_ref=self.processor_ref, **extra),
        )


class DisputeRecord(_Raw):
    dispute_id: Ident
    received_at: str
    filed_at: str
    tz: Zone
    payment_ref: Ident
    customer: Ident
    reason: Literal["not_recognised", "duplicate_charge", "wrong_amount"]
    statement: Annotated[str, StringConstraints(max_length=2000)] = ""

    def to_event(self) -> Event:
        occurred, ingested = _times(self.filed_at, self.received_at)
        return Event(
            event_id=ids.event_id(Source.DISPUTE, self.dispute_id), source=Source.DISPUTE,
            source_record_id=self.dispute_id, type=EventType.DISPUTE_OPENED, occurred_at=occurred,
            ingested_at=ingested, source_tz=self.tz, user_id=self.customer, payment_id=self.payment_ref,
            attrs={"reason": self.reason, "statement": self.statement},
        )


ADAPTERS: dict[Source, type[AuthRecord | DeviceRecord | PaymentRecord | DisputeRecord]] = {
    Source.AUTH: AuthRecord,
    Source.DEVICE: DeviceRecord,
    Source.PAYMENT: PaymentRecord,
    Source.DISPUTE: DisputeRecord,
}


def _drop_none(**values: str | None) -> dict[str, str]:
    return {k: v for k, v in values.items() if v is not None}


def _times(occurred: str, ingested: str) -> tuple[str, str]:
    try:
        a, b = timeutil.parse_aware(occurred), timeutil.parse_aware(ingested)
    except ValueError as exc:
        raise BadRecord("bad_timestamp", str(exc)) from exc
    if b < a - MAX_CLOCK_SKEW:
        raise BadRecord("clock_skew", "record was collected more than 5 minutes before it occurred")
    return timeutil.to_utc_text(a), timeutil.to_utc_text(b)
