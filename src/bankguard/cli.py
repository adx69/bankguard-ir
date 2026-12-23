"""Command line. Uses the same services as the web app."""

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import __version__, pipeline
from .core import db, money, timeutil
from .core.settings import Settings
from .detect.rules import detect
from .ingest.service import import_dir
from .investigate.runs import start_run
from .ml import model as ml
from .simulation import generator


def _model(settings: Settings) -> tuple[ml.AnomalyModel | None, str]:
    try:
        return ml.load(settings.model_dir), "available"
    except ml.ModelUnavailable as exc:
        return None, str(exc)


def _rebuild(settings: Settings) -> dict[str, int]:
    model, status = _model(settings)
    with db.session(settings.db_path) as conn:
        pipeline.rebuild(conn, model, status)
        return pipeline.stage_counts(conn)


def cmd_seed(args: argparse.Namespace, settings: Settings) -> None:
    if settings.db_path.exists():
        if not args.reset:
            raise SystemExit(f"{settings.db_path} already exists. Add --reset to delete this local data and start again.")
        for suffix in ("", "-wal", "-shm"):
            Path(f"{settings.db_path}{suffix}").unlink(missing_ok=True)
        shutil.rmtree(settings.model_dir, ignore_errors=True)
    generator.write(generator.generate(args.profile, args.seed), settings.home)
    with db.session(settings.db_path) as conn:
        for r in import_dir(conn, settings.data_dir):
            print(f"{r.source:8} {r.lines:6} lines  {r.accepted:6} accepted  {r.duplicates:4} duplicates  {r.quarantined:4} quarantined")
    print(json.dumps(_rebuild(settings)))


def cmd_train(args: argparse.Namespace, settings: Settings) -> None:
    periods = json.loads((settings.data_dir / "periods.json").read_text(encoding="utf-8"))
    with db.session(settings.db_path) as conn:
        events = db.all_events(conn)
    rows = list(detect(events).features.values())
    model = ml.train(rows, periods, pipeline.excluded_payments(events), seed=args.seed)
    model.save(settings.model_dir)
    m = model.meta
    print(f"Trained on {m['reference_rows']} reference payments; excluded {m['reference_rows_excluded']}")
    print(f"Threshold {m['threshold']:.4f} from {m['validation_rows']} validation payments, no labels used")
    print(json.dumps(_rebuild(settings)))


def cmd_incidents(args: argparse.Namespace, settings: Settings) -> None:
    where = "WHERE disputed=1" if args.disputed else ""
    with db.session(settings.db_path) as conn:
        rows = conn.execute(f"SELECT * FROM incidents {where} ORDER BY score DESC, incident_id LIMIT ?",  # noqa: S608
                            (args.limit,)).fetchall()
    for r in rows:
        print(f"{r['score']:5.1f}  {r['incident_id']}  {money.show(r['amount_paise']):>14}  {timeutil.show(r['first_at'])}  {r['title']}")


def cmd_investigate(args: argparse.Namespace, settings: Settings) -> None:
    tree = None
    if args.learned:
        from .investigate import policy

        tree, problem = policy.load()
        if tree is None:
            raise LookupError(problem)
    run = start_run(settings, args.incident, mode="local_agent" if args.agent or tree else "deterministic", model=tree,
                    overlay=args.replay_confirmation)
    if args.json:
        print(run.model_dump_json(indent=2))
        return
    print(f"{run.run_id}  {run.headline}\nMode: {run.mode_actual}. {run.mode_reason}\n\nFindings")
    for f in run.findings:
        print(f"  [{f.finding_id}] {f.statement}\n      cites {', '.join(f.event_ids[:3])}"
              + (f" and {len(f.event_ids) - 3} more" if len(f.event_ids) > 3 else ""))
    print("\nExplanations")
    for h in run.hypotheses:
        print(f"  {h.title}: {h.status}")
    for title, lines in (("Contradictions", [c.note for c in run.conflicts]),
                         ("Unknowns", [f"{u.need}. {u.explanation}." for u in run.unknowns])):
        if lines:
            print(f"\n{title}\n  " + "\n  ".join(lines))
    print("\nTrace")
    for s in run.trace:
        print(f"  {s.at_ms:7.1f} ms  {s.state:9} {s.summary}")
    print(f"\n{json.dumps(run.counters)}")


