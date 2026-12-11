from bankguard.correlate.graph import correlate
from bankguard.detect.rules import collapse, detect
from bankguard.pipeline import analyse
from helpers import ev, habit, takeover


def run(events):
    groups = collapse(detect(events).alerts)
    return groups, *correlate(groups, events)


def users(cluster):
    return {g.user_id for g in cluster.groups}


def test_shared_ip_never_joins_two_customers():
    office = "198.51.100.24"
    events = [*habit("U1"), *habit("U2"), *takeover("U1", ip=office),
              *takeover("U2", at=2, session="S2", device="D2", ip=office, payment="P2")]
    _, clusters, links = run(events)
    assert all(len(users(c)) == 1 for c in clusters)
    cross = [x for x in links if [r.kind for r in x.reasons] == ["same_ip"]]
    assert cross and all(x.status == "weak" for x in cross)  # kept, so the separation can be explained


def test_shared_device_needs_an_exact_link_to_join_customers():
    events = [*habit("U1"), *habit("U2"), *takeover("U1", device="D-x", ip="203.0.113.5"),
              *takeover("U2", at=1, session="S2", device="D-x", ip="203.0.113.5", payment="P2")]
    _, clusters, links = run(events)
    assert all(len(users(c)) == 1 for c in clusters)
    shared = [x for x in links if any(r.kind == "same_device_other_user" for r in x.reasons)]
    assert shared and all(x.status != "joined" for x in shared)


def test_dispute_joins_the_session_through_its_payment_and_explains_why():
    events = [*habit(), *takeover(), ev("dispute_opened", 3000, payment_id="P-bad", attrs={"reason": "not_recognised"})]
    _, clusters, links = run(events)
    cluster = next(c for c in clusters if any(g.rule_id == "dispute.opened" for g in c.groups))
    assert {"auth.new_device_login", "dispute.opened"} <= {g.rule_id for g in cluster.groups}
    ids = {g.group_id: g.rule_id for g in cluster.groups}
    link = next(x for x in links if {ids.get(x.a), ids.get(x.b)} == {"auth.new_device_login", "dispute.opened"})
    assert [(r.kind, r.key, r.value) for r in link.reasons] == [("same_session", "session_id", "S-new")]


def test_repeats_collapse_inside_the_window_and_keep_every_id():
    fails = [ev("login_failure", m, device_id="D1") for m in (0, 1, 2, 3, 4, 5)]
    later = [ev("login_failure", 200 + m, device_id="D1") for m in (0, 1, 2, 3)]
    alerts = detect([*fails, *later]).alerts
    groups = [g for g in collapse(alerts) if g.rule_id == "auth.failed_burst"]
    assert [len(g.alert_ids) for g in groups] == [3, 1]  # adjacent windows stay separate
    assert {a for g in groups for a in g.alert_ids} == {a.alert_id for a in alerts}


def test_chain_of_sessions_cannot_grow_without_limit():
    chain = []
    for i in range(12):  # every session is 50 minutes after the last, on the same new device
        chain += [ev("login_failure", i * 50 + k * 0.5, session_id=None, device_id="D1") for k in range(4)]
        chain += [ev("login_success", i * 50 + 3, session_id=f"S{i}", device_id=f"D{i}"),
                  ev("payment_initiated", i * 50 + 4, session_id=f"S{i}", device_id="D1", payment_id=f"P{i}",
                     amount_paise=9_900_000)]
    _, clusters, links = run([*habit(), *chain])
    assert len(clusters) > 1
    assert max(len({s for g in c.groups for s in g.session_ids}) for c in clusters) <= 3
    assert any(x.status == "blocked" and "limit" in x.blocked_by for x in links)


def test_late_login_still_joins_by_session():
    events = [*habit(), *takeover()]
    late = events[-3].model_copy(update={"ingested_at": "2026-03-12T00:00:00.000Z"})
    _, clusters, _ = run([*events[:-3], late, *events[-2:],
                          ev("dispute_opened", 3000, payment_id="P-bad", attrs={"reason": "not_recognised"})])
    cluster = next(c for c in clusters if any(g.rule_id == "dispute.opened" for g in c.groups))
    assert "auth.new_device_login" in {g.rule_id for g in cluster.groups}


def test_two_settlements_need_two_payment_ids():
    def settle(payment, minute):
        return ev("payment_settled", minute, payment_id=payment, order_id="O1", amount_paise=100, session_id="S1")

    repeated = detect([settle("P1", 0), settle("P1", 5)]).alerts
    doubled = detect([settle("P1", 0), settle("P2", 5)]).alerts
    assert not repeated
    assert [a.rule_id for a in doubled] == ["payment.duplicate_settlement"]


def test_incident_id_survives_a_rebuild_with_new_evidence():
    events = [*habit(), *takeover()]
    first = analyse(events, None).incidents
    known = {i.incident_id: {a for g in i.groups for a in g.alert_ids} for i in first}
    more = [*events, ev("dispute_opened", 3000, payment_id="P-bad", attrs={"reason": "not_recognised"})]
    second = analyse(more, None, previous=known).incidents
    target = next(i for i in second if i.disputed_payments)
    assert target.incident_id in known
