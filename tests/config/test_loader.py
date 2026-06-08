"""Tests for servers.config.yaml loader."""
import textwrap

import pytest

from jira_executioner.common.errors import ConfigError
from jira_executioner.config.loader import load_config


def write_config(tmp_path, content: str):
    p = tmp_path / "servers.config.yaml"
    p.write_text(textwrap.dedent(content))
    return p


def test_loads_minimal_config(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          dev:
            require_approval: true
            allow_destructive_ddl: true
            servers:
              - id: dev-1
                type: azure_sql
                host: dev.example.com
                port: 1433
                databases: [orders]
                auth_mode: sql_password
                secret_ref: env://DEV_1_DSN
    """)
    cfg = load_config(p)
    assert cfg.version == 1
    assert "dev" in cfg.environments
    assert len(cfg.environments["dev"].servers) == 1
    assert cfg.environments["dev"].servers[0].id == "dev-1"


def test_missing_secret_ref_for_password_auth(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          dev:
            require_approval: true
            allow_destructive_ddl: true
            servers:
              - id: dev-1
                type: azure_sql
                host: dev.example.com
                port: 1433
                databases: [orders]
                auth_mode: sql_password
    """)
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "secret_ref" in str(exc.value)


def test_partial_user_split_refused(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          prod:
            require_approval: true
            allow_destructive_ddl: false
            servers:
              - id: prod-1
                type: azure_sql
                host: prod.example.com
                port: 1433
                databases: [orders]
                auth_mode: sql_password
                secret_ref_readonly: azure_vault://kv/ro
    """)
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "BOTH" in str(exc.value) or "both" in str(exc.value).lower()


def test_full_user_split_accepted(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          prod:
            require_approval: true
            allow_destructive_ddl: false
            servers:
              - id: prod-1
                type: azure_sql
                host: prod.example.com
                port: 1433
                databases: [orders]
                auth_mode: sql_password
                secret_ref_readonly: azure_vault://kv/ro
                secret_ref_write: azure_vault://kv/rw
    """)
    cfg = load_config(p)
    srv = cfg.environments["prod"].servers[0]
    assert srv.uses_user_split


def test_token_auth_no_secret_required(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          prod:
            require_approval: true
            allow_destructive_ddl: false
            servers:
              - id: prod-1
                type: azure_sql
                host: prod.example.com
                port: 1433
                databases: [orders]
                auth_mode: managed_identity
    """)
    cfg = load_config(p)
    assert cfg.environments["prod"].servers[0].auth_mode == "managed_identity"


def test_bad_scheme_refused(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          dev:
            require_approval: true
            allow_destructive_ddl: true
            servers:
              - id: dev-1
                type: azure_sql
                host: dev.example.com
                port: 1433
                databases: [orders]
                auth_mode: sql_password
                secret_ref: vault://wrong-scheme/x
    """)
    with pytest.raises(ConfigError):
        load_config(p)


def test_wrong_version(tmp_path):
    p = write_config(tmp_path, """
        version: 2
        environments: {}
    """)
    with pytest.raises(ConfigError):
        load_config(p)


def test_unknown_env_name(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments:
          uat:
            require_approval: true
            allow_destructive_ddl: false
            servers: []
    """)
    with pytest.raises(ConfigError):
        load_config(p)


def test_defaults_applied(tmp_path):
    p = write_config(tmp_path, """
        version: 1
        environments: {}
    """)
    cfg = load_config(p)
    assert "READ_ONLY" in cfg.defaults.risk_classes
    assert cfg.defaults.risk_classes["READ_ONLY"].requires_approval is False
    assert cfg.defaults.risk_classes["HIGH"].requires_dual_approval is True
    assert "tier1" in cfg.defaults.tiers
    assert cfg.defaults.tiers["tier1"].requires_dual_approval is True
