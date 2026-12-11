"""Isolation Forest fitted on an earlier reference period, with a label-free frozen threshold."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest

from ..core import timeutil
from .features import FEATURE_VERSION, MODEL_FEATURES, FeatureRow

MODEL_VERSION = "iforest-1.0.0"
ALERT_BUDGET = 0.03  # share of validation payments the threshold is allowed to flag
MIN_REFERENCE = 100


class ModelUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Anomaly:
    """`strength` runs 0 to 1. It is not a probability of fraud."""

    score: float
    threshold: float
    flagged: bool
    strength: float
    drivers: tuple[tuple[str, float], ...]


def frame(rows: list[FeatureRow]) -> pd.DataFrame:
    return pd.DataFrame([r.values for r in rows], columns=list(MODEL_FEATURES), dtype=float)


@dataclass
class AnomalyModel:
    forest: IsolationForest
    meta: dict

    def raw(self, table: pd.DataFrame) -> np.ndarray:
        return -self.forest.score_samples(table.to_numpy())

    def score(self, rows: list[FeatureRow], explain: bool = False) -> list[Anomaly]:
        if not rows:
            return []
        table = frame(rows)
        scores = self.raw(table)
        centre, threshold = self.meta["reference_median"], self.meta["threshold"]
        drivers: list[tuple[tuple[str, float], ...]] = [()] * len(rows)
        if explain:
            drivers = self._drivers(table, scores)
        return [
            Anomaly(
                score=round(float(s), 4), threshold=round(threshold, 4), flagged=bool(s >= threshold),
                strength=round(float(np.clip((s - centre) / (2 * (threshold - centre)), 0, 1)), 4), drivers=d,
            )
            for s, d in zip(scores, drivers, strict=True)
        ]

    def _drivers(self, table: pd.DataFrame, scores: np.ndarray) -> list[tuple[tuple[str, float], ...]]:
        """How far the score falls when one feature is set to its reference median."""
        drops = {}
        for name in MODEL_FEATURES:
            usual = table.copy()
            usual[name] = self.meta["feature_medians"][name]
            drops[name] = scores - self.raw(usual)
        out = []
        for i in range(len(table)):
            ranked = sorted(((n, round(float(d[i]), 4)) for n, d in drops.items()), key=lambda x: -x[1])
            out.append(tuple((n, d) for n, d in ranked[:3] if d > 0.005))
        return out

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.forest, folder / "forest.joblib")
        self.meta["sha256"] = hashlib.sha256((folder / "forest.joblib").read_bytes()).hexdigest()
        (folder / "metadata.json").write_text(json.dumps(self.meta, indent=2), encoding="utf-8")


def load(folder: Path) -> AnomalyModel:
    """Refuse a model that is missing, altered, or built for other features or another scikit-learn."""
    path, meta_path = folder / "forest.joblib", folder / "metadata.json"
    if not path.exists() or not meta_path.exists():
        raise ModelUnavailable("No trained model found. Run `bankguard train`.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if hashlib.sha256(path.read_bytes()).hexdigest() != meta.get("sha256"):
        raise ModelUnavailable("Model file does not match its recorded checksum. Run `bankguard train`.")
    if meta["feature_version"] != FEATURE_VERSION or meta["sklearn_version"] != sklearn.__version__:
        raise ModelUnavailable("Model was built for a different version. Run `bankguard train`.")
    return AnomalyModel(joblib.load(path), meta)


def _utc(text: str) -> str:
    return timeutil.to_utc_text(timeutil.parse_aware(text))


def train(rows: list[FeatureRow], periods: dict, excluded: dict[str, str], seed: int = 7) -> AnomalyModel:
    """`excluded` maps payment_id to a reason (disputed, reversed). Those rows are dropped, never relabelled."""
    ref_start, ref_end = map(_utc, periods["reference"])
    val_start, val_end = map(_utc, periods["validation"])
    in_reference = [r for r in rows if ref_start <= r.occurred_at < ref_end]
    dropped: dict[str, int] = {}
    reference = []
    for r in in_reference:
        reason = excluded.get(r.payment_id) or ("cold_start" if r.cold_start else None)
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
        else:
            reference.append(r)
    validation = [r for r in rows if val_start <= r.occurred_at < val_end and not r.cold_start]
    if len(reference) < MIN_REFERENCE or not validation:
        raise ModelUnavailable(
            f"Need at least {MIN_REFERENCE} reference payments and some validation payments; "
            f"have {len(reference)} and {len(validation)}."
        )
    table = frame(reference)
    samples = min(256, len(reference))
    forest = IsolationForest(n_estimators=200, max_samples=samples, random_state=seed, n_jobs=1)
    forest.fit(table.to_numpy())
    model = AnomalyModel(forest, {})
    centre = float(np.median(model.raw(table)))
    threshold = float(np.quantile(model.raw(frame(validation)), 1 - ALERT_BUDGET))
    model.meta = {
        "model_version": MODEL_VERSION, "feature_version": FEATURE_VERSION, "features": list(MODEL_FEATURES),
        "sklearn_version": sklearn.__version__, "seed": seed, "n_estimators": 200, "max_samples": samples,
        "trained_at": timeutil.now_utc(), "reference_period": [ref_start, ref_end],
        "validation_period": [val_start, val_end], "reference_rows": len(reference),
        "reference_rows_excluded": dropped, "validation_rows": len(validation), "alert_budget": ALERT_BUDGET,
        "threshold": threshold, "threshold_source": "validation quantile, no labels used",
        "reference_median": centre, "feature_medians": {k: float(v) for k, v in table.median().items()},
        "note": "An anomaly is unusual behaviour. It is not evidence of wrongdoing.",
    }
    return model
