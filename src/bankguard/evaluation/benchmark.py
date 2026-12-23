"""Seeded benchmark. Reads simulation truth, which only this package and the CLI may do.

Every number written here is measured in this run. A measurement that could not be made is written as null
with the reason, never as zero.
"""

import json
import math
import os
import platform
import shutil
import statistics
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import sklearn
from sklearn.metrics import average_precision_score, f1_score

from .. import __version__, pipeline
from ..core import db, timeutil
from ..core.settings import Settings, load_config
from ..detect.rules import detect
from ..ingest.service import import_dir
from ..investigate import policy as planner
from ..investigate.runs import case_events, recheck, start_run
from ..ml import model as ml
from ..ranking import learned
from ..simulation import generator
from . import cases as hand
from . import training
from .world import build_world

CAVEAT = ("Synthetic data from a simulator written by the same team as the evidence contracts, so agreement is "
          "partly by design. Expected outcomes are fixed before random record loss, so a sensible abstention after "
          "loss counts as a miss. These numbers say nothing about real fraud rates.")


def _machine() -> dict:
    mem = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                mem = f"{int(line.split()[1]) / 1024 / 1024:.1f} GiB"
    except OSError:
        pass
    return {"platform": platform.platform(), "machine": platform.machine(), "cpus": os.cpu_count(),
            "memory": mem or "not recorded", "python": sys.version.split()[0], "scikit-learn": sklearn.__version__}


def _utc(text: str) -> str:
    return timeutil.to_utc_text(timeutil.parse_aware(text))


def _pairs(n: int) -> int:
    return n * (n - 1) // 2


def _pct(values: list[float], p: int) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return round(ordered[k], 2)


def _ratio(a: float, b: float) -> float | None:
    return None if not b else round(a / b, 4)


# --- grouping ------------------------------------------------------------------------------------------------------
def grouping(analysis: pipeline.Analysis, record_of: dict[str, str], activity: dict[str, str]) -> dict:
    """Pairwise over alerts: two alerts belong together when their trigger records come from one activity."""
    incident_of = {a: i.incident_id for i in analysis.incidents for g in i.groups for a in g.alert_ids}
    cell, by_incident, by_activity = Counter(), Counter(), Counter()
    users_in = defaultdict(set)
    acts_in = defaultdict(set)
    unlabelled = 0
    for alert in analysis.detection.alerts:
        act = activity.get(record_of.get(alert.trigger_event_id, ""))
        if act is None:
            unlabelled += 1
            continue
        inc = incident_of[alert.alert_id]
        cell[inc, act] += 1
        by_incident[inc] += 1
        by_activity[act] += 1
        users_in[inc].add(alert.user_id)
        acts_in[inc].add(act)
    together = sum(_pairs(n) for n in cell.values())
    predicted = sum(_pairs(n) for n in by_incident.values())
    actual = sum(_pairs(n) for n in by_activity.values())
    mixed = [i for i, acts in acts_in.items() if len(acts) > 1]
    cross_user = [i for i in mixed if len(users_in[i]) > 1]
    return {
        "alerts": len(analysis.detection.alerts), "unique_alerts": len(analysis.groups),
        "incidents": len(analysis.incidents), "alerts_without_label": unlabelled,
        "pairs_predicted": predicted, "pairs_actual": actual, "pairs_correct": together,
        "pairwise_precision": _ratio(together, predicted), "pairwise_recall": _ratio(together, actual),
        "incidents_mixing_activities": len(mixed), "incidents_mixing_customers": len(cross_user),
        "compression_alerts_per_incident": _ratio(len(analysis.detection.alerts), len(analysis.incidents)),
    }


# --- ranking -------------------------------------------------------------------------------------------------------
def _measure(rows: list[tuple[float, str, int]], capacity: int) -> dict:
    """rows: (score, incident_id, label). Ties break by incident ID so the order is reproducible."""
    rows = sorted(rows, key=lambda r: (-r[0], r[1]))
    y = [r[2] for r in rows]
    positives = sum(y)
    top = rows[:capacity]
    found = sum(r[2] for r in top)
    return {"incidents": len(rows), "positives": positives,
            "pr_auc": round(float(average_precision_score(y, [r[0] for r in rows])), 4) if 0 < positives < len(y) else None,
            "recall_at_capacity": _ratio(found, positives), "precision_at_capacity": _ratio(found, len(top)),
            "capacity": capacity}


def ranking(with_ml: pipeline.Analysis, rules_only: pipeline.Analysis, record_of: dict[str, str],
            activity: dict[str, str], malicious: set[str], test: tuple[str, str], capacity: int) -> dict:
    def label(incident: pipeline.Incident) -> int:
        return int(any(activity.get(record_of.get(e.event_id, "")) in malicious for e in incident.context.events))

    def measure(analysis: pipeline.Analysis, only_undisputed: bool) -> dict:
        return _measure([(i.score.total, i.incident_id, label(i)) for i in analysis.incidents
                         if test[0] <= i.context.events[0].occurred_at < test[1]
                         and not (only_undisputed and i.disputed_payments)], capacity)

    return {"rules": measure(rules_only, False), "rules_ml": measure(with_ml, False),
            "rules_undisputed": measure(rules_only, True), "rules_ml_undisputed": measure(with_ml, True)}


