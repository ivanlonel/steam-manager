"""What every command shares: its prompts, its error lines, and opening the profile it works on."""

import functools
import sys
from typing import TYPE_CHECKING

# The docs evaluate refusing's annotations.
lazy from collections.abc import Callable

from steam_manager.browse.sql import QueryError
from steam_manager.cli.output import stderr_progress
from steam_manager.organize.common import Changes, UserDataError, unknown_apps
from steam_manager.profiles import SettingsError, open_profile
from steam_manager.steam.store import NotAnAppError
from steam_manager.sync import showing

if TYPE_CHECKING:
    from collections.abc import Iterable
    from contextlib import AbstractContextManager

    from sqlalchemy import Engine

    from steam_manager.actions.context import Context
    from steam_manager.actions.sync import SyncOutcome
    from steam_manager.profiles import OpenProfile

__all__ = [
    "asked",
    "confirm",
    "fail",
    "organizing",
    "printed",
    "refusing",
    "replace_after_asking",
    "report_unknown",
    "shown_opening",
    "typed",
]


def fail(message: str) -> int:
    """
    Report an error on standard error.

    :param message: What went wrong.
    :return: The exit code of a command that failed, 1.
    """
    print(f"error: {message}", file=sys.stderr)
    return 1


def confirm(question: str) -> bool | None:
    """
    Ask a question at a terminal, where only a yes agrees.

    :param question: The question, ending with ``[y/N]`` and a space.
    :return: Whether the answer was ``y`` or ``yes``, in any case, or ``None`` when the input ended
        without one.
    """
    try:
        answer = input(question)
    except EOFError:  # Ctrl-D, or Windows' null device, which passes for a terminal
        print()
        return None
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
    :return: Whether to go on, or ``None`` when standard input isn't a terminal or ended: a script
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
    :class:`~steam_manager.profiles.SettingsError`, a
    :class:`~steam_manager.steam.store.NotAnAppError` or, for SQL the user wrote, a
    :class:`~steam_manager.browse.sql.QueryError`. Any other ``ValueError``, such as a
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
        except (SettingsError, NotAnAppError, QueryError) as error:
            return fail(str(error))

    return run


def printed(outcome: SyncOutcome) -> int:
    """
    Print a run's outcome as its command does: the notes on standard error, then the summary.

    :param outcome: The outcome.
    :return: Its exit code.
    """
    for note in outcome.notes:
        print(note, file=sys.stderr)
    if outcome.summary:
        print("\n".join(outcome.summary))
    return outcome.code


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
    progress = stderr_progress(context)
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
