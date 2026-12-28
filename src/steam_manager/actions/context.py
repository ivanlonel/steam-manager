"""What the commands and the web server run with, and the errors any of them meets."""

import sqlite3
from contextlib import AbstractAsyncContextManager, AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

# The docs evaluate the Connect alias, so its names must exist outside type checking.
lazy from collections.abc import Callable

from sqlalchemy.exc import DatabaseError, OperationalError

from steam_manager.archive import ArchiveLayoutError, ArchiveVersionError
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.db.user_schema import DatabaseVersionError
from steam_manager.organize.common import UserDataError
from steam_manager.profiles import SETTINGS_FILE, SettingsError
lazy from steam_manager.credentials import Credentials
lazy from steam_manager.transport import Transport

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import date, datetime, tzinfo
    from pathlib import Path

__all__ = ["PROFILE_ENV", "Connect", "Context", "ProfileChoiceError", "reported"]

type Connect = Callable[[], AbstractAsyncContextManager[Transport]]
"""Open the transport a command talks to Steam through, closed when its block ends."""

PROFILE_ENV: Final = "STEAM_MANAGER_PROFILE"
"""The environment variable that chooses a profile when ``--profile`` doesn't."""


class ProfileChoiceError(UserDataError):
    """No profile can be chosen: there is none, or several and no choice, or an unknown one."""


@dataclass(frozen=True, slots=True)
class Context:  # pylint: disable=too-many-instance-attributes  # each is one thing they run with
    """What the commands and the web server run with, passed in so that nothing is global."""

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
    steam_folders: Callable[[], Iterable[Path]] = tuple
    """Tells where the Steam client's folder can be on this computer: nowhere, unless given."""
    saving: AbstractContextManager[object] = field(default_factory=nullcontext)
    """
    Held while a profile's settings are read to be saved, and saved: the server's lock.

    It is taken before the database's, never the other way round, and never held across a request.
    """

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