def learned_rankers(db_path: Path, analysis: pipeline.Analysis, label, window: tuple[str, str], capacity: int,
                    dataset: Path | None) -> dict:
    """Points score, learned scorecard and a GBDT reference over the same incidents, ranked the same way."""
    card, card_problem = learned.load()
    gbdt = training.gbdt_reference(dataset) if dataset else None
    with closing(db.connect(db_path)) as conn:
        stored = {r["incident_id"]: r for r in conn.execute("SELECT * FROM incidents")}
    picked = [(i, stored[i.incident_id]) for i in analysis.incidents
              if window[0] <= i.context.events[0].occurred_at < window[1]]
    names = learned.feature_names()
    scores = {"points": [row["score"] for _, row in picked],
              "scorecard": [card.score(row).risk for _, row in picked] if card else None,
              "gbdt": list(gbdt.predict_proba([[learned.features(row)[n] for n in names] for _, row in picked])[:, 1])
              if gbdt is not None and picked else None}
    out: dict = {"scorecard_status": card_problem or (f"{card.version}, trained on seeds {card.body['dataset']['seeds'][0]}"
                                                      f"-{card.body['dataset']['seeds'][-1]}"),
                 "gbdt_status": f"trained on {dataset.name}" if gbdt is not None else
                 "Unavailable: no dataset given (bankguard benchmark --dataset <folder>)"}
    for name, values in scores.items():
        for undisputed in (False, True):
            key = f"{name}_undisputed" if undisputed else name
            out[key] = None if values is None else _measure(
                [(float(v), i.incident_id, label(i)) for (i, _), v in zip(picked, values, strict=True)
                 if not (undisputed and i.disputed_payments)], capacity)
    return out


def stress_test(home: Path, cfg: dict, dataset: Path | None, labels: list[str], log=print) -> dict:
    """An unseen world with stealthier attackers: how much does each model lose?"""
    w = build_world(home / "stress", cfg["stress_profile"], cfg["stress_seed"])
    test = w.periods["test"]
    capacity = cfg["review_capacity_per_day"] * round(timeutil.minutes_between(*test) / 1440)
    cases = [c for c in w.truth["cases"] if c["split"] == "test"]
    log(f"Stress test: {cfg['stress_profile']} seed {cfg['stress_seed']}, {len(cases)} cases")
    tree, _ = planner.load()
    keep = ("cases", "macro_f1", "accuracy", "abstentions", "support_recall", "tool_calls_mean", "unsupported_claims")
    det = investigate(w.settings, cases, "deterministic", labels)
    learned_tree = investigate(w.settings, cases, "local_agent", labels, model=tree) if tree else None
    return {"profile": cfg["stress_profile"], "seed": cfg["stress_seed"],
            "ranking": learned_rankers(w.settings.db_path, w.analysis, w.label, test, capacity, dataset),
            "deterministic": {k: det[k] for k in keep},
            "learned_tree": {k: learned_tree[k] for k in keep} if learned_tree else None}


# --- investigation -------------------------------------------------------------------------------------------------
def investigate(settings: Settings, truth_cases: list[dict], mode: str, labels: list[str], model=None) -> dict:
    with closing(db.connect(settings.db_path)) as conn:
        owner = {}
        for row in conn.execute("SELECT incident_id, score_body FROM incidents WHERE disputed=1"):
            for p in json.loads(row["score_body"])["disputed_payments"]:
                owner[p] = row["incident_id"]
        record_of = dict(conn.execute("SELECT event_id, source || ':' || source_record_id FROM events").fetchall())
    rows = []
    for case in truth_cases:
        incident = owner.get(case["payment_ref"])
        if incident is None:
            rows.append({"case": case["case_id"], "scenario": case["scenario"], "expected": case["expected_outcome"],
                         "actual": "no_incident", "mode_actual": None, "findings": 0, "unsupported": 0,
                         "valid_citations": 0, "support_cited": 0, "support_expected": len(case["supporting_records"]),
                         "tool_calls": 0, "bundles": 0, "model_calls": 0, "latency_ms": None})
            continue
        started = time.perf_counter()
        try:
            run = start_run(settings, incident, payment=case["payment_ref"], mode=mode, model=model)
        except RuntimeError as exc:  # the run failed its own validation and was not stored
            rows.append({"case": case["case_id"], "scenario": case["scenario"], "expected": case["expected_outcome"],
                         "actual": "run_failed", "mode_actual": None, "findings": 0, "unsupported": 0,
                         "valid_citations": 0, "support_cited": 0, "support_expected": len(case["supporting_records"]),
                         "tool_calls": 0, "bundles": 0, "model_calls": 0, "latency_ms": None, "error": str(exc)})
            continue
        latency = (time.perf_counter() - started) * 1000
        with closing(db.connect(settings.db_path)) as conn:
            problems = recheck(conn, run)
            allowed = case_events(conn, run)
        bad = {p.split(":")[0] for p in problems}
        valid = sum(1 for f in run.findings if all(e in allowed for e in f.event_ids))
        cited = {record_of.get(e) for f in run.findings for e in f.event_ids}
        rows.append({"case": case["case_id"], "scenario": case["scenario"], "expected": case["expected_outcome"],
                     "actual": run.outcome, "mode_actual": run.mode_actual, "findings": len(run.findings),
                     "unsupported": sum(1 for f in run.findings if f.finding_id in bad), "valid_citations": valid,
                     "support_cited": len(set(case["supporting_records"]) & cited),
                     "support_expected": len(case["supporting_records"]), "tool_calls": run.counters["tool_calls"],
                     "bundles": run.counters["bundles"], "model_calls": run.counters["model_calls"],
                     "latency_ms": round(latency, 2)})
    return summarise(rows, labels)


