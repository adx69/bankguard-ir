"""Typed claims. Each has a finder that proposes citations and a check that the citations support it.

`supports` looks only at the cited events and the case scope, so a fabricated or irrelevant
citation fails no matter how the claim was produced.
"""

from collections.abc import Callable
from dataclasses import dataclass

from ..core import timeutil
from ..core.models import Event, EventType
from ..ranking.score import STRONG
from .evidence import Scope

Rows = dict[str, list[Event]]
CITED_HISTORY = 10
MIN_HISTORY = 5


@dataclass(frozen=True)
class Predicate:
    id: str
    bundles: tuple[str, ...]
    find: Callable[[Rows, Scope], list[Event]]
    supports: Callable[[list[Event], Scope], bool]
    statement: Callable[[list[Event], Scope], str]


def _of(events: list[Event], kind: EventType) -> list[Event]:
    return [e for e in events if e.type is kind]


def _login(rows: Rows, s: Scope) -> Event | None:
    found = [e for e in _of(rows.get("session_events", []), EventType.LOGIN_SUCCESS) if e.occurred_at <= s.payment_at]
    return found[-1] if found else None


# --- dispute (intake) ---
def _dispute(reason: str) -> dict:
    return {
        "find": lambda rows, s: [e for e in rows.get("case_dispute", []) if e.attrs.get("reason") == reason][:1],
        "supports": lambda ev, s: bool(ev) and all(
            e.type is EventType.DISPUTE_OPENED and e.payment_id == s.payment and e.user_id == s.user
            and e.attrs.get("reason") == reason for e in ev),
    }


# --- session history ---
def _find_unseen(rows: Rows, s: Scope) -> list[Event]:
    login = _login(rows, s)
    earlier = [e for e in rows.get("earlier_logins", []) if login and e.session_id != login.session_id
               and e.occurred_at < login.occurred_at and e.device_id]
    if not login or not login.device_id or login.device_id in {e.device_id for e in earlier}:
        return []
    return [login, *earlier[-CITED_HISTORY:]]


def _supports_unseen(ev: list[Event], s: Scope) -> bool:
    login = [e for e in ev if e.session_id == s.session and e.type is EventType.LOGIN_SUCCESS]
    earlier = [e for e in ev if e.session_id != s.session]
    return (len(login) == 1 and len(earlier) >= MIN_HISTORY and bool(login[0].device_id)
            and all(e.type is EventType.LOGIN_SUCCESS and e.user_id == s.user and e.device_id
                    and e.device_id != login[0].device_id and e.occurred_at < login[0].occurred_at for e in earlier))


def _find_failures(rows: Rows, s: Scope) -> list[Event]:
    login = _login(rows, s)
    return [e for e in rows.get("login_failures", []) if login and e.occurred_at < login.occurred_at]


def _supports_failures(ev: list[Event], s: Scope) -> bool:
    floor = timeutil.shift(s.payment_at, hours=-1)
    return len(ev) >= 3 and all(e.type is EventType.LOGIN_FAILURE and e.user_id == s.user
                                and floor <= e.occurred_at < s.payment_at for e in ev)


def _find_address(rows: Rows, s: Scope) -> list[Event]:
    login = _login(rows, s)
    paid = [e for e in rows.get("session_events", [])
            if e.payment_id == s.payment and e.type is EventType.PAYMENT_INITIATED]
    return [login, paid[0]] if login and paid and login.ip and paid[0].ip and login.ip != paid[0].ip else []


def _supports_address(ev: list[Event], s: Scope) -> bool:
    login, paid = _of(ev, EventType.LOGIN_SUCCESS), _of(ev, EventType.PAYMENT_INITIATED)
    return (len(ev) == 2 and len(login) == len(paid) == 1 and s.session is not None
            and login[0].session_id == paid[0].session_id == s.session and paid[0].payment_id == s.payment
            and None not in (login[0].ip, paid[0].ip) and login[0].ip != paid[0].ip)


# --- device ---
def _find_known(rows: Rows, s: Scope) -> list[Event]:
    pool = rows.get("device_use") or rows.get("earlier_logins", [])
    return [e for e in pool if s.device and e.device_id == s.device and e.session_id != s.session][-3:]


def _supports_known(ev: list[Event], s: Scope) -> bool:
    return bool(ev) and all(e.type is EventType.LOGIN_SUCCESS and e.user_id == s.user and s.device is not None
                            and e.device_id == s.device and e.session_id != s.session
                            and e.occurred_at < s.payment_at for e in ev)


def _enrolment(strong: bool) -> dict:
    def fits(e: Event, s: Scope) -> bool:
        return (e.type is EventType.DEVICE_ENROLLED and e.user_id == s.user and s.device is not None
                and s.session is not None and e.device_id == s.device and e.session_id == s.session
                and e.attrs.get("verification") is not None
                and (e.attrs["verification"] in STRONG) == strong)

    return {"find": lambda rows, s: [e for e in rows.get("device_registry", []) if fits(e, s)][:1],
            "supports": lambda ev, s: bool(ev) and all(fits(e, s) for e in ev)}


