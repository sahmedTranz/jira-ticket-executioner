#!/usr/bin/env bash
# post-bash-audit.sh — runs AFTER every Bash tool invocation
#
# Appends a single line to .claude/state/audit.log with timestamp + command.
# This is NOT the dba_agent_runs Postgres audit table — it's a local
# convenience log for catching unexpected commands during a session.
#
# Never exits non-zero — post-hooks should not block.

set -euo pipefail

INPUT="$(cat)"
CMD="$(echo "$INPUT" | jq -r '.tool_input.command // ""')"
EXIT_CODE="$(echo "$INPUT" | jq -r '.tool_response.exit_code // "?"')"

mkdir -p .claude/state
TS="$(date -Iseconds)"

# Truncate long commands for the log (the full command is in transcripts anyway)
SHORT_CMD="${CMD:0:200}"
if [[ "${#CMD}" -gt 200 ]]; then
  SHORT_CMD="$SHORT_CMD..."
fi

printf '%s\texit=%s\t%s\n' "$TS" "$EXIT_CODE" "$SHORT_CMD" \
  >> .claude/state/audit.log

exit 0