def summarise(rows: list[dict], labels: list[str]) -> dict:
    n = len(rows)
    y, p = [r["expected"] for r in rows], [r["actual"] for r in rows]
    findings = sum(r["findings"] for r in rows)
    latencies = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
    per_class = {}
    for label in labels:
        tp = sum(1 for a, b in zip(y, p, strict=True) if a == b == label)
        per_class[label] = {"expected": y.count(label), "predicted": p.count(label),
                            "precision": _ratio(tp, p.count(label)), "recall": _ratio(tp, y.count(label))}
    scen = defaultdict(lambda: {"cases": 0, "correct": 0, "expected": None, "outputs": Counter()})
    for r in rows:
        s = scen[r["scenario"]]
        s["cases"] += 1
        s["correct"] += r["expected"] == r["actual"]
        s["expected"] = r["expected"]
        s["outputs"][r["actual"]] += 1
    modes = Counter(r["mode_actual"] for r in rows)
    return {
        "cases": n, "no_incident_found": p.count("no_incident"), "runs_failed": p.count("run_failed"),
        "accuracy": _ratio(sum(a == b for a, b in zip(y, p, strict=True)), n),
        "macro_f1": round(float(f1_score(y, p, labels=labels, average="macro", zero_division=0)), 4) if n else None,
        "per_class": per_class,
        "confusion": {e: dict(Counter(b for a, b in zip(y, p, strict=True) if a == e)) for e in labels},
        "findings": findings, "unsupported_claims": sum(r["unsupported"] for r in rows),
        "citation_validity": _ratio(sum(r["valid_citations"] for r in rows), findings),
        "support_recall": _ratio(sum(r["support_cited"] for r in rows), sum(r["support_expected"] for r in rows)),
        "abstentions": p.count("inconclusive"),
        "abstentions_where_decisive_expected": sum(1 for a, b in zip(y, p, strict=True)
                                                   if b == "inconclusive" and a != "inconclusive"),
        "tool_calls_mean": round(statistics.mean(r["tool_calls"] for r in rows), 2) if rows else None,
        "tool_calls_max": max((r["tool_calls"] for r in rows), default=None),
        "bundles_max": max((r["bundles"] for r in rows), default=None),
        "model_calls_max": max((r["model_calls"] for r in rows), default=None),
        "modes": dict(modes), "fallback_rate": _ratio(modes.get("fallback", 0), n),
        "latency_ms_p50": _pct(latencies, 50), "latency_ms_p95": _pct(latencies, 95),
        "by_scenario": {k: {**v, "outputs": dict(v["outputs"])} for k, v in sorted(scen.items())},
        "rows": rows,
    }


