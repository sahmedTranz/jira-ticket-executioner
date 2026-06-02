#!/usr/bin/env bash
# pre-write-guard.sh — runs before Write or Edit tool invocations
#
# Catches:
#   - writes to .env, *.pem, *.key (these should never be in repo)
#   - writes to servers.config.yaml that contain plaintext passwords
#   - writes that include common secret patterns (AKIA..., eyJ..., etc.)
#
# Exit non-zero (2) to block.

set -euo pipefail

INPUT="$(cat)"
TOOL="$(echo "$INPUT" | jq -r '.tool_name // ""')"
FILE_PATH="$(echo "$INPUT" | jq -r '.tool_input.file_path // .tool_input.path // ""')"
CONTENT="$(echo "$INPUT" | jq -r '.tool_input.content // .tool_input.new_str // ""')"

# ── Rule 1: never write to .env files (only .env.example is allowed)
if [[ "$FILE_PATH" =~ \.env$ || "$FILE_PATH" =~ \.env\.[^.]+$ ]] \
   && [[ ! "$FILE_PATH" =~ \.example$ ]]; then
  echo "BLOCKED: Refusing to write to $FILE_PATH." >&2
  echo "The .env file should only be edited by you, not by an agent." >&2
  echo "Edit .env.example instead, then copy manually." >&2
  exit 2
fi

# ── Rule 2: never write *.pem, *.key, *.token
if [[ "$FILE_PATH" =~ \.(pem|key|token)$ ]]; then
  echo "BLOCKED: Refusing to write a credential file ($FILE_PATH)." >&2
  exit 2
fi

# ── Rule 3: if writing servers.config.yaml (not .example), refuse plaintext passwords
if [[ "$FILE_PATH" == *servers.config.yaml ]] \
   && [[ "$FILE_PATH" != *servers.config.example.yaml ]]; then
  if echo "$CONTENT" | grep -qiE 'password\s*[:=]\s*["'\'']?[^$\s][^"\s'\''.]{6,}'; then
    echo "BLOCKED: Detected what looks like a plaintext password in $FILE_PATH." >&2
    echo "Use secret_ref: env://VAR_NAME or azure_vault://... or aws_secrets://..." >&2
    echo "instead of putting passwords directly in the config." >&2
    exit 2
  fi
fi

# ── Rule 4: detect secret patterns in any written content
# AWS keys, JWT tokens, Azure connection strings with passwords
if echo "$CONTENT" | grep -qE 'AKIA[0-9A-Z]{16}'; then
  echo "BLOCKED: Content contains what looks like an AWS access key (AKIA...)." >&2
  exit 2
fi
if echo "$CONTENT" | grep -qE 'eyJ[a-zA-Z0-9_-]+\.eyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+'; then
  echo "BLOCKED: Content contains what looks like a JWT token." >&2
  exit 2
fi
if echo "$CONTENT" | grep -qiE 'Password=[^;]{8,};.*Server='; then
  echo "BLOCKED: Content contains what looks like a SQL connection string with password." >&2
  exit 2
fi

exit 0
