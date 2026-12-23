# Handoff: continue on the server

Written 2026-12-12 at the end of milestone 3. Progress lives in [PLAN.md](../PLAN.md); this page covers moving machines and what the next session needs to know.

## Set up the server

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [gh](https://cli.github.com/), then sign in with an account that can read the private repo:

```bash
gh auth login
```

```bash
gh repo clone adx69/bankguard-ir && cd bankguard-ir
```

```bash
uv sync && uv run pytest -q
```

Expect 71 passing tests. Then follow the quick start in the [README](../README.md).

### Start Claude

Run `claude` in the repo folder and say:

> Read PLAN.md and docs/handoff.md, then continue with milestone 4.

## What did not move

- `var/` (database, model, generated data) is not in git. `seed` and `train` rebuild it from the same seed.
- Claude's memory on the laptop. Everything it held is in CLAUDE.md and this page.

## Check on the server first

| Item | Why |
|---|---|
| `docker --version` | Docker was missing on the laptop. The Dockerfile and Compose file still have to be written, built and run |
| `ollama --version` | Ollama was missing too. If it is there with a model, run one real smoke test with `BANKGUARD_OLLAMA_MODEL=<name>` and `investigate --agent` |
| Port 8000 free | The web app will bind to `127.0.0.1:8000`. View it from the laptop with `ssh -L 8000:127.0.0.1:8000 <server>` |

## Useful entry points for the next milestones

| Need | Use |
|---|---|
| Queue counts by stage | `pipeline.stage_counts(conn)` |
| Score breakdown and "Why not higher?" | `incidents.score_body` (JSON), `Score.why_not_higher` |
| Links and refused merges | `links` table: `status` is `joined`, `weak` or `blocked`, with reasons |
| Start, load, compare runs | `investigate.runs.start_run`, `list_runs`, `load_run` |
| Recheck citations before export | `investigate.runs.recheck(conn, run)` must return an empty list |
| Analyst decisions | `decisions` table exists; nothing writes to it yet |
| Ranking without the model | `ranking.score.priority(ctx, use_ml=False)` |
| All-evidence reference run | `Investigation(..., exhaustive=True, limits=Limits(bundles=5, tool_calls=20, ...))` |
| 200 held-out cases | `bankguard seed --profile benchmark`; truth is in `evaluation_only/truth.json` |
| Learned scorecard and check-picker | `ranking.learned.load()`, `investigate.policy.load()`; each returns the model or the reason it is unavailable |
| Retrain after a version bump | `bankguard dataset`, then `train-ranker` and `train-planner` ([training](training.md)) |
| Colab fine-tune | `training/drive.sh` (rclone remote `gdrive-simplyadx`, folder `Projects/BankGuard-IR`) and `training/colab_planner_lora.ipynb` |

## Things that are easy to get wrong

- Complaint text in the demo contains a script tag and a prompt injection on purpose. The interface must escape it.
- `evaluation_only/` may be read only by `bankguard.evaluation` and the CLI. `tests/test_isolation.py` enforces this.
- The coerced enrolment scenario is meant to fail. Report it; do not tune contracts to the simulator.
- Benchmark labels are fixed before random record loss, so a sensible abstention can still count as a miss. State this next to the numbers.
- A 30-case check on the `small` profile was used to look for bugs. It is not a benchmark result and should not be quoted as one.
- Bumping the rules, scoring or contracts version switches the learned models off until they are retrained. That is intended: rebuild the dataset rather than editing the JSON files.
- The learned scorecard's near-perfect held-out score describes the simulator. Quote it next to the stress-test result and the caveat.

## Browser check (added at milestone 4)

The server has no system browser and no sudo, so the check runs Chromium from the Playwright image against a local demo server:

```bash
uv run bankguard --home /tmp/bg seed && uv run bankguard --home /tmp/bg train
BANKGUARD_PORT=8765 uv run bankguard --home /tmp/bg demo &
docker run --rm --network host -v $PWD/scripts:/s:ro -v /tmp/bg-out:/out --user $(id -u):$(id -g) -e HOME=/tmp \
  mcr.microsoft.com/playwright/python:v1.66.1-noble \
  sh -c "pip install -q --user playwright==1.66.1; python /s/browser_check.py http://127.0.0.1:8765 /out"
```

Add `-e BROWSER=firefox` or `-e BROWSER=webkit` to the `docker run` line to use those engines; the image ships all three.

It writes screenshots and `browser-check.json` (every request, and any that left the origin) to the output folder.
