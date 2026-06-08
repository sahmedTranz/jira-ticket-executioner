"""Secret class — wraps any credential string so it can't accidentally be logged.

This is the most safety-critical class in the package. Every code path that
handles a password, token, or connection string with embedded credentials
goes through `Secret`.

Properties:
    - `__str__` and `__repr__` always return "<redacted secret_ref=...>"
    - `.reveal()` is the ONLY way to get the underlying string; calling it
       is a deliberate, searchable action ("git grep .reveal()" finds every
       site that touches plaintext)
    - Pickling and JSON serialization are explicitly disabled

This intentionally makes the redacted version *more convenient* than the
plaintext one. The right code path is the lazy code path.
"""
from __future__ import annotations

from typing import Any


class Secret:
    """Opaque holder for credential strings.

    Construct with: Secret(value="...", ref="env://FOO")

    The `ref` is the human-readable origin (where the secret came from) and
    appears in the redacted repr so you can debug "which secret didn't load"
    without exposing the value.
    """

    __slots__ = ("_value", "_ref")

    def __init__(self, value: str, ref: str) -> None:
        if not isinstance(value, str):
            raise TypeError(f"Secret value must be str, got {type(value).__name__}")
        if not value:
            raise ValueError(f"Secret from {ref!r} is empty")
        self._value = value
        self._ref = ref

    def reveal(self) -> str:
        """Return the underlying credential string. Use only at the boundary
        of trusted code (e.g. the driver connect call). Never log this value.
        """
        return self._value

    @property
    def ref(self) -> str:
        return self._ref

    def __repr__(self) -> str:
        return f"<redacted secret_ref={self._ref!r}>"

    def __str__(self) -> str:
        return self.__repr__()

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        import hmac
        return hmac.compare_digest(self._value, other._value)

    def __hash__(self) -> int:
        raise TypeError("Secret instances are not hashable")

    def __reduce__(self) -> Any:
        raise TypeError("Secret cannot be pickled")

    def __getstate__(self) -> Any:
        raise TypeError("Secret cannot be serialized")

    def __copy__(self) -> "Secret":
        return Secret(self._value, self._ref)

    def __deepcopy__(self, memo: dict) -> "Secret":
        return self.__copy__()
