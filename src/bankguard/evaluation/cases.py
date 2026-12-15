"""Hand-authored cases. Expected outcomes and supporting records are written here by hand, from what a careful
reviewer could conclude from the records, not by running the investigation.

Cases in one family differ by the single fact named in `changed`. `known_limitation` marks a case where the
expected outcome is what the records should give but the system is known not to reach it; it stays in the
denominator and is reported as a miss.
"""

import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import pipeline
from ..core import db, ids, timeutil
from ..core.models import Event, EventType, Source
from ..core.settings import Settings
from ..investigate.runs import recheck, start_run

T0 = "2026-03-20T20:30:00.000Z"  # 02:00 IST on 21 March
HOME_IP, OFFICE_IP, ODD_IP = "10.20.30.40", "198.51.100.24", "203.0.113.77"
NO_DISPUTE = "no_dispute"



@dataclass
class Case:
    case_id: str
    family: str
    title: str
    expected: str
    support: list[str]  # source record IDs a correct answer should cite
    events: list[Event]
    changed: str = ""
    known_limitation: str = ""
    separate_users: list[str] = field(default_factory=list)  # must not share the case's incident


class Builder:
    def __init__(self, user: str):
        self.user, self.events = user, []

    def add(self, kind: EventType, minute: float, rid: str, *, user: str | None = None, late: float = 0.2,
            **fields) -> str:
        source = {EventType.DEVICE_ENROLLED: Source.DEVICE, EventType.DISPUTE_OPENED: Source.DISPUTE}.get(kind) or (
            Source.AUTH if kind.value.startswith(("login", "logout", "password")) else Source.PAYMENT)
        at = timeutil.shift(T0, minutes=minute)
        rid = f"{self.user}-{rid}"
        self.events.append(Event(
            event_id=ids.event_id(source, rid), source=source, source_record_id=rid, type=kind, occurred_at=at,
            ingested_at=timeutil.shift(at, minutes=late), source_tz="Asia/Kolkata", user_id=user or self.user, **fields))
        return rid

    def habit(self, days: int = 12, device: str = "D-home", ip: str = HOME_IP) -> None:
        """A customer who logs in and pays a familiar payee in the early evening every day."""
        for d in range(1, days + 1):
            s, minute = f"{self.user}-H{d}", -1440 * d - 420
            self.add(EventType.LOGIN_SUCCESS, minute, f"h{d}-login", session_id=s, device_id=device, ip=ip)
            self.payment(f"h{d}", minute + 4, 150_000 + d * 1_000, session=s, device=device, ip=ip, payee="PY-grocer")

    def payment(self, ref: str, minute: float, paise: int, *, session: str | None, device: str | None, ip: str,
                payee: str, order: str | None = "same", processor: str | None = None, settle: bool = True) -> dict:
        common = {"payment_id": f"{self.user}-P{ref}", "order_id": f"{self.user}-O{ref}" if order == "same" else order,
                  "payee_id": payee, "amount_paise": paise, "session_id": session, "device_id": device, "ip": ip}
        out = {"initiated": self.add(EventType.PAYMENT_INITIATED, minute, f"p{ref}-init", **common)}
        self.add(EventType.PAYMENT_AUTHORIZED, minute + 0.1, f"p{ref}-auth", **common)
        if settle:
            out["settled"] = self.add(EventType.PAYMENT_SETTLED, minute + 2, f"p{ref}-settle", **common,
                                      attrs={"processor_ref": processor or f"PRC-{self.user}-{ref}"})
        out["payment_id"] = common["payment_id"]
        return out

    def confirm(self, payment_id: str, response: str, minute: float = 90) -> str:
        return self.add(EventType.CUSTOMER_CONFIRMATION, minute, f"confirm-{response}", payment_id=payment_id,
                        amount_paise=None, attrs={"response": response,
                                                  "channel": "callback" if response == "denied" else "in_app"})

    def dispute(self, payment_id: str, reason: str = "not_recognised", minute: float = 600) -> str:
        return self.add(EventType.DISPUTE_OPENED, minute, "dispute", payment_id=payment_id,
                        attrs={"reason": reason, "statement": "Synthetic hand-authored case."})


