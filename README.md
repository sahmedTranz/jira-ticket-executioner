# Jira Ticket Executioner

An end-to-end pipeline for executing Jira tickets, built as a concrete instance of the **Agentic OS** architectural pattern.

> "Agentic OS is not a product you install — it's an architectural pattern that adds a management layer on top of AI agents so they can coordinate, share memory, and improve over time."
> — *[Agentic OS: Real Architecture or Just a Buzzword Rebrand?](https://datasciencedojo.com/blog/agentic-os-architecture/)*

This repo is one application of that pattern: an orchestrator manages a chain of specialist agents that together research a ticket, plan the work, implement it, and ship the result. It runs **two lanes**:

- **Code lane** — code-change tickets. Output is a pull request.
- **DB lane** — SQL changes and data fixes against live databases across dev / qa / prod environments. Output is a committed transaction (with audit trail and backups).

## What it does

**Code lane:**

```
/execute-ticket PROJ-1234
```

**DB lane:**

```
/execute-ticket PROJ-1234 --env=dev
/execute-ticket PROJ-1234 --env=qa --server=qa-aurora-analytics
/execute-ticket PROJ-1234 --env=prod
```

In both lanes the pipeline:

1. **Fetches and analyses the ticket** — produces a structured requirements brief.
2. **(DB lane)** **Resolves env + server** — reads from the ticket's Environment field and the `--env` flag; refuses to run if they disagree.
3. **Plans** — phased, file-level (code) or statement-level (DB), with risks and dependencies.
4. **Implements / generates SQL** — one step at a time, with a self-check that the output matched the plan.
5. **Tests (code) or dry-runs (DB)** — code: writes tests against acceptance criteria. DB: runs `EXPLAIN`/`SHOWPLAN`, estimates affected rows.
6. **Reviews** — gates on safety signals, AC coverage, idempotency.
7. **(DB lane) Approval gate** — operator confirms in chat. Prod-destructive changes need a second approver in Jira.
8. **Ships or executes** — code: PR + Jira comment + "In Review". DB: transaction with backup-then-execute-then-verify, then Jira comment with the execution record.
9. **Writes to memory** — structured lessons for future runs.

Failures at any stage replan rather than halt. The replan budget is capped so the pipeline can't spin forever.

## Database support

The DB lane supports:

| Type | Driver | Auth modes |
|---|---|---|
| Azure SQL Database | `pyodbc` + ODBC 18 | SQL password, Entra token, managed identity |
| Azure Database for PostgreSQL | `psycopg2` | password, Entra token |
| AWS RDS SQL Server | `pyodbc` + ODBC 18 | SQL password (with Secrets Manager rotation) |
| AWS RDS PostgreSQL | `psycopg2` | password, IAM |
| AWS Aurora PostgreSQL | `psycopg2` | password, IAM |
| AWS Aurora MySQL | `pymysql` | password, IAM |

Configuration lives in [`servers.config.yaml`](servers.config.example.yaml) (gitignored — copy the example and fill in). Credentials are never stored in this file; it holds `secret_ref` URIs that point at:

- `env://VAR_NAME` — process env / `.env` file
- `azure_vault://<vault>/<secret>` — Azure Key Vault
- `aws_secrets://<region>/<secret>` — AWS Secrets Manager

Setup guides: [`mcp-configs/azure-vault.setup.md`](mcp-configs/azure-vault.setup.md), [`mcp-configs/aws-secrets.setup.md`](mcp-configs/aws-secrets.setup.md).

Full DB-lane architecture: [`docs/architecture/database-execution.md`](docs/architecture/database-execution.md).

## The five-component map

The repo is organized around the five components from the Agentic OS article:

| Component | Where |
|---|---|
| Orchestrator | [`agents/ticket-executioner.md`](agents/ticket-executioner.md) |
| Memory | [`memory/`](memory/) + [`skills/memory-governance/`](skills/memory-governance/SKILL.md) |
| Context management | [`skills/context-assembly/`](skills/context-assembly/SKILL.md) |
| Specialist agents | [`agents/`](agents/) — researcher, planner, coder, tester, reviewer, shipper, keeper |
| Feedback loops | [`skills/feedback-capture/`](skills/feedback-capture/SKILL.md) + `memory/_feedback/` |

The full mapping is in [`docs/architecture/agentic-os-mapping.md`](docs/architecture/agentic-os-mapping.md).

## How the pipeline actually flows

```
                                    ┌─────────────────────────────────────────┐
                                    │           ticket-executioner            │
                                    │      (the orchestrator / kernel)         │
                                    └─────────────────────────────────────────┘
                                                       │
       ┌──────────────┬──────────────┬────────────────┼──────────────┬──────────────┬──────────────┐
       ▼              ▼              ▼                ▼              ▼              ▼              ▼
   intake          plan         implement           test           review          ship         memorize
       │              │              │                │              │              │              │
       ▼              ▼              ▼                ▼              ▼              ▼              ▼
 ticket-       ticket-       code-specialist     test-          code-          shipper       memory-
 researcher    planner       (1× per step)       specialist     reviewer                     keeper
       │              │              │                │              │              │              │
       ▼              ▼              ▼                ▼              ▼              ▼              ▼
 requirements implementation  change_set_v1       test_set_v1   review_v1     ship_result   memory_writeback
 _brief_v1    _plan_v1        (per step)                                       _v1           _v1
       └──────────────┴──────────────┴────────────────┴──────────────┴──────────────┴──────────────┘
                                                       │
                                                       ▼
                                            memory/_pending/  → /memory promote → memory/<active>/
                                                       ▲
                                                       │
                                            memory/_feedback/<date>.yaml
                                                       ▲
                                                       │
                                       (PR approved / revised / ticket reopened)
```

Every arrow is a gate. Each gate validates a structured payload before the next specialist runs. Failure replans rather than halts.

## Repository layout

```
.
├── agents/                              The orchestrator + 6 specialists
│   ├── ticket-executioner.md            ← the kernel
│   ├── ticket-researcher.md
│   ├── ticket-planner.md
│   ├── code-specialist.md
│   ├── test-specialist.md
│   ├── code-reviewer.md
│   ├── shipper.md
│   └── memory-keeper.md
├── skills/                              Shared procedures the agents reference
│   ├── ticket-execution-pipeline/       ← the stage-by-stage contract
│   ├── jira-integration/                ← the Jira API patterns
│   ├── context-assembly/                ← what goes in each specialist's context
│   ├── memory-governance/               ← the memory schema + write rules
│   └── feedback-capture/                ← how PR / Jira signals route back to memory
├── commands/                            User-facing slash commands
│   ├── execute-ticket.md                ← /execute-ticket PROJ-1234
│   ├── memory.md                        ← /memory list / promote / archive
│   └── jira.md                          ← ad-hoc Jira ops
├── memory/                              Persistent memory layer
│   ├── episodic/                        ← specific lessons; _pending/ → active → _archive/
│   ├── semantic/                        ← stable rules
│   └── working/                         ← volatile, per-run (gitignored)
├── mcp-configs/                         MCP server config templates
│   ├── mcp-servers.example.json
│   └── example.env
└── docs/
    └── architecture/
        └── agentic-os-mapping.md        ← how this repo maps to the five components
```

## Setup

### 1. Install Claude Code

This repo is designed to work with [Claude Code](https://claude.com/product/claude-code) (or any Claude Code-compatible agent harness). Copy `agents/`, `skills/`, and `commands/` into your project's `.claude/` directory, or fork this repo as the project itself.

### 2. Configure Jira access

Pick one of:

**MCP (recommended):**

```bash
cp mcp-configs/mcp-servers.example.json ~/.claude.json   # merge if you already have one
```

Then edit the values, or — better — set `JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN` in your shell rc and remove the `env` block from the config.

**REST fallback:**

```bash
cp mcp-configs/example.env .env
# then edit .env and source it before running
```

Get a token at <https://id.atlassian.com/manage-profile/security/api-tokens>.

### 3. (Optional) Wire up feedback

If you want explicit feedback signals to influence memory, set up a webhook from your PR provider (or paste manually) into `memory/_feedback/<date>.yaml`. See [`skills/feedback-capture/SKILL.md`](skills/feedback-capture/SKILL.md) for the log schema.

Without this step, the pipeline still works — it just won't get better with use.

## Usage

### Run a ticket end-to-end

```
/execute-ticket PROJ-1234
```

### Stop after planning (sanity check before committing)

```
/execute-ticket PROJ-1234 --dry-run
```

### Stop after a specific stage

```
/execute-ticket PROJ-1234 --stop-at=review
```

### Manage memory

```
/memory list --pending           # what's waiting for promotion
/memory show <entry-id>          # full entry
/memory promote <entry-id>       # move to active
/memory archive <entry-id>       # move to archive
/memory decay                    # run the decay sweep
```

### Ad-hoc Jira ops (no pipeline)

```
/jira get PROJ-1234
/jira comment PROJ-1234 "Blocked on infra"
/jira search "project = PROJ AND status = 'In Progress'"
```

## When to use this

**Fits well:**

- Tickets with clear acceptance criteria. The brief stage will surface ambiguities, but it needs something to work with.
- Codebases the specialists can navigate. Repositories with well-organized modules give the planner a fighting chance to be specific about file paths.
- Teams with a real PR review process. The pipeline transitions to "In Review", not "Done", because a human reviewer is still the last gate.

**Fits badly:**

- Exploratory or research tickets ("look into whether X is possible"). Use `/jira get` and a `--dry-run` to scope before committing to the full pipeline.
- Tickets that require deep cross-team coordination. The orchestrator is single-ticket-scoped; coordination between tickets is out of scope.
- Codebases where the file structure is unconventional enough that the planner can't anchor to specific files. The planner will return empty plans with `open_questions` until the structure is clearer.

## How the failure modes show up

The Agentic OS article lists five failure modes for these systems. Where each one shows up here:

| Failure mode | Manifests as | Guard |
|---|---|---|
| Reliability (hallucinated actions) | code-specialist editing out-of-scope files | `change_set_v1.self_check`; orchestrator gate |
| Memory drift | episodic/ filling with noise | `_pending/` gate; decay sweep; one-writer rule |
| Context bleed | a specialist citing another's reasoning | `skills/context-assembly/` filter rules |
| Infinite loops | replans never end | replan cap of 5 per run |
| Cost at scale | many specialists × many tokens | partially mitigated; see [architecture doc](docs/architecture/agentic-os-mapping.md) |

The goal is not to claim the failures are solved. It's to make them locatable when they happen.

## Acknowledgements

The Jira API patterns and the slash-command + skill + agent file format are adapted from the [everything-claude-code](https://github.com/affaan-m/everything-claude-code) reference repository (MIT). This repo narrows the scope to the orchestrated-ticket-execution case and adds the five-component Agentic OS structure on top.

The architectural framing is from Data Science Dojo's [Agentic OS: Real Architecture or Just a Buzzword Rebrand?](https://datasciencedojo.com/blog/agentic-os-architecture/) (May 2026).

## License

MIT. See [`LICENSE`](LICENSE).