def cmd_demo(args: argparse.Namespace, settings: Settings) -> None:
    import ipaddress

    import uvicorn

    from .web.app import create_app

    if args.seed_if_empty and not settings.db_path.exists():
        cmd_seed(argparse.Namespace(profile="demo", seed=7, reset=False), settings)
        cmd_train(argparse.Namespace(seed=7), settings)
    host = args.host or settings.host
    loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    if not loopback:
        print(f"Warning: listening on {host}, not loopback. Keep it on a private network; there is no login.",
              file=sys.stderr)
    print(f"BankGuard-IR on http://{'127.0.0.1' if loopback else host}:{args.port or settings.port}/")
    uvicorn.run(create_app(settings), host=host, port=args.port or settings.port, log_level="warning",
                server_header=False, proxy_headers=False)


def cmd_export(args: argparse.Namespace, settings: Settings) -> None:
    from .investigate.runs import list_runs
    from .playbooks import pack

    with db.session(settings.db_path) as conn:
        run_id = args.run
        if run_id.startswith("inc_"):
            runs = list_runs(conn, run_id)
            if not runs:
                raise LookupError(f"Incident {run_id} has no runs yet. Run `bankguard investigate {run_id}` first.")
            run_id = runs[-1].run_id
        try:
            folder = pack.export(conn, settings, run_id)
        except pack.ExportBlocked as exc:
            raise ValueError("\n  ".join(["Export refused because links do not resolve:", *exc.problems])) from exc
    problems = pack.verify(folder)
    print(f"{folder}\n{folder.with_suffix('.zip')}\nChecksums: {'match' if not problems else '; '.join(problems)}")


def cmd_benchmark(args: argparse.Namespace, settings: Settings) -> None:
    from .evaluation import benchmark

    out = args.out or settings.results_dir
    if args.readme_only:
        result = json.loads((out / "benchmark.json").read_text(encoding="utf-8"))
        print("README results block updated" if benchmark.sync_readme(Path("README.md"), result)
              else "No README.md with results markers here")
        return
    print(f"Benchmark data goes to {settings.home / 'benchmark'}; your demo data is not touched.")
    dataset = args.dataset or next(iter(sorted((settings.home / "datasets").glob("*/manifest.json"),
                                                key=lambda p: p.stat().st_mtime, reverse=True)), None)
    dataset = dataset.parent if dataset and dataset.name == "manifest.json" else dataset
    result = benchmark.run(settings, out, seed=args.seed, dataset=dataset, stress=not args.no_stress)
    if benchmark.sync_readme(Path("README.md"), result):
        print("README results block updated from the new results")
    for section in result["sections"][:3]:
        print(f"\n{section['title']}")
        for row in section["rows"]:
            shown = ["unavailable" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v)) for v in row["values"]]
            print(f"  {row['metric']:45} {'  '.join(f'{x:>12}' for x in shown)}")
    print(f"\nWrote {out / 'benchmark.json'} and {out / 'benchmark.md'}")


def cmd_dataset(args: argparse.Namespace, settings: Settings) -> None:
    from .evaluation import datasets

    seeds = datasets.parse_seeds(args.seeds)
    out = args.out or settings.home / "datasets" / f"{datasets.DATASET_VERSION}-{args.profile}-{seeds[0]}-{seeds[-1]}"
    print(f"Building {len(seeds)} worlds ({args.profile}) with {args.workers} worker(s) into {out}")
    manifest = datasets.build(out, seeds, args.profile, args.workers)
    c = manifest["counts"]
    print(f"{c['incidents']} incidents ({c['positive_incidents']} positive), {c['cases']} cases, "
          f"{c['planner_examples']} planner examples and {c['grid_examples']} contract-labelled conclusions "
          f"({c['grid_holdout_sets']} of {c['grid_sets']} finding sets held out). Fixed order correct on {c['deterministic_correct']}, "
          f"oracle on {c['oracle_hits']}.\nWrote {out / 'manifest.json'}")


def _latest_dataset(settings: Settings, given: Path | None) -> Path:
    if given:
        return given
    found = sorted((settings.home / "datasets").glob("*/manifest.json"), key=lambda p: p.stat().st_mtime)
    if not found:
        raise LookupError("No dataset found. Build one with `bankguard dataset`")
    return found[-1].parent


def cmd_train_ranker(args: argparse.Namespace, settings: Settings) -> None:
    from .evaluation import training
    from .ranking import learned

    folder = _latest_dataset(settings, args.dataset)
    body, cv = training.train_ranker(folder)
    training.write_json(args.out or learned.MODEL_PATH, body)
    print(f"Trained on {folder.name}: {body['dataset']['rows']} incidents, C={cv['chosen_c']}")
    for key in ("points_score", "logistic", "gbdt_reference"):
        print(f"  PR-AUC {key:15} {cv[key]['mean']:.4f} ± {cv[key]['sd']:.4f}")
    print(f"Wrote {args.out or learned.MODEL_PATH}")


