# BankGuard-IR

**Evidence-cited investigation of disputed bank payments: bounded, offline, and explicit about what it does not know.**

[![CI](https://github.com/adx69/bankguard-ir/actions/workflows/ci.yml/badge.svg)](https://github.com/adx69/bankguard-ir/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-3776ab)
![Runtime: offline](https://img.shields.io/badge/runtime-offline%2C%20loopback-1b2430)
![Data: synthetic](https://img.shields.io/badge/data-synthetic-536071)

A bank analyst faces a disputed payment and a pile of noisy login, device and payment alerts. BankGuard-IR groups the evidence into incidents and ranks them with visible arithmetic. It then tests three competing explanations under hard limits and drafts a response in which every claim cites the original records. When evidence is missing or contradictory, it abstains, names what it checked, and leaves the decision to a person.

![Investigation workspace: three explanations tested against evidence contracts, each finding citing original event IDs](docs/images/investigation.png)

All data is synthetic, from a fictional bank. There are no bank integrations, account changes, payment actions or automated containment. Every investigation tool is read-only.

## Highlights

- **A language model that cannot decide.** An optional local model may only choose the next evidence check from enumerated IDs. It cannot write SQL, name tools, score, or override a contract. One budget per run (3 model calls, 2 evidence bundles, 10 queries, 30 s) is enforced in code and shared by retries and fallback. Every failure falls back to deterministic checks, and the run is labelled with the mode it actually used and why.
- **Evidence contracts and typed claims.** Each explanation is a machine-readable contract of required observations and contradicting signals. Each finding is a typed predicate that is checked against the records it cites. A fabricated, out-of-case or altered citation is rejected, and citations are rechecked before every export.
- **Explainable ranking.** The 0–100 priority score is not a probability. It shows each factor's points, maximum and reason, the deductions, and the factors that held it back from scoring higher. An Isolation Forest trained on an earlier benign period feeds one capped factor, and its threshold is frozen on validation data without labels.
- **Leakage controls you can test.** Features use only records that occurred before the event and had already arrived. Simulation truth is fenced off, and a test parses every import to prove the application never reads it.
- **Guarded correlation.** A weighted NetworkX graph joins alerts by exact payment or session links and corroborated overlap, while down-weighting common hubs. An IP address alone never joins incidents, and refused merges are kept with their reasons.
- **Payment rings.** A prior-only fan-in rule flags a first payment to a payee new to the bank that several other customers just started paying. Louvain communities over customers, new payees and shared devices separate a mule ring from a newly opened shop, and each incident shows its neighbourhood as an inline SVG graph with a table equivalent.
- **Learned models that only advise.** A logistic scorecard trained on eight separate synthetic worlds sits beside the points score as a second opinion, split into per-feature contributions. A decision-tree check-picker chooses which checks to open under the same contracts and budget. Both switch themselves off when the rules or contracts they were trained for change, and a stress world with stealthier attackers tests how far they generalise. An optional Colab notebook fine-tunes a small open model for the same role ([training](docs/training.md)).
- **Monitoring, backtesting and analytics.** PSI drift against the anomaly model's reference period, rule backtests that rerun detection in memory and save nothing, and an operations dashboard. All are server-rendered SVG with a table view under every chart.
- **Replay and comparison.** Re-run a case with one confirmation record changed. Both runs are kept and can be compared side by side.
- **Evidence pack.** A playbook drawn from a versioned fictional policy, in which every step links to a policy section and a finding. It ships with the timeline, findings, entities, audit trail and a checksum manifest.
- **Security by construction.** Read-only parameterised queries, strict CSP, host and origin checks, a form token, loopback binding, and a test that runs the whole pipeline with the network blocked. See the [threat model](docs/threat-model.md).
- **Honest evaluation.** 200 held-out cases and 17 hand-authored cases in matched families. Unavailable measurements are shown as unavailable, never as zero, and every class of miss is explained in the [failure analysis](docs/failure-analysis.md).

## Results

<!-- results:start -->

| Measure | Result | Basis |
|---|---|---|
| Investigation macro F1, 4 outcomes | 0.920 | 200 held-out disputed cases, deterministic mode |
| Unsupported claims | 0 | of 563 findings; every citation rechecked |
| Citation validity | 1.000 | findings whose citations came from the run's own queries |
| Abstentions | 58 | 8 where a decisive outcome was expected (see failure analysis) |
| Ranking PR-AUC, rules → rules + Isolation Forest | 0.921 → 0.959 | 720 test-period incidents, 147 positive |
| Recall at review capacity, rules → rules + ML | 0.646 → 0.680 | top 100 incidents |
| Ranking PR-AUC, learned scorecard | 1.000 | logistic model trained with labels on 8 other seeds; mostly shows how learnable the simulator is |
| Stress test PR-AUC, points → scorecard | 0.841 → 0.998 | unseen world where attackers look like the customer |
| Check-picker macro F1, fixed order → learned tree | 0.920 → 0.923 | the tree only picks which checks to open; contracts decide |
| Stress test macro F1, fixed order → learned tree | 0.942 → 0.928 | same unseen world; shows whether its choices carry over |
| Grouping pairwise precision / recall | 0.997 / 1.000 | 0 incidents mix customers |
| Latency p50 / p95 | 24 ms / 65 ms | per investigation on CPU, limit 30 s |
| Hand-authored cases | 15 / 17 | misses are documented limitations |
| Local-model agent | unavailable | no model on the build machine; never reported as zero |

<sub>Generated by `bankguard benchmark` on 2026-12-23: profile `benchmark`, seed 7, 4 CPUs, no GPU. Full tables: [benchmarks/results/benchmark.md](benchmarks/results/benchmark.md).</sub>

<!-- results:end -->

These figures describe a simulator written by the same team as the contracts, so agreement is partly by design; they say nothing about real fraud rates. The table above is rewritten by `bankguard benchmark` from `benchmarks/results/benchmark.json` and is never edited by hand.

## Screenshots

| Incident queue with pipeline counts and learned risk | Score breakdown and "Why not higher?" |
|---|---|
| ![Queue](docs/images/queue.png) | ![Score](docs/images/score.png) |
| **Original run vs replay with one record changed** | **Policy-linked playbook and evidence pack** |
| ![Compare](docs/images/compare.png) | ![Playbook](docs/images/playbook.png) |
| **Payment rings: a mule payee and the customers who started paying it** | **Analytics: incidents per day, alerts by rule, outcomes** |
| ![Payment rings](docs/images/network.png) | ![Analytics](docs/images/analytics.png) |
| **Model monitoring: PSI drift and model cards** | **Benchmark: every model against its baseline** |
| ![Monitoring](docs/images/monitoring.png) | ![Benchmark](docs/images/benchmark.png) |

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
2. **Workspace (20 s).** Open it. Under *Score breakdown*, each factor shows its points, its maximum and why; *Why not higher?* lists the gaps. Under *Entities and links*, a colleague who used the same office IP stays a separate incident. Open the dispute record in the timeline: the complaint contains a script tag and a prompt injection, shown as inert text.
3. **Investigate (20 s).** Press *Run investigation*. Three explanations are tested against fixed contracts using two evidence bundles and no model. The run concludes *Evidence supports: possible unauthorized use. A person must make the decision.* Every finding cites event IDs; the trace and query log show what ran.
4. **Replay (15 s).** Set *Customer confirmation* to *Replay: changed to approved* and run again. The outcome turns inconclusive and the contradiction is named. Open *Compare the original run with a replay*: both runs are kept side by side.
5. **Decide and export (20 s).** Record a decision such as *Request more evidence*, with a reason. Then *Export evidence pack*: a zip with timeline, findings, entities, audit, playbook (Markdown and JSON) and a manifest of checksums.

## How it works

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

1. **Import.** Typed adapters for login, device, payment and dispute records. Bad rows are quarantined with a reason, raw lines are kept, and re-importing changes nothing.
2. **Correlate.** Versioned rules raise alerts, repeats collapse while keeping every original ID, and a guarded graph joins alerts into incidents.
3. **Rank.** Nine bounded factors and benign deductions give a 0–100 score, with the arithmetic on screen.
4. **Investigate.** A typed state machine (`INTAKE → PLAN → COLLECT → ASSESS → CONCLUDE → VALIDATE`) runs fixed evidence bundles over a read-only connection. Contracts set the outcome.
5. **Report.** A playbook from policy text, an evidence pack with checksums, and analyst decisions recorded with reasons.

One Python application: the CLI and the web interface call the same services over one SQLite file. Design detail is in [docs/architecture.md](docs/architecture.md) and the [decision records](docs/adr/).

## Tech stack

Python 3.13 · FastAPI with server-rendered Jinja2 · SQLite (WAL) · Pydantic · pandas · scikit-learn (Isolation Forest, logistic scorecard, decision tree) · NetworkX (weighted graph, Louvain) · pytest with xdist · ruff · uv · Docker · optional Ollama on loopback. Optional training on a Colab GPU (LoRA with PEFT), synced with rclone. No frontend build, no vector database, no GPU at runtime.

## Project layout

```text
src/bankguard/
  core/          IDs, UTC time, integer-paise money, typed models, SQLite schema
  ingest/        typed adapters, quarantine, idempotent import
  detect/        prior-only history, versioned rules, repeat collapse
  correlate/     candidate search, weighted graph, merge guards
  ml/            feature table, Isolation Forest, model metadata
  ranking/       versioned 0-100 priority score, learned scorecard (second opinion)
  investigate/   evidence contracts, bundles, budget, state machine, agent, learned check-picker, validator, replay
  network/       incident neighbourhoods and payment rings, inline SVG layout
  analytics/     drift monitoring, rule backtests, operational summaries (read-only)
  playbooks/     versioned policy, approved templates, evidence pack
  web/           FastAPI app, templates, local CSS and JS
  cases.py       read models and analyst decisions shared by CLI, web and pack
  config/        versioned rules, scoring, contracts, analytics and evaluation settings; trained models/
  simulation/    seeded generator (writes truth separately)
  evaluation/    hand-authored cases, benchmark, datasets, oracle, training (the only readers of truth)
tests/           unit, integration, web, export, offline and evaluation tests
training/        Colab fine-tune notebook and the Drive sync script (manual, never used at runtime)
scripts/         keyboard-only browser check
benchmarks/      committed benchmark results
docs/            architecture, ADRs, threat model, data dictionary, failure analysis, testing
```

## Deployment (Docker, Dokploy)

The intended deployment is a private [Dokploy](https://dokploy.com/) **Docker Compose** application that points at this repository's `compose.yaml`. Dokploy builds and runs it; nothing needs to be started by hand on the server.

- **What it runs:** one CPU-only service. The first start seeds and trains the demo data into the `bankguard-data` volume, which persists across restarts and redeploys. It runs as a non-root user with a read-only root filesystem.
- **Reaching it:** either keep the `127.0.0.1:8000` port mapping and tunnel with `ssh -L 8000:127.0.0.1:8000 <server>`, or add a domain in Dokploy for service `bankguard`, container port `8000`, and remove the `ports` lines.
- **Hostname:** if you use a domain, set `BANKGUARD_ALLOWED_HOSTS` in Dokploy's environment to `127.0.0.1,localhost,<your domain>`. Requests for any other Host are refused.
- **Access control:** there is no login. Keep the domain private, behind your own access control. Never publish it to the internet.
- **Network:** building needs network access once, for the base image and pinned wheels; running needs none. No model weights are included or downloaded.

To try the image locally for a test: `docker compose up -d --build`, then `docker compose down -v` to remove it and its volume.

## Optional local model

Agent mode lets a local [Ollama](https://ollama.com/) model choose which evidence checks to run. Preparing a model is a separate, one-time step that the app never does by itself:

```bash
ollama pull <model>
BANKGUARD_OLLAMA_MODEL=<model> uv run bankguard investigate <incident> --agent
```

Only loopback endpoints are accepted. With no model, an agent request falls back to deterministic checks and is labelled as fallback, with the reason.

The learned check-picker needs no model server: `uv run bankguard investigate <incident> --learned`, or choose it in the workspace. To fine-tune a small open model for the same role on a free Colab GPU and check its speed on your CPU, follow [docs/training.md](docs/training.md).

## Hardware

Measured on a 4-CPU, 7.7 GiB Linux server with no GPU:

| Task | Time | Peak memory |
|---|---|---|
| `seed` + `train`, demo profile | about 10 s | about 200 MB |
| `benchmark` (86 000 events, 200 investigations × 2 modes, plus the stress world) | about 4 min | about 1.1 GB |
| `dataset`, 8 worlds, 2 workers | about 13 min | |
| `train-ranker` and `train-planner` | under a minute each | |
| One deterministic investigation | tens of milliseconds | |

## Documentation

| Document | What it covers |
|---|---|
| [Architecture](docs/architecture.md) | Packages, time and leakage rules, investigation states, trust boundaries |
| [Threat model](docs/threat-model.md) | Assets, boundaries, 19 threats and the code or test that enforces each control |
| [Decision records](docs/adr/) | State machine, label-free threshold, SQLite and server rendering, playbook links, benchmark design, learned models and read-only analytics |
| [Data dictionary](docs/data-dictionary.md) | Source fields, stored tables, evidence pack files |
| [Failure analysis](docs/failure-analysis.md) | Every class of benchmark miss and why it happens |
| [Training](docs/training.md) | Datasets, the learned scorecard and check-picker, the optional Colab fine-tune and CPU latency check |
| [Testing](docs/testing.md) | What the tests cover, the browser check, the Docker check |
| [Benchmark results](benchmarks/results/benchmark.md) | Full generated tables, machine, seed and versions |

## Limitations

- **Synthetic data only.** Results describe a simulator that we wrote. They say nothing about real fraud rates or real bank data.
- **Shared authors.** The generator, the contracts and the hand-authored cases were written by the same team, so agreement between them is partly by design.
- **Coercion is invisible.** A takeover in which the customer is tricked into approving both the device and the payment looks legitimate to this system. It is reported as a miss.
- **Two bundles per run.** A deciding record in a third evidence bundle is not reached; the run abstains and names what it did not check.
- **Record loss means abstention.** Expected outcomes are fixed before random record loss, so a correct abstention after loss is counted as a miss.
- **Local model untested on a real model.** It has been exercised only with labelled fake adapters.
- **Learned models learn this simulator.** The scorecard scores near 1.0 on held-out worlds because the simulator is easy to learn. That is not evidence of real-world skill, and the stress test shows what is lost when attackers change their habits.
- **No login, one analyst.** Decisions are local records. There is no multi-user concurrency control.
- **Checksums are not signatures.** The evidence pack detects accidental change only. It is not tamper-proof and carries no regulatory certification.
- **The policy is fictional.** The response policy is written for the simulation and is not legal or regulatory guidance.

## Authors

ADX and Sarthak.
