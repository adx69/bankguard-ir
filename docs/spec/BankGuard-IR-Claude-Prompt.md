# Build BankGuard-IR | Implementation instructions for Claude

Act as the lead Python ML engineer and product engineer. Implement a working, local-first defensive incident investigation application in the current repository. Inspect existing code, instructions, tests and environment first. Preserve unrelated changes. Write a short milestone checklist in PLAN.md, then start coding immediately. Continue through the milestones, run tests and fix failures. Do not stop after scaffolding or produce only a design. Keep the app runnable after every milestone. If an optional dependency is unavailable, complete the independent work and report exactly what remains unverified.

## Product and constraints

A bank analyst sees noisy authentication, device and payment alerts alongside a disputed payment. The app groups related evidence, ranks incidents, tests competing explanations and drafts a cited response for human review. The distinctive feature is bounded hypothesis testing with verifiable evidence.

Use synthetic records only. No live bank integrations, active scanning, real credentials, account changes, payment actions or automated containment. All tools are read-only over the current synthetic case and permitted history. Analyst decisions only update local case records. No external APIs, analytics, remote fonts or CDNs at runtime. Bind to loopback by default. Document one-time dependency and optional model preparation separately from offline operation. Never download a model on app startup.

Prefer Python 3.11+, Pydantic, SQLite, pandas, scikit-learn, NetworkX, Jinja2, FastAPI with server-rendered HTML, local CSS and minimal vanilla JS, pytest and optional local Ollama. Use LangGraph for the bounded workflow if practical, otherwise implement an explicit typed state machine. Use a single application and shared Python services for the CLI and UI. Avoid a separate frontend build, vector database and GPU requirement in v1. Pin tested versions and support CPU-only execution. Use a portable Python CLI with optional Make targets.

## Milestone 1 — A working case before infrastructure

Implement a minimal end-to-end slice first. Seed one disputed ₹49,999 payment at 02:13 India time, a preceding login and a new device, plus a separate user on the same office IP. Open the case in the browser, inspect original records, run one deterministic evidence check and export a cited report. Render actual stored data throughout.

Then implement a seeded generator for 14 days of history and subsequent validation/test days. Provide small demo and larger benchmark profiles. Generate overlapping legitimate and suspicious behaviour, ordinary payments, repeated alerts, shared devices, late records, missing evidence and contradictory confirmations. Include three typed NDJSON adapters for authentication, device and payment events plus a locally seeded dispute record and form. Use fictional identifiers and integer paise. Store UTC timestamps, retain source timezone, display local time with zone.

Use stable event, alert, incident, finding and run IDs. Record source, raw record, occurrence and ingestion times, user, session, device, host/IP where available, payment ID, amount and event-specific attributes. Validate fields, quarantine malformed rows with reasons, preserve raw records and make re-import idempotent. Store simulation truth in an evaluation-only file unavailable to the application. Never leak labels, scenario names, generator flags or future observations into features, prompts or scoring.

## Milestone 2 — Correlation and explainable ranking

Derive alerts with versioned configurable rules. Separate exact re-imports from repeated alerts. Collapse repeats by rule, entity and time window while retaining every original ID. Use a time-indexed candidate search and a weighted NetworkX graph. Prefer exact payment or session links, corroborated user/device overlap and temporal proximity. Downweight common hubs. IP alone must never join incidents. Store edge reasons and weights. Prevent transitive links from chaining unrelated sessions indefinitely. Allow singleton alerts. Add tests for shared IPs, adjacent time windows, delayed arrivals and duplicate imports.

Compute prior-only user behaviour such as login hour rarity, device novelty, recent payment count and robust amount deviation. Define cold-start behaviour and missingness. Fit Isolation Forest on an earlier benign reference period, compare to rules alone, persist model metadata and seed. Never assume an unresolved case becomes benign after a timeout. Freeze thresholds using validation data only. Show the difference between anomaly and confirmed wrongdoing.

Implement a versioned 0–100 priority score with explicit weights, bounded contributions, benign deductions and missing-signal explanations. Adapt the deck’s nine factors to available data, such as source quality, rule strength, behavioural anomaly, cross-source agreement, asset sensitivity, scope, recency, device trust and session continuity. Avoid counting the same evidence twice. Show the arithmetic and “Why not higher?” alongside the score. Do not display a probability or invented confidence. No model-generated scoring.

## Milestone 3 — Bounded investigation

