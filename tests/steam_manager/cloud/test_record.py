"""Tests for the export record: what the last export sent to each cloud copy."""

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from steam_manager.browse.grid import open_reader
from steam_manager.cloud.model import Names
from steam_manager.cloud.record import (
    Record,
    Sent,
    drop_record,
    exported,
    finish_record,
    read_record,
    record_apps,
    recording,
    start_record,
)
from steam_manager.db.engine import is_busy
from steam_manager.db.user_tables import CloudExport, CloudExportApp, CloudExportName
from steam_manager.organize import statuses
from tests.steam_manager._locks import impatient, write_locked

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy import Engine

NOW: Final = datetime(2026, 12, 19, 18, 30, 5, tzinfo=UTC)
"""When the tests export."""
PORTAL: Final = Sent("playing", frozenset({"Co-op", 'A, "list"'}))
"""What an export sent of Portal 2, a name CSV would have to quote included."""
NAMES: Final = Names(("played", "playing"), ('A, "list"', "Co-op"))
"""The names an export sent, in the order a record gives them."""


def export(engine: Engine, copy: str = "Games", when: datetime = NOW) -> None:
    """
    Record an export of two apps, as one that ends does.

    :param engine: The profile database.
    :param copy: The cloud copy.
    :param when: When it ran.
    """
    with engine.begin() as connection:
        start_record(connection, copy, NAMES, when)
        record_apps(connection, copy, {620: PORTAL, 400: Sent(None, frozenset())})
        finish_record(connection, copy, NAMES, [620, 400])


def recorded(engine: Engine, copy: str = "Games") -> Record | None:
    """
    Read a copy's record.

    :param engine: The profile database.
    :param copy: The cloud copy.
    :return: Its record, or ``None`` before its first export.
    """
    with engine.connect() as connection:
        return read_record(connection, copy)


def test_a_record_reads_back_as_written(engine: Engine) -> None:
    """Each app's status and lists come back, with the names and the time, for its copy alone."""
    assert recorded(engine) is None

    export(engine)

    assert recorded(engine) == Record(
        "2026-12-19 18:30:05", {620: PORTAL, 400: Sent(None, frozenset())}, NAMES
    )
    assert recorded(engine, "games") is None


def test_a_started_record_keeps_what_the_last_one_held(engine: Engine) -> None:
    """Until the export ends, the copy can still hold an old name or an app to remove."""
    export(engine)

    with engine.begin() as connection:
        start_record(connection, "Games", Names(("done",), ()), NOW.replace(hour=19))
        record_apps(connection, "Games", {620: Sent("done", frozenset())})

    assert recorded(engine) == Record(
        "2026-12-19 19:30:05",
        {620: Sent("done", frozenset()), 400: Sent(None, frozenset())},
        Names(("done", "played", "playing"), NAMES.lists),
    )


def test_finishing_drops_what_the_copy_no_longer_holds(engine: Engine) -> None:
    """Finished, a record holds exactly the copy's apps and names, and another's stays whole."""
    export(engine)
    export(engine, "Other")

    with engine.begin() as connection:
        finish_record(connection, "Games", Names(("playing",), ()), [620])

    assert recorded(engine) == Record(
        "2026-12-19 18:30:05", {620: PORTAL}, Names(("playing",), ())
    )
    assert recorded(engine, "Other") == Record(
        "2026-12-19 18:30:05", {620: PORTAL, 400: Sent(None, frozenset())}, NAMES
    )


def test_exported_tells_when_each_copy_was_exported(engine: Engine) -> None:
    """One query tells it of every copy, without reading the thousands of apps each one holds."""
    export(engine)
    export(engine, "Other", NOW.replace(hour=20))
    asked: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *sent: asked.append(sent[2]))

    with engine.connect() as connection:
        when = exported(connection)

    assert when == {"Games": "2026-12-19 18:30:05", "Other": "2026-12-19 20:30:05"}
    assert len(asked) == 1


@pytest.mark.parametrize("copy", ["Games", "never exported"])
def test_dropping_takes_apps_and_names_along(engine: Engine, copy: str) -> None:
    """A copy removed leaves nothing of its record, whether it had one or not."""
    export(engine)

    with engine.begin() as connection:
        drop_record(connection, copy)
        left = {
            table.__tablename__: connection.scalar(select(func.count()).select_from(table))
            for table in (CloudExport, CloudExportApp, CloudExportName)
        }

    kept = copy != "Games"
    assert left == {
        "cloud_export": int(kept),
        "cloud_export_app": 2 * kept,
        "cloud_export_name": 4 * kept,
    }


def test_a_status_deleted_here_stays_in_the_record(engine: Engine) -> None:
    """The record says what the copy holds, so a status deleted or renamed here stays in it."""
    export(engine)

    statuses.rename(engine, "playing", "in progress")
    statuses.remove(engine, "played", to=None, today=NOW.date())

    assert recorded(engine) == Record(
        "2026-12-19 18:30:05", {620: PORTAL, 400: Sent(None, frozenset())}, NAMES
    )


def test_many_apps_are_recorded(engine: Engine) -> None:
    """A record takes as many apps as a copy holds, more than one statement names."""
    apps = {appid: Sent("backlog", frozenset()) for appid in range(1, 10_001)}

    with engine.begin() as connection:
        start_record(connection, "Games", NAMES, NOW)
        record_apps(connection, "Games", apps)
        finish_record(connection, "Games", NAMES, [1])

    record = recorded(engine)
    assert record is not None
    assert set(record.apps) == {1}


async def begin(engine: Engine, seconds: float = 5.0) -> None:
    """
    Record that an export begins, waiting for the database if need be.

    :param engine: The profile database.
    :param seconds: How long to wait for it.
    """
    async with recording(engine, seconds=seconds) as connection:
        start_record(connection, "Games", NAMES, NOW)


def test_recording_waits_for_another_writer(engine: Engine, tmp_path: Path) -> None:
    """What a platform took is recorded once the load that holds the database ends."""
    impatient(engine)

    with write_locked(tmp_path / "steam.sqlite", seconds=0.3):
        asyncio.run(begin(engine))

    assert recorded(engine) is not None


def test_recording_gives_up_in_the_end(engine: Engine, tmp_path: Path) -> None:
    """A writer that never ends is told as any other is, once the wait is over."""
    impatient(engine)

    with write_locked(tmp_path / "steam.sqlite"), pytest.raises(OperationalError) as caught:
        asyncio.run(begin(engine, seconds=0))

    assert is_busy(caught.value)


def test_recording_fails_at_once_for_any_other_reason(engine: Engine, tmp_path: Path) -> None:
    """Waiting mends only a database another program writes, so nothing else is tried again."""
    reader = open_reader(tmp_path / "steam.sqlite")
    asked: list[object] = []
    event.listen(reader, "before_cursor_execute", lambda *sent: asked.append(sent[2]))

    with pytest.raises(OperationalError, match="readonly database"):
        asyncio.run(begin(reader, seconds=1))

    reader.dispose()
    assert asked.count("BEGIN IMMEDIATE") == 1
    assert recorded(engine) is None


def test_a_stop_ends_the_wait(engine: Engine, tmp_path: Path) -> None:
    """An export that waits for a load can be stopped, and then records nothing more."""
    impatient(engine)

    async def stop() -> None:
        waiting = asyncio.create_task(begin(engine))
        await asyncio.sleep(0)  # until its first try fails
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting

    with write_locked(tmp_path / "steam.sqlite"):
        asyncio.run(stop())

    assert recorded(engine) is None
