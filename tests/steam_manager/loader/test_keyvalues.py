"""Tests for reading Steam's binary KeyValues, in which it says what a package holds."""

from typing import Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from steam_manager.loader.keyvalues import read_binary
from steam_manager.loader.rows import MalformedAnswerError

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
        (bytes(5000), "its KeyValues end early"),
    ],
    ids=["bytes after the end", "an unknown kind", "a key twice", "objects that never end"],
)
def test_what_cant_be_read_is_malformed(data: bytes, reason: str) -> None:
    """Data of another shape says why it can't be read, without a word of what it holds."""
    with pytest.raises(MalformedAnswerError) as raised:
        read_binary(data)

    assert str(raised.value) == reason


def test_text_that_isnt_utf_8_shows_its_bytes() -> None:
    """A text in another encoding is kept, each byte that isn't UTF-8 as its number."""
    assert read_binary(b"\x01name\x00\xe9t\xe9\x00\x08") == {"name": r"\xe9t\xe9"}
