---
name: memory-governance
description: The schema, write rules, and promotion process for the three memory layers (working, episodic, semantic). Read this before adding to memory or changing the keeper. Memory drift is a known failure mode of agentic systems — this skill is the guardrail.
origin: jira-ticket-executioner
---

# Memory Governance

The Agentic OS pattern depends on memory the way a kernel depends on its filesystem. If anything can write anywhere with any format, the filesystem becomes garbage and the kernel becomes unreliable. This skill is what prevents that.

## The Three Layers

| Layer | Lives in | Lifespan | Written by | Read by |
|---|---|---|---|---|
| Working | in-memory (run state) | one ticket run | orchestrator + every specialist | every specialist via context-assembly |
| Episodic | `memory/episodic/` | persistent | `memory-keeper` only | orchestrator at intake, planner at plan stage |
| Semantic | `memory/semantic/` | persistent | `memory-keeper` only | orchestrator at intake |

Working memory is volatile. Episodic and semantic are persistent and load-bearing — they shape future runs.

## What Each Layer Stores

### Working memory

The current run state. Concretely:

- The brief, plan, change_sets, test_set, review as they accumulate.
- The current pipeline stage and the gate's verdict.
- The replan counter.

The orchestrator passes the relevant slice of working memory to each specialist via context assembly. Specialists do not have direct read/write access to working memory — they receive structured payloads and return structured payloads.

### Episodic memory

Specific lessons from past runs. The shape is one YAML file per entry under `memory/episodic/` (one file = one entry keeps merges sane). File name: `<area>--<kebab-case-title>.yaml`.

Schema:

```yaml
id: <kebab-case-title>
kind: pattern | gotcha | exemplar
area: <e.g. src/auth/, billing, ci>
title: <≤ 80 chars>
summary: <2–3 sentences, prose>
evidence:
  ticket: PROJ-1234
  files: [<paths>]
confidence: high | medium | low
created_at: <ISO date>
last_referenced: <ISO date>          # updated when an entry is loaded into a planner's context
reference_count: <integer>           # incremented at same time
```

The `last_referenced` + `reference_count` fields are the input to **decay**. An entry not referenced in 90 days drops one confidence step. An entry that hits `low` and is not referenced for another 30 days is moved to `memory/episodic/_archive/`. This prevents the layer from accumulating noise indefinitely.

### Semantic memory

Stable rules. The shape is one YAML file per rule under `memory/semantic/`. Far fewer entries than episodic — semantic memory is small and high-signal.

Schema:

```yaml
id: <kebab-case-title>
text: <one sentence stating the rule>
scope: <area or "global">
strength: high | medium | low
basis:
  - ticket: PROJ-1234
    impact: introduced | strengthened | weakened
created_at: <ISO date>
last_updated: <ISO date>
```

Each rule's `basis` is an audit trail. You can always answer "why is this rule here?" by reading the list.

## Write Rules

### 1. Only the keeper writes

Every write to `memory/episodic/` or `memory/semantic/` (and their `_pending/` / `_archive/` directories) is done by the `memory-keeper` specialist. No other path. If you find a write happening elsewhere in the codebase, that is a bug.

### 2. Writes go to `_pending/` first

The keeper writes new entries to:

- `memory/episodic/_pending/<filename>.yaml`
- `memory/semantic/_pending/<filename>.yaml`

These are not yet active. Active memory is what lives in `memory/episodic/` and `memory/semantic/` directly.

### 3. Promotion requires a second look

Promotion from `_pending/` to active happens via one of:

- **Manual:** a human reviews the pending entries and moves them.
- **Automated second look:** a small batch job re-runs the keeper in "review mode" against a fresh ticket run that referenced a `_pending/` entry. If the entry helped, promote. If it didn't, archive.

The exact promotion mechanism is project-specific (see `commands/memory.md`). What matters is that the keeper never directly writes to active memory.

### 4. One entry per concept

If a new entry would duplicate an existing one, the keeper emits a `strengthen` or `weaken` operation against the existing one — not a new file. The schema's `basis` list is what grows; the file count stays bounded.

### 5. No raw artifacts

The keeper never writes:

- Full diffs.
- Conversation transcripts.
- Raw ticket bodies.
- File contents from arbitrary commits.

Memory is derived signal, not source data. If you want the source, go to git or Jira.

## Read Rules

### Intake reads only what matches the ticket's area

When the orchestrator hits intake, it loads:

- All `memory/semantic/` rules whose `scope` is "global" or matches the ticket's area.
- The 5 most recently referenced `memory/episodic/` entries whose `area` matches.

It does **not** load all of episodic memory. That's how context bleed starts. Top-k by recency-of-reference is the budget.

The retrieval bumps each loaded entry's `last_referenced` and `reference_count`.

### Planner reads area-specific gotchas

The planner additionally loads:

- All `kind: gotcha` entries in the same `area`, regardless of reference count. Gotchas are cheap to read and expensive to re-discover; load them all.

### No other specialist reads memory directly

The code-specialist, test-specialist, reviewer, and shipper get their context from the orchestrator. They do not query memory themselves. This keeps the read surface narrow and auditable.

## Decay and Archival

A nightly (or per-run, doesn't matter) sweep does:

1. For every entry in `memory/episodic/`, if `last_referenced` is more than 90 days ago, drop `confidence` one step (`high → medium → low`).
2. If `confidence: low` and `last_referenced > 120 days ago`, move to `memory/episodic/_archive/`.
3. Semantic rules: `strength` decays similarly but slower (180 days per step). A semantic rule never auto-archives — retirement is an explicit keeper operation.

This is the **anti-drift mechanism**. Without it, the memory layer accretes forever and becomes useless. With it, irrelevant entries fade and active entries get strengthened by re-reference.

## What Goes Where — A Quick Decision Tree

```
Did the run reveal something new?
├── No → write nothing.
└── Yes
    ├── Is it specific to one area / one set of files?
    │   ├── Yes → episodic
    │   │   ├── A way of doing things that worked → kind: pattern
    │   │   ├── A non-obvious failure mode → kind: gotcha
    │   │   └── A concrete change worth pointing at → kind: exemplar
    │   └── No (it's a general rule)
    │       ├── Already in semantic? → strengthen / weaken
    │       └── Not yet → add (only if confidence ≥ medium)
```

Bias toward writing nothing. The cost of a noisy entry is paid by every future run that loads it.

## Anti-patterns

- **Writing impressions.** "The team did a great job." Not memory.
- **Writing one-off facts as semantic rules.** "Use 2592000 for remember-me sessions." That's an implementation detail of one ticket, not a rule.
- **Editing existing entries directly.** Use `strengthen` / `weaken` / `retire` operations so the audit trail in `basis` stays intact.
- **Bypassing `_pending/`.** Direct writes to active memory mean no review happens. The whole point of governance is the review step.
- **Letting `_pending/` grow unbounded.** A long `_pending/` queue is a signal the promotion path is broken. Fix the path, don't normalize the backlog.

## When This Skill Is Wrong

The schemas here are starting points. Concrete projects have their own conventions and might want, say, per-area subdirectories under `memory/episodic/`, or a different decay curve. Change the schema deliberately — update this skill, update the keeper, update the orchestrator's read paths in lockstep. Drift between the three is how the layer breaks.