# --- payment ---
def _find_double(rows: Rows, s: Scope) -> list[Event]:
    settled = {e.payment_id: e for e in reversed(rows.get("order_settlements", []))}
    mine = settled.pop(s.payment, None)
    others = [e for e in settled.values() if mine and e.attrs.get("processor_ref") != mine.attrs.get("processor_ref")]
    return [mine, others[-1]] if mine and others else []


def _supports_double(ev: list[Event], s: Scope) -> bool:
    refs = {e.attrs.get("processor_ref") for e in ev}
    return (len(ev) == 2 and all(e.type is EventType.PAYMENT_SETTLED and e.user_id == s.user for e in ev)
            and len({e.payment_id for e in ev}) == 2 and s.payment in {e.payment_id for e in ev}
            and len({e.order_id for e in ev}) == 1 and ev[0].order_id is not None
            and len(refs) == 2 and None not in refs and len({e.amount_paise for e in ev}) == 1)


def _find_single(rows: Rows, s: Scope) -> list[Event]:
    settled = rows.get("order_settlements", [])
    return settled if settled and {e.payment_id for e in settled} == {s.payment} else []


def _supports_single(ev: list[Event], s: Scope) -> bool:
    return bool(ev) and all(e.type is EventType.PAYMENT_SETTLED and e.payment_id == s.payment
                            and e.order_id is not None and e.order_id == s.order for e in ev)


# --- confirmation ---
def _answer(response: str) -> dict:
    def fits(e: Event, s: Scope) -> bool:
        return (e.type is EventType.CUSTOMER_CONFIRMATION and e.payment_id == s.payment and e.user_id == s.user
                and e.attrs.get("response") == response)

    return {"find": lambda rows, s: [e for e in rows.get("payment_confirmations", []) if fits(e, s)][:1],
            "supports": lambda ev, s: bool(ev) and all(fits(e, s) for e in ev)}


# --- related accounts ---
def _others(template: str) -> dict:
    return {"find": lambda rows, s: rows.get(template, [])[:5],
            "supports": lambda ev, s: bool(ev) and all(
                e.type is EventType.DISPUTE_OPENED and e.user_id != s.user and e.payment_id != s.payment for e in ev)}


def _when(e: Event) -> str:
    return timeutil.show(e.occurred_at, e.source_tz)


PREDICATES: dict[str, Predicate] = {p.id: p for p in (
    Predicate("dispute_not_recognised", ("intake",), **_dispute("not_recognised"),
              statement=lambda ev, s: f"The customer reported on {_when(ev[0])} that they do not recognise this payment."),
    Predicate("dispute_duplicate_charge", ("intake",), **_dispute("duplicate_charge"),
              statement=lambda ev, s: f"The customer reported on {_when(ev[0])} that they were charged twice."),
    Predicate("login_on_unseen_device", ("session_history",), _find_unseen, _supports_unseen,
              lambda ev, s: f"The session's login used a device that does not appear in the customer's last "
                            f"{len(ev) - 1} earlier logins."),
    Predicate("failed_logins_before_login", ("session_history",), _find_failures, _supports_failures,
              lambda ev, s: f"{len(ev)} failed logins came in the hour before this payment."),
    Predicate("session_address_changed", ("session_history",), _find_address, _supports_address,
              lambda ev, s: "The network address changed between the session's login and the payment."),
    Predicate("device_known_before", ("device_enrollment", "session_history"), _find_known, _supports_known,
              lambda ev, s: "The customer had already used this device in an earlier session."),
    Predicate("enrolment_strong_in_session", ("device_enrollment",), **_enrolment(True),
              statement=lambda ev, s: "The device was enrolled in this session with strong verification "
                                      f"({ev[0].attrs['verification'].replace('_', ' ')})."),
    Predicate("enrolment_weak_in_session", ("device_enrollment",), **_enrolment(False),
              statement=lambda ev, s: "The device was enrolled in this session with only a one-time code by SMS."),
    Predicate("two_settlements_one_order", ("payment_lifecycle",), _find_double, _supports_double,
              lambda ev, s: f"Order {ev[0].order_id} was settled twice, as payments "
                            f"{' and '.join(sorted(e.payment_id for e in ev))}, with different processor references."),
    Predicate("single_settlement", ("payment_lifecycle",), _find_single, _supports_single,
              lambda ev, s: "Only one payment was settled for this order"
                            + (f"; {len(ev)} log lines repeat it." if len(ev) > 1 else ".")),
    Predicate("customer_denied_payment", ("customer_confirmation",), **_answer("denied"),
              statement=lambda ev, s: f"The customer denied this exact payment when asked on {_when(ev[0])}."),
    Predicate("customer_approved_payment", ("customer_confirmation",), **_answer("approved"),
              statement=lambda ev, s: f"An approval for this exact payment was recorded on {_when(ev[0])}."),
    Predicate("device_linked_to_other_disputes", ("related_scope",), **_others("device_other_disputes"),
              statement=lambda ev, s: f"The same device made payments that {len({e.user_id for e in ev})} other "
                                      "customer(s) disputed."),
    Predicate("payee_linked_to_other_disputes", ("related_scope",), **_others("payee_other_disputes"),
              statement=lambda ev, s: f"The same payee received payments that {len({e.user_id for e in ev})} other "
                                      "customer(s) disputed."),
)}
