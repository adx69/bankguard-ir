# ADR-0003: One SQLite file and server-rendered pages

**Status:** Accepted
**Date:** 2026-12-09
**Deciders:** adx69, Sarthak

## Context
One analyst, one machine, tens of thousands of events, no runtime network. The CLI and UI must agree.

## Decision
Store everything in one SQLite file in WAL mode. Render HTML with Jinja2 and small local JavaScript. Derived tables (alerts, links, incidents, scores) are rebuilt from events; runs, decisions and replay records are append-only.

## Trade-offs
Postgres and a separate frontend would allow several concurrent analysts, and would add a service, a build step and an offline-install problem that v1 does not need. A full rebuild after each import is simpler to reason about than incremental updates and is fast enough at this size; the benchmark records how long it takes.

## Consequences
- Easier: backup is a file copy, evidence queries can open the file read-only.
- Harder: multi-analyst use. Revisit if that is needed.
- Incident IDs must survive a rebuild, so a rebuilt incident keeps the ID of the earlier incident it overlaps most.
