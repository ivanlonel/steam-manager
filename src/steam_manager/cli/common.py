"""What every command shares: the environment it runs in, and choosing the profile it works on."""

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

# The docs evaluate the Connect alias, so its names must exist outside type checking.
lazy from collections.abc import Callable
lazy from contextlib import AbstractAsyncContextManager

from steam_manager.profiles import SETTINGS_FILE
lazy from steam_manager.credentials import Credentials
lazy from steam_manager.transport import Transport

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from pathlib import Path

__all__ = ["PROFILE_ENV", "Connect", "Context", "ProfileChoiceError", "fail"]

type Connect = Callable[[], AbstractAsyncContextManager[Transport]]
"""Open the transport a command talks to Steam through, closed when its block ends."""

PROFILE_ENV: Final = "STEAM_MANAGER_PROFILE"
"""The environment variable that chooses a profile when ``--profile`` doesn't."""


class ProfileChoiceError(ValueError):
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


def fail(message: str) -> int:
    """
    Report an error on standard error.

    :param message: What went wrong.
    :return: The exit code of a command that failed, 1.
    """
    print(f"error: {message}", file=sys.stderr)
    return 1
