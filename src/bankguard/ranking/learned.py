"""Learned scorecard: a logistic model over the stored incident, shipped as versioned JSON weights.

It is a second opinion on queue order, trained offline on labelled synthetic worlds whose seeds differ from the
benchmark's. It never changes the points score, never decides an outcome, and shows what each feature added.
The same `features` function builds training rows and scores incidents here, so the two cannot drift apart.
"""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..core import timeutil
from ..core.settings import load_config

MODEL_PATH = Path(__file__).parents[1] / "config" / "models" / "ranker.json"
BEHAVIOUR = ("hour_rarity", "device_novel", "ip_novel", "payee_novel", "amount_z", "payments_1h", "payments_24h",
             "failed_logins_1h")


def feature_names() -> list[str]:
    scoring, rules = load_config("scoring"), load_config("rules")
    return [*(f"factor:{k}" for k in scoring["factors"]), *(f"deduction:{k}" for k in scoring["deductions"]),
            *(f"rule:{k}" for k in rules["rules"]), "anomaly:max", "anomaly:none",
            *(f"behaviour:{k}" for k in BEHAVIOUR), "amount:log10", "alerts:log", "span:log_hours", "disputed"]


def features(row: Mapping) -> dict[str, float]:
    """One incident row as stored by the pipeline. Every value was known when the incident was built."""
    body = json.loads(row["score_body"])
    fired = set(json.loads(row["rule_ids"]))
    out = dict.fromkeys(feature_names(), 0.0)
    for f in body["factors"]:
        out[f"factor:{f['key']}"] = f["points"] / f["max"] if f["max"] else 0.0
    for d in body["deductions"]:
        out[f"deduction:{d['key']}"] = 1.0
    for rule in fired:
        if f"rule:{rule}" in out:
            out[f"rule:{rule}"] = 1.0
    scored = [a["anomaly"]["score"] for a in body["anomalies"] if a["anomaly"]]
    out["anomaly:max"], out["anomaly:none"] = max(scored, default=0.0), float(not scored)
    for name in BEHAVIOUR:
        values = [a["values"][name] for a in body["anomalies"] if name in a["values"] and name not in a["missing"]]
        out[f"behaviour:{name}"] = max(values, default=0.0)
    out["amount:log10"] = math.log10((row["amount_paise"] or 0) / 100 + 1)
    out["alerts:log"] = math.log1p(row["alert_count"] or 0)
    out["span:log_hours"] = math.log1p(max(timeutil.minutes_between(row["first_at"], row["last_at"]), 0) / 60)
    out["disputed"] = float(bool(row["disputed"]))
    return out


@dataclass
class Contribution:
    feature: str
    value: float
    logit: float  # change from an average training incident, in log-odds


@dataclass
class LearnedRisk:
    risk: float  # 0-1 on the synthetic training worlds; not a real-world fraud probability
    contributions: list[Contribution]


@dataclass
class Scorecard:
    body: dict

    @property
    def version(self) -> str:
        return self.body["version"]

    def problem(self) -> str | None:
        """Why the weights must not be used with the current configuration, if they must not."""
        wanted = self.body["trained_for"]
        current = {"rules": load_config("rules")["version"], "scoring": load_config("scoring")["version"]}
        stale = [f"{k} {wanted[k]} (now {current[k]})" for k in current if wanted.get(k) != current[k]]
        if stale:
            return f"Trained for {', '.join(stale)}. Retrain with `bankguard train-ranker` before using it"
        if self.body["features"] != feature_names():
            return "The feature list changed since training. Retrain with `bankguard train-ranker`"
        return None

    def score(self, row: Mapping) -> LearnedRisk:
        x = features(row)
        b = self.body
        parts = [Contribution(name, x[name], coef * (x[name] - mean) / scale)
                 for name, mean, scale, coef in zip(b["features"], b["mean"], b["scale"], b["coef"], strict=True)]
        z = b["intercept"] + sum(p.logit for p in parts)
        risk = 1 / (1 + math.exp(-max(min(z, 40), -40)))
        return LearnedRisk(risk, sorted(parts, key=lambda p: -abs(p.logit)))


@lru_cache(maxsize=4)
def _read(path: Path, stamp: float) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load(path: Path = MODEL_PATH) -> tuple[Scorecard | None, str | None]:
    """The scorecard, or None and the reason it is unavailable. A missing or stale file is never an error."""
    if not path.exists():
        return None, "No learned scorecard has been trained. Run `bankguard dataset` then `bankguard train-ranker`"
    card = Scorecard(_read(path, path.stat().st_mtime))
    problem = card.problem()
    return (None, problem) if problem else (card, None)
