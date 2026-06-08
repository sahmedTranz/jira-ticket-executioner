"""Connection factory with user-split support.

The execution phase determines which DB user gets used:

    PREFLIGHT, DRY_RUN, VERIFY    → readonly user
    TWIN                          → write user on the twin server (we mutate then roll back)
    BACKUP                        → write user (creates the __backup_* table)
    EXECUTE                       → write user (the actual change)

For servers without a user split (legacy single secret_ref), the same user
handles every phase — the safety property is reduced but the code path is the
same. New deployments should use the split.

Every connection:
    - is opened with autocommit=False
    - tags the session with `jira-executor/<ticket>/<phase>`
    - enforces TLS at the driver level
    - has connect_timeout from config
"""
from __future__ import annotations

import json
import struct
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterator, Optional

from ..common.errors import PipelineError
from ..common.secret import Secret
from ..config.loader import Server
from ..config.secrets import resolve as resolve_secret


class Phase(str, Enum):
    PREFLIGHT = "preflight"
    DRY_RUN = "dry_run"
    TWIN = "twin"
    BACKUP = "backup"
    EXECUTE = "execute"
    VERIFY = "verify"

    @property
    def needs_write(self) -> bool:
        return self in (Phase.TWIN, Phase.BACKUP, Phase.EXECUTE)


@dataclass(frozen=True)
class ConnectionHandle:
    """Wrapper around a driver connection. The raw driver object lives inside;
    callers go through .cursor() and .close()."""
    server_id: str
    database: str
    type: str
    phase: Phase
    ticket: str
    app_name: str
    _driver_conn: Any

    def __repr__(self) -> str:
        return (
            f"<ConnHandle server={self.server_id!r} db={self.database!r} "
            f"phase={self.phase.value} ticket={self.ticket!r}>"
        )

    def cursor(self) -> Any:
        return self._driver_conn.cursor()

    def commit(self) -> None:
        self._driver_conn.commit()

    def rollback(self) -> None:
        self._driver_conn.rollback()

    def close(self) -> None:
        try:
            self._driver_conn.close()
        except Exception:
            pass


def open_connection(
    server: Server,
    database: str,
    phase: Phase,
    ticket: str,
    connect_timeout: int = 10,
) -> ConnectionHandle:
    """Open a connection to (server, database) for the given phase."""
    if database not in server.databases:
        raise PipelineError(  # type: ignore[misc]
            kind="invalid_database",
            detail=f"Database {database!r} is not configured for server {server.id!r}",
        )

    secret = _resolve_secret_for_phase(server, phase)
    app_name = f"jira-executor/{ticket}/{phase.value}"

    if server.type in ("azure_sql", "aws_rds_sql"):
        driver_conn = _open_sqlserver(server, database, phase, secret, app_name, connect_timeout)
    elif server.type in ("azure_postgres", "aws_rds_postgres", "aws_aurora_postgres"):
        driver_conn = _open_postgres(server, database, phase, secret, app_name, connect_timeout)
    elif server.type == "aws_aurora_mysql":
        driver_conn = _open_mysql(server, database, phase, secret, app_name, connect_timeout)
    else:
        raise PipelineError(
            kind="unknown_server_type",
            detail=f"Server type {server.type!r} is not supported",
        )

    return ConnectionHandle(
        server_id=server.id,
        database=database,
        type=server.type,
        phase=phase,
        ticket=ticket,
        app_name=app_name,
        _driver_conn=driver_conn,
    )


@contextmanager
def connection(
    server: Server,
    database: str,
    phase: Phase,
    ticket: str,
    connect_timeout: int = 10,
) -> Iterator[ConnectionHandle]:
    """Context manager: rolls back on exception, closes always."""
    handle = open_connection(server, database, phase, ticket, connect_timeout)
    try:
        yield handle
    except Exception:
        handle.rollback()
        raise
    finally:
        handle.close()


def _resolve_secret_for_phase(server: Server, phase: Phase) -> Optional[Secret]:
    """Pick the right secret_ref for this phase, resolve it, return the Secret."""
    if server.auth_mode in ("managed_identity",):
        return None

    if server.uses_user_split:
        ref = server.secret_ref_write if phase.needs_write else server.secret_ref_readonly
        if ref is None:
            raise PipelineError(
                kind="config_invalid",
                detail=f"Server {server.id!r} user split is incomplete",
            )
    else:
        ref = server.secret_ref
        if ref is None and server.auth_mode not in ("entra_token", "iam"):
            raise PipelineError(
                kind="config_invalid",
                detail=f"Server {server.id!r} has no secret_ref",
            )

    if ref is None:
        return None
    return resolve_secret(ref)


def _open_sqlserver(
    server: Server, database: str, phase: Phase,
    secret: Optional[Secret], app_name: str, connect_timeout: int,
) -> Any:
    try:
        import pyodbc
    except ImportError as e:
        raise PipelineError(
            kind="driver_missing",
            detail=f"pyodbc not installed; cannot connect to {server.id!r}",
        ) from e

    application_intent = "ReadOnly" if (
        server.type == "azure_sql" and not phase.needs_write
    ) else "ReadWrite"

    base_dsn = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={server.host},{server.port};"
        f"DATABASE={database};"
        f"Encrypt=yes;TrustServerCertificate=no;"
        f"Connection Timeout={connect_timeout};"
        f"APP={app_name};"
        f"ApplicationIntent={application_intent};"
    )

    if server.auth_mode == "sql_password":
        assert secret is not None
        creds = _parse_creds(secret.reveal(), prefer_keys=("username", "password"))
        dsn = base_dsn + f"UID={creds['username']};PWD={creds['password']};"
        return pyodbc.connect(dsn, timeout=connect_timeout, autocommit=False)

    if server.auth_mode in ("entra_token", "managed_identity"):
        token = _get_azure_sql_token()
        SQL_COPT_SS_ACCESS_TOKEN = 1256
        token_bytes = token.encode("utf-16-le")
        token_struct = struct.pack(f"=i{len(token_bytes)}s", len(token_bytes), token_bytes)
        return pyodbc.connect(
            base_dsn, timeout=connect_timeout, autocommit=False,
            attrs_before={SQL_COPT_SS_ACCESS_TOKEN: token_struct},
        )

    raise PipelineError(
        kind="auth_mode_unsupported",
        detail=f"auth_mode {server.auth_mode!r} not supported for {server.type!r}",
    )


