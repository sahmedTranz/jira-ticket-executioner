---
name: db-execution
description: Executes SQL statements against a resolved connection with mandatory safety discipline — explicit transactions, dry-run via EXPLAIN/SHOWPLAN, row-count threshold checks, automatic backup of affected rows for data fixes, and rollback on any error. The only place SQL touches a live database in this system.
origin: organization
---

## Why this skill exists

Running SQL is the irreversible action in this entire pipeline. Every other
specialist produces text — plans, code, reviews, comments. This one mutates
your business data. The safety rails here are not negotiable; they are the
whole point of the skill.

## Two ticket types, two execution lanes

The classifier (see `skills/environment-routing`) tags each ticket as one of:

| Type | What it does | Safety profile |
|---|---|---|
| `sql_change` | DDL (`ALTER TABLE`, `CREATE INDEX`) and additive DML (`INSERT`) | Lower risk per-statement, blast radius limited to schema |
| `data_fix` | `UPDATE` / `DELETE` against rows that already exist | Higher risk — row-count discipline + backup mandatory |

Both lanes go through the same five-phase execution, but the `data_fix` lane
adds two extra gates (row-count estimate, backup).

## The six execution phases

```
1. Pre-flight       → 2. Dry-run       → 3. Twin validation (MEDIUM+ only) →
4. Backup (data_fix only) → 5. Execute → 6. Verify
```

If any phase fails, **rollback the open transaction** and emit a structured
failure record. No cleanup of past phases — the transaction wrapper handles it.

### Phase 1 — Pre-flight

Static checks on the SQL string. Runs without a DB connection.

- **Parse the SQL.** Use `sqlglot` for cross-dialect parsing (handles both
  T-SQL and PostgreSQL). Reject statements that don't parse.
- **Refuse forbidden statement combinations.** Refuse anything that runs
  multiple statement types in one batch — one statement per execution.
- **Refuse unbounded mutations.** For `UPDATE` and `DELETE`, walk the AST and
  refuse if there's no `WHERE` clause. This is a hard rule — the planner is
  not allowed to generate them and the executor is not allowed to run them,
  in any environment including dev.
- **Refuse destructive DDL** if the environment config says
  `allow_destructive_ddl: false`. Destructive = `DROP`, `TRUNCATE`,
  `ALTER ... DROP COLUMN`.
- **Refuse `SELECT *` in data-fix UPDATEs** (i.e. `UPDATE t SET col = (SELECT *
  FROM other)`). Force explicit column lists.
- **Statement timeout.** Set `SET LOCK_TIMEOUT 10000` (SQL Server) /
  `SET statement_timeout = '10s'` (Postgres) before any statement runs. A
  blocked DDL holding a schema lock in prod is worse than a failed run.
- **Emit a risk class.** Classify the statement into one of five buckets
  (table below). The class drives downstream policy: whether a twin dry-run
  is required, whether dual approval is required, what timeout to apply.

#### Risk classification table

| Class | Pattern | Examples |
|---|---|---|
| `READ_ONLY` | `SELECT`, `EXPLAIN`, system stored procs that don't mutate | `SELECT *`, `sp_help`, `EXPLAIN ANALYZE` |
| `LOW` | Single-row DML, idempotent ops, additive inserts to small tables | `UPDATE ... WHERE id = 1`, `INSERT INTO config_kv` |
| `MEDIUM` | Bulk DML estimated 2–1000 rows, index changes, statistics updates | `UPDATE orders SET ... WHERE batch_id = ...`, `CREATE INDEX`, `UPDATE STATISTICS` |
| `HIGH` | Schema changes, > 1000 estimated rows, anything touching tier1 columns | `ALTER TABLE ADD COLUMN`, `UPDATE` > 1000 rows, FK additions |
| `BLOCKED` | Unrecoverable / forbidden patterns | `TRUNCATE`, bare `DROP`, `DELETE` without WHERE, any forbidden regex from policy |

The class is determined by:

1. Statement type (SELECT → READ_ONLY; DDL → at least MEDIUM)
2. Estimated rows from the dry-run COUNT(*) (when available, drives HIGH threshold)
3. Pattern matching against the env's `forbidden_patterns` regex list (any
   match → BLOCKED regardless of other signals)
4. Whether the target table is in `policy.tier1_tables` (any DDL on tier1
   tables → HIGH minimum)

A statement classified `BLOCKED` causes the entire preflight to fail. No
further phases run. The audit row records the BLOCKED verdict and the
reason.

### Phase 2 — Dry-run

Always required in prod. Required in qa/dev when `defaults.prod_dry_run_first`
is set OR when the ticket type is `data_fix`.

