"""Tracking statuses: the set the user customizes, and the status each app has."""

from typing import TYPE_CHECKING, Final, NamedTuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert

from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import TrackedApp, TrackingStatus
from steam_manager.organize.common import Naming, writing

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date

    from sqlalchemy import Engine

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


class StatusError(ValueError):
    """A tracking status can't be used or changed as asked; the message says why."""


_NAMING: Final = Naming(
    TrackingStatus,
    TrackingStatus.name,
    TrackingStatus.position,
    StatusError,
    "tracking status",
    "status",
    "statuses",
    "there are no statuses: add one with steam-manager tracking add-status",
)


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


def listed(engine: Engine) -> list[tuple[str, int]]:
    """
    List the tracking statuses, with how many apps have each.

    :param engine: The profile database.
    :return: Each status and its count of apps, in order.
    """
    return _NAMING.counted(engine, TrackedApp.tracking_status)


def add(engine: Engine, name: str) -> str:
    """
    Add a tracking status, after the others.

    :param engine: The profile database.
    :param name: Its name, as typed.
    :return: The name, without the spaces around it.
    :raise StatusError: When a status has that name already.
    """
    name = _NAMING.clean(name)
    with writing(engine) as connection:
        _NAMING.free(connection, name)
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
    return _NAMING.rename(engine, name, new)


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
        _NAMING.known(connection, name)
        moved = 0
        if to is not None:
            if to == name:
                message = "--to names the status being removed"
                raise StatusError(message)
            _NAMING.known(connection, to)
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
        _NAMING.known(connection, status)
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
            query = query.where(TrackedApp.tracking_status == _NAMING.known(connection, status))
        return [Tracked(*row) for row in connection.execute(query)]
