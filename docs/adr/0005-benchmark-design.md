# ADR-0005: Benchmark labels, capacity and unavailable measurements

**Status:** Accepted
**Date:** 2026-12-16
**Deciders:** adx69, Sarthak

## Context
The spec asks for grouping, ranking and investigation metrics on 200 held-out cases, a comparison of deterministic and local-agent selection, and a clear difference between unavailable and zero.

## Decision
- **Grouping truth:** two alerts belong together when their trigger records come from one simulated activity. Pairwise precision and recall are computed over all alerts in the profile.
- **Ranking population and label:** incidents whose first record falls in the test period. An incident is positive if it holds any record from a malicious activity. Rules alone is the same pipeline with no model loaded, so the anomaly factor scores nothing and is marked missing.
- **Review capacity:** 10 incidents per test day, declared in `config/evaluation.toml` before results were seen.
- **Investigation:** each held-out disputed case is matched to the incident that holds its payment as a disputed payment. A case with no such incident, or whose run fails validation, counts as wrong. Macro F1 uses four classes, with *inconclusive* a class of its own.
- **Unavailable:** a measurement that could not be made is written as `null` with a reason. The view shows *Unavailable* and the Markdown shows *unavailable*. Rows that do not apply to a mode say *not applicable*.
- **Agent mode** runs only when a model is configured. Its true agent runs and its fallback runs are counted separately.
- **Output:** `benchmarks/results/benchmark.json` (with a `sections` table list for display) and a generated `benchmark.md`. The README's headline table sits between `results:start` and `results:end` markers and is rewritten from the JSON by `bankguard benchmark` (or `--readme-only`); other documents link rather than copy numbers.

## Trade-offs
Activity-level grouping truth penalises the intended collapse of repeated alerts across a customer's sessions. Labels fixed before record loss penalise correct abstentions. Both are kept, and explained in the failure analysis, rather than adjusted to raise the numbers.

## Consequences
- Changing the capacity, labels or seed requires a version bump in `config/evaluation.toml`.
- The benchmark uses its own folder (`<home>/benchmark`) and never touches the demo data.
