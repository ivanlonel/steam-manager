"""Read Steam's binary KeyValues, the form in which it says what a package holds."""

from struct import Struct
from typing import TYPE_CHECKING, Final

from steam_manager.loader.rows import MalformedAnswerError

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["read_binary"]

_OBJECT: Final = 0
_TEXT: Final = 1
_NUMBERS: Final[Mapping[int, Struct]] = {
    2: Struct("<i"),
    3: Struct("<f"),
    7: Struct("<Q"),
    10: Struct("<q"),
}
_END: Final = 8
_CUT: Final = "its KeyValues end early"


def read_binary(data: bytes) -> dict[str, object]:
    r"""
    Read an object of binary KeyValues, to its end.

    :param data: The object: for each value its kind, its name and itself, then an end.
    :return: Its objects, texts and numbers, by name. A byte of a text that isn't UTF-8 shows as
        its number, such as ``\xe9``.
    :raise MalformedAnswerError: When the data ends early or goes on after the end, holds another
        kind of value, or gives two the same name, as one of them would be lost.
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
            opened.append(inner)
        elif kind == _TEXT:
            holder[name], at = _text(data, at)
        elif kind in _NUMBERS:
            holder[name], at = _number(data, at, _NUMBERS[kind])
        else:
            message = f"its KeyValues hold a value of an unknown kind, {kind}"
            raise MalformedAnswerError(message)
    if at < len(data):
        message = "its KeyValues go on after their end"
        raise MalformedAnswerError(message)
    return root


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
