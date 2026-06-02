#!/usr/bin/env bash
# on-stop-summary.sh — runs at session end
#
# Prints a concise summary: how many bash commands ran, any blocks recorded.
# Helpful for catching "the agent did way more than I expected" sessions.

set -euo pipefail

if [[ ! -f .claude/state/audit.log ]]; then
  exit 0
fi

# Count commands run in this session (within the last 4 hours as a proxy)
SINCE="$(date -d '4 hours ago' -Iseconds 2>/dev/null || date -v-4H -Iseconds)"
RECENT=$(awk -v since="$SINCE" '$1 >= since' .claude/state/audit.log | wc -l)
FAILED=$(awk -v since="$SINCE" '$1 >= since && $2 != "exit=0"' .claude/state/audit.log | wc -l)

if [[ "$RECENT" -gt 0 ]]; then
  echo ""
  echo "── Session summary ──"
  echo "  Bash commands run: $RECENT"
  echo "  Non-zero exits:    $FAILED"
  echo "  Full log:          .claude/state/audit.log"
  echo ""
fi

exit 0
