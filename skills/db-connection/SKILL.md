---
name: db-connection
description: Loads servers.config.yaml, resolves secret_ref URIs from env / Azure Key Vault / AWS Secrets Manager, and returns connection objects for Azure SQL, Azure Postgres, AWS RDS SQL Server, AWS RDS Postgres, AWS Aurora Postgres, and AWS Aurora MySQL. The only place credentials touch memory in this system.
origin: organization
---

## Why this skill exists

Every other skill and agent that needs to talk to a database goes through this
one. Centralizing config + secret resolution + driver choice gives us:

- one place to audit credential access
- one place to enforce connection-time policy (TLS, timeouts, app name tagging)
- one place to redact when something gets logged
- composability — agents stay declarative ("connect to the orders DB in qa")
  and never see a driver, a DSN, or a password

## Inputs

The skill is invoked with a resolved server reference, not raw config:

```yaml
server:
  id: prod-azure-sql-orders
  type: azure_sql
  host: prod-sqlserver-01.database.windows.net
  port: 1433
  database: orders        # the SPECIFIC db this connection targets
  auth_mode: managed_identity
  secret_ref: azure_vault://prod-kv-eastus/prod-azure-sql-orders   # optional for token modes
purpose: dry_run | execute | backup
ticket: PROJ-1234         # tagged into app-name + session context
```

## Config loading

1. Load `servers.config.yaml` from the repo root.
2. Validate against the schema (see below). Fail loudly on unknown keys, unknown
   `type` values, or `secret_ref` URIs that don't parse.
3. Apply `defaults:` to every server unless overridden.
4. Cache the parsed config in memory; reload on file mtime change.

## Secret resolution

`secret_ref` is a URI. Parse the scheme, dispatch:

### `env://VAR_NAME`

```python
value = os.environ.get(var_name)
if not value:
    raise SecretNotFound(f"env var {var_name} not set")
```

### `azure_vault://<vault-name>/<secret-name>`

```python
from azure.identity import DefaultAzureCredential
from azure.keyvault.secrets import SecretClient
cred = DefaultAzureCredential()
client = SecretClient(vault_url=f"https://{vault_name}.vault.azure.net", credential=cred)
value = client.get_secret(secret_name).value
```

### `aws_secrets://<region>/<secret-name>`

```python
import boto3
client = boto3.client("secretsmanager", region_name=region)
value = client.get_secret_value(SecretId=secret_name)["SecretString"]
```

The resolver returns the raw string. The connection factory parses it as JSON
first; if that fails, it treats it as a connection string.

### Cache

In-memory dict keyed by `secret_ref`, 5-minute TTL. Plain dict + `time.monotonic()`,
no external cache. Never written to disk.

### Redaction

The resolved secret string is wrapped in a `Secret` class whose `__repr__` and
`__str__` return `"<redacted secret_ref=...>"`. Only `.reveal()` returns the
raw value. Any place that logs a connection must log `repr(conn)` (which strips
the password from the DSN) — see the redaction helpers below.

## Connection factory — one path per DB type

### `azure_sql` / `aws_rds_sql`

Driver: `pyodbc` with ODBC Driver 18 for SQL Server.

```python
import pyodbc
conn_str = build_odbc_string(server, secret)
conn_str += f";APP=jira-executor/{ticket};"
conn = pyodbc.connect(conn_str, timeout=server.connection_timeout_seconds, autocommit=False)
```

**Entra ID token auth (Azure SQL):**

```python
from azure.identity import DefaultAzureCredential
token = DefaultAzureCredential().get_token("https://database.windows.net/.default").token
# pyodbc accepts the token via the SQL_COPT_SS_ACCESS_TOKEN connect attribute
SQL_COPT_SS_ACCESS_TOKEN = 1256
token_bytes = token.encode("utf-16-le")
token_struct = struct.pack(f"=i{len(token_bytes)}s", len(token_bytes), token_bytes)
conn = pyodbc.connect(conn_str_no_password, attrs_before={SQL_COPT_SS_ACCESS_TOKEN: token_struct})
```

