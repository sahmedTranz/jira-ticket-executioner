"""Load and validate servers.config.yaml.

This is the only module that reads the config file. Everything downstream
consumes the typed `Config` object — no other code re-parses YAML.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional

import yaml

from ..common.errors import ConfigError

ServerType = Literal[
    "azure_sql", "azure_postgres",
    "aws_rds_sql", "aws_rds_postgres", "aws_aurora_postgres", "aws_aurora_mysql",
]
EnvName = Literal["dev", "qa", "prod"]
TierName = Literal["tier1", "tier2", "tier3"]
RiskClass = Literal["READ_ONLY", "LOW", "MEDIUM", "HIGH", "BLOCKED"]
AuthMode = Literal["sql_password", "password", "entra_token", "managed_identity", "iam"]


@dataclass(frozen=True)
class Server:
    id: str
    type: ServerType
    host: str
    port: int
    databases: tuple[str, ...]
    auth_mode: AuthMode
    secret_ref: Optional[str] = None
    secret_ref_readonly: Optional[str] = None
    secret_ref_write: Optional[str] = None
    twin: Optional[str] = None
    tier: Optional[TierName] = None

    def __post_init__(self) -> None:
        has_token_auth = self.auth_mode in ("entra_token", "managed_identity", "iam")
        has_any_secret = any([self.secret_ref, self.secret_ref_readonly, self.secret_ref_write])
        if not has_token_auth and not has_any_secret:
            raise ConfigError(
                f"Server {self.id!r}: auth_mode {self.auth_mode!r} requires a secret_ref"
            )
        has_ro = self.secret_ref_readonly is not None
        has_rw = self.secret_ref_write is not None
        if has_ro != has_rw:
            raise ConfigError(
                f"Server {self.id!r}: secret_ref_readonly and secret_ref_write must "
                "BOTH be set, or neither"
            )
        for ref in (self.secret_ref, self.secret_ref_readonly, self.secret_ref_write):
            if ref is not None and not ref.startswith(
                ("env://", "azure_vault://", "aws_secrets://")
            ):
                raise ConfigError(
                    f"Server {self.id!r}: secret_ref {ref!r} must start with "
                    "env://, azure_vault://, or aws_secrets://"
                )

    @property
    def uses_user_split(self) -> bool:
        return self.secret_ref_readonly is not None and self.secret_ref_write is not None


@dataclass(frozen=True)
class RiskClassPolicy:
    requires_approval: bool = True
    requires_dual_approval: bool = False
    requires_twin: bool = False
    command_timeout_seconds: int = 60
    execution_refused: bool = False


@dataclass(frozen=True)
class TierPolicy:
    requires_dual_approval: bool = False
    requires_twin: bool = False
    audit_retention_days: int = 365


@dataclass(frozen=True)
class Environment:
    name: EnvName
    require_approval: bool
    allow_destructive_ddl: bool
    require_dual_approval_for_destructive: bool
    require_backup_before_data_fix: bool
    require_twin_dry_run_for_medium_or_higher: bool
    servers: tuple[Server, ...]


@dataclass(frozen=True)
class Defaults:
    connection_timeout_seconds: int = 10
    command_timeout_seconds: int = 60
    prod_dry_run_first: bool = True
    max_rows_affected_data_fix: int = 1000
    risk_classes: dict[RiskClass, RiskClassPolicy] = field(default_factory=dict)
    tiers: dict[TierName, TierPolicy] = field(default_factory=dict)
    forbidden_patterns: tuple[str, ...] = ()
    tier1_tables: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuditServer:
    server: Server
    database: str = "executioner_audit"
    table: str = "dba_agent_runs"


@dataclass(frozen=True)
class Config:
    version: int
    defaults: Defaults
    environments: dict[EnvName, Environment]
    database_routing: dict[str, dict]
    audit_server: Optional[AuditServer] = None

    def get_server(self, server_id: str) -> Server:
        for env in self.environments.values():
            for srv in env.servers:
                if srv.id == server_id:
                    return srv
        raise ConfigError(f"Unknown server_id: {server_id!r}")

    def get_environment_for_server(self, server_id: str) -> EnvName:
        for env_name, env in self.environments.items():
            for srv in env.servers:
                if srv.id == server_id:
                    return env_name
        raise ConfigError(f"Unknown server_id: {server_id!r}")


_DEFAULT_RISK_POLICIES: dict[RiskClass, RiskClassPolicy] = {
    "READ_ONLY": RiskClassPolicy(requires_approval=False, command_timeout_seconds=30),
    "LOW": RiskClassPolicy(requires_approval=True, command_timeout_seconds=30),
    "MEDIUM": RiskClassPolicy(requires_approval=True, requires_twin=True,
                              command_timeout_seconds=60),
    "HIGH": RiskClassPolicy(requires_approval=True, requires_dual_approval=True,
                            requires_twin=True, command_timeout_seconds=300),
    "BLOCKED": RiskClassPolicy(execution_refused=True),
}

_DEFAULT_TIER_POLICIES: dict[TierName, TierPolicy] = {
    "tier1": TierPolicy(requires_dual_approval=True, requires_twin=True,
                        audit_retention_days=2555),
    "tier2": TierPolicy(audit_retention_days=1095, requires_twin=True),
    "tier3": TierPolicy(audit_retention_days=365),
}


def load_config(path: Optional[str | Path] = None) -> Config:
    """Read servers.config.yaml and return a validated Config."""
    if path is None:
        path = os.environ.get("JTE_CONFIG_PATH", "servers.config.yaml")
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"Config file not found: {path}")

    with path.open() as f:
        raw = yaml.safe_load(f)

    if not isinstance(raw, dict):
        raise ConfigError(f"Config root must be a mapping; got {type(raw).__name__}")
    if raw.get("version") != 1:
        raise ConfigError(f"Config version must be 1; got {raw.get('version')!r}")

    defaults = _parse_defaults(raw.get("defaults", {}) or {})

    envs_raw = raw.get("environments", {}) or {}
    environments: dict[EnvName, Environment] = {}
    for env_name, env_data in envs_raw.items():
        if env_name not in ("dev", "qa", "prod"):
            raise ConfigError(f"Unknown environment name: {env_name!r}")
        environments[env_name] = _parse_environment(env_name, env_data)  # type: ignore[arg-type]

    audit_server = None
    audit_raw = raw.get("audit_server")
    if audit_raw is not None:
        audit_server = AuditServer(
            server=_parse_server(audit_raw["server"]),
            database=audit_raw.get("database", "executioner_audit"),
            table=audit_raw.get("table", "dba_agent_runs"),
        )

    return Config(
        version=1,
        defaults=defaults,
        environments=environments,
        database_routing=raw.get("database_routing", {}) or {},
        audit_server=audit_server,
    )


def _parse_defaults(raw: dict) -> Defaults:
    risk_raw = raw.get("risk_classes", {}) or {}
    risk_classes = dict(_DEFAULT_RISK_POLICIES)
    for cls_name, policy_raw in risk_raw.items():
        if cls_name not in risk_classes:
            raise ConfigError(f"Unknown risk_class: {cls_name!r}")
        risk_classes[cls_name] = RiskClassPolicy(**(policy_raw or {}))

    tiers_raw = raw.get("tiers", {}) or {}
    tiers = dict(_DEFAULT_TIER_POLICIES)
    for tier_name, policy_raw in tiers_raw.items():
        if tier_name not in tiers:
            raise ConfigError(f"Unknown tier: {tier_name!r}")
        tiers[tier_name] = TierPolicy(**(policy_raw or {}))

    return Defaults(
        connection_timeout_seconds=raw.get("connection_timeout_seconds", 10),
        command_timeout_seconds=raw.get("command_timeout_seconds", 60),
        prod_dry_run_first=raw.get("prod_dry_run_first", True),
        max_rows_affected_data_fix=raw.get("max_rows_affected_data_fix", 1000),
        risk_classes=risk_classes,
        tiers=tiers,
        forbidden_patterns=tuple(raw.get("forbidden_patterns", []) or []),
        tier1_tables=tuple(raw.get("tier1_tables", []) or []),
    )


def _parse_environment(name: EnvName, raw: dict) -> Environment:
    servers = tuple(_parse_server(s) for s in raw.get("servers", []) or [])
    return Environment(
        name=name,
        require_approval=raw.get("require_approval", True),
        allow_destructive_ddl=raw.get("allow_destructive_ddl", False),
        require_dual_approval_for_destructive=raw.get(
            "require_dual_approval_for_destructive", False
        ),
        require_backup_before_data_fix=raw.get("require_backup_before_data_fix", False),
        require_twin_dry_run_for_medium_or_higher=raw.get(
            "require_twin_dry_run_for_medium_or_higher", False
        ),
        servers=servers,
    )


def _parse_server(raw: dict) -> Server:
    try:
        return Server(
            id=raw["id"],
            type=raw["type"],
            host=raw["host"],
            port=raw["port"],
            databases=tuple(raw.get("databases", [])),
            auth_mode=raw["auth_mode"],
            secret_ref=raw.get("secret_ref"),
            secret_ref_readonly=raw.get("secret_ref_readonly"),
            secret_ref_write=raw.get("secret_ref_write"),
            twin=raw.get("twin"),
            tier=raw.get("tier"),
        )
    except KeyError as e:
        raise ConfigError(f"Server entry missing required field: {e}") from e
