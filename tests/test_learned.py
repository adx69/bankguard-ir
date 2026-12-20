"""The learned scorecard and check-picker: versioned files, staleness guards, and the same contracts as ever."""

import json
from contextlib import closing

import pytest

from bankguard.core import db
from bankguard.core.settings import load_config
from bankguard.evaluation import datasets
from bankguard.investigate import policy
from bankguard.investigate.runs import start_run
from bankguard.ranking import learned
from helpers import confirmation, dispute, habit, make_case, takeover


def test_shipped_models_match_the_current_configuration():
    card, problem = learned.load()
    assert card is not None, problem
    tree, problem = policy.load()
    assert tree is not None, problem
    assert card.body["dataset"]["seeds"] and load_config("evaluation")["seed"] not in card.body["dataset"]["seeds"]
    assert load_config("evaluation")["stress_seed"] not in tree.body["dataset"]["seeds"]


@pytest.mark.parametrize("field, value", [("rules", "rules-0.0.1"), ("scoring", "score-0.0.1")])
def test_a_scorecard_trained_for_other_rules_or_scoring_is_not_used(tmp_path, field, value):
    body = json.loads(learned.MODEL_PATH.read_text(encoding="utf-8"))
    body["trained_for"][field] = value
    path = tmp_path / "ranker.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    card, problem = learned.load(path)
    assert card is None and value in problem and "train-ranker" in problem


def test_a_missing_model_is_unavailable_not_an_error(tmp_path):
    assert learned.load(tmp_path / "none.json")[0] is None
    tree, problem = policy.load(tmp_path / "none.json")
    assert tree is None and "train-planner" in problem


def test_contributions_add_up_to_the_risk(tmp_path):
    settings, incident = make_case(tmp_path, *habit(), *takeover(), dispute())
    card, _ = learned.load()
    with closing(db.connect(settings.db_path)) as conn:
        row = conn.execute("SELECT * FROM incidents WHERE incident_id = ?", (incident,)).fetchone()
    opinion = card.score(row)
    import math
    z = card.body["intercept"] + sum(p.logit for p in opinion.contributions)
    assert opinion.risk == pytest.approx(1 / (1 + math.exp(-z)))
    assert set(learned.features(row)) == set(card.body["features"])
    assert abs(opinion.contributions[0].logit) >= abs(opinion.contributions[-1].logit)


def tiny_tree(cls_counts: dict[str, float]) -> policy.TreePolicy:
    """One leaf whose class counts are given: lets a test see the masking and tie-break rules."""
    body = json.loads(policy.MODEL_PATH.read_text(encoding="utf-8"))
    classes = sorted(cls_counts)
    body.update(classes=classes, vocabulary=["stage=plan"],
                tree={"feature": [-2], "left": [-1], "right": [-1], "value": [[cls_counts[c] for c in classes]]})
    return policy.TreePolicy(body)


def test_tree_never_picks_a_check_that_is_not_open():
    tree = tiny_tree({"customer_confirmation": 50, "session_history": 1, "conclude": 80})
    payload = {"case": {}, "bundles": [{"bundle_id": "session_history"}, {"bundle_id": "device_enrollment"}]}
    assert tree.choose(payload, "plan") == "session_history"  # conclude is not allowed when planning
    assert tree.choose(payload, "assess") == "conclude"


def test_tree_ties_follow_the_contract_check_order():
    tree = tiny_tree({"customer_confirmation": 0})
    payload = {"case": {}, "bundles": [{"bundle_id": b} for b in reversed(load_config("contracts")["bundles"]["order"])]}
    assert tree.choose(payload, "plan") == load_config("contracts")["bundles"]["order"][0]


def test_conclusion_is_read_off_the_contract_not_learned():
    contract = load_config("contracts")
    assert policy.settle({"findings": []}, contract)["outcome"] == "inconclusive"


def test_learned_run_keeps_contracts_budgets_and_citations(tmp_path):
    settings, incident = make_case(tmp_path, *habit(), *takeover(), confirmation("denied"), dispute())
    tree, _ = policy.load()
    run = start_run(settings, incident, mode="local_agent", model=tree)
    assert run.mode_actual == "local_agent" and "learned decision tree" in run.model_name
    assert run.mode_reason.startswith("The learned check-picker chose the checks")
    assert run.outcome == "unauthorized_use"
    assert run.counters["model_calls"] <= 3 and run.counters["bundles"] <= 2 and run.counters["tool_calls"] <= 10
    returned = {e for q in run.queries for e in q.event_ids}
    assert all(set(f.event_ids) <= returned for f in run.findings)


@pytest.mark.parametrize("seeds", ["7", "6-8"])
def test_datasets_refuse_benchmark_and_stress_seeds(tmp_path, seeds):
    with pytest.raises(ValueError, match="held out"):
        datasets.build(tmp_path / "out", datasets.parse_seeds(seeds), workers=1)
