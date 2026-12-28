"""Tracking statuses: the set the user customizes, and the status each app has."""

import itertools
from typing import TYPE_CHECKING, Final, NamedTuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert

from steam_manager.db.app_names import app_name
from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import TrackedApp, TrackingStatus
from steam_manager.organize.common import (
    BATCH,
    Changes,
    Naming,
    UserDataError,
    appid_in,
    bad_rows,
    name_problem,
    read_csv,
    writing,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from datetime import date
    from pathlib import Path

    from sqlalchemy import Connection, Engine

__all__ = [
    "Given",
    "StatusError",
    "Tracked",
    "add",
    "append",
    "changes",
    "clear",
    "give",
    "listed",
    "move",
    "read_import",
    "remove",
    "rename",
    "replace",
    "status_of",
    "tracked",
    "write",
]


class StatusError(UserDataError):
    """A tracking status can't be used or changed as asked; the message says why."""


_NAMING: Final = Naming(
    TrackingStatus,
    TrackingStatus.name,
    TrackingStatus.position,
    StatusError,
    "tracking status",
    "status",
    "statuses",
    "there are no statuses",
    "add one with steam-manager tracking add-status",
)


class Given(NamedTuple):
    """What giving apps a tracking status did."""

    changed: int
    """The apps whose status it changed."""
    had: int
    """The apps that had that status already."""
    created: bool
    """Whether it created the status first."""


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
        append(connection, name)
    return name


def append(connection: Connection, name: str) -> None:
    """
    Add a tracking status after the others.

    :param connection: The profile database, in a transaction.
    :param name: Its name, already cleaned and free.
    """
    last = connection.scalar(select(func.max(TrackingStatus.position))) or 0
    connection.execute(insert(TrackingStatus).values(name=name, position=last + 1))


def move(engine: Engine, name: str, *, up: bool) -> None:
    """
    Move a tracking status one place up or down, past the status beside it.

    :param engine: The profile database.
    :param name: The status.
    :param up: Up, towards the first, or down, towards the last.
    :raise StatusError: When the status doesn't exist, or is already first or last.
    """
    with writing(engine) as connection:
        _NAMING.known(connection, name)
        query = select(TrackingStatus.name, TrackingStatus.position)
        order = [
            (row[0], row[1]) for row in connection.execute(query.order_by(TrackingStatus.position))
        ]
        at = [each for each, _ in order].index(name)
        beside = at - 1 if up else at + 1
        if not 0 <= beside < len(order):
            message = f'"{name}" is already {"first" if up else "last"}'
            raise StatusError(message)
        other = order[beside][0]
        # Positions are unique: the status waits past the last while the other takes its place.
        for status, position in (
            (name, order[-1][1] + 1),
            (other, order[at][1]),
            (name, order[beside][1]),
        ):
            moving = update(TrackingStatus).where(TrackingStatus.name == status)
            connection.execute(moving.values(position=position))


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
            message = f'{apps} the status "{name}"'
            raise StatusError(message, advice="move them with --to <status>")
        connection.execute(delete(TrackingStatus).where(TrackingStatus.name == name))
    return moved


def _set(connection: Connection, wanted: Mapping[int, str], today: date) -> None:
    """
    Give apps their statuses, dated today, whether they had one or not.

    :param connection: The profile database, in a transaction.
    :param wanted: Each app's status.
    :param today: The day of the change.
    """
    if not wanted:
        return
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
            for appid, status in wanted.items()
        ],
    )


def write(connection: Connection, wanted: Mapping[int, str | None], today: date) -> None:
    """
    Give apps their statuses, or take them away, dated today where an app gets one.

    :param connection: The profile database, in a transaction.
    :param wanted: Each app's status, or ``None`` to take its status away.
    :param today: The day of the change.
    """
    gone = sorted(appid for appid, status in wanted.items() if status is None)
    for chunk in itertools.batched(gone, BATCH, strict=False):
        connection.execute(delete(TrackedApp).where(TrackedApp.appid.in_(chunk)))
    given = {appid: status for appid, status in wanted.items() if status is not None}
    _set(connection, given, today)


def give(  # the database, the status, its apps and day, then whether to create it
    engine: Engine, status: str, appids: Iterable[int], today: date, *, create: bool = False
) -> Given:
    """
    Give apps a tracking status, dated today where it changes.

    :param engine: The profile database.
    :param status: The status.
    :param appids: The apps, which no sync may have fetched yet.
    :param today: The day of the change.
    :param create: Create the status first, after the others, when it doesn't exist; its name
        loses the spaces around it.
    :return: How many apps it changed, how many had that status already, and whether it created
        the status.
    :raise StatusError: When the status doesn't exist and *create* is false.
    :raise UserDataError: When *create* is true and the name is empty or holds a control
        character.
    """
    wanted = set(appids)
    if create:
        status = _NAMING.clean(status)
    with writing(engine) as connection:
        created = create and status not in _NAMING.names(connection)
        if created:
            append(connection, status)
        else:
            _NAMING.known(connection, status)
        had: set[int] = set()
        for chunk in itertools.batched(sorted(wanted), BATCH, strict=False):
            query = select(TrackedApp.appid).where(
                TrackedApp.appid.in_(chunk), TrackedApp.tracking_status == status
            )
            had.update(connection.scalars(query))
        changing = sorted(wanted - had)
        _set(connection, dict.fromkeys(changing, status), today)
    return Given(len(changing), len(wanted) - len(changing), created=created)