# --- driver --------------------------------------------------------------------------------------------------------
def run(settings: Settings, out_dir: Path, seed: int | None = None, log=print, profile: str | None = None,
        dataset: Path | None = None, stress: bool = True) -> dict:
    cfg = dict(load_config("evaluation"))
    seed = cfg["seed"] if seed is None else seed
    cfg["profile"] = profile or cfg["profile"]
    home = settings.home / "benchmark"
    shutil.rmtree(home, ignore_errors=True)
    bench = Settings(home=home, ollama_model=settings.ollama_model, ollama_url=settings.ollama_url)
    timings = {}

    t = time.perf_counter()
    world = generator.generate(cfg["profile"], seed)
    generator.write(world, home)
    with db.session(bench.db_path) as conn:
        imported = [r.as_dict() for r in import_dir(conn, bench.data_dir)]
        pipeline.rebuild(conn, None, "Not trained yet")
        events = db.all_events(conn)
    timings["generate_and_import_s"] = round(time.perf_counter() - t, 2)
    log(f"Imported {len(events)} events")

    t = time.perf_counter()
    periods = json.loads((bench.data_dir / "periods.json").read_text(encoding="utf-8"))
    model = ml.train(list(detect(events).features.values()), periods, pipeline.excluded_payments(events), seed=seed)
    model.save(bench.model_dir)
    timings["train_s"] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    with db.session(bench.db_path) as conn:
        with_ml = pipeline.rebuild(conn, model)
        counts = pipeline.stage_counts(conn)
        record_of = dict(conn.execute("SELECT event_id, source || ':' || source_record_id FROM events").fetchall())
    timings["rebuild_with_model_s"] = round(time.perf_counter() - t, 2)
    rules_only = pipeline.analyse(events, None)
    log(f"Ranked {len(with_ml.incidents)} incidents")

    truth = json.loads((home / "evaluation_only" / "truth.json").read_text(encoding="utf-8"))
    activity, malicious = truth["activity_of_record"], set(truth["malicious_activities"])
    test = (_utc(periods["test"][0]), _utc(periods["test"][1]))
    test_days = round(timeutil.minutes_between(*test) / 1440)
    capacity = cfg["review_capacity_per_day"] * test_days

    group = grouping(with_ml, record_of, activity)
    rank = ranking(with_ml, rules_only, record_of, activity, malicious, test, capacity)

    def label(incident: pipeline.Incident) -> int:
        return int(any(activity.get(record_of.get(e.event_id, "")) in malicious for e in incident.context.events))

    rank["learned"] = learned_rankers(bench.db_path, with_ml, label, test, capacity, dataset)
    test_cases = [c for c in truth["cases"] if c["split"] == "test"]
    log(f"Investigating {len(test_cases)} held-out cases")
    deterministic = investigate(bench, test_cases, "deterministic", cfg["labels"])
    tree, tree_problem = planner.load()
    learned_tree = investigate(bench, test_cases, "local_agent", cfg["labels"], model=tree) if tree else None
    tree_status = tree_problem or f"{tree.name}, trained on seeds {tree.body['dataset']['seeds'][0]}-{tree.body['dataset']['seeds'][-1]}"
    if settings.ollama_model:
        agent = investigate(bench, test_cases, "local_agent", cfg["labels"])
        agent_status = f"Run with {settings.ollama_model} at {settings.ollama_url}"
    else:
        agent, agent_status = None, "Unavailable: no local model is configured on this machine (BANKGUARD_OLLAMA_MODEL unset)."
    authored = [asdict(r) for r in hand.run_all()]
    t = time.perf_counter()
    stressed = stress_test(home, cfg, dataset, cfg["labels"], log) if stress else None
    timings["stress_test_s"] = round(time.perf_counter() - t, 2)

    result = {
        "generated_at": timeutil.now_utc(), "app_version": __version__, "profile": cfg["profile"], "seed": seed,
        "evaluation_config": cfg["version"], "caveat": CAVEAT, "machine": _machine(),
        "versions": {"generator": generator.GENERATOR_VERSION, "model": model.meta["model_version"],
                     "features": model.meta["feature_version"], "rules": load_config("rules")["version"],
                     "scoring": load_config("scoring")["version"], "contracts": load_config("contracts")["version"]},
        "model": {k: model.meta[k] for k in ("threshold", "threshold_source", "reference_rows", "validation_rows",
                                             "reference_rows_excluded", "n_estimators", "seed")},
        "periods": periods, "split_sizes": dict(Counter(c["split"] for c in truth["cases"])),
        "imports": imported, "stage_counts": counts, "timings": timings,
        "grouping": group, "ranking": rank,
        "investigation": {"deterministic": deterministic, "local_agent": agent, "local_agent_status": agent_status,
                          "learned_tree": learned_tree, "learned_tree_status": tree_status},
        "hand_authored": authored, "stress_test": stressed,
    }
    result["sections"] = sections(result)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "benchmark.md").write_text(markdown(result), encoding="utf-8")
    return result


