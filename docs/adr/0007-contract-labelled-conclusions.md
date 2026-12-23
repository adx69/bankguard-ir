# ADR-0007: Teach conclusions from the contract, and show each finding's role in the prompt

**Status:** Accepted
**Date:** 2026-12-23
**Deciders:** adx69, Sarthak

## Context
The first Colab fine-tune (`planner-qwen05-r16-e1`, dataset 1.0.0) matched the oracle on every held-out
conclusion. On the demo world, two of six live runs fell back because its conclusion disagreed with the
contract. Both runs had the same findings: a customer approval and a weak (SMS-only) enrolment. That set never
appeared in training. Conclusions came only from oracle replays, and the benchmark-profile worlds reach just
19 finding sets, so the model memorised 19 answers. The held-out worlds produced the same 19 sets, so the test
could not reveal this.

## Decision
- **Label every reachable finding set from the contract.** The conclusion is a fixed function of the findings,
  so `evaluation/grid.py` lists every set a run can hold: one dispute reason, then up to two checks, without two
  readings of one record (approved and denied, strong and weak enrolment, one and two settlements, an unseen
  and a known device). That is 328 sets. Each is labelled with `settle`, the same contract code the engine and
  the tree use, and placed in a context (dispute reason and alerts) borrowed from a real replay.
- **Hold out unseen sets to measure them.** About one in seven sets that never occur in the worlds is marked
  `holdout` by a hash of the set. The notebook never trains on them and reports `Conclude_unseen_sets`.
- **Show each finding's role in the prompt.** Each finding now lists the explanations it supports and
  contradicts. The system prompt states the rule: name the one explanation whose every need has a finding and
  that no finding contradicts; otherwise the outcome is inconclusive. Both are codes already in the contract.
  No new text enters the prompt.
- **One payload builder.** `prompt_payload` builds the payload for live runs and for every training example,
  and a test compares a generated payload with a live one.

## Consequences
- The prompt changed, so dataset version 1.1.0 replaces 1.0.0 and a model fine-tuned on 1.0.0 no longer
  matches the app. The tree and the scorecard are unaffected: the tree reads only stage, reason, alerts,
  finding names and open checks, and the scorecard reads `incidents.csv`.
- Training is longer by about 1,100 examples.
- The contract still decides every outcome. A model that still gets a set wrong is overruled and falls back,
  as before; the change only makes that rarer.
