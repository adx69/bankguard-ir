"""Bounded investigation: INTAKE, PLAN, COLLECT, ASSESS, CONCLUDE, VALIDATE, DONE.

Both modes use the same contracts, tools and budget. The model can only influence which check runs next.
"""

import sqlite3
import time
from collections.abc import Callable
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from ..core import ids, timeutil
from ..core.models import Event
from ..core.settings import load_config
from .agent import AgentFailure, Assess, Conclude, ModelClient, Plan, ask, bundle_menu
from .budget import Budget, BudgetExceeded, Limits
from .evidence import BUNDLES, Answer, EvidenceTools, QueryLog, Scope
from .predicates import PREDICATES
from .validate import validate_run

INCONCLUSIVE = "inconclusive"
Mode = Literal["deterministic", "local_agent"]


class State(StrEnum):
    INTAKE = "intake"
    PLAN = "plan"
    COLLECT = "collect"
    ASSESS = "assess"
    FALLBACK = "fallback"
    CONCLUDE = "conclude"
    VALIDATE = "validate"
    DONE = "done"


class Step(BaseModel):
    state: State
    at_ms: float
    summary: str
    added_findings: list[str] = []


class Finding(BaseModel):
    finding_id: str
    predicate: str
    statement: str
    event_ids: list[str]
    supports: list[str]
    contradicts: list[str]


class Unknown(BaseModel):
    hypothesis: str
    slot: str
    need: str
    reason: Literal["not_checked", "no_record", "missing_field"]
    explanation: str
    checked_queries: list[str]
    records_checked: int


class Conflict(BaseModel):
    note: str
    finding_ids: list[str]


class HypothesisResult(BaseModel):
    id: str
    title: str
    question: str
    status: Literal["supported", "contradicted", "insufficient"]
    filled: dict[str, list[str]]
    open_slots: list[str]
    contradicted_by: list[str]


class Run(BaseModel):
    run_id: str
    incident_id: str
    payment_id: str
    ordinal: int
    parent_run_id: str | None = None
    overlay: Answer | None = None
    created_at: str
    mode_requested: Mode
    mode_actual: Literal["deterministic", "local_agent", "fallback"]
    mode_reason: str
    model_name: str | None
    outcome: str
    headline: str
    needs_review: bool
    hypotheses: list[HypothesisResult]
    findings: list[Finding]
    unknowns: list[Unknown]
    conflicts: list[Conflict]
    trace: list[Step]
    queries: list[QueryLog]
    replay_events: list[Event]
    counters: dict
    scope: Scope
    versions: dict[str, str]


