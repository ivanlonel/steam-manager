"""Tests for reading Steam's KeyValues: a package's, which are binary, and an app's, a text."""

from typing import TYPE_CHECKING, Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from steam_manager.loader.keyvalues import read_binary, read_text
from steam_manager.loader.rows import MalformedAnswerError

if TYPE_CHECKING:
    from collections.abc import Callable

DATA: Final = (
    b"\x00" + b"17906\x00"
    b"\x02status\x00\xfe\xff\xff\xff"
    b"\x01name\x00A package\x00"
    b"\x03share\x00\x00\x00\x00\x3f"
    b"\x07owner\x00\xff\xff\xff\xff\xff\xff\xff\xff"
    b"\x0asize\x00\xfe\xff\xff\xff\xff\xff\xff\xff"
    b"\x00appids\x00" + b"\x02" + b"0\x00\x5a\x00\x00\x00" + b"\x08"
    b"\x00depotids\x00\x08"
    b"\x08\x08"
)
"""An object with one value of each kind."""


def test_each_kind_of_value_is_read() -> None:
    """An object holds objects, texts and numbers, whole or not, with a sign or without."""
    assert read_binary(DATA) == {
        "17906": {
            "status": -2,
            "name": "A package",
            "share": 0.5,
            "owner": 2**64 - 1,
            "size": -2,
            "appids": {"0": 90},
            "depotids": {},
        }
    }


@given(length=st.integers(0, len(DATA) - 1))
def test_cut_short_it_is_malformed(length: int) -> None:
    """Data that ends before its object does is never taken for the whole of it."""
    with pytest.raises(MalformedAnswerError, match=r"^its KeyValues end early$"):
        read_binary(DATA[:length])


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (DATA + b"\x08", "its KeyValues go on after their end"),
        (b"\x05name\x00\x00\x00\x08", "its KeyValues hold a value of an unknown kind, 5"),
        (b"\x01name\x00A\x00\x01name\x00B\x00\x08", "its KeyValues name a value twice"),
    ],
    ids=["bytes after the end", "an unknown kind", "a key twice"],
)
def test_what_cant_be_read_is_malformed(data: bytes, reason: str) -> None:
    """Data of another shape says why it can't be read, without a word of what it holds."""
    with pytest.raises(MalformedAnswerError) as raised:
        read_binary(data)

    assert str(raised.value) == reason


def test_text_that_isnt_utf_8_shows_its_bytes() -> None:
    """A text in another encoding is kept, each byte that isn't UTF-8 as its number."""
    assert read_binary(b"\x01name\x00\xe9t\xe9\x00\x08") == {"name": r"\xe9t\xe9"}


TEXT: Final = (
    '"appinfo"\n{\n'
    '\t"appid"\t\t"620"\n'
    '\t"common"\n\t{\n'
    '\t\t"name"\t\t"A \\"quoted\\" name"\n'
    '\t\t"folder"\t\t"C:\\\\Games"\n'
    '\t\t"lines"\t\t"one\\ntwo\\tthree"\n'
    '\t\t"odd"\t\t"\\xe9"\n'
    '\t\t"empty"\t\t""\n'
    "\t}\n"
    '\t"extended"\n\t{\n\t}\n'
    "}"
)
"""An app as Steam tells of it, shortened: blocks in blocks, and a text of each kind."""


def test_text_is_read() -> None:
    """A block holds texts and blocks; a backslash that escapes nothing is part of the text."""
    assert read_text(TEXT + "\n") == {
        "appinfo": {
            "appid": "620",
            "common": {
                "name": 'A "quoted" name',
                "folder": r"C:\Games",
                "lines": "one\ntwo\tthree",
                "odd": r"\xe9",
                "empty": "",
            },
            "extended": {},
        }
    }


def test_a_key_that_repeats_holds_each_value() -> None:
    """A few apps' texts name several values the same: none is lost, and their order stays."""
    text = '"install"{"string" "a" "string"{"b" "c"} "string" "a" "other" "d"}'

    assert read_text(text) == {"install": {"string": ["a", {"b": "c"}, "a"], "other": "d"}}


@given(length=st.integers(0, len(TEXT) - 1))
def test_text_cut_short_is_malformed(length: int) -> None:
    """Text that ends before its block does is never taken for the whole of it."""
    with pytest.raises(MalformedAnswerError):
        read_text(TEXT[:length])


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (TEXT[:-1], "its KeyValues end early"),
        (TEXT + "}", "its KeyValues go on after their end"),
        ('"a"{"b" c}', "its KeyValues can't be read at character 4"),
        ('"a"{{}}', "its KeyValues can't be read at character 4"),
        ('"a"{"b"}', "its KeyValues can't be read at character 4"),
        ("}", "its KeyValues can't be read at character 0"),
    ],
    ids=[
        "cut short",
        "more after the end",
        "a word without quotes",
        "a block without a key",
        "a key without a value",
        "an end without a block",
    ],
)
def test_text_that_cant_be_read_is_malformed(text: str, reason: str) -> None:
    """Text of another shape says where it can't be read, without a word of what it holds."""
    with pytest.raises(MalformedAnswerError) as raised:
        read_text(text)

    assert str(raised.value) == reason


@pytest.mark.parametrize(
    "read",
    [
        lambda depth: read_binary(b"\x00a\x00" * depth + b"\x08" * (depth + 1)),
        lambda depth: read_text('"a"{' * depth + "}" * depth),
    ],
    ids=["binary", "text"],
)
def test_blocks_nested_too_deep_are_malformed(read: Callable[[int], object]) -> None:
    """Steam's go 6 deep; thousands, in a broken answer, would end a load where it writes them."""
    read(100)

    with pytest.raises(MalformedAnswerError, match=r"^its KeyValues nest more than 100 deep$"):
        read(101)
