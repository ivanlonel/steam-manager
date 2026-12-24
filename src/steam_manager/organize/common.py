"""What the tracking statuses and the custom lists share: names, unknown apps and writing."""

import csv
import io
import itertools
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import func, select, update

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.steam.store import appid_from

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping, MutableSequence, Sequence
    from pathlib import Path

    from sqlalchemy import Connection, Engine
    from sqlalchemy.orm import InstrumentedAttribute

    from steam_manager.answers import Kind
    from steam_manager.db.user_tables import UserBase

__all__ = [
    "BATCH",
    "NOT_FETCHED",
    "Changes",
    "CsvTable",
    "ImportFileError",
    "Naming",
    "UserDataError",
    "app_count",
    "appid_in",
    "bad_rows",
    "clean_name",
    "name_problem",
    "read_csv",
    "require_loaded",
    "seen_name",
    "unknown_apps",
    "writing",
]

BATCH: Final = 500
"""How many apps one statement names at most, well within SQLite's limit on parameters."""
NOT_FETCHED: Final = "(not fetched yet)"
"""What stands for the name of an app no sync has fetched yet."""
_SHOWN: Final = 10
# Unicode files them as formatting (Cf), but they reorder what a terminal shows around them.
_BIDI: Final = frozenset(
    map(chr, (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)))
)
_SEPARATORS: Final = ",;\t"


class UserDataError(ValueError):
    """What the user asked of their own data can't be done, or what they gave can't be read."""

    advice: str
    """What to do about it on the command line, such as a command to run, or nothing."""

    def __init__(self, message: str, *, advice: str = "") -> None:
        """
        Say what can't be done, and what the command line can do about it.

        :param message: What can't be done, and why.
        :param advice: A command or an option that helps, which only the commands print: a page
            offers controls of its own.
        """
        super().__init__(message)
        self.advice = advice

    @property
    def told(self) -> str:
        """The message, then its advice when it has any, as one line says them."""
        return f"{self}: {self.advice}" if self.advice else str(self)


class ImportFileError(UserDataError):
    """A file to import can't be: unreadable, not UTF-8, without a column, or with bad rows."""


@dataclass(frozen=True, slots=True)
class Changes:
    """What importing a file changes, or would."""

    added: int = 0
    """The apps given a status, or put in a list."""
    changed: int = 0
    """The apps whose status it changes."""
    removed: int = 0
    """The apps whose status it clears, or taken out of a list."""
    created: tuple[str, ...] = ()
    """The statuses or lists it creates, in the order the file names them."""


@dataclass(frozen=True, slots=True)
class CsvTable:
    """A CSV file read for an import: its columns, and its rows by column."""

    path: Path
    """The file."""
    header: tuple[str, ...]
    """Its columns' names."""
    rows: list[tuple[int, dict[str, str]]]
    """Each row that isn't blank, with the line it starts on; a missing cell is empty."""

    def require(self, *columns: str) -> None:
        r"""
        Check that the file has the columns an import reads.

        :param \*columns: Their names.
        :raise ImportFileError: When one is missing, naming it and every one needed.
        """
        for column in columns:
            if column not in self.header:
                message = f"{self.path} has no column {column}; it needs {' and '.join(columns)}"
                raise ImportFileError(message)


def _columns(path: Path, cells: Sequence[str]) -> tuple[str, ...]:
    """
    Read a CSV file's columns from its first line.

    :param path: The file.
    :param cells: The first line's cells.
    :return: The columns' names, without the spaces around them.
    :raise ImportFileError: When one name is given twice; an empty one, as a spreadsheet can
        leave at a row's end, names no column.
    """
    header = tuple(cell.strip() for cell in cells)
    named = [name for name in header if name]
    if twice := next((name for name in named if named.count(name) > 1), None):
        message = f"{path} names the column {twice} twice"
        raise ImportFileError(message)
    return header


