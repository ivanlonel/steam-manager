"""Custom lists: named sets of apps the user keeps, each until it is deleted."""

from typing import TYPE_CHECKING, Final

from sqlalchemy import delete, func, insert, select

from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import CustomList, CustomListApp
from steam_manager.organize.common import Naming, writing

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy import Engine

__all__ = ["ListError", "add", "create", "delete_list", "listed", "members", "remove", "rename"]


class ListError(ValueError):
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
