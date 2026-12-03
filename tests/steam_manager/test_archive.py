"""Tests for the raw archive: the latest answer per source, kind, key and country."""

import asyncio
import itertools
import logging
import re
import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Final, cast
lazy from collections.abc import Generator, Mapping

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
lazy from sqlalchemy.engine.interfaces import DBAPIConnection, DBAPICursor
lazy from sqlalchemy.pool import ConnectionPoolEntry

from steam_manager import archive as archive_module
from steam_manager.answers import Answer, Kind
from steam_manager.archive import (
    ARCHIVE_VERSION,
    Archive,
    ArchiveLayoutError,
    ArchiveVersionError,
    CorruptAnswerError,
    Marker,
    Stamp,
)
from tests.steam_manager._locks import write_locked

AT: Final = datetime(2026, 11, 15, 12, 0, 0, 123456, UTC)
"""When the test answers arrived, to the microsecond."""


def answer(
    key: str = "620",
    *,
    country: str = "BR",
    kind: Kind = Kind.STORE_ITEM,
    body: str = '{"id":620}',
    at: datetime = AT,
) -> Answer:
    """
    Make a Steam answer for the tests.

    :param key: What it is about.
    :param country: The store country it was asked in.
    :param kind: What kind of answer it is.
    :param body: Its JSON text.
    :param at: When it arrived.
    :return: The answer.
    """
    return Answer("steam", kind, key, country, body, at)


# Fixtures are named apart from their functions, so tests can take them as arguments without
# shadowing a module-level name (pylint's redefined-outer-name).
@pytest.fixture(name="path")
def path_fixture(tmp_path: Path) -> Path:
    """
    Name an archive file in a temporary folder.

    :param tmp_path: pytest's temporary folder for the test.
    :return: Where the archive goes.
    """
    return tmp_path / "archive.sqlite"


@pytest.fixture(name="archive")
def archive_fixture(path: Path) -> Generator[Archive]:
    """
    Open a new archive, and close it after the test.

    :param path: Where the archive goes.
    :yield: The archive.
    """
    with Archive(path) as opened:
        yield opened


def test_an_answer_comes_back_as_it_was_put(archive: Archive) -> None:
    """Every part of an answer, its time to the microsecond included, is read back."""
    archive.put([answer()])

    assert archive.get("steam", Kind.STORE_ITEM, "620", "BR") == answer()


def test_a_missing_answer_is_none(archive: Archive) -> None:
    """An answer never put is ``None``, not an error."""
    assert archive.get("steam", Kind.STORE_ITEM, "620", "BR") is None


def test_the_body_is_stored_compressed(archive: Archive, path: Path) -> None:
    """Bodies are compressed with zstd; JSON shrinks a lot."""
    archive.put([answer(body='{"text":"' + "Portal 2 " * 6000 + '"}')])

    with closing(sqlite3.connect(path)) as connection:
        blob = connection.execute("SELECT body FROM answer").fetchone()[0]

    assert blob[:4] == bytes.fromhex("28b52ffd")  # zstd's magic number
    assert len(blob) < 5_000


def test_text_outside_ascii_comes_back_exactly(archive: Archive) -> None:
    """CJK text, an emoji, and half of one (which Steam's JSON can carry) survive the trip."""
    body = '{"name": "ポータル2 🎮 \ud83d"}'
    archive.put([answer(body=body)])

    found = archive.get("steam", Kind.STORE_ITEM, "620", "BR")

    assert found is not None
    assert found.body == body


def test_the_table_is_strict_without_rowid(archive: Archive, path: Path) -> None:
    """The table checks its column types, and is stored by its key."""
    del archive  # the fixture created the file
    with closing(sqlite3.connect(path)) as connection:
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'answer'").fetchone()[
            0
        ]

    assert "STRICT" in sql
    assert "WITHOUT ROWID" in sql