def sections(r: dict) -> list[dict]:
    """The tables shown in the web view and in benchmark.md. Values are copied, never recomputed."""
    g, rk, d, a = r["grouping"], r["ranking"], r["investigation"]["deterministic"], r["investigation"]["local_agent"]
    authored = r["hand_authored"]
    agent_val = (lambda k: a[k]) if a else (lambda k: None)  # noqa: E731
    cap = rk["rules"]["capacity"]
    true_agent = a["modes"].get("local_agent", 0) if a else None
    lr = rk.get("learned", {})
    t = r["investigation"].get("learned_tree")

    def lv(name: str, key: str) -> object:
        return (lr.get(name) or {}).get(key)

    def tv(key: str) -> object:
        return t[key] if t else None

    out = [
        {"title": "Grouping", "columns": ["Value"],
         "note": "Two alerts belong together when their trigger records come from one simulated activity. Pairs are "
                 "counted over all alerts in the profile.",
         "rows": [
             {"metric": "Pairwise precision", "values": [g["pairwise_precision"]], "note": f"{g['pairs_correct']} of {g['pairs_predicted']} predicted pairs"},
             {"metric": "Pairwise recall", "values": [g["pairwise_recall"]], "note": f"{g['pairs_correct']} of {g['pairs_actual']} true pairs"},
             {"metric": "Incidents mixing activities (false merges)", "values": [g["incidents_mixing_activities"]], "note": f"of {g['incidents']} incidents"},
             {"metric": "Incidents mixing customers", "values": [g["incidents_mixing_customers"]], "note": "a false merge across people"},
             {"metric": "Compression (alerts per incident)", "values": [g["compression_alerts_per_incident"]], "note": f"{g['alerts']} alerts, {g['unique_alerts']} unique, {g['incidents']} incidents"},
         ]},
        {"title": "Ranking: rules, rules plus Isolation Forest, and learned models",
         "columns": ["Rules", "Rules + ML", "Learned scorecard", "GBDT reference"],
         "note": f"Incidents that start in the test period. Positive: the incident holds a record from a malicious "
                 f"activity. Review capacity {cap} incidents ({load_config('evaluation')['review_capacity_per_day']} per test day). "
                 f"Learned scorecard: {lr.get('scorecard_status', 'not run')}. GBDT reference (never shipped): "
                 f"{lr.get('gbdt_status', 'not run')}. The learned models were trained on other seeds with labels; the "
                 "points score was not, so the gap mostly shows how learnable this simulator is.",
         "rows": [
             {"metric": "PR-AUC, all incidents", "values": [rk["rules"]["pr_auc"], rk["rules_ml"]["pr_auc"], lv("scorecard", "pr_auc"), lv("gbdt", "pr_auc")], "note": f"{rk['rules']['positives']} positives of {rk['rules']['incidents']}"},
             {"metric": "Recall at capacity", "values": [rk["rules"]["recall_at_capacity"], rk["rules_ml"]["recall_at_capacity"], lv("scorecard", "recall_at_capacity"), lv("gbdt", "recall_at_capacity")], "note": f"top {cap}"},
             {"metric": "Precision at capacity", "values": [rk["rules"]["precision_at_capacity"], rk["rules_ml"]["precision_at_capacity"], lv("scorecard", "precision_at_capacity"), lv("gbdt", "precision_at_capacity")], "note": f"top {cap}"},
             {"metric": "PR-AUC, undisputed incidents only", "values": [rk["rules_undisputed"]["pr_auc"], rk["rules_ml_undisputed"]["pr_auc"], lv("scorecard_undisputed", "pr_auc"), lv("gbdt_undisputed", "pr_auc")], "note": f"{rk['rules_undisputed']['positives']} positives of {rk['rules_undisputed']['incidents']}: silent takeovers among look-alikes"},
             {"metric": "Recall at capacity, undisputed only", "values": [rk["rules_undisputed"]["recall_at_capacity"], rk["rules_ml_undisputed"]["recall_at_capacity"], lv("scorecard_undisputed", "recall_at_capacity"), lv("gbdt_undisputed", "recall_at_capacity")], "note": f"top {cap}"},
         ]},
        {"title": "Investigation of held-out disputed cases", "columns": ["Deterministic", "Learned tree", "Local agent"],
         "note": f"Same inputs, contracts and budgets. Learned tree: {r['investigation'].get('learned_tree_status', 'not run')}; "
                 f"it only picks checks, and its conclusion is read off the contract. Local agent: "
                 f"{r['investigation']['local_agent_status']} Fallback runs are counted apart from true agent runs.",
         "rows": [
             {"metric": "Cases", "values": [d["cases"], tv("cases"), agent_val("cases")], "note": f"{d['no_incident_found']} with no disputed incident found; {d['runs_failed']} runs failed validation"},
             {"metric": "Macro F1 (4 outcomes)", "values": [d["macro_f1"], tv("macro_f1"), agent_val("macro_f1")], "note": "unauthorized, device change, processing error, inconclusive"},
             {"metric": "Accuracy", "values": [d["accuracy"], tv("accuracy"), agent_val("accuracy")], "note": "share of cases"},
             {"metric": "Unsupported claims", "values": [d["unsupported_claims"], tv("unsupported_claims"), agent_val("unsupported_claims")], "note": f"of {d['findings']} findings"},
             {"metric": "Citation validity", "values": [d["citation_validity"], tv("citation_validity"), agent_val("citation_validity")], "note": "findings whose every citation was returned by the run's own queries"},
             {"metric": "Supporting-record recall", "values": [d["support_recall"], tv("support_recall"), agent_val("support_recall")], "note": "records the simulator marks as supporting that the findings cite"},
             {"metric": "Abstentions (inconclusive)", "values": [d["abstentions"], tv("abstentions"), agent_val("abstentions")], "note": f"{d['abstentions_where_decisive_expected']} where a decisive outcome was expected"},
             {"metric": "Tool calls, mean / max", "values": [f"{d['tool_calls_mean']} / {d['tool_calls_max']}", f"{t['tool_calls_mean']} / {t['tool_calls_max']}" if t else None, f"{a['tool_calls_mean']} / {a['tool_calls_max']}" if a else None], "note": "limit 10"},
             {"metric": "True agent runs", "values": ["not applicable", t["modes"].get("local_agent", 0) if t else None, true_agent], "note": "runs where the local model chose every check"},
             {"metric": "Fallback rate", "values": ["not applicable", tv("fallback_rate"), agent_val("fallback_rate")], "note": "runs that fell back to deterministic checks"},
             {"metric": "Latency p50 (ms)", "values": [d["latency_ms_p50"], tv("latency_ms_p50"), agent_val("latency_ms_p50")], "note": "wall clock per run, including storing it"},
             {"metric": "Latency p95 (ms)", "values": [d["latency_ms_p95"], tv("latency_ms_p95"), agent_val("latency_ms_p95")], "note": "limit 30 000"},
         ]},
        {"title": "Deterministic outcomes by scenario", "columns": ["Cases", "Correct"],
         "note": "Scenario names come from the simulator's truth file and are never shown to the application.",
         "rows": [{"metric": k, "values": [v["cases"], v["correct"]],
                   "note": f"expected {v['expected']}; got " + ", ".join(f"{o} {n}" for o, n in sorted(v["outputs"].items()))}
                  for k, v in d["by_scenario"].items()]},
        {"title": "Hand-authored cases", "columns": ["Expected", "Got"],
         "note": f"{sum(c['correct'] for c in authored)} of {len(authored)} correct. Families share one changed fact. "
                 "Known limitations stay in the denominator.",
         "rows": [{"metric": c["case_id"], "values": [c["expected"], c["actual"]],
                   "note": ("correct" if c["correct"] else "MISS") + (f"; known limitation: {c['known_limitation']}" if c["known_limitation"] else "")
                   + f"; cites {c['support_cited']} of {c['support_expected']} expected records"} for c in authored]},
    ]
    st = r.get("stress_test")
    if st:
        sr, sd, stt = st["ranking"], st["deterministic"], st["learned_tree"]

        def sv(name: str, key: str) -> object:
            return (sr.get(name) or {}).get(key)

        out += [
            {"title": "Stress test: ranking when attackers look like the customer",
             "columns": ["Points score", "Learned scorecard", "GBDT reference"],
             "note": f"Profile `{st['profile']}`, seed {st['seed']}: an unseen world where attackers mostly use the customer's own "
                     "address, rarely fail logins, act in daytime and send usual amounts. No model was trained on it.",
             "rows": [
                 {"metric": "PR-AUC, all incidents", "values": [sv("points", "pr_auc"), sv("scorecard", "pr_auc"), sv("gbdt", "pr_auc")], "note": f"{(sr.get('points') or {}).get('positives')} positives of {(sr.get('points') or {}).get('incidents')}"},
                 {"metric": "Recall at capacity", "values": [sv("points", "recall_at_capacity"), sv("scorecard", "recall_at_capacity"), sv("gbdt", "recall_at_capacity")], "note": f"top {(sr.get('points') or {}).get('capacity')}"},
                 {"metric": "PR-AUC, undisputed incidents only", "values": [sv("points_undisputed", "pr_auc"), sv("scorecard_undisputed", "pr_auc"), sv("gbdt_undisputed", "pr_auc")], "note": "silent takeovers among look-alikes"},
             ]},
            {"title": "Stress test: investigation when attackers look like the customer", "columns": ["Deterministic", "Learned tree"],
             "note": "Same contracts and budgets on the stress world's held-out disputed cases.",
             "rows": [{"metric": label, "values": [sd[key], stt[key] if stt else None], "note": note} for label, key, note in (
                 ("Macro F1 (4 outcomes)", "macro_f1", ""), ("Accuracy", "accuracy", ""), ("Abstentions", "abstentions", ""),
                 ("Supporting-record recall", "support_recall", ""), ("Tool calls, mean", "tool_calls_mean", "limit 10"),
                 ("Unsupported claims", "unsupported_claims", "must stay 0"))]},
        ]
    return out


