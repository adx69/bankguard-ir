# BankGuard-IR plan and progress

Spec: [docs/spec/BankGuard-IR-Claude-Prompt.md](docs/spec/BankGuard-IR-Claude-Prompt.md).
Design: [docs/architecture.md](docs/architecture.md). Decisions: [docs/adr/](docs/adr/).

**Rule for this file:** a box is ticked only after its exit check has been run and passed.
Numbers are never written here by hand; they live in `benchmarks/results/` and are produced by `bankguard benchmark`.

## Checkpoint

- **State (2026-12-14, server):** M0 to M4 done, on branch `worktree-m4-m5`. M5 next.
- **Verified:** 89 tests pass, ruff clean. Real Chromium (Playwright Docker image), keyboard only, through `scripts/browser_check.py`: skip link, queue, hero incident, deterministic run, replay with approved confirmation, comparison, analyst decision, evidence pack download, benchmark view. 28 requests, none outside the app's origin, no console errors.
- **Not verified:** any real local model (Ollama is not installed on the server). Docker build is not done yet; Docker 29.10 is installed on the server.
- **Next step:** M5. Hand-authored cases in `bankguard.evaluation`, then `bankguard benchmark` writing `benchmarks/results/benchmark.json` in the `sections` format the benchmark view reads.
- **Next failing test:** `tests/test_evaluation.py::test_hand_authored_cases_have_matched_pairs` (not written yet).
- **Recovery command:** `uv sync && uv run pytest -q`. Browser check: see [docs/handoff.md](docs/handoff.md).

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
- [ ] 12+ hand-authored cases with matched pairs
- [ ] Benchmark with 200 held-out cases, results committed
- [ ] Failure and safety tests from the spec (done for ingest, ranking, investigation, export and web; offline-with-network-blocked remains)
- [ ] README, data dictionary, limitations, failure analyses, Dockerfile, Compose
- **Exit check:** clean clone runs setup, seed, train, demo, test, benchmark, export

## Environment facts (2026-12-09)

| Item | State | Effect |
|---|---|---|
| Python 3.13.18, uv 0.13.1 | present | used for development |
| Docker | laptop: not installed; **server: 29.10.1, daemon reachable** | build and run Compose on the server |
| Ollama | **not installed** on laptop or server | agent mode is tested with labelled fakes only; no real-model results |
| Browser | no system browser, no sudo on the server | use the Playwright Docker image (see checkpoint) |

## Contributors

Working split:
**adx69**: data, correlation, ML, evaluation. **sarthak**: investigation, interface, evidence pack, docs.