def status_of(engine: Engine, appid: int) -> str | None:
    """
    Read an app's tracking status.

    :param engine: The profile database.
    :param appid: The app.
    :return: Its status, or ``None`` when it has none.
    """
    query = select(TrackedApp.tracking_status).where(TrackedApp.appid == appid)
    with engine.connect() as connection:
        return connection.scalar(query)


def clear(engine: Engine, appids: Iterable[int]) -> int:
    """
    Take apps' tracking status away.

    :param engine: The profile database.
    :param appids: The apps.
    :return: How many had one.
    """
    with writing(engine) as connection:
        return sum(
            connection.execute(delete(TrackedApp).where(TrackedApp.appid.in_(chunk))).rowcount
            for chunk in itertools.batched(sorted(set(appids)), BATCH, strict=False)
        )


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
            app_name(App.name, TrackedApp.appid),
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


def read_import(path: Path) -> dict[int, str]:
    """
    Read the tracking statuses a CSV file gives, by its ``appid`` and ``tracking_status`` columns.

    An export of ``tracked_app``, or of ``v_games`` by its *Tracked* preset, reads as it is: other
    columns are ignored, and a row without a status gives its app none.

    :param path: The file.
    :return: Each app's status, in the file's order.
    :raise ImportFileError: When the file can't be read or lacks a column, or rows are bad: an
        appid that isn't one, an app given two statuses, or a status holding a control
        character. Every bad row is named.
    """
    table = read_csv(path)
    table.require("appid", "tracking_status")
    wanted: dict[int, str] = {}
    lines: dict[int, int] = {}
    problems: list[str] = []
    for line, row in table.rows:
        status = row["tracking_status"].strip()
        if not status:
            continue
        if (problem := name_problem(status, _NAMING.kind)) is not None:
            problems.append(f"line {line}: {problem}")
            continue
        appid = appid_in(row, line, problems)
        if appid is None:
            continue
        if wanted.get(appid, status) != status:
            had = f'the status "{wanted[appid]}" on line {lines[appid]}'
            problems.append(f"line {line}: app {appid} has {had}")
            continue
        wanted[appid] = status
        lines.setdefault(appid, line)
    if problems:
        raise bad_rows(path, problems)
    return wanted


def _compare(
    current: Mapping[int, str], names: Collection[str], wanted: Mapping[int, str]
) -> Changes:
    """
    Count what giving every app its wanted status, and only those, changes.

    :param current: Each app's status now.
    :param names: The statuses there are.
    :param wanted: Each app's status wanted.
    :return: The apps added, changed and cleared, and the statuses created.
    """
    return Changes(
        added=sum(appid not in current for appid in wanted),
        changed=sum(
            appid in current and current[appid] != status for appid, status in wanted.items()
        ),
        removed=sum(appid not in wanted for appid in current),
        created=tuple(dict.fromkeys(status for status in wanted.values() if status not in names)),
    )


def _current(connection: Connection) -> dict[int, str]:
    """
    Read every app's status.

    :param connection: The profile database.
    :return: Each tracked app's status.
    """
    query = select(TrackedApp.appid, TrackedApp.tracking_status)
    return {row[0]: row[1] for row in connection.execute(query)}


def changes(engine: Engine, wanted: Mapping[int, str]) -> Changes:
    """
    Count what replacing every app's status with *wanted* would change, changing nothing.

    :param engine: The profile database.
    :param wanted: Each app's status wanted, as :func:`read_import` reads them.
    :return: The apps it would add, change and clear, and the statuses it would create.
    """
    with engine.connect() as connection:
        return _compare(_current(connection), _NAMING.names(connection), wanted)


def replace(engine: Engine, wanted: Mapping[int, str], today: date) -> Changes:
    """
    Replace every app's tracking status with *wanted*: apps it leaves out lose theirs.

    A status it names that doesn't exist is created, after the others. An app whose status
    stays keeps its date; one added or changed is dated today.

    :param engine: The profile database.
    :param wanted: Each app's status wanted, as :func:`read_import` reads them.
    :param today: The day of the change.
    :return: The apps it added, changed and cleared, and the statuses it created.
    """
    with writing(engine) as connection:
        current = _current(connection)
        found = _compare(current, _NAMING.names(connection), wanted)
        last = connection.scalar(select(func.max(TrackingStatus.position))) or 0
        if found.created:
            connection.execute(
                insert(TrackingStatus),
                [
                    {"name": name, "position": last + at}
                    for at, name in enumerate(found.created, 1)
                ],
            )
        gone = [appid for appid in current if appid not in wanted]
        for chunk in itertools.batched(gone, BATCH, strict=False):
            connection.execute(delete(TrackedApp).where(TrackedApp.appid.in_(chunk)))
        moving = {
            appid: status for appid, status in wanted.items() if current.get(appid) != status
        }
        _set(connection, moving, today)
    return found
