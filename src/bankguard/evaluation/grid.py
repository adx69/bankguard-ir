"""Conclusion examples for every set of findings a run can reach, labelled by the evidence contract.

Oracle replays only show the conclusions that the training worlds happen to produce: 19 finding sets on the
benchmark profile. A small model trained on those memorised them and, on a set it had never seen, copied the
nearest pattern. The conclusion is a fixed function of the findings, so here every reachable set is listed and
labelled with the same contract code the engine uses. Sets that never occur in the worlds are partly held out by
a hash of the set, so the notebook can measure conclusions on combinations the model has never seen.
"""

import hashlib
import json
import random
from itertools import permutations, product

from ..investigate.agent import SYSTEM, render_payload
from ..investigate.engine import Finding, prompt_payload, roles
from ..investigate.evidence import BUNDLES
from ..investigate.policy import settle
from ..investigate.predicates import PREDICATES

# Findings that describe one record two ways, so a run never holds both.
EXCLUSIVE = [{"dispute_not_recognised", "dispute_duplicate_charge"},
             {"customer_denied_payment", "customer_approved_payment"},
             {"enrolment_strong_in_session", "enrolment_weak_in_session"},
             {"two_settlements_one_order", "single_settlement"},
             {"login_on_unseen_device", "device_known_before"}]
REASON = {"dispute_not_recognised": "not_recognised", "dispute_duplicate_charge": "duplicate_charge"}
HOLDOUT_SHARE = 5  # one in five unseen sets is held out


def _subsets(items: list[str]) -> list[tuple[str, ...]]:
    return [tuple(x for x, keep in zip(items, mask, strict=True) if keep)
            for mask in product((False, True), repeat=len(items))]


def _allowed(found: set[str]) -> bool:
    return all(len(found & pair) < 2 for pair in EXCLUSIVE)


def reachable(max_checks: int = 2) -> list[tuple[str, ...]]:
    """Every finding list a run can hold at its conclusion, in the order the engine derives findings:
    the dispute first, then each opened check's findings in predicate order."""
    by_bundle = {b: [p.id for p in PREDICATES.values() if b in p.bundles] for b in BUNDLES}
    orders = [seq for n in range(1, max_checks + 1) for seq in permutations(by_bundle, n)]
    out = set()
    for dispute in REASON:
        for seq in orders:
            for parts in product(*(_subsets(by_bundle[b]) for b in seq)):
                found = [dispute]
                for part in parts:
                    found += [p for p in part if p not in found]
                if _allowed(set(found)):
                    out.add(tuple(found))
    return sorted(out)


def key(predicates) -> str:
    return "|".join(sorted(predicates))


def held_out(predicates, seen: set[str]) -> bool:
    k = key(predicates)
    return k not in seen and int(hashlib.sha256(k.encode()).hexdigest()[:8], 16) % HOLDOUT_SHARE == 0


def examples(contract: dict, cases: list[dict], seen: set[str], per_set: int = 2, seed: int = 0) -> list[dict]:
    """`cases` are real (dispute_reason, alerts) contexts from oracle replays; `seen` holds the finding-set keys
    that oracle replays already produced, which are never held out."""
    rng = random.Random(seed)
    by_reason: dict[str, list[dict]] = {}
    for c in cases:
        by_reason.setdefault(c["dispute_reason"], []).append(c)
    missing = set(REASON.values()) - by_reason.keys()
    if missing:
        raise ValueError(f"No replayed case has dispute reason {', '.join(sorted(missing))} to borrow a context from")
    outcomes = [*contract["hypotheses"], "inconclusive"]
    out = []
    for found in reachable():
        k = key(found)
        for i in range(per_set):
            case = rng.choice(by_reason[REASON[found[0]]])
            findings = []
            for p in found:
                supports, contradicts = roles(contract, p)
                digest = hashlib.sha256(f"grid|{k}|{i}|{p}".encode()).hexdigest()[:12]
                findings.append(Finding(finding_id=f"fnd_{digest}", predicate=p, statement="", event_ids=[],
                                        supports=supports, contradicts=contradicts))
            payload = prompt_payload(contract, case["dispute_reason"], case["alerts"], findings, outcomes=outcomes)
            reply = settle(payload, contract)
            out.append({"messages": [{"role": "system", "content": SYSTEM},
                                     {"role": "user", "content": render_payload(payload)},
                                     {"role": "assistant", "content": json.dumps(reply, separators=(",", ":"))}],
                        "kind": "Conclude", "payload": payload, "reply": reply,
                        "meta": {"source": "contract_grid", "finding_set": k, "seed": None,
                                 "holdout": held_out(found, seen)}})
    return out