def markdown(r: dict) -> str:
    def cell(v: object) -> str:
        if v is None:
            return "unavailable"
        return f"{v:.3f}" if isinstance(v, float) else str(v)

    lines = ["# Benchmark results", "", "Generated by `bankguard benchmark`. Do not edit by hand.", "",
             f"- Generated: {r['generated_at']}", f"- Profile `{r['profile']}`, seed {r['seed']}, config `{r['evaluation_config']}`",
             "- Versions: " + ", ".join(f"{k} `{v}`" for k, v in r["versions"].items()),
             "- Machine: " + "; ".join(f"{k} {v}" for k, v in r["machine"].items()),
             "- Case splits: " + ", ".join(f"{k} {v}" for k, v in r["split_sizes"].items()),
             "- Timings (s): " + ", ".join(f"{k} {v}" for k, v in r["timings"].items()), "", f"> {r['caveat']}", ""]
    for s in r["sections"]:
        lines += [f"## {s['title']}", "", s.get("note", ""), "",
                  "| Measure | " + " | ".join(s["columns"]) + " | Note |", "|---|" + "---:|" * len(s["columns"]) + "---|"]
        lines += [f"| {row['metric']} | " + " | ".join(cell(v) for v in row["values"]) + f" | {row.get('note', '')} |"
                  for row in s["rows"]]
        lines.append("")
    return "\n".join(lines)


