# Database execution architecture

This document explains how the project executes SQL against live databases
across dev / qa / prod environments — what changed from the original
code-shipping pipeline, what safety properties hold, and where the responsible
component lives.

## What changed

The original pipeline produced a pull request. The DB lane produces a
*committed transaction* on a live database. Both are irreversible, but a DB
change is much harder to undo — a wrong PR can be reverted with another PR,
a wrong `UPDATE` requires restoring rows from backup.

So the DB lane adds:

- A **routing decision** step that resolves `(environment, server, database)`
  before the planner is allowed to produce SQL.
- A **mandatory human-approval gate** between review and execute. Every env,
  including dev. (Project policy.)
- A **dual-approval requirement** for prod-destructive operations.
- A **dry-run phase** that runs `EXPLAIN` / `SHOWPLAN_XML` and a
  `SELECT COUNT(*)` of affected rows before any mutating statement.
- A **mandatory backup phase** for `data_fix` operations in prod —
  `SELECT INTO __backup_<ticket>_...` runs in its own transaction *before*
  the change, so a rollback of the change keeps the backup.
- A **verify phase** post-execution that runs inside the same transaction
  as the change; a verify failure rolls the change back.

## Component map

```
                          servers.config.yaml
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────────┐
│  /execute-ticket PROJ-1234 [--env=…] [--server=…]                   │
│                              │                                       │
│                              ▼                                       │
│                      ticket-executioner                              │
│                      (orchestrator)                                  │
│                              │                                       │
│      ┌───────────────────────┼───────────────────────┐               │
│      ▼                       ▼                       ▼               │
│  ticket-           environment-routing          ticket-planner       │
│  researcher        (resolves env+server,        (produces SQL        │
│  (reads ticket)    refuses mismatches)          per phase)           │
│                              │                                       │
│                              ▼                                       │
│                       code-reviewer                                  │
│                       (reviews SQL for safety,                       │
│                        idempotency, indexes)                         │
│                              │                                       │
│                              ▼                                       │
│                       ┌──────────────┐                               │
│                       │ APPROVE GATE │ ← operator confirms in chat   │
│                       │              │ ← second approver in Jira     │
│                       └──────────────┘   (prod-destructive only)     │
│                              │                                       │
│                              ▼                                       │
│                       db-executor                                    │
│                       │                                              │
│      ┌────────────────┼─────────────────┐                            │
│      ▼                ▼                 ▼                            │
│  db-connection   db-execution     (transaction)                      │
│  (resolves       (preflight,                                         │
│   secret,        dry-run,                                            │
│   opens          backup,                                             │
│   connection)    execute,                                            │
│                  verify)                                             │
│      │                                                               │
│      └─► env://                                                      │
│      └─► azure_vault://                                              │
│      └─► aws_secrets://                                              │
└─────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
                          shipper (DB-lane mode)
                          posts execution_record_v1 to Jira
                          transitions to "In Review"
                                  │
                                  ▼
                          memory-keeper
```

## Why these components are separated

Three principles drove the split:

**One thing per skill, one thing per agent.** `db-connection` knows how to
open a connection. `db-execution` knows how to run a statement safely.
`environment-routing` knows how to pick the target. `db-executor` knows how
to compose them. Each can be changed independently. If a new DB type shows
up tomorrow (Snowflake, BigQuery), it's a `db-connection` change only — the
executor doesn't care.

**Credentials never leave their resolver.** The `secret_ref` URI is the
contract between config and code. The resolver returns a wrapped `Secret`
object whose `__str__` is `<redacted>`. The connection factory is the only
code that sees `.reveal()`. The executor never holds the raw value — it
holds a connection handle whose `__repr__` strips the password from the
DSN. This is the single most important property of the architecture: a
trace dumped to logs cannot leak credentials.

**Approval is a first-class step, not a flag.** The orchestrator has an
explicit APPROVE stage. It is not "the executor checks if approval is
required". The orchestrator stops, presents the payload, waits. Making this
a stage instead of a side condition means the operator's decision shows up
in the pipeline trace alongside every other stage.

## Safety properties

These are the guarantees the architecture provides, in order from "trivially
true" to "the hardest one":

### 1. Connection strings never appear in chat, logs, or PRs

Properties that contribute:

- `secret_ref` in config is a URI, not a credential.
- Resolved secrets are wrapped in a `Secret` class with redacted `__repr__`.
- Connection handles have a `__repr__` that omits the password portion of
  the DSN.
