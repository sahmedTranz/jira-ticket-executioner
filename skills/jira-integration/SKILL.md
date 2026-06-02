---
name: jira-integration
description: Use when fetching, updating, transitioning, or commenting on Jira tickets. Provides Jira API patterns via MCP (preferred) or direct REST. Adapted for the jira-ticket-executioner repo from the everything-claude-code reference implementation.
origin: adapted-from-ECC
---

# Jira Integration

This skill provides the low-level API patterns every specialist in this repo uses to talk to Jira. It is adapted from the `jira-integration` skill in the [everything-claude-code](https://github.com/affaan-m/everything-claude-code) reference repo, with extra notes specific to the orchestrator's gating model.

## When to Activate

- An agent needs to fetch a ticket body, comments, or linked issues.
- An agent needs to post a comment, transition status, or fetch available transitions.
- An agent needs to search for tickets via JQL.

The agents that legitimately call this skill: `ticket-researcher` (read), `shipper` (write comment, transition). No other specialist talks to Jira directly. The `code-specialist`, `test-specialist`, and `code-reviewer` operate on local files only.

## Two Connection Options

### Option A — MCP server (recommended)

Install `mcp-atlassian` and register it in `~/.claude.json` under `mcpServers`. The MCP route gives the agent typed tools (`jira_get_issue`, `jira_add_comment`, etc.) instead of raw curl, which means fewer parsing bugs.

```json
{
  "jira": {
    "command": "uvx",
    "args": ["mcp-atlassian==0.21.0"],
    "env": {
      "JIRA_URL": "https://YOUR_ORG.atlassian.net",
      "JIRA_EMAIL": "your.email@example.com",
      "JIRA_API_TOKEN": "your-api-token"
    }
  }
}
```

**Security:** Never commit the `env` block with real values. In practice you set `JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN` in your shell environment and the MCP server inherits them.

Get an API token: <https://id.atlassian.com/manage-profile/security/api-tokens>

### Option B — REST API

Falls back to direct `curl` calls when MCP isn't available. Same env vars as above. See `mcp-configs/example.env` for the variable list.

## MCP Tools the Pipeline Uses

| Tool | When | Used by |
|---|---|---|
| `jira_get_issue` | Intake — fetch the full ticket | `ticket-researcher` |
| `jira_get_issue` (linked) | Intake — fetch dependencies | `ticket-researcher` |
| `jira_get_transitions` | Pre-ship — find the "In Review" transition id | `shipper` |
| `jira_add_comment` | Ship — post structured update | `shipper` |
| `jira_transition_issue` | Ship — move to "In Review" | `shipper` |
| `jira_search` | Ad-hoc — only via the `/jira` command, not the executioner | — |

Note: `jira_transition_issue` to "Done" is **prohibited** in this pipeline. The shipper enforces this. Moving to "Done" is a human decision because it implies merge + verification, neither of which the pipeline performs.

## REST Fallbacks

### Fetch a ticket (researcher)

```bash
curl -s -u "$JIRA_EMAIL:$JIRA_API_TOKEN" \
  -H "Content-Type: application/json" \
  "$JIRA_URL/rest/api/3/issue/$KEY?fields=summary,description,status,priority,issuetype,labels,issuelinks,comment" \
  | jq '{
      key,
      summary:     .fields.summary,
      status:      .fields.status.name,
      priority:    .fields.priority.name,
      type:        .fields.issuetype.name,
      labels:      .fields.labels,
      description: .fields.description,
      links:       [.fields.issuelinks[]? | {type: .type.name, key: (.outwardIssue.key // .inwardIssue.key)}]
    }'
```

### Add a comment (shipper)

```bash
curl -s -X POST -u "$JIRA_EMAIL:$JIRA_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d "$(jq -n --arg body "$COMMENT_BODY" '{
        body: {
          version: 1,
          type: "doc",
          content: [{type: "paragraph", content: [{type: "text", text: $body}]}]
        }
      }')" \
  "$JIRA_URL/rest/api/3/issue/$KEY/comment"
```

### Transition to "In Review" (shipper)

```bash
# 1. List transitions
curl -s -u "$JIRA_EMAIL:$JIRA_API_TOKEN" \
  "$JIRA_URL/rest/api/3/issue/$KEY/transitions" \
  | jq '.transitions[] | {id, name}'

# 2. Execute (pick the id whose name contains "review")
curl -s -X POST -u "$JIRA_EMAIL:$JIRA_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"transition\": {\"id\": \"$TRANSITION_ID\"}}" \
  "$JIRA_URL/rest/api/3/issue/$KEY/transitions"
```

## What This Skill Does Not Cover

- **Decomposing the ticket** — that is `ticket-researcher`'s job, not the integration skill's.
- **Composing the PR description** — that is the `shipper`, using `review.ship_readiness_summary`.
- **Searching with JQL during a run** — the pipeline operates on one ticket at a time. JQL search lives in the `/jira` slash command for ad-hoc use.

## Security Guardrails

- `.env` is in `.gitignore`. Verify before committing.
- API tokens are read from environment, never from a config file checked into git.
- A 401 response means rotate the token. A 403 means the token lacks the right project scope — do not work around with a more privileged token.
- The shipper scans PR descriptions and Jira comments for secret-looking strings before posting. If you adapt the shipper, keep that scan.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `401 Unauthorized` | Token expired or wrong email | Regenerate at id.atlassian.com; verify `JIRA_EMAIL` matches the token's owner |
| `404 Not Found` on a real ticket | Wrong `JIRA_URL` (e.g. trailing slash, wrong subdomain) | Compare to a URL from your browser |
| `403 Forbidden` | Token lacks project access | Have an admin grant the token's owner access to the project; do not use a broader-scoped token |
| Transition succeeded but ticket still shows old status | Cache lag in Jira UI | Re-fetch the issue; the API state is authoritative |
| `spawn uvx ENOENT` | `uvx` not on the MCP server's PATH | Use full path `~/.local/bin/uvx` in the MCP config, or set PATH in your shell rc |

## Attribution

The MCP config, REST patterns, and security guardrails in this skill are adapted from the `jira-integration` skill in <https://github.com/affaan-m/everything-claude-code> (MIT). Modified for the orchestrator pipeline: scoped to one ticket at a time, "Done" transition prohibited, comment scanning required.