**For DDL (`sql_change`):**

- SQL Server: `SET NOEXEC ON; <statement>; SET NOEXEC OFF;` — parses and
  compiles but doesn't execute.
- Postgres: open a transaction, run the statement, then `ROLLBACK`. Yes, this
  actually executes the DDL inside the transaction; Postgres DDL is
  transactional, so the rollback fully reverts it. Capture timing, lock waits,
  any warnings.

**For DML (`sql_change` INSERTs, `data_fix` UPDATE/DELETE):**

- SQL Server: `SET SHOWPLAN_XML ON; <statement>; SET SHOWPLAN_XML OFF;` —
  returns the estimated plan without execution.
- Postgres: `EXPLAIN (FORMAT JSON) <statement>;`

**For data fixes specifically, additionally:**

- Rewrite `UPDATE t SET ... WHERE <pred>` as `SELECT COUNT(*) FROM t WHERE
  <pred>` and run it. The count is the *estimated rows affected*. Same for
  `DELETE`.
- If the count exceeds `defaults.max_rows_affected_data_fix` (1000 by default),
  **block execution** and emit a `row_count_exceeded` error with the actual
  count. The operator has to either tighten the `WHERE` clause or raise the
  threshold in `servers.config.yaml` and re-approve.

The dry-run result gets posted to the Jira ticket as a comment, with the
estimated rows + the truncated plan. This is the artifact the approver looks
at before saying yes.

### Phase 3 — Twin validation

Required when the target server has a `twin:` declared in `servers.config.yaml`
AND either (a) the env config has
`require_twin_dry_run_for_medium_or_higher: true` AND the risk class is
`MEDIUM` / `HIGH` / `BLOCKED`, OR (b) the ticket type is `data_fix`. Otherwise
skipped.

The twin is a stage/dev server with the same schema and similar data shape.
You actually run the SQL there. If it fails on the twin, it never gets to prod.

Steps:

1. Open a *separate* connection to the twin server via `db-connection`. Tag
   the session as `jira-executor/<ticket>/twin`.
2. Begin a transaction.
3. Run the SQL — for real, not as a dry-run. The twin is meant to be hit.
4. Capture: rows affected, duration, any errors, any warnings.
5. **Roll back the transaction unconditionally.** The twin is for validation,
   not promotion. We never commit to the twin.
6. Close the twin connection.

