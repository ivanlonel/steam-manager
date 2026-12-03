"""The raw archive: the latest answer per source, kind, key and country, in one SQLite file."""

import compression.zstd
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, NamedTuple, Self

from sqlalchemy import (
    URL,
    Integer,
    LargeBinary,
    Text,
    create_engine,
    event,
    exists,
    literal,
    select,
    text,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from steam_manager.answers import Answer, Kind
from steam_manager.db.engine import use_wal

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Iterable, Mapping
    from pathlib import Path
    from types import TracebackType

    from sqlalchemy import Connection
    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.pool import ConnectionPoolEntry

# The docs list only these; the names imported from SQLAlchemy stay out of them.
__all__ = [
    "ARCHIVE_VERSION",
    "STREAM_ROWS",
    "Archive",
    "ArchiveLayoutError",
    "ArchiveVersionError",
    "CorruptAnswerError",
    "Marker",
    "Stamp",
]

ARCHIVE_VERSION: Final = 2
"""The layout of the archive file this release reads and writes: 2 added the marker."""
STREAM_ROWS: Final = 500
"""Rows read from SQLite at a time while :meth:`Archive.answers` streams."""

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND: Final = timedelta(microseconds=1)
_WITH_CHECKSUM: Final[Mapping[int, int]] = {compression.zstd.CompressionParameter.checksum_flag: 1}
_JOURNAL_SIZE_LIMIT: Final = 64 * 1024 * 1024
_VERSION: Final = text("PRAGMA user_version")


class ArchiveVersionError(RuntimeError):
    """The archive file was written by a newer release, with a layout this one can't read."""

    def __init__(self, found: int, supported: int) -> None:
        """
        Name the two versions.

        :param found: The version the file records.
        :param supported: The newest version this release reads.
        """
        super().__init__(
            f"the archive has version {found}; this release reads up to {supported}. "
            "Upgrade steam-manager, or delete the archive: the next sync fetches it again."
        )
        self.found: int = found
        """The version the file records."""
        self.supported: int = supported
        """The newest version this release reads."""


class ArchiveLayoutError(ValueError):
    """The file is a SQLite database, but holds tables an archive doesn't: it isn't one."""

    def __init__(self, path: Path, tables: Collection[str]) -> None:
        """
        Name the file and the tables that tell it isn't an archive.

        :param path: The file.
        :param tables: Its tables an archive doesn't have.
        """
        super().__init__(
            f"{path} isn't an archive: it holds {', '.join(sorted(tables))}. "
            "Move it elsewhere: the next sync starts a new archive."
        )
        self.path: Path = path
        """The file."""
        self.tables: frozenset[str] = frozenset(tables)
        """Its tables an archive doesn't have."""


class Stamp(NamedTuple):
    """An archived answer's identity and time, without its body: what the loader compares."""

    source: str
    """Where the answer came from, such as ``steam``."""
    kind: str
    """What it is about, as stored: a :class:`~steam_manager.answers.Kind` this release knows,
    or one from a release that knows more."""
    key: str
    """What it is about within its kind."""
    country: str
    """The store country it was asked in, or ``""``."""
    fetched_at: datetime
    """When it arrived, in UTC."""


class Marker(NamedTuple):
    """What tells one state of an archive file from another, read without touching an answer."""

    archive_id: str
    """The file's random id, drawn when it was created: another archive never shares it."""
    writes: int
    """
    A number drawn at each write, 0 before the first: two files share it only until either
    writes, as a copy and its original do.
    """


class _Base(DeclarativeBase):
    """The declarative base of the archive's tables: its answers and its marker."""


class _ArchivedAnswer(_Base):
    """One answer as the archive stores it: compressed, and timed in microseconds."""

    __tablename__ = "answer"
    __table_args__ = {"sqlite_strict": True, "sqlite_with_rowid": False}  # noqa: RUF012  # SQLAlchemy reads this mapping once, at class creation

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    """Where the answer came from, such as ``steam``."""
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    """What the answer is about, a :class:`~steam_manager.answers.Kind`."""
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    """What it is about within its kind."""
    country: Mapped[str] = mapped_column(Text, primary_key=True)
    """The store country it was asked in, or ``""``."""
    fetched_at: Mapped[int] = mapped_column(Integer)
    """When it arrived, in microseconds since the Unix epoch."""
    body: Mapped[bytes] = mapped_column(LargeBinary)
    """Its JSON text, encoded as UTF-8 and compressed with zstd."""


class _ArchiveMarker(_Base):
    """The archive's one marker row: what a loaded database compares to skip a load."""

    __tablename__ = "archive_marker"
    __table_args__ = {"sqlite_strict": True, "sqlite_with_rowid": False}  # noqa: RUF012  # SQLAlchemy reads this mapping once, at class creation

    archive_id: Mapped[str] = mapped_column(Text, primary_key=True)
    """The file's random id."""
    writes: Mapped[int] = mapped_column(Integer)
    """A number drawn at each write, 0 before the first."""


def _micros(moment: datetime) -> int:
    """
    Turn an aware time into microseconds since the Unix epoch.

    :param moment: The time, with a zone.
    :return: The microseconds.
    :raise ValueError: When *moment* has no zone, or falls outside datetime's range in UTC: it
        would be read back wrong, or not at all.
    """
    if moment.utcoffset() is None:
        msg = f"an answer's time must have a time zone: {moment.isoformat()}"
        raise ValueError(msg)
    try:
        moment.astimezone(UTC)
    except OverflowError:
        msg = f"an answer's time must fall within datetime's range in UTC: {moment.isoformat()}"
        raise ValueError(msg) from None
    return (moment - _EPOCH) // _MICROSECOND


def _moment(micros: int) -> datetime:
    """
    Turn microseconds since the Unix epoch into a time in UTC.

    :param micros: The microseconds.
    :return: The time.
    """
    return _EPOCH + micros * _MICROSECOND


def _compress(body: str) -> bytes:
    """
    Compress an answer's JSON text.

    :param body: The text. Lone surrogates, from half an emoji escaped in Steam's JSON, are kept.
    :return: The compressed bytes, with a checksum: without one, most damage inside a body
        decompresses silently into different text.
    """
    return compression.zstd.compress(body.encode("utf-8", "surrogatepass"), options=_WITH_CHECKSUM)


class CorruptAnswerError(ValueError):
    """An archived answer can't be read back: its bytes are damaged, or its kind is unknown."""

    def __init__(self, source: str, kind: str, key: str, country: str) -> None:
        """
        Name the answer that can't be read.

        :param source: Where it came from.
        :param kind: What it is about, as stored.
        :param key: What it is about within its kind.
        :param country: The store country it was asked in, or ``""``.
        """
        name = " ".join(part for part in (source, kind, key, country) if part)
        super().__init__(
            f"the archived answer {name} can't be read: its bytes are damaged, or its kind is "
            "unknown to this release"
        )
        self.source: str = source
        """Where it came from."""
        self.kind: str = kind
        """What it is about."""
        self.key: str = key
        """What it is about within its kind."""
        self.country: str = country
        """The store country it was asked in, or ``""``."""


def _answer(
    source: str, kind: str, key: str, country: str, *, fetched_at: int, body: bytes
) -> Answer:
    """
    Rebuild an answer from an archive row.

    :param source: The row's source.
    :param kind: Its kind.
    :param key: Its key.
    :param country: Its country.
    :param fetched_at: Its time, in microseconds since the Unix epoch.
    :param body: Its compressed body.
    :return: The answer, exactly as it was put.
    :raise CorruptAnswerError: When the body doesn't decompress, or the kind is unknown.
    """
    try:
        text_ = compression.zstd.decompress(body).decode("utf-8", "surrogatepass")
        known = Kind(kind)
    except compression.zstd.ZstdError, UnicodeDecodeError, ValueError:
        raise CorruptAnswerError(source, kind, key, country) from None
    return Answer(source, known, key, country, text_, _moment(fetched_at))


def _limit_journal(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """
    Have a new connection cut the WAL back to size after a checkpoint, once it can.

    A long read lets the WAL grow past a checkpoint. SQLite keeps the limit per connection.

    :param connection: The SQLite connection.
    :param _record: Its pool entry, unused.
    """
    cursor = connection.cursor()
    cursor.execute(f"PRAGMA journal_size_limit = {_JOURNAL_SIZE_LIMIT}")
    cursor.close()


def _upgrade(connection: Connection, path: Path) -> int:
    """
    Bring a new file, or one an older release wrote, to this release's layout.

    :param connection: The file's connection.
    :param path: The file, for the error.
    :return: The file's version afterwards: another's, when a process of another release finished
        its own upgrade first.
    :raise ArchiveLayoutError: When the file holds tables an archive doesn't; nothing is written.
    """
    # pysqlite begins no transaction before a read or DDL: this one takes the write lock first,
    # so a second process opening the file waits, then finds it current.
    connection.exec_driver_sql("BEGIN IMMEDIATE")
    version = int(connection.execute(_VERSION).scalar_one())
    if version >= ARCHIVE_VERSION:
        return version
    # A new file holds no table, and one of version 1 its answers only. SQLite's own tables, such
    # as the statistics ANALYZE leaves, can be in any file.
    tables = connection.execute(
        text(
            "SELECT name FROM sqlite_master"
            " WHERE type = 'table' AND substr(name, 1, 7) != 'sqlite_'"
        )
    ).scalars()
    unknown = set(tables) - _Base.metadata.tables.keys()
    if unknown:
        raise ArchiveLayoutError(path, unknown)
    # A file of version 1 has its answers and gains the marker: create_all adds only the tables
    # missing. A marker already there, as in a file stamped back by hand, is kept.
    _Base.metadata.create_all(connection)
    first = select(literal(uuid.uuid4().hex), literal(0)).where(
        ~exists(select(_ArchiveMarker.archive_id))
    )
    connection.execute(insert(_ArchiveMarker).from_select(["archive_id", "writes"], first))
    connection.execute(text(f"PRAGMA user_version = {ARCHIVE_VERSION}"))
    return ARCHIVE_VERSION


def _prepare(connection: Connection, path: Path) -> None:
    """
    Check a file is an archive this release can use, creating or upgrading it when needed.

    :param connection: The file's connection.
    :param path: The file, for the errors.
    :raise ArchiveVersionError: When a newer release wrote the file.
    :raise ArchiveLayoutError: When the file holds tables an archive doesn't.
    """
    # Read without a lock: a current file opens while a sync writes to it.
    version = int(connection.execute(_VERSION).scalar_one())
    if version < ARCHIVE_VERSION:
        version = _upgrade(connection, path)
        connection.commit()
    if version > ARCHIVE_VERSION:
        raise ArchiveVersionError(version, ARCHIVE_VERSION)
    use_wal(connection, "the archive")  # only now: a file refused above is left as it was


class Archive:
    """A profile's raw archive: the only thing a source writes, and what the loader reads."""

    def __init__(self, path: Path) -> None:
        """
        Open the archive at *path*, creating it when missing.

        :param path: The archive file. Its folder must exist.
        :raise ArchiveVersionError: When the file was written by a newer release.
        :raise ArchiveLayoutError: When the file is a SQLite database other than an archive.
        """
        self._engine = create_engine(URL.create("sqlite", database=str(path)))
        event.listen(self._engine, "connect", _limit_journal)
        try:
            with self._engine.connect() as connection:
                _prepare(connection, path)
        except BaseException:
            self._engine.dispose()
            raise

    def __enter__(self) -> Self:
        """
        Use the archive in a ``with`` block.

        :return: The archive.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """
        Close the archive when the ``with`` block ends.

        :param exc_type: The exception's type, when one ended the block.
        :param exc: The exception.
        :param traceback: Its traceback.
        """
        self.close()

    def close(self) -> None:
        """Close the archive's connections."""
        self._engine.dispose()

    def put(self, answers: Iterable[Answer]) -> int:
        """
        Store answers, keeping for each key the one fetched last, in one transaction.

        A batch that writes an answer draws the marker a new number, in the same transaction.

        :param answers: The answers; all of them are written, or none.
        :return: The answers inserted or replaced: one no newer than the answer kept counts 0.
        :raise ValueError: When an answer's time has no zone, or can't be held in UTC.
        """
        rows = [
            {
                "source": answer.source,
                "kind": str(answer.kind),
                "key": answer.key,
                "country": answer.country,
                "fetched_at": _micros(answer.fetched_at),
                "body": _compress(answer.body),
            }
            for answer in answers
        ]
        if not rows:
            return 0
        # Latest means fetched last, not written last: an older answer, such as a Kaggle
        # import dated by its file, never replaces a newer one. A tie keeps the first.
        upsert = insert(_ArchivedAnswer)
        upsert = upsert.on_conflict_do_update(
            index_elements=["source", "kind", "key", "country"],
            set_={"fetched_at": upsert.excluded.fetched_at, "body": upsert.excluded.body},
            where=upsert.excluded.fetched_at > _ArchivedAnswer.fetched_at,
        )
        with self._engine.begin() as connection:
            # pysqlite sums an executemany's changes; an upsert its WHERE refused changes none.
            written = connection.execute(upsert, rows).rowcount
            # Drawn, not counted: a copy that wrote as often as its original is still told apart.
            # ponytail: a draw repeating the last one (1 in 2**62) would hide one write.
            if written:
                connection.execute(update(_ArchiveMarker).values(writes=secrets.randbits(62)))
        return written

    def marker(self) -> Marker:
        """
        Read the archive's marker: a database that loaded this marker has every answer here.

        :return: The file's id and the number its last write drew.
        """
        with self._engine.connect() as connection:
            row = connection.execute(
                select(_ArchiveMarker.archive_id, _ArchiveMarker.writes)
            ).one()
        return Marker(row.archive_id, row.writes)

    def get(self, source: str, kind: Kind, key: str, country: str = "") -> Answer | None:
        """
        Fetch one answer.

        :param source: Where it came from, such as ``steam``.
        :param kind: What it is about.
        :param key: What it is about within its kind.
        :param country: The store country it was asked in, or ``""``.
        :return: The answer, or ``None`` when the archive has none.
        :raise CorruptAnswerError: When its stored bytes are damaged.
        """
        query = select(_ArchivedAnswer.fetched_at, _ArchivedAnswer.body).where(
            _ArchivedAnswer.source == source,
            _ArchivedAnswer.kind == str(kind),
            _ArchivedAnswer.key == key,
            _ArchivedAnswer.country == country,
        )
        with self._engine.connect() as connection:
            row = connection.execute(query).one_or_none()
        if row is None:
            return None
        return _answer(source, str(kind), key, country, fetched_at=row.fetched_at, body=row.body)

    def answers(
        self, *, source: str | None = None, kind: Kind | None = None
    ) -> Generator[Answer | CorruptAnswerError]:
        """
        Read every answer, or those of one source or kind, as the loader and a rebuild do.

        :param source: Only answers from this source, such as ``steam``.
        :param kind: Only answers of this kind.
        :yield: The answers, ordered by source, kind, key and country, read as they are used:
            a whole catalog is never held at once. An answer that can't be read comes as a
            :class:`CorruptAnswerError` in its place, not raised: a generator that raises is
            over, and one damaged row must not end a rebuild.
        """
        key = (
            _ArchivedAnswer.source,
            _ArchivedAnswer.kind,
            _ArchivedAnswer.key,
            _ArchivedAnswer.country,
        )
        query = select(*key, _ArchivedAnswer.fetched_at, _ArchivedAnswer.body).order_by(*key)
        if source is not None:
            query = query.where(_ArchivedAnswer.source == source)
        if kind is not None:
            query = query.where(_ArchivedAnswer.kind == str(kind))
        with self._engine.connect() as connection:
            for row in connection.execute(query.execution_options(yield_per=STREAM_ROWS)):
                try:
                    yield _answer(
                        row.source,
                        row.kind,
                        row.key,
                        row.country,
                        fetched_at=row.fetched_at,
                        body=row.body,
                    )
                except CorruptAnswerError as damage:
                    yield damage

    def stamps(self) -> Generator[Stamp]:
        """
        List every answer's identity and time, without reading a body.

        :yield: The stamps, read as they are used: a whole catalog's are never held at once.
        """
        query = select(
            _ArchivedAnswer.source,
            _ArchivedAnswer.kind,
            _ArchivedAnswer.key,
            _ArchivedAnswer.country,
            _ArchivedAnswer.fetched_at,
        )
        with self._engine.connect() as connection:
            for row in connection.execute(query.execution_options(yield_per=STREAM_ROWS)):
                yield Stamp(row.source, row.kind, row.key, row.country, _moment(row.fetched_at))

    def fetched_at(self, source: str, kind: Kind, *, country: str) -> dict[str, datetime]:
        """
        Tell when each key's answer of one kind arrived: what the sync's staleness rests on.

        :param source: Where the answers came from, such as ``steam``.
        :param kind: Their kind.
        :param country: The store country they were asked in, or ``""`` for a kind that doesn't
            depend on one. Required, since a forgotten country would make every key look stale.
        :return: Each key's time, in UTC.
        """
        query = select(_ArchivedAnswer.key, _ArchivedAnswer.fetched_at).where(
            _ArchivedAnswer.source == source,
            _ArchivedAnswer.kind == str(kind),
            _ArchivedAnswer.country == country,
        )
        with self._engine.connect() as connection:
            return {row.key: _moment(row.fetched_at) for row in connection.execute(query)}
