"""Oracle labels for the check-picker, from training worlds only.

For one disputed case, try every order of one or two checks through the real engine and keep the shortest order
that reaches the expected outcome. The labels need the hidden truth, which is why this lives on the evaluation side.
A policy trained on them still sees only what a run sees before each choice.
"""

import json
import sqlite3
from dataclasses import dataclass, field
from itertools import permutations

from ..core.settings import load_config
from ..investigate.agent import SYSTEM, render_payload
from ..investigate.engine import INCONCLUSIVE, Investigation, State
from ..investigate.evidence import build_scope
from ..investigate.policy import TESTS, settle


class _Forced(Investigation):
    """Opens checks in a fixed order, stopping as the engine would once one explanation is supported."""

    def __init__(self, *args, sequence: tuple[str, ...], **kwargs):
        super().__init__(*args, **kwargs)
        self.sequence = sequence

    def _deterministic(self) -> None:
        for bundle in self.sequence:
            if not self.budget.can_open_bundle() or self._supported():
                break
            self._step(State.PLAN, f"Oracle search: {bundle}")
            if not self._collect(bundle):
                break


@dataclass
class _Recorder:
    """Answers like a model, from a chosen order, and keeps every prompt with its answer."""

    sequence: tuple[str, ...]
    hypothesis: str
    name: str = "oracle-recorder"
    examples: list[dict] = field(default_factory=list)

    def complete(self, system: str, payload: dict, schema: dict, timeout: float) -> str:
        kind = schema.get("title")
        if kind == "Plan":
            reply = {"hypothesis_id": self.hypothesis, "bundle_id": self.sequence[0]}
        elif kind == "Assess":
            reply = ({"action": "collect", "bundle_id": self.sequence[1]} if len(self.sequence) > 1
                     else {"action": "conclude", "bundle_id": None})
        else:
            reply = settle(payload, load_config("contracts"))
        self.examples.append({"kind": kind, "payload": payload, "reply": reply})
        return json.dumps(reply)


def sequences(order: list[str]) -> list[tuple[str, ...]]:
    return [(b,) for b in order] + list(permutations(order, 2))


def opened(run) -> tuple[str, ...]:
    return tuple(dict.fromkeys(q.bundle for q in run.queries if q.bundle != "intake"))


def label_case(conn: sqlite3.Connection, incident_id: str, payment: str, expected: str,
               support: set[str] | frozenset = frozenset(), record_of: dict[str, str] | None = None) -> dict:
    """`support` holds the records a reviewer would cite for this case, as "source:record_id"."""
    contract = load_config("contracts")
    order = contract["bundles"]["order"]
    scope = build_scope(conn, incident_id, payment)
    rules = json.loads(conn.execute("SELECT rule_ids FROM incidents WHERE incident_id=?", (incident_id,)).fetchone()[0])

    def run(**kwargs):
        return Investigation(conn, scope, rules, run_id="run_oracle", **kwargs).run() if "sequence" not in kwargs \
            else _Forced(conn, scope, rules, run_id="run_oracle", **kwargs).run()

    def cited(result) -> int:
        return len(support & {(record_of or {}).get(e) for f in result.findings for e in f.event_ids})

    baseline = run()
    tried: dict[tuple[str, ...], tuple[str, int]] = {}
    for seq in sequences(order):
        result = run(sequence=seq)
        tried.setdefault(opened(result), (result.outcome, cited(result)))  # cut short by support = its prefix
    hits = [s for s, (outcome, _) in tried.items() if outcome == expected]
    det = opened(baseline)
    # Right outcome first, then the most supporting records cited, then the fixed order itself, then fewer checks.
    # So a policy learns to leave the fixed order only where that helps. When nothing reaches the expected
    # outcome, imitate the fixed order rather than learn noise.
    best = min(hits, key=lambda s: (-tried[s][1], s != det, len(s), [order.index(b) for b in s])) if hits else det
    best = best or (order[0],)
    recorder = _Recorder(best, expected if expected in TESTS.values() and expected != INCONCLUSIVE else TESTS[best[0]])
    replay = Investigation(conn, scope, rules, run_id="run_oracle", mode="local_agent", model=recorder).run()
    return {
        "best": list(best), "hit": bool(hits), "deterministic": list(det), "deterministic_outcome": baseline.outcome,
        "deterministic_cited": cited(baseline), "oracle_cited": tried[best][1] if best in tried else cited(baseline),
        "replay_mode": replay.mode_actual,
        "examples": [{"messages": [{"role": "system", "content": SYSTEM},
                                   {"role": "user", "content": render_payload(e["payload"])},
                                   {"role": "assistant", "content": json.dumps(e["reply"], separators=(",", ":"))}],
                      "kind": e["kind"], "payload": e["payload"], "reply": e["reply"]}
                     for e in recorder.examples] if replay.mode_actual == "local_agent" else [],
    }