**IAM auth (AWS RDS SQL Server):** not supported by AWS for SQL Server in the
classic sense — use Secrets Manager + rotation instead.

### `azure_postgres` / `aws_rds_postgres` / `aws_aurora_postgres`

Driver: `psycopg2`.

```python
import psycopg2
conn = psycopg2.connect(
    host=host, port=port, dbname=database, user=user, password=password,
    sslmode="require", connect_timeout=server.connection_timeout_seconds,
    application_name=f"jira-executor/{ticket}",
)
```

**IAM auth (AWS RDS / Aurora Postgres):**

```python
import boto3
rds = boto3.client("rds", region_name=region)
token = rds.generate_db_auth_token(DBHostname=host, Port=port, DBUsername=user, Region=region)
# token is the password — but expires in 15 min, so generate fresh per connection
conn = psycopg2.connect(host=host, port=port, dbname=database, user=user,
                        password=token, sslmode="require",
                        application_name=f"jira-executor/{ticket}")
```

**Entra token auth (Azure Postgres):**

```python
token = DefaultAzureCredential().get_token("https://ossrdbms-aad.database.windows.net/.default").token
conn = psycopg2.connect(host=host, port=port, dbname=database,
                        user=server["entra_user"], password=token,
                        sslmode="require", application_name=f"jira-executor/{ticket}")
```

### `aws_aurora_mysql`

Driver: `pymysql`. IAM auth same shape as Postgres (`generate_db_auth_token`)
but with `Port=3306` and the token used as the password to `pymysql.connect`.

## Required policy on every connection

These apply regardless of DB type:

1. **TLS required.** Connections that don't negotiate TLS fail closed. For
   ODBC: `Encrypt=yes;TrustServerCertificate=no;`. For libpq: `sslmode=require`
   minimum, `verify-full` preferred.
2. **`autocommit=False`.** Every execution runs inside an explicit transaction
   that the db-execution skill controls. Never let the driver auto-commit.
3. **`application_name` / `APP` is set.** Every session tags itself with
   `jira-executor/<ticket-key>` so DBAs can see in `pg_stat_activity` /
   `sys.dm_exec_sessions` who's running what.
4. **`connect_timeout` from defaults.** Slow handshakes shouldn't block the
   orchestrator forever.

## Connection scope and pooling

**No pooling across tickets.** A connection is opened for one ticket's
execution and closed when the ticket finishes (success or failure). The
audit trail benefits from short-lived, ticket-tagged connections more than
the latency benefits from pooling.

Within a single ticket, the same connection is reused for dry-run → backup →
execute → verify, so they all sit inside one session and share temp tables.

## Output

```yaml
connection_handle:
  server_id: prod-azure-sql-orders
  database: orders
  type: azure_sql
  session_id: <db-side session id>
  app_name: jira-executor/PROJ-1234
  opened_at: <ISO timestamp>
  tls: true
  auth_mode: managed_identity
  __repr__: "<azure_sql conn server=prod-azure-sql-orders db=orders session=...>"
```

The actual driver connection object lives inside this wrapper; agents see the
descriptor, the execution skill gets `.cursor()`.

## Error envelope

Connection failures return a structured error, not an exception bubble:

```yaml
error:
  kind: connection_failed | secret_not_found | tls_failed | auth_failed | timeout
  server_id: prod-azure-sql-orders
  detail: <human-readable, no secrets>
  retryable: true | false
```

## Required schema validation

Reject the config at load time if:

- An environment has `require_approval: false` AND a server with `type` in
  `{azure_sql, aws_rds_sql, ...}` AND environment name in `{qa, prod}` — fail
  closed; production-shaped configs must require approval.
- A `secret_ref` doesn't match `^(env|azure_vault|aws_secrets)://`.
- An auth_mode is incompatible with the type (e.g. `iam` on Azure SQL).
- A server's databases list is empty.
