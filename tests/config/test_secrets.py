"""Tests for the secret resolver — env:// path only."""
import pytest

from jira_executioner.common.errors import SecretError
from jira_executioner.config import secrets as resolver


@pytest.fixture(autouse=True)
def clear_cache_each_test():
    resolver.clear_cache()
    yield
    resolver.clear_cache()


def test_env_resolves(monkeypatch):
    monkeypatch.setenv("JTE_TEST_SECRET", "actual-value")
    s = resolver.resolve("env://JTE_TEST_SECRET")
    assert s.reveal() == "actual-value"


def test_env_missing_raises(monkeypatch):
    monkeypatch.delenv("JTE_TEST_SECRET", raising=False)
    with pytest.raises(SecretError) as exc:
        resolver.resolve("env://JTE_TEST_SECRET")
    assert "JTE_TEST_SECRET" in str(exc.value)


def test_empty_var_name_raises():
    with pytest.raises(SecretError):
        resolver.resolve("env://")


def test_unknown_scheme_raises():
    with pytest.raises(SecretError):
        resolver.resolve("ftp://nope")


def test_cache_returns_same_instance(monkeypatch):
    monkeypatch.setenv("JTE_TEST_SECRET", "cached")
    s1 = resolver.resolve("env://JTE_TEST_SECRET")
    s2 = resolver.resolve("env://JTE_TEST_SECRET")
    assert s1 is s2


def test_cache_expires(monkeypatch):
    monkeypatch.setenv("JTE_TEST_SECRET", "first")
    resolver.resolve("env://JTE_TEST_SECRET", ttl_seconds=0)
    monkeypatch.setenv("JTE_TEST_SECRET", "second")
    s2 = resolver.resolve("env://JTE_TEST_SECRET", ttl_seconds=0)
    assert s2.reveal() == "second"