def test_the_archive_runs_in_wal_mode(archive: Archive, path: Path) -> None:
    """WAL lets the web interface read while a sync writes."""
    del archive
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_wal_is_on_and_the_journal_is_limited(path: Path) -> None:
    """The archive's own connection runs in WAL mode, its WAL cut back to 64 MiB after use."""
    connections: list[DBAPIConnection] = []

    def keep(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
        connections.append(connection)

    event.listen(Engine, "connect", keep)
    try:
        with Archive(path):
            cursor = connections[0].cursor()
            cursor.execute("PRAGMA journal_mode")
            mode = cursor.fetchone()
            cursor.execute("PRAGMA journal_size_limit")
            limit = cursor.fetchone()
            cursor.close()
    finally:
        event.remove(Engine, "connect", keep)

    assert (mode, limit) == (("wal",), (64 * 1024 * 1024,))


def test_a_journal_other_than_wal_is_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    """A file that can't run in WAL mode, as one in memory or on some network shares, warns."""
    with caplog.at_level(logging.WARNING, logger="steam_manager"):
        Archive(Path(":memory:")).close()

    assert "the archive's journal mode is memory, not WAL" in caplog.text


def test_a_new_archive_has_this_version(archive: Archive, path: Path) -> None:
    """A new file records the archive version that wrote it."""
    del archive
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == ARCHIVE_VERSION


def test_a_newer_archive_is_refused(path: Path) -> None:
    """A file written by a newer release is never read by this one."""
    Archive(path).close()
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"PRAGMA user_version = {ARCHIVE_VERSION + 1}")

    with pytest.raises(ArchiveVersionError) as caught:
        Archive(path)

    assert (caught.value.found, caught.value.supported) == (ARCHIVE_VERSION + 1, ARCHIVE_VERSION)


def test_a_sqlite_file_with_other_tables_isnt_an_archive(path: Path) -> None:
    """A SQLite file holding tables an archive doesn't is refused, never stamped as one."""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE note (text TEXT)")

    with pytest.raises(ArchiveLayoutError, match=r"holds note\. Move it elsewhere") as caught:
        Archive(path)

    assert isinstance(caught.value, ValueError)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0


@pytest.mark.parametrize(
    "change",
    ["CREATE TABLE note (text TEXT)", f"PRAGMA user_version = {ARCHIVE_VERSION + 1}"],
    ids=["another program's", "a newer release's"],
)
def test_a_refused_file_is_left_as_it_was(path: Path, change: str) -> None:
    """A file this release won't use keeps its journal mode, with no file added beside it."""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(change)
    before = path.read_bytes()

    with pytest.raises((ArchiveLayoutError, ArchiveVersionError)):
        Archive(path)

    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]


def test_a_current_archive_opens_while_another_process_writes(path: Path) -> None:
    """Opening an archive that needs no change never waits for a sync's write."""
    with Archive(path) as archive:
        marker = archive.marker()

    with write_locked(path), Archive(path) as archive:
        assert archive.marker() == marker


def test_a_new_archive_waits_for_another_process(path: Path) -> None:
    """Opening a file another process is creating waits for it instead of failing at once."""
    with write_locked(path, seconds=0.3), Archive(path) as archive:
        assert archive.marker().writes == 0


def test_an_analyzed_version_1_archive_upgrades(path: Path) -> None:
    """SQLite's own tables, such as the statistics ANALYZE leaves, don't make a file foreign."""
    with Archive(path) as archive:
        archive.put([answer()])
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DROP TABLE archive_marker")
        connection.execute("PRAGMA user_version = 1")
        connection.execute("ANALYZE")

    with Archive(path) as archive:
        assert archive.marker().writes == 0


def test_two_threads_create_one_archive(path: Path) -> None:
    """Two processes creating one archive at once take turns: neither finds the other's table."""
    starting = threading.Barrier(2, timeout=10)
    creating = threading.Barrier(2, timeout=0.5)

    def meet(*arguments: object) -> None:
        # Both have read the new file's version when they go for the lock. Without it, both have
        # checked for the tables when they meet again: both create them. With it, the second
        # waits for the first to commit, and the first meets no one.
        statement = str(arguments[2]).lstrip()
        if statement.startswith("BEGIN IMMEDIATE"):
            starting.wait()
        elif statement.startswith("CREATE TABLE"):
            with suppress(threading.BrokenBarrierError):
                creating.wait()

    def open_one(_: int) -> Marker:
        with Archive(path) as opened:
            return opened.marker()

    event.listen(Engine, "before_cursor_execute", meet)
    try:
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(open_one, range(2))
    finally:
        event.remove(Engine, "before_cursor_execute", meet)

    assert first == second