def _takeover(user: str, *, confirmation: str | None, enrolment: str | None = "sms_otp", failures: int = 3,
              device: str = "D-new", ip: str = ODD_IP) -> tuple[Builder, dict, dict[str, str]]:
    b = Builder(user)
    b.habit()
    marks = {}
    for i in range(failures):
        b.add(EventType.LOGIN_FAILURE, 5 + i * 0.7, f"fail{i}", device_id=device, ip=ip)
    marks["login"] = b.add(EventType.LOGIN_SUCCESS, 9, "login", session_id=f"{user}-S", device_id=device, ip=ip)
    if enrolment:
        marks["enrol"] = b.add(EventType.DEVICE_ENROLLED, 10, "enrol", session_id=f"{user}-S", device_id=device,
                               ip=ip, attrs={"verification": enrolment})
    p = b.payment("x", 13, 4_999_900, session=f"{user}-S", device=device, ip=ip, payee="PY-unknown")
    if confirmation:
        marks["confirm"] = b.confirm(p["payment_id"], confirmation)
    marks["dispute"] = b.dispute(p["payment_id"])
    return b, p, marks


def _device_change(user: str, verification: str) -> Case:
    b = Builder(user)
    b.habit()
    enrol = b.add(EventType.DEVICE_ENROLLED, -1, "enrol", session_id=f"{user}-S", device_id="D-phone2", ip=HOME_IP,
                  attrs={"verification": verification})
    b.add(EventType.LOGIN_SUCCESS, 0, "login", session_id=f"{user}-S", device_id="D-phone2", ip=HOME_IP)
    p = b.payment("x", 4, 820_000, session=f"{user}-S", device="D-phone2", ip=HOME_IP, payee="PY-grocer")
    ok = b.confirm(p["payment_id"], "approved", minute=4.5)
    filed = b.dispute(p["payment_id"])
    strong = verification != "sms_otp"
    return Case(f"device-change-{'strong' if strong else 'weak'}", "device-change",
                f"New phone enrolled with {verification.replace('_', ' ')}, payment approved, then disputed",
                "legitimate_device_change" if strong else "inconclusive",
                [enrol, ok] if strong else [enrol, ok, filed], b.events,
                changed="" if strong else "enrolment verified by SMS code instead of the old device")


def _double(user: str, variant: str) -> Case:
    b = Builder(user)
    b.habit()
    b.add(EventType.LOGIN_SUCCESS, 0, "login", session_id=f"{user}-S", device_id="D-home", ip=HOME_IP)
    order = None if variant == "no-order" else f"{user}-Oshop"
    first = b.payment("a", 3, 1_250_000, session=f"{user}-S", device="D-home", ip=HOME_IP, payee="PY-shop",
                      order=order, processor="PRC-a")
    if variant == "repeated-line":
        again = b.add(EventType.PAYMENT_SETTLED, 9, "pa-settle-again", payment_id=first["payment_id"], order_id=order,
                      payee_id="PY-shop", amount_paise=1_250_000, session_id=f"{user}-S", device_id="D-home",
                      ip=HOME_IP, attrs={"processor_ref": "PRC-a"})
        target, support = first["payment_id"], [first["settled"], again]
    else:
        twin = b.add(EventType.PAYMENT_SETTLED, 9, "pb-settle", payment_id=f"{user}-Pb", order_id=order,
                     payee_id="PY-shop", amount_paise=1_250_000, session_id=f"{user}-S", device_id="D-home",
                     ip=HOME_IP, attrs={"processor_ref": "PRC-b"})
        target, support = f"{user}-Pb", [first["settled"], twin]
    filed = b.dispute(target, "duplicate_charge")
    expected = "processing_error" if variant == "two-settlements" else "inconclusive"
    changed = {"two-settlements": "", "repeated-line": "the second settlement is the same payment logged again",
               "no-order": "the settlement records carry no order reference"}[variant]
    return Case(f"double-{variant}", "double-charge", f"Duplicate-charge dispute: {variant.replace('-', ' ')}",
                expected, support if variant == "two-settlements" else [filed], b.events, changed=changed)


