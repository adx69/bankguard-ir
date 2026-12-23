# Testing

```bash
uv run pytest -q          # about 30 s on 4 CPUs, in parallel
uv run ruff check src tests
```

CI (`.github/workflows/ci.yml`) runs lint, the tests with coverage, and a container smoke test (build, start, wait for health, check the queue and the host guard) on every push to `main` and every pull request.

## What the suite covers

| Spec requirement | Where |
|---|---|
| Idempotent import, quarantine with reasons, raw records kept | `tests/test_ingest.py`, `tests/test_isolation.py` |
| Truth never imported or read by the app; labels cannot enter inputs | `tests/test_isolation.py` |
| Shared IPs, adjacent windows, delayed arrivals, duplicate imports | `tests/test_correlation.py` |
| Future-data leakage (a later record cannot change an earlier feature row) | `tests/test_ranking.py` |
| Score reconciliation (factors and deductions add up to the total) | `tests/test_ranking.py` |
| Valid, contradictory and insufficient evidence; replay keeps both runs | `tests/test_investigation.py`, `tests/test_cli.py` |
| Invalid bundle IDs, fabricated citations, missing model, timeout, budget exhaustion (labelled fake models) | `tests/test_agent.py`, `tests/test_investigation.py` |
| Malicious text in logs: escaped in the UI, never in a prompt | `tests/test_web.py`, `tests/test_agent.py` |
| Queue stage counts, filters, sorting, workspace sections, empty and error states | `tests/test_web.py` |
| Unknown Host refused, cross-site posts refused, form token, strict CSP, no external references | `tests/test_web.py` |
| Dispute form validation, raw record kept, queue rebuilt | `tests/test_web.py` |
| Export integrity: files, checksums, tamper detected, links checked, fabricated citation blocks export, earlier exports kept | `tests/test_export.py` |
| Offline: seed, train, investigate, fallback, export and web with every socket connection refused | `tests/test_offline.py` |
| 12+ hand-authored cases in matched pairs; only documented limitations miss | `tests/test_evaluation.py` |
| Benchmark output: shape, unavailable stays null, counts add up; learned columns scored on the same incidents; stress test wiring | `tests/test_evaluation.py` |
| Payee fan-in is prior-only, needs arrived records, never joins two customers; rings separate a mule from a new shop; an address is context only | `tests/test_network.py` |
| Learned models: shipped files match the configuration, stale files switch off, contributions add up, the tree never opens a closed check, a learned run keeps contracts, budgets and citations, datasets refuse held-out seeds | `tests/test_learned.py` |
| Contract-labelled conclusions: every reachable finding set, no two readings of one record, sets seen in the worlds never held out, generated prompts identical to a live run's | `tests/test_grid.py` |
| PSI and its bands, backtest bounds and types, a backtest saves nothing, summaries match the tables, chart geometry (bar cap, stacking, axis steps) | `tests/test_analytics.py` |
| Learned risk is labelled as a second opinion; the learned check-picker runs from the workspace; analytics, monitoring and backtest pages | `tests/test_web.py` |

## Browser check

`scripts/browser_check.py` drives the main flow in a real browser using only the keyboard: Chromium by default, or Firefox or WebKit with `BROWSER=firefox` or `BROWSER=webkit`. It covers the skip link, opening the top disputed incident, a deterministic run, a replay with the confirmation set to approved, the comparison, an analyst decision, the evidence pack download and the benchmark page. It then reaches the network, analytics, monitoring and backtest pages from the navigation, changes the analytics range, opens a chart's table view, and runs a backtest with a changed threshold. It records every request and fails if any leaves the app's origin or if the console logs an error. On every page it also checks the DOM for accessibility: each control has an accessible name, there is one `h1`, a `main` landmark and a page language, and every chart is labelled. That is not a screen-reader test. Screenshots are taken in Chromium only, because WebKit's screenshot code injects a stylesheet that the app's CSP refuses and logs. It needs Playwright, so it is not part of `pytest`. See [handoff.md](handoff.md#browser-check-added-at-milestone-4) for running it from the Playwright Docker image.

Last result (2026-12-23, server): all 12 steps passed in Chromium, Firefox and WebKit, 49 requests each, none outside the origin, no console errors, and no accessibility problems on 11 pages.

## Docker check

```bash
docker compose up -d --build
curl -s 127.0.0.1:8000/healthz
docker compose restart && curl -s 127.0.0.1:8000/healthz
docker compose down -v   # removes the test container and volume
```

Docker on the server is for tests only; running it as a service is optional and described in [deployment.md](deployment.md). Always finish with `down -v`.

Last result (2026-12-16, server, Docker 29.10.1): the image built. The first start seeded and trained, the container became healthy in about 20 s, and an unknown Host header got 400. An investigation and an export inside the read-only container succeeded, and the run was still there after a restart without reseeding.

## Not tested

- A real local model. Ollama was not installed on either build machine.
- Browsers other than Chromium, and screen readers.
