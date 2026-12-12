"""Deterministic mode, contracts, tools and validation."""

import sqlite3

import pytest

from bankguard.core import db
from bankguard.investigate.budget import Limits
from bankguard.investigate.engine import Investigation
from bankguard.investigate.evidence import BUNDLES, QUERIES, EvidenceTools, build_scope
from bankguard.investigate.runs import case_events, list_runs, recheck, start_run
from bankguard.investigate.validate import validate_run
from helpers import confirmation, dispute, enrolment, ev, habit, make_case, takeover

BASE = [*habit(), *takeover()]


def outcome(home, *events, **kwargs):
    settings, incident = make_case(home, *events)
    return start_run(settings, incident, **kwargs)


def predicates(run):
    return {f.predicate for f in run.findings}


def test_unauthorized_use_needs_a_sign_and_an_independent_denial(tmp_path):
    run = outcome(tmp_path, *BASE, confirmation("denied"), dispute())
    assert run.outcome == "unauthorized_use" and all(u.reason == "not_checked" for u in run.unknowns)
    assert {"login_on_unseen_device", "customer_denied_payment", "dispute_not_recognised"} <= predicates(run)


def test_removing_the_confirmation_leaves_an_unknown_not_a_verdict(tmp_path):
    run = outcome(tmp_path, *BASE, dispute())
    assert run.outcome == "inconclusive" and run.needs_review
    gap = next(u for u in run.unknowns if u.slot == "independent_denial")
    assert gap.reason == "no_record" and gap.checked_queries and "not evidence of fraud" in gap.explanation


def test_approval_alone_cannot_settle_a_dispute(tmp_path):
    run = outcome(tmp_path, *BASE, confirmation("approved"), dispute())
    assert run.outcome == "inconclusive" and run.conflicts and run.needs_review


def test_device_change_needs_strong_enrolment_in_the_same_session(tmp_path):
    good = outcome(tmp_path / "a", *BASE, enrolment("branch_kyc"), confirmation("approved"), dispute())
    assert good.outcome == "legitimate_device_change" and good.conflicts  # the dispute is still shown as a conflict
    for i, record in enumerate((enrolment("sms_otp"), enrolment("branch_kyc", session="S-other"),
                                enrolment("branch_kyc", session=None))):
        assert outcome(tmp_path / f"b{i}", *BASE, record, confirmation("approved"), dispute()).outcome == "inconclusive"


def settled(payment, minute, order="O1", processor="X1"):
    return ev("payment_settled", minute, payment_id=payment, order_id=order, session_id="S9", device_id="D-home",
              amount_paise=5_000, attrs={"processor_ref": processor} if processor else {})


def test_duplicate_processing_needs_two_payments_not_two_log_lines(tmp_path):
    complaint = dispute("duplicate_charge", "PB")
    double = outcome(tmp_path / "a", *habit(), settled("PA", 0), settled("PB", 5, processor="X2"), complaint)
    assert double.outcome == "processing_error" and double.counters["bundles"] == 1  # stops early
    lines = outcome(tmp_path / "b", *habit(), settled("PB", 0), settled("PB", 5), complaint)
    assert lines.outcome == "inconclusive" and "single_settlement" in predicates(lines)
    same_processor = outcome(tmp_path / "c", *habit(), settled("PA", 0), settled("PB", 5), complaint)
    assert same_processor.outcome == "inconclusive"


def test_missing_order_reference_is_reported_as_a_missing_field(tmp_path):
    run = outcome(tmp_path, *habit(), settled("PA", 0, order=None), settled("PB", 5, order=None, processor="X2"),
                  dispute("duplicate_charge", "PB"))
    gap = next(u for u in run.unknowns if u.slot == "double_settlement")
    assert run.outcome == "inconclusive" and gap.reason == "missing_field" and "order" in gap.explanation


def test_confirmation_for_another_payment_does_not_count(tmp_path):
    run = outcome(tmp_path, *BASE, confirmation("denied", payment="P-other"), dispute())
    assert run.outcome == "inconclusive" and "customer_denied_payment" not in predicates(run)


def test_session_takeover_on_a_known_device_is_seen_by_address_change(tmp_path):
    events = [*habit(),
              ev("login_success", 0, session_id="S9", device_id="D-home", ip="10.0.0.1"),
              ev("payment_initiated", 9, session_id="S9", device_id="D-home", ip="203.0.113.7", payment_id="P-bad",
                 amount_paise=9_000_000)]
    run = outcome(tmp_path, *events, confirmation("denied"), dispute())
    assert run.outcome == "unauthorized_use" and "session_address_changed" in predicates(run)