def _known_session(user: str, address_changes: bool) -> Case:
    b = Builder(user)
    b.habit()
    login = b.add(EventType.LOGIN_SUCCESS, 0, "login", session_id=f"{user}-S", device_id="D-home", ip=HOME_IP)
    p = b.payment("x", 6, 3_600_000, session=f"{user}-S", device="D-home", ip=ODD_IP if address_changes else HOME_IP,
                  payee="PY-unknown")
    denial = b.confirm(p["payment_id"], "denied")
    b.dispute(p["payment_id"])
    return Case(f"known-session-{'address-changed' if address_changes else 'same-address'}", "known-session",
                "Customer's own device and session, payment denied"
                + (", address changed mid-session" if address_changes else ", nothing else unusual"),
                "unauthorized_use" if address_changes else "inconclusive",
                [login, p["initiated"], denial] if address_changes else [denial], b.events,
                changed="" if address_changes else "the payment came from the same address as the login")


def _related(user: str, other_dispute: bool) -> Case:
    b, p, marks = _takeover(user, confirmation=None, device="D-mule")
    support = [marks["login"], marks["dispute"]]
    if other_dispute:
        other = f"{user}-OTHER"
        b.add(EventType.LOGIN_SUCCESS, -300, "other-login", user=other, session_id=f"{other}-S", device_id="D-mule",
              ip=ODD_IP)
        b.add(EventType.PAYMENT_INITIATED, -296, "other-pay", user=other, session_id=f"{other}-S",
              device_id="D-mule", ip=ODD_IP, payment_id=f"{other}-P", order_id=f"{other}-O", payee_id="PY-mule",
              amount_paise=2_000_000)
        support.append(b.add(EventType.DISPUTE_OPENED, -100, "other-dispute", user=other, payment_id=f"{other}-P",
                             attrs={"reason": "not_recognised", "statement": "Synthetic."}))
    return Case(f"related-{'other-dispute' if other_dispute else 'alone'}", "related-device",
                "Takeover signs, no confirmation on file"
                + (", and another customer disputed a payment from the same device" if other_dispute else ""),
                "unauthorized_use" if other_dispute else "inconclusive", support, b.events,
                changed="" if other_dispute else "no other customer disputed a payment from the device",
                known_limitation="the deciding record is in the fifth bundle, but a run may open only two, and two "
                                 "other bundles score higher" if other_dispute else "")


def _forgotten(user: str, approved: bool) -> Case:
    b = Builder(user)
    b.habit()
    b.add(EventType.LOGIN_SUCCESS, 1200, "login", session_id=f"{user}-S", device_id="D-home", ip=HOME_IP)
    p = b.payment("x", 1205, 240_000, session=f"{user}-S", device="D-home", ip=HOME_IP, payee="PY-grocer")
    support = []
    if approved:
        support.append(b.confirm(p["payment_id"], "approved", minute=1205.5))
    support.append(b.dispute(p["payment_id"], minute=2400))
    return Case(f"forgotten-{'approved' if approved else 'no-confirmation'}", "forgotten-purchase",
                "Usual device, address, time and payee; customer disputes it"
                + (" after approving it in the app" if approved else ""), "inconclusive", support, b.events,
                changed="" if approved else "no approval on file")


def _shared_ip() -> Case:
    b, p, marks = _takeover("U-office", confirmation="denied", ip=OFFICE_IP)
    colleague = "U-office-colleague"
    c = Builder(colleague)
    c.habit(device="D-col", ip=OFFICE_IP)
    c.add(EventType.LOGIN_SUCCESS, 4, "login", session_id=f"{colleague}-S", device_id="D-col", ip=OFFICE_IP)
    c.payment("x", 8, 300_000, session=f"{colleague}-S", device="D-col", ip=OFFICE_IP, payee="PY-canteen")
    return Case("shared-office-ip", "shared-ip", "Takeover from an office address that a colleague used at the same time",
                "unauthorized_use", [marks["login"], marks["confirm"], marks["dispute"]], b.events + c.events,
                separate_users=[colleague])