def test_a_new_archive_has_a_marker_with_no_writes(archive: Archive) -> None:
    """A new file gets a random id of its own, and has counted no writes."""
    marker = archive.marker()

    assert marker.writes == 0
    assert re.fullmatch(r"[0-9a-f]{32}", marker.archive_id)


def test_each_put_changes_the_marker(archive: Archive) -> None:
    """Each batch that writes changes the marker, whatever its size; an empty one doesn't."""
    archive.put([answer("620"), answer("570")])
    first = archive.marker()
    archive.put([answer("10")])
    second = archive.marker()
    archive.put([])

    assert len({0, first.writes, second.writes}) == 3
    assert archive.marker() == second


def test_a_put_that_writes_nothing_keeps_the_marker(archive: Archive) -> None:
    """A batch whose answers are all no newer than those kept wrote nothing: no load is due."""
    archive.put([answer()])
    before = archive.marker()

    assert archive.put([answer()]) == 0
    assert archive.marker() == before


def test_copies_that_each_write_have_different_markers(archive: Archive, path: Path) -> None:
    """Two copies of a file share its id; once each has written, their markers differ anyway."""
    archive.put([answer("620")])
    archive.close()
    copy = path.with_name("copy.sqlite")
    shutil.copyfile(path, copy)
    with Archive(copy) as other:
        archive.put([answer("570")])
        other.put([answer("10")])

        assert other.marker().archive_id == archive.marker().archive_id
        assert other.marker() != archive.marker()


def test_two_archives_have_different_ids(tmp_path: Path) -> None:
    """A database loaded from one archive can tell another apart, even at the same count."""
    with Archive(tmp_path / "a.sqlite") as one, Archive(tmp_path / "b.sqlite") as other:
        assert one.marker().archive_id != other.marker().archive_id


def test_the_marker_survives_reopening(archive: Archive, path: Path) -> None:
    """The id and the count are the file's, not the open archive's."""
    archive.put([answer()])

    with Archive(path) as reopened:
        assert reopened.marker() == archive.marker()


def test_a_version_1_archive_upgrades_in_place(path: Path) -> None:
    """A file from before the marker keeps its answers and gains a marker."""
    with Archive(path) as archive:
        archive.put([answer()])
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DROP TABLE archive_marker")
        connection.execute("PRAGMA user_version = 1")

    with Archive(path) as archive:
        assert archive.get("steam", Kind.STORE_ITEM, "620", "BR") == answer()
        assert archive.marker().writes == 0
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_an_upgrade_another_process_finished_keeps_its_marker(path: Path) -> None:
    """Opening a file another process upgraded meanwhile adds no second marker."""
    with Archive(path) as archive:
        first = archive.marker()
    with closing(sqlite3.connect(path)) as connection:
        # What a second process saw: version 1, read before the first one's upgrade committed.
        connection.execute("PRAGMA user_version = 1")

    with Archive(path) as archive:
        assert archive.marker() == first
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT count(*) FROM archive_marker").fetchone()[0] == 1


def test_putting_nothing_writes_nothing(archive: Archive) -> None:
    """An empty batch, such as a page with no new apps, is fine."""
    archive.put([])

    assert archive.get("steam", Kind.STORE_ITEM, "620", "BR") is None


def test_a_naive_time_is_refused(archive: Archive) -> None:
    """A time without a zone would be read back wrong, so it is refused."""
    with pytest.raises(ValueError, match="time zone"):
        archive.put([answer(at=datetime(2026, 11, 15))])  # noqa: DTZ001  # the naive time is the point


