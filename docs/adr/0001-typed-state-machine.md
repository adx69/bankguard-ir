# ADR-0001: Explicit typed state machine instead of LangGraph

**Status:** Accepted
**Date:** 2026-12-09
**Deciders:** adx69, Sarthak

## Context
The spec prefers LangGraph "if practical, otherwise implement an explicit typed state machine". The workflow has seven states, one optional loop and hard limits on calls, tools and time that must hold across retries and fallback. The app must run offline without telemetry.

## Decision
Write the state machine in plain Python with Pydantic types.

## Options considered

| | LangGraph | Plain state machine |
|---|---|---|
| Fit | Built for long, branching, resumable graphs | Seven states, one loop |
| Budget control | Has to be threaded through graph state | One `Budget` object checked at each call |
| Dependencies | Adds langchain-core and a LangSmith client | None |
| Offline proof | Tracing must be shown to be off | Nothing to turn off |
| Testing | Needs framework fixtures | Fake clock and fake model passed as arguments |

## Consequences
- Easier: auditing limits, blocking network in tests, CPU-only install.
- Harder: durable resume or parallel branches would have to be built.
- Revisit if investigations need to pause for human input mid-run.