def cmd_train_planner(args: argparse.Namespace, settings: Settings) -> None:
    from .evaluation import training
    from .investigate import policy

    folder = _latest_dataset(settings, args.dataset)
    body, cv = training.train_planner(folder)
    training.write_json(args.out or policy.MODEL_PATH, body)
    print(f"Trained on {folder.name}: {cv['examples']} choices, {cv['leaves']} leaves, depth {cv['depth']}")
    print(f"  matches the oracle: tree {cv['tree']['mean']:.3f} ± {cv['tree']['sd']:.3f}, "
          f"fixed order {cv['fixed_order']['mean']:.3f} ± {cv['fixed_order']['sd']:.3f}")
    print(f"Wrote {args.out or policy.MODEL_PATH}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="bankguard", description="Local incident investigation on synthetic data")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--home", type=Path, help="data folder (default: var, or BANKGUARD_HOME)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("seed", help="generate synthetic data and import it")
    p.add_argument("--profile", choices=sorted(generator.PROFILES), default="demo")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--reset", action="store_true", help="delete existing local data first")
    p.set_defaults(func=cmd_seed)
    p = sub.add_parser("train", help="fit the anomaly model and rescore incidents")
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(func=cmd_train)
    p = sub.add_parser("incidents", help="list incidents by priority")
    p.add_argument("--limit", type=int, default=15)
    p.add_argument("--disputed", action="store_true")
    p.set_defaults(func=cmd_incidents)
    p = sub.add_parser("investigate", help="run a bounded investigation on a disputed incident")
    p.add_argument("incident")
    p.add_argument("--agent", action="store_true", help="let a configured local model choose the checks")
    p.add_argument("--learned", action="store_true", help="let the learned check-picker (decision tree) choose")
    p.add_argument("--replay-confirmation", choices=["approved", "denied", "removed"],
                   help="replay with the customer confirmation changed for this run only")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_investigate)
    p = sub.add_parser("demo", help="serve the web interface on loopback")
    p.add_argument("--host", help="default 127.0.0.1, or BANKGUARD_HOST")
    p.add_argument("--port", type=int, help="default 8000, or BANKGUARD_PORT")
    p.add_argument("--seed-if-empty", action="store_true", help="create demo data and train first if none exists")
    p.set_defaults(func=cmd_demo)
    p = sub.add_parser("export", help="write an evidence pack for a run (or an incident's latest run)")
    p.add_argument("run", help="run_… or inc_…")
    p.set_defaults(func=cmd_export)
    p = sub.add_parser("benchmark", help="seeded benchmark with 200 held-out cases; writes benchmarks/results")
    p.add_argument("--seed", type=int, help="default from config/evaluation.toml")
    p.add_argument("--out", type=Path, help="default benchmarks/results, or BANKGUARD_RESULTS")
    p.add_argument("--readme-only", action="store_true", help="refresh README's results block from the saved file")
    p.add_argument("--dataset", type=Path, help="training dataset for the GBDT reference (default: newest, if any)")
    p.add_argument("--no-stress", action="store_true", help="skip the stealthy-attacker stress test")
    p.set_defaults(func=cmd_benchmark)
    p = sub.add_parser("dataset", help="build training data from labelled worlds whose seeds differ from the benchmark")
    p.add_argument("--seeds", default="1001-1008", help="e.g. 1001-1008 or 1001,1005 (never the benchmark seed)")
    p.add_argument("--profile", choices=sorted(generator.PROFILES), default="benchmark")
    p.add_argument("--workers", type=int, default=2, help="worlds built at once; each needs about 750 MB")
    p.add_argument("--out", type=Path, help="default <home>/datasets/<version>-<profile>-<seeds>")
    p.set_defaults(func=cmd_dataset)
    for name, func, about in (("train-ranker", cmd_train_ranker, "fit the learned scorecard from a dataset"),
                              ("train-planner", cmd_train_planner, "fit the learned check-picker from a dataset")):
        p = sub.add_parser(name, help=about)
        p.add_argument("--dataset", type=Path, help="default: the newest folder under <home>/datasets")
        p.add_argument("--out", type=Path, help="default: the versioned file under src/bankguard/config/models")
        p.set_defaults(func=func)
    args = parser.parse_args(argv)
    settings = Settings(home=args.home) if args.home else Settings()
    try:
        args.func(args, settings)
    except (LookupError, ValueError, FileExistsError, ml.ModelUnavailable) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