@pytest.mark.parametrize(
    "at",
    [
        datetime.min.replace(tzinfo=timezone(timedelta(hours=1))),
        datetime.max.replace(tzinfo=timezone(timedelta(hours=-1))),
    ],
    ids=["min ahead of UTC", "max behind UTC"],
)
def test_a_time_utc_cant_hold_is_refused(archive: Archive, at: datetime) -> None:
    """A time that would fall outside datetime's range in UTC is refused, not stored unreadable."""
    with pytest.raises(ValueError, match="UTC"):
        archive.put([answer(at=at)])

    assert archive.get("steam", Kind.STORE_ITEM, "620", "BR") is None


def test_a_non_utc_time_reads_back_in_utc(archive: Archive) -> None:
    """A time in another zone is kept as its instant and read back in UTC."""
    archive.put([answer(at=AT.astimezone(timezone(timedelta(hours=-3))))])

    found = archive.get("steam", Kind.STORE_ITEM, "620", "BR")

    assert found is not None
    assert found.fetched_at == AT
    assert found.fetched_at.tzinfo is UTC


LATER: Final = AT + timedelta(hours=1)
"""An hour after :data:`AT`."""


def test_a_newer_answer_replaces_the_older(archive: Archive) -> None:
    """Only the latest answer of a key is kept."""
    archive.put([answer(body='{"v":1}')])
    archive.put([answer(body='{"v":2}', at=LATER)])

    found = archive.get("steam", Kind.STORE_ITEM, "620", "BR")

    assert found is not None
    assert (found.body, found.fetched_at) == ('{"v":2}', LATER)


def test_an_older_answer_never_replaces_a_newer(archive: Archive) -> None:
    """Latest means fetched last: a Kaggle import dated by its file never undoes a fresh fetch."""
    archive.put([answer(body='{"v":2}', at=LATER)])
    archive.put([answer(body='{"v":1}')])

    found = archive.get("steam", Kind.STORE_ITEM, "620", "BR")

    assert found is not None
    assert found.body == '{"v":2}'


def test_put_counts_what_it_wrote(archive: Archive) -> None:
    """A put says how many answers it inserted or replaced: none for one no newer than kept."""
    assert archive.put([answer()]) == 1
    assert archive.put([answer(at=LATER)]) == 1
    assert archive.put([answer()]) == 0
    assert archive.put([answer(at=LATER)]) == 0
    assert archive.put([answer("400"), answer("400", at=LATER)]) == 2
    assert archive.put([answer("10"), answer("10")]) == 1  # a tie keeps the first
    assert archive.put([]) == 0


def test_the_country_and_the_kind_keep_answers_apart(archive: Archive) -> None:
    """One app's BR entry, US entry and light entry are three answers."""
    archive.put(
        [
            answer(body='{"c":"BR"}'),
            answer(country="US", body='{"c":"US"}'),
            answer(kind=Kind.STORE_ITEM_LIGHT, body='{"light":true}'),
        ]
    )

    br = archive.get("steam", Kind.STORE_ITEM, "620", "BR")
    us = archive.get("steam", Kind.STORE_ITEM, "620", "US")
    light = archive.get("steam", Kind.STORE_ITEM_LIGHT, "620", "BR")

    assert br is not None
    assert us is not None
    assert light is not None
    assert (br.body, us.body, light.body) == ('{"c":"BR"}', '{"c":"US"}', '{"light":true}')


def test_a_bad_answer_writes_nothing_of_its_batch(archive: Archive) -> None:
    """A batch is written whole or not at all, so an interrupted sync leaves no half batch."""
    naive = datetime(2026, 11, 15)  # noqa: DTZ001  # the naive time is the point
    batch = [answer("10"), answer("20", at=naive), answer("30")]

    with pytest.raises(ValueError, match="time zone"):
        archive.put(batch)

    assert archive.get("steam", Kind.STORE_ITEM, "10", "BR") is None


def test_a_row_sqlite_refuses_writes_nothing_of_its_batch(archive: Archive) -> None:
    """A row SQLite itself refuses, past the checks before it, still leaves the batch unwritten."""
    batch = [answer("10"), answer(cast("str", None)), answer("30")]

    with pytest.raises(IntegrityError):
        archive.put(batch)

    assert not list(archive.stamps())