def read_csv(path: Path) -> CsvTable:
    """
    Read a CSV file to import, as a spreadsheet saves one.

    Its first line names the columns. The separator is a comma, a semicolon, as Excel writes in
    some languages, or a tab, whichever that line uses; a byte order mark is ignored.

    :param path: The file.
    :return: Its columns and rows.
    :raise ImportFileError: When it can't be read, isn't UTF-8, has no first line, names a
        column twice, or has a row Python's CSV reader can't read, named by its line.
    """
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            text = stream.read()
    except UnicodeDecodeError:
        message = f"{path} isn't UTF-8 text: save it as CSV UTF-8"
        raise ImportFileError(message) from None
    except OSError as error:
        message = f"can't read {path}: {error.strerror or error}"
        raise ImportFileError(message) from error
    lines = text.splitlines()
    first = lines[0].strip() if lines else ""
    if not first:
        message = f"{path} is empty: it needs a header line naming its columns"
        raise ImportFileError(message)
    try:
        separator = csv.Sniffer().sniff(first, delimiters=_SEPARATORS).delimiter
    except csv.Error:  # one column, or none of them: a comma, which a missing column names
        separator = ","
    # Universal newlines: a carriage return alone ends a line too, as old Mac files have it.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=separator)
    rows: list[tuple[int, dict[str, str]]] = []
    start = 1
    try:
        header = _columns(path, next(reader))
        while True:
            start = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if any(cell.strip() for cell in cells):
                filled = [*cells, *[""] * (len(header) - len(cells))]
                rows.append((start, dict(zip(header, filled, strict=False))))
    except csv.Error as error:  # such as a cell longer than the reader's limit
        message = f"{path}: line {start}: {error}"
        raise ImportFileError(message) from error
    return CsvTable(path, header, rows)


def app_count(count: int) -> str:
    """
    Count apps in words.

    :param count: How many.
    :return: Such as ``1 app`` or ``2 apps``.
    """
    return f"{count} app{'' if count == 1 else 's'}"


def appid_in(row: Mapping[str, str], line: int, problems: MutableSequence[str]) -> int | None:
    """
    Read a row's app from its ``appid`` cell, as a command reads one, noting a bad cell.

    :param row: The row, by column.
    :param line: The line it starts on.
    :param problems: Where a bad cell is noted, as ``line <n>: <why>``.
    :return: The appid, or ``None`` when the cell names no app.
    """
    try:
        return appid_from(row["appid"])
    except ValueError as error:
        problems.append(f"line {line}: {error}")
        return None


def bad_rows(path: Path, problems: Sequence[str]) -> ImportFileError:
    """
    Name a file's bad rows in one error: the first ten, then how many more.

    :param path: The file.
    :param problems: Each bad row's ``line <n>: <why>``, in order.
    :return: The error, to raise.
    """
    shown = "; ".join(problems[:_SHOWN])
    more = f"; and {len(problems) - _SHOWN} more" if len(problems) > _SHOWN else ""
    return ImportFileError(f"{path}: {shown}{more}")


def name_problem(name: str, what: str) -> str | None:
    """
    Tell why a name can't be kept: it holds a control character, such as a terminal's escape.

    Bidirectional controls count, as they reorder what a terminal shows around them.

    :param name: The name.
    :param what: What it names, such as ``custom list``.
    :return: Why, or ``None`` when it can be kept.
    """
    if any(unicodedata.category(char) == "Cc" or char in _BIDI for char in name):
        return f"a {what}'s name can't hold a control character, as {name!r} does"
    return None


def clean_name(text: str, what: str) -> str:
    """
    Read the name of a tracking status or a custom list as the user typed it.

    :param text: The name typed.
    :param what: What it names, for the error, such as ``custom list``.
    :return: The name without the spaces around it.
    :raise UserDataError: When nothing is left, or it holds a control character.
    """
    name = text.strip()
    if not name:
        message = f"a {what} needs a name"
        raise UserDataError(message)
    if (problem := name_problem(name, what)) is not None:
        raise UserDataError(problem)
    return name


def seen_name(name: str) -> str:
    """
    Reduce a name Steam keeps to what tells it from another: not its case, nor its spaces.

    :param name: The name of a tag or a wishlist category.
    :return: It in one case, its accents composed, each run of spaces as one and none around it.
    """
    return " ".join(unicodedata.normalize("NFC", name).split()).casefold()


def require_loaded(connection: Connection, kind: Kind, message: str, *, sync: str) -> None:
    """
    Refuse to read what no sync has fetched: it isn't known, rather than empty.

    :param connection: The profile database.
    :param kind: The answers that give it.
    :param message: What isn't known.
    :param sync: The step of a sync that fetches it.
    :raise UserDataError: When no answer of that kind was ever loaded.
    """
    loaded = select(LoadedAnswer.kind).where(LoadedAnswer.kind == str(kind)).limit(1)
    if connection.scalar(loaded) is None:
        raise UserDataError(message, advice=f"run steam-manager sync {sync}")


