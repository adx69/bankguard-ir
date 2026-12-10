"""Typed records shared by every stage."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Source(StrEnum):
    AUTH = "auth"
    DEVICE = "device"
    PAYMENT = "payment"
    DISPUTE = "dispute"


class EventType(StrEnum):
    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILURE = "login_failure"
    LOGOUT = "logout"
    PASSWORD_RESET = "password_reset"  # noqa: S105
    DEVICE_ENROLLED = "device_enrolled"
    DEVICE_REMOVED = "device_removed"
    PAYMENT_INITIATED = "payment_initiated"
    PAYMENT_AUTHORIZED = "payment_authorized"
    PAYMENT_SETTLED = "payment_settled"
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_REVERSED = "payment_reversed"
    CUSTOMER_CONFIRMATION = "customer_confirmation"
    DISPUTE_OPENED = "dispute_opened"


class Event(BaseModel):
    """One normalised record. Missing source fields stay None; they are never guessed."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    source: Source
    source_record_id: str
    type: EventType
    occurred_at: str
    ingested_at: str
    source_tz: str
    user_id: str
    session_id: str | None = None
    device_id: str | None = None
    ip: str | None = None
    host: str | None = None
    payment_id: str | None = None
    order_id: str | None = None
    payee_id: str | None = None
    amount_paise: int | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)


class Alert(BaseModel):
    alert_id: str
    rule_id: str
    rule_version: str
    trigger_event_id: str
    evidence_event_ids: list[str]
    occurred_at: str
    user_id: str
    session_id: str | None = None
    device_id: str | None = None
    ip: str | None = None
    payment_ids: list[str] = Field(default_factory=list)
    order_id: str | None = None
    entity_key: str
    detail: str


class AlertGroup(BaseModel):
    """A unique alert: repeats of one rule on one entity inside a window."""

    group_id: str
    rule_id: str
    entity_key: str
    first_at: str
    last_at: str
    user_id: str
    alert_ids: list[str]
    event_ids: list[str]
    session_ids: list[str] = Field(default_factory=list)
    device_ids: list[str] = Field(default_factory=list)
    ips: list[str] = Field(default_factory=list)
    payment_ids: list[str] = Field(default_factory=list)
    order_ids: list[str] = Field(default_factory=list)
    detail: str