def test_another_archive_on_the_file_sees_each_batch(archive: Archive, path: Path) -> None:
    """The web interface's archive sees what the sync's archive committed, at once."""
    with Archive(path) as reader:
        archive.put([answer()])

        assert reader.get("steam", Kind.STORE_ITEM, "620", "BR") == answer()


def test_a_sync_writes_while_a_reader_is_mid_stream(archive: Archive, path: Path) -> None:
    """In WAL mode a writer never waits for a reader, so the web interface can't stall a sync."""
    archive.put([answer(str(n)) for n in range(1200)])

    with Archive(path) as reader:
        stream = reader.answers()
        next(stream)  # the reader now holds its read transaction open
        started = time.monotonic()
        archive.put([answer("new")])
        elapsed = time.monotonic() - started
        stream.close()

    assert elapsed < 1.0


def test_the_archive_works_from_worker_threads(archive: Archive) -> None:
    """The sync calls the archive through asyncio.to_thread, from any worker thread."""

    async def through_threads() -> Answer | None:
        await asyncio.to_thread(archive.put, [answer()])
        return await asyncio.to_thread(archive.get, "steam", Kind.STORE_ITEM, "620", "BR")

    assert asyncio.run(through_threads()) == answer()


def test_answers_come_in_key_order(archive: Archive) -> None:
    """The loader reads answers in a stable order: by kind, key and country, keys as text."""
    archive.put([answer("70"), answer("620"), answer("400")])

    assert [found.key for found in archive.answers()] == ["400", "620", "70"]


def test_answers_filter_by_kind_and_source(archive: Archive) -> None:
    """The loader can ask for one kind of one source."""
    hltb = Answer("hltb", Kind.STORE_ITEM, "620", "", "{}", AT)
    archive.put([answer(), answer(kind=Kind.STORE_ITEM_LIGHT), hltb])

    found = list(archive.answers(source="steam", kind=Kind.STORE_ITEM_LIGHT))

    assert [(each.source, each.kind) for each in found] == [("steam", Kind.STORE_ITEM_LIGHT)]
    assert [each.source for each in archive.answers(source="hltb")] == ["hltb"]
    assert len(list(archive.answers())) == 3


def test_answers_are_streamed(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rebuild reads the archive STREAM_ROWS rows at a time; it never holds a whole catalog."""
    monkeypatch.setattr(archive_module, "STREAM_ROWS", 2)
    cursors: list[DBAPICursor] = []

    def keep(*arguments: object) -> None:
        cursors.append(cast("DBAPICursor", arguments[1]))

    with Archive(path) as archive:
        archive.put([answer(str(n)) for n in range(10)])
        event.listen(Engine, "after_cursor_execute", keep)
        try:
            stream = archive.answers()
            first = list(itertools.islice(stream, 1))
            unread = len(cursors[-1].fetchall())
            stream.close()
        finally:
            event.remove(Engine, "after_cursor_execute", keep)

    assert [each.key for each in first] == ["0"]
    assert 10 - unread <= 2  # at most STREAM_ROWS rows read


def test_fetched_at_maps_each_key_to_its_time(archive: Archive) -> None:
    """The sync learns what is stale from the time of each key's answer."""
    archive.put(
        [
            answer("620"),
            answer("400", at=LATER),
            answer("570", country="US"),
            answer("70", kind=Kind.STORE_ITEM_LIGHT),
        ]
    )

    assert archive.fetched_at("steam", Kind.STORE_ITEM, country="BR") == {"620": AT, "400": LATER}


def test_stamps_list_answers_without_their_bodies(archive: Archive) -> None:
    """The loader learns what the archive holds, and how old it is, without reading a body."""
    later = AT + timedelta(seconds=1)
    archive.put([answer("620"), answer("570", country="US", at=later)])

    assert sorted(archive.stamps()) == [
        Stamp("steam", "store_item", "570", "US", later),
        Stamp("steam", "store_item", "620", "BR", AT),
    ]


def test_a_corrupt_body_names_its_answer(archive: Archive, path: Path) -> None:
    """A damaged row is reported with its key, so the loader can say which answer it skipped."""
    archive.put([answer()])
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("UPDATE answer SET body = x'6f6f7073'")
        connection.commit()

    with pytest.raises(CorruptAnswerError, match="store_item 620 BR") as caught:
        archive.get("steam", Kind.STORE_ITEM, "620", "BR")

    assert (caught.value.source, caught.value.key, caught.value.country) == ("steam", "620", "BR")


def damage(path: Path, key: str, change: Mapping[str, str | bytes]) -> None:
    """
    Overwrite columns of one archived row, as disk damage or a newer release might.

    :param path: The archive file.
    :param key: The row's key.
    :param change: The columns to overwrite, with their new values.
    """
    assignments = ", ".join(f"{column} = ?" for column in change)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            f"UPDATE answer SET {assignments} WHERE key = ?",  # noqa: S608  # column names from the test itself
            [*change.values(), key],
        )
        connection.commit()


