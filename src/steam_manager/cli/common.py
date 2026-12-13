"""What every command shares: the environment it runs in, and choosing the profile it works on."""

import functools
import sqlite3
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

# The docs evaluate the Connect alias, so its names must exist outside type checking.
lazy from collections.abc import Callable
lazy from contextlib import AbstractAsyncContextManager

from sqlalchemy.exc import DatabaseError, OperationalError
lazy from rich.console import Console

from steam_manager.archive import ArchiveLayoutError, ArchiveVersionError
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.db.user_schema import DatabaseVersionError
from steam_manager.organize.common import Changes, UserDataError, unknown_apps
from steam_manager.profiles import SETTINGS_FILE, SettingsError, open_profile
from steam_manager.steam.store import NotAnAppError
lazy from steam_manager.cli.sync import progress_for
lazy from steam_manager.credentials import Credentials
lazy from steam_manager.sync import showing
lazy from steam_manager.transport import Transport

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from contextlib import AbstractContextManager
    from datetime import date, datetime, tzinfo
    from pathlib import Path

    from sqlalchemy import Engine

    from steam_manager.profiles import OpenProfile

__all__ = [
    "NOT_FETCHED",
    "PROFILE_ENV",
    "Connect",
    "Context",
    "ProfileChoiceError",
    "asked",
    "confirm",
    "fail",
    "organizing",
    "refusing",
    "replace_after_asking",
    "report_unknown",
    "reported",
    "shown_opening",
    "typed",
]

type Connect = Callable[[], AbstractAsyncContextManager[Transport]]
"""Open the transport a command talks to Steam through, closed when its block ends."""

PROFILE_ENV: Final = "STEAM_MANAGER_PROFILE"
"""The environment variable that chooses a profile when ``--profile`` doesn't."""
NOT_FETCHED: Final = "(not fetched yet)"
"""What a command shows for the name of an app no sync has fetched yet."""


class ProfileChoiceError(UserDataError):
    """No profile can be chosen: there is none, or several and no choice, or an unknown one."""


@dataclass(frozen=True, slots=True)
class Context:
    """What the commands run with, passed in so that tests choose it and nothing is global."""

    home: Path
    """The data folder that holds every profile."""
    environ: Mapping[str, str]
    """The environment."""
    connect: Connect
    """Opens the transport to Steam."""
    now: Callable[[], datetime]
    """Tells the time, in UTC."""
    credentials: Callable[[], Credentials]
    """Opens the system's credential store, where sign-ins are kept."""
    read_secret: Callable[[str], str]
    """Asks the user for a secret, such as a token, after a prompt, without showing it."""
    zone: tzinfo | None = None
    """The time zone the user's own data is dated in; ``None`` for this computer's."""

    def profile(self, name: str | None) -> Path:
        """
        Choose the profile a command works on.

        The choices are the folders that hold settings, by name: no settings file is read, so
        one broken by hand stops only the commands on its own profile.

        :param name: The SteamID given with ``--profile``, or ``None``.
        :return: The profile's folder.
        :raise ProfileChoiceError: When there is no profile, when there are several and none
            was chosen, or when the one chosen doesn't exist. The message lists the profiles.
        """
        found = sorted(path.parent.name for path in self.home.glob(f"*/{SETTINGS_FILE}"))
        chosen = name or self.environ.get(PROFILE_ENV)
        if chosen:
            if chosen in found:
                return self.home / chosen
            source = "" if name else f" (from {PROFILE_ENV})"
            listed = ", ".join(found) or "none"
            message = f"no profile {chosen}{source}; the profiles are: {listed}"
            raise ProfileChoiceError(message)
        if len(found) == 1:
            return self.home / found[0]
        if not found:
            message = "no profile yet: add one with `steam-manager profile add`"
            raise ProfileChoiceError(message)
        message = f"choose a profile with --profile or {PROFILE_ENV}: {', '.join(found)}"
        raise ProfileChoiceError(message)

    def today(self) -> date:
        """
        Tell the day in :attr:`zone`, as the user's own data records a change.

        :return: The date in :attr:`zone`, or on this computer's clock when it is ``None``.
        """
        return self.now().astimezone(self.zone).date()


def reported(error: Exception) -> str | None:
    """
    Say an error any command can meet, such as a profile it can't choose, as its one line.

    :param error: The error.
    :return: What went wrong, for an ``error:`` line, or ``None`` for a bug, to be seen whole:
        a database failure other than another program's lock, or SQLite refusing a statement,
        as an integrity error does, rather than a file that isn't SQLite.
    """
    named = (
        ProfileChoiceError,
        ArchiveVersionError,
        ArchiveLayoutError,
        DatabaseVersionError,
        SettingsError,
    )
    if isinstance(error, named):
        return str(error)
    if isinstance(error, OperationalError):
        # Never the error's own text: it holds the statement and its parameters.
        return BUSY if is_busy(error) else None
    # Exactly the driver's DatabaseError: a subclass, such as IntegrityError, is a bug.
    if isinstance(error, DatabaseError) and type(error.orig) is sqlite3.DatabaseError:  # pylint: disable=unidiomatic-typecheck  # not a subclass
        # The driver's text alone, such as "file is not a database": the error's holds the SQL.
        return f"this profile's archive or database can't be read as SQLite ({error.orig})"
    return None


