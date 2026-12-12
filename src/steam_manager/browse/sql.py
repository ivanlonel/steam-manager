"""
Quote, check and order the SQL fragments a user types: a filter condition and an ORDER BY.

A fragment is never parsed as SQL, only read as SQLite's tokenizer would split it: strings,
quoted names, comments and parentheses. That is enough to refuse a second statement or text left
open, and to find the top-level commas of an ORDER BY.
"""

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

__all__ = [
    "FragmentError",
    "QueryError",
    "and_condition",
    "check_fragment",
    "order_to_front",
    "quote_name",
]

_TOKEN: Final = re.compile(
    r"""
    (?P<string>'(?:[^']|'')*')
    | (?P<name>"(?:[^"]|"")*"|\[[^\]]*\]|`(?:[^`]|``)*`)
    | (?P<comment>--[^\n]*(?:\n|\Z)|/\*.*?\*/)
    | (?P<open>\()
    | (?P<close>\))
    | (?P<comma>,)
    | (?P<semicolon>;)
    | (?P<word>[A-Za-z_][A-Za-z0-9_$]*)
    | (?P<space>\s+)
    | (?P<unclosed>['"\[`]|/\*)
    | (?P<other>.)
    """,
    re.VERBOSE | re.DOTALL,
)
"""One token as SQLite reads it; ``unclosed`` is a string, name or comment that never ends."""
_QUIET: Final = frozenset({"space", "comment"})
"""Tokens that change nothing a term means."""
_DIRECTIONS: Final = frozenset({"ASC", "DESC"})


class QueryError(ValueError):
    """The user's SQL was refused, or failed; the message says why, for the user to read."""


class FragmentError(QueryError):
    """A fragment holds a second statement, or leaves a parenthesis, string or comment open."""


def quote_name(name: str) -> str:
    """
    Quote a table's or a column's name as SQLite reads it back, whatever characters it holds.

    :param name: The name.
    :return: It between double quotes, each double quote in it doubled.
    """
    return '"' + name.replace('"', '""') + '"'


def _tokens(fragment: str, what: str) -> Iterator[tuple[str, str, int]]:
    """
    Split a fragment into SQLite's tokens, checking that it is one balanced expression or list.

    :param fragment: The user's text.
    :param what: What it is, such as ``the filter``, to begin each error with.
    :yield: Each token's kind, its text, and the parenthesis depth it sits at.
    :raise FragmentError: When it holds a ``;``, leaves a parenthesis, string, quoted name or
        comment open, or closes a parenthesis it never opened.
    """
    depth = 0
    for match in _TOKEN.finditer(fragment):
        kind = match.lastgroup or "other"
        if kind == "unclosed":
            message = f"{what} leaves a string, a quoted name or a comment open"
            raise FragmentError(message)
        if kind == "semicolon":
            message = f"{what} holds a ';': it takes one condition, not a second statement"
            raise FragmentError(message)
        if kind == "close":
            depth -= 1
            if depth < 0:
                message = f"{what} closes a parenthesis it never opened"
                raise FragmentError(message)
        yield kind, match.group(), depth
        if kind == "open":
            depth += 1
    if depth:
        message = f"{what} leaves a parenthesis open"
        raise FragmentError(message)


def check_fragment(fragment: str, *, what: str) -> str:
    """
    Check that a fragment is one balanced piece of SQL, with no second statement.

    :param fragment: The user's text.
    :param what: What it is, such as ``the filter``, to begin the error with.
    :return: The fragment, stripped; empty when it holds nothing.
    :raise FragmentError: When it holds a ``;`` outside strings, names and comments, or
        leaves a parenthesis, string, quoted name or comment open.
    """
    for _ in _tokens(fragment, what):
        pass
    return fragment.strip()


def _text(tokens: Sequence[tuple[str, str, int]]) -> str:
    """
    Join tokens back into text, keeping the line end a final ``--`` comment needs.

    :param tokens: The tokens, in order.
    :return: Their text, stripped, then a line end when the last token that counts is a
        ``--`` comment, so that what follows isn't commented out.
    """
    text = "".join(token for _, token, _ in tokens).strip()
    last = next((token for kind, token, _ in reversed(tokens) if kind != "space"), "")
    return f"{text}\n" if last.startswith("--") else text


