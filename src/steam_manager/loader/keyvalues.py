"""Read Steam's KeyValues: a package's contents, which are binary, and an app's, a text."""

import re
from struct import Struct
from typing import TYPE_CHECKING, Final

from steam_manager.loader.rows import MalformedAnswerError

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["read_binary", "read_text"]

_OBJECT: Final = 0
_TEXT: Final = 1
_NUMBERS: Final[Mapping[int, Struct]] = {
    2: Struct("<i"),
    3: Struct("<f"),
    7: Struct("<Q"),
    10: Struct("<q"),
}
_END: Final = 8
_QUOTED: Final = r'"((?:[^"\\]++|\\.)*+)"'
# A name with a text, a name with the start of a block, or the end of one.
_ITEM: Final = re.compile(rf"\s*(?:{_QUOTED}\s*(?:{_QUOTED}|[{{])|[}}])", re.DOTALL)
_ESCAPE: Final = re.compile(r'\\([\\"nt])')
_MEANT: Final[Mapping[str, str]] = {"\\": "\\", '"': '"', "n": "\n", "t": "\t"}
_DEEPEST: Final = 100  # Steam's go 6 deep
_CUT: Final = "its KeyValues end early"
_PAST: Final = "its KeyValues go on after their end"


def read_binary(data: bytes) -> dict[str, object]:
    r"""
    Read an object of binary KeyValues, to its end.

    :param data: The object: for each value its kind, its name and itself, then an end.
    :return: Its objects, texts and numbers, by name. A byte of a text that isn't UTF-8 shows as
        its number, such as ``\xe9``.
    :raise MalformedAnswerError: When the data ends early or goes on after the end, nests too
        deep, holds another kind of value, or gives two the same name, as one of them would be
        lost.
    """
    root: dict[str, object] = {}
    opened, at = [root], 0  # a list, not recursion: broken data can open objects without end
    while opened:
        if at == len(data):
            raise MalformedAnswerError(_CUT)
        kind, at = data[at], at + 1
        if kind == _END:
            opened.pop()
            continue
        name, at = _text(data, at)
        holder = opened[-1]
        if name in holder:
            message = "its KeyValues name a value twice"
            raise MalformedAnswerError(message)
        if kind == _OBJECT:
            inner: dict[str, object] = {}
            holder[name] = inner
            _open(opened, inner)
        elif kind == _TEXT:
            holder[name], at = _text(data, at)
        elif kind in _NUMBERS:
            holder[name], at = _number(data, at, _NUMBERS[kind])
        else:
            message = f"its KeyValues hold a value of an unknown kind, {kind}"
            raise MalformedAnswerError(message)
    if at < len(data):
        raise MalformedAnswerError(_PAST)
    return root


def read_text(text: str) -> dict[str, object]:
    r"""
    Read a value of KeyValues text, and its name.

    :param text: The name, then the value: a text in quotes, or a block in braces.
    :return: The value by its name, and what a block holds by each name in it. A name that comes
        again in a block has a list of its values. A backslash that escapes nothing stays, as in
        ``\xe9``, the number of a byte that isn't UTF-8.
    :raise MalformedAnswerError: When the text ends early, goes on after the value, nests too
        deep, or can't be read.
    """
    root: dict[str, object] = {}
    opened, at = [root], 0
    while len(opened) > 1 or not root:
        item = _ITEM.match(text, at)
        if item is None or (item[1] is None and len(opened) == 1):
            message = f"its KeyValues can't be read at character {at}"
            raise MalformedAnswerError(message if text[at:].strip() else _CUT)
        at = item.end()
        if item[1] is None:
            opened.pop()
            continue
        inner: dict[str, object] = {}
        name, value = _unescaped(item[1]), inner if item[2] is None else _unescaped(item[2])
        holder = opened[-1]
        if name not in holder:
            holder[name] = value
        elif isinstance(held := holder[name], list):
            held.append(value)
        else:
            holder[name] = [held, value]
        if value is inner:
            _open(opened, inner)
    if text[at:].strip():
        raise MalformedAnswerError(_PAST)
    return root


def _open(opened: list[dict[str, object]], inner: dict[str, object]) -> None:
    """
    Go into an object or a block.

    :param opened: Those open around it, the outermost first; it is added.
    :param inner: What to go into.
    :raise MalformedAnswerError: When it is deeper than any that Steam sends.
    """
    if len(opened) > _DEEPEST:
        message = f"its KeyValues nest more than {_DEEPEST} deep"
        raise MalformedAnswerError(message)
    opened.append(inner)


def _unescaped(text: str) -> str:
    """
    Take the escapes out of a text.

    :param text: The text, as it stands between quotes.
    :return: What it says.
    """
    return _ESCAPE.sub(lambda found: _MEANT[found[1]], text) if "\\" in text else text


def _text(data: bytes, at: int) -> tuple[str, int]:
    """
    Read a text, which a zero byte ends.

    :param data: The data.
    :param at: Where the text starts.
    :return: The text, and where the next thing starts.
    :raise MalformedAnswerError: When the data ends before it does.
    """
    end = data.find(0, at)
    if end < 0:
        raise MalformedAnswerError(_CUT)
    return data[at:end].decode(errors="backslashreplace"), end + 1


def _number(data: bytes, at: int, packed: Struct) -> tuple[float, int]:
    """
    Read a number.

    :param data: The data.
    :param at: Where the number starts.
    :param packed: How it is packed.
    :return: The number, and where the next thing starts.
    :raise MalformedAnswerError: When the data ends before it does.
    """
    end = at + packed.size
    if end > len(data):
        raise MalformedAnswerError(_CUT)
    (number,) = packed.unpack(data[at:end])
    return number, end