# --- README block --------------------------------------------------------------------------------------------------
README_START, README_END = "<!-- results:start -->", "<!-- results:end -->"


def agent_row(a: dict | None, f) -> tuple[str, str, str]:
    if a is None:
        return "Local-model agent", "unavailable", "no local model configured for this run; never reported as zero"
    return ("Local-model agent macro F1", f(a["macro_f1"]),
            f"{a['modes'].get('local_agent', 0)} of {a['cases']} runs chose every check, fallback rate "
            f"{f(a['fallback_rate'])}, p50 {a['latency_ms_p50'] / 1000:.1f} s per run on CPU; contracts decide")


def readme_block(r: dict) -> str:
    """Headline figures for the README, copied from the results file. Regenerated, never typed."""
    def f(v: object) -> str:
        return "unavailable" if v is None else f"{v:.3f}" if isinstance(v, float) else str(v)

    g, rk, d = r["grouping"], r["ranking"], r["investigation"]["deterministic"]
    authored = r["hand_authored"]
    rows = [
        ("Investigation macro F1, 4 outcomes", f(d["macro_f1"]), f"{d['cases']} held-out disputed cases, deterministic mode"),
        ("Unsupported claims", f(d["unsupported_claims"]), f"of {d['findings']} findings; every citation rechecked"),
        ("Citation validity", f(d["citation_validity"]), "findings whose citations came from the run's own queries"),
        ("Abstentions", f(d["abstentions"]), f"{d['abstentions_where_decisive_expected']} where a decisive outcome was expected (see failure analysis)"),
        ("Ranking PR-AUC, rules → rules + Isolation Forest", f"{f(rk['rules']['pr_auc'])} → {f(rk['rules_ml']['pr_auc'])}", f"{rk['rules']['incidents']} test-period incidents, {rk['rules']['positives']} positive"),
        ("Recall at review capacity, rules → rules + ML", f"{f(rk['rules']['recall_at_capacity'])} → {f(rk['rules_ml']['recall_at_capacity'])}", f"top {rk['rules']['capacity']} incidents"),
        ("Ranking PR-AUC, learned scorecard", f((rk.get("learned", {}).get("scorecard") or {}).get("pr_auc")),
         "logistic model trained with labels on 8 other seeds; mostly shows how learnable the simulator is"),
        ("Stress test PR-AUC, points → scorecard", "unavailable" if not r.get("stress_test") else
         f"{f(r['stress_test']['ranking']['points']['pr_auc'])} → {f((r['stress_test']['ranking'].get('scorecard') or {}).get('pr_auc'))}",
         "unseen world where attackers look like the customer"),
        ("Check-picker macro F1, fixed order → learned tree", "unavailable" if not r["investigation"].get("learned_tree") else
         f"{f(d['macro_f1'])} → {f(r['investigation']['learned_tree']['macro_f1'])}",
         "the tree only picks which checks to open; contracts decide"),
        ("Stress test macro F1, fixed order → learned tree", "unavailable" if not (r.get("stress_test") or {}).get("learned_tree") else
         f"{f(r['stress_test']['deterministic']['macro_f1'])} → {f(r['stress_test']['learned_tree']['macro_f1'])}",
         "same unseen world; shows whether its choices carry over"),
        ("Grouping pairwise precision / recall", f"{f(g['pairwise_precision'])} / {f(g['pairwise_recall'])}", f"{g['incidents_mixing_customers']} incidents mix customers"),
        ("Latency p50 / p95", "unavailable" if d["latency_ms_p50"] is None else
         f"{d['latency_ms_p50']:.0f} ms / {d['latency_ms_p95']:.0f} ms", "per investigation on CPU, limit 30 s"),
        ("Hand-authored cases", f"{sum(c['correct'] for c in authored)} / {len(authored)}", "misses are documented limitations"),
        agent_row(r["investigation"]["local_agent"], f),
    ]
    lines = [README_START, "", f"**Measured on a {r['machine']['cpus']}-CPU server with no GPU** (the whole benchmark, "
             "including every local-model run).", "", "| Measure | Result | Basis |", "|---|---|---|"]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    lines += ["", f"<sub>Generated by `bankguard benchmark` on {r['generated_at'][:10]}: profile `{r['profile']}`, "
              f"seed {r['seed']}, {r['machine']['cpus']} CPUs, no GPU. Full tables: "
              "[benchmarks/results/benchmark.md](benchmarks/results/benchmark.md).</sub>"]
    lines += gpu_block(COLAB_RESULTS)
    lines += ["", README_END]
    return "\n".join(lines)


COLAB_RESULTS = Path(__file__).parents[3] / "benchmarks" / "results" / "colab"


