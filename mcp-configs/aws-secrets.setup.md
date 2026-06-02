# AWS Secrets Manager setup

This system reads secrets from AWS Secrets Manager using `secret_ref:
aws_secrets://<region>/<secret-name>` URIs in `servers.config.yaml`.

## What gets stored

Same shape as Azure Key Vault — either a connection string or a JSON blob.
Secrets Manager has a "key/value" wizard in the console; that produces the JSON
shape directly:

```json
{
  "username": "svc_executor",
  "password": "...",
  "host": "prod-billing.xxxxxxxx.us-east-1.rds.amazonaws.com",
  "port": 1433,
  "database": "billing"
}
```

This is the same shape that AWS-managed RDS rotation produces, so if you turn
on automatic rotation, the secret format is already compatible.

## Authentication

The resolver uses `boto3`, which follows the standard AWS credential chain:

1. Environment vars (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
   `AWS_SESSION_TOKEN`)
2. Shared credentials file (`~/.aws/credentials`)
3. SSO profile (`AWS_PROFILE` + `aws sso login`)
4. EC2 instance metadata / ECS task role / EKS pod identity

For local dev: `aws sso login --profile <profile>` and set `AWS_PROFILE` in
your shell.

For production: use an IAM role attached to the compute (EC2 instance profile,
ECS task role, Lambda execution role). Never long-lived access keys in prod.

## Required IAM permissions

The identity needs `secretsmanager:GetSecretValue` on the secret ARN, plus
`kms:Decrypt` if the secret is encrypted with a customer-managed key:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "secretsmanager:GetSecretValue",
    "Resource": "arn:aws:secretsmanager:us-east-1:<acct>:secret:prod/*"
  }, {
    "Effect": "Allow",
    "Action": "kms:Decrypt",
    "Resource": "arn:aws:kms:us-east-1:<acct>:key/<cmk-id>",
    "Condition": {
      "StringEquals": {"kms:ViaService": "secretsmanager.us-east-1.amazonaws.com"}
    }
  }]
}
```

## How `iam` auth mode works (RDS / Aurora)

`auth_mode: iam` bypasses the password and uses an IAM-generated short-lived
token (15 minutes) instead. The `secret_ref` may then be omitted or point at a
blob with only host/port/database/username — the password is generated at
connection time.

Two requirements:

1. **Enable IAM auth on the DB instance.** For RDS: instance setting
   `IAM database authentication`. For Aurora: cluster setting.
2. **Create a DB user mapped to an IAM role/user.**

For Postgres:

```sql
CREATE USER svc_executor;
GRANT rds_iam TO svc_executor;
-- grant whatever schema permissions you need
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO svc_executor;
```

For SQL Server on RDS, IAM auth is more limited — it works only via
`rds_iam`-equivalent windows-auth style. SQL password auth via Secrets Manager
is the recommended path for SQL Server on RDS, with rotation enabled.

## Verifying it works

```bash
# Test that boto3 can read a secret
python -c "
import boto3, json
client = boto3.client('secretsmanager', region_name='us-east-1')
secret = client.get_secret_value(SecretId='prod/aws-rds-billing')
data = json.loads(secret['SecretString'])
print(f\"host={data.get('host', '?')} db={data.get('database', '?')}\")
"
```

If you see the host and database name, the chain works.

## Rotation note

If you enable automatic rotation, the resolver's in-memory cache (5 min TTL by
default) will continue to return the *old* password until it expires. This is
usually fine — rotation overlaps the old and new passwords for a transition
window. If you ever see auth failures right after a rotation event, restart
the executor or shorten the cache TTL.
