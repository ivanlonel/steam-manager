"""What the server's routes share: its profiles, how it refuses, and how a run starts and ends."""

from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from fastapi import HTTPException, Response
from fastapi.responses import JSONResponse

from steam_manager.actions.context import reported
from steam_manager.actions.sync import SyncOutcome
from steam_manager.browse.grid import open_reader
from steam_manager.browse.sql import QueryError
from steam_manager.db.engine import open_database
from steam_manager.export import exportable
from steam_manager.organize.common import UserDataError
from steam_manager.profiles import DATABASE_FILE
from steam_manager.web.syncs import ChangingError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator, Mapping
    from pathlib import Path

    from sqlalchemy import Engine

    from steam_manager.actions.context import Connect
    from steam_manager.profiles import Settings
    from steam_manager.sync import Progress
    from steam_manager.transport import Transport
    from steam_manager.web.syncs import Runs, What, Work

__all__ = [
    "WebProfile",
    "changing_profile",
    "ending",
    "hurried",
    "refused",
    "running_refusal",
    "served_profile",
    "started",
]


@dataclass(frozen=True, slots=True)
class WebProfile:
    """A profile the server shows, its database opened once, before it is served."""

    folder: Path
    """Its folder."""
    settings: Settings
    """Its settings, as the server last saved them."""
    reader: Engine
    """Its database, opened read-only."""
    writer: Engine
    """Its database, opened to change the user's own data: tracking statuses and custom lists."""

    @classmethod
    def open(cls, folder: Path, settings: Settings) -> WebProfile:
        """
        Open a profile's database twice: to read it, and to change the user's own data.

        :param folder: The profile's folder, already opened as every command opens it.
        :param settings: Its settings.
        :return: The profile.
        :raise RuntimeError: When Python's SQLite is older than the reports need.
        :raise sqlalchemy.exc.DatabaseError: When the file isn't a SQLite database, or another
            process holds it.
        """
        path = folder / DATABASE_FILE
        return cls(folder, settings, open_reader(path), open_database(path))

    @property
    def engine(self) -> Engine:
        """The engine the actions use, which read and change: the writer."""
        return self.writer

    def close(self) -> None:
        """Release the database, which on Windows lets its files be moved or deleted."""
        self.reader.dispose()
        self.writer.dispose()


def refused(error: Exception) -> JSONResponse:
    """
    Answer a refused or failed request with why, for the page to show.

    :param error: Why, such as a :class:`~steam_manager.browse.sql.QueryError`, a
        :class:`~steam_manager.profiles.SettingsError`, or an export's refusal.
    :return: A 400 holding the reason as ``error``.
    """
    return JSONResponse({"error": str(error)}, status_code=400)


def served_profile(
    served: Mapping[int, WebProfile], steamid: int, name: str | None = None
) -> WebProfile:
    """
    Find a served profile and, when given, check a name against its tables and reports.

    :param served: The profiles, by SteamID64.
    :param steamid: The profile's SteamID64, from the URL.
    :param name: A table or report, from the URL, or ``None``.
    :return: The profile.
    :raise fastapi.HTTPException: 404, when no such profile is served or it has no such name.
    """
    if steamid not in served:
        raise HTTPException(404, f"no profile {steamid}")
    profile = served[steamid]
    if name is not None and name not in exportable(profile.reader):
        raise HTTPException(404, f"no table or report {name!r}")
    return profile


def hurried(connect: Connect) -> Connect:
    """
    Retry a request once where a sync would for minutes: somebody waits for it at the page.

    Until it ends, it also keeps out every other change of the profile, the sign-in begun after
    a Cancel included.

    :param connect: Opens the transport.
    :return: What opens it so.
    """

    @asynccontextmanager
    async def connecting() -> AsyncGenerator[Transport]:
        async with connect() as transport:
            transport.retries = 1
            yield transport

    return connecting


@contextmanager
def changing_profile(runs: Runs, steamid: int) -> Generator[JSONResponse | None]:
    """
    Hold a profile while something of it, or the profile itself, changes: one change at a time.

    :param runs: The runs that can't go on meanwhile: the syncs, for the sign-in.
    :param steamid: The profile's SteamID64.
    :yield: A 409 naming the profile while its run or another change goes on, holding nothing;
        otherwise ``None``, the profile held, so that no run of it starts until the block ends.
    """
    if (found := runs.hold(steamid)) != "held":
        message = (
            f"{runs.named} is running for {steamid}: wait for it to end, or stop it"
            if found == "running"
            else f"the {runs.changes} of {steamid} is changing: try again in a moment"
        )
        yield JSONResponse({"error": message}, status_code=409)
        return
    try:
        yield None
    finally:
        runs.release(steamid)


async def ending(work: Work, progress: Progress) -> SyncOutcome:
    """
    Run a run's work, ending as its command does on an error the user can mend.

    :param work: The work.
    :param progress: Shows its parts.
    :return: What the work returned; or, for an error any command can meet, such as a database
        another program holds, or one of the user's own data, code 1 and the command's
        ``error:`` line, advice included.
    :raise Exception: The work's error, when it is a bug.
    """
    try:
        return await work(progress)
    except UserDataError as error:
        message = error.told
    except QueryError as error:
        message = str(error)
    except Exception as error:
        known = reported(error)
        if known is None:
            raise
        message = known
    return SyncOutcome(1, [], [f"error: {message}"])


def started(runs: Runs, steamid: int, what: What, work: Work) -> Response:
    """
    Start a run, unless one is running, ending it as its command would on a user's error.

    :param runs: The runs of its kind.
    :param steamid: The profile's SteamID64.
    :param what: What the run does.
    :param work: The run.
    :return: The run's state, or why it didn't start: a 409 while a run goes on, or while the
        profile, or what its runs need, changes.
    """
    try:
        running = runs.start(steamid, what, partial(ending, work))
    except ChangingError as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    if running is not None:
        return _already_running(runs, running)
    return JSONResponse(runs.state(steamid), status_code=202)


def running_refusal(runs: Runs) -> JSONResponse | None:
    """
    Refuse a start while a run goes on, before any work to prepare it.

    :param runs: The runs of its kind.
    :return: The 409 naming the profile whose run goes on, or ``None`` when none does.
    """
    running = runs.running()
    return None if running is None else _already_running(runs, running)


def _already_running(runs: Runs, steamid: int) -> JSONResponse:
    """
    Say a start waits for the run going on.

    :param runs: The runs of its kind.
    :param steamid: The SteamID64 of the profile whose run goes on.
    :return: The 409.
    """
    message = f"{runs.named} is already running for {steamid}: wait for it to end, or stop it"
    return JSONResponse({"error": message}, status_code=409)
