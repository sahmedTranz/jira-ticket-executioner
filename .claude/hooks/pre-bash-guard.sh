#!/usr/bin/env bash
# pre-bash-guard.sh — runs before EVERY Bash tool invocation
#
# Claude Code passes the command on stdin as JSON. We parse it, inspect the
# command string, and exit non-zero to block the action.
#
# Exit code semantics for Claude Code hooks:
#   0   → allow the tool call
#   2   → block with a message (stderr is shown to the agent)
#   *   → unexpected; tool call may proceed or fail depending on settings

set -euo pipefail

# Read the JSON payload from stdin and extract the command field.
INPUT="$(cat)"
CMD="$(echo "$INPUT" | jq -r '.tool_input.command // ""')"

if [[ -z "$CMD" ]]; then
  exit 0  # nothing to inspect
fi

# ── Rule 1: refuse psql / sqlcmd against a prod host without a recorded approval
# Approval is recorded by the orchestrator at .claude/state/current-approval.json
# before any DB-touching tool call. If that file doesn't exist or doesn't name
# a granted approval for the same server the command targets, block.
if echo "$CMD" | grep -qE '(psql|sqlcmd|mysql).*prod-'; then
  APPROVAL_FILE=".claude/state/current-approval.json"
  if [[ ! -f "$APPROVAL_FILE" ]]; then
    echo "BLOCKED: A psql/sqlcmd/mysql command targeting a prod host requires" >&2
    echo "an approval record at $APPROVAL_FILE. None found." >&2
    echo "Use the orchestrator's approval gate; do not bypass it via shell." >&2
    exit 2
  fi
  GRANTED="$(jq -r '.granted // false' "$APPROVAL_FILE")"
  if [[ "$GRANTED" != "true" ]]; then
    echo "BLOCKED: Approval record exists but is not granted. Refusing prod DB command." >&2
    exit 2
  fi
fi

# ── Rule 2: refuse UPDATE/DELETE without WHERE clause in any inline SQL
# Catches cases where an agent constructs an SQL string in shell that bypassed
# the db-execution skill's preflight (e.g. `psql -c "UPDATE orders SET ..."`).
# We're intentionally aggressive with this regex — false positives in dev are
# better than false negatives in prod.
if echo "$CMD" | grep -qiE '(UPDATE|DELETE)\s+\S+\s+(SET|FROM)\b' \
   && ! echo "$CMD" | grep -qiE '\bWHERE\b'; then
  echo "BLOCKED: Detected an UPDATE/DELETE without a WHERE clause in the shell command." >&2
  echo "Even for testing, SQL mutations must go through the db-execution skill" >&2
  echo "which enforces this rule at parse time." >&2
  echo "Command was: $CMD" >&2
  exit 2
fi

# ── Rule 3: refuse rm -rf on memory/ or .git/
if echo "$CMD" | grep -qE 'rm\s+-[a-z]*r[a-z]*f?\s+(\./)?(memory|\.git)\b'; then
  echo "BLOCKED: Refusing to recursively delete memory/ or .git/." >&2
  echo "These directories hold audit-relevant history." >&2
  exit 2
fi

# ── Rule 4: refuse pushing to GitHub from this hook context
# Pushes should happen explicitly from your terminal, not from an agent run.
if echo "$CMD" | grep -qE 'git\s+push\b'; then
  echo "BLOCKED: git push must be run from your shell, not from an agent session." >&2
  echo "This prevents an agent from accidentally publishing partial work." >&2
  exit 2
fi

# ── Rule 5: refuse curl/wget to anything that looks like a secrets exfil pattern
# Best-effort — won't catch a clever attacker but catches lazy ones.
if echo "$CMD" | grep -qiE '(curl|wget).*(servers\.config\.yaml|\.env\b)'; then
  echo "BLOCKED: Refusing to upload config or env files via curl/wget." >&2
  exit 2
fi

# All checks passed.
exit 0
