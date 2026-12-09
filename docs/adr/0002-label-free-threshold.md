# ADR-0002: Freeze the anomaly threshold without labels

**Status:** Accepted
**Date:** 2026-12-09
**Deciders:** adx69, Sarthak

## Context
Thresholds must be frozen on validation data only, and the application must never see simulation truth. Choosing a threshold with labels would mean the training path reads the truth file.

## Decision
Fit Isolation Forest on the reference period. Set the threshold to the validation-period quantile that matches a declared alert budget. Read no labels. Report the resulting precision and recall on the later test period.

Reference payments that are disputed or reversed are excluded and counted. They are not relabelled as benign.

## Options considered

| | Label-tuned | Alert-budget quantile |
|---|---|---|
| Likely test metric | Higher | Lower or equal |
| Truth isolation | Training needs the truth file | Training never needs it |
| Realism | Banks have few timely labels | Matches how review capacity is set |

## Consequences
- The same `train` command works on demo data, benchmark data and data with no truth file.
- Precision at the threshold is an outcome to report, not something tuned.
- Revisit if analyst decisions accumulate into a usable label set.
