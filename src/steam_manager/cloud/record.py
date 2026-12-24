"""Keep the export record: what the last export sent to each cloud copy."""

import itertools
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert

from steam_manager.cloud.model import Names
from steam_manager.db.user_tables import CloudExport, CloudExportApp, CloudExportName
from steam_manager.organize.common import BATCH

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from datetime import datetime

    from sqlalchemy import Connection

__all__ = [
    "Record",
    "Sent",
    "drop_record",
    "exported",
    "finish_record",
    "read_record",
    "record_apps",
    "record_names",
    "start_record",
]

_STATUS: Final = "status"
_LIST: Final = "list"


class Sent(NamedTuple):
    """What an export sent of one app, as the copy holds it."""

    status: str | None
    """Its tracking status, or ``None`` for none."""
    lists: frozenset[str]
    """Its custom lists."""


@dataclass(frozen=True, slots=True)
class Record:
    """What the last export sent to a cloud copy."""

    exported_at: str
    """When it began, in UTC, as ``YYYY-MM-DD HH:MM:SS``."""
    apps: dict[int, Sent]
    """What it sent of each app."""
    names: Names
    """The statuses and lists it sent, by name."""


def read_record(connection: Connection, copy: str) -> Record | None:
    """
    Read what the last export sent to a cloud copy.

    :param connection: The profile database.
    :param copy: The cloud copy's name.
    :return: The record, or ``None`` when nothing was exported to it.
    """
    when = select(CloudExport.exported_at).where(CloudExport.cloud_copy == copy)
    exported_at = connection.scalar(when)
    if exported_at is None:
        return None
    apps = select(
        CloudExportApp.appid, CloudExportApp.tracking_status, CloudExportApp.custom_lists
    ).where(CloudExportApp.cloud_copy == copy)
    names = (
        select(CloudExportName.kind, CloudExportName.name)
        .where(CloudExportName.cloud_copy == copy)
        .order_by(CloudExportName.name)
    )
    found = connection.execute(names).all()
    return Record(
        exported_at,
        {
            appid: Sent(status, frozenset(json.loads(lists)))
            for appid, status, lists in connection.execute(apps)
        },
        Names(
            tuple(name for kind, name in found if kind == _STATUS),
            tuple(name for kind, name in found if kind == _LIST),
        ),
    )


def exported(connection: Connection) -> dict[str, str]:
    """
    Tell when the last export to each cloud copy began.

    :param connection: The profile database.
    :return: Each copy's time, in UTC, as ``YYYY-MM-DD HH:MM:SS``; none for a copy nothing was
        exported to.
    """
    rows = connection.execute(select(CloudExport.cloud_copy, CloudExport.exported_at))
    return dict(rows.all())


def record_names(connection: Connection, copy: str, names: Names) -> None:
    """
    Add names to those a copy's record holds, as an import does with those the copy offers.

    :param connection: The profile database, in a transaction.
    :param copy: The cloud copy's name.
    :param names: The names.
    """
    rows = [
        {"cloud_copy": copy, "kind": kind, "name": name}
        for kind, named in ((_STATUS, names.statuses), (_LIST, names.lists))
        for name in named
    ]
    if rows:
        connection.execute(insert(CloudExportName).on_conflict_do_nothing(), rows)


def start_record(connection: Connection, copy: str, names: Names, now: datetime) -> None:
    """
    Record that an export begins, before it changes anything.

    What the last one recorded stays: until this one ends, the copy can still hold it.

    :param connection: The profile database, in a transaction.
    :param copy: The cloud copy's name.
    :param names: The names this export sends, added to the record's.
    :param now: The time, in UTC.
    """
    row = {"cloud_copy": copy, "exported_at": f"{now:%Y-%m-%d %H:%M:%S}"}
    adding = insert(CloudExport).values(row)
    connection.execute(adding.on_conflict_do_update(set_={"exported_at": row["exported_at"]}))
    record_names(connection, copy, names)


def record_apps(connection: Connection, copy: str, apps: Mapping[int, Sent]) -> None:
    """
    Record what a cloud copy now holds of some apps.

    :param connection: The profile database, in a transaction.
    :param copy: The cloud copy's name, whose record was started.
    :param apps: What it holds of each app.
    """
    if not apps:
        return
    adding = insert(CloudExportApp)
    sent = {key: adding.excluded[key] for key in ("tracking_status", "custom_lists")}
    connection.execute(
        adding.on_conflict_do_update(set_=sent),
        [
            {
                "cloud_copy": copy,
                "appid": appid,
                "tracking_status": status,
                "custom_lists": json.dumps(sorted(lists), ensure_ascii=False),
            }
            for appid, (status, lists) in apps.items()
        ],
    )


def finish_record(
    connection: Connection, copy: str, names: Names, appids: Collection[int]
) -> None:
    """
    Reduce a record to what its cloud copy holds, now that an export wrote everything.

    :param connection: The profile database, in a transaction.
    :param copy: The cloud copy's name.
    :param names: The names the copy holds, and no other.
    :param appids: The apps it holds, and no other.
    """
    connection.execute(delete(CloudExportName).where(CloudExportName.cloud_copy == copy))
    record_names(connection, copy, names)
    held = select(CloudExportApp.appid).where(CloudExportApp.cloud_copy == copy)
    gone = sorted(set(connection.scalars(held)) - set(appids))
    for chunk in itertools.batched(gone, BATCH, strict=False):
        dropping = delete(CloudExportApp).where(CloudExportApp.cloud_copy == copy)
        connection.execute(dropping.where(CloudExportApp.appid.in_(chunk)))


def drop_record(connection: Connection, copy: str) -> None:
    """
    Forget what was exported to a cloud copy; its apps and names go with it.

    :param connection: The profile database, in a transaction.
    :param copy: The cloud copy's name.
    """
    connection.execute(delete(CloudExport).where(CloudExport.cloud_copy == copy))
