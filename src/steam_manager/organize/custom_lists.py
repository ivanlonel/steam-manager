"""Custom lists: named sets of apps the user keeps, each until it is deleted."""

import itertools
import json
from typing import TYPE_CHECKING, Final

from sqlalchemy import delete, func, insert, select

from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import CustomList, CustomListApp
from steam_manager.organize.common import (
    BATCH,
    Changes,
    ImportFileError,
    Naming,
    UserDataError,
    appid_in,
    bad_rows,
    name_problem,
    read_csv,
    writing,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, MutableSequence
    from collections.abc import Set as AbstractSet
    from pathlib import Path

    from sqlalchemy import Connection, Engine

__all__ = [
    "ListError",
    "add",
    "changes",
    "create",
    "delete_list",
    "listed",
    "members",
    "read_import",
    "remove",
    "rename",
    "replace",
]


class ListError(UserDataError):
    """A custom list can't be used or changed as asked; the message says why."""


_NAMING: Final = Naming(
    CustomList,
    CustomList.name,
    CustomList.name,
    ListError,
    "custom list",
    "list",
    "lists",
    "there are no lists yet: create one with steam-manager lists create",
)


def listed(engine: Engine) -> list[tuple[str, int]]:
    """
    List the custom lists, with how many apps each holds.

    :param engine: The profile database.
    :return: Each list and its count of apps, by name.
    """
    return _NAMING.counted(engine, CustomListApp.custom_list)


def create(engine: Engine, name: str) -> str:
    """
    Create an empty custom list.

    :param engine: The profile database.
    :param name: Its name, as typed.
    :return: The name, without the spaces around it.
    :raise ListError: When a list has that name already.
    """
    name = _NAMING.clean(name)
    with writing(engine) as connection:
        _NAMING.free(connection, name)
        connection.execute(insert(CustomList).values(name=name))
    return name


def rename(engine: Engine, name: str, new: str) -> str:
    """
    Rename a custom list, which keeps its apps.

    :param engine: The profile database.
    :param name: The list.
    :param new: Its new name, as typed.
    :return: The new name, without the spaces around it.
    :raise ListError: When the list doesn't exist, or another has the new name.
    """
    return _NAMING.rename(engine, name, new)


def delete_list(engine: Engine, name: str) -> int:
    """
    Delete a custom list and take its apps out of it.

    :param engine: The profile database.
    :param name: The list.
    :return: How many apps it held.
    :raise ListError: When it doesn't exist.
    """
    with writing(engine) as connection:
        _NAMING.known(connection, name)
        held = connection.scalar(select(func.count()).where(CustomListApp.custom_list == name))
        # Its apps go with it: their foreign key cascades the delete.
        connection.execute(delete(CustomList).where(CustomList.name == name))
    return held or 0


def add(engine: Engine, name: str, appids: Iterable[int]) -> int:
    """
    Put apps in a custom list.

    :param engine: The profile database.
    :param name: The list.
    :param appids: The apps, which no sync may have fetched yet.
    :return: How many it put in: those already there aren't counted.
    :raise ListError: When the list doesn't exist.
    """
    wanted = set(appids)
    with writing(engine) as connection:
        _NAMING.known(connection, name)
        query = select(CustomListApp.appid).where(
            CustomListApp.custom_list == name, CustomListApp.appid.in_(wanted)
        )
        adding = sorted(wanted - set(connection.scalars(query)))
        if adding:
            connection.execute(
                insert(CustomListApp),
                [{"custom_list": name, "appid": appid} for appid in adding],
            )
    return len(adding)


def remove(engine: Engine, name: str, appids: Iterable[int]) -> int:
    """
    Take apps out of a custom list.

    :param engine: The profile database.
    :param name: The list.
    :param appids: The apps.
    :return: How many it took out: those not there aren't counted.
    :raise ListError: When the list doesn't exist.
    """
    with writing(engine) as connection:
        _NAMING.known(connection, name)
        statement = delete(CustomListApp).where(
            CustomListApp.custom_list == name, CustomListApp.appid.in_(set(appids))
        )
        return connection.execute(statement).rowcount


def members(engine: Engine, name: str) -> list[tuple[int, str | None]]:
    """
    List a custom list's apps.

    :param engine: The profile database.
    :param name: The list.
    :return: Each app and its name, ``None`` for one no sync has fetched yet, by appid.
    :raise ListError: When the list doesn't exist.
    """
    query = (
        select(CustomListApp.appid, App.name)
        .outerjoin(App, App.appid == CustomListApp.appid)
        .where(CustomListApp.custom_list == name)
        .order_by(CustomListApp.appid)
    )
    with engine.connect() as connection:
        _NAMING.known(connection, name)
        return [(row[0], row[1]) for row in connection.execute(query)]


def _names_in(cell: str) -> list[str] | None:
    """
    Read the lists a ``custom_lists`` cell names, as ``v_tracked`` writes them.

    :param cell: A JSON array of names.
    :return: The names, without surrounding spaces and empty ones, or ``None`` when the cell
        isn't such an array.
    """
    try:
        names = json.loads(cell)
    except json.JSONDecodeError:
        return None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return None
    return [name.strip() for name in names if name.strip()]


def _row_names(cell: str, line: int, problems: MutableSequence[str], *, arrays: bool) -> list[str]:
    """
    Read the lists a row of an import names, noting why when they can't be read.

    :param cell: The row's list cell, without the spaces around it.
    :param line: The line the row starts on.
    :param problems: Where a bad row's ``line <n>: <why>`` goes.
    :param arrays: Whether the cell is a JSON array of names, as ``v_tracked`` has it.
    :return: The names, or none when the row names no list or is bad.
    """
    if not cell:
        return []
    names = _names_in(cell) if arrays else [cell]
    if names is None:
        problems.append(f"line {line}: custom_lists isn't a JSON array of names")
        return []
    named = [problem for name in names if (problem := name_problem(name, _NAMING.kind))]
    problems.extend(f"line {line}: {problem}" for problem in named)
    return [] if named else names


def read_import(path: Path) -> dict[str, frozenset[int]]:
    """
    Read the custom lists' apps a CSV file gives.

    The file has an ``appid`` column, and either ``custom_list``, a row per membership, as an
    export of ``custom_list_app`` has it, or ``custom_lists``, a JSON array of names per app, as
    an export of ``v_tracked`` has it. Other columns are ignored, and a row naming no list is
    skipped.

    :param path: The file.
    :return: Each list's apps, lists in the file's order.
    :raise ImportFileError: When the file can't be read or lacks a column, or rows are bad: an
        appid that isn't one, a ``custom_lists`` cell that isn't an array of names, or a name
        holding a control character. Every bad row is named.
    """
    table = read_csv(path)
    arrays = "custom_list" not in table.header and "custom_lists" in table.header
    column = "custom_lists" if arrays else "custom_list"
    for needed in ("appid", column):
        if needed not in table.header:
            message = (
                f"{path} has no column {needed}; it needs appid and custom_list,"
                " or custom_lists as v_tracked has it"
            )
            raise ImportFileError(message)
    found: dict[str, set[int]] = {}
    problems: list[str] = []
    for line, row in table.rows:
        names = _row_names(row[column].strip(), line, problems, arrays=arrays)
        if not names:
            continue
        appid = appid_in(row, line, problems)
        if appid is None:
            continue
        for name in names:
            found.setdefault(name, set()).add(appid)
    if problems:
        raise bad_rows(path, problems)
    return {name: frozenset(appids) for name, appids in found.items()}


def _memberships(connection: Connection) -> set[tuple[str, int]]:
    """
    Read every list's apps.

    :param connection: The profile database.
    :return: Each list and app in it.
    """
    query = select(CustomListApp.custom_list, CustomListApp.appid)
    return {(row[0], row[1]) for row in connection.execute(query)}


def _compare(
    current: AbstractSet[tuple[str, int]],
    names: Iterable[str],
    wanted: Mapping[str, frozenset[int]],
) -> tuple[Changes, set[tuple[str, int]]]:
    """
    Count what giving every list its wanted apps, and only those, changes.

    :param current: Each list and app in it now.
    :param names: The lists there are.
    :param wanted: Each list's apps wanted.
    :return: The apps put in a list and taken out of one, the lists created, and the
        memberships wanted.
    """
    pairs = {(name, appid) for name, appids in wanted.items() for appid in appids}
    there = set(names)
    created = tuple(name for name in wanted if name not in there)
    # Apps, not memberships: one app joining two lists is one app put in a list.
    added = {appid for _, appid in pairs - current}
    removed = {appid for _, appid in current - pairs}
    return Changes(added=len(added), removed=len(removed), created=created), pairs


def changes(engine: Engine, wanted: Mapping[str, frozenset[int]]) -> Changes:
    """
    Count what replacing every list's apps with *wanted* would change, changing nothing.

    :param engine: The profile database.
    :param wanted: Each list's apps wanted, as :func:`read_import` reads them.
    :return: The apps it would put in a list and take out of one, and the lists it would
        create.
    """
    with engine.connect() as connection:
        return _compare(_memberships(connection), _NAMING.names(connection), wanted)[0]


def replace(engine: Engine, wanted: Mapping[str, frozenset[int]]) -> Changes:
    """
    Replace every list's apps with *wanted*: a list it leaves out is kept, empty.

    A list it names that doesn't exist is created.

    :param engine: The profile database.
    :param wanted: Each list's apps wanted, as :func:`read_import` reads them.
    :return: The apps it put in a list and took out of one, and the lists it created.
    """
    with writing(engine) as connection:
        current = _memberships(connection)
        found, pairs = _compare(current, _NAMING.names(connection), wanted)
        if found.created:
            connection.execute(insert(CustomList), [{"name": name} for name in found.created])
        gone: dict[str, list[int]] = {}
        for name, appid in sorted(current - pairs):
            gone.setdefault(name, []).append(appid)
        for name, appids in gone.items():
            for chunk in itertools.batched(appids, BATCH, strict=False):
                connection.execute(
                    delete(CustomListApp).where(
                        CustomListApp.custom_list == name, CustomListApp.appid.in_(chunk)
                    )
                )
        adding = sorted(pairs - current)
        if adding:
            connection.execute(
                insert(CustomListApp),
                [{"custom_list": name, "appid": appid} for name, appid in adding],
            )
    return found
