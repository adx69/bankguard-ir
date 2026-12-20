"""Model monitoring: is the recent population still like the one the anomaly model learned from?

Drift says the inputs changed. It does not say the model is wrong, and nothing here changes a score.
"""

import sqlite3
from dataclasses import dataclass, field

import numpy as np

from ..core import timeutil
from ..core.db import all_events, get_meta
from ..core.settings import load_config
from ..detect.rules import detect
from ..ml import model as ml
from ..ml.features import MODEL_FEATURES, FeatureRow
from ..pipeline import excluded_payments


def psi(reference: list[float], current: list[float], bins: int) -> float | None:
    """Population stability index over the reference's quantile bins. Identical populations give 0.

    Bins are (-inf, e1], (e1, e2], ... so a value equal to an edge falls below it. That keeps a feature that is
    always 0 in the reference apart from the 1s that appear later.
    """
    if not reference or not current:
        return None
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)[1:-1]))
    count = len(edges) + 1
    ref = np.bincount(np.searchsorted(edges, reference, side="left"), minlength=count) / len(reference)
    cur = np.bincount(np.searchsorted(edges, current, side="left"), minlength=count) / len(current)
    ref, cur = np.clip(ref, 1e-4, None), np.clip(cur, 1e-4, None)
    return round(float(np.sum((cur - ref) * np.log(cur / ref))), 4)


def band(value: float | None, cfg: dict) -> str:
    if value is None:
        return "unavailable"
    return "major" if value >= cfg["psi_major"] else "moderate" if value >= cfg["psi_moderate"] else "stable"


@dataclass
class FeatureDrift:
    feature: str
    psi: float | None
    band: str
    reference_mean: float | None
    recent_mean: float | None
    reference_missing: float | None
    recent_missing: float | None


@dataclass
class ScoreDrift:
    edges: list[float]
    reference: list[float]  # share of rows per bin
    recent: list[float]
    threshold: float
    psi: float | None
    band: str
    reference_flagged: float
    recent_flagged: float


@dataclass
class Monitoring:
    problem: str | None
    meta: dict | None = None
    reference_period: list[str] = field(default_factory=list)
    recent_period: list[str] = field(default_factory=list)
    reference_rows: int = 0
    recent_rows: int = 0
    overlap: bool = False
    features: list[FeatureDrift] = field(default_factory=list)
    scores: ScoreDrift | None = None
    config: dict = field(default_factory=dict)


def _values(rows: list[FeatureRow], name: str) -> tuple[list[float], float | None]:
    kept = [r.values[name] for r in rows if name not in r.missing]
    return kept, (round(1 - len(kept) / len(rows), 4) if rows else None)


def _mean(values: list[float]) -> float | None:
    return round(float(np.mean(values)), 4) if values else None


def monitor(conn: sqlite3.Connection, model: ml.AnomalyModel | None, model_problem: str | None = None) -> Monitoring:
    cfg = load_config("analytics")["monitoring"]
    if model is None:
        return Monitoring(problem=model_problem or "No anomaly model is loaded", config=cfg)
    as_of = get_meta(conn, "as_of")
    if not as_of:
        return Monitoring(problem="No records have been analysed yet", config=cfg)
    events = all_events(conn)
    rows = [r for r in detect(events).features.values() if not r.cold_start]
    excluded = excluded_payments(events)
    ref_period = model.meta["reference_period"]
    recent_period = [timeutil.shift(as_of, days=-cfg["recent_days"]), as_of]
    reference = [r for r in rows if ref_period[0] <= r.occurred_at < ref_period[1] and r.payment_id not in excluded]
    recent = [r for r in rows if recent_period[0] <= r.occurred_at <= recent_period[1]]
    out = Monitoring(problem=None, meta=model.meta, reference_period=ref_period, recent_period=recent_period,
                     reference_rows=len(reference), recent_rows=len(recent),
                     overlap=recent_period[0] < ref_period[1], config=cfg)
    enough = len(reference) >= cfg["min_rows"] and len(recent) >= cfg["min_rows"]
    if not enough:
        out.problem = (f"Too few payments to compare: {len(reference)} in the reference period and {len(recent)} "
                       f"in the last {cfg['recent_days']} days; at least {cfg['min_rows']} each are needed")
        return out
    for name in MODEL_FEATURES:
        ref_values, ref_missing = _values(reference, name)
        cur_values, cur_missing = _values(recent, name)
        value = psi(ref_values, cur_values, cfg["bins"]) if min(len(ref_values), len(cur_values)) >= cfg["min_rows"] else None
        out.features.append(FeatureDrift(name, value, band(value, cfg), _mean(ref_values), _mean(cur_values),
                                         ref_missing, cur_missing))
    out.features.sort(key=lambda f: (f.psi is None, -(f.psi or 0)))
    ref_scores = model.raw(ml.frame(reference))
    cur_scores = model.raw(ml.frame(recent))
    low, high = float(min(ref_scores.min(), cur_scores.min())), float(max(ref_scores.max(), cur_scores.max()))
    edges = list(np.linspace(low, high, 13))
    share = lambda s: list(np.histogram(s, bins=edges)[0] / len(s))  # noqa: E731
    threshold = model.meta["threshold"]
    score_psi = psi(list(ref_scores), list(cur_scores), cfg["bins"])
    out.scores = ScoreDrift(edges=[round(e, 4) for e in edges], reference=share(ref_scores), recent=share(cur_scores),
                            threshold=round(threshold, 4), psi=score_psi, band=band(score_psi, cfg),
                            reference_flagged=round(float(np.mean(ref_scores >= threshold)), 4),
                            recent_flagged=round(float(np.mean(cur_scores >= threshold)), 4))
    return out
