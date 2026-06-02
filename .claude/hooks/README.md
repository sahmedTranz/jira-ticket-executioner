# Hooks — the enforcement guardrails

These are **mechanism-level** guardrails. The skills and agent files contain
*policy* ("the executor refuses statements without WHERE"). Hooks are the
code that *enforces* policy by intercepting tool calls before they execute.

Why both? An agent's compliance with its instructions is high but not 100%.
A `PreToolUse` hook runs in shell, outside the agent's reasoning loop, and
returns a non-zero exit code to block the call. The agent literally cannot
proceed if the hook says no.

## How hooks are wired

`.claude/settings.local.json` declares which hooks run at which lifecycle
points. The four points used here:

| Point | When it runs | Used for |
|---|---|---|
| `PreToolUse` | Before each tool call | Block dangerous commands |
| `PostToolUse` | After each tool call | Append to local audit log |
| `Stop` | Session end | Print a summary |
| `Notification` | (not used) | Could be wired for Slack alerts |

The `matcher` field filters by tool name: `Bash`, `Write|Edit`, etc.

## The four hooks shipped with this repo

### pre-bash-guard.sh

Blocks shell commands matching dangerous patterns. Each rule exits 2 with a
human-readable explanation that surfaces to the agent (and to you, in the
session transcript).

| Rule | What it blocks |
|---|---|
| 1 | `psql`/`sqlcmd`/`mysql` against a prod host without an approval record |
| 2 | Inline `UPDATE`/`DELETE` without `WHERE` |
| 3 | `rm -rf memory/` or `rm -rf .git/` |
| 4 | `git push` from an agent session (must run from your terminal) |
| 5 | `curl`/`wget` uploading `servers.config.yaml` or `.env` |

These are belt-and-suspenders behind the in-skill checks. The intent is that
the skill's preflight catches the problem at parse time; the hook is the
last line of defense if the agent somehow bypasses the skill.

### pre-write-guard.sh

Blocks file writes that would commit secrets.

| Rule | What it blocks |
|---|---|
| 1 | Writes to `.env` or `.env.<anything>` (excluding `.env.example`) |
| 2 | Writes to `*.pem`, `*.key`, `*.token` |
| 3 | Writes to `servers.config.yaml` (the real one) that include plaintext passwords |
| 4 | Content containing AWS access keys (`AKIA...`), JWT tokens, or SQL DSNs with passwords |

### post-bash-audit.sh

Appends every bash command to `.claude/state/audit.log` after it runs. This
is a **local** convenience log, separate from the `dba_agent_runs` Postgres
audit table. It's how you spot "what did this session actually run" without
scrolling the transcript.

The log format is one TSV line per command: `timestamp \t exit_code \t command`.

### on-stop-summary.sh

At session end, prints a count of bash commands and any non-zero exits.
Catches sessions that quietly did more than expected.

## Adding your own hooks

The pattern is the same: write a shell script under `.claude/hooks/`, make
it executable (`chmod +x`), and register it in `settings.local.json`. Two
things to know:

1. **The hook reads JSON on stdin.** Claude Code passes the tool call payload
   as JSON. Use `jq` to extract fields. Examples in the shipped hooks.
2. **Exit codes matter.** Exit 0 = allow. Exit 2 = block, with stderr shown
   to the agent. Any other non-zero exit may or may not block depending on
   the Claude Code version's defaults — stick with 0 and 2.

## Where this falls short

These hooks are good but not bulletproof:

- **An attacker who can write to `.claude/` can disable the hooks.** Keep
  this directory under code review like any other critical config.
- **The regex-based detection in pre-bash-guard.sh has false positives and
  false negatives.** A determined agent could phrase a command to evade
  pattern matching. The hooks are best-effort; the database-level guardrails
  (separate read-only DB users, `ApplicationIntent=ReadOnly`) are stronger.
- **Hooks only run inside Claude Code sessions.** If someone runs `psql`
  from a regular terminal, no hook fires.

For real production protection, layer hooks **on top of** database-level
controls. See `docs/architecture/database-execution.md` for the recommended
DB-user split (one read-only user for default sessions, a separate write
user that's only available when approval is granted).

## Disabling hooks temporarily

If a hook misfires and you need to bypass it for a known-safe operation:

```bash
# In your terminal (not inside a Claude Code session):
chmod -x .claude/hooks/pre-bash-guard.sh
# do the operation
chmod +x .claude/hooks/pre-bash-guard.sh
```

Don't edit the script to add bypass clauses — that's how mistakes get
permanent. Toggle the execute bit when you need an escape hatch.
