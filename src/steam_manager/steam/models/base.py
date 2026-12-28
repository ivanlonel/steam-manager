"""The base of every payload model, and the reports of its unknown and its wrong fields."""

from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field, RootModel

if TYPE_CHECKING:
    from collections.abc import MutableSet

    from pydantic import ValidationError

__all__ = ["SteamModel", "StoredInt", "invalid_fields", "unknown_fields"]

type StoredInt = Annotated[int, Field(ge=-(2**63), lt=2**63)]
"""
A whole number that SQLite can hold: a larger one makes the answer malformed as it is read.

For the fields that a load doesn't turn into ``Rows`` one answer at a time. ``Rows`` checks the
others.

:meta hide-value:
"""


class SteamModel(BaseModel):
    """
    A part of an answer Steam sent. Fields nothing declares are kept, to be reported.

    Lists are declared as tuples defaulting to ``()``: an immutable default suits a frozen
    model, and needs no ``default_factory``.
    """

    model_config = ConfigDict(extra="allow", frozen=True)


def invalid_fields(error: ValidationError) -> str:
    """
    Say where and how an answer failed validation, never with a value from it.

    :param error: The validation error.
    :return: Each failure's location and type, such as ``tags.0.tagid: int_parsing``.
    """
    return "; ".join(
        f"{'.'.join(map(str, failure['loc'])) or 'answer'}: {failure['type']}"
        for failure in error.errors(include_url=False, include_context=False, include_input=False)
    )


def unknown_fields(model: BaseModel) -> list[str]:
    """
    List the fields of *model*, at any depth, that no model declares.

    An unknown field holding ``None``, ``[]`` or ``{}`` isn't listed: Steam sends such empty
    placeholders, and the notebooks' loader skipped them too.

    :param model: A validated answer.
    :return: The sorted paths of the unknown fields, such as ``purchase_options[].new``. A list
        item adds ``[]`` and a mapping value ``*``.
    """
    paths: set[str] = set()
    _collect(model, "", paths)
    return sorted(paths)


def _collect(value: object, path: str, paths: MutableSet[str]) -> None:
    """
    Add to *paths* the unknown fields within *value*, which sits at *path*.

    :param value: A model, a list or mapping that may hold models, or a plain value.
    :param path: Where *value* sits in the answer.
    :param paths: The paths found so far.
    """
    if isinstance(value, RootModel):
        # Its one field is pydantic's, not Steam's: what it holds sits at its own path.
        _collect(value.root, path, paths)
    elif isinstance(value, BaseModel):
        for key, extra in (value.model_extra or {}).items():
            if extra not in (None, [], {}):
                paths.add(_join(path, key))
        for name in type(value).model_fields:
            _collect(getattr(value, name), _join(path, name), paths)
    elif isinstance(value, list | tuple):
        for item in value:
            _collect(item, f"{path}[]", paths)
    elif isinstance(value, dict):
        for item in value.values():
            _collect(item, _join(path, "*"), paths)


def _join(path: str, name: str) -> str:
    """
    Append *name* to *path*.

    :param path: A path, or ``""`` at the top.
    :param name: A field name.
    :return: The longer path.
    """
    return f"{path}.{name}" if path else name
