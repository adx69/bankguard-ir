# ADR-0006: Learned models advise, and analytics pages only read

**Status:** Accepted
**Date:** 2026-12-20
**Deciders:** adx69, Sarthak

## Context
Milestone 6 adds models trained with labels: a scorecard that ranks incidents and a check-picker that chooses
investigation checks. It also adds pages for monitoring, rule backtesting and analytics. The project's rules
still hold. The model only picks IDs. Budgets live in code. Labels never reach the application. Missing data is
not evidence.

## Decision
- **Training data comes from separate worlds.** `bankguard dataset` builds seeds 1001–1008 of the benchmark
  profile. It refuses the benchmark seed and the stress seed. Every cross-validation fold holds out whole seeds.
- **The scorecard is a second opinion.** It is a logistic model stored as JSON weights, so every risk splits
  into per-feature contributions. It appears beside the points score and as a queue sort. It changes no score,
  no outcome and no policy. A GBDT is fitted only at benchmark time, as a reference, and is never shipped.
- **The check-picker only picks checks.** It is a depth-8 decision tree over the same payload the local model
  sees. It runs through the `ModelClient` protocol, so contracts, budgets, validation and fallback apply exactly
  as they do for a local model. Its conclusion is read off the contract.
- **Oracle labels prefer the fixed order.** For each case, every short check sequence is tried. The label is
  the sequence that reaches the expected outcome while citing the most supporting records. Ties go to the fixed
  order, so the tree leaves the fixed order only where doing so helps.
- **Stale models switch themselves off.** Each JSON file records the rules, scoring and contracts versions it
  was trained for. When a version differs, the app shows the model as unavailable and gives the reason.
- **A stress world tests generalisation.** `benchmark-stealth` keeps the benchmark's shape but makes attackers
  look like the customer: the customer's own address, few failed logins, daytime activity, usual amounts. No
  model trains on it.
- **Analytics pages only read.** Monitoring compares recent payments with the anomaly model's reference period,
  using PSI with bands from `config/analytics.toml`. Backtesting reruns detection in memory with one rule's
  parameters changed and saves nothing. It reports alerts followed by a dispute, a proxy the bank can see
  instead of truth. An alert with no dispute after it is never called a false alarm.
- **The fine-tuned LLM is optional and runs offline.** It is trained on Colab from the same oracle decisions,
  exported to GGUF and served by a local Ollama. It counts only after a latency check on the deployment CPU.

## Trade-offs
The simulator is easy to learn, so a learned ranker scores near 1.0 on held-out worlds. The pages and the
README say so rather than present it as real-world skill. The oracle bound is close to the fixed order: 1986 of
2080 cases against 1976. A check-picker therefore has little room to improve accuracy, and the benchmark
reports any loss it causes. Deciles make PSI unstable when the windows hold fewer than about 30 payments, so
the page shows the comparison as unavailable below `min_rows`.
