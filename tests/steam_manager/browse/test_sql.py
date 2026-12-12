"""Tests for quoting, checking and ordering the SQL fragments a user types."""

import sqlite3
from contextlib import closing

import pytest
from hypothesis import given
from hypothesis import strategies as st

from steam_manager.browse.sql import (
    FragmentError,
    QueryError,
    and_condition,
    check_fragment,
    order_to_front,
    quote_name,
)


@given(st.text(min_size=1).filter(lambda name: "\x00" not in name))
def test_quote_name_round_trips_through_sqlite(name: str) -> None:
    """A quoted name is read back by SQLite as the name itself."""
    with closing(sqlite3.connect(":memory:")) as connection:
        cursor = connection.execute(f"SELECT 1 AS {quote_name(name)}")
        assert cursor.description[0][0] == name


@pytest.mark.parametrize(
    "fragment",
    ["1; DROP TABLE app", "(1", "1)", "name = 'x", '"name', "1 /* open", "[name", "`name"],
)
def test_check_fragment_refuses(fragment: str) -> None:
    """A second statement, unbalanced parentheses and unterminated text are refused."""
    with pytest.raises(FragmentError, match="the filter"):
        check_fragment(fragment, what="the filter")


def test_fragment_errors_are_query_errors() -> None:
    """A refused fragment is one of the errors the user's SQL can meet."""
    assert issubclass(FragmentError, QueryError)
    assert issubclass(QueryError, ValueError)


def test_check_fragment_allows_semicolons_and_parentheses_inside_text() -> None:
    """A semicolon or parenthesis inside a string, name or comment is the user's text."""
    fragment = " name = 'a;(b' AND \"x;)\" = [y(] /* ;( */ -- );\n "
    assert check_fragment(fragment, what="the filter") == fragment.strip()


def test_check_fragment_allows_a_doubled_quote() -> None:
    """A quote doubled inside a string is part of it, not its end."""
    assert check_fragment("name = 'it''s'", what="the filter") == "name = 'it''s'"


def test_check_fragment_allows_an_empty_fragment() -> None:
    """An empty filter or order means none."""
    assert not check_fragment("  \n ", what="the order")


@pytest.mark.parametrize(
    ("order", "column", "expected"),
    [
        ("", "name", '"name" ASC'),
        ('"name" ASC', "name", '"name" DESC'),
        ("name", "name", '"name" DESC'),
        ("[name] asc", "name", '"name" DESC'),
        ('"name" DESC, "appid" ASC', "name", '"appid" ASC'),
        ('"name" DESC', "name", ""),
        ('"appid" DESC', "name", '"name" ASC, "appid" DESC'),
        ("appid, NAME desc", "name", '"name" ASC, appid'),
        ("length(name) DESC", "name", '"name" ASC, length(name) DESC'),
        ("'a,b', appid", "x", "\"x\" ASC, 'a,b', appid"),
        ('"vr_support.vrhmd" ASC', "vr_support.vrhmd", '"vr_support.vrhmd" DESC'),
        ('appid, "name" DESC', "name", '"name" ASC, appid'),
        ('"say ""hi""" ASC', 'say "hi"', '"say ""hi""" DESC'),
    ],
)
def test_order_to_front(order: str, column: str, expected: str) -> None:
    """A header click puts its column first, then reverses it, then removes it."""
    assert order_to_front(order, column) == expected


@pytest.mark.parametrize(
    ("expression", "addition", "expected"),
    [
        ("", '"n" >= 3', '"n" >= 3'),
        ("a = 1", '"n" >= 3', 'a = 1 AND "n" >= 3'),
        ("a = 1 OR b = 2", '"n" >= 3', '(a = 1 OR b = 2) AND "n" >= 3'),
        ("(a = 1 OR b = 2)", '"n" >= 3', '(a = 1 OR b = 2) AND "n" >= 3'),
        ("name = 'x OR y'", '"n" >= 3', "name = 'x OR y' AND \"n\" >= 3"),
        ('"OR" = 1', '"n" >= 3', '"OR" = 1 AND "n" >= 3'),
        ("a = 1 -- or b\n", '"n" >= 3', 'a = 1 -- or b\nAND "n" >= 3'),
        ("a = 1 or b = 2", '"n" >= 3', '(a = 1 or b = 2) AND "n" >= 3'),
        ("a = 1 OR b = 2 -- c", '"n" >= 3', '(a = 1 OR b = 2 -- c\n) AND "n" >= 3'),
    ],
)
def test_and_condition(expression: str, addition: str, expected: str) -> None:
    """A header filter joins by AND; an OR outside parentheses and quotes is wrapped first."""
    assert and_condition(expression, addition) == expected


def test_and_condition_refuses_a_broken_filter() -> None:
    """A filter the user left open is refused before anything joins it."""
    with pytest.raises(FragmentError, match="the filter"):
        and_condition("name = 'x", '"n" >= 3')
