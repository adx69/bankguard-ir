"""Learned check-picker: a decision tree, shipped as versioned JSON, that answers like a local model.

It sees the same payload a language model sees (codes and predicate names only) and may only pick a listed check.
Its conclusion is not learned: it is read off the evidence contract in the payload, which the engine then checks
again. Trained offline on synthetic worlds whose seeds differ from the benchmark's.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..core.settings import load_config
from .engine import INCONCLUSIVE, Finding, evaluate_contracts

MODEL_PATH = Path(__file__).parents[1] / "config" / "models" / "planner-tree.json"
# The explanation a first check is meant to test, used only for the trace text.
TESTS = {"customer_confirmation": "unauthorized_use", "session_history": "unauthorized_use",
         "device_enrollment": "legitimate_device_change", "payment_lifecycle": "processing_error",
         "related_scope": "unauthorized_use"}
CONCLUDE = "conclude"


def tokens(payload: dict, stage: str) -> set[str]:
    """What a policy may look at: stage, dispute reason, alert rules, findings so far and checks still open."""
    case = payload.get("case", {})
    return {f"stage={stage}", f"reason={case.get('dispute_reason', 'none')}",
            *(f"alert={a}" for a in case.get("alerts", [])),
            *(f"finding={f['predicate']}" for f in payload.get("findings", [])),
            *(f"open={b['bundle_id']}" for b in payload.get("bundles", []))}


def settle(payload: dict, contract: dict) -> dict:
    """The outcome the contract gives for the findings in the payload, and the findings that fill it."""
    found = [Finding(finding_id=f["finding_id"], predicate=f["predicate"], statement="", event_ids=[], supports=[],
                     contradicts=[]) for f in payload.get("findings", [])]
    supported = [h for h in evaluate_contracts(contract, found) if h.status == "supported"]
    if len(supported) == 1:
        return {"outcome": supported[0].id, "finding_ids": sorted({f for v in supported[0].filled.values() for f in v})}
    return {"outcome": INCONCLUSIVE, "finding_ids": sorted(f.finding_id for f in found)}


@dataclass
class TreePolicy:
    body: dict

    @property
    def name(self) -> str:
        return f"{self.body['version']} (learned decision tree, CPU)"

    def problem(self) -> str | None:
        wanted = self.body["trained_for"]
        current = {"contracts": load_config("contracts")["version"], "rules": load_config("rules")["version"]}
        stale = [f"{k} {wanted[k]} (now {current[k]})" for k in current if wanted.get(k) != current[k]]
        return f"Trained for {', '.join(stale)}. Retrain with `bankguard train-planner`" if stale else None

    def choose(self, payload: dict, stage: str) -> str:
        """The allowed class with the most training cases at this leaf; ties go to the contract's check order."""
        t, seen = self.body["tree"], tokens(payload, stage)
        node = 0
        while t["left"][node] != -1:
            node = t["right"][node] if self.body["vocabulary"][t["feature"][node]] in seen else t["left"][node]
        allowed = [b["bundle_id"] for b in payload.get("bundles", [])] + ([CONCLUDE] if stage == "assess" else [])
        order = load_config("contracts")["bundles"]["order"] + [CONCLUDE]
        counts = dict(zip(self.body["classes"], t["value"][node], strict=True))
        return max(allowed, key=lambda c: (counts.get(c, 0.0), -order.index(c) if c in order else -99))

    def complete(self, system: str, payload: dict, schema: dict, timeout: float) -> str:
        kind = schema.get("title")
        if kind == "Plan":
            bundle = self.choose(payload, "plan")
            return json.dumps({"hypothesis_id": TESTS.get(bundle, "unauthorized_use"), "bundle_id": bundle})
        if kind == "Assess":
            pick = self.choose(payload, "assess")
            return json.dumps({"action": "conclude", "bundle_id": None} if pick == CONCLUDE
                              else {"action": "collect", "bundle_id": pick})
        return json.dumps(settle(payload, load_config("contracts")))


@lru_cache(maxsize=4)
def _read(path: Path, stamp: float) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load(path: Path = MODEL_PATH) -> tuple[TreePolicy | None, str | None]:
    if not path.exists():
        return None, "No learned check-picker has been trained. Run `bankguard dataset` then `bankguard train-planner`"
    policy = TreePolicy(_read(path, path.stat().st_mtime))
    problem = policy.problem()
    return (None, problem) if problem else (policy, None)
