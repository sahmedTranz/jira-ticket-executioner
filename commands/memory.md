---
description: Inspect and manage the memory layer — list pending entries, promote or archive them, and view current memory state. Use after the pipeline has run to do the second-look review of what the memory-keeper wrote.
---

# Memory

Manage the persistent memory layer the pipeline reads from at intake and writes to at the end of every run.

## Usage

```
/memory list [--layer=episodic|semantic|all] [--pending|--active|--archive]
/memory show <entry-id>
/memory promote <entry-id>
/memory archive <entry-id>
/memory diff <entry-id>           # compare a _pending update against its current active entry
/memory decay                      # run the decay sweep manually
```

## What This Command Does

It is the governance interface for the memory layer described in `skills/memory-governance/SKILL.md`. The orchestrator and specialists never call these operations themselves — promotion and archival are deliberate, human-supervised actions.

## Sub-commands

### `/memory list`

Shows entries in a compact table.

```
/memory list --pending
```

```
ID                                  Layer    Kind     Area              Confidence  Created
auth--session-null-default-ttl      episodic gotcha   src/auth/         medium      2026-05-19
billing--stripe-webhook-idempotency episodic pattern  src/billing/      high        2026-05-17
auth-requires-security-reviewer     semantic n/a      src/auth/         strengthen  2026-05-19
```

Default scope is `--pending --layer=all`. Use `--active` to see what is currently load-bearing.

### `/memory show <entry-id>`

Prints the full YAML of an entry, including the `basis` audit trail for semantic rules.

### `/memory promote <entry-id>`

Moves a pending entry to active. For episodic, the file moves from `memory/episodic/_pending/` to `memory/episodic/`. For semantic, similar.

For a semantic `strengthen` operation pending in `_pending/`, this resolves the operation against the active rule and updates the active rule's `basis` list.

This command is non-destructive in the sense that promotion is reversible (you can `archive` later), but it changes what future runs load. Promote only after reading the entry's `summary` and at least one piece of `evidence`.

### `/memory archive <entry-id>`

Moves an entry to `memory/episodic/_archive/` (or the semantic equivalent). Archived entries do not load into context. Archival is the right move when:

- An entry no longer applies (the area was refactored).
- An entry has decayed to `low` confidence with no recent references.
- A pattern has been contradicted by multiple newer runs.

### `/memory diff <entry-id>`

For a pending entry that is an update (`strengthen`, `weaken`) to an existing active entry, this shows the proposed change. Use before `promote` on update operations.

### `/memory decay`

Runs the decay sweep described in `skills/memory-governance/SKILL.md`:

1. Drops `confidence` one step on episodic entries with `last_referenced > 90 days ago`.
2. Moves to `_archive/` any entry with `confidence: low` and `last_referenced > 120 days ago`.
3. Drops `strength` one step on semantic rules with `last_updated > 180 days ago`.

The sweep is idempotent — running it twice in a day does the same work as running it once. You can schedule it (e.g. nightly) or run it ad-hoc.

## When to Use This Command

After every run, **briefly**:

- Look at what landed in `_pending/`. Most runs add 0–1 entries, so this is fast.
- Promote anything obviously correct. Archive anything obviously noise.
- Leave the unclear ones for later — they don't load into future runs while they're in `_pending/`, so the cost of waiting is low.

Periodically (weekly is fine):

- Run `/memory decay` if you don't have it scheduled.
- Browse `--active` to spot rules that have not been touched in a long time.

## Anti-patterns

- **Promoting everything.** If you promote without reading, the layer fills with noise and starts producing bad planner context. The whole point of governance is the second look.
- **Archiving aggressively.** A `low`-confidence entry that has been referenced even once recently is doing work. Let the decay sweep handle archival; don't pre-empt it.
- **Editing entries directly in the filesystem.** Use `promote` / `archive` so the operation is logged. Hand-editing breaks the audit trail.
- **Skipping `decay`.** Without decay, the layer becomes append-only and the planner's intake context grows until everything is slow and noisy. Run it.

## Output Examples

### After a clean ticket, listing pending:

```
$ /memory list --pending

Layer: episodic
ID                                  Kind     Area              Confidence  Created
auth--session-null-default-ttl      gotcha   src/auth/         medium      2026-05-20

Layer: semantic
(no pending operations)
```

One entry. Likely worth promoting after a quick read.

### After a busy week:

```
$ /memory list --pending --layer=episodic

ID                                       Kind     Area          Confidence  Created
auth--session-null-default-ttl           gotcha   src/auth/     medium      2026-05-20
billing--stripe-webhook-idempotency      pattern  src/billing/  medium      2026-05-19
billing--refund-edge-case                gotcha   src/billing/  low         2026-05-18
search--debounce-200ms                   pattern  src/search/   medium      2026-05-17
auth--redirect-loop-on-expired-csrf      gotcha   src/auth/     high        2026-05-15
```

Five entries, two areas, mixed confidence. Spend ~3 minutes reading and promote what looks real. The `low` confidence entry is a candidate to leave in `_pending/` and re-check after the next run touches that area.

## Related

- **Skill:** `skills/memory-governance/SKILL.md` — the full governance contract.
- **Skill:** `skills/feedback-capture/SKILL.md` — how PR feedback influences what the keeper writes.
- **Command:** `/execute-ticket` — the pipeline that produces what this command manages.
