# BankGuard-IR plan and progress

Spec: [docs/spec/BankGuard-IR-Claude-Prompt.md](docs/spec/BankGuard-IR-Claude-Prompt.md).
Design: [docs/architecture.md](docs/architecture.md). Decisions: [docs/adr/](docs/adr/).

**Rule for this file:** a box is ticked only after its exit check has been run and passed.
Numbers are never written here by hand; they live in `benchmarks/results/` and are produced by `bankguard benchmark`.

## Checkpoint

- **State (2026-12-17, server):** M0 to M5 done and on `main`. Presentation pass done: CI workflow (lint, tests with coverage, container smoke test), README rewritten with screenshots, highlights and a results table generated from `benchmark.json`, threat model, package metadata.
- **Verified:** 97 tests pass, ruff clean, 96% line coverage locally. Workflow passes actionlint and its commands pass locally. Keyboard-only browser check in real Chromium; benchmark end to end; Docker image built and Compose service checked, then removed (Docker on the server is for tests only; Dokploy runs the deployment). Clean clone ran setup, seed, train, demo, investigate, export, test, lint and benchmark.
- **Not verified:** the workflow on GitHub itself (no `gh` on the server; check the Actions tab after the push). Any real local model (Ollama not installed), so agent-mode results are unavailable. Browsers other than Chromium; screen readers.
- **Next step:** check the first CI run on GitHub. Create the Dokploy Compose application. Optional: run a small Ollama model and rerun `bankguard benchmark` to fill the agent row.
- **Next failing test:** none.
- **Recovery command:** `uv sync && uv run pytest -q`

## Milestones

### M0 Plan and structure
- [x] Read spec, inspect environment
- [x] Architecture, ADRs, CLAUDE.md, docs layout
- [x] Package skeleton installs and `bankguard --help` runs

### M1 A working case, then data
- [x] Typed NDJSON adapters (auth, device, payment) and dispute record
- [x] Quarantine with reasons, raw record preservation, idempotent re-import
- [x] Minimal slice: hero case opens in browser, one check runs, cited report exports (verified in M4's browser check)
- [x] Seeded generator with `demo` and `benchmark` profiles, truth written outside the app's reach
- **Exit check:** importing one fixture twice yields the same event IDs and one case

### M2 Correlation and ranking
- [x] Versioned rules, alerts, repeat collapse that keeps every original ID
- [x] Time-indexed candidates, weighted NetworkX graph, span/session/user guards, suppressed links kept
- [x] Prior-only features, cold start, Isolation Forest, frozen threshold, model metadata
- [x] 0–100 priority score with arithmetic and "Why not higher?"
- **Exit check:** two people behind one IP stay separate; a later record cannot change an earlier feature row

### M3 Bounded investigation
- [x] Evidence contracts, five bundles, query log, read-only tool access
- [x] Deterministic mode
- [x] Local agent mode (Ollama, loopback only) with one budget across fallback (tested with fakes only)
- [x] Typed citation and claim validation, replay with one changed confirmation
- **Exit check:** valid, contradictory and insufficient cases each give a reviewable output within budget

### M4 Analyst experience and evidence pack
- [x] Queue, workspace, comparison, benchmark view, dispute form
- [x] Policies, templates, export pack with manifest, analyst decisions
- **Exit check:** full flow verified in a real browser, keyboard only, no external requests

### M5 Proof
- [x] 12+ hand-authored cases with matched pairs (17 cases, 6 matched families)
- [x] Benchmark with 200 held-out cases, results committed
- [x] Failure and safety tests from the spec (map in docs/testing.md)
- [x] README, data dictionary, limitations, failure analyses, Dockerfile, Compose
- **Exit check:** clean clone runs setup, seed, train, demo, test, benchmark, export

### M6 Networks, learned models, analytics
- [x] Mule payees and new-shop decoys in the simulator (sim-1.1.0), prior-only payee fan-in rule (rules-1.1.0), incident network view and payment rings page
- [ ] Training datasets built on CPU from seeds disjoint from the benchmark, with a manifest
- [ ] Learned scorecard ranker (JSON weights, per-feature contributions) against the points score and a GBDT reference
- [ ] Learned check-picker: oracle labels, CPU decision-tree policy, Colab LoRA fine-tune of a small model, CPU latency check
- [ ] Model monitoring page (drift, score distributions, model cards)
- [ ] Rule backtesting lab
- [ ] Analytics dashboard
- **Exit check:** benchmark reports every new model against its baseline on held-out seeds; all pages pass the keyboard browser check with no external requests

## Environment facts (2026-12-09)

| Item | State | Effect |
|---|---|---|
| Python 3.13.18, uv 0.13.1 | present | used for development |
| Docker | laptop: not installed; **server: 29.10.1** | tests only on the server; Dokploy (already on the server) runs the deployment |
| Ollama | **not installed** on laptop or server | agent mode is tested with labelled fakes only; no real-model results |
| Browser | no system browser, no sudo on the server | use the Playwright Docker image (see checkpoint) |

## Contributors

Working split:
**adx69**: data, correlation, ML, evaluation. **sarthak**: investigation, interface, evidence pack, docs.
