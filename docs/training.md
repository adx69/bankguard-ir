# Training the learned models

Two models learn from labelled synthetic worlds. Neither one is used to decide anything.

| Model | What it does | Where it trains | File |
|---|---|---|---|
| Learned scorecard | Gives a second-opinion risk for each incident, with per-feature contributions | CPU, seconds | `src/bankguard/config/models/ranker.json` |
| Learned check-picker (tree) | Chooses which checks to open; the contracts still decide the outcome | CPU, seconds | `src/bankguard/config/models/planner-tree.json` |
| Fine-tuned small LLM (optional) | Plays the same role as the tree, through the local-model adapter | Colab GPU, 40–60 min | Drive `50_models/finetuned/<run>/` |

Both JSON files record the versions they were trained for: rules, scoring, contracts and generator. When a
version changes, the app stops using the file and says why. Retrain the file; never edit it by hand.

## 1. Build a dataset on the CPU

```bash
uv run bankguard dataset --seeds 1001-1008 --workers 2     # about 13 min on 4 shared CPUs
```

Each worker holds one world in memory, about as much as one benchmark run, so `--workers 1` halves the peak.
Each seed is a separate simulated bank, built with the `benchmark` profile. The benchmark seed and the stress
seed in `config/evaluation.toml` are refused, so the training data never contains a test case. Output goes to
`var/datasets/<dataset>-<profile>-<seeds>/`:

- `incidents.csv`: one row per validation or test incident, with its label and the scorecard features.
- `planner.jsonl`: oracle decisions. For each disputed case every short check sequence is tried, and the
  one that reaches the expected outcome while citing the most supporting records is kept. Ties go to the
  fixed order. Each decision is stored as the system prompt and payload the app sends, plus the reply.
  After the replays come contract-labelled conclusions: every set of findings a run can reach (328 sets, from
  one dispute reason and up to two checks), each labelled by the same contract code the engine uses. The worlds
  alone produce only 19 sets. About one in seven sets that never occur in the worlds is marked `holdout`, and
  the notebook never trains on those.
- `cases.jsonl` and `manifest.json`: per-case metadata, versions and SHA-256 checksums.

## 2. Train on the CPU

```bash
uv run bankguard train-ranker      # logistic scorecard; reports PR-AUC by world-held-out folds
uv run bankguard train-planner     # decision tree, depth 8; reports agreement with the oracle
```

Every cross-validation fold holds out whole seeds. The GBDT that the benchmark reports is a reference only:
it is fitted at benchmark time from the same dataset and is never shipped.

## 3. Optional: fine-tune a small model on Colab

The Drive remote is configured in rclone. Change it with `BANKGUARD_DRIVE_REMOTE`.

```bash
training/drive.sh tree                 # Projects/BankGuard-IR/{00_admin,…,90_archive}, safe to repeat
training/drive.sh push-data            # newest dataset → 20_data/synthetic/
training/drive.sh push-code            # git archive HEAD → 10_code/, notebook → 30_notebooks/
```

1. Open `30_notebooks/colab_planner_lora.ipynb` in Colab.
2. Choose a T4 GPU runtime, then run all cells.
3. The notebook saves a checkpoint to `40_experiments/<run>/` every 100 steps. If Colab disconnects, run
   it again and training resumes from the last checkpoint.

Outputs:

- `60_results/<run>/choice_eval.json`: valid-reply and oracle-agreement rates on held-out seeds, beside the
  fixed order's rate, and `Conclude_unseen_sets`: conclusions on the held-out finding sets, with any misses
  listed by set.
- `50_models/finetuned/<run>/`: `model.gguf` (q8_0), `Modelfile` and `card.json`.

## 4. Check the fine-tuned model's speed on this CPU

The app's 30-second budget covers a whole run, including three model calls. Each call may take up to 12 s
(`model_call_timeout_seconds` in `config/contracts.toml`, raised from 8 s in `contracts-1.0.1`), and 5 s of the
30 are kept for the fallback, so no run lasts longer. Measure on the real machine before you enable the model:

