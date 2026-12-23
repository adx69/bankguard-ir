"""Training datasets from labelled synthetic worlds. Built on the CPU, a few worlds at a time.

Seeds must differ from the benchmark seed, so nothing trained here has seen a benchmark case. The output is plain
files: incidents.csv for the ranker, planner.jsonl (chat format) for the check-picker, and a manifest with versions
and checksums so a trained model can say exactly what it learned from. planner.jsonl holds oracle replays from the
worlds, then contract-labelled conclusions for every reachable set of findings (see grid.py).
"""

import csv
import hashlib
import json
import os
import platform
import shutil
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path

from .. import __version__
from ..core import db, timeutil
from ..core.settings import load_config
from ..ml.features import FEATURE_VERSION
from ..ranking import learned
from ..simulation.generator import GENERATOR_VERSION
from . import grid, oracle
from .world import build_world

DATASET_VERSION = "dataset-1.1.0"  # 1.1: findings carry their roles; contract-labelled conclusions added


def parse_seeds(text: str) -> list[int]:
    """'1001-1008' or '1001,1003,1005'."""
    out: list[int] = []
    for part in text.split(","):
        lo, _, hi = part.strip().partition("-")
        out += list(range(int(lo), int(hi or lo) + 1))
    return sorted(set(out))


def _one_world(args: tuple[int, str, str]) -> dict:
    seed, profile, work = args
    started = time.perf_counter()
    home = Path(work)
    w = build_world(home, profile, seed)
    rows = []
    with closing(db.connect(w.settings.db_path)) as conn:
        stored = {r["incident_id"]: r for r in conn.execute("SELECT * FROM incidents")}
        for incident in w.analysis.incidents:
            split = w.period(incident.context.events[0].occurred_at)
            if split in ("validation", "test"):  # the reference period holds no attacks; it trains the anomaly model
                row = stored[incident.incident_id]
                rows.append({"seed": seed, "split": split, "incident_id": incident.incident_id,
                             "label": w.label(incident), **learned.features(row)})
        owner = {p: r["incident_id"] for r in stored.values() for p in json.loads(r["score_body"])["disputed_payments"]}
        planner, cases = [], []
        for case in w.truth["cases"]:
            incident = owner.get(case["payment_ref"])
            if incident is None:
                continue
            found = oracle.label_case(conn, incident, case["payment_ref"], case["expected_outcome"],
                                      frozenset(case["supporting_records"]), w.record_of)
            meta = {"source": "oracle_replay", "seed": seed, "case_id": case["case_id"], "scenario": case["scenario"], "split": case["split"],
                    "expected": case["expected_outcome"], "best": found["best"], "hit": found["hit"],
                    "deterministic": found["deterministic"], "deterministic_outcome": found["deterministic_outcome"],
                    "support": len(case["supporting_records"]), "deterministic_cited": found["deterministic_cited"],
                    "oracle_cited": found["oracle_cited"]}
            cases.append(meta)
            planner += [{"messages": e["messages"], "kind": e["kind"], "payload": e["payload"], "reply": e["reply"],
                         "meta": meta} for e in found["examples"]]
    shutil.rmtree(home, ignore_errors=True)
    return {"seed": seed, "rows": rows, "planner": planner, "cases": cases,
            "seconds": round(time.perf_counter() - started, 1)}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def build(out: Path, seeds: list[int], profile: str = "benchmark", workers: int = 2, log=print) -> dict:
    cfg = load_config("evaluation")
    benchmark_seed = cfg["seed"]
    for held_out in (cfg["seed"], cfg["stress_seed"]):
        if held_out in seeds:
            raise ValueError(f"Seed {held_out} is held out for the benchmark. Training on it would leak test cases")
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} is not empty. Choose a new folder so earlier datasets stay unchanged")
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    jobs = [(s, profile, str(work / f"seed-{s}")) for s in seeds]
    results = []
    # Few workers: each world holds about 700 MB while it is built, and the machine may be small.
    with ProcessPoolExecutor(max_workers=max(1, min(workers, len(seeds)))) as pool:
        for r in pool.map(_one_world, jobs):
            log(f"seed {r['seed']}: {len(r['rows'])} incidents, {len(r['cases'])} cases, "
                f"{len(r['planner'])} planner examples in {r['seconds']} s")
            results.append(r)
    shutil.rmtree(work, ignore_errors=True)
    names = ["seed", "split", "incident_id", "label", *learned.feature_names()]
    with (out / "incidents.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=names)
        writer.writeheader()
        for r in results:
            writer.writerows(r["rows"])
    replays = [e for r in results for e in r["planner"]]
    concluded = [e for e in replays if e["kind"] == "Conclude"]
    seen = {grid.key(f["predicate"] for f in e["payload"]["findings"]) for e in concluded}
    labelled = grid.examples(load_config("contracts"), [e["payload"]["case"] for e in concluded], seen)
    with (out / "planner.jsonl").open("w", encoding="utf-8") as f:
        for example in replays + labelled:
            f.write(json.dumps(example, ensure_ascii=True) + "\n")
    with (out / "cases.jsonl").open("w", encoding="utf-8") as f:
        for r in results:
            for case in r["cases"]:
                f.write(json.dumps(case) + "\n")
    rows = [row for r in results for row in r["rows"]]
    cases = [c for r in results for c in r["cases"]]
    manifest = {
        "dataset_version": DATASET_VERSION, "created_at": timeutil.now_utc(), "app_version": __version__,
        "profile": profile, "seeds": seeds, "benchmark_seed_excluded": benchmark_seed,
        "versions": {"generator": GENERATOR_VERSION, "rules": load_config("rules")["version"],
                     "scoring": load_config("scoring")["version"], "contracts": load_config("contracts")["version"],
                     "features": FEATURE_VERSION},
        "counts": {"incidents": len(rows), "positive_incidents": sum(r["label"] for r in rows),
                   "cases": len(cases), "oracle_hits": sum(c["hit"] for c in cases),
                   "deterministic_correct": sum(c["deterministic_outcome"] == c["expected"] for c in cases),
                   "planner_examples": len(replays), "grid_examples": len(labelled),
                   "grid_sets": len({e["meta"]["finding_set"] for e in labelled}), "replay_sets": len(seen),
                   "grid_holdout_sets": len({e["meta"]["finding_set"] for e in labelled if e["meta"]["holdout"]})},
        "machine": {"cpus": os.cpu_count(), "platform": platform.platform(), "workers": workers},
        "seconds_per_world": {str(r["seed"]): r["seconds"] for r in results},
        "files": {p.name: _sha256(p) for p in sorted(out.glob("*")) if p.is_file() and p.name != "manifest.json"},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
