"""Tests for the Slack approval module — signature verification + registry logic."""
import hashlib
import hmac
import time

from jira_executioner.approval import slack


def make_signature(signing_secret: str, ts: str, body: bytes) -> str:
    basestring = f"v0:{ts}:".encode() + body
    return "v0=" + hmac.new(
        signing_secret.encode(), basestring, hashlib.sha256,
    ).hexdigest()


class TestSignatureVerification:
    def test_valid_signature_accepted(self):
        secret = "slack-signing-secret"
        ts = str(int(time.time()))
        body = b"payload=foo"
        sig = make_signature(secret, ts, body)
        assert slack.verify_slack_signature(secret, ts, body, sig)

    def test_tampered_body_rejected(self):
        secret = "slack-signing-secret"
        ts = str(int(time.time()))
        body = b"payload=foo"
        sig = make_signature(secret, ts, body)
        tampered = b"payload=bar"
        assert not slack.verify_slack_signature(secret, ts, tampered, sig)

    def test_wrong_secret_rejected(self):
        ts = str(int(time.time()))
        body = b"payload=foo"
        sig = make_signature("real-secret", ts, body)
        assert not slack.verify_slack_signature("guess-secret", ts, body, sig)

    def test_old_timestamp_rejected(self):
        secret = "slack-signing-secret"
        old_ts = str(int(time.time()) - 600)
        body = b"payload=foo"
        sig = make_signature(secret, old_ts, body)
        assert not slack.verify_slack_signature(secret, old_ts, body, sig)

    def test_malformed_timestamp_rejected(self):
        secret = "slack-signing-secret"
        body = b"payload=foo"
        sig = make_signature(secret, "not-a-timestamp", body)
        assert not slack.verify_slack_signature(secret, "not-a-timestamp", body, sig)


class TestRegistry:
    def setup_method(self):
        slack._REGISTRY.clear()

    def test_record_without_request_refused(self):
        ok, _ = slack.record_decision("PROJ-1", granted=True, approver="U1")
        assert ok is False

    def test_single_approval_accepted(self):
        slack.register_approval_request("PROJ-1", requires_dual=False)
        ok, _ = slack.record_decision("PROJ-1", granted=True, approver="U1")
        assert ok is True

    def test_dual_approval_requires_two_distinct_users(self):
        slack.register_approval_request("PROJ-1", requires_dual=True)
        ok, _ = slack.record_decision("PROJ-1", granted=True, approver="U1")
        assert ok is True
        ok2, _ = slack.record_decision("PROJ-1", granted=True, approver="U1")
        assert ok2 is False
        ok3, _ = slack.record_decision("PROJ-1", granted=True, approver="U2")
        assert ok3 is True

    def test_reject_breaks_dual_requirement(self):
        slack.register_approval_request("PROJ-1", requires_dual=True)
        slack.record_decision("PROJ-1", granted=False, approver="U1")
        decision = slack.get_decision("PROJ-1", timeout_seconds=0.5)
        assert decision is not None
        assert decision.granted is False

    def test_get_decision_polls(self):
        slack.register_approval_request("PROJ-1", requires_dual=False)
        slack.record_decision("PROJ-1", granted=True, approver="U1")
        d = slack.get_decision("PROJ-1", timeout_seconds=1.0)
        assert d is not None
        assert d.granted is True
        assert d.approver == "U1"

    def test_get_decision_timeout(self):
        slack.register_approval_request("PROJ-1", requires_dual=False)
        d = slack.get_decision("PROJ-1", timeout_seconds=0.2)
        assert d is None
