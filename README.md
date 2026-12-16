# BankGuard-IR

A local workbench for investigating suspected account takeover behind disputed payments. It groups noisy alerts into incidents, ranks them with visible arithmetic, tests three explanations under fixed limits, and cites the original records for every claim. When evidence is missing or contradictory, it says so and asks a person to decide.

All data is synthetic, from a fictional bank. There are no bank integrations, account changes, payment actions or automated containment. Every investigation tool is read-only.

> **Status:** milestones 0 to 5 are done. See [PLAN.md](PLAN.md) for what was verified and what was not. The optional local-model mode has been tested only with labelled fake models, because no model was available on the build machines.

## Quick start

Needs [uv](https://docs.astral.sh/uv/) and about 250 MB of disk for dependencies. uv fetches Python 3.13 if it is missing. No GPU, no network at runtime.

| Step | Command |
|---|---|
| Setup (one time, downloads pinned packages) | `uv sync` |
| Seed synthetic demo data | `uv run bankguard seed` (add `--reset` to start again) |
| Train the anomaly model and rescore | `uv run bankguard train` |
| Web interface on http://127.0.0.1:8000/ | `uv run bankguard demo` |
| Tests | `uv run pytest -q` |
| Benchmark (about 2 minutes, writes `benchmarks/results/`) | `uv run bankguard benchmark` |
| Evidence pack for a run or an incident's latest run | `uv run bankguard export <run_… or inc_…>` |

Also on the command line: `uv run bankguard incidents --disputed` and `uv run bankguard investigate <incident> [--replay-confirmation approved|denied|removed] [--agent]`. With Make: `make setup seed train demo test benchmark`.

**First URL to open:** http://127.0.0.1:8000/. On a remote server, tunnel it with `ssh -L 8000:127.0.0.1:8000 <server>`.

## 90-second demo

1. **Queue (15 s).** Open http://127.0.0.1:8000/. The stage counts run from source lines to incidents: duplicates skipped, rows quarantined, alerts collapsed. Tick *Disputed only* and apply. The top incident is a ₹49,999.00 payment at 02:13 IST.
2. **Workspace (20 s).** Open it. Under *Score breakdown*, each factor shows its points, its maximum and why; *Why not higher?* lists the gaps. Under *Entities and links*, a colleague who used the same office IP stays a separate incident, because an IP alone never joins incidents. Open the dispute record in the timeline: the complaint contains a script tag and a prompt injection, shown as inert text.
3. **Investigate (20 s).** Press *Run investigation*. Three explanations are tested against fixed contracts. The run used 2 evidence bundles, at most 10 queries and no model, and concludes *Evidence supports: possible unauthorized use. A person must make the decision.* Every finding cites event IDs; the trace and query log show what ran.
4. **Replay (15 s).** Set *Customer confirmation* to *Replay: changed to approved* and run again. The outcome turns inconclusive and the contradiction is named. Open *Compare the original run with a replay*: both runs are kept and only the changed record differs.
5. **Decide and export (20 s).** Record a decision such as *Request more evidence*, with a reason. Then *Export evidence pack*: a zip with timeline, findings, entities, audit, playbook (Markdown and JSON) and a manifest of checksums. Each playbook step names its policy section and the findings behind it.

The *Benchmark* page shows the committed results, and *Policy* shows the fictional response policy the playbook draws on.

## Architecture

One Python application. The CLI and the web interface call the same services over one SQLite file. Details in [docs/architecture.md](docs/architecture.md) and the [decision records](docs/adr/).

```mermaid
flowchart LR
  subgraph sim[Evaluation side only]
    G[Seeded generator] --> T[(evaluation_only/truth.json)]
    B[Benchmark]
  end
  G --> N[NDJSON files]
  N --> A[Typed adapters]
  F[Dispute form] --> A
  A -->|bad rows| Q[(Quarantine)]
  A --> E[(Raw records and events)]
  E --> R[Versioned rules] --> D[Repeat collapse] --> C[Weighted graph, IP never alone] --> I[Incidents]
  E --> X[Prior-only features] --> M[Isolation Forest] --> S[0-100 priority score]
  I --> S --> UI[Queue and workspace]
  I --> INV[Bounded investigation: 3 model calls, 2 bundles, 10 queries, 30 s]
  K[Evidence contracts] --> INV
  INV --> V[Citation and claim check] --> P[Policy playbook and evidence pack]
  P --> UI --> H[(Analyst decisions)]
  T --> B
```

## Results

`bankguard benchmark` writes [benchmarks/results/benchmark.md](benchmarks/results/benchmark.md) and `benchmark.json`. The *Benchmark* page reads the same file. Numbers are not copied into this README by hand, so they cannot drift from the file. The run covers:

- **Grouping:** pairwise precision and recall over alerts, false merges, and compression.
- **Ranking:** rules alone against rules plus Isolation Forest. It reports PR-AUC and recall and precision at a declared review capacity, over all test-period incidents and over undisputed incidents only.
- **Investigation:** 200 held-out disputed cases. It reports macro F1 over four outcomes, unsupported claims, citation validity, supporting-record recall, abstentions, tool counts, and p50/p95 latency.
- **Local agent:** the same cases, run only if a model is configured. Otherwise it is shown as unavailable, never as zero.
- **Hand-authored cases:** 17 cases in matched families, each family differing by one fact.

The machine, seed, versions and sample sizes are recorded in the file. Reproduce with `uv run bankguard benchmark`; seeded parts give the same numbers, and only latency varies. Misses are explained in [docs/failure-analysis.md](docs/failure-analysis.md).

## Hardware

Measured on a 4-CPU, 7.7 GiB Linux server with no GPU:

| Task | Time | Peak memory |
|---|---|---|
| `seed` + `train`, demo profile | about 10 s | about 200 MB |
| `benchmark` (86 000 events, 200 investigations) | about 100 s | about 740 MB |
| One deterministic investigation | tens of milliseconds | |

Any recent 64-bit machine with 2 GB of free memory is enough.

## Docker and private deployment (Dokploy)

The intended deployment is a private [Dokploy](https://dokploy.com/) **Docker Compose** application that points at this repository's `compose.yaml`. Dokploy builds and runs it; nothing here needs to be started by hand on the server.

- **What it runs:** one CPU-only service. The first start seeds and trains the demo data into the `bankguard-data` volume, which persists across restarts and redeploys. The root filesystem is read-only.
- **Reaching it:** either keep the `127.0.0.1:8000` port mapping and tunnel with `ssh -L 8000:127.0.0.1:8000 <server>`, or add a domain in Dokploy for service `bankguard`, container port `8000`, and remove the `ports` lines.
- **Hostname:** if you use a domain, set `BANKGUARD_ALLOWED_HOSTS` in Dokploy's environment to `127.0.0.1,localhost,<your domain>`. Requests for any other Host are refused with 400.
- **Access control:** there is no login. Keep the domain private, behind your own access control. Never publish it to the internet.
- **Network:** building needs network access once, for the base image and pinned wheels; running needs none. No model weights are included or downloaded.

To try the image locally for a test, `docker compose up -d --build`, then `docker compose down -v` to remove it and its volume.

## Optional local model

Agent mode lets a local [Ollama](https://ollama.com/) model choose which evidence checks to run, from enumerated IDs only. Fixed contracts still decide the outcome, and the run budget is shared across retries and fallback. Preparing a model is a separate, one-time step that the app never does by itself:

```bash
ollama pull <model>
BANKGUARD_OLLAMA_MODEL=<model> uv run bankguard investigate <incident> --agent
```

Only loopback endpoints are accepted. With no model, an agent request falls back to deterministic checks and is labelled as fallback, with the reason.

## Documentation

- [Data dictionary](docs/data-dictionary.md): source fields, stored tables, evidence pack files
- [Failure analysis](docs/failure-analysis.md): every class of benchmark miss and why it happens
- [Testing](docs/testing.md): what the tests cover, the browser check, the Docker check
- [Architecture](docs/architecture.md), [decisions](docs/adr/), [handoff and server setup](docs/handoff.md)

## Limitations

- **Synthetic data only.** Results describe a simulator that we wrote. They say nothing about real fraud rates or real bank data.
- **Shared authors.** The generator and the evidence contracts were written by the same people, so agreement between them is partly by design. The hand-authored cases were written separately from the code, but by the same team.
- **Coercion is invisible.** A takeover in which the customer is tricked into approving both the device and the payment looks legitimate to this system. It is reported as a miss.
- **Two bundles per run.** A deciding record in a third evidence bundle is not reached; the run abstains and names what was not checked.
- **Record loss means abstention.** Expected outcomes are fixed before random record loss, so a correct abstention after loss is counted as a miss.
- **Local model untested on a real model.** It has been exercised only with labelled fake adapters.
- **No login, one analyst.** Decisions are local records. There is no multi-user concurrency control.
- **Checksums are not signatures.** The evidence pack detects accidental change only. It is not tamper-proof and carries no regulatory certification.
- **The policy is fictional.** The response policy is written for the simulation and is not legal or regulatory guidance.

## Authors

ADX and Sarthak.