```bash
training/drive.sh pull-model <run>
docker run -d --rm --name bankguard-ollama-test -p 127.0.0.1:11434:11434 \
  -v "$PWD/var/models/<run>:/models:ro" ollama/ollama
docker exec bankguard-ollama-test sh -c 'cd /models && ollama create bankguard-planner -f Modelfile'
BANKGUARD_OLLAMA_MODEL=bankguard-planner uv run bankguard investigate <inc_id> --agent --json | jq '.mode_actual, .mode_reason, .trace[-1].at_ms'
docker stop bankguard-ollama-test      # test only: nothing stays running
```

If runs fall back because of time, the model is too slow for this CPU. The deterministic and tree modes
still work, and the benchmark records fallbacks apart from true agent runs.

First run on the 4-CPU server with no GPU (`planner-qwen05-r16-e1`, six disputed incidents): loading the
model took 5.7 s and each investigation 7.7-13.4 s. Three finished as agent runs. One fell back on the 8 s
per-call limit, and two because the model's conclusion disagreed with the evidence contract. A spot check,
not a benchmark.

Both disagreements had the same findings: the customer approved the payment, but the device was enrolled with
only an SMS code. Each finding rules out one explanation, so the contract says inconclusive; the model said
legitimate device change. That set never appeared in dataset 1.0.0, whose conclusions came only from oracle
replays (19 sets). The model had memorised those sets and copied the nearest one. Dataset 1.1.0 adds the
contract-labelled conclusions above and gives each finding in the prompt the explanations it supports and
contradicts. The prompt changed, so a model fine-tuned on 1.0.0 (`planner-qwen05-r16-e1`) no longer matches
the app: train `planner-qwen05-r16-e2` from 1.1.0.

`planner-qwen05-r16-e2` (dataset 1.1.0, T4, 26 min of training; `var/colab-results/planner-qwen05-r16-e2/`):
every reply was valid. A conclusion counts as a match only when both its outcome and its cited findings equal
the contract's. It matched on 98.6% of held-out-world conclusions and on 89.2% of the 45 finding sets it never
saw (8 sets missed, listed in `choice_eval.json`). Check choices were as before: 100% for the first check,
92.4% for the second (fixed order 90.8%). On the same 11 demo incidents, with the time limits lifted, all 11
conclusions matched the contract, including the two that `e1` got wrong. With the real limits, 9 finished as
agent runs and 2 fell back because a first call passed the 8 s limit. The conclusion call took 5.3 s at the
median and 7.9 s at most, so on this CPU the 8 s per-call limit is tight.

`contracts-1.0.1` raised the per-call limit to 12 s. Two more passes over the same 11 incidents (22 runs) gave
21 agent runs and 1 fallback, where a conclusion call passed 12 s. Every conclusion matched the contract. The
server was slower during these passes: 10 of the 22 runs had a call over 8 s, so the old limit would have sent
about half of them to the fallback. The longest run took 23.7 s of its 30 s.

The full benchmark with `e2` then ran on the same server. The first attempt scored far below the fixed order
because the client passed Ollama a JSON schema, and Ollama's grammar puts the keys in alphabetical order. That
made the model write the check before the explanation, the reverse of its training. With plain JSON mode and the
app's own validation ([ADR-0008](adr/0008-plain-json-mode-for-the-local-model.md)), all 200 runs were true agent
runs with no fallbacks, and the outcomes matched the fixed order's. The figures are in
[benchmark.md](../benchmarks/results/benchmark.md). The Colab scores are kept in `benchmarks/results/colab/`.

## What to expect

The fixed check order is already close to the oracle. On the training worlds it reaches the expected outcome
in 1976 of 2080 cases, while the best possible choice reaches 1986. A check-picker can gain about half a
percent in accuracy. The larger gains are in citing more supporting records and in opening fewer checks.
The benchmark reports what it actually finds, including any losses.
