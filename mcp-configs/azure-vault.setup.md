# Azure Key Vault setup

This system reads secrets from Azure Key Vault using `secret_ref:
azure_vault://<vault-name>/<secret-name>` URIs in `servers.config.yaml`.

## What gets stored in Key Vault

Each secret can be either a connection string OR a JSON blob:

**Option A — connection string** (simplest, recommended for SQL Server):

```
DRIVER={ODBC Driver 18 for SQL Server};SERVER=qa-sqlserver-01.database.windows.net,1433;DATABASE=orders;UID=svc_executor;PWD=...;Encrypt=yes;TrustServerCertificate=no;
```

**Option B — JSON blob** (when you want fields the resolver can recompose):

```json
{
  "username": "svc_executor",
  "password": "...",
  "host": "qa-sqlserver-01.database.windows.net",
  "port": 1433,
  "database": "orders",
  "extra": {"Encrypt": "yes", "TrustServerCertificate": "no"}
}
```

The `db-connection` skill detects which one it got and handles both.

## Authentication

The vault resolver uses `DefaultAzureCredential` from `azure-identity`. It tries,
in order:

1. `EnvironmentCredential` — picks up `AZURE_TENANT_ID` / `AZURE_CLIENT_ID` /
   `AZURE_CLIENT_SECRET` from `.env` (use this in CI with a service principal)
2. `ManagedIdentityCredential` — if running on Azure (App Service, AKS, etc)
3. `AzureCliCredential` — picks up your local `az login` session
4. `AzurePowerShellCredential`
5. `VisualStudioCodeCredential`

For local dev: just run `az login` once. For production: prefer managed
identity. Avoid service principals with long-lived secrets unless you have to.

## Required role assignment

The identity running the resolver needs **Key Vault Secrets User** (built-in
role) on the vault, or a custom role with `Microsoft.KeyVault/vaults/secrets/getSecret/action`
permission.

```bash
# Example: grant your user "Secrets User" on the qa vault
az role assignment create \
  --assignee you@company.com \
  --role "Key Vault Secrets User" \
  --scope "/subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.KeyVault/vaults/qa-kv-eastus"
```

## How `entra_token` and `managed_identity` auth modes work

These two `auth_mode` values bypass `secret_ref` for the *credential* portion —
they connect to the DB using an Entra ID (Azure AD) access token instead of a
password. The `secret_ref` may then point at a JSON blob containing only the
host/port/database (no password) OR be omitted if those come from the config.

For Azure SQL with `auth_mode: entra_token`:

```yaml
- id: prod-azure-sql-orders
  type: azure_sql
  host: prod-sqlserver-01.database.windows.net
  port: 1433
  databases: [orders]
  auth_mode: entra_token
  # No secret_ref needed — token comes from DefaultAzureCredential
```

The DB user must exist as an Entra ID principal in the database:

```sql
CREATE USER [executor-app] FROM EXTERNAL PROVIDER;
ALTER ROLE db_datareader ADD MEMBER [executor-app];
ALTER ROLE db_datawriter ADD MEMBER [executor-app];
-- DDL changes require db_ddladmin or owner — grant deliberately
```

## Verifying it works

```bash
# Test that the resolver can read a secret
python -c "
from azure.identity import DefaultAzureCredential
from azure.keyvault.secrets import SecretClient
cred = DefaultAzureCredential()
client = SecretClient(vault_url='https://qa-kv-eastus.vault.azure.net', credential=cred)
print(client.get_secret('qa-azure-sql-orders').value[:30] + '...')
"
```

If this prints the first 30 characters of your secret, the auth chain works.
