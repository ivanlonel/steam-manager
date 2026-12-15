"""A Steam write as its command and the web server run it, saying how it ended."""

from typing import TYPE_CHECKING

# The docs read the annotations of run_write.
lazy from collections.abc import Sequence
lazy from pathlib import Path

from steam_manager.actions.summaries import sync_summary
from steam_manager.actions.sync import SyncOutcome, access
from steam_manager.profiles import open_profile, read_settings
from steam_manager.steam.signin import SignInError
from steam_manager.sync import showing
from steam_manager.writes import apply_write

if TYPE_CHECKING:
    from steam_manager.actions.context import Context
    from steam_manager.sync import Progress
    from steam_manager.writes import Write

__all__ = ["run_write"]


async def run_write(
    context: Context, folder: Path, write: Write, appids: Sequence[int], *, progress: Progress
) -> SyncOutcome:
    """
    Change one of the account's lists on Steam, printing nothing: the outcome says it all.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param write: The change, which the user agreed to.
    :param appids: The apps to change.
    :param progress: Shows the parts as they run.
    :return: What the run ended with: code 1 when the profile has no sign-in that can serve, which
        sends nothing, when an app failed or wasn't sent, or when the list couldn't be fetched.
    :raise SettingsError: When the profile's settings can't be read.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's files.
    :raise sqlalchemy.exc.DatabaseError: When the profile's archive or database isn't SQLite.
    :raise DatabaseVersionError: When a newer release migrated the profile's database.
    :raise ArchiveVersionError: When a newer release wrote the profile's archive.
    :raise ArchiveLayoutError: When the profile's archive holds tables an archive doesn't.
    """
    steamid = read_settings(folder).steamid
    async with context.connect() as transport:
        token, why = await access(context, transport, steamid, progress)
        if token is None:
            # Signing in helps when there is no sign-in, or Steam ended it; no other failure.
            parts = [str(why)] if why else []
            if why is None or isinstance(why, SignInError):
                parts.append("run steam-manager signin")
            needs = f"error: {write.action} needs a sign-in: {'; '.join(parts)}"
            return SyncOutcome(1, [], [needs])
        with open_profile(folder, opening=lambda: showing(progress, "opening", None)) as opened:
            report = await apply_write(
                opened, transport, token, write, appids, now=context.now, progress=progress
            )
            code = 0 if report.complete else 1  # told before another list's answers join it
            # Opening loaded what an interrupted sync archived: its findings are reported too.
            report.fetches.load.merge(opened.report)
    return SyncOutcome(code, [*report.lines(), *sync_summary(report.fetches)], [])
