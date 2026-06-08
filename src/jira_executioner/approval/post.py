"""Post the approval request message to Slack.

Called by the orchestrator (or shipper) just before it polls
`get_decision(ticket)`. Posts a rich message with Approve / Reject buttons
that route to the slack handler in slack.py.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


@dataclass
class ApprovalPayload:
    """The information surfaced to the approver in Slack."""
    ticket: str
    environment: str
    server_id: str
    database: str
    ticket_type: str
    risk_class: str
    statements_count: int
    estimated_rows: Optional[int] = None
    script_sha256: str = ""
    plan_sha256: str = ""
    truncated_sql: str = ""
    jira_url: Optional[str] = None
    twin_passed: Optional[bool] = None
    twin_duration_ms: Optional[int] = None
    override_notice: Optional[str] = None


def post_approval_request(payload: ApprovalPayload) -> bool:
    """Post the approval message. Returns True on success."""
    try:
        from slack_sdk import WebClient
        from slack_sdk.errors import SlackApiError
    except ImportError as e:
        raise RuntimeError("slack_sdk not installed") from e

    token = os.environ.get("SLACK_BOT_TOKEN")
    channel = os.environ.get("SLACK_APPROVAL_CHANNEL")
    if not token or not channel:
        raise RuntimeError(
            "SLACK_BOT_TOKEN and SLACK_APPROVAL_CHANNEL env vars must be set"
        )

    blocks = _build_blocks(payload)
    client = WebClient(token=token)
    try:
        client.chat_postMessage(
            channel=channel, blocks=blocks,
            text=f"Approval request for {payload.ticket}",
        )
    except SlackApiError as e:
        raise RuntimeError(f"Slack API error: {e.response.get('error', 'unknown')}") from e
    return True


def _build_blocks(p: ApprovalPayload) -> list[dict]:
    """Build the Slack Block Kit message."""
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Approval requested for {p.ticket}"},
        },
    ]
    if p.override_notice:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": f":warning: *Environment override*\n{p.override_notice}"},
        })
    blocks.append({
        "type": "section",
        "fields": [
            {"type": "mrkdwn", "text": f"*Environment:*\n`{p.environment}`"},
            {"type": "mrkdwn", "text": f"*Server:*\n`{p.server_id}`"},
            {"type": "mrkdwn", "text": f"*Database:*\n`{p.database}`"},
            {"type": "mrkdwn", "text": f"*Risk class:*\n`{p.risk_class}`"},
            {"type": "mrkdwn", "text": f"*Ticket type:*\n`{p.ticket_type}`"},
            {"type": "mrkdwn",
             "text": f"*Statements:*\n{p.statements_count}" +
                     (f" (≈{p.estimated_rows} rows)" if p.estimated_rows is not None else "")},
        ],
    })
    if p.twin_passed is not None:
        twin_text = "✅ Twin run passed" if p.twin_passed else "❌ Twin run FAILED"
        if p.twin_duration_ms:
            twin_text += f" ({p.twin_duration_ms}ms)"
        blocks.append({"type": "section",
                       "text": {"type": "mrkdwn", "text": twin_text}})
    if p.truncated_sql:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": f"*SQL (truncated):*\n```\n{p.truncated_sql[:2500]}\n```"},
        })
    blocks.append({
        "type": "context",
        "elements": [
            {"type": "mrkdwn", "text": f"*Script SHA-256:* `{p.script_sha256[:16]}...`"},
            {"type": "mrkdwn", "text": f"*Plan SHA-256:* `{p.plan_sha256[:16]}...`"},
        ],
    })
    if p.jira_url:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"<{p.jira_url}|View ticket in Jira>"},
        })
    blocks.append({
        "type": "actions",
        "elements": [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Approve"},
                "style": "primary",
                "action_id": f"approve_{p.ticket}",
                "value": p.script_sha256,
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Reject"},
                "style": "danger",
                "action_id": f"reject_{p.ticket}",
                "value": p.script_sha256,
            },
        ],
    })
    return blocks
