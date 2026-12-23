# BankGuard-IR plan and progress

Spec: [docs/spec/BankGuard-IR-Claude-Prompt.md](docs/spec/BankGuard-IR-Claude-Prompt.md).
Design: [docs/architecture.md](docs/architecture.md). Decisions: [docs/adr/](docs/adr/).

**Rule for this file:** a box is ticked only after its exit check has been run and passed.
Numbers are never written here by hand; they live in `benchmarks/results/` and are produced by `bankguard benchmark`.

## Checkpoint

- **State (2026-12-23, server):** M0 to M6 on `main`. M6 added: mule payees and the fan-in rule, network view and payment rings, training datasets, the learned scorecard and learned check-picker, the stress world, and the monitoring, backtesting and analytics pages. The Colab fine-tune (`planner-qwen05-r16-e1`) has been run and checked on this CPU.
- **Verified:** 144 tests pass, ruff clean. Benchmark regenerated `benchmarks/results` and the README blocks with the local model (seed 7, 4 CPUs, no GPU, about 40 min). Keyboard-only browser check in real Chromium across the main flow and the network, analytics, monitoring and backtest pages: no requests outside the app, no console errors. Drive folders created.
- **Fine-tune (2026-12-23):** Qwen2.5-0.5B LoRA on a Colab T4. On held-out seeds 1007-1008 (600 examples; `var/colab-results/planner-qwen05-r16-e1/choice_eval.json`) every reply was valid. It matched the oracle on 100% of Plan steps (fixed order also 100%), 93.5% of Assess steps (fixed order 90.8%) and 100% of Conclude steps.
- **CPU check (2026-12-23, this server, no GPU):** model load 5.7 s; six disputed incidents took 7.7-13.4 s each, inside the 30 s budget. Three finished as true agent runs. One fell back because a single call passed the 8 s per-call limit. Two fell back because the model's conclusion disagreed with the evidence contract; the deterministic contract set the outcome, as designed. Six runs are a spot check, not a benchmark.
- **Diagnosis and fix (2026-12-23, ADR-0007):** both disagreements had a finding set (customer approval with SMS-only enrolment) that never occurred in training: dataset 1.0.0 drew conclusions only from oracle replays, which reach 19 sets. Dataset 1.1.0 (`var/datasets/dataset-1.1.0-benchmark-1001-1008`) adds 1,264 contract-labelled conclusions over all 328 reachable sets, 45 of them held out, and each finding in the prompt now lists the explanations it supports and contradicts. Worlds, `incidents.csv` and the retrained tree are identical to 1.0.0, so the shipped scorecard and tree are unchanged. The prompt changed, so `e1` no longer matches the app.
- **Gaps filled (2026-12-23):** full benchmark in agent mode with `e2` on this CPU: 200 of 200 true agent runs, no fallbacks, outcomes on a par with the fixed order (figures in `benchmarks/results/benchmark.md`); the first attempt was spoiled by schema-constrained decoding and is described in the failure analysis (ADR-0008). Both CI jobs run locally in clean containers: lint, 144 tests with 92% coverage, image build and smoke test. Keyboard browser check passes in Chromium, Firefox and WebKit, with DOM accessibility checks on 11 pages. The unverified Ollama-on-Colab notebook section was removed; the CPU benchmark replaces it. No licence: all rights reserved, stated in the README and package metadata. README restructured around results (CPU and GPU, labelled), data, running and training; deployment notes moved to `docs/deployment.md`.
- **Not verified:** the CI workflow on GitHub itself (no GitHub CLI here; its steps pass locally). Screen readers.
- **Drive (2026-12-21):** the dataset (checked with `rclone check`, 0 differences), the code archive of commit `2b2ea27` and the notebook are in `gdrive-simplyadx:Projects/BankGuard-IR` (`20_data/synthetic/`, `10_code/`, `30_notebooks/`).
- **Retrain (2026-12-23):** `planner-qwen05-r16-e2` on dataset 1.1.0 (`var/colab-results/planner-qwen05-r16-e2/choice_eval.json`). Conclusions matched the contract on 98.6% of held-out-world examples and 89.2% of the 45 unseen finding sets; check choices as before. Demo world, 11 disputed incidents: with limits lifted, 11 of 11 conclusions match the contract (`e1`: 9 of 11), including `inc_4d06720a2148` and `inc_b1e7d93f6668`. With real limits: 9 agent runs, 0 contract overrules, 2 fallbacks on the 8 s per-call limit. Conclusion calls: median 5.3 s, max 7.9 s.
- **Per-call limit (2026-12-23):** raised from 8 s to 12 s in `contracts-1.0.1`; the run's 30 s deadline and 5 s fallback reserve are unchanged. Dataset rebuilt for the new version (`var/datasets/dataset-1.1.0-benchmark-1001-1008-contracts-1.0.1`; worlds and files byte-identical to 1.1.0), tree and scorecard retrained (weights and tree identical; only version stamps changed), benchmark regenerated (all quality metrics unchanged). Live check with `e2`, 22 runs on the demo world: 21 agent runs, 1 fallback on the limit, every conclusion matching the contract, longest run 23.7 s.
- **Next step:** none planned. Optional: GitHub About text and topics, set in the GitHub web interface.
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
- [x] Training datasets built on CPU from seeds disjoint from the benchmark, with a manifest (`bankguard dataset`, seeds 1001-1008)
- [x] Learned scorecard ranker (JSON weights, per-feature contributions) against the points score and a GBDT reference, plus a stress world (`benchmark-stealth`)
- [x] Learned check-picker: oracle labels and a CPU decision-tree policy, in the CLI, the workspace and the benchmark
- [x] Colab LoRA fine-tune of a small model and its CPU latency check (`planner-qwen05-r16-e1`; results in the checkpoint above)
- [x] Retrain the fine-tune on dataset 1.1.0 (`planner-qwen05-r16-e2`): held-out unseen finding sets scored, and no contract overrules on the demo world's disputed incidents
- [x] Model monitoring page (drift, score distributions, model cards)
- [x] Rule backtesting lab
- [x] Analytics dashboard
- **Exit check:** benchmark reports every new model against its baseline on held-out seeds; all pages pass the keyboard browser check with no external requests. **Passed 2026-12-21** for everything above except the Colab fine-tune, which has no results yet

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
