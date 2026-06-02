---
description: Ad-hoc Jira operations — get a ticket, add a comment, transition status, or search via JQL. Does NOT run the pipeline. Use /execute-ticket to run the orchestrator end-to-end.
---

# Jira

Direct, single-action Jira operations. This command is intentionally a thin wrapper over the `jira-integration` skill. For pipeline execution, use `/execute-ticket`.

## Usage

```
/jira get <TICKET-KEY>
/jira comment <TICKET-KEY> <COMMENT-BODY>
/jira transition <TICKET-KEY>
/jira search <JQL>
```

## Sub-commands

### `/jira get <TICKET-KEY>`

Fetches the ticket and prints a structured summary. Does **not** run intake or any other pipeline stage. If you want the full `requirements_brief_v1` analysis, use `/execute-ticket --stop-at=intake`.

### `/jira comment <TICKET-KEY> <COMMENT-BODY>`

Adds a single comment. The shipper-pattern secret scan applies — comments that look like they contain credentials are rejected.

### `/jira transition <TICKET-KEY>`

Fetches available transitions, prints them, and prompts for selection. Unlike the shipper, this command can transition to "Done" — but only with an explicit user confirmation in the chat. Pipeline ships never reach "Done"; ad-hoc transitions can.

### `/jira search <JQL>`

Executes a JQL query and prints a compact table. The pipeline does not use search — search is for humans.

## When to Use This vs `/execute-ticket`

| You want to... | Use |
|---|---|
| See what a ticket says | `/jira get` |
| Add a quick note ("blocked on infra") | `/jira comment` |
| Move a ticket to "Done" after a manual merge | `/jira transition` |
| Take a ticket through implementation | `/execute-ticket` |

The split is deliberate. `/jira` operations are reversible or low-stakes. `/execute-ticket` writes code, opens PRs, and changes ticket state — that's the pipeline's job, not a single command's.

## Prerequisites

Same as the pipeline — see `skills/jira-integration/SKILL.md`. The MCP path is preferred; the REST path works without MCP.

## Related

- **Skill:** `skills/jira-integration/SKILL.md` — the underlying API patterns.
- **Command:** `/execute-ticket` — the orchestrated pipeline for executing a ticket end-to-end.
