"""Canonicalization must be deterministic across machines."""
import pytest

from jira_executioner.common.canonicalize import (
    canonicalize_sql,
    sql_sha256,
    plan_sha256,
)


def test_trailing_whitespace_normalized():
    a = "SELECT 1   \nFROM dual"
    b = "SELECT 1\nFROM dual"
    assert canonicalize_sql(a) == canonicalize_sql(b)
    assert sql_sha256(a) == sql_sha256(b)


def test_line_endings_normalized():
    a = "SELECT 1\r\nFROM dual"
    b = "SELECT 1\nFROM dual"
    c = "SELECT 1\rFROM dual"
    assert sql_sha256(a) == sql_sha256(b) == sql_sha256(c)


def test_internal_whitespace_collapsed():
    a = "SELECT  1  +  2"
    b = "SELECT 1 + 2"
    assert sql_sha256(a) == sql_sha256(b)


def test_blank_leading_trailing_lines_stripped():
    a = "\n\nSELECT 1\n\n"
    b = "SELECT 1"
    assert sql_sha256(a) == sql_sha256(b)


def test_comments_preserved():
    a = "SELECT 1 -- comment"
    b = "SELECT 1"
    assert sql_sha256(a) != sql_sha256(b)


def test_case_preserved():
    a = "SELECT * FROM Orders"
    b = "SELECT * FROM orders"
    assert sql_sha256(a) != sql_sha256(b)


def test_string_literal_whitespace_preserved():
    a = "SELECT 'a  b'"
    b = "SELECT 'a b'"
    assert sql_sha256(a) != sql_sha256(b)


def test_meaningfully_different_sqls_have_different_hashes():
    a = "UPDATE orders SET status = 'CANCELLED' WHERE id = 1"
    b = "UPDATE orders SET status = 'CANCELLED' WHERE id = 2"
    assert sql_sha256(a) != sql_sha256(b)


def test_plan_sha_order_independent_for_keys():
    plan_a = {"phase": 1, "step": "x", "tables": ["a", "b"]}
    plan_b = {"step": "x", "tables": ["a", "b"], "phase": 1}
    assert plan_sha256(plan_a) == plan_sha256(plan_b)


def test_plan_sha_order_dependent_for_lists():
    plan_a = {"steps": ["a", "b", "c"]}
    plan_b = {"steps": ["a", "c", "b"]}
    assert plan_sha256(plan_a) != plan_sha256(plan_b)


def test_plan_sha_addition_changes_hash():
    plan_a = {"steps": ["a", "b"]}
    plan_b = {"steps": ["a", "b", "c"]}
    assert plan_sha256(plan_a) != plan_sha256(plan_b)


def test_non_string_input_raises():
    with pytest.raises(TypeError):
        canonicalize_sql(123)  # type: ignore[arg-type]
