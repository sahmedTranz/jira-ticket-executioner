"""Resolve secret_ref URIs to Secret objects.

Three URI schemes:
    env://VAR_NAME                          → process env / .env
    azure_vault://<vault-name>/<secret>     → Azure Key Vault
    aws_secrets://<region>/<secret>         → AWS Secrets Manager

The resolver returns a Secret instance. The plaintext value never appears
anywhere outside Secret.reveal(), which is called only by the driver-connect
code in db/connection.py.

Caching: 5-minute TTL keyed by the URI. In-memory only.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Optional

from ..common.errors import SecretError
from ..common.secret import Secret


@dataclass
class _CacheEntry:
    secret: Secret
    expires_at: float


_CACHE: dict[str, _CacheEntry] = {}
_DEFAULT_TTL_SECONDS = 300


def resolve(secret_ref: str, ttl_seconds: int = _DEFAULT_TTL_SECONDS) -> Secret:
    """Resolve a secret_ref to a Secret. Cached for ttl_seconds."""
    now = time.monotonic()
    cached = _CACHE.get(secret_ref)
    if cached and cached.expires_at > now:
        return cached.secret

    if secret_ref.startswith("env://"):
        secret = _resolve_env(secret_ref)
    elif secret_ref.startswith("azure_vault://"):
        secret = _resolve_azure_vault(secret_ref)
    elif secret_ref.startswith("aws_secrets://"):
        secret = _resolve_aws_secrets(secret_ref)
    else:
        raise SecretError(f"Unknown secret_ref scheme: {secret_ref!r}")

    _CACHE[secret_ref] = _CacheEntry(secret=secret, expires_at=now + ttl_seconds)
    return secret


def clear_cache() -> None:
    """For tests and post-rotation refresh."""
    _CACHE.clear()


def _resolve_env(ref: str) -> Secret:
    var_name = ref[len("env://"):]
    if not var_name:
        raise SecretError(f"Empty env var name in {ref!r}")
    value = os.environ.get(var_name)
    if not value:
        raise SecretError(f"Env var {var_name!r} not set (referenced by {ref!r})")
    return Secret(value=value, ref=ref)


def _resolve_azure_vault(ref: str) -> Secret:
    """azure_vault://<vault-name>/<secret-name>"""
    try:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
    except ImportError as e:
        raise SecretError(
            f"Cannot resolve {ref!r}: azure-identity / azure-keyvault-secrets not installed"
        ) from e

    path = ref[len("azure_vault://"):]
    if "/" not in path:
        raise SecretError(f"Malformed azure_vault ref: {ref!r}")
    vault_name, secret_name = path.split("/", 1)

    try:
        cred = DefaultAzureCredential()
        client = SecretClient(
            vault_url=f"https://{vault_name}.vault.azure.net",
            credential=cred,
        )
        result = client.get_secret(secret_name)
    except Exception as e:
        raise SecretError(
            f"Failed to read {secret_name!r} from vault {vault_name!r}: {type(e).__name__}"
        ) from e

    if result.value is None:
        raise SecretError(f"Vault returned empty value for {ref!r}")
    return Secret(value=result.value, ref=ref)


def _resolve_aws_secrets(ref: str) -> Secret:
    """aws_secrets://<region>/<secret-id-or-path>"""
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError as e:
        raise SecretError(f"Cannot resolve {ref!r}: boto3 not installed") from e

    path = ref[len("aws_secrets://"):]
    if "/" not in path:
        raise SecretError(f"Malformed aws_secrets ref: {ref!r}")
    region, secret_id = path.split("/", 1)

    try:
        client = boto3.client("secretsmanager", region_name=region)
        response = client.get_secret_value(SecretId=secret_id)
    except (BotoCoreError, ClientError) as e:
        raise SecretError(
            f"Failed to read {secret_id!r} from region {region!r}: {type(e).__name__}"
        ) from e

    value: Optional[str] = response.get("SecretString")
    if not value:
        raise SecretError(f"AWS Secrets Manager returned no SecretString for {ref!r}")
    return Secret(value=value, ref=ref)
