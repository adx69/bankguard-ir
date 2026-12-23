# Threat model

BankGuard-IR handles untrusted text (customer complaints, log fields) and optionally a language model, and it drafts material that a person may act on. This page lists what it protects, where trust changes, and how each threat is handled. Each control names the code or test that enforces it.

## Assets

| Asset | Why it matters |
|---|---|
| Integrity of the outcome | An analyst may act on it. A wrong "supported" is worse than an abstention |
| Integrity of citations | A claim with a citation that does not support it misleads more than a claim with none |
| Stored records and runs | The audit trail; earlier runs must not change |
| Evaluation truth | If the app could see the labels, every benchmark number would be meaningless |
| The host machine | The app runs next to other services |

## Trust boundaries

```mermaid
flowchart LR
  subgraph untrusted[Untrusted input]
    L[Log feeds] 
    C[Complaint text and dispute form]
    MR[Model replies]
    BR[Browser requests]
  end
  subgraph app[Application]
    AD[Typed adapters] --> DB[(SQLite)]
    INV[Investigation state machine] -->|read-only connection, fixed queries| DB
    W[Web app] --> DB
  end
  L --> AD
  C --> AD
  MR -->|validated JSON, enumerated IDs| INV
  BR -->|host check, origin check, token| W
  T[(evaluation_only/truth.json)] -.->|never| app
```

## Threats and controls

| # | Threat | Control | Enforced by |
|---|---|---|---|
| T1 | **Prompt injection** in a complaint or log field steers the model | Complaint text, log text and customer identifiers never enter a prompt. The prompt holds only rule codes, predicate names and IDs | `investigate/engine.py` `prompt_payload`; `tests/test_agent.py::test_complaint_and_customer_text_never_reach_the_prompt` |
| T2 | **Model overreach**: the model invents a tool, SQL, a finding or a verdict | Replies must match a strict schema of enumerated bundle, hypothesis and finding IDs. The outcome comes from contracts; a conclusion that disagrees falls back to deterministic checks | `investigate/agent.py`; `tests/test_agent.py::test_bad_model_behaviour_falls_back_within_one_budget` |
| T3 | **Runaway cost or time** from retries or a slow model | One `Budget` per run (3 model calls, 2 bundles, 10 queries, 30 s), shared by retries and fallback and never reset; per-call timeout; reply size cap; time reserved for fallback | `investigate/budget.py`; `tests/test_investigation.py::test_budget_holds_and_exhaustion_still_gives_a_reviewable_run`, `tests/test_agent.py::test_slow_drip_cannot_outlive_the_timeout` |
| T4 | **Fabricated or irrelevant citation** | Each finding's citations must exist, be in the run's own query results, and pass the claim's typed predicate; the statement must match its template. Rechecked before every export | `investigate/validate.py`, `playbooks/pack.py`; `tests/test_investigation.py::test_validator_rejects_fabricated_unsupported_and_altered_claims`, `tests/test_export.py::test_fabricated_citation_blocks_export` |
| T5 | **SQL injection or writes** from investigation tools | Fixed parameterised query templates; a read-only SQLite connection with `query_only`; scope values come from the case, never from a model | `investigate/evidence.py`, `core/db.py`; `tests/test_investigation.py::test_tools_cannot_write_and_reject_unknown_bundles` |
| T6 | **Stored XSS** from complaint text or the dispute form | Jinja2 autoescaping in every template; strict CSP `default-src 'self'` with no inline script; Markdown output escapes record text | `web/app.py`; `tests/test_web.py::test_untrusted_complaint_text_is_escaped`, `test_dispute_form_validates_and_rebuilds` |
| T7 | **Cross-site request forgery** | Posts with a foreign `Origin` or `Sec-Fetch-Site: cross-site` are refused; every form carries a per-process token | `web/app.py`; `tests/test_web.py::test_unknown_host_and_cross_site_posts_are_refused` |
| T8 | **DNS rebinding** against a loopback service | Only configured Host headers are served (loopback by default) | `TrustedHostMiddleware`; same test |
| T9 | **Data exfiltration** or calls to outside services | No external hosts, fonts or CDNs; the model endpoint must be loopback; nothing is downloaded at runtime | `investigate/agent.py`; `tests/test_offline.py`, `tests/test_web.py::test_every_response_sets_a_strict_policy_and_makes_no_external_reference`, `tests/test_agent.py::test_only_loopback_endpoints_are_allowed` |
| T10 | **Label leakage** into features, prompts or scoring | Only `simulation`, `evaluation` and the CLI may import truth code or read `evaluation_only/`; adapters reject unknown fields | `tests/test_isolation.py` (parses every import) |
| T11 | **Future-data leakage** in features | A feature row uses only records that occurred earlier and had already arrived | `ml/features.py`; `tests/test_ranking.py::test_later_or_late_records_cannot_change_an_earlier_feature_row` |
| T12 | **Malformed or hostile feed lines** | Strict typed adapters; bad lines quarantined with a reason, never guessed; conflicting re-use of a record ID refused | `ingest/`; `tests/test_ingest.py` |
| T13 | **Rewriting history** | Runs, decisions and raw records are append-only; replays are separate runs with hypothetical records marked as such; exports go to new folders | `investigate/runs.py`, `cases.py`; `tests/test_export.py::test_earlier_exports_and_runs_are_kept` |
| T14 | **Altered evidence pack** | SHA-256 per file in a manifest; `verify` reports mismatches | `playbooks/pack.py`; `tests/test_export.py::test_pack_has_every_file_and_matching_checksums` |
| T15 | **Container escape surface** | Non-root user, read-only root filesystem, `no-new-privileges`, published on loopback only | `Dockerfile`, `compose.yaml` |
| T16 | **A stale or edited learned model** reorders the queue or steers checks | Both models only advise: the scorecard changes no score or outcome, and the check-picker answers through the same contract, budget and validator as any model. Each file records the versions it was trained for, and a mismatch switches it off with a reason | `ranking/learned.py`, `investigate/policy.py`; `tests/test_learned.py::test_a_scorecard_trained_for_other_rules_or_scoring_is_not_used`, `test_learned_run_keeps_contracts_budgets_and_citations` |
| T17 | **Training leaks test cases** into a learned model | Datasets refuse the benchmark and stress seeds; folds hold out whole worlds; the stress world is generated with a profile no dataset uses | `evaluation/datasets.py`; `tests/test_learned.py::test_datasets_refuse_benchmark_and_stress_seeds` |
| T18 | **Training data leaves the machine** | Only synthetic datasets and code archives are copied, by a manual script (`training/drive.sh`) to the owner's own Drive; the app never contacts Drive or Colab, and a fine-tuned model is used only through a loopback Ollama | `training/drive.sh`; T9 controls |
| T19 | **A backtest or monitoring page changes state** | Both run detection in memory over a read of the stored records and write nothing; they use GET only | `analytics/`; `tests/test_analytics.py::test_backtest_shows_alerts_a_stricter_threshold_removes` |

## Out of scope, stated plainly

- **Authentication and authorisation.** There is no login; the app is for one analyst on one machine or a private network.
- **Tamper-proof storage.** Checksums detect accidental change; someone with write access can rewrite both a file and its manifest. There is no signature and no regulatory certification.
- **A compromised host.** Anyone who controls the machine controls the database.
- **Model supply chain.** If an operator installs a local model, its provenance is their responsibility. The app never downloads one.