The twin result joins the dry-run estimate in the approval payload. If the
twin throws an error (constraint violation, deadlock, syntax error on the
twin's schema version), the pipeline blocks with `twin_validation_failed`.
The operator either fixes the SQL or — if the twin's schema is known to
have drifted from prod — escalates with an explicit `--skip-twin` flag.

Twin validation does not catch every prod issue. Specifically:

- It does not catch data-volume issues (twin usually has less data).
- It does not catch lock contention with prod-only workloads.
- It does not catch issues that depend on prod-only feature flags.

What it does catch is the largest single category of failed prod changes:
**SQL that wouldn't have worked even in isolation.** Syntax errors, missing
columns, broken JOINs, type mismatches, constraint violations. These are
the ones that are most embarrassing in prod, and a twin run catches them all.

### Phase 4 — Backup (data_fix only)

Mandatory in prod when `require_backup_before_data_fix: true`. Optional in
dev/qa.

Before any `UPDATE` or `DELETE`, snapshot the affected rows into a backup
table:

**SQL Server:**

```sql
SELECT * INTO dbo.__backup_PROJ_1234_orders_20260521_141530
FROM dbo.orders WHERE <same predicate as the UPDATE/DELETE>;
```

**Postgres:**

```sql
CREATE TABLE __backup_PROJ_1234_orders_20260521_141530 AS
SELECT * FROM orders WHERE <same predicate>;
```

Naming convention: `__backup_<ticket>_<table>_<yyyymmdd>_<hhmmss>`. The double
underscore prefix is so DBAs scanning `information_schema.tables` can spot and
sweep these. The backup table is committed in its own transaction *before* the
main transaction opens — so even if the main change rolls back, the backup
stays.

Backup tables get a 14-day retention tag (in semantic memory) so the
memory-keeper can list them for cleanup later. The skill never deletes
backups automatically.

### Phase 5 — Execute

Open the explicit transaction. Run the statement. Capture rows affected,
duration, any warnings.

```python
with conn:
    with conn.cursor() as cur:
        cur.execute(statement)
        rows_affected = cur.rowcount
        # commit happens at outer `with` exit if no exception
```

For SQL Server, batch with `BEGIN TRY ... BEGIN CATCH` around the actual
statement so we capture `@@ERROR` and rollback explicitly even when the
driver doesn't surface it.

**Compare actual vs estimated rows.** If `rows_affected` differs from the
phase-2 estimate by more than 10%, log a warning and include it in the
verification record. (Don't auto-rollback — estimates can drift legitimately
between dry-run and execute, e.g. concurrent inserts. But surface it.)

### Phase 6 — Verify

Post-execution sanity checks, still inside the same transaction *if possible*.
(Some checks need to be after commit — see below.)

- **For DDL:** query `information_schema` / `sys.objects` to confirm the
  schema change is visible.
- **For data fixes:** run the inverse check. If you just ran `UPDATE t SET
  status='X' WHERE id IN (...)`, run `SELECT COUNT(*) FROM t WHERE id IN (...)
  AND status<>'X'` and confirm 0. If non-zero, that's a partial-success
  signal — flag it.
- **Constraint and index health:** for Postgres, check `pg_stat_user_indexes`
  / `pg_stat_user_tables` haven't gained unexpected dead tuples. For SQL
  Server, peek at `sys.dm_db_index_physical_stats` on the touched tables.

Verify runs inside the transaction so a failure rolls back the data change
too. Once verify passes, the outer transaction commits.

## Transaction discipline

Every statement runs inside an **explicit** transaction owned by this skill,
not the driver:

```python
# Pseudo-Python — the actual shape
conn = db_connection.open(server, ticket=ticket_key)
with conn.transaction() as tx:           # BEGIN
    preflight(stmt)
    dry_run_result = dry_run(stmt, tx)
    if ticket_type == "data_fix":
        backup_table = backup(stmt, tx)   # actually commits in its own tx
    exec_result = execute(stmt, tx)
    verify(stmt, exec_result, tx)
    # commit on `with` exit
```

If any step raises, the transaction rolls back. No partial state.

Three places where this gets nuanced:

1. **Postgres DDL is transactional, SQL Server DDL mostly isn't.** For SQL
   Server, the BEGIN/COMMIT around DDL is best-effort — operations like
   `CREATE INDEX` with `ONLINE=ON` don't fully participate. The execution
   record notes this.
2. **The backup table commits separately** (phase 3) so a rollback of the
   change doesn't lose the backup.
3. **Long-running operations break the timeout model.** Statements estimated
   over `command_timeout_seconds` in dry-run get blocked and require the
   operator to either raise the timeout or split the work.

## Output schema — `execution_record_v1`

```yaml
execution_record_v1:
  ticket: PROJ-1234
  environment: prod
  server_id: prod-azure-sql-orders
  database: orders
  ticket_type: sql_change | data_fix
  statement_sha256: <hex>          # of the canonicalized SQL
  phases:
    preflight:
      passed: true
      issues: []
    dry_run:
      passed: true
      estimated_rows: 412
      plan_truncated: |
        <first 2000 chars of plan>
      duration_ms: 87
    backup:
      ran: true
      backup_table: __backup_PROJ_1234_orders_20260521_141530
      rows_backed_up: 412
    execute:
      ran: true
      rows_affected: 415         # 0.7% drift from estimate, acceptable
      duration_ms: 124
      warnings: []
    verify:
      passed: true
      checks_run: [post_state_count, constraint_health]
  committed: true
  duration_total_ms: 318
```

## Rollback semantics

A failure in any phase rolls back the *change* transaction but **leaves the
backup table in place**. The ticket comment after a rollback says exactly what
state the DB is in:

> Execution failed in phase 4 (execute). Transaction rolled back. No data
> changed. Backup table `__backup_PROJ_1234_orders_20260521_141530` was
> created in phase 3 and retains 412 rows — drop it manually after triage.

## What this skill refuses to do

These are hardcoded; no flag turns them on:

- Run multiple statements per execution.
- Run `UPDATE` or `DELETE` without a `WHERE` clause, in any environment.
- Run a statement whose dry-run estimate exceeds `max_rows_affected_data_fix`
  unless the threshold is raised in config AND re-approved.
- Run destructive DDL where `allow_destructive_ddl: false`.
- Connect with `autocommit=True`.
- Log a connection string, secret, or token. The redaction helpers in
  db-connection wrap these.
- Suppress an error from any phase. If verify fails, the execution rolls back
  even though execute succeeded.

## What this skill does not do

- It does not decide *which* server to connect to. That's
  `environment-routing`.
- It does not write SQL. That's the planner.
- It does not post to Jira or open PRs. That's the shipper (now branched —
  the db-shipper variant handles execution-record-to-Jira posting).
- It does not approve. Approval is gathered by the orchestrator before this
  skill is invoked.
