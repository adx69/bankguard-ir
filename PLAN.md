# BankGuard-IR plan and progress

Spec: [docs/spec/BankGuard-IR-Claude-Prompt.md](docs/spec/BankGuard-IR-Claude-Prompt.md).
Design: [docs/architecture.md](docs/architecture.md). Decisions: [docs/adr/](docs/adr/).

**Rule for this file:** a box is ticked only after its exit check has been run and passed.
Numbers are never written here by hand; they live in `benchmarks/results/` and are produced by `bankguard benchmark`.

## Checkpoint

- **State:** M1 data layer and M2 correlation/ranking done and tested. No UI or investigation yet.
- **Next step:** M3 contracts, bundles and deterministic mode, then the browser slice that closes M1.
- **Next failing test:** `tests/test_investigation.py` (not written yet).
- **Recovery command:** `uv sync && uv run pytest -q`

## Milestones

### M0 Plan and structure
- [x] Read spec, inspect environment
- [x] Architecture, ADRs, CLAUDE.md, docs layout
- [ ] Package skeleton installs and `bankguard --help` runs

### M1 A working case, then data
- [x] Typed NDJSON adapters (auth, device, payment) and dispute record
- [x] Quarantine with reasons, raw record preservation, idempotent re-import
- [ ] Minimal slice: hero case opens in browser, one check runs, cited report exports
- [x] Seeded generator with `demo` and `benchmark` profiles, truth written outside the app's reach
- **Exit check:** importing one fixture twice yields the same event IDs and one case

### M2 Correlation and ranking
- [x] Versioned rules, alerts, repeat collapse that keeps every original ID
- [x] Time-indexed candidates, weighted NetworkX graph, span/session/user guards, suppressed links kept
- [x] Prior-only features, cold start, Isolation Forest, frozen threshold, model metadata
- [x] 0–100 priority score with arithmetic and "Why not higher?"
- **Exit check:** two people behind one IP stay separate; a later record cannot change an earlier feature row

### M3 Bounded investigation
- [ ] Evidence contracts, five bundles, query log, read-only tool access
- [ ] Deterministic mode
- [ ] Local agent mode (Ollama, loopback only) with one budget across retries and fallback
- [ ] Typed citation and claim validation, replay with one changed confirmation
- **Exit check:** valid, contradictory and insufficient cases each give a reviewable output within budget

### M4 Analyst experience and evidence pack
- [ ] Queue, workspace, comparison, benchmark view, dispute form
- [ ] Policies, templates, export pack with manifest, analyst decisions
- **Exit check:** full flow verified in a real browser, keyboard only, no external requests

### M5 Proof
- [ ] 12+ hand-authored cases with matched pairs
- [ ] Benchmark with 200 held-out cases, results committed
- [ ] Failure and safety tests from the spec
- [ ] README, data dictionary, limitations, failure analyses, Dockerfile, Compose
- **Exit check:** clean clone runs setup, seed, train, demo, test, benchmark, export

## Environment facts (2026-12-09)

| Item | State | Effect |
|---|---|---|
| Python 3.13.18, uv 0.13.1 | present | used for development |
| Docker | **not installed** | Dockerfile/Compose can be written, not built or run here |
| Ollama | **not installed** | agent mode is tested with labelled fakes only; no real-model results |

## Contributors

Working split:
**adx69**: data, correlation, ML, evaluation. **sarthak**: investigation, interface, evidence pack, docs.