@pytest.mark.parametrize("change", ["approved", "removed"])
def test_replay_changes_one_record_and_keeps_both_runs(tmp_path, change):
    settings, incident = make_case(tmp_path, *BASE, confirmation("denied"), dispute())
    original = start_run(settings, incident)
    replay = start_run(settings, incident, overlay=change, parent=original.run_id)
    assert (original.outcome, replay.outcome) == ("unauthorized_use", "inconclusive")
    with db.session(settings.db_path) as conn:
        stored = list_runs(conn, incident)
        assert [r.run_id for r in stored] == [original.run_id, replay.run_id]
        assert stored[0] == original and stored[1].parent_run_id == original.run_id
        assert not conn.execute("SELECT 1 FROM events WHERE event_id LIKE 'evt_replay%'").fetchone()
        assert not recheck(conn, original) and not recheck(conn, replay)


def test_budget_holds_and_exhaustion_still_gives_a_reviewable_run(tmp_path):
    settings, incident = make_case(tmp_path, *BASE, confirmation("denied"), dispute())
    conn = db.connect_readonly(settings.db_path)
    scope = build_scope(conn, incident)
    tight = Limits(model_calls=3, bundles=2, tool_calls=3, deadline_seconds=30, fallback_reserve_seconds=5,
                   model_call_timeout_seconds=8)
    run = Investigation(conn, scope, [], run_id="run_x", limits=tight).run()
    assert run.counters["tool_calls"] == 3 and run.outcome == "inconclusive" and run.needs_review
    ticks = iter(range(0, 10_000, 20))
    late = Investigation(conn, scope, [], run_id="run_y", clock=lambda: next(ticks)).run()
    assert late.outcome == "inconclusive" and any("deadline" in s.summary for s in late.trace)


def test_every_bundle_fits_the_tool_budget():
    sizes = sorted((len(b["queries"]) for b in BUNDLES.values()), reverse=True)
    limits = Limits.default()
    assert len(BUNDLES) == 5 and 2 + sum(sizes[: limits.bundles]) <= limits.tool_calls
    assert all("LIMIT :limit" in sql and "ingested_at <= :as_of" in sql for sql, _ in QUERIES.values())


def test_tools_cannot_write_and_reject_unknown_bundles(tmp_path):
    settings, incident = make_case(tmp_path, *BASE, dispute())
    conn = db.connect_readonly(settings.db_path)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM events")
    tools = EvidenceTools(conn, build_scope(conn, incident), Investigation(conn, build_scope(conn, incident), [], run_id="r").budget)
    with pytest.raises(ValueError, match="unknown evidence bundle"):
        tools.collect("run_shell")


def test_validator_rejects_fabricated_unsupported_and_altered_claims(tmp_path):
    settings, incident = make_case(tmp_path, *BASE, confirmation("denied"), dispute())
    run = start_run(settings, incident)
    with db.session(settings.db_path) as conn:
        events = case_events(conn, run)
    assert validate_run(run, events) == []

    def broken(**change):
        bad = run.model_copy(deep=True)
        target = next(f for f in bad.findings if f.predicate == "customer_denied_payment")
        for k, v in change.items():
            setattr(target, k, v)
        return " ".join(validate_run(bad, events))

    other = next(f for f in run.findings if f.predicate == "dispute_not_recognised").event_ids
    assert "outside this case" in broken(event_ids=["evt_fabricated"])
    assert "no records" in broken(event_ids=[])
    assert "do not support" in broken(event_ids=other)  # a real record that proves something else
    assert "statement was altered" in broken(statement="The customer is guilty.")
    assert "unknown claim type" in broken(predicate="made_up")
    flipped = run.model_copy(update={"outcome": "legitimate_device_change"})
    assert "does not follow" in " ".join(validate_run(flipped, events))


def test_parameters_are_redacted_in_the_query_log(tmp_path):
    run = outcome(tmp_path, *habit("CUSTOMER-SECRET"), *takeover("CUSTOMER-SECRET"),
                  ev("dispute_opened", 2000, "CUSTOMER-SECRET", payment_id="P-bad", attrs={"reason": "not_recognised"}))
    assert all("CUSTOMER-SECRET" not in q.model_dump_json(include={"params"}) for q in run.queries)
