"""Independent check of a finished run: citations exist, are in scope, and support the claim."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.models import Event
from ..core.settings import load_config
from .predicates import PREDICATES

if TYPE_CHECKING:
    from .engine import Run


def validate_run(run: Run, case_events: dict[str, Event]) -> list[str]:
    """`case_events` holds only what this run's own queries returned, plus any replay record."""
    from .engine import evaluate_contracts

    problems, known = [], {f.finding_id for f in run.findings}
    for f in run.findings:
        predicate = PREDICATES.get(f.predicate)
        if predicate is None:
            problems.append(f"{f.finding_id}: unknown claim type {f.predicate}")
            continue
        outside = [e for e in f.event_ids if e not in case_events]
        if outside or not f.event_ids:
            problems.append(f"{f.finding_id}: cites {len(outside) or 'no'} records outside this case")
            continue
        cited = [case_events[e] for e in f.event_ids]
        if not predicate.supports(cited, run.scope):
            problems.append(f"{f.finding_id}: cited records do not support '{f.predicate}'")
        elif f.statement != predicate.statement(cited, run.scope):
            problems.append(f"{f.finding_id}: statement was altered")
    for c in run.conflicts:
        problems += [f"conflict cites unknown finding {i}" for i in c.finding_ids if i not in known]
    results = evaluate_contracts(load_config("contracts"), run.findings)
    supported = [h.id for h in results if h.status == "supported"]
    expected = supported[0] if len(supported) == 1 else "inconclusive"
    if run.outcome != expected:
        problems.append(f"outcome '{run.outcome}' does not follow from the findings, which give '{expected}'")
    return problems
