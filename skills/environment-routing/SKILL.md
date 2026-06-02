---
name: environment-routing
description: Resolves a ticket + optional command flag into a concrete (environment, server, database) tuple. Reads the environment from the ticket's "Environment" custom field, accepts an optional --env override from the command, and refuses to run when the two disagree. Also gates approval based on environment policy.
origin: organization
---

## Inputs

```yaml
ticket:
  key: PROJ-1234
  fields:
    environment: prod           # from custom field JIRA_FIELD_ENVIRONMENT
    database: orders            # from custom field JIRA_FIELD_DATABASE (optional)
    cloud: azure                # from custom field JIRA_FIELD_CLOUD (optional)
  body: <ticket description>
command:
  env_flag: prod                # from --env on /execute-ticket (optional)
  server_flag: null             # from --server (optional, overrides routing)
```

## Resolution algorithm

### Step 1 — Resolve the environment

Two precedence sources, applied in order. The `--env` flag is authoritative
when present, because a single ticket may describe work that spans multiple
environments ("deploy to dev, then qa, then prod") and the operator running
the pipeline knows which leg of that work is happening *now*. The Jira field
is the default when no flag is supplied.

Apply this decision table exactly:

| Ticket field | `--env` flag | Result |
|---|---|---|
| set, `prod` | unset | use ticket field, no comment |
| unset | set, `prod` | use flag, no comment (no field to disagree with) |
| set, `prod` | set, `prod` | use that value (match), no comment |
| set, `prod` | set, `dev` | **use the flag**, AND post an override comment to the ticket |
| unset | unset | **REFUSE** — emit `env_missing` error |

The `env_missing` error is a blocker. The orchestrator surfaces it and stops;
the operator re-runs with `--env=<env>` or sets the ticket's Environment
field.

### Step 1a — Override comment (when flag differs from ticket field)

When the flag and the Jira field disagree, the flag wins, but the system
records the divergence on the Jira ticket *before* execution begins. This is
the audit trail — the ticket field stays as the team's stated target; the
comment records that this particular run intentionally went elsewhere.

Comment template (posted via `jira-integration` skill, by the orchestrator,
right after `routing_decision_v1` is built, before the approval gate):

```
Environment override

This pipeline run is executing against `dev` because of the --env=dev flag.
The ticket's Environment field is set to `prod`.

Operator: <name from session, if available>
Ticket field will not be modified — the field represents the team's stated
target and should be updated separately if the intended target has changed.
```

The comment is informational, not a transition. It does not change ticket
state. It does not require approval. It is permanent in the ticket history,
which is the point — a future reader can see exactly which environment a
given run touched, independent of what the field said at the time.

The override comment goes up *before* the approval gate, so the second
approver (if dual approval is required) sees the override when reviewing
the ticket. They can reject by simply not posting `/approve`.

### Step 1b — Error envelope (env_missing only)

```yaml
error:
  kind: env_missing
  detail: |
    No environment specified. Set the Jira ticket's Environment custom field
    OR pass --env=<dev|qa|prod> on the command.
```

### Step 2 — Resolve the server

With env + ticket fields, walk the `database_routing` map in
`servers.config.yaml`:

```yaml
database_routing:
  orders:
    prod: prod-azure-sql-orders     # simple case — one route
  billing:
    prod:
      azure: prod-azure-sql-orders
      aws:   prod-aws-rds-billing    # disambiguation case — needs cloud
```

Decision logic:

1. If `database` field is missing on ticket, look at the ticket body for an
   explicit `DATABASE:` token; if still missing, refuse with `database_missing`.
2. Look up `database_routing[database][env]`.
3. If that value is a string, use it as the `server_id`.
4. If that value is a map (multi-cloud case), require `cloud` field on the
   ticket. Without it, refuse with `cloud_disambiguation_required` and list
   the candidates.
5. If `--server` flag is passed, it overrides the routing entirely — but the
   resolved server must still be in the named environment. If it isn't,
   refuse with `server_env_mismatch`.

### Step 3 — Classify the ticket

Use the planner's output (`implementation_plan_v1`) plus a lightweight
heuristic on the SQL it generates:

| Predominant statement type in plan | Classification |
|---|---|
| `ALTER TABLE`, `CREATE`, `DROP` (allowed envs), `CREATE INDEX` | `sql_change` |
| `INSERT` | `sql_change` |
| `UPDATE`, `DELETE` | `data_fix` |
| Mixed (e.g. backfill: `ALTER` + `UPDATE`) | `data_fix` — stricter rails win |

Classification is metadata for the executor; it doesn't gate routing.

### Step 4 — Gate approval

Read `environments.<env>.require_approval` from config. Per the user's
policy, this is `true` for all three environments (dev/qa/prod).

For each environment:

- **`require_approval: true`**: orchestrator must obtain explicit operator
  confirmation in chat before invoking `db-execution`. The confirmation
  request must include: env, server_id, database, ticket_type, the actual
  SQL (truncated to 4kb), and the dry-run estimate if available.
- **`require_dual_approval_for_destructive: true` (prod only)**: a single
  operator approval is not sufficient for `DROP`/`TRUNCATE` or
  `data_fix` with estimated rows > 100. A second approver must confirm in
  the Jira ticket via a comment matching `^/approve [A-Z]+-\d+$`. The
  shipper polls for this comment with a 5-minute window before proceeding.

### Step 5 — Emit routing decision

```yaml
routing_decision_v1:
  ticket: PROJ-1234
  environment: prod
  server_id: prod-azure-sql-orders
  database: orders
  cloud: azure
  ticket_type: data_fix
  approval_required: true
  dual_approval_required: false
  source:
    env: command_flag          # jira_field | command_flag | match
    server: routing_map        # routing_map | command_flag | ticket_explicit
  override:                    # populated only when flag overrode the field
    occurred: true
    ticket_field_value: prod
    flag_value: dev
    comment_posted: true
    comment_id: 10234          # Jira comment ID for the override notice
```

The `override` block is omitted when no override happened (flag matched the
field, or only one was set). When present, the orchestrator must confirm
`comment_posted: true` before proceeding to the approval gate — if the
comment failed to post, the run is blocked with `override_audit_failed`,
because the audit trail is part of the policy.

## Refuse-to-run conditions

| Condition | Error kind | What the operator sees |
|---|---|---|
| Ticket env field missing AND no `--env` | `env_missing` | Add Environment field or pass `--env=` |
| Override comment failed to post to Jira | `override_audit_failed` | Verify Jira credentials; the override audit comment is required |
| Database name not in routing map | `database_unknown` | Add to `database_routing` |
| Multi-cloud DB without `cloud` field | `cloud_disambiguation_required` | Add Cloud field or `--server=` |
| `--server` flag points at wrong env | `server_env_mismatch` | Choose a server in the right env |
| Env requires dual approval and only one approval present | `dual_approval_pending` | Wait for `/approve PROJ-1234` in Jira |
| Config schema invalid | `config_invalid` | Fix `servers.config.yaml` |

All these are **blockers**, not warnings. The orchestrator stops.

Note: `env_mismatch` is no longer a refuse condition. When the flag and the
ticket field disagree, the flag wins and the system posts an audit comment.
The only failure mode for an override is `override_audit_failed` — if the
comment can't be posted (Jira down, auth expired, etc.), the run blocks
rather than silently proceeding without the audit trail.

## What this skill does not do

- It does not parse or rewrite SQL. That's the planner + db-execution.
- It does not open DB connections. That's db-connection.
- It does not poll Jira for approval comments — it tells the shipper to do so.
- It does not change ticket state. That's the shipper.
