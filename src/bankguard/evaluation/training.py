"""Train the learned scorecard and the check-picker tree from a dataset folder. CPU only, seconds to minutes.

Every score reported here is cross-validated by world: each fold holds out whole seeds, so a model is never scored
on a world it saw. The benchmark world is never in a dataset at all.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.model_selection import GroupKFold
from sklearn.tree import DecisionTreeClassifier

from ..core import timeutil
from ..core.settings import load_config
from ..investigate.policy import CONCLUDE, tokens
from ..ranking import learned

RANKER_VERSION = "ranker-1.0.0"
PLANNER_VERSION = "planner-tree-1.0.0"
C_GRID = (0.01, 0.03, 0.1, 0.3, 1.0)
SEED = 7


def _manifest(folder: Path) -> dict:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} does not match its checksum in the manifest")
    return manifest


def _folds(groups: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    k = min(4, len(set(groups)))
    if k < 2:
        raise ValueError("Cross-validation needs a dataset with at least two seeds")
    return list(GroupKFold(n_splits=k).split(groups, groups=groups))


def _points(frame: pd.DataFrame) -> np.ndarray:
    """The points score rebuilt from its stored factor shares, as the baseline the learned models must beat."""
    scoring = load_config("scoring")
    total = sum(frame[f"factor:{k}"] * spec["max"] for k, spec in scoring["factors"].items())
    total -= sum(frame[f"deduction:{k}"] * spec["points"] for k, spec in scoring["deductions"].items())
    return np.clip(total.to_numpy(), 0, 100)


def _standardise(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean, scale = x.mean(axis=0), x.std(axis=0)
    return mean, np.where(scale < 1e-9, 1.0, scale)


def _summary(values: list[float]) -> dict:
    return {"mean": round(float(np.mean(values)), 4), "sd": round(float(np.std(values)), 4),
            "folds": [round(float(v), 4) for v in values]}


def train_ranker(folder: Path) -> tuple[dict, dict]:
    """Returns the scorecard body to ship and a cross-validation report."""
    manifest = _manifest(folder)
    frame = pd.read_csv(folder / "incidents.csv")
    names = learned.feature_names()
    if manifest["versions"]["rules"] != load_config("rules")["version"] or list(frame.columns[4:]) != names:
        raise ValueError("The dataset was built for other rules or features. Build a new one with `bankguard dataset`")
    x, y, groups = frame[names].to_numpy(float), frame["label"].to_numpy(int), frame["seed"].to_numpy()
    folds = _folds(groups)
    report: dict = {"points": [], "gbdt": [], "logistic": {c: [] for c in C_GRID}}
    points = _points(frame)
    for train, test in folds:
        report["points"].append(average_precision_score(y[test], points[test]))
        mean, scale = _standardise(x[train])
        for c in C_GRID:
            lr = LogisticRegression(alpha=1 / c, max_iter=5000).fit((x[train] - mean) / scale, y[train])
            report["logistic"][c].append(average_precision_score(y[test], lr.decision_function((x[test] - mean) / scale)))
        gbdt = HistGradientBoostingClassifier(random_state=SEED, max_iter=300, learning_rate=0.05)
        report["gbdt"].append(average_precision_score(y[test], gbdt.fit(x[train], y[train]).predict_proba(x[test])[:, 1]))
    best = max(C_GRID, key=lambda c: (np.mean(report["logistic"][c]), -c))
    mean, scale = _standardise(x)
    final = LogisticRegression(alpha=1 / best, max_iter=5000).fit((x - mean) / scale, y)
    cv = {"metric": "average precision (PR-AUC), folds hold out whole worlds", "points_score": _summary(report["points"]),
          "logistic": _summary(report["logistic"][best]), "gbdt_reference": _summary(report["gbdt"]),
          "c_grid": {str(c): round(float(np.mean(v)), 4) for c, v in report["logistic"].items()}, "chosen_c": best}
    body = {
        "version": RANKER_VERSION, "kind": "logistic scorecard on standardised incident features",
        "trained_at": timeutil.now_utc(),
        "trained_for": {"rules": manifest["versions"]["rules"], "scoring": manifest["versions"]["scoring"],
                        "generator": manifest["versions"]["generator"], "features": manifest["versions"]["features"]},
        "dataset": {"version": manifest["dataset_version"], "seeds": manifest["seeds"], "rows": int(len(y)),
                    "positives": int(y.sum()), "incidents_csv_sha256": manifest["files"]["incidents.csv"]},
        "cross_validation": cv, "features": names, "mean": [round(float(v), 6) for v in mean],
        "scale": [round(float(v), 6) for v in scale], "coef": [round(float(v), 6) for v in final.coef_[0]],
        "intercept": round(float(final.intercept_[0]), 6),
    }
    return body, cv


def gbdt_reference(folder: Path) -> HistGradientBoostingClassifier:
    """A black-box reference for the benchmark only. It is never shipped or shown as a score."""
    frame = pd.read_csv(folder / "incidents.csv")
    names = learned.feature_names()
    model = HistGradientBoostingClassifier(random_state=SEED, max_iter=300, learning_rate=0.05)
    return model.fit(frame[names].to_numpy(float), frame["label"].to_numpy(int))


def _planner_rows(folder: Path) -> tuple[list[set[str]], list[str], list[dict], list[int]]:
    seen, labels, metas, seeds = [], [], [], []
    with (folder / "planner.jsonl").open(encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            if e["kind"] not in ("Plan", "Assess"):
                continue  # conclusions are read off the contract, not learned
            stage = e["kind"].lower()
            reply = e["reply"]
            seen.append(tokens(e["payload"], stage))
            labels.append(CONCLUDE if reply.get("action") == "conclude" else reply["bundle_id"])
            metas.append({**e["meta"], "stage": stage})
            seeds.append(e["meta"]["seed"])
    return seen, labels, metas, seeds


def train_planner(folder: Path, max_depth: int = 8, min_leaf: int = 10) -> tuple[dict, dict]:
    manifest = _manifest(folder)
    if manifest["versions"]["contracts"] != load_config("contracts")["version"]:
        raise ValueError("The dataset was built for other contracts. Build a new one with `bankguard dataset`")
    seen, labels, metas, seeds = _planner_rows(folder)
    counts = Counter(t for s in seen for t in s)
    vocabulary = sorted(t for t, n in counts.items() if n >= 5)
    x = np.array([[t in s for t in vocabulary] for s in seen], dtype=np.uint8)
    y, groups = np.array(labels), np.array(seeds)

    def fixed(meta: dict) -> str:
        det = meta["deterministic"]
        index = 0 if meta["stage"] == "plan" else 1
        return det[index] if index < len(det) else CONCLUDE

    agree_tree, agree_fixed = [], []
    for train, test in _folds(groups):
        tree = DecisionTreeClassifier(max_depth=max_depth, min_samples_leaf=min_leaf, random_state=SEED)
        tree.fit(x[train], y[train])
        agree_tree.append(float(np.mean(tree.predict(x[test]) == y[test])))
        agree_fixed.append(float(np.mean([fixed(metas[i]) == y[i] for i in test])))
    tree = DecisionTreeClassifier(max_depth=max_depth, min_samples_leaf=min_leaf, random_state=SEED).fit(x, y)
    t = tree.tree_
    cv = {"metric": "share of choices that match the oracle's, folds hold out whole worlds",
          "tree": _summary(agree_tree), "fixed_order": _summary(agree_fixed), "examples": int(len(y)),
          "leaves": int(tree.get_n_leaves()), "depth": int(tree.get_depth())}
    body = {
        "version": PLANNER_VERSION, "kind": "decision tree over the agent payload (stage, reason, alerts, findings, open checks)",
        "trained_at": timeutil.now_utc(),
        "trained_for": {"contracts": manifest["versions"]["contracts"], "rules": manifest["versions"]["rules"],
                        "generator": manifest["versions"]["generator"]},
        "dataset": {"version": manifest["dataset_version"], "seeds": manifest["seeds"], "examples": int(len(y)),
                    "planner_jsonl_sha256": manifest["files"]["planner.jsonl"]},
        "cross_validation": cv, "vocabulary": vocabulary, "classes": [str(c) for c in tree.classes_],
        "tree": {"feature": [int(v) for v in t.feature], "left": [int(v) for v in t.children_left],
                 "right": [int(v) for v in t.children_right],
                 "value": [[round(float(v), 6) for v in row[0]] for row in t.value]},
    }
    return body, cv


def write_json(path: Path, body: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
