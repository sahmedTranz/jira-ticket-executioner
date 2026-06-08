"""Structured error envelope for the pipeline.

Every place that "returns an error" (instead of raising an exception) uses
PipelineError. The .kind field is a stable, grep-able identifier; the .detail
is for humans.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PipelineError:
    """A non-success result from a pipeline step.

    Designed to be JSON-serializable and to never carry secrets.
    """
    kind: str
    detail: str
    retryable: bool = False
    context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "retryable": self.retryable,
            "context": self.context,
        }


class JTEError(Exception):
    """Base exception for cases where raising is more appropriate than returning.

    Use only when the surrounding code is expected to crash anyway (config
    invalid, secret missing at startup). For step-level failures that the
    orchestrator should see and decide on, return PipelineError.
    """


class ConfigError(JTEError):
    """servers.config.yaml or environment is malformed or missing."""


class SecretError(JTEError):
    """A secret_ref could not be resolved."""
