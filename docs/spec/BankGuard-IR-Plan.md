# BankGuard-IR | Project plan

**Can a bounded AI investigator distinguish a suspicious account session from a legitimate payment while showing an analyst exactly what remains unknown?**

Build an offline analyst workbench for suspected account takeover linked to disputed payments.

## The two-minute demo

1. Open a synthetic bank’s incident queue. Show how many raw events, alerts, unique alerts and cases the current run actually produced. Click the highest-priority case.
2. A customer disputes a ₹49,999 payment at 02:13. An unusual login and new device preceded it. Inspect the timeline and click the edge linking the session to the payment. The analyst can see the exact join keys and event IDs.
3. Ask “Could this be a legitimate device change?” Run the investigation. Watch the investigator choose evidence checks. Open the resulting findings, sources and unresolved questions.
4. Replay the same case with one record changed. A customer confirmation tied to the exact payment now conflicts with the dispute. The system must flag the contradiction for review. Remove the record entirely and it must acknowledge uncertainty. A missing record never proves fraud.
5. Turn off the local model and replay. The rules, ranking, evidence links and review workflow still work. Compare results and export a cited report.

## What changes from the presentation

| Deck idea | First release decision | What to demonstrate |
|---|---|---|
| Slides 3–5, universal ingestion | Three documented event adapters and one dispute form | Bad rows are quarantined and duplicates traceable |
| Slide 6, graph correlation | Time-bounded links with explicit join reasons | A shared office IP cannot merge two unrelated cases |
| Slides 6, 10–11, behaviour and scoring | Prior-only baselines, Isolation Forest and transparent priority points | Show each contribution and “Why not higher?” |
| Slides 7–8, bounded hypothesis testing | One investigator, two evidence bundles, three model calls maximum | Show what changed after each check |
| Slide 9, playbooks | Approved local response templates with validated references | Each suggested action links to a finding and original event |
| Slides 12–16, deployment and benchmarks | One CPU-friendly app and a measured benchmark | The model can fail without losing the case |

Keep the deck’s 350 alerts to 3 incidents and latency figures as hypotheses. Aggressively merging unrelated alerts can make compression look great. Publish merge errors alongside compression. A priority score is not a calibrated probability. Offline operation alone does not establish regulatory compliance.

## Build order for one developer

These are planning estimates. Finish each acceptance check before adding scope.

| Sessions | Work | Exit check |
|---|---|---|
| 1–2 | Seed data, typed records, SQLite, minimal incident view | Replaying one fixture twice yields the same event IDs and one case |
| 3–4 | Deduplication, graph, analyst queue and evidence drawer | Two people behind one IP remain separate and every edge explains itself |
| 5–6 | Behaviour features, ML training, score breakdown | A new user gets an explicit cold-start state. Future events cannot change an earlier score |
| 7–8 | Evidence contracts, deterministic fallback, local model and reports | Valid, contradictory and insufficient cases all produce reviewable outputs within budget |
| 9–10 | Evaluation, failure tests, packaging and demo recording | A clean checkout runs the demo without a model key and reproduces the benchmark |

**If the application is imminent**, finish a single replayable case, the deterministic investigation and the with/without-evidence comparison first. Label the local agent as planned until you have run it. Add the ML comparison before describing the project as trained ML work.

## The experiment worth putting on your resume

Keep the event corpus, scorer, evidence tools and output format fixed. Compare fixed rules against a model choosing checks under the same limits. Add an all-evidence reference run separately to diagnose missed evidence. Compare rules-only ranking against ranking with behavioural ML as a separate experiment.

- Measure incident grouping with pairwise precision and recall on unique alerts. Report false merges, missed links and singleton counts.
- Measure ranking with PR-AUC and recall at a fixed review capacity. Use a later, untouched time period and report the positive rate.
- Measure investigation quality with per-class recall, macro F1, unsupported findings, contradiction handling, evidence checks, fallback frequency and p50/p95 time. Show failures, including cases where rules win.
- Use hand-reviewed paired cases alongside generated data. Keep labels and scenario identifiers outside the model’s inputs. Synthetic results establish behaviour in the simulator only.

## Portfolio package

Publish a README with a 90-second walkthrough, architecture diagram, reproducible commands, sample evidence pack, measured results and three failure analyses. Include the hardware and model used. Keep the default app private and local. For a public portfolio, share a recording or isolated read-only synthetic replay.

Defer Elasticsearch, full Sigma coverage, GNNs, multi-agent debate, regulatory reporting and integrations with live payment or security systems. Add one only when a measured limitation justifies it.