- The shipper scans the Jira comment draft for known secret patterns
  (`AKIA...`, `eyJ...`, etc.) before posting.

### 2. UPDATE/DELETE without a WHERE clause cannot execute

Properties:

- The planner is prompted to refuse generating them.
- The reviewer's `verdict: ship` requires a `WHERE` on every mutating
  statement.
- The `db-execution` preflight phase parses the SQL and refuses if no
  `WHERE` is present. This is the load-bearing check — the others are
  belt-and-suspenders.

### 3. Prod-destructive changes require two human approvals

Properties:

- Config sets `require_dual_approval_for_destructive: true` on prod.
- The executor refuses to begin without `approval.dual_approver` populated.
- The shipper polls Jira for a second-approver comment matching
  `^/approve <TICKET>$` from a user other than the primary approver.
- The poll has a 5-minute timeout. Timeout → `dual_approval_timeout`,
  pipeline stops. No silent retry, no "no answer means yes."

### 4. Operator intent is recorded, never inferred

Properties:

- The `--env` flag is the authoritative source for environment. The Jira
  field is the default when no flag is passed.
- When the flag and Jira field disagree, the flag wins **and** an audit
  comment is posted to the Jira ticket recording the override before
  execution begins. The ticket field is never silently modified.
- If the audit comment fails to post (Jira down, auth expired), the run
  blocks with `override_audit_failed`. There is no silent fallback.
- The approval gate surfaces the override prominently when present —
  approvers see exactly which env the run is targeting, independent of
  what the ticket field says.
- Approval text in chat must be literal "yes". Anything else re-asks.
- Multi-cloud databases (`billing` in both Azure SQL and AWS RDS) require an
  explicit `Cloud` field on the ticket or `--server` flag.
- If neither the flag nor the Jira field is set, the run refuses with
  `env_missing`. There is no default environment.

### 5. Every change is reversible

Properties:

- For `data_fix`: the backup table is created in a separate transaction
  *before* the change transaction opens.
- Backup table naming includes ticket + table + timestamp so it's findable.
- The Jira comment includes the backup table name and the 14-day retention
  reminder.
- For `sql_change` DDL: where the DB supports transactional DDL (Postgres),
  the change wraps in a transaction; SQL Server DDL is best-effort. The
  execution record marks whether the change is "rollback-safe" or not.

## What this architecture does NOT do

Things deliberately left out, with notes on why:

- **No automatic backup cleanup.** Backup tables persist until manually
  dropped. Auto-cleanup is a footgun — the operator's window for noticing a
  bad change is longer than any heuristic we'd set.
- **No multi-statement transactions across the plan.** Each statement runs
  in its own transaction. The planner can produce a multi-statement plan,
  but a failure in statement 3 doesn't roll back statements 1-2. This is
  intentional — partial success of an additive plan is usually recoverable;
  a transactional plan-wide rollback would require holding locks across the
  approval gate, which is worse.
- **No live schema diffing.** The planner is given the relevant DDL by the
  researcher; we do not connect to the DB to introspect schemas during
  planning. This avoids holding a read connection open during the planning
  step, and avoids the planner suggesting changes that would race against
  concurrent writes.
- **No automatic IAM token refresh inside a long-running statement.** IAM
  tokens are 15-minute lifetimes. If a single statement runs longer than
  that, the connection may be terminated. The `command_timeout_seconds`
  default of 60s keeps this bounded; longer statements should be split.
- **No retries on the executor side.** If a statement fails, the executor
  returns the failure and the orchestrator decides. The executor never
  retries autonomously — that would risk applying the same change twice.

## Where to make changes

- **Add a new server**: edit `servers.config.yaml`, add to `environments.<env>.servers[]`
  and add the database to `database_routing`. No code change.
- **Add a new DB type** (e.g. Snowflake): add a case to the connection factory
  in `skills/db-connection/SKILL.md` and an entry in the type table.
- **Tighten safety for a specific env**: edit the env block in config —
  `allow_destructive_ddl`, `require_dual_approval_for_destructive`,
  `max_rows_affected_data_fix`.
- **Add a new auth mode**: extend the `auth_mode` field handling in
  `skills/db-connection/SKILL.md`. Document the IAM/role requirements.
- **Change the dry-run policy**: edit `defaults.prod_dry_run_first` in
  config, and the phase ordering in `skills/db-execution/SKILL.md`.
