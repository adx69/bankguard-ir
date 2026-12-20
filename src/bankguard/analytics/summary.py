"""Operational summary for the analytics page: counts read straight from the stored tables."""

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

from ..core import timeutil
from ..core.db import get_meta

WINDOWS = {"7": 7, "14": 14, "30": 30, "all": None}


@dataclass
class Summary:
    window: str
    start: str | None
    as_of: str | None
    incidents: int = 0
    disputed: int = 0
    alerts: int = 0
    runs: int = 0
    decisions: int = 0
    per_day: list[tuple[str, int, int]] = field(default_factory=list)  # day, incidents, disputed
    by_rule: list[tuple[str, int]] = field(default_factory=list)
    score_bins: list[tuple[str, int]] = field(default_factory=list)
    outcomes: list[tuple[str, int]] = field(default_factory=list)
    modes: list[tuple[str, int]] = field(default_factory=list)
    actions: list[tuple[str, int]] = field(default_factory=list)


def summary(conn: sqlite3.Connection, window: str) -> Summary:
    window = window if window in WINDOWS else "all"
    as_of = get_meta(conn, "as_of")
    days = WINDOWS[window]
    start = timeutil.shift(as_of, days=-days) if as_of and days else None
    floor = start or ""
    out = Summary(window=window, start=start, as_of=as_of)
    rows = conn.execute("SELECT incident_id, first_at, disputed, score, rule_ids FROM incidents WHERE first_at >= ?",
                        (floor,)).fetchall()
    ids = [r["incident_id"] for r in rows]
    out.incidents, out.disputed = len(rows), sum(r["disputed"] for r in rows)
    per_day, disputed_day = Counter(r["first_at"][:10] for r in rows), Counter(r["first_at"][:10] for r in rows if r["disputed"])
    if rows:
        first, last = min(per_day), max(per_day)
        day, span = first, []
        while day <= last:
            span.append(day)
            day = timeutil.shift(f"{day}T00:00:00Z", days=1)[:10]
        out.per_day = [(d, per_day[d], disputed_day[d]) for d in span]
    out.alerts = conn.execute("SELECT COUNT(*) FROM alerts WHERE occurred_at >= ?", (floor,)).fetchone()[0]
    out.by_rule = [(r[0], r[1]) for r in conn.execute(
        "SELECT rule_id, COUNT(*) FROM alerts WHERE occurred_at >= ? GROUP BY rule_id ORDER BY 2 DESC, 1", (floor,))]
    bins = Counter(min(int(r["score"] // 10), 9) for r in rows)
    out.score_bins = [(f"{10 * b}–{10 * b + 10}", bins[b]) for b in range(10)]
    marks = ",".join("?" * len(ids))
    if ids:
        runs = conn.execute(f"SELECT outcome, mode_actual, body FROM runs WHERE incident_id IN ({marks})", ids).fetchall()  # noqa: S608
        out.runs = len(runs)
        out.outcomes = Counter(r["outcome"] for r in runs).most_common()

        def mode(r: sqlite3.Row) -> str:
            name = json.loads(r["body"]).get("model_name") or ""
            return "learned_tree" if r["mode_actual"] == "local_agent" and "learned decision tree" in name else r["mode_actual"]

        out.modes = Counter(mode(r) for r in runs).most_common()
        acts = conn.execute(f"SELECT action FROM decisions WHERE incident_id IN ({marks})", ids).fetchall()  # noqa: S608
        out.decisions = len(acts)
        out.actions = Counter(a["action"] for a in acts).most_common()
    return out
