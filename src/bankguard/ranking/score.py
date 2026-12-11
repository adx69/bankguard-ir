"""Transparent 0-100 priority points. Not a probability, and no model writes any part of it."""

from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import BaseModel

from ..core import money, timeutil
from ..core.models import AlertGroup, Event, EventType
from ..core.settings import load_config
from ..ml.features import FeatureRow
from ..ml.model import Anomaly

STRONG = ("old_device_approval", "branch_kyc")


class Factor(BaseModel):
    key: str
    title: str
    max: float
    points: float
    reason: str
    missing: bool = False
    event_ids: list[str] = []


class Deduction(BaseModel):
    key: str
    title: str
    points: float
    reason: str
    event_ids: list[str] = []


class Score(BaseModel):
    version: str
    as_of: str
    total: float
    factors: list[Factor]
    deductions: list[Deduction]
    notes: list[str] = []

    @property
    def why_not_higher(self) -> list[Factor]:
        return sorted((f for f in self.factors if f.max - f.points >= 0.5), key=lambda f: f.points - f.max)


@dataclass
class IncidentContext:
    """Everything the score may look at, already limited to one incident."""

    groups: list[AlertGroup]
    events: list[Event]  # payments, sessions and enrolments tied to the incident
    earlier_payee_payments: int
    disputed: bool
    as_of: str
    anomalies: list[tuple[FeatureRow, Anomaly | None]]
    model_status: str = "available"


def priority(ctx: IncidentContext, use_ml: bool = True) -> Score:
    cfg = load_config("scoring")
    factors = [
        _source_quality(ctx, cfg), *_rules_and_anomaly(ctx, cfg, use_ml), _cross_source(ctx, cfg),
        _amount(ctx, cfg), _scope(ctx, cfg), _recency(ctx, cfg), _device(ctx, cfg), _continuity(ctx, cfg),
    ]
    deductions, notes = _deductions(ctx, cfg)
    total = round(sum(f.points for f in factors) - sum(d.points for d in deductions), 1)
    return Score(version=cfg["version"], as_of=ctx.as_of, total=max(0.0, min(100.0, total)),
                 factors=factors, deductions=deductions, notes=notes)


def _make(cfg: dict, key: str, points: float, reason: str, *, missing: bool = False,
          events: Iterable[Event | str] = ()) -> Factor:
    spec = cfg["factors"][key]
    ids = sorted({e if isinstance(e, str) else e.event_id for e in events})
    return Factor(key=key, title=spec["title"], max=spec["max"], missing=missing, reason=reason, event_ids=ids,
                  points=round(max(0.0, min(spec["max"], points)), 1))


def _source_quality(ctx: IncidentContext, cfg: dict) -> Factor:
    spec, events = cfg["factors"]["source_quality"], ctx.events
    if not events:
        return _make(cfg, "source_quality", 0, "No source records were found for this incident", missing=True)
    prompt = [e for e in events if timeutil.minutes_between(e.occurred_at, e.ingested_at) <= spec["prompt_minutes"]]
    linked = [e for e in events if e.type is EventType.DISPUTE_OPENED or e.session_id or e.type is EventType.LOGIN_FAILURE]
    share = (len(prompt) + len(linked)) / (2 * len(events))
    return _make(cfg, "source_quality", spec["max"] * share,
                 f"{len(prompt)} of {len(events)} records arrived promptly; {len(linked)} carry the expected links")


def _rules_and_anomaly(ctx: IncidentContext, cfg: dict, use_ml: bool) -> list[Factor]:
    rules = load_config("rules")["rules"]
    fired = sorted({g.rule_id for g in ctx.groups}, key=lambda r: (-rules[r]["points"], r))
    spec = cfg["factors"]["rule_strength"]
    shares = [1.0, spec["second_share"]] + [spec["rest_share"]] * len(fired)
    parts = {r: rules[r]["points"] * s for r, s in zip(fired, shares, strict=False)}
    listing = " + ".join(f"{rules[r]['title'].lower()} {p:g}" for r, p in parts.items())
    strength = _make(cfg, "rule_strength", sum(parts.values()), listing[:1].upper() + listing[1:],
                     events=[e for g in ctx.groups for e in g.event_ids])

    spec = cfg["factors"]["behavioural_anomaly"]
    known = [(row, a) for row, a in ctx.anomalies if a is not None]
    if not use_ml:
        anomaly = _make(cfg, "behavioural_anomaly", 0, "Model not used in this score", missing=True)
    elif ctx.model_status != "available":
        anomaly = _make(cfg, "behavioural_anomaly", 0, ctx.model_status, missing=True)
    elif not ctx.anomalies:
        anomaly = _make(cfg, "behavioural_anomaly", 0, "No payment in this incident, so there is nothing to compare",
                        missing=True)
    elif not known:
        n = max(row.prior_payments for row, _ in ctx.anomalies)
        anomaly = _make(cfg, "behavioural_anomaly", 0,
                        f"Cold start: only {n} earlier payments, too few to describe usual behaviour", missing=True)
    else:
        row, top = max(known, key=lambda x: x[1].strength)
        gross = spec["max"] * top.strength
        same = min(gross, spec["overlap"] * sum(p for r, p in parts.items() if rules[r]["behavioural"]))
        side = "above" if top.flagged else "below"
        reason = f"Anomaly score {top.score:.2f}, {side} the {top.threshold:.2f} review threshold, gives {gross:.1f}"
        if same:
            reason += f"; less {same:.1f} already counted under rule strength"
        anomaly = _make(cfg, "behavioural_anomaly", gross - same, reason, events=[row.event_id])
    return [strength, anomaly]


