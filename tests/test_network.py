"""Payee fan-in rule, incident neighbourhoods and payment rings: prior-only, context only, never mixing customers."""

from bankguard.core import db
from bankguard.detect.rules import detect
from bankguard.network import neighbourhood, rings
from bankguard.pipeline import analyse
from helpers import ev, habit

DAY = 1440


def pay(user: str, minute: float, payee: str, payment: str, device: str = "D-home", late: float = 0.1, **extra):
    return ev("payment_initiated", minute, user, late=late, device_id=device, payment_id=payment, payee_id=payee,
              amount_paise=1_000_000, **extra)


def world(*others, victim_payee: str = "PY-mule") -> list:
    """Records start 20 days back; U1 has a normal history, then pays `victim_payee` for the first time at T0."""
    start = ev("login_success", -20 * DAY, "U0", session_id="S0", device_id="D0", ip="10.0.0.9")
    return [start, *habit("U1"), *others, pay("U1", 0, victim_payee, "P-U1", device="D-new")]


def fan_in(events):
    return [a for a in detect(events).alerts if a.rule_id == "payment.payee_fan_in"]


def test_fan_in_fires_on_a_new_payee_others_just_started_paying_and_cites_only_this_customer():
    events = world(pay("U2", -3 * DAY, "PY-mule", "P-U2"), pay("U3", -1 * DAY, "PY-mule", "P-U3"))
    [alert] = fan_in(events)
    trigger = next(e for e in events if e.payment_id == "P-U1")
    assert alert.user_id == "U1" and alert.evidence_event_ids == [trigger.event_id]
    assert "2 other customers" in alert.detail
    incident = next(i for i in analyse(events, None).incidents if "P-U1" in {e.payment_id for e in i.context.events})
    assert {e.user_id for e in incident.context.events} == {"U1"}  # a shared payee never mixes customers


def test_two_customers_paying_one_new_payee_in_the_same_hour_stay_apart():
    others = [pay("U2", -3 * DAY, "PY-mule", "P-U2"), pay("U3", -1 * DAY, "PY-mule", "P-U3")]
    events = world(*others) + habit("U5") + [pay("U5", 10, "PY-mule", "P-U5", device="D-new5")]
    assert {a.user_id for a in fan_in(events)} == {"U1", "U5"}
    for incident in analyse(events, None).incidents:
        assert len({e.user_id for e in incident.context.events}) == 1


def test_fan_in_ignores_a_payee_the_bank_has_seen_since_its_first_days():
    events = world(pay("U4", -19 * DAY, "PY-mule", "P-U4"), pay("U2", -3 * DAY, "PY-mule", "P-U2"),
                   pay("U3", -1 * DAY, "PY-mule", "P-U3"))
    assert fan_in(events) == []


def test_fan_in_needs_records_that_had_arrived_before_the_payment():
    late = pay("U3", -1 * DAY, "PY-mule", "P-U3", late=2 * DAY)  # happened before, arrived after
    assert fan_in(world(pay("U2", -3 * DAY, "PY-mule", "P-U2"), late)) == []
    assert len(fan_in(world(pay("U2", -3 * DAY, "PY-mule", "P-U2"), pay("U3", -1 * DAY, "PY-mule", "P-U3")))) == 1


def test_fan_in_skips_customers_without_enough_history():
    events = [ev("login_success", -20 * DAY, "U0", session_id="S0", device_id="D0", ip="10.0.0.9"),
              pay("U2", -3 * DAY, "PY-mule", "P-U2"), pay("U3", -1 * DAY, "PY-mule", "P-U3"),
              pay("U9", 0, "PY-mule", "P-U9")]
    assert fan_in(events) == []


def _ring_events():
    start = ev("login_success", -20 * DAY, "U0", session_id="S0", device_id="D0", ip="10.0.0.9")
    mule = [pay(u, -i * DAY, "PY-mule", f"P-{u}", device=f"D-{u}-new") for i, u in enumerate(("U1", "U2", "U3"), 1)]
    first_use = [ev("login_success", -i * DAY - 5, u, session_id=f"S-{u}", device_id=f"D-{u}-new", ip="203.0.113.7")
                 for i, u in enumerate(("U1", "U2", "U3"), 1)]
    shop = [pay(u, -i * DAY, "PY-shop", f"Q-{u}", device=f"D-{u}") for i, u in enumerate(("U4", "U5", "U6"), 1)]
    shop_history = [ev("login_success", -18 * DAY, u, session_id=f"H-{u}", device_id=f"D-{u}", ip="10.0.0.1")
                    for u in ("U4", "U5", "U6")]
    old = [pay(u, -19 * DAY + i, "PY-old", f"R-{u}") for i, u in enumerate(("U7", "U8", "U9"))]
    disputed = ev("dispute_opened", -DAY + 60, "U1", payment_id="P-U1", attrs={"reason": "not_recognised"})
    return [start, *mule, *first_use, *shop, *shop_history, *old, disputed]


def test_rings_separate_a_mule_from_a_new_shop_by_signs_not_by_verdict(conn):
    db.insert_events(conn, _ring_events())
    found = {tuple(r.payees): r for r in rings.rings(conn)}
    assert set(found) == {("PY-mule",), ("PY-shop",)}  # PY-old was paid from the first days on record
    mule, shop = found[("PY-mule",)], found[("PY-shop",)]
    assert mule.customers == ["U1", "U2", "U3"] and mule.disputed == ["U1"] and mule.new_device == ["U1", "U2", "U3"]
    assert shop.disputed == [] and shop.new_device == []
    assert [r.ring_id for r in rings.rings(conn)] == [r.ring_id for r in rings.rings(conn)]  # seeded, stable
    assert {(u, n) for u, n in mule.pairs} == {("U1", "p:PY-mule"), ("U2", "p:PY-mule"), ("U3", "p:PY-mule")}


def test_neighbourhood_lists_other_payers_and_marks_a_shared_address_as_context(conn):
    events = _ring_events() + [ev("login_success", -2 * DAY, "U5", session_id="S-x", device_id="D-U5", ip="203.0.113.7")]
    db.insert_events(conn, events)
    entities = {"customers": ["U1"], "devices": ["D-U1-new"], "addresses": ["203.0.113.7"], "payees": ["PY-mule"]}
    nb = neighbourhood.neighbourhood(conn, entities, events[1].occurred_at)
    by_kind = {(n.via_kind, n.user_id) for n in nb.neighbours}
    assert {("payee", "U2"), ("payee", "U3"), ("address", "U2"), ("address", "U5")} <= by_kind
    assert "new to the bank" in nb.payee_notes["PY-mule"]
    address = next(n for n in nb.drawing.nodes if n.kind == "address")
    assert any("never joins" in f for f in address.flags)
