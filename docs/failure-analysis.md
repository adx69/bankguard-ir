# Failure analysis

Figures are in [benchmarks/results/benchmark.md](../benchmarks/results/benchmark.md). This page explains each class of miss found in that run and in the hand-authored cases. It does not repeat the numbers, so it stays true when the benchmark is rerun with the same seed.

The contracts and simulator were **not** tuned after these misses were found.

## Investigation

### Coerced enrolment (expected miss)
Scenario `takeover_coerced_enrolment` and hand-authored case `coerced-enrolment`. The attacker persuades the customer to approve the new device from their old phone and to approve the payment. Every record then says the customer acted: a strong enrolment in the session and an approval of this exact payment. The contract for *legitimate device change* is met and *unauthorized use* is contradicted, so the system concludes a legitimate device change.
**Why it is not fixed:** nothing in the four feeds distinguishes coercion from consent. Detecting it needs evidence the bank does not have here, such as call-centre records or the customer's account of a scam call. Weakening the contract to catch this case would turn every real device change into an abstention.

### Deciding record lost before investigation
Scenarios `takeover_new_device` and `device_change`. The simulator drops about 4% of confirmation and enrolment records at random, after the expected outcome is fixed.
- When a takeover's denial is lost, *unauthorized use* lacks its independent second record. The run abstains with *independent denial: no record*. The takeover misses of this kind in the benchmark all show that unknown.
- When a device change loses its enrolment or approval record, *legitimate device change* lacks a slot. The run abstains and names the missing enrolment or approval.
These abstentions are what the contracts are meant to do: a missing record is never evidence. They are counted as misses because labels are fixed before loss. A reviewer who wants to separate them can filter the `rows` in `benchmark.json` by unknown reason `no_record`.

### Deciding record in an unopened bundle
Hand-authored case `related-other-dispute`. The only independent sign is another customer's dispute on the same device, which only the *related accounts* bundle returns. A run may open two bundles. The bundle chooser ranks *customer confirmation* and *session history* higher, because each can fill more of the missing evidence, so the run ends inconclusive with *independent denial* as an unknown, and its query log shows that the related accounts bundle was never opened.
**Trade-off:** raising the bundle limit would catch this, at the cost of more queries for every case. The limit is part of the spec, and the run's own output says what it did not check.

### Cases the system gets right but that look like misses elsewhere
`confirmation_conflict`, `confirmation_missing`, `confirmation_other_payment`, `repeated_log_line`, `order_reference_missing` and `forgotten_purchase` are expected to be inconclusive and are. A confirmation for a different payment is never accepted for this one, and repeated log lines for one payment are not a double charge.

## Grouping

Every incident that mixes simulated activities still holds one customer: no incident mixes customers. The mixes are of two kinds:
- **Repeat collapse across sessions.** The same rule firing for the same customer on two different ordinary sessions inside the collapse window (most often *login at an unusual hour*) becomes one unique alert. This is intended: an analyst sees one repeated alert, not two. It costs pairwise precision because the simulator treats each session as its own activity.
- **An ordinary alert joined to a case.** An unusual-hour login on an ordinary session ended up in the same customer's later double-settlement case. Same person, different activity; the incident's *Links considered* table shows the reasons for the join.

## Ranking

- **Undisputed incidents only.** The declared capacity (10 incidents per test day) is larger than the number of silent takeovers in the test period, so recall at capacity is close to its maximum for both scorers there. PR-AUC is the more informative figure for that row, and precision at capacity is low by construction.
- **Rules plus model vs rules alone.** The anomaly factor is capped and loses the share already counted by behavioural rules, so the model can reorder incidents but cannot dominate the score. Look-alike behaviour (night purchases, travel, device upgrades) is meant to score high on anomaly without being wrongdoing; the score labels anomaly as unusual behaviour, never as proof.

## Learned models

Numbers for this section are in [benchmark.md](../benchmarks/results/benchmark.md); none are copied here.

- **Why the scorecard scores almost perfectly.** It was trained with labels on eight other worlds from the same
  simulator, so it learns the simulator's habits: new devices, failed-login bursts, night hours, larger
  amounts. The points score was never fitted to labels. The gap measures how learnable the simulator is, not
  how much better a learned model would be on real data.
- **The stress world.** When attackers use the customer's own address, rarely fail logins, act in daytime and
  send usual amounts, the points score loses more than the scorecard. The scorecard still has the new-device and
  session signals, which the stress profile leaves in place. A real attacker who also used the customer's own
  device would defeat both.
- **The check-picker.** The oracle bound sits close to the fixed order, so the tree's gains are small: it cites
  more supporting records, at the cost of a few more abstentions. On the stress world it does slightly worse than
  the fixed order. Its choices were learned from worlds where attackers behave differently, and the oracle
  labels do not carry over. The fixed order stays the default for that reason.

## Local model

The fine-tuned `planner-qwen05-r16-e2` has run the full benchmark on the 4-CPU server through Ollama. Its figures are in [benchmark.md](../benchmarks/results/benchmark.md). It matches the fixed order on outcomes and cites more supporting records, at about 10 s per run instead of milliseconds.

- **Schema-constrained decoding broke the model's choices.** The first full run scored far below the fixed order: the model opened customer confirmation first in all 200 cases and never opened payment lifecycle, so 33 processing errors became inconclusive. The model was not at fault. Ollama turns a JSON schema into a grammar with the keys in alphabetical order, which forced it to write `bundle_id` before `hypothesis_id`, the reverse of its training, so it picked a check before naming what it was testing. In plain JSON mode it matched the oracle on 45 of 45 held-out decisions, against 35 with the schema. The client now asks for plain JSON and validates the reply against the schema itself ([ADR-0008](adr/0008-plain-json-mode-for-the-local-model.md)). The rerun is the one reported.

- **The first fine-tune memorised its conclusions.** `planner-qwen05-r16-e1` scored 100% on held-out worlds but
  failed two of six live demo cases. Both had a customer approval and a weak (SMS-only) enrolment, which rule out
  one explanation each, so the contract said inconclusive. The model said legitimate device change. Its training
  conclusions came only from oracle replays, which cover 19 finding sets, and the held-out worlds produced the
  same 19, so the test could not see the gap. The contract overruled the model and the deterministic checks
  finished both runs, as designed. Dataset 1.1.0 labels all 328 reachable sets from the contract, holds some out
  to measure unseen sets, and puts each finding's supported and contradicted explanations in the prompt
  ([ADR-0007](adr/0007-contract-labelled-conclusions.md)). The retrained `e2` matched the contract on all 11
  demo incidents and on 89.2% of the held-out unseen sets. The sets it still misses are mostly ones where a
  device seen before appears alongside other session or related-account findings. Any miss is still overruled
  by the contract.
- **Time on a small CPU.** On the shared 4-CPU server a model call takes 1 to 11 s, depending on load. At the
  first 8 s per-call limit, up to half the runs fell back on a slow spell. At 12 s (`contracts-1.0.1`), 1 run
  in 22 did. Runs that pass the limit fall back to the deterministic checks, and no run passes 30 s. In the full benchmark none of the 200 runs fell back.

The fake adapters used in tests cover invalid IDs, fabricated citations, timeouts, a missing model and budget exhaustion; their outputs are labelled fake wherever they appear.