def fail(message: str) -> int:
    """
    Report an error on standard error.

    :param message: What went wrong.
    :return: The exit code of a command that failed, 1.
    """
    print(f"error: {message}", file=sys.stderr)
    return 1


def confirm(question: str) -> bool:
    """
    Ask a question at a terminal, where only a yes agrees.

    :param question: The question, ending with ``[y/N]`` and a space.
    :return: Whether the answer was ``y`` or ``yes``, in any case; input that ended is a no.
    """
    try:
        answer = input(question)
    except EOFError:  # input ended, as with Ctrl-D: no answer is a no
        print()
        return False
    return answer.strip().lower() in {"y", "yes"}


def typed(prompt: str) -> str | None:
    """
    Ask the user for something shown as it is typed, such as an account name.

    :param prompt: What to ask.
    :return: The answer, without surrounding spaces; ``None`` when the input ended.
    """
    try:
        return input(prompt).strip()
    except EOFError:  # input that ended answers nothing, even where Enter would
        return None


def asked(question: str, *, yes: bool) -> bool | None:
    """
    Ask before a change that can't be undone, unless ``--yes`` agreed already.

    :param question: The question, ending with ``[y/N]`` and a space.
    :param yes: Whether ``--yes`` was given.
    :return: Whether to go on, or ``None`` when standard input isn't a terminal: a script
        can't answer, and a guess would change what it shouldn't.
    """
    if yes:
        return True
    if not sys.stdin.isatty():
        return None
    return confirm(question)


def refusing[**P](command: Callable[P, int]) -> Callable[P, int]:
    """
    End a command with one error line when what it was asked can't be done.

    The user's own data says so with a :class:`~steam_manager.organize.common.UserDataError`
    (an unknown profile, status or list, a name taken, a file that can't be imported), a
    :class:`~steam_manager.profiles.SettingsError` or a
    :class:`~steam_manager.steam.store.NotAnAppError`. Any other ``ValueError``, such as a
    loader's bug, stays a traceback. The line ends with the error's advice, when it has any.

    :param command: The command.
    :return: The command, returning 1 after the error line instead of raising.
    """

    @functools.wraps(command)
    def run(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return command(*args, **kwargs)
        except UserDataError as error:
            return fail(f"{error}: {error.advice}" if error.advice else str(error))
        except (SettingsError, NotAnAppError) as error:
            return fail(str(error))

    return run


def organizing(context: Context, profile: str | None) -> AbstractContextManager[OpenProfile]:
    """
    Open a profile to change the user's own data in it.

    What a sync archived isn't loaded first, so a change made while a sync runs doesn't wait
    for that sync's load.

    :param context: What the command runs with.
    :param profile: The profile's SteamID, or ``None`` for the only one.
    :return: The open profile, closed when its block ends.
    """
    return open_profile(context.profile(profile), skip_load=True, opening=shown_opening(context))


def shown_opening(context: Context) -> Callable[[], AbstractContextManager[object]]:
    """
    Show a profile's open on standard error, as a part named ``opening``.

    After a release changes the Steam tables, the open loads the whole archive, which takes
    minutes: without the part, the command would seem stuck.

    :param context: What the command runs with.
    :return: What :func:`~steam_manager.profiles.open_profile` takes as ``opening``.
    """
    progress = progress_for(Console(stderr=True, _environ=context.environ))
    return lambda: showing(progress, "opening", None)


def report_unknown(engine: Engine, appids: Iterable[int]) -> None:
    """
    Name the apps no sync has fetched yet, which the next sync fetches.

    :param engine: The profile database.
    :param appids: The apps.
    """
    if unknown := unknown_apps(engine, appids):
        them = "it" if len(unknown) == 1 else "them"
        listed = ", ".join(map(str, unknown))
        print(f"Not in the database yet; the next sync fetches {them}: {listed}")


def replace_after_asking(
    found: Changes,
    *,
    summary: str,
    replaced: str,
    kept: str,
    refusal: str,
    replace: Callable[[], object],
    yes: bool,
) -> int:
    """
    Import a file in place of the user's own data, once the user agrees.

    :param found: What the file would change.
    :param summary: The sentence saying so.
    :param replaced: What is replaced, such as ``the tracking statuses``.
    :param kept: What is kept on a no, such as ``the custom lists``.
    :param refusal: The error without a terminal or ``--yes``.
    :param replace: Replaces it.
    :param yes: Whether ``--yes`` was given.
    :return: The exit code.
    """
    if found == Changes():
        print("Nothing to change.")
        return 0
    print(summary)
    agreed = asked(f"Replace {replaced}? [y/N] ", yes=yes)
    if agreed is None:
        return fail(refusal)
    if not agreed:
        print(f"Kept {kept}.")
        return 0
    replace()
    print(f"Replaced {replaced}.")
    return 0
