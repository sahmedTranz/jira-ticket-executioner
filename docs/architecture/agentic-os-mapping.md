# Architecture

This document maps the contents of this repo to the **five core components of an Agentic OS** described in [Agentic OS: Real Architecture or Just a Buzzword Rebrand?](https://datasciencedojo.com/blog/agentic-os-architecture/). The mapping is deliberate — each component has a concrete artifact in this repo, and the artifacts are designed to be swapped or extended without rewriting the rest.

## The five components

| Agentic OS component | Where it lives in this repo |
|---|---|
| 1. The Orchestrator | `agents/ticket-executioner.md` |
| 2. Memory architecture | `memory/` + `skills/memory-governance/SKILL.md` |
| 3. Context management | `skills/context-assembly/SKILL.md` |
| 4. Specialist agents | `agents/{ticket-researcher,ticket-planner,code-specialist,test-specialist,code-reviewer,shipper,memory-keeper}.md` |
| 5. Feedback loops & self-learning | `skills/feedback-capture/SKILL.md` + `memory/_feedback/` |

The rest of this document walks through each one and explains why the artifact looks the way it does.

## 1. The Orchestrator

The orchestrator is **`ticket-executioner`**. It is the kernel — it receives a goal (a Jira ticket key + intent), decomposes it, routes sub-tasks to specialists, gates each handoff, and replans on failure.

Three things make this a real orchestrator and not just a fancy controller:

- **It does not do the work.** The orchestrator's prompt explicitly forbids writing code, writing tests, or talking to Jira directly. Every concrete action is delegated. If the orchestrator starts doing the specialist's job, the abstraction has collapsed.
- **It gates handoffs.** After every specialist, the orchestrator validates the structured payload against an acceptance schema before passing to the next stage. Gates are defined in `skills/ticket-execution-pipeline/SKILL.md`.
- **It replans on failure rather than halting.** A specialist failure is a normal operating condition with a defined retry rule. The replan cap (5 total) is what keeps "replans" from becoming "infinite loop", which is one of the failure modes the source article calls out.

## 2. Memory Architecture

Three layers, in line with the article:

- **Working memory** lives in `memory/working/` for the duration of one run. Volatile.
- **Episodic memory** lives in `memory/episodic/`. Persistent, decays over time, schema in `skills/memory-governance/SKILL.md`.
- **Semantic memory** lives in `memory/semantic/`. Persistent, few entries, high-signal.

The piece most agentic systems get wrong is **governance**. Without governance, memory accumulates noise and the planner's context starts getting worse over time — "memory drift" in the article's language. Three rules counter that here:

- **Only one specialist writes:** `memory-keeper`. Every other write is a bug.
- **Writes land in `_pending/` first.** Promotion to active memory is a deliberate action via `/memory promote`.
- **Decay archives stale entries.** Without decay, the layer is append-only and eventually unusable. `/memory decay` runs the sweep.

The schemas (`requirements_brief_v1`, `implementation_plan_v1`, `change_set_v1`, `test_set_v1`, `review_v1`, `ship_result_v1`, `memory_writeback_v1`) live in the agent and skill files, not in a central types directory. The agent that produces a payload is also the canonical place to read the schema. This keeps the schemas honest — they cannot drift from the producer.

## 3. Context Management

Each specialist receives a **fresh context** built specifically for its task. The discipline is **subtractive**: the orchestrator decides what to remove, not what to add.

`skills/context-assembly/SKILL.md` defines, per specialist, what goes in the `Inputs` block. Three rules:

- A specialist never sees other specialists' raw conversation or reasoning.
- A specialist never sees tool definitions for tools it doesn't use.
- A specialist never sees memory entries from unrelated areas.

The most common context-management failure is context bleed: information from one specialist's run contaminates another's output. The skill exists specifically to make that failure visible and preventable.

## 4. Specialist Agents

Seven specialists, each tightly scoped:

| Specialist | Stage | What it returns |
|---|---|---|
| `ticket-researcher` | intake | `requirements_brief_v1` |
| `ticket-planner` | plan | `implementation_plan_v1` |
| `code-specialist` | implement (once per step) | `change_set_v1` |
| `test-specialist` | test | `test_set_v1` |
| `code-reviewer` | review | `review_v1` |
| `shipper` | ship | `ship_result_v1` |
| `memory-keeper` | memorize | `memory_writeback_v1` |

What makes these "specialists" rather than just "tools the orchestrator calls":

- Each has a **tightly scoped system prompt**. They are not general-purpose.
- Each has **structured input/output contracts**. The orchestrator can validate without re-reading prose.
- Each has a **defined set of tools**. The researcher cannot edit files; the shipper cannot edit code; the keeper cannot write outside `memory/_pending/`.

You can swap or extend a specialist without touching the rest of the pipeline as long as the contract holds. That's what makes the system composable.

## 5. Feedback Loops & Self-Learning

Two kinds of feedback, both routed into the memory layer:

- **Explicit** — PR approved as-is, PR revised, ticket reopened, memory entry promoted/archived.
- **Implicit** — internal gate verdicts, replan counts, memory entry reference counts, deferred items.

`skills/feedback-capture/SKILL.md` defines the feedback log schema (`memory/_feedback/<date>.yaml`) and which specialist consumes which signal. The keeper reads new feedback entries at the start of its writeback step and uses them to bias which memory candidates get promoted.

This is the part of the pattern that is the easiest to do badly. Two specific guardrails:

- **Explicit feedback weights higher than implicit.** A revised PR with substantive changes counts more than ten "approved as-is" events on small tickets.
- **The keeper's default confidence bar is `medium`.** A pattern observed once with positive feedback enters memory at `medium`, not `high`. High confidence requires multiple corroborating runs across different ticket types.

Without these, a feedback loop becomes a reinforcement-of-whatever-shipped loop, which is worse than no loop at all.

## What this repo does not implement

Honest about scope — these are mentioned in the source article but are not implemented here:

- **Cost tracking and budget enforcement.** The orchestrator's replan cap (5) is a coarse proxy. A real implementation would track tokens per stage and let the user set per-ticket budgets.
- **Parallel orchestration across multiple tickets.** This pipeline operates on one ticket at a time. Running multiple in parallel requires a higher-level scheduler that this repo does not provide.
- **Auto-promotion of `_pending/` entries.** The article describes patterns where automated second-look passes promote pending memory. This repo expects manual promotion via `/memory promote`. The hook points are there if you want to add it.

## Where the failures in the source article would show up here

The article lists five common failure modes for agentic systems. Where each one would manifest in this repo:

| Failure mode | Where it would show up | What guards against it |
|---|---|---|
| Reliability (hallucinated actions) | `code-specialist` editing files it shouldn't | `change_set_v1.self_check.matches_step_files`; orchestrator gate |
| Memory drift | `memory/episodic/` accumulating noise | `_pending/` gate; decay sweep; one-writer rule |
| Context bleed | A specialist citing another's run | `skills/context-assembly/SKILL.md` filter rules |
| Infinite loops | Replans not bounded | Replan cap of 5 per run |
| Cost at scale | Many specialists × many tokens | Honest: only partially mitigated. See "What this repo does not implement". |

The goal is not to claim the failures are solved. The goal is to make them locatable when they happen.
