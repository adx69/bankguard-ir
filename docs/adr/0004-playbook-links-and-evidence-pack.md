# ADR-0004: Playbook steps come from policy text, and the pack is checked before export

**Status:** Accepted
**Date:** 2026-12-14
**Deciders:** adx69, Sarthak

## Context
The spec asks that every suggested step link to a policy section and a finding, every finding to original event IDs, and that unknowns say what was checked. It also asks for a manifest with checksums, without claiming tamper-proof storage.

## Decision
- Policies are one versioned TOML file in the package (`policy-1.0.0`). A section is retrieved by the run's outcome and the predicates of its findings. A step is suggested only when a finding of one of its listed predicates exists, and its text is copied from the policy, never generated.
- Two step kinds are not tied to one predicate. A contradiction step links to both conflicting findings. A missing-evidence step links to the dispute finding and lists each unknown with the queries that were run and how many records they returned. If a dispute has no finding of its own (for example a reason no predicate covers), that step links to the unknowns alone.
- Before export, `playbook.check_links` and the run's citation recheck must both return nothing; otherwise the export is refused and the reasons are shown. Steps whose text or section is not in the loaded policy are refused.
- Markdown comes from one approved Jinja2 template. Values that may come from records pass through a filter that escapes Markdown and HTML.
- Each export is a new folder and zip named by run and time; earlier exports and runs stay. The manifest lists SHA-256 checksums, which detect accidental change. It says so, and says the pack is not tamper-proof.

## Trade-offs
Fixed policy text is less fluent than generated advice, and it cannot cover a case the authors did not foresee; such a run gets fewer steps, not invented ones. Checksums without a signature cannot show who changed a file.

## Consequences
- A finding that a policy step names cannot reach the pack unless the validator accepted it.
- Changing policy text requires a version bump, and old packs keep the version they were drafted under.
