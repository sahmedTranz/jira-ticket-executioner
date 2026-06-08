"""Tests for the Secret class — the redaction guarantees must hold."""
import copy

import pytest

from jira_executioner.common.secret import Secret


def test_repr_does_not_leak():
    s = Secret(value="super-secret-password-123", ref="env://FOO")
    assert "super-secret" not in repr(s)
    assert "<redacted" in repr(s)
    assert "env://FOO" in repr(s)


def test_str_does_not_leak():
    s = Secret(value="super-secret-password-123", ref="env://FOO")
    assert "super-secret" not in str(s)


def test_reveal_returns_value():
    s = Secret(value="hello", ref="env://X")
    assert s.reveal() == "hello"


def test_empty_value_refused():
    with pytest.raises(ValueError):
        Secret(value="", ref="env://X")


def test_non_string_refused():
    with pytest.raises(TypeError):
        Secret(value=123, ref="env://X")  # type: ignore[arg-type]


def test_equality_constant_time():
    a = Secret(value="same", ref="env://A")
    b = Secret(value="same", ref="env://B")
    c = Secret(value="diff", ref="env://A")
    assert a == b
    assert a != c


def test_not_hashable():
    s = Secret(value="x", ref="env://Y")
    with pytest.raises(TypeError):
        hash(s)
    with pytest.raises(TypeError):
        {s: 1}


def test_pickle_refused():
    import pickle
    s = Secret(value="x", ref="env://Y")
    with pytest.raises(TypeError):
        pickle.dumps(s)


def test_copy_works():
    s = Secret(value="x", ref="env://Y")
    s2 = copy.copy(s)
    assert s2.reveal() == "x"
    s3 = copy.deepcopy(s)
    assert s3.reveal() == "x"


def test_format_string_redacts():
    s = Secret(value="leak-me", ref="env://Y")
    assert "leak-me" not in f"{s}"
    assert "leak-me" not in "value is %s" % s
    assert "leak-me" not in "{}".format(s)