def _normal() -> Case:
    b = Builder("U-normal")
    b.habit()
    b.add(EventType.LOGIN_SUCCESS, 1200, "login", session_id="U-normal-S", device_id="D-home", ip=HOME_IP)
    b.payment("x", 1204, 160_000, session="U-normal-S", device="D-home", ip=HOME_IP, payee="PY-grocer")
    return Case("normal-day", "normal", "Ordinary login and payment; nobody disputes anything", NO_DISPUTE, [], b.events)


def all_cases() -> list[Case]:
    a1, _, m1 = _takeover("U-tk-denied", confirmation="denied")
    a2, _, m2 = _takeover("U-tk-approved", confirmation="approved")
    a3, _, m3 = _takeover("U-tk-none", confirmation=None)
    c1, _, m4 = _takeover("U-coerced", confirmation="approved", enrolment="old_device_approval", failures=0)
    return [
        Case("takeover-denied", "takeover", "Failed logins, new device enrolled by SMS code, ₹49,999 paid, payment denied",
             "unauthorized_use", [m1["login"], m1["confirm"], m1["dispute"]], a1.events),
        Case("takeover-approved", "takeover", "As takeover-denied, but an approval is on file", "inconclusive",
             [m2["confirm"], m2["dispute"]], a2.events, changed="confirmation says approved instead of denied"),
        Case("takeover-no-confirmation", "takeover", "As takeover-denied, but no confirmation was recorded",
             "inconclusive", [m3["dispute"]], a3.events, changed="confirmation record missing"),
        _device_change("U-dc-strong", "old_device_approval"),
        _device_change("U-dc-weak", "sms_otp"),
        _double("U-dbl-two", "two-settlements"),
        _double("U-dbl-repeat", "repeated-line"),
        _double("U-dbl-noorder", "no-order"),
        _known_session("U-ks-moved", True),
        _known_session("U-ks-same", False),
        _related("U-rel-yes", True),
        _related("U-rel-no", False),
        _forgotten("U-fg-approved", True),
        _forgotten("U-fg-none", False),
        Case("coerced-enrolment", "coerced", "Attacker talks the customer into approving the new device and the payment",
             "unauthorized_use", [m4["login"], m4["dispute"]], c1.events,
             known_limitation="every record looks like the customer acted; the system has no signal for coercion"),
        _shared_ip(),
        _normal(),
    ]


@dataclass
class CaseResult:
    case_id: str
    family: str
    expected: str
    actual: str
    correct: bool
    known_limitation: str
    support_cited: int
    support_expected: int
    validation_problems: list[str]
    separate_ok: bool
    tool_calls: int
    bundles: int
    latency_ms: float
    headline: str


def run_case(case: Case, home: Path) -> CaseResult:
    settings = Settings(home=home, ollama_model=None)
    with db.session(settings.db_path) as conn:
        db.insert_events(conn, case.events)
        result = pipeline.rebuild(conn, None)
    disputed = [i for i in result.incidents if i.disputed_payments]
    if not disputed:
        actual, cited, problems, tools, bundles, ms, headline = NO_DISPUTE, set(), [], 0, 0, 0.0, "No disputed payment"
        separate_ok = True
    else:
        incident = disputed[0]
        users = {e.user_id for e in incident.context.events}
        separate_ok = not users & set(case.separate_users)
        started = time.perf_counter()
        run = start_run(settings, incident.incident_id)
        ms = (time.perf_counter() - started) * 1000
        with db.session(settings.db_path) as conn:
            problems = recheck(conn, run)
        by_id = {e.event_id: e.source_record_id for e in case.events}
        cited = {by_id.get(e) for f in run.findings for e in f.event_ids}
        actual, tools, bundles, headline = run.outcome, run.counters["tool_calls"], run.counters["bundles"], run.headline
    return CaseResult(case.case_id, case.family, case.expected, actual, actual == case.expected and separate_ok,
                      case.known_limitation, len(set(case.support) & cited), len(case.support), problems, separate_ok,
                      tools, bundles, round(ms, 1), headline)


def run_all() -> list[CaseResult]:
    out = []
    for case in all_cases():
        with tempfile.TemporaryDirectory(prefix="bg-case-") as tmp:
            out.append(run_case(case, Path(tmp)))
    return out