def gpu_block(folder: Path) -> list[str]:
    """The fine-tuned model's own scores from its Colab run, copied from the committed choice_eval file."""
    runs = sorted(folder.glob("*.json")) if folder.is_dir() else []
    if not runs:
        return []
    e = json.loads(runs[-1].read_text(encoding="utf-8"))
    f = lambda v: "not applicable" if v is None else f"{v:.3f}"  # noqa: E731
    minutes = round(e["trainer_log"][-1]["train_runtime"] / 60) if e.get("trainer_log") else None
    rows = [("First check", e["Plan"]), ("Second check, or stop", e["Assess"]),
            ("Conclusion, held-out worlds", e["Conclude"]),
            (f"Conclusion, {e['unseen_sets']} finding sets never seen in training", e["Conclude_unseen_sets"])]
    out = ["", f"**Fine-tuned model, scored on a Colab GPU (T4)** (`{e['run']}`).", "",
           "| Decision | Fine-tuned model | Fixed order | Examples |", "|---|---|---|---|"]
    out += [f"| {name} | {f(x['matches_oracle'])} | {f(x['fixed_order_matches_oracle'])} | {x['n']} |" for name, x in rows]
    out += ["", f"<sub>How: LoRA fine-tune of `{e['base_model']}` on the training worlds"
            + (f" ({minutes} min of training on the T4)" if minutes else "") + f", then greedy decoding on decisions from "
            f"held-out worlds {', '.join(map(str, e['held_out_seeds']))} and on held-out finding sets. A match is the "
            "oracle's exact choice; for conclusions, the contract's outcome and cited findings. These score single "
            "decisions on a GPU; the CPU table above scores whole investigations. Source: "
            f"[benchmarks/results/colab/{runs[-1].name}](benchmarks/results/colab/{runs[-1].name}).</sub>"]
    return out


DATA_START, DATA_END = "<!-- data:start -->", "<!-- data:end -->"
SOURCES = {"auth": "Logins and failed logins", "device": "Device enrolments", "payment": "Payment lifecycle entries",
           "dispute": "Customer disputes"}


def data_block(r: dict) -> str:
    """What the benchmark world and the training worlds contain, copied from the results and model files."""
    n = "{:,}".format  # noqa: E731
    c, p = r["stage_counts"], r["periods"]
    day = lambda iso: iso[:10]  # noqa: E731
    lines = [DATA_START, "", "| Source | Lines | Accepted | Duplicates skipped | Quarantined |", "|---|---|---|---|---|"]
    lines += [f"| {SOURCES.get(i['source'], i['source'])} (`{i['source']}`) | {n(i['lines'])} | {n(i['accepted'])} | "
              f"{n(i['duplicates'])} | {n(i['quarantined'])} |" for i in r["imports"]]
    lines += ["", f"Pipeline: {n(c['lines'])} source lines → {n(c['events'])} events → {n(c['alerts'])} alerts "
              f"({n(c['unique_alerts'])} after collapsing repeats) → {n(c['incidents'])} incidents, "
              f"{n(c['disputed'])} with a disputed payment.", "",
              "| Period | Dates | Used for |", "|---|---|---|",
              f"| Reference | {day(p['reference'][0])} to {day(p['reference'][1])} | anomaly model training; no attacks |",
              f"| Validation | {day(p['validation'][0])} to {day(p['validation'][1])} | frozen threshold, "
              f"{r['split_sizes']['validation']} disputed cases |",
              f"| Test | {day(p['test'][0])} to {day(p['test'][1])} | {r['split_sizes']['test']} held-out disputed cases |"]
    models = Path(__file__).parents[1] / "config" / "models"
    try:
        card = json.loads((models / "ranker.json").read_text(encoding="utf-8"))["dataset"]
        tree = json.loads((models / "planner-tree.json").read_text(encoding="utf-8"))["dataset"]
        lines += ["", f"Training data for the learned models: {len(card['seeds'])} separate worlds (seeds "
                  f"{card['seeds'][0]}-{card['seeds'][-1]}), {n(card['rows'])} incidents ({n(card['positives'])} "
                  f"positive) for the scorecard and {n(tree['examples'])} oracle check choices for the tree "
                  f"({tree['version']}). The benchmark seed {r['seed']} is never trained on."]
    except (OSError, KeyError, ValueError):
        lines += ["", "Training data for the learned models: unavailable (no trained model files)."]
    lines += ["", f"<sub>Generated by `bankguard benchmark` from the `{r['profile']}` profile, seed {r['seed']}.</sub>",
              "", DATA_END]
    return "\n".join(lines)


def _replace(text: str, start_mark: str, end_mark: str, block: str) -> str | None:
    start, end = text.find(start_mark), text.find(end_mark)
    if start < 0 or end < start:
        return None
    return text[:start] + block + text[end + len(end_mark):]


def sync_readme(readme: Path, result: dict) -> bool:
    """Replace the results block, and the data block if present. Returns False when the file or results markers
    are absent."""
    if not readme.exists():
        return False
    text = _replace(readme.read_text(encoding="utf-8"), README_START, README_END, readme_block(result))
    if text is None:
        return False
    text = _replace(text, DATA_START, DATA_END, data_block(result)) or text
    readme.write_text(text, encoding="utf-8")
    return True
