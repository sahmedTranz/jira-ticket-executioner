---
name: feedback-capture
description: How explicit and implicit feedback is captured during and after a ticket run and routed into memory. Read this when adding a feedback source, changing how QA verdicts feed memory, or designing the human review surface.
origin: jira-ticket-executioner
---

# Feedback Capture

A static pipeline runs the same way regardless of whether its outputs were good or bad. A self-improving one closes the loop. This skill defines how the loop closes in this repo.

There is no model retraining involved. Improvement happens at the workflow level: feedback signals shape which memory entries get promoted, which agents the orchestrator favors, and which specialists need their prompts tightened.

## Two Kinds of Feedback

### Explicit

A human signals a verdict on something the pipeline produced. The pipeline does not infer it.

- A PR is approved without changes → the change_sets were good.
- A PR is approved with revisions → the change_sets had reviewable gaps.
- A PR is closed without merging → the change_sets missed the target.
- The Jira ticket is rejected and reopened → the whole pipeline missed the target.
- A memory entry from `_pending/` is promoted or archived by the reviewer.

Explicit feedback is high signal but low frequency. Every event is worth capturing.

### Implicit

Behavioral signals the pipeline can observe without anyone rating anything.

- The pipeline's own gate verdicts. A `verdict: revise` is feedback against the change_sets, not just an internal step.
- The replan count. A run with 0 replans is a signal of a healthy ticket-area-pipeline match; 3+ replans is a signal that something in the chain needs work.
- The `notes.deferred` list across runs. Items that keep getting deferred but never filed are a signal the deferred-tracking is broken.
- The time-since-last-referenced on memory entries. An entry no one has loaded in 90 days is implicit feedback that it isn't useful.

Implicit feedback is lower signal but much higher frequency. Aggregated, it shapes which patterns are worth memorializing.

## What Captures What

| Signal | Source | Captured by | Routes to |
|---|---|---|---|
| PR approved as-is | git/PR provider | manual or webhook → log | episodic entry `kind: pattern` candidate |
| PR approved with revisions | git/PR provider | manual or webhook → log | review prompt review (the reviewer should have caught it) |
| PR closed unmerged | git/PR provider | manual or webhook → log | full pipeline review for that ticket |
| Ticket reopened | Jira | webhook or scheduled JQL | brief re-derivation: the original brief was wrong |
| Memory entry promoted | governance review | the promoter | confidence bump for the entry |
| Memory entry archived | governance review | the promoter | retire-pattern signal for that area |
| `verdict: revise` from reviewer | pipeline internal | orchestrator | recorded in run trace |
| Replan count > 2 | pipeline internal | orchestrator | recorded; flags specialist prompt for review |
| Deferred item never filed | scheduled scan of memory entries with `deferred` | scheduled job | implicit suggestion to retire the entry |

The columns "manual or webhook" intentionally allow either path. The cheapest setup is a human paste; the most reliable is a webhook into a feedback log. Either way, the signal lands in a feedback log file (`memory/_feedback/<date>.yaml`) that the keeper reads on the next run.

## The Feedback Log Schema

```yaml
- timestamp: <ISO>
  kind: pr_approved | pr_revised | pr_closed | ticket_reopened | entry_promoted | entry_archived | gate_revise | gate_block | replan_burst | deferred_unfiled
  ticket: <key or null>
  entry_id: <id or null>
  detail: <free-text, one sentence>
  observed_by: human:<name> | webhook | scheduled-job
```

Append-only. Never rewrite. The log is the source of truth for what the team learned about its own pipeline.

## How The Keeper Uses Feedback

At the end of every run, `memory-keeper` reads the feedback log entries since the last run and:

1. **For pr_approved signals on tickets where this pipeline ran:** strengthen the matching episodic patterns (or, if none exist yet and the pattern is identifiable from the artifacts, promote the candidate from `_pending/`).
2. **For pr_revised signals:** read the revision diff (if accessible) — if the revision addressed something the reviewer missed, flag a nit in the reviewer's prompt as a memory candidate.
3. **For ticket_reopened signals:** weaken any episodic entries that pointed at the original implementation as good. The original was wrong about something.
4. **For replan_burst signals:** flag the affected specialist (`code-specialist` having 3 replans, say) as a candidate for prompt revision. The keeper does not edit prompts — it surfaces the signal in `memory_writeback_v1.discarded_signals` for human review.

## How The Orchestrator Uses Feedback

The orchestrator reads the feedback log at intake and adjusts gates conservatively:

- A specialist with a recent burst of replan_burst signals gets a tighter gate. (e.g. extra schema check before accepting its output.)
- A specialist with a recent run of clean PRs gets the default gate.

It does not aggressively re-route or skip specialists based on feedback — that's how silent failures enter the system. Conservative adjustment, not autonomous re-architecture.

## The Anti-Pattern: Spiraling Reinforcement

A naive feedback loop strengthens whatever ships. If the team ships sloppy PRs because of deadline pressure, the loop will start to reinforce sloppy patterns as "what works".

Two guards against this:

1. **Explicit feedback weights higher than implicit.** A pr_revised with a substantive revision outweighs ten pr_approved-as-is signals on smaller tickets.
2. **The keeper's confidence bar is medium.** Patterns observed once with positive feedback do not enter memory at `high`. They enter at `medium`. High confidence requires multiple corroborating runs across different ticket types.

## A Worked Example

A team runs the pipeline on 20 tickets over a quarter. Feedback log entries:

- 14 `pr_approved` (clean ships)
- 4 `pr_revised` (small fixes after review)
- 1 `pr_closed` (a bad ticket — not the pipeline's fault, requirements were wrong)
- 1 `ticket_reopened` (a regression discovered after merge)

The keeper, reading this at the end of the 20th run:

- Promotes 2 patterns from `_pending/` that were observed in 3+ of the approved tickets.
- Weakens 1 episodic entry that pointed at the implementation approach used in the reopened ticket.
- Flags the reviewer's prompt for revision because 3 of the 4 `pr_revised` events were for things the human caught that the reviewer's output marked as nits.
- Logs the bad ticket as a discarded signal: not actionable for the pipeline; was a requirements problem.

That's the loop. Slow, conservative, audit-trail-first. It is not magic — over enough tickets, it makes the pipeline measurably better at the areas it operates in.

## When This Doesn't Help

Feedback capture only helps if the team uses the log. If no one promotes pending entries, no one looks at the keeper's flagged signals, and the log fills up with `pr_approved` events that no one reads, the loop is open and nothing closes it.

Make the promotion step lightweight. Make the flagged signals show up somewhere visible. Otherwise this skill is theater.