class Investigation:
    def __init__(self, conn: sqlite3.Connection, scope: Scope, alert_rules: list[str], *, run_id: str,
                 ordinal: int = 1, parent_run_id: str | None = None, mode: Mode = "deterministic",
                 model: ModelClient | None = None, overlay: Answer | None = None, limits: Limits | None = None,
                 clock: Callable[[], float] = time.monotonic, exhaustive: bool = False):
        self.contract = load_config("contracts")
        self.budget = Budget(limits or Limits.default(), clock)
        self.tools = EvidenceTools(conn, scope, self.budget, overlay)
        self.scope, self.alert_rules, self.mode, self.model = scope, alert_rules, mode, model
        self.run_id, self.ordinal, self.parent, self.overlay = run_id, ordinal, parent_run_id, overlay
        self.exhaustive = exhaustive  # evaluation reference only: keep collecting after a contract is met
        self.rows: dict[str, list[Event]] = {}
        self.findings: dict[str, Finding] = {}  # by predicate
        self.trace: list[Step] = []
        self.actual, self.reason = "deterministic", "Deterministic mode was requested"

    # --- main path ---------------------------------------------------------------------
    def run(self) -> Run:
        try:
            self.rows.update(self.tools.intake())
        except (BudgetExceeded, sqlite3.OperationalError) as exc:
            self._step(State.FALLBACK, f"Intake stopped: {exc}")
        self._step(State.INTAKE, "Read the disputed payment and the dispute", self._derive("intake"))
        if self.mode == "local_agent":
            self._agent()
        else:
            self._deterministic()
        run = self._conclude()
        problems = validate_run(run, self.tools.events)
        if problems:  # a claim that fails its own check never reaches the analyst as a finding
            raise RuntimeError(f"Run failed validation: {'; '.join(problems)}")
        run.trace.append(Step(state=State.VALIDATE, at_ms=self._ms(), summary="Every citation exists, is in scope and supports its claim"))
        run.trace.append(Step(state=State.DONE, at_ms=self._ms(), summary=run.headline))
        run.counters = self.budget.counters()
        return run

    def _deterministic(self) -> None:
        while self.budget.can_open_bundle() and (self.exhaustive or not self._supported()):
            choice = self._best_bundle()
            if choice is None:
                break
            self._step(State.PLAN, f"Next check: {BUNDLES[choice]['title'].lower()}, which can fill the most missing evidence")
            if not self._collect(choice):
                break

    def _agent(self) -> None:
        try:
            if self.model is None:
                raise AgentFailure("no_model", "No local model is configured")
            plan = self._ask(Plan, bundles=bundle_menu([]))
            self._step(State.PLAN, f"Model chose {BUNDLES[plan.bundle_id]['title'].lower()} to test "
                                   f"{self._title(plan.hypothesis_id).lower()}")
            self._collect(plan.bundle_id)
            if not self._supported() and self.budget.can_open_bundle():
                nxt = self._ask(Assess, bundles=bundle_menu(self.budget.bundles))
                if nxt.action == "collect":
                    if nxt.bundle_id is None or nxt.bundle_id in self.budget.bundles:
                        raise AgentFailure("invalid_response", "The model asked for a check it cannot run")
                    self._step(State.PLAN, f"Model chose {BUNDLES[nxt.bundle_id]['title'].lower()} as the second check")
                    self._collect(nxt.bundle_id)
                else:
                    self._step(State.ASSESS, "Model saw no use in a second check")
            answer = self._ask(Conclude, outcomes=[*self.contract["hypotheses"], INCONCLUSIVE])
            known = {f.finding_id for f in self.findings.values()}
            if not set(answer.finding_ids) <= known:
                raise AgentFailure("unsupported_citation", "The model cited a finding that does not exist in this run")
            settled = (self._supported() or [INCONCLUSIVE])[0]
            if answer.outcome != settled:
                raise AgentFailure("contract_overruled", "The model's conclusion does not match the evidence contract")
            who = "The learned check-picker" if "learned decision tree" in self.model.name else "The local model"
            self.actual, self.reason = "local_agent", f"{who} chose the checks; contracts set the outcome"
        except (AgentFailure, BudgetExceeded) as exc:
            code = exc.code if isinstance(exc, AgentFailure) else f"budget_{exc.kind}"
            self.actual, self.reason = "fallback", f"{exc} ({code}). Deterministic checks finished the run"
            self._step(State.FALLBACK, self.reason)
            self._deterministic()

    def _ask(self, reply: type, **extra: object):
        allowed = self.budget.spend_model_call()
        started = self.budget.clock()
        payload = prompt_payload(self.contract, self._dispute_reason(), self.alert_rules,
                                 list(self.findings.values()), **extra)
        answer = ask(self.model, reply, payload, allowed)
        if self.budget.clock() - started > allowed:
            raise AgentFailure("timeout", "The local model did not answer in time")
        return answer

    # --- evidence ----------------------------------------------------------------------
    def _collect(self, bundle: str) -> bool:
        try:
            self.rows.update(self.tools.collect(bundle))
            done = True
        except (BudgetExceeded, sqlite3.OperationalError) as exc:
            self._step(State.COLLECT, f"Stopped during {BUNDLES[bundle]['title'].lower()}: {exc}")
            done = False
        added = self._derive(bundle)
        found = f"{len(added)} new finding{'s' if len(added) != 1 else ''}" if added else "no new findings"
        self._step(State.ASSESS, f"{BUNDLES[bundle]['title']} gave {found}", added)
        return done

    def _derive(self, bundle: str) -> list[str]:
        added = []
        for p in PREDICATES.values():
            if bundle not in p.bundles or p.id in self.findings:
                continue
            cited = p.find(self.rows, self.scope)
            if not cited or not p.supports(cited, self.scope):
                continue
            event_ids = [e.event_id for e in cited]
            supports, contradicts = roles(self.contract, p.id)
            self.findings[p.id] = Finding(
                finding_id=ids.finding_id(self.run_id, p.id, event_ids), predicate=p.id,
                statement=p.statement(cited, self.scope), event_ids=event_ids,
                supports=supports, contradicts=contradicts,
            )
            added.append(self.findings[p.id].finding_id)
        return added

    # --- contracts ---------------------------------------------------------------------
    def _results(self) -> list[HypothesisResult]:
        return evaluate_contracts(self.contract, list(self.findings.values()))

    def _supported(self) -> list[str]:
        found = [h.id for h in self._results() if h.status == "supported"]
        return found if len(found) == 1 else []

    def _best_bundle(self) -> str | None:
        """Score each unopened bundle by how much missing evidence it could supply. Cues only change the order."""
        cues = {f"reason:{self._dispute_reason()}", *(f"alert:{r}" for r in self.alert_rules)}
        order = self.contract["bundles"]["order"]
        unopened = [b for b in order if b not in self.budget.bundles]
        gives = {b: {p.id for p in PREDICATES.values() if b in p.bundles} for b in unopened}
        gain = dict.fromkeys(unopened, 0.0)
        for result in self._results():
            if result.status != "insufficient":
                continue
            spec = self.contract["hypotheses"][result.id]
            slots = [s["any_of"] for s in spec["slots"] if s["id"] in result.open_slots]
            if any(not any(gives[b] & set(s) for b in unopened) for s in slots):
                continue  # no remaining check could complete this explanation
            weight = 3.0 if cues & set(self.contract["cues"].get(result.id, [])) else 1.0
            weight *= 1 + len(result.filled)  # finish the explanation that is closest to complete
            for b in unopened:
                gain[b] += weight * sum(len(gives[b] & set(s)) / len(s) for s in slots)
                gain[b] += 0.25 * weight * bool(gives[b] & set(spec["contradicting"]))
        best = max(unopened, key=lambda b: (gain[b], -order.index(b)), default=None)
        if best and gain[best] == 0:
            return unopened[0] if self.exhaustive else None
        return best

    # --- conclusion --------------------------------------------------------------------
    def _conclude(self) -> Run:
        results = self._results()
        supported = [h for h in results if h.status == "supported"]
        outcome = supported[0].id if len(supported) == 1 else INCONCLUSIVE
        conflicts = [
            Conflict(note=c["note"], finding_ids=[self.findings[p].finding_id for p in c["pair"]])
            for c in self.contract["conflicts"] if all(p in self.findings for p in c["pair"])
        ]
        unknowns = [u for h in results if h.status == "insufficient" for u in self._unknowns(h)]
        if outcome != INCONCLUSIVE:
            headline = f"Evidence supports: {supported[0].title.lower()}. A person must make the decision."
        elif conflicts:
            headline = "Inconclusive: records contradict each other. Escalate for review."
        else:
            headline = "Inconclusive: required evidence is missing. Escalate for review."
        self._step(State.CONCLUDE, headline)
        return Run(
            run_id=self.run_id, incident_id=self.scope.incident_id, payment_id=self.scope.payment,
            ordinal=self.ordinal, parent_run_id=self.parent, overlay=self.overlay, created_at=timeutil.now_utc(),
            mode_requested=self.mode, mode_actual=self.actual, mode_reason=self.reason,
            model_name=self.model.name if self.model and self.mode == "local_agent" else None, outcome=outcome,
            headline=headline, needs_review=outcome == INCONCLUSIVE or bool(conflicts), hypotheses=results,
            findings=list(self.findings.values()), unknowns=unknowns, conflicts=conflicts, trace=self.trace,
            queries=self.tools.log, replay_events=self.tools.replay_events, counters=self.budget.counters(),
            scope=self.scope, versions={"contracts": self.contract["version"], "rules": load_config("rules")["version"],
                                        "scoring": load_config("scoring")["version"]},
        )

    def _unknowns(self, h: HypothesisResult) -> list[Unknown]:
        out = []
        for slot in self.contract["hypotheses"][h.id]["slots"]:
            if slot["id"] not in h.open_slots:
                continue
            sources = {b for p in slot["any_of"] for b in PREDICATES[p].bundles}
            logs = [q for q in self.tools.log if q.bundle in sources]
            skipped = [q for q in logs if q.status == "skipped_missing_field"]
            count = sum(len(q.event_ids) for q in logs)
            if not logs:
                names = " or ".join(BUNDLES[b]["title"].lower() for b in sorted(sources) if b in BUNDLES)
                reason, text = "not_checked", f"Not checked within the limits of this run: {names}"
            elif skipped:
                reason, text = "missing_field", skipped[0].note
            else:
                reason = "no_record"
                text = f"{len(logs)} queries returned {count} records and none meets this need. That is not evidence of fraud"
            out.append(Unknown(hypothesis=h.id, slot=slot["id"], need=slot["need"], reason=reason, explanation=text,
                               checked_queries=[q.query_id for q in logs], records_checked=count))
        return out

    # --- helpers -----------------------------------------------------------------------
    def _dispute_reason(self) -> str:
        rows = self.rows.get("case_dispute", [])
        return rows[0].attrs.get("reason", "none") if rows else "none"

    def _title(self, hypothesis: str) -> str:
        return self.contract["hypotheses"][hypothesis]["title"]

    def _ms(self) -> float:
        return round(self.budget.elapsed * 1000, 1)

    def _step(self, state: State, summary: str, added: list[str] | None = None) -> None:
        self.trace.append(Step(state=state, at_ms=self._ms(), summary=summary, added_findings=added or []))


