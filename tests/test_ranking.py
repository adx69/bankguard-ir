import json
import random

import pytest

from bankguard.detect.rules import detect
from bankguard.ml import model as ml
from bankguard.ml.features import MODEL_FEATURES
from bankguard.pipeline import analyse, excluded_payments
from helpers import ev, habit, takeover


def test_later_or_late_records_cannot_change_an_earlier_feature_row():
    events = [*habit(), *takeover()]
    before = detect(events)
    extra = [
        ev("payment_initiated", 500, payment_id="P-future", payee_id="PY-new", device_id="D-new", amount_paise=1),
        # Happened before the payment but arrived long after it.
        ev("login_success", -2000, device_id="D-new", ip="203.0.113.5", session_id="S-late", late=9000),
    ]
    after = detect([*events, *extra])
    assert after.features["P-bad"] == before.features["P-bad"]
    old = {a.alert_id: a for a in before.alerts}
    assert {k: v for k, v in ((a.alert_id, a) for a in after.alerts) if k in old} == old


def test_features_reflect_prior_behaviour():
    row = detect([*habit(), *takeover()]).features["P-bad"]
    assert row.values["device_novel"] == 1 and row.values["payee_novel"] == 1
    assert row.values["amount_z"] > 6 and row.prior_payments == 12 and not row.cold_start


def test_new_customer_is_an_explicit_cold_start():
    row = detect(takeover("NEW")).features["P-bad"]
    assert row.cold_start and {"device_novel", "amount_z", "hour_rarity"} <= set(row.missing)
    incident = analyse(takeover("NEW"), None).incidents[0]
    factor = next(f for f in incident.score.factors if f.key == "behavioural_anomaly")
    assert factor.points == 0 and factor.missing


@pytest.fixture(scope="module")
def trained():
    rng, events = random.Random(1), []
    for u in range(12):
        for d in range(1, 21):
            jitter, s = rng.uniform(-90, 90), f"S{u}-{d}"
            events.append(ev("login_success", -1440 * d + jitter, f"V{u}", session_id=s, device_id=f"D{u}", ip=f"10.0.0.{u}"))
            events.append(ev("payment_initiated", -1440 * d + jitter + 4, f"V{u}", session_id=s, device_id=f"D{u}",
                             ip=f"10.0.0.{u}", payment_id=f"P{u}-{d}", payee_id=f"PY{rng.randint(1, 4)}",
                             amount_paise=int(rng.lognormvariate(10, 0.4))))
    periods = {"reference": ["2026-02-01T00:00:00+00:00", "2026-03-06T00:00:00+00:00"],
               "validation": ["2026-03-06T00:00:00+00:00", "2026-03-10T12:00:00+00:00"]}
    return events, periods, ml.train(list(detect(events).features.values()), periods, {})


def test_model_flags_the_unusual_payment_and_is_reproducible(trained):
    events, periods, model = trained
    rows = detect([*events, *habit(), *takeover()]).features
    usual, odd = model.score([rows["U1-P1"], rows["P-bad"]], explain=True)
    assert odd.flagged and not usual.flagged and odd.score > usual.score
    assert odd.drivers and {n for n, _ in odd.drivers} <= set(MODEL_FEATURES)
    again = ml.train(list(detect(events).features.values()), periods, {})
    assert again.meta["threshold"] == model.meta["threshold"]


def test_disputed_and_reversed_payments_are_excluded_not_relabelled(trained):
    events, periods, model = trained
    more = [*events, ev("dispute_opened", 0, "V1", payment_id="P1-10", attrs={"reason": "not_recognised"}),
            ev("payment_reversed", 0, "V2", payment_id="P2-10", amount_paise=5)]
    fitted = ml.train(list(detect(more).features.values()), periods, excluded_payments(more))
    assert fitted.meta["reference_rows_excluded"]["disputed"] == 1
    assert fitted.meta["reference_rows_excluded"]["reversed"] == 1
    assert fitted.meta["reference_rows"] == model.meta["reference_rows"] - 2


def test_altered_or_missing_model_is_refused(trained, tmp_path):
    with pytest.raises(ml.ModelUnavailable, match="No trained model"):
        ml.load(tmp_path)
    trained[2].save(tmp_path)
    assert ml.load(tmp_path).meta["threshold"] == trained[2].meta["threshold"]
    with (tmp_path / "forest.joblib").open("ab") as handle:
        handle.write(b"x")
    with pytest.raises(ml.ModelUnavailable, match="checksum"):
        ml.load(tmp_path)


def test_score_adds_up_and_is_bounded(trained):
    events, _, model = trained
    dispute = ev("dispute_opened", 3000, payment_id="P-bad", attrs={"reason": "not_recognised"})
    result = analyse([*events, *habit(), *takeover(), dispute], model)
    for incident in result.incidents:
        s = incident.score
        assert s.total == pytest.approx(sum(f.points for f in s.factors) - sum(d.points for d in s.deductions), abs=0.05)
        assert 0 <= s.total <= 100 and sum(f.max for f in s.factors) == 100
        assert all(0 <= f.points <= f.max for f in s.factors)
        assert all(f.points == 0 for f in s.factors if f.missing)
    top = max(result.incidents, key=lambda i: i.score.total)
    assert top.disputed_payments == ["P-bad"]
    anomaly = next(f for f in top.score.factors if f.key == "behavioural_anomaly")
    assert "already counted" in anomaly.reason  # overlap with behavioural rules is removed, not added twice
    assert {f.key for f in top.score.why_not_higher} >= {"device_trust", "scope"}


def test_approval_of_a_disputed_payment_earns_no_deduction():
    approval = ev("customer_confirmation", 10, payment_id="P-bad", amount_paise=4_999_900,
                  attrs={"response": "approved", "channel": "in_app"})
    dispute = ev("dispute_opened", 3000, payment_id="P-bad", attrs={"reason": "not_recognised"})
    quiet = analyse([*habit(), *takeover(), approval], None).incidents[0].score
    loud = next(i for i in analyse([*habit(), *takeover(), approval, dispute], None).incidents if i.disputed_payments).score
    assert "customer_approved" in {d.key for d in quiet.deductions}
    assert "customer_approved" not in {d.key for d in loud.deductions} and loud.notes


def test_model_metadata_says_what_it_is_not(trained):
    assert "not evidence of wrongdoing" in json.dumps(trained[2].meta)
