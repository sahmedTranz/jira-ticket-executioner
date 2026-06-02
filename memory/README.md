# Memory

This directory is the persistent memory the pipeline reads from at intake and writes to at the end of every run, governed by `skills/memory-governance/SKILL.md`.

## Layout

```
memory/
├── working/                # Volatile run state; ignored from git. The orchestrator writes one
│                           # directory per active run; cleaned up at the end.
├── episodic/               # Active episodic entries. Read by the orchestrator and planner.
│   ├── _pending/           # Newly-written entries from memory-keeper. Not yet active.
│   └── _archive/           # Decayed entries. Not read by anything; kept for audit.
└── semantic/               # Active semantic rules.
    ├── _pending/           # Newly-written rules / operations from memory-keeper.
    └── _archive/           # Retired rules.
```

## File format

One YAML file per entry. The schemas live in `skills/memory-governance/SKILL.md` and the writing rules live in `agents/memory-keeper.md`.

File naming: `<area>--<kebab-case-title>.yaml`. The double-dash separates area from title so directory listings sort by area cleanly.

## Important

- **Only `memory-keeper` writes here.** Other writes are bugs.
- **All writes go to `_pending/` first.** Promotion to active is done via `/memory promote <id>`.
- **Decay archives stale entries.** Run `/memory decay` periodically, or schedule it.
- **`working/` is git-ignored.** Active and `_pending/` are tracked. Archive is tracked but can be pruned if it gets noisy.

Two example entries are checked in (`_pending/example--*.yaml`) to demonstrate the schema. Remove them before using this repo in anger.
