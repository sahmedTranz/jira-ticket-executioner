"""Slack approval handler.

Two pieces:
    1. A FastAPI app that receives Slack slash-command and interactive payloads.
    2. A simple in-process registry that the orchestrator can poll.

Flow:
    - Orchestrator (or shipper) calls `request_approval(ticket, payload)` which
      posts a message with Approve / Reject buttons to a configured Slack channel.
    - The user clicks. Slack POSTs an interactive payload to /slack/interactive.
    - The handler verifies the Slack signature, records the decision in the
      registry, and acks Slack within 3s.
    - The orchestrator polls `get_decision(ticket, timeout)` and proceeds when
      it has an answer.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from threading import Lock
from typing import Optional

import click


@dataclass
class ApprovalDecision:
    ticket: str
    granted: bool
    approver: str
    decided_at: float
    reason: Optional[str] = None
    dual_approver: Optional[str] = None
    dual_decided_at: Optional[float] = None


@dataclass
class _PendingApproval:
    ticket: str
    created_at: float
    requires_dual: bool
    primary: Optional[ApprovalDecision] = None
    dual: Optional[ApprovalDecision] = None


_REGISTRY: dict[str, _PendingApproval] = {}
_LOCK = Lock()


def register_approval_request(ticket: str, requires_dual: bool = False) -> None:
    """Called by the orchestrator before posting the Slack message."""
    with _LOCK:
        _REGISTRY[ticket] = _PendingApproval(
            ticket=ticket,
            created_at=time.time(),
            requires_dual=requires_dual,
        )


def record_decision(
    ticket: str, granted: bool, approver: str, reason: Optional[str] = None,
) -> tuple[bool, str]:
    """Record an approval/rejection from Slack. Returns (accepted, message)."""
    with _LOCK:
        pending = _REGISTRY.get(ticket)
        if pending is None:
            return False, f"No pending approval for {ticket}"
        now = time.time()
        if pending.primary is None:
            pending.primary = ApprovalDecision(
                ticket=ticket, granted=granted, approver=approver,
                decided_at=now, reason=reason,
            )
            if not pending.requires_dual or not granted:
                return True, f"Decision recorded for {ticket}: granted={granted}"
            return True, f"Primary approval recorded for {ticket}, awaiting second approver"
        if approver == pending.primary.approver:
            return False, "Dual approval requires a different approver"
        if pending.dual is not None:
            return False, "Dual approval already recorded"
        pending.dual = ApprovalDecision(
            ticket=ticket, granted=granted, approver=approver,
            decided_at=now, reason=reason,
        )
        pending.primary.dual_approver = approver
        pending.primary.dual_decided_at = now
        return True, f"Dual approval recorded for {ticket}: granted={granted}"


def get_decision(ticket: str, timeout_seconds: float = 300.0) -> Optional[ApprovalDecision]:
    """Poll for a decision. Returns None on timeout."""
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        with _LOCK:
            pending = _REGISTRY.get(ticket)
            if pending and pending.primary:
                if (not pending.requires_dual or pending.dual is not None
                        or not pending.primary.granted):
                    return pending.primary
        time.sleep(1.0)
    return None


def clear_ticket(ticket: str) -> None:
    """Caller cleans up after consuming a decision."""
    with _LOCK:
        _REGISTRY.pop(ticket, None)


def verify_slack_signature(
    signing_secret: str, timestamp: str, body: bytes, signature: str,
) -> bool:
    """Verify Slack's X-Slack-Signature header.

    https://api.slack.com/authentication/verifying-requests-from-slack
    """
    try:
        if abs(time.time() - int(timestamp)) > 60 * 5:
            return False
    except ValueError:
        return False
    basestring = f"v0:{timestamp}:".encode() + body
    expected = "v0=" + hmac.new(
        signing_secret.encode(), basestring, hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def create_app():
    """Build the FastAPI app. Lazy import so FastAPI isn't required at module load."""
    from fastapi import FastAPI, Header, HTTPException, Request

    app = FastAPI(title="jira-ticket-executioner approval server")
    signing_secret = os.environ.get("SLACK_SIGNING_SECRET", "")
    if not signing_secret:
        import warnings
        warnings.warn("SLACK_SIGNING_SECRET not set — signature verification will fail")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "pending_approvals": len(_REGISTRY)}

    @app.post("/slack/interactive")
    async def slack_interactive(
        request: Request,
        x_slack_signature: str = Header(""),
        x_slack_request_timestamp: str = Header(""),
    ) -> dict:
        body = await request.body()
        if not verify_slack_signature(
            signing_secret, x_slack_request_timestamp, body, x_slack_signature,
        ):
            raise HTTPException(status_code=403, detail="Invalid Slack signature")

        import json as _json
        from urllib.parse import parse_qs
        parsed = parse_qs(body.decode())
        payload_raw = parsed.get("payload", [""])[0]
        payload = _json.loads(payload_raw) if payload_raw else {}

        actions = payload.get("actions", [])
        if not actions:
            return {"text": "No action in payload"}
        action = actions[0]
        action_id = action.get("action_id", "")
        if "_" not in action_id:
            return {"text": "Malformed action_id"}
        verb, ticket = action_id.split("_", 1)
        if verb not in ("approve", "reject"):
            return {"text": f"Unknown action verb: {verb}"}
        approver = payload.get("user", {}).get("id", "unknown")

        accepted, msg = record_decision(
            ticket=ticket,
            granted=(verb == "approve"),
            approver=approver,
        )
        return {"replace_original": True, "text": msg}

    return app


@click.command()
@click.option("--host", default="0.0.0.0")
@click.option("--port", default=8080, type=int)
def main(host: str, port: int) -> None:
    """Run the Slack approval server."""
    import uvicorn
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