def _cross_source(ctx: IncidentContext, cfg: dict) -> Factor:
    sources = sorted({e.source.value for e in ctx.events})
    table = cfg["factors"]["cross_source"]["by_sources"]
    return _make(cfg, "cross_source", table[len(sources)],
                 f"{len(sources)} source{'s' if len(sources) != 1 else ''} hold linked records: {', '.join(sources)}")


def _amount(ctx: IncidentContext, cfg: dict) -> Factor:
    paid = {e.payment_id: e for e in ctx.events if e.payment_id and e.amount_paise}
    if not paid:
        return _make(cfg, "asset_sensitivity", 0, "No payment amount is linked", missing=True)
    total = sum(e.amount_paise for e in paid.values())
    points = next(p for floor, p in cfg["factors"]["asset_sensitivity"]["bands_paise"] if total >= floor)
    return _make(cfg, "asset_sensitivity", points,
                 f"{money.show(total)} across {len(paid)} payment{'s' if len(paid) != 1 else ''}", events=paid.values())


def _scope(ctx: IncidentContext, cfg: dict) -> Factor:
    payments = {e.payment_id for e in ctx.events if e.payment_id}
    users = {e.user_id for e in ctx.events}
    extra = max(0, len(payments) - 1) + max(0, len(users) - 1)
    return _make(cfg, "scope", extra * cfg["factors"]["scope"]["per_extra"],
                 f"{len(users)} customer{'s' if len(users) != 1 else ''} and {len(payments)} "
                 f"payment{'s' if len(payments) != 1 else ''} involved")


def _recency(ctx: IncidentContext, cfg: dict) -> Factor:
    spec = cfg["factors"]["recency"]
    last = max([e.occurred_at for e in ctx.events] or [g.last_at for g in ctx.groups])
    hours = max(0.0, timeutil.minutes_between(last, ctx.as_of) / 60)
    return _make(cfg, "recency", spec["max"] * (1 - hours / spec["fades_after_hours"]),
                 f"Latest linked record is {hours:.0f} hours before the data cut-off")


def _enrolments(ctx: IncidentContext) -> list[Event]:
    return [e for e in ctx.events if e.type is EventType.DEVICE_ENROLLED]


def _device(ctx: IncidentContext, cfg: dict) -> Factor:
    enrolled = _enrolments(ctx)
    if not enrolled:
        return _make(cfg, "device_trust", 0, "No enrolment record for this device. Unknown, so it adds nothing",
                     missing=True)
    weak = [e for e in enrolled if e.attrs.get("verification") not in STRONG]
    if weak:
        return _make(cfg, "device_trust", cfg["factors"]["device_trust"]["max"],
                     "Device was enrolled with weak verification (one-time code by SMS)", events=weak)
    return _make(cfg, "device_trust", 0, "Device was enrolled with strong verification", events=enrolled)


def _continuity(ctx: IncidentContext, cfg: dict) -> Factor:
    logins = {e.session_id: e for e in ctx.events if e.type is EventType.LOGIN_SUCCESS and e.session_id}
    payments = [e for e in ctx.events if e.type is EventType.PAYMENT_INITIATED]
    pairs = [(logins[p.session_id], p) for p in payments if p.session_id in logins]
    if not pairs:
        return _make(cfg, "session_continuity", 0, "No login and payment share a session, so this was not checked",
                     missing=True)
    for login, p in pairs:
        if login.ip and p.ip and login.ip != p.ip:
            return _make(cfg, "session_continuity", 6, "Network address changed between login and payment",
                         events=[login, p])
        if login.device_id and p.device_id and login.device_id != p.device_id:
            return _make(cfg, "session_continuity", 6, "Device changed between login and payment", events=[login, p])
    return _make(cfg, "session_continuity", 0, "Login and payment share one device and address",
                 events=[e for pair in pairs for e in pair])


def _deductions(ctx: IncidentContext, cfg: dict) -> tuple[list[Deduction], list[str]]:
    spec, found, notes = cfg["deductions"], [], []

    def take(key: str, reason: str, events: list[Event]) -> None:
        found.append(Deduction(key=key, title=spec[key]["title"], points=spec[key]["points"], reason=reason,
                               event_ids=sorted(e.event_id for e in events)))

    enrolled = _enrolments(ctx)
    if enrolled and all(e.attrs.get("verification") in STRONG for e in enrolled):
        take("strong_enrolment", "Verified through an existing device or at a branch", enrolled)
    approved = [e for e in ctx.events
                if e.type is EventType.CUSTOMER_CONFIRMATION and e.attrs.get("response") == "approved"]
    if approved and ctx.disputed:
        notes.append("The customer both approved and disputed this payment. No points were removed for the approval.")
    elif approved:
        take("customer_approved", "Approval is tied to the same payment ID", approved)
    if ctx.earlier_payee_payments >= spec["familiar_payee"]["min_earlier_payments"]:
        take("familiar_payee", f"Customer paid this payee {ctx.earlier_payee_payments} times before", [])
    reversed_ = [e for e in ctx.events if e.type is EventType.PAYMENT_REVERSED]
    if reversed_:
        take("reversed", "A reversal record exists", reversed_)
    room = cfg["limits"]["max_deduction"]
    for d in found:
        d.points = min(d.points, room)
        room -= d.points
    return [d for d in found if d.points > 0], notes
