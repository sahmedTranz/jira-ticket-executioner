---
name: context-assembly
description: The discipline of building a fresh, scoped context for each specialist invocation. Read this when adding a specialist, changing what an existing specialist receives, or debugging output that looks confused or off-topic.
origin: jira-ticket-executioner
---

# Context Assembly

This is the second-most load-bearing skill in the repo, after `ticket-execution-pipeline`. Bad context produces bad output no matter how good the agent is.

The Agentic OS guide calls this "fresh context" — each agent gets a purpose-built window for its task, not a transcript of everything the system has seen. This skill is the operational version of that principle for this pipeline.

## The Discipline Is Subtractive

When assembling context for a specialist, the question is not "what should I include?" — it's "what can I remove?"

A specialist with too much context will:

- Cite information from prior stages that doesn't apply to its task.
- Spend tokens summarizing what it sees instead of doing the work.
- Drift toward whatever was emphasized most in the dump, regardless of the current task.

The orchestrator is the only thing standing between specialists and a context-bleed disaster. Take that role seriously.

## What Every Specialist Gets

These four blocks appear in every specialist's context, in this order:

1. **System prompt.** The specialist's standing prompt (the body of its `.md` file from `agents/`). This defines its role.
2. **Task block.** What the orchestrator is asking it to do *this time*. One paragraph maximum.
3. **Acceptance schema.** The exact YAML structure the specialist must return. The orchestrator's gate validates against this — so the specialist needs to see it.
4. **Inputs.** The structured payloads from prior stages, filtered per the rules below.

Nothing else. No conversation history. No prior tickets' artifacts. No tool definitions for tools this specialist won't use.

## What Each Specialist Gets in `Inputs` — The Filter Rules

### ticket-researcher

- The raw Jira ticket fields (summary, description, comments, links). One JSON blob, exactly as fetched.
- From memory: the 3 most recently referenced `kind: gotcha` entries for the ticket's area.
- **Not:** prior tickets' briefs. The researcher works from the ticket alone.

### ticket-planner

- The brief (`requirements_brief_v1`).
- A `repo_context` block — the orchestrator runs a Read/Grep pass on the files / dirs the brief mentions and feeds in the trimmed results (file headers, key signatures, not full file bodies).
- From memory: all `kind: gotcha` entries in the brief's area, plus matching semantic rules.
- **Not:** the raw ticket. The planner trusts the brief.

### code-specialist

- The one step it is implementing (from `plan.phases[*].steps`).
- All prior `change_set_v1`s in this run (structured, not raw diffs).
- The file(s) the step names — full contents, since the specialist must edit them.
- **Not:** the brief. **Not:** other phases' steps. **Not:** the test_set (tests don't exist yet at this stage).

### test-specialist

- The plan's `testing_strategy` block.
- All `change_set_v1`s from this run.
- The brief's `acceptance_criteria` (this is what the tests must cover).
- The contents of the files the change_sets touched.
- **Not:** the full plan. The strategy + ACs are sufficient.

### code-reviewer

- The brief.
- The plan.
- All change_sets.
- The test_set.
- The contents of every file the change_sets touched, as they currently exist on disk.
- **Not:** memory entries. The reviewer reviews this ticket against its own brief; cross-ticket pattern checks are the keeper's job at the end.

### shipper

- The brief.
- The plan.
- The change_sets (for the commit message / PR body).
- The test_set (for the test plan in the PR).
- The review (specifically `review_v1.ship_readiness_summary`).
- Jira credentials via the `jira-integration` skill — handled by the skill, not added to context as raw secrets.
- **Not:** memory. **Not:** the brief's `unknowns`. By ship time, unknowns are resolved or deferred.

### memory-keeper

- All artifacts from the run, in their structured form.
- The current contents of `memory/episodic/` and `memory/semantic/` (filtered to entries with matching `area` and global semantics — not the full memory).
- **Not:** the file contents. The keeper writes derived signal, not data.

## What Never Goes Into Any Specialist's Context

- **Other specialists' conversation logs.** What the planner "thought through" in its work belongs to the planner. The implementer gets the plan, not the reasoning.
- **Prior tickets' artifacts.** That's what memory is for. Reading from memory is filtered; dumping prior tickets in raw is not.
- **Tool definitions for tools the specialist doesn't use.** A code-specialist getting Jira tool definitions is a context leak. Define tools per agent in the agent's frontmatter, not per call.
- **Raw timestamps, IDs, system metadata.** Unless the specialist actually uses them, they take up space and add nothing.

## Trim Aggressively

When `repo_context` for the planner exceeds ~30% of the context window, trim:

1. Drop the bodies of files whose names appear in the brief but are not the central focus.
2. Keep signatures, types, and top-of-file comments. Drop function bodies for unaffected functions.
3. If still too big, the planner needs a tighter scope — return an empty plan with `open_questions: ["repo too large to plan over; please narrow the brief to specific subsystems"]`.

The principle: a tight context that says "I don't know this part" is more honest than a sprawling context that hides confusion.

## A Worked Example

Suppose the orchestrator is invoking `code-specialist` for step 2.1 of a 4-phase plan.

**Bad context (don't do this):**

```
[ specialist prompt ]
[ the full ticket from Jira ]
[ the brief ]
[ the entire plan, all 4 phases ]
[ change_set 1.1 ]
[ change_set 1.2 ]
[ change_set 2.1 — empty, since this is what we're building ]
[ the orchestrator's running notes ]
[ "please implement step 2.1" ]
```

This dumps ~10x the information the specialist needs. The plan's later phases are irrelevant. The ticket body is irrelevant — that was relevant at intake. The running notes are noise.

**Good context:**

```
[ specialist prompt — code-specialist.md ]

[ task block: ]
"Implement step 2.1 of plan PROJ-1234-plan-2026-05-20. Return change_set_v1."

[ acceptance schema: ]
<YAML of change_set_v1 fields with required/optional markers>

[ inputs: ]
step:
  step: 2.1
  action: Read remember_me from login payload and write extended TTL
  files: [{path: src/auth/login.ts, change: edit}]
  why: Carries the user's opt-in into the session record.
  depends_on: [1.1]
  risk: high

prior_change_sets:
  - {step: 1.1, files_changed: [...], summary: ...}

file_contents:
  src/auth/login.ts: <full current contents>
```

The specialist sees exactly what it needs: the one step, the prior structured payload it depends on, and the file it will edit. Nothing else.

## When This Skill Bites You

If a specialist's output starts referencing things outside its task ("by the way, I noticed step 3.2 has..."), the context is too large. Trim it.

If a specialist's output keeps asking for information ("I'd need to see X before I can..."), the context is too small. Add the missing block — *only* the missing block, not the whole prior payload.

The goal is "just enough." Bias toward less, then top up only when a specialist demonstrably can't do its job. That's faster than guessing at the right size up front.
