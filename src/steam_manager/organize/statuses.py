"""Tracking statuses: the set the user customizes, and the status each app has."""

from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert

from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import TrackedApp, TrackingStatus
from steam_manager.organize.common import clean_name, writing

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date

    from sqlalchemy import Connection, Engine

__all__ = [
    "StatusError",
    "Tracked",
    "add",
    "clear",
    "give",
    "listed",
    "remove",
    "rename",
    "tracked",
]

_WHAT = "tracking status"


class StatusError(ValueError):
    """A tracking status can't be used or changed as asked; the message says why."""


class Tracked(NamedTuple):
    """An app with a tracking status."""

    appid: int
    """The app."""
    name: str | None
    """Its name, or ``None`` when no sync has fetched it yet."""
    status: str
    """Its tracking status."""
    changed: str
    """The day the user last changed it, as ``YYYY-MM-DD``."""


def _names(connection: Connection) -> list[str]:
    """
    Read the statuses' names.

    :param connection: The profile database.
    :return: The names, in order.
    """
    return list(connection.scalars(select(TrackingStatus.name).order_by(TrackingStatus.position)))


def _known(connection: Connection, name: str) -> str:
    """
    Check that a status exists.

    :param connection: The profile database.
    :param name: The status, as typed.
    :return: The status.
    :raise StatusError: When it doesn't, naming the ones there are.
    """
    names = _names(connection)
    if name in names:
        return name
    if not names:
        message = "there are no statuses: add one with steam-manager tracking add-status"
        raise StatusError(message)
    message = f'no status "{name}"; the statuses are: {", ".join(names)}'
    raise StatusError(message)


def _free(connection: Connection, name: str) -> None:
    """
    Check that no status has a name yet.

    :param connection: The profile database.
    :param name: The name.
    :raise StatusError: When one has.
    """
    if name in _names(connection):
        message = f'there is already a status "{name}"'
        raise StatusError(message)


def listed(engine: Engine) -> list[tuple[str, int]]:
    """
    List the tracking statuses, with how many apps have each.

    :param engine: The profile database.
    :return: Each status and its count of apps, in order.
    """
    count = func.count(TrackedApp.appid)
    query = (
        select(TrackingStatus.name, count)
        .outerjoin(TrackedApp, TrackedApp.tracking_status == TrackingStatus.name)
        .group_by(TrackingStatus.name, TrackingStatus.position)
        .order_by(TrackingStatus.position)
    )
    with engine.connect() as connection:
        return [(row[0], row[1]) for row in connection.execute(query)]


def add(engine: Engine, name: str) -> str:
    """
    Add a tracking status, after the others.

    :param engine: The profile database.
    :param name: Its name, as typed.
    :return: The name, without the spaces around it.
    :raise StatusError: When a status has that name already.
    """
    name = clean_name(name, _WHAT)
    with writing(engine) as connection:
        _free(connection, name)
        last = connection.scalar(select(func.max(TrackingStatus.position))) or 0
        connection.execute(insert(TrackingStatus).values(name=name, position=last + 1))
    return name


def rename(engine: Engine, name: str, new: str) -> str:
    """
    Rename a tracking status, on every app that has it too.

    :param engine: The profile database.
    :param name: The status.
    :param new: Its new name, as typed.
    :return: The new name, without the spaces around it.
    :raise StatusError: When the status doesn't exist, or another has the new name.
    """
    new = clean_name(new, _WHAT)
    with writing(engine) as connection:
        _known(connection, name)
        if new != name:
            _free(connection, new)
        # The apps follow: their foreign key cascades the rename.
        connection.execute(
            update(TrackingStatus).where(TrackingStatus.name == name).values(name=new)
        )
    return new


def remove(engine: Engine, name: str, *, to: str | None, today: date) -> int:
    """
    Remove a tracking status, first moving its apps to another when asked.

    :param engine: The profile database.
    :param name: The status.
    :param to: The status to move its apps to, or ``None`` to remove only a status no app has.
    :param today: The day the moved apps changed status.
    :return: How many apps moved.
    :raise StatusError: When either status doesn't exist, *to* is the status itself, or apps
        have it and *to* is ``None``.
    """
    with writing(engine) as connection:
        _known(connection, name)
        moved = 0
        if to is not None:
            if to == name:
                message = "--to names the status being removed"
                raise StatusError(message)
            _known(connection, to)
            moving = (
                update(TrackedApp)
                .where(TrackedApp.tracking_status == name)
                .values(tracking_status=to, tracking_status_changed=today.isoformat())
            )
            moved = connection.execute(moving).rowcount
        held = connection.scalar(select(func.count()).where(TrackedApp.tracking_status == name))
        if held:
            apps = "1 app has" if held == 1 else f"{held} apps have"
            message = f'{apps} the status "{name}": move them with --to <status>'
            raise StatusError(message)
        connection.execute(delete(TrackingStatus).where(TrackingStatus.name == name))
    return moved


def give(engine: Engine, status: str, appids: Iterable[int], today: date) -> tuple[int, int]:
    """
    Give apps a tracking status, dated today where it changes.

    :param engine: The profile database.
    :param status: The status.
    :param appids: The apps, which no sync may have fetched yet.
    :param today: The day of the change.
    :return: How many apps it changed, and how many had that status already.
    :raise StatusError: When the status doesn't exist.
    """
    wanted = set(appids)
    with writing(engine) as connection:
        _known(connection, status)
        query = select(TrackedApp.appid).where(
            TrackedApp.appid.in_(wanted), TrackedApp.tracking_status == status
        )
        changing = sorted(wanted - set(connection.scalars(query)))
        if changing:
            day = today.isoformat()
            statement = insert(TrackedApp)
            connection.execute(
                statement.on_conflict_do_update(
                    index_elements=[TrackedApp.appid],
                    set_={
                        "tracking_status": statement.excluded.tracking_status,
                        "tracking_status_changed": statement.excluded.tracking_status_changed,
                    },
                ),
                [
                    {"appid": appid, "tracking_status": status, "tracking_status_changed": day}
                    for appid in changing
                ],
            )
    return len(changing), len(wanted) - len(changing)


def clear(engine: Engine, appids: Iterable[int]) -> int:
    """
    Take apps' tracking status away.

    :param engine: The profile database.
    :param appids: The apps.
    :return: How many had one.
    """
    with writing(engine) as connection:
        return connection.execute(
            delete(TrackedApp).where(TrackedApp.appid.in_(set(appids)))
        ).rowcount


def tracked(engine: Engine, status: str | None = None) -> list[Tracked]:
    """
    List the apps with a tracking status.

    :param engine: The profile database.
    :param status: Only those with this status, or every one when ``None``.
    :return: The apps, in the statuses' order, then by appid.
    :raise StatusError: When *status* doesn't exist.
    """
    query = (
        select(
            TrackedApp.appid,
            App.name,
            TrackedApp.tracking_status,
            TrackedApp.tracking_status_changed,
        )
        .join(TrackingStatus, TrackingStatus.name == TrackedApp.tracking_status)
        .outerjoin(App, App.appid == TrackedApp.appid)
        .order_by(TrackingStatus.position, TrackedApp.appid)
    )
    with engine.connect() as connection:
        if status is not None:
            query = query.where(TrackedApp.tracking_status == _known(connection, status))
        return [Tracked(*row) for row in connection.execute(query)]
