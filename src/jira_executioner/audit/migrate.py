"""CLI to apply audit/schema.sql to your audit Postgres.

Usage:
    jte-audit-migrate                       # use audit_server from config
    jte-audit-migrate --dry-run             # print what would be applied
    jte-audit-migrate --check               # report whether the table exists
"""
from __future__ import annotations

import sys
from importlib import resources

import click

from ..config.loader import load_config
from ..db.connection import Phase, connection


@click.command()
@click.option("--config", "config_path", default=None, help="Path to servers.config.yaml")
@click.option("--dry-run", is_flag=True, help="Print the SQL without executing")
@click.option("--check", is_flag=True, help="Just check if the table exists")
def main(config_path: str | None, dry_run: bool, check: bool) -> None:
    cfg = load_config(config_path)
    if cfg.audit_server is None:
        click.echo("error: config has no audit_server block; cannot migrate", err=True)
        sys.exit(2)

    sql_path = resources.files("jira_executioner.audit").joinpath("schema.sql")
    sql = sql_path.read_text()

    if dry_run:
        click.echo(sql)
        return

    if check:
        with connection(
            server=cfg.audit_server.server,
            database=cfg.audit_server.database,
            phase=Phase.PREFLIGHT,
            ticket="audit-check",
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM information_schema.tables WHERE table_name = %s",
                    (cfg.audit_server.table,),
                )
                if cur.fetchone():
                    click.echo(f"OK: {cfg.audit_server.table} exists")
                else:
                    click.echo(f"MISSING: {cfg.audit_server.table} not found")
                    sys.exit(1)
        return

    with connection(
        server=cfg.audit_server.server,
        database=cfg.audit_server.database,
        phase=Phase.EXECUTE,
        ticket="audit-migrate",
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    click.echo(f"Applied schema to {cfg.audit_server.database}.{cfg.audit_server.table}")


if __name__ == "__main__":
    main()