def roles(contract: dict, predicate: str) -> tuple[list[str], list[str]]:
    """The explanations a finding of this kind helps fill, and the ones it rules out."""
    hyps = contract["hypotheses"].items()
    return ([k for k, h in hyps if any(predicate in s["any_of"] for s in h["slots"])],
            [k for k, h in hyps if predicate in h["contradicting"]])


def prompt_payload(contract: dict, dispute_reason: str, alerts: list[str], findings: list[Finding],
                   **extra: object) -> dict:
    """What a model sees. Codes and predicate names only: log text, complaint text and customer identifiers never
    enter a prompt. Training examples are built with this same function, so they cannot drift from live runs."""
    return {
        "case": {"dispute_reason": dispute_reason, "alerts": alerts},
        "hypotheses": [{"hypothesis_id": k, "question": h["question"], "needs": [s["any_of"] for s in h["slots"]],
                        "contradicted_by": h["contradicting"]} for k, h in contract["hypotheses"].items()],
        "findings": [{"finding_id": f.finding_id, "predicate": f.predicate, "supports": f.supports,
                      "contradicts": f.contradicts} for f in findings],
        **extra,
    }


def evaluate_contracts(contract: dict, findings: list[Finding]) -> list[HypothesisResult]:
    by_predicate = {f.predicate: f.finding_id for f in findings}
    out = []
    for key, h in contract["hypotheses"].items():
        filled = {s["id"]: [by_predicate[p] for p in s["any_of"] if p in by_predicate] for s in h["slots"]}
        filled = {k: v for k, v in filled.items() if v}
        against = [by_predicate[p] for p in h["contradicting"] if p in by_predicate]
        gaps = [s["id"] for s in h["slots"] if s["id"] not in filled]
        status = "contradicted" if against else "insufficient" if gaps else "supported"
        out.append(HypothesisResult(id=key, title=h["title"], question=h["question"], status=status, filled=filled,
                                    open_slots=gaps, contradicted_by=against))
    return out
