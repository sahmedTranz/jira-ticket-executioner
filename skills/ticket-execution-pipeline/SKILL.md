---
name: ticket-execution-pipeline
description: The end-to-end flow the ticket-executioner orchestrator runs — stages, handoff schemas, gating rules, and replan triggers. Read this when adding a new stage, changing the schema between stages, or diagnosing why a run halted.
origin: jira-ticket-executioner
---

# Ticket Execution Pipeline

This skill is the contract between the orchestrator (`ticket-executioner`) and the specialists. Every stage transition is governed by:

1. **A schema** — the structured payload one specialist returns to the orchestrator.
2. **A gate** — the orchestrator's check that the payload meets acceptance.
3. **A replan rule** — what happens when the gate fails.

If a stage drifts from this skill, the whole pipeline drifts with it. Treat the schemas here as load-bearing.

## The Pipeline

```
intake → plan → implement → test → review → ship → memorize
```

Every arrow is a gate. The orchestrator does not pass the next specialist a raw blob — it passes the structured payload from the previous stage plus the next stage's prompt.

## Stage-by-stage contract

### 1. Intake

- **Specialist:** `ticket-researcher`
- **Input:** ticket key + raw ticket fetched via `jira-integration`
- **Output schema:** `requirements_brief_v1` (defined in `ticket-researcher.md`)
- **Gate (orchestrator):**
  - Every entry in `functional_requirements` is a complete sentence with a verb.
  - `unknowns` with `severity: blocker` either get a user-supplied answer or get `suggested_default` accepted explicitly by the orchestrator before continuing.
  - `acceptance_criteria` is non-empty. If empty, the gate fails — every ticket must have at least one (possibly inferred) AC.
- **Replan rule:**
  - First retry: same researcher, prompt narrowed to the failure point.
  - Second retry: do not retry — surface to the user. The brief is the foundation; if it's bad twice, the ticket itself is the problem.

### 2. Plan

- **Specialist:** `ticket-planner`
- **Input:** `requirements_brief_v1` + a Read/Grep pass over the repo for the files the brief mentioned
- **Output schema:** `implementation_plan_v1`
- **Gate:**
  - Every entry in `brief.functional_requirements` appears in at least one step's `action`.
  - Every step has at least one file path.
  - Phases are dependency-ordered (a step in phase N must not depend on a step in phase > N).
  - `open_questions` is empty, OR contains only unresolved unknowns the brief flagged.
- **Replan rule:**
  - First retry: same planner, with the gate's specific objection injected.
  - Second retry: route through `ticket-researcher` for a tighter brief — usually the plan is bad because the brief was ambiguous.

### 3. Implement

- **Specialist:** `code-specialist` (called once per step in `plan.phases[*].steps`)
- **Input per call:** the one step + prior `change_set_v1`s from this run
- **Output schema:** `change_set_v1`
- **Gate per step:**
  - `self_check.matches_step_files: true` and `matches_step_action: true`.
  - `syntactic_check: pass` (or `skipped` with a recorded reason).
  - `status: implemented` — `partial` and `failed` trigger a replan.
- **Replan rule:**
  - First retry on `partial`: re-invoke with the blockers from the previous attempt prepended.
  - First retry on `failed`: route back to `ticket-planner` to split the step into smaller pieces.
  - Second retry: surface to the user.

### 4. Test

- **Specialist:** `test-specialist`
- **Input:** the plan + all `change_set_v1`s + the brief's acceptance criteria
- **Output schema:** `test_set_v1`
- **Gate:**
  - `status: green`.
  - `acceptance_coverage` covers every AC, OR explicitly gapped ones have a reason in `notes.deferred`.
  - `notes.flake_signals` is empty, OR each signal has a documented reason.
- **Replan rule:**
  - First retry on `red`: route back to `code-specialist` with the failing tests as input. This is the normal feedback loop.
  - Second retry on `red`: route through `ticket-planner` to add a step that addresses the failing case.
  - On persistent flake signals: do not replan; pass with `verdict: revise` from the reviewer instead.

### 5. Review

- **Specialist:** `code-reviewer`
- **Input:** brief + plan + all change_sets + test_set
- **Output schema:** `review_v1`
- **Gate:**
  - `verdict: ship` to proceed. `verdict: revise` or `verdict: block` triggers replan.
  - Every AC in `acceptance_check` has `addressed: true` OR is explicitly deferred with a reason.
  - `security_signals` is empty (any signal blocks ship regardless of verdict — this is a hard guard).
- **Replan rule:**
  - `verdict: revise`: route blockers + critical nits back to `code-specialist`. Do not re-run the reviewer until the change_sets update.
  - `verdict: block`: stop the pipeline. Surface to the user.

### 6. Ship

- **Specialist:** `shipper`
- **Input:** brief + plan + change_sets + test_set + review (verdict must be `ship`)
- **Output schema:** `ship_result_v1`
- **Gate:**
  - `status: shipped`.
  - `actions_taken` contains a `pr_opened` with a real URL.
  - `actions_taken` contains a `jira_transition` (to a review state, not Done).
- **Replan rule:**
  - On `failed`: do not retry automatically. Surface to the user — ship failures are usually external (branch protection, permissions, network) and re-running the same thing won't help.

### 7. Memorize

- **Specialist:** `memory-keeper`
- **Input:** every artifact from the run + the outcome
- **Output schema:** `memory_writeback_v1`
- **Gate:**
  - Entries land in `memory/episodic/_pending/` and `memory/semantic/_pending/`. The orchestrator does not promote them.
  - `discarded_signals` is present (an empty list is a valid value; missing is a failure).
- **Replan rule:** memory writes do not block ship. If the keeper fails, log the failure and finish the run.

## Parallelism Rules

The orchestrator runs steps in parallel when their `depends_on` lists do not overlap. The hard rule: **specialists in the same stage may run in parallel; specialists in different stages may not**.

Concretely:
- Multiple `code-specialist` invocations (one per step within the same phase) — parallel allowed.
- `code-specialist` invocations across phases — sequential, gated by phase dependency.
- `test-specialist` and `code-specialist` — never parallel. Tests run on the completed code, not on a moving target.

## Replan Budget

The orchestrator caps total replans at 5 per ticket. The split:

- 2 retries available for the implement stage (per the highest-replan step).
- 2 retries available for the test stage.
- 1 retry available everywhere else combined.

Hitting the cap means the ticket is harder than the pipeline can handle in this run. Stop, summarize, surface to the user. Burning more turns past the cap is the "cost at scale" failure mode in action.

## Adding a New Stage

If you find yourself wanting to add a new stage (e.g. "deploy" or "monitor"), check first:

1. Is there a specialist whose output is the new stage's input? If no, the stage cannot have a contract.
2. Is there a clear acceptance schema? If you can only describe the output as prose, the stage is not ready.
3. Is there a replan rule? If failure means "stop the whole pipeline", that's a hard guard, not a new stage.

Stages added without these three things become dumping grounds. Don't add them.
