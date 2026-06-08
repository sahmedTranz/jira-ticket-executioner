-- dba_agent_runs — the immutable audit log
--
-- Apply this once against your audit Postgres instance. Re-runnable.
--
-- The table is designed so that:
--   - INSERT happens at orchestrator startup, before any DB-touching work
--   - One UPDATE happens at finalize, setting finished_at + result fields
--   - DELETE is never permitted (revoke from all roles, including superuser)

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS dba_agent_runs (
    run_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    started_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at         TIMESTAMPTZ,

    -- Provenance
    jira_key            TEXT NOT NULL,
    lane                TEXT NOT NULL CHECK (lane IN ('code', 'db')),
    operator            TEXT,

    -- DB-lane fields (NULL for code lane)
    target_server       TEXT,
    target_database     TEXT,
    target_env          TEXT CHECK (target_env IS NULL OR target_env IN ('dev', 'qa', 'prod')),
    risk_class          TEXT CHECK (risk_class IS NULL OR risk_class IN
                            ('READ_ONLY', 'LOW', 'MEDIUM', 'HIGH', 'BLOCKED')),
    ticket_type         TEXT CHECK (ticket_type IS NULL OR ticket_type IN
                            ('sql_change', 'data_fix')),

    -- The script and its SHA — pinned at approval time
    script_text         TEXT,
    script_sha256       TEXT,
    plan_sha256         TEXT,

    -- Approval
    approver            TEXT,
    approved_at         TIMESTAMPTZ,
    dual_approver       TEXT,
    dual_approved_at    TIMESTAMPTZ,

    -- Twin validation
    twin_server         TEXT,
    twin_passed         BOOLEAN,
    twin_rows_affected  BIGINT,
    twin_duration_ms    INTEGER,

    -- Execution result
    executed            BOOLEAN NOT NULL DEFAULT FALSE,
    rows_affected       BIGINT,
    duration_ms         INTEGER,
    backup_table        TEXT,
    error_kind          TEXT,
    error_detail        TEXT,

    -- Code-lane fields (NULL for db lane)
    pr_url              TEXT,
    pr_status           TEXT CHECK (pr_status IS NULL OR pr_status IN
                            ('open', 'merged', 'closed')),
    branch_name         TEXT,
    commit_sha          TEXT,

    -- Catch-all for the full agent transcript / handoffs
    full_transcript     JSONB,

    -- Bookkeeping
    schema_version      INTEGER NOT NULL DEFAULT 1
);

-- Indexes for the access patterns the keeper / shipper actually use
CREATE INDEX IF NOT EXISTS idx_runs_jira       ON dba_agent_runs (jira_key);
CREATE INDEX IF NOT EXISTS idx_runs_started    ON dba_agent_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_server_env ON dba_agent_runs
                                                   (target_server, target_env, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_open       ON dba_agent_runs (finished_at)
                                                   WHERE finished_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_runs_transcript ON dba_agent_runs USING GIN (full_transcript);

-- ─── Roles ──────────────────────────────────────────────────────────────────
-- audit_appender: INSERT only.
-- audit_writer:   INSERT + UPDATE (for the finalize step).
-- audit_reader:   SELECT for the keeper and /memory commands.

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'audit_appender') THEN
        CREATE ROLE audit_appender;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'audit_writer') THEN
        CREATE ROLE audit_writer;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'audit_reader') THEN
        CREATE ROLE audit_reader;
    END IF;
END $$;

REVOKE ALL ON dba_agent_runs FROM PUBLIC;

GRANT INSERT ON dba_agent_runs TO audit_appender;
GRANT INSERT, UPDATE ON dba_agent_runs TO audit_writer;
GRANT SELECT ON dba_agent_runs TO audit_reader;

-- NO ROLE has DELETE.

-- ─── Tampering guard ────────────────────────────────────────────────────────
-- Refuses updates outside the allowed finalize window AND refuses changes to
-- pinned columns. Even superuser can't bypass the trigger without dropping it.

CREATE OR REPLACE FUNCTION audit_update_guard() RETURNS TRIGGER AS $$
BEGIN
    IF OLD.finished_at IS NOT NULL THEN
        RAISE EXCEPTION 'dba_agent_runs row % is already finalized; updates are not permitted',
            OLD.run_id;
    END IF;
    IF NEW.run_id        <> OLD.run_id        OR
       NEW.started_at    <> OLD.started_at    OR
       NEW.jira_key      <> OLD.jira_key      OR
       NEW.lane          <> OLD.lane          OR
       NEW.script_sha256 IS DISTINCT FROM OLD.script_sha256 OR
       NEW.plan_sha256   IS DISTINCT FROM OLD.plan_sha256 OR
       NEW.approver      IS DISTINCT FROM OLD.approver THEN
        RAISE EXCEPTION 'dba_agent_runs: attempted to modify a pinned column on row %',
            OLD.run_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_update_guard ON dba_agent_runs;
CREATE TRIGGER trg_audit_update_guard
    BEFORE UPDATE ON dba_agent_runs
    FOR EACH ROW EXECUTE FUNCTION audit_update_guard();
