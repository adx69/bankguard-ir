# BankGuard-IR

Local-first defensive incident investigation app for a fictional bank. Synthetic data only.
Start with [PLAN.md](PLAN.md) (progress and checkpoint), then [docs/architecture.md](docs/architecture.md).
The spec is [docs/spec/BankGuard-IR-Claude-Prompt.md](docs/spec/BankGuard-IR-Claude-Prompt.md).

## Commands

```bash
uv sync                                  # install pinned dependencies
uv run pytest -q                         # tests, run in parallel
uv run ruff check src tests              # lint
uv run bankguard seed --reset            # demo data (deletes local var/ data)
uv run bankguard train                   # fit the model and rescore
uv run bankguard dataset                 # training worlds 1001-1008 into var/datasets (about 13 min)
uv run bankguard train-ranker            # learned scorecard  -> config/models/ranker.json
uv run bankguard train-planner           # learned check-picker -> config/models/planner-tree.json
uv run bankguard incidents --disputed    # ranked queue
uv run bankguard investigate <id>        # add --replay-confirmation or --agent
uv run bankguard demo                    # web UI on 127.0.0.1:8000
uv run bankguard export <run_|inc_>      # evidence pack in var/exports
uv run bankguard benchmark               # rewrites benchmarks/results and README's results block (about 4 min)
docker compose up -d --build             # single service, data in a volume
```

New machine: see [docs/handoff.md](docs/handoff.md). Testing notes: [docs/testing.md](docs/testing.md).

## Rules that must not be broken

- **Truth isolation.** Nothing outside `bankguard.simulation`, `bankguard.evaluation` and `bankguard.cli` may import those two packages or read `evaluation_only/`. A test enforces this.
- **Prior-only features.** A feature row for event *e* uses only records that occurred before *e* and were ingested no later than *e*.
- **IP alone never joins incidents.** Every joined edge needs a non-IP reason.
- **Missing is not evidence.** An absent record is an unknown, never support for fraud.
- **Budgets live in code.** 3 model calls, 2 bundles, 10 tool calls, 30 s, one `Budget` per run, never reset.
- **The model only picks IDs.** It cannot score, write SQL, name tools freely, or override a contract.
- **Learned models only advise.** The scorecard never changes a score or outcome; the check-picker only picks checks. After a rules, scoring or contracts version bump, rebuild the dataset and retrain both, or they switch themselves off.
- **Offline at runtime.** No external hosts, fonts, CDNs or model downloads. Bind to loopback.
- **No invented numbers.** Metrics come from `benchmarks/results/*.json`. Unavailable is shown as unavailable, not zero. The README results block is generated; never edit it by hand.
- Money is integer paise. Timestamps are stored in UTC with the source timezone kept.
- Thresholds and weights live in versioned files under `src/bankguard/config/`. Bump the version when changing one.

## Working agreements

- Commit at each tested point. **Do not add Claude as co-author or any attribution line.**
- The remote is the private repo `adx69/bankguard-ir`. Push only when an owner asks.
- Tick a PLAN.md box only after running its exit check. Update the checkpoint before ending a session.
- Docs live in `docs/`. Only README.md, CLAUDE.md and PLAN.md sit at the root. New decisions get an ADR.
- Fake model adapters are for failure tests only and must be labelled as fake wherever their output is shown.