Test three explanations for each disputed payment, including possible unauthorized use, legitimate device change and payment processing error. Allow an inconclusive outcome. Define machine-readable evidence contracts with required observations, contradicting signals and missing fields. For example, the new-device hypothesis needs an enrollment event tied to the user and session. A matching confirmation alone cannot settle a conflicting dispute. Duplicate processing needs two distinct settled payment records tied to a common order, not duplicate log lines.

Implement a fixed catalog of five evidence bundles covering session history, device enrollment, payment lifecycle, customer confirmation and related account scope. Each bundle runs named parameterized queries with case, entity, time and row limits. Log query template ID, redacted parameters, source event IDs, elapsed time and status. No model-generated SQL, shell commands, arbitrary URLs or free-form tool names. Treat every log and complaint as untrusted data.

Implement two modes using identical evidence contracts and tools.

1. Deterministic mode selects checks by missing required evidence and renders findings with templates. This is the default when no model is configured.
2. Local agent mode uses a configured loopback Ollama endpoint and structured validated JSON. Plan the first bundle, assess whether a second check is useful, then conclude from validated findings. The model may select only enumerated bundle, hypothesis and finding IDs. Enforce limits in code across the entire run including retries and fallback. At most three model calls, two distinct bundles, ten underlying tool calls and a 30-second investigation deadline. Reserve time for fallback, enforce per-call timeouts and stop early when contracts are satisfied. Never reset budgets on failure. On timeout, invalid response, unsupported citation or unavailable model, use collected evidence and deterministic templates. Mark the actual execution mode and reason. If evidence is insufficient, identify what is missing and escalate.

Record concise decision summaries, selected checks, evidence changes, counters and timestamps. Do not request private model reasoning. Validate both citation existence and claim support with typed predicates. Reject out-of-case references. Surface contradictions and alternatives. The model cannot override evidence contracts or issue a final financial decision.

## Milestone 4 — Analyst experience and evidence pack

Build an incident queue, an investigation workspace and a benchmark view. Use a restrained banking operations design, clear typography, keyboard-accessible controls and status labels that work without colour. No marketing landing page. The queue shows actual counts at each pipeline stage, filters and score sorting. The workspace shows a chronological timeline, entity links with explanations, score breakdown, evidence drawer and investigation trace. Support a comparison between the original case and a replay changing one confirmation record. Preserve both runs. Show meaningful empty, loading, error and fallback states.

Use versioned fictional bank response policies stored locally. Retrieve matching sections by incident type and required predicates. Render Markdown and JSON playbooks from approved Jinja2 templates. Every suggested step must link to a policy section and finding, and every finding to original event IDs. Unknowns should state which records were checked and what was missing. Validate links before export. Include timeline.json, findings.json, entities.json, audit.json, playbook.md, playbook.json and a manifest with versions and checksums. Record analyst approval, override or request for more evidence with reason and timestamp. Keep previous runs intact. Do not claim tamper-proof storage or regulatory certification.

## Milestone 5 — Prove the system works

Create at least 12 hand-authored test cases including matched pairs with one changed fact, plus a seeded benchmark with a target of 200 held-out cases. Separate history, tuning and later evaluation chronologically. Keep related case variants in one split. Define expected outcomes and supporting event references independently of the investigated code. Include normal behaviour and ambiguous cases. Compare rules vs rules plus ML for ranking. Separately compare deterministic vs local-agent selection with the same inputs and budgets. Report grouping pairwise precision/recall, false merges, compression, ranking PR-AUC, recall at a declared review capacity, investigation macro F1, unsupported claims, citation validity, abstentions, tool counts, fallback rate and p50/p95 latency. Define denominators, model version, machine, seed and sample sizes. Distinguish unavailable measurements from zero. Separate true agent runs from fallback runs. Do not invent results or force a 350-to-3 ratio.

Test offline deterministic execution with external network access blocked, invalid bundle IDs, fabricated citations, missing model, timeout, contradictory evidence, malicious text in logs, future-data leakage, score reconciliation, budget exhaustion and export integrity. Use fake model adapters for failure tests and label them. Run an actual local-model smoke test only if a model is available. Verify the primary browser flow if browser tooling is available.

## Delivery contract

Provide working commands for setup, seed, train, demo, test, benchmark and export. Include a README with a 90-second demo script, architecture diagram, data dictionary, limitations, hardware requirements and reproducible results. Include a single-service Dockerfile and Compose configuration with persistent local data for a private Dokploy deployment. Do not deploy publicly. Never commit secrets or large model weights.

Before finishing, run the clean-start path, tests and benchmark. Report files changed, commands run, actual results, limitations and the first URL to open. If execution is interrupted, leave a precise checkpoint in PLAN.md with the next failing test and recovery command. Prioritize one fully functional, tested investigation over extra screens.
