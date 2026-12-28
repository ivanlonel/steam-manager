"""The commands about a profile's files: ``rebuild``, ``status``, ``db path`` and ``db check``."""

from collections import Counter
from typing import TYPE_CHECKING, Final

from cyclopts import App
from sqlalchemy.exc import DatabaseError

from steam_manager.actions.summaries import load_summary
from steam_manager.archive import Archive
from steam_manager.cli.common import fail, shown_opening
from steam_manager.db.engine import is_busy, open_database
from steam_manager.loader.write import ForeignKeyViolationError, check_foreign_keys
from steam_manager.profiles import (
    ARCHIVE_FILE,
    DATABASE_FILE,
    MAX_AGES,
    open_profile,
    read_settings,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime, timedelta
    from pathlib import Path

    from steam_manager.actions.context import Context
    from steam_manager.archive import Stamp

__all__ = ["register"]

_ROW: Final = "{:<20} {:<7} {:>8}  {:<20}  {:>5}"


def _status(stamps: Iterable[Stamp], ages: Mapping[str, timedelta], now: datetime) -> list[str]:
    """
    Count the archived answers by kind and country, as the stamps stream: a catalog's are many.

    :param stamps: Every archived answer's stamp.
    :param ages: How old each kind's answers may grow; a kind missing has no age of its own.
    :param now: The time ages are measured from.
    :return: A header, then a line per kind and country.
    """
    counts: Counter[tuple[str, str]] = Counter()
    stale: Counter[tuple[str, str]] = Counter()
    newest: dict[tuple[str, str], datetime] = {}
    for stamp in stamps:
        group = (stamp.kind, stamp.country)
        counts[group] += 1
        newest[group] = max(newest.get(group, stamp.fetched_at), stamp.fetched_at)
        # sync.stale's rule, with no key missing: every key here has its answer.
        age = ages.get(stamp.kind)
        stale[group] += age is not None and now - stamp.fetched_at >= age
    lines = [_ROW.format("kind", "country", "archived", "newest", "stale")]
    for group in sorted(counts):
        kind, country = group
        shown = str(stale[group]) if kind in ages else "-"
        when = f"{newest[group]:%Y-%m-%d %H:%M} UTC"
        lines.append(_ROW.format(kind, country or "-", counts[group], when, shown))
    return lines


def _check(path: Path) -> tuple[str, str]:
    """
    Run SQLite's own checks on a database file.

    :param path: The file.
    :return: What the integrity check and the foreign key check found, each ``ok`` when nothing.
    :raise sqlalchemy.exc.DatabaseError: When the file isn't a SQLite database.
    """
    engine = open_database(path)
    try:
        with engine.connect() as connection:
            rows = connection.exec_driver_sql("PRAGMA integrity_check")
            integrity = "; ".join(row[0] for row in rows)
            try:
                check_foreign_keys(connection)
            except ForeignKeyViolationError as error:
                broken = sorted(error.violations.items())
                return integrity, "broken in " + ", ".join(f"{t} ({n})" for t, n in broken)
    finally:
        engine.dispose()
    return integrity, "ok"


class _Database:
    """The commands about a profile's files, as methods that share their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    def rebuild(self, *, profile: str | None = None) -> int:
        """
        Empty the database's Steam tables and load the whole archive into them again.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        with open_profile(
            folder, rebuild_all=True, opening=shown_opening(self._context)
        ) as opened:
            report = opened.report
        print("\n".join(load_summary(report)))
        return 0

    def status(self, *, profile: str | None = None) -> int:
        """
        Show what the archive holds: each kind of answer, how many, the newest, and the stale.

        Stale answers are older than their kind's maximum age; a sync fetches again only those it
        still needs. ``-`` marks a kind with no maximum age: one that comes only with something
        else, such as the licenses, which come when the sign-in is renewed, or the library
        collections, which every sync reads again.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        if not (folder / ARCHIVE_FILE).exists():
            print("Nothing archived yet: fetch it with `steam-manager sync`.")
            return 0
        settings = read_settings(folder)
        ages = {str(kind): settings.max_age(kind) for kind in MAX_AGES}
        with Archive(folder / ARCHIVE_FILE) as archive:
            lines = _status(archive.stamps(), ages, self._context.now())
        print("\n".join(lines))
        return 0

    def path(self, *, profile: str | None = None) -> int:
        """
        Print where a profile's database is, for a SQL tool to open.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        print(folder / DATABASE_FILE)
        return 0

    def check(self, *, profile: str | None = None) -> int:
        """
        Check the database file is sound and every reference in it points at a row.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when a check fails.
        :raise sqlalchemy.exc.DatabaseError: When another program holds the file.
        """
        folder = self._context.profile(profile)
        path = folder / DATABASE_FILE
        if not path.exists():
            return fail(f"no database yet at {path}: rebuild creates it")
        try:
            integrity, references = _check(path)
        except DatabaseError as error:
            if is_busy(error):
                raise  # the file is sound, as far as this can tell: main says who holds it
            return fail(f"can't read {path} as a SQLite database: {error.orig}")
        print(f"integrity_check: {integrity}")
        print(f"foreign_key_check: {references}")
        return 0 if integrity == references == "ok" else 1


def register(app: App, context: Context) -> None:
    """
    Add ``rebuild``, ``status`` and the ``db`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    database = _Database(context)
    db = App(name="db", help="Find and check a profile's database.")
    db.command(database.path)
    db.command(database.check)
    app.command(database.rebuild)
    app.command(database.status)
    app.command(db)