def unknown_apps(engine: Engine, appids: Iterable[int]) -> list[int]:
    """
    Find the apps no sync has fetched yet, which the next sync will.

    :param engine: The profile database.
    :param appids: The apps.
    :return: Those without a row in the database, each once, in order.
    """
    wanted = sorted(set(appids))
    known: set[int] = set()
    with engine.connect() as connection:
        for chunk in itertools.batched(wanted, BATCH, strict=False):
            known.update(connection.scalars(select(App.appid).where(App.appid.in_(chunk))))
    return [appid for appid in wanted if appid not in known]


@contextmanager
def writing(engine: Engine) -> Generator[Connection]:
    """
    Change the profile database in one transaction that holds the write lock from its start.

    Taken before any read, the lock waits for another program's write instead of failing: a
    transaction that has read first can't take it once another holds it.

    :param engine: The profile database.
    :yield: The connection, inside the transaction; it commits when the block ends.
    """
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.commit()
        finally:
            connection.rollback()


# One field per part of a message or a query; each kind of name sets them all.
@dataclass(frozen=True, slots=True)
class Naming:  # pylint: disable=too-many-instance-attributes
    """How the user names one kind of thing, such as the tracking statuses, and the errors."""

    table: type[UserBase]
    """The table holding them."""
    column: InstrumentedAttribute[str]
    """Its column holding each one's name, its key."""
    order: InstrumentedAttribute[Any]
    """What orders them."""
    error: type[UserDataError]
    """The error a wrong name raises."""
    kind: str
    """What one is, for a name left empty, such as ``tracking status``."""
    short: str
    """What one is called in the other errors, such as ``status``."""
    plural: str
    """And several, such as ``statuses``."""
    none_yet: str
    """The error when there are none to choose from."""
    add_one: str
    """That error's advice: the command that adds one."""

    def clean(self, text: str) -> str:
        """
        Read a name as the user typed it.

        :param text: The name typed.
        :return: The name without the spaces around it.
        """
        return clean_name(text, self.kind)

    def names(self, connection: Connection) -> list[str]:
        """
        Read every name.

        :param connection: The profile database.
        :return: The names, in order.
        """
        return list(connection.scalars(select(self.column).order_by(self.order)))

    def known(self, connection: Connection, name: str) -> str:
        """
        Check that a name exists.

        :param connection: The profile database.
        :param name: The name, as typed.
        :return: The name.
        :raise UserDataError: When it doesn't, as :attr:`error`, naming the ones there are.
        """
        names = self.names(connection)
        if name in names:
            return name
        if not names:
            raise self.error(self.none_yet, advice=self.add_one)
        message = f'no {self.short} "{name}"; the {self.plural} are: {", ".join(names)}'
        raise self.error(message)

    def free(self, connection: Connection, name: str) -> None:
        """
        Check that no one has a name yet.

        :param connection: The profile database.
        :param name: The name.
        :raise UserDataError: When one has, as :attr:`error`.
        """
        if name in self.names(connection):
            message = f'there is already a {self.short} "{name}"'
            raise self.error(message)

    def counted(
        self, engine: Engine, members: InstrumentedAttribute[str]
    ) -> list[tuple[str, int]]:
        """
        List every name with how many apps each has.

        :param engine: The profile database.
        :param members: The column of the apps' table naming each app's one.
        :return: Each name and its count of apps, in order.
        """
        query = (
            select(self.column, func.count(members))
            .outerjoin(members.class_, members == self.column)
            .group_by(self.column, self.order)
            .order_by(self.order)
        )
        with engine.connect() as connection:
            return [(row[0], row[1]) for row in connection.execute(query)]

    def rename(self, engine: Engine, name: str, new: str) -> str:
        """
        Rename one, on every app that has it too: their foreign key cascades the rename.

        :param engine: The profile database.
        :param name: The name.
        :param new: The new name, as typed.
        :return: The new name, without the spaces around it.
        :raise UserDataError: When the name doesn't exist, or another has the new one, as
            :attr:`error`.
        """
        new = self.clean(new)
        with writing(engine) as connection:
            self.known(connection, name)
            if new != name:
                self.free(connection, new)
            renaming = update(self.table).where(self.column == name)
            connection.execute(renaming.values({self.column.key: new}))
        return new
