"""Draft a response playbook from a finished run. Steps come only from policy text; links are checked."""

from pydantic import BaseModel

from ..core.settings import load_config
from ..investigate.engine import Run, Unknown
from .policy import TEMPLATE_VERSION, load_policy, render, section

INTAKE_PREDICATES = ("dispute_not_recognised", "dispute_duplicate_charge")


class Step(BaseModel):
    step_id: str
    section_id: str
    section_title: str
    text: str
    finding_ids: list[str]
    unknowns: list[Unknown] = []


class Playbook(BaseModel):
    incident_id: str
    run_id: str
    payment_id: str
    mode_actual: str
    overlay: str | None
    outcome: str
    outcome_title: str
    headline: str
    needs_review: bool
    policy: dict[str, str]
    template_version: str
    sections: list[dict]
    steps: list[Step]
    findings: list[dict]
    conflicts: list[dict]


def outcome_title(outcome: str) -> str:
    h = load_config("contracts")["hypotheses"].get(outcome)
    return h["title"] if h else "Inconclusive"


def build(run: Run) -> Playbook:
    policy = load_policy()
    by_predicate = {f.predicate: f.finding_id for f in run.findings}
    intake = [by_predicate[p] for p in INTAKE_PREDICATES if p in by_predicate]
    steps: list[Step] = []
    used: list[dict] = []
    for sec in policy["sections"]:
        if run.outcome not in sec["outcomes"]:
            continue
        if sec["requires_any"] and not set(sec["requires_any"]) & set(by_predicate):
            continue
        if sec.get("conflicts") and not run.conflicts:
            continue
        made = []
        for spec in sec["steps"]:
            kind = spec.get("kind", "finding")
            base = {"section_id": sec["id"], "section_title": sec["title"], "text": spec["text"]}
            if kind == "finding":
                linked = [by_predicate[p] for p in spec["because"] if p in by_predicate]
                if linked:
                    made.append(Step(step_id=f"{sec['id']}.{spec['id']}", finding_ids=linked, **base))
            elif kind == "conflict":
                made += [Step(step_id=f"{sec['id']}.{spec['id']}.{i}", finding_ids=c.finding_ids, **base)
                         for i, c in enumerate(run.conflicts, 1)]
            elif kind == "unknown" and run.unknowns:
                made.append(Step(step_id=f"{sec['id']}.{spec['id']}", finding_ids=intake,
                                 unknowns=_distinct(run.unknowns), **base))
        if made:
            steps += made
            used.append({"id": sec["id"], "title": sec["title"], "text": sec["text"]})
    return Playbook(
        incident_id=run.incident_id, run_id=run.run_id, payment_id=run.payment_id, mode_actual=run.mode_actual,
        overlay=run.overlay, outcome=run.outcome, outcome_title=outcome_title(run.outcome), headline=run.headline,
        needs_review=run.needs_review, policy={"version": policy["version"], "title": policy["title"], "bank": policy["bank"]},
        template_version=TEMPLATE_VERSION, sections=used, steps=steps,
        findings=[f.model_dump() for f in run.findings], conflicts=[c.model_dump() for c in run.conflicts],
    )


def _distinct(unknowns: list[Unknown]) -> list[Unknown]:
    """The same need can block more than one explanation; list it once."""
    seen, out = set(), []
    for u in unknowns:
        if u.need not in seen:
            seen.add(u.need)
            out.append(u)
    return out


def markdown(p: Playbook) -> str:
    return render("playbook.md.j2", p=p)


def check_links(p: Playbook, run: Run, known_events: set[str]) -> list[str]:
    """Every step links to a real policy section and to a finding or a named unknown; every finding to records."""
    problems = []
    findings = {f.finding_id: f for f in run.findings}
    queries = {q.query_id for q in run.queries}
    for s in p.steps:
        sec = section(s.section_id)
        if sec is None:
            problems.append(f"{s.step_id}: policy section {s.section_id} does not exist in {p.policy['version']}")
        elif s.text not in {x["text"] for x in sec["steps"]}:
            problems.append(f"{s.step_id}: text is not from the approved policy")
        if not s.finding_ids and not s.unknowns:
            problems.append(f"{s.step_id}: links to no finding and no unknown")
        problems += [f"{s.step_id}: unknown finding {f}" for f in s.finding_ids if f not in findings]
        for u in s.unknowns:
            problems += [f"{s.step_id}: unknown query {q}" for q in u.checked_queries if q not in queries]
    for f in run.findings:
        if not f.event_ids:
            problems.append(f"{f.finding_id}: cites no records")
        problems += [f"{f.finding_id}: record {e} is not in the pack timeline" for e in f.event_ids if e not in known_events]
    return problems