def _get_azure_sql_token() -> str:
    from azure.identity import DefaultAzureCredential
    cred = DefaultAzureCredential()
    return cred.get_token("https://database.windows.net/.default").token


def _open_postgres(
    server: Server, database: str, phase: Phase,
    secret: Optional[Secret], app_name: str, connect_timeout: int,
) -> Any:
    try:
        import psycopg
    except ImportError as e:
        raise PipelineError(
            kind="driver_missing",
            detail=f"psycopg not installed; cannot connect to {server.id!r}",
        ) from e

    if server.auth_mode == "password":
        assert secret is not None
        creds = _parse_creds(secret.reveal(), prefer_keys=("username", "password"))
        conn = psycopg.connect(
            host=server.host, port=server.port, dbname=database,
            user=creds["username"], password=creds["password"],
            sslmode="require", connect_timeout=connect_timeout,
            application_name=app_name, autocommit=False,
        )
    elif server.auth_mode == "entra_token":
        token = _get_azure_postgres_token()
        username = _get_entra_username(secret)
        conn = psycopg.connect(
            host=server.host, port=server.port, dbname=database,
            user=username, password=token,
            sslmode="require", connect_timeout=connect_timeout,
            application_name=app_name, autocommit=False,
        )
    elif server.auth_mode == "iam":
        username = _get_iam_username(secret)
        token = _get_rds_iam_token(server.host, server.port, username, region=None)
        conn = psycopg.connect(
            host=server.host, port=server.port, dbname=database,
            user=username, password=token,
            sslmode="require", connect_timeout=connect_timeout,
            application_name=app_name, autocommit=False,
        )
    else:
        raise PipelineError(
            kind="auth_mode_unsupported",
            detail=f"auth_mode {server.auth_mode!r} not supported for Postgres",
        )

    # Belt-and-suspenders read-only at transaction level for read phases
    if not phase.needs_write:
        with conn.cursor() as cur:
            cur.execute("SET default_transaction_read_only = on")
        conn.commit()

    return conn


def _get_azure_postgres_token() -> str:
    from azure.identity import DefaultAzureCredential
    cred = DefaultAzureCredential()
    return cred.get_token("https://ossrdbms-aad.database.windows.net/.default").token


def _get_entra_username(secret: Optional[Secret]) -> str:
    if secret is None:
        raise PipelineError(
            kind="config_invalid",
            detail="entra_token auth on Postgres needs a secret_ref carrying the username",
        )
    creds = _parse_creds(secret.reveal(), prefer_keys=("username",))
    return creds["username"]


def _get_iam_username(secret: Optional[Secret]) -> str:
    if secret is None:
        raise PipelineError(
            kind="config_invalid",
            detail="iam auth needs a secret_ref carrying the DB username",
        )
    creds = _parse_creds(secret.reveal(), prefer_keys=("username",))
    return creds["username"]


def _get_rds_iam_token(host: str, port: int, username: str, region: Optional[str]) -> str:
    import boto3
    rds = boto3.client("rds", region_name=region)
    return rds.generate_db_auth_token(
        DBHostname=host, Port=port, DBUsername=username, Region=region,
    )


def _open_mysql(
    server: Server, database: str, phase: Phase,
    secret: Optional[Secret], app_name: str, connect_timeout: int,
) -> Any:
    try:
        import pymysql
    except ImportError as e:
        raise PipelineError(
            kind="driver_missing",
            detail=f"pymysql not installed; cannot connect to {server.id!r}",
        ) from e

    if server.auth_mode == "password":
        assert secret is not None
        creds = _parse_creds(secret.reveal(), prefer_keys=("username", "password"))
        password = creds["password"]
        username = creds["username"]
    elif server.auth_mode == "iam":
        username = _get_iam_username(secret)
        password = _get_rds_iam_token(server.host, server.port, username, region=None)
    else:
        raise PipelineError(
            kind="auth_mode_unsupported",
            detail=f"auth_mode {server.auth_mode!r} not supported for MySQL",
        )

    return pymysql.connect(
        host=server.host, port=server.port, db=database,
        user=username, password=password,
        ssl={"ca": None},
        connect_timeout=connect_timeout,
        program_name=app_name[:48],
        autocommit=False,
    )


def _parse_creds(raw: str, prefer_keys: tuple[str, ...]) -> dict[str, Any]:
    """Parse a secret value that's either a JSON blob or a DSN-style string."""
    raw = raw.strip()
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if all(k in data for k in prefer_keys):
                return data
        except json.JSONDecodeError:
            pass
    out: dict[str, str] = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip().lower()
            v = v.strip()
            if k in ("uid", "user"): out["username"] = v
            elif k in ("pwd", "password"): out["password"] = v
            elif k in ("server", "host"): out["host"] = v
            elif k == "database" or k == "dbname": out["database"] = v
    return out
