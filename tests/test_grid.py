"""Contract-labelled conclusion examples: reachable, correctly labelled, and in the exact form a live run sends.
The model here is a FAKE that records prompts; no real model result is claimed."""

import json

from bankguard.core.settings import load_config
from bankguard.evaluation import grid
from bankguard.investigate.policy import settle
from bankguard.investigate.runs import start_run
from helpers import confirmation, dispute, habit, make_case, takeover

CASES = [{"dispute_reason": "not_recognised", "alerts": ["dispute.opened"]},
         {"dispute_reason": "duplicate_charge", "alerts": ["dispute.opened"]}]


class Recorder:
    name = "FAKE-recorder"

    def __init__(self, *bundles):
        self.bundles, self.payloads = list(bundles), []

    def complete(self, system, payload, schema, timeout):
        self.payloads.append(payload)
        if schema["title"] == "Plan":
            return json.dumps({"hypothesis_id": "unauthorized_use", "bundle_id": self.bundles[0]})
        if schema["title"] == "Assess":
            return json.dumps({"action": "collect", "bundle_id": self.bundles[1]})
        return json.dumps(settle(payload, load_config("contracts")))


def test_the_combination_the_first_fine_tune_got_wrong_is_labelled_inconclusive():
    # Approved by the customer, but the device was enrolled with only an SMS code: each finding rules out one
    # explanation, so the contract cannot settle. The first fine-tune answered "legitimate device change" here.
    found = ("dispute_not_recognised", "customer_approved_payment", "enrolment_weak_in_session")
    assert found in grid.reachable()
    labelled = [e for e in grid.examples(load_config("contracts"), CASES, set()) if e["meta"]["finding_set"] == grid.key(found)]
    assert labelled and {e["reply"]["outcome"] for e in labelled} == {"inconclusive"}


def test_no_finding_set_holds_two_readings_of_one_record():
    for found in grid.reachable():
        assert all(len(set(found) & pair) < 2 for pair in grid.EXCLUSIVE), found
        assert found[0] in grid.REASON and len(found) == len(set(found))


def test_sets_seen_in_the_worlds_are_never_held_out():
    every = {grid.key(f) for f in grid.reachable()}
    assert not any(grid.held_out(k.split("|"), every) for k in every)
    held = [k for k in every if grid.held_out(k.split("|"), set())]
    assert 0 < len(held) < len(every) / 3


def test_generated_prompts_match_what_a_live_run_sends(tmp_path):
    settings, incident = make_case(tmp_path, *habit(), *takeover(), confirmation("denied"), dispute())
    model = Recorder("customer_confirmation", "session_history")
    run = start_run(settings, incident, mode="local_agent", model=model)
    live = model.payloads[-1]
    assert run.mode_actual == "local_agent" and settle(live, load_config("contracts"))["outcome"] == run.outcome
    found = tuple(f["predicate"] for f in live["findings"])
    match = next(e for e in grid.examples(load_config("contracts"), [live["case"], CASES[1]], set())
                 if tuple(f["predicate"] for f in e["payload"]["findings"]) == found)
    made = match["payload"]
    assert made.keys() == live.keys() and made["hypotheses"] == live["hypotheses"] and made["outcomes"] == live["outcomes"]
    strip = lambda fs: [{k: v for k, v in f.items() if k != "finding_id"} for f in fs]  # noqa: E731
    assert strip(made["findings"]) == strip(live["findings"])
    assert all({"supports", "contradicts"} <= f.keys() for f in live["findings"])
    assert match["reply"]["outcome"] == run.outcome
