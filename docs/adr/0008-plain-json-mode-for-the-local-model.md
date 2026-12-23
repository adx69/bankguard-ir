# ADR-0008: Ask the local model for plain JSON and validate it in the app

**Status:** Accepted
**Date:** 2026-12-23
**Deciders:** adx69, Sarthak

## Context
The Ollama client sent each reply's JSON schema as the `format`, so decoding was constrained to the schema.
Ollama turns the schema into a grammar with the keys in alphabetical order. The fine-tuned check-picker was
trained to write `{"hypothesis_id": ..., "bundle_id": ...}` and `{"outcome": ..., "finding_ids": ...}`. The
grammar forced `bundle_id` and `finding_ids` first. In the first full benchmark the model then opened customer
confirmation first in all 200 cases, and its macro F1 fell far below the fixed order's. On 45 held-out decisions
it matched the oracle 35 times with the schema and 45 times in plain JSON mode.

## Decision
- The client sends `"format": "json"`. Decoding still produces JSON, in the key order the model learned.
- The schema is enforced after decoding, as before: `ask` validates the reply with the Pydantic model, extra keys
  are refused, and IDs must come from the listed options. Any other reply is an `invalid_response` failure and
  the run falls back to the deterministic checks.

## Consequences
- The rerun benchmark is the one reported. Both runs are described in the failure analysis.
- A model that was not trained on these prompts may produce wrong keys more often. It is refused and falls back,
  so the result is a slower run, never an unchecked answer.
