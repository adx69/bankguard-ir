# BankGuard-IR

Local-first defensive incident investigation app for a fictional bank. Synthetic data only.
Start with [PLAN.md](PLAN.md) (progress and checkpoint), then [docs/architecture.md](docs/architecture.md).
The spec is [docs/spec/BankGuard-IR-Claude-Prompt.md](docs/spec/BankGuard-IR-Claude-Prompt.md).

## Commands

```bash
uv sync                      # install pinned dependencies
uv run bankguard demo        # seed, train, run the pipeline, serve on 127.0.0.1:8000
uv run pytest -q             # tests
uv run ruff check .          # lint
uv run bankguard benchmark   # reproduce benchmarks/results/
```

## Rules that must not be broken

- **Truth isolation.** Nothing outside `bankguard.simulation`, `bankguard.evaluation` and `bankguard.cli` may import those two packages or read `evaluation_only/`. A test enforces this.
- **Prior-only features.** A feature row for event *e* uses only records that occurred before *e* and were ingested no later than *e*.
- **IP alone never joins incidents.** Every joined edge needs a non-IP reason.
- **Missing is not evidence.** An absent record is an unknown, never support for fraud.
- **Budgets live in code.** 3 model calls, 2 bundles, 10 tool calls, 30 s, one `Budget` per run, never reset.
- **The model only picks IDs.** It cannot score, write SQL, name tools freely, or override a contract.
- **Offline at runtime.** No external hosts, fonts, CDNs or model downloads. Bind to loopback.
- **No invented numbers.** Metrics come from `benchmarks/results/*.json`. Unavailable is shown as unavailable, not zero.
- Money is integer paise. Timestamps are stored in UTC with the source timezone kept.
- Thresholds and weights live in versioned files under `src/bankguard/config/`. Bump the version when changing one.

## Working agreements

- Commit at each tested point. **Do not add Claude as co-author or any attribution line.**
- Do not create the remote or push; the owners do that.
- Tick a PLAN.md box only after running its exit check. Update the checkpoint before ending a session.
- Docs live in `docs/`. Only README.md, CLAUDE.md and PLAN.md sit at the root. New decisions get an ADR.
- Fake model adapters are for failure tests only and must be labelled as fake wherever their output is shown.
