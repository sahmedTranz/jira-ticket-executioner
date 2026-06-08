"""dba_agent_runs writer.

Two operations:
    - open_run(): INSERT a new row, return run_id. Called at orchestrator start.
    - finalize_run(): UPDATE the row with results. Called at orchestrator end.

The DB-level trigger enforces that finalize can only happen once (finished_at
must be NULL going in). The trigger also blocks updates to pinned columns.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from ..config.loader import AuditServer, Config
from ..db.connection import Phase, open_connection


@dataclass
class RunStart:
    """Fields known at run-start, before any execution happens."""
    jira_key: str
    lane: str
    operator: Optional[str] = None
    target_server: Optional[str] = None
    target_database: Optional[str] = None
    target_env: Optional[str] = None
    risk_class: Optional[str] = None
    ticket_type: Optional[str] = None
    script_text: Optional[str] = None
    script_sha256: Optional[str] = None
    plan_sha256: Optional[str] = None
    approver: Optional[str] = None
    approved_at: Optional[datetime] = None
    dual_approver: Optional[str] = None
    dual_approved_at: Optional[datetime] = None


@dataclass
class RunFinalize:
    """Fields known at run-end. Any None values stay NULL in the DB."""
    finished_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    twin_server: Optional[str] = None
    twin_passed: Optional[bool] = None
    twin_rows_affected: Optional[int] = None
    twin_duration_ms: Optional[int] = None
    executed: bool = False
    rows_affected: Optional[int] = None
    duration_ms: Optional[int] = None
    backup_table: Optional[str] = None
    error_kind: Optional[str] = None
    error_detail: Optional[str] = None
    pr_url: Optional[str] = None
    pr_status: Optional[str] = None
    branch_name: Optional[str] = None
    commit_sha: Optional[str] = None
    full_transcript: Optional[dict] = None


class AuditWriter:
    """Wraps the audit Postgres connection. Construct from Config."""

    def __init__(self, config: Config) -> None:
        if config.audit_server is None:
            raise ValueError("Config has no audit_server; cannot write audit rows")
        self._audit_server: AuditServer = config.audit_server
        self._table = config.audit_server.table

    def open_run(self, start: RunStart) -> uuid.UUID:
        """Insert a new row. Returns the run_id."""
        run_id = uuid.uuid4()
        values = {
            "run_id": run_id,
            "started_at": datetime.now(timezone.utc),
            "jira_key": start.jira_key,
            "lane": start.lane,
            "operator": start.operator,
            "target_server": start.target_server,
            "target_database": start.target_database,
            "target_env": start.target_env,
            "risk_class": start.risk_class,
            "ticket_type": start.ticket_type,
            "script_text": start.script_text,
            "script_sha256": start.script_sha256,
            "plan_sha256": start.plan_sha256,
            "approver": start.approver,
            "approved_at": start.approved_at,
            "dual_approver": start.dual_approver,
            "dual_approved_at": start.dual_approved_at,
        }
        cols = ", ".join(values.keys())
        placeholders = ", ".join(["%s"] * len(values))
        sql = f"INSERT INTO {self._table} ({cols}) VALUES ({placeholders})"

        with self._open_audit_connection(Phase.EXECUTE) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(values.values()))
            conn.commit()
        return run_id

    def finalize_run(self, run_id: uuid.UUID, fin: RunFinalize) -> None:
        """Update the row with final results. DB trigger enforces single-shot."""
        updates = {
            "finished_at": fin.finished_at,
            "twin_server": fin.twin_server,
            "twin_passed": fin.twin_passed,
            "twin_rows_affected": fin.twin_rows_affected,
            "twin_duration_ms": fin.twin_duration_ms,
            "executed": fin.executed,
            "rows_affected": fin.rows_affected,
            "duration_ms": fin.duration_ms,
            "backup_table": fin.backup_table,
            "error_kind": fin.error_kind,
            "error_detail": fin.error_detail,
            "pr_url": fin.pr_url,
            "pr_status": fin.pr_status,
            "branch_name": fin.branch_name,
            "commit_sha": fin.commit_sha,
            "full_transcript": (
                json.dumps(fin.full_transcript) if fin.full_transcript is not None else None
            ),
        }
        set_clause = ", ".join(f"{k} = %s" for k in updates.keys())
        sql = f"UPDATE {self._table} SET {set_clause} WHERE run_id = %s"
        values = list(updates.values()) + [run_id]

        with self._open_audit_connection(Phase.EXECUTE) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, values)
                if cur.rowcount != 1:
                    raise RuntimeError(
                        f"finalize_run expected 1 row updated, got {cur.rowcount} "
                        f"(run_id={run_id}). Either the row was never opened or "
                        f"it was already finalized."
                    )
            conn.commit()

    def _open_audit_connection(self, phase: Phase):
        return open_connection(
            server=self._audit_server.server,
            database=self._audit_server.database,
            phase=phase,
            ticket="audit",
            connect_timeout=10,
        )