def _terms(order: str) -> list[list[tuple[str, str, int]]]:
    """
    Split an ORDER BY at its top-level commas.

    :param order: The user's ORDER BY, without the keywords.
    :return: Each term's tokens, empty terms left out.
    """
    terms: list[list[tuple[str, str, int]]] = [[]]
    for token in _tokens(order, "the order"):
        if token[0] == "comma" and token[2] == 0:
            terms.append([])
        else:
            terms[-1].append(token)
    return [term for term in terms if any(kind not in _QUIET for kind, _, _ in term)]


def _unquoted(kind: str, text: str) -> str:
    """
    Read a name as SQLite does: quoted in any of its styles, or bare.

    :param kind: ``name`` or ``word``.
    :param text: The token.
    :return: The name it stands for.
    """
    if kind == "word":
        return text
    inner = text[1:-1]
    return inner.replace(text[0] * 2, text[0]) if text[0] in '"`' else inner


def _direction(term: Sequence[tuple[str, str, int]], column: str) -> str | None:
    """
    Tell whether a term is the column alone, and in which direction.

    :param term: The term's tokens.
    :param column: The column's name.
    :return: ``ASC`` or ``DESC`` when the term is the column, bare or quoted, alone or with a
        direction; ``None`` for any other term, an expression that uses the column included.
    """
    significant = [(kind, text) for kind, text, _ in term if kind not in _QUIET]
    first_kind, first = significant[0]
    if first_kind not in {"word", "name"} or len(significant) > 2:  # noqa: PLR2004  # a name, then a direction
        return None
    # SQLite folds ASCII letters alone in names, quoted or not; bytes.lower() does just that.
    if _unquoted(first_kind, first).encode().lower() != column.encode().lower():
        return None
    if len(significant) == 1:
        return "ASC"
    direction = significant[1][1].upper()
    return direction if significant[1][0] == "word" and direction in _DIRECTIONS else None


def order_to_front(order: str, column: str) -> str:
    """
    Move a column to the front of an ORDER BY, as a header click does.

    A column already first and ascending turns descending; first and descending, it leaves the
    order. Anywhere else, or absent, it comes first, ascending. Every other term naming it alone is
    dropped; the rest keep their order and their text.

    :param order: The user's ORDER BY, without the keywords.
    :param column: The clicked column's name.
    :return: The new ORDER BY, terms joined by a comma and a space; empty when nothing is left.
    :raise FragmentError: When the order holds a ``;`` or leaves something open.
    """
    terms = _terms(order)
    directions = [_direction(term, column) for term in terms]
    rest = [
        _text(term) for term, direction in zip(terms, directions, strict=True) if not direction
    ]
    quoted = quote_name(column)
    match directions[:1]:
        case ["ASC"]:
            front = [f"{quoted} DESC"]
        case ["DESC"]:
            front = []
        case _:
            front = [f"{quoted} ASC"]
    return ", ".join([*front, *rest])


def and_condition(expression: str, addition: str) -> str:
    """
    Join a condition to the user's filter by AND, as a header filter does.

    The filter goes in parentheses first when it holds an OR outside parentheses, strings, quoted
    names and comments: OR is the one operator SQLite binds more loosely than AND.

    :param expression: The user's filter; empty for none.
    :param addition: The condition to join, already safe.
    :return: The filter AND the condition; the condition alone when the filter is empty.
    :raise FragmentError: When the filter holds a ``;`` or leaves something open.
    """
    tokens = list(_tokens(expression, "the filter"))
    if all(kind in _QUIET for kind, _, _ in tokens):
        return addition
    text = _text(tokens)
    if any(
        kind == "word" and token.upper() == "OR" and not depth for kind, token, depth in tokens
    ):
        text = f"({text})"
    separator = "" if text.endswith("\n") else " "
    return f"{text}{separator}AND {addition}"