def test_a_countryless_message_has_one_space() -> None:
    """An answer without a key or a country, such as a listing, is named without doubled spaces."""
    message = str(CorruptAnswerError("steam", "listing", "", ""))

    assert message.startswith("the archived answer steam listing can't be read")


def test_a_damaged_row_is_skipped_by_the_stream(archive: Archive, path: Path) -> None:
    """The loader reports a damaged answer and carries on: the stream yields the error instead."""
    archive.put([answer("1"), answer("2"), answer("3")])
    damage(path, "2", {"body": b"oops"})

    found = list(archive.answers())

    assert [type(each) for each in found] == [Answer, CorruptAnswerError, Answer]
    assert isinstance(found[1], CorruptAnswerError)
    assert found[1].key == "2"


def test_an_unknown_kind_is_reported_like_damage(archive: Archive, path: Path) -> None:
    """A kind this release doesn't know, written by a newer one, is skipped rather than fatal."""
    archive.put([answer("1"), answer("2")])
    damage(path, "1", {"kind": "from_a_newer_release"})

    found = list(archive.answers())

    assert [type(each) for each in found] == [CorruptAnswerError, Answer]
    assert "from_a_newer_release" in str(found[0])


def test_a_changed_byte_inside_a_body_is_detected(archive: Archive, path: Path) -> None:
    """Zstd's checksum catches damage inside a body, not only in its header."""
    archive.put([answer(body='{"text":"' + "Portal 2 is a puzzle game. " * 200 + '"}')])
    with closing(sqlite3.connect(path)) as connection:
        blob = bytearray(connection.execute("SELECT body FROM answer").fetchone()[0])
    blob[len(blob) // 2] ^= 0x01
    damage(path, "620", {"body": bytes(blob)})

    with pytest.raises(CorruptAnswerError):
        archive.get("steam", Kind.STORE_ITEM, "620", "BR")


# st.text() never draws a lone surrogate, which Steam's JSON can carry: these are added.
SURROGATES: Final = st.characters(categories=["Cs"])
"""Lone surrogates, half an emoji each."""


@settings(deadline=None)
@given(
    body=st.lists(st.one_of(st.characters(), SURROGATES)).map("".join),
    at=st.datetimes(timezones=st.just(UTC)),
)
def test_any_text_and_time_come_back_exactly(
    tmp_path_factory: pytest.TempPathFactory, body: str, at: datetime
) -> None:
    """Whatever text and time an answer holds, the archive gives back the same."""
    with Archive(tmp_path_factory.mktemp("archive") / "archive.sqlite") as fresh:
        fresh.put([answer(body=body, at=at)])

        assert fresh.get("steam", Kind.STORE_ITEM, "620", "BR") == answer(body=body, at=at)


def test_a_damaged_answer_still_has_a_stamp(archive: Archive, path: Path) -> None:
    """Stamps never decompress a body, so a damaged one is still listed, to be reported later."""
    archive.put([answer("620")])
    damage(path, "620", {"body": b"oops"})

    assert [stamp.key for stamp in archive.stamps()] == ["620"]
