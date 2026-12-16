# Architecture

> All packages are built. Deployment: one container (`Dockerfile`, `compose.yaml`).

One Python application. The CLI and the web UI call the same services over one SQLite file.

```mermaid
flowchart LR
  subgraph sim[Evaluation side]
    G[Seeded generator] --> T[(evaluation_only/truth.json)]
    B[Benchmark]
  end
  G --> N[NDJSON files]
  N --> A[Adapters and validation]
  F[Dispute form] --> A
  A -->|bad rows| Q[(Quarantine)]
  A --> E[(Raw records and events)]
  E --> R[Rules] --> AL[Alerts] --> D[Repeat collapse] --> C[Weighted graph] --> I[Incidents]
  E --> X[Prior-only features] --> M[Isolation Forest] --> S[Priority score]
  I --> S --> UI[Queue and workspace]
  I --> INV[Bounded investigation]
  K[Evidence contracts] --> INV
  INV --> V[Citation and claim validator] --> P[Playbook and evidence pack]
  P --> UI
  UI --> H[(Analyst decisions)]
  T --> B
  S --> B
  INV --> B
```

## Packages

| Package | Job |
|---|---|
| `bankguard.core` | IDs, time, money, typed models, database, settings |
| `bankguard.ingest` | Adapters, quarantine, idempotent import |
| `bankguard.detect` | Prior-only history, rules, alerts, repeat collapse |
| `bankguard.correlate` | Candidate search, graph, guarded clustering |
| `bankguard.ml` | Feature table, Isolation Forest, model metadata |
| `bankguard.ranking` | Versioned 0–100 score |
| `bankguard.investigate` | Contracts, bundles, budget, state machine, agent, validator, replay |
| `bankguard.cases` | Read models (queue, incident, timeline, links) and analyst decisions, shared by CLI, web and pack |
| `bankguard.playbooks` | Policies, templates, evidence pack |
| `bankguard.web` | FastAPI, server-rendered pages |
| `bankguard.simulation` | Seeded generator. Writes truth separately |
| `bankguard.evaluation` | Hand-authored cases, metrics, benchmark (writes `benchmarks/results/`) |

`simulation` and `evaluation` are the only packages that may see truth. The application never imports them; a test parses imports to enforce this.

## Time and leakage

Each record has two times. `occurred_at` is when it happened, `ingested_at` is when the collector received it.
Records are processed in ingestion order, and a row for event *e* sees only records that occurred before *e* and had already arrived.
A late record can therefore add evidence to an investigation, but cannot rewrite an earlier feature row.

## Investigation states

`INTAKE → PLAN → COLLECT → ASSESS → (COLLECT) → CONCLUDE → VALIDATE → DONE`

Any agent failure moves to deterministic conclusion using the evidence already collected and what is left of the same budget. The run records the mode it actually used and why.

## Trust boundaries

- Log fields and complaint text are untrusted. They are escaped in the UI and never placed in a prompt.
- Investigation tools use a read-only SQLite connection and fixed parameterised queries.
- The web app accepts only configured hosts (loopback by default), refuses cross-site form posts by `Origin` and `Sec-Fetch-Site`, requires a per-process form token, and sends a `default-src 'self'` content security policy. Pages work without JavaScript.
- Analyst decisions are appended to the `decisions` table. They never change a run, an event or a score.
- There is no login. The app is for one analyst on one machine or a private network.
