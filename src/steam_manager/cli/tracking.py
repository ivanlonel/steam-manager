"""The ``tracking`` commands: give apps a tracking status, and customize the statuses."""

from typing import TYPE_CHECKING
lazy from collections.abc import Sequence  # cyclopts reads the annotations of a command
lazy from pathlib import Path

from cyclopts import App

from steam_manager.cli.common import (
    app_count,
    organizing,
    refusing,
    replace_after_asking,
    report_unknown,
)
from steam_manager.organize import statuses
from steam_manager.steam.store import appid_from

if TYPE_CHECKING:
    from steam_manager.cli.common import Context
    from steam_manager.organize.common import Changes

__all__ = ["register"]

_NOT_FETCHED = "(not fetched yet)"
_NONE = "No app has a tracking status yet."


def _summary(found: Changes) -> str:
    """
    Say what importing a file would change.

    :param found: The changes.
    :return: The sentence.
    """
    created = f"; it creates the statuses: {', '.join(found.created)}" if found.created else ""
    return (
        f"The file gives {app_count(found.added)} a status, changes {found.changed}"
        f" and clears {found.removed}{created}."
    )


class _Tracking:
    """The ``tracking`` commands, as methods that share their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    @refusing
    def give(self, status: str, apps: Sequence[str], *, profile: str | None = None) -> int:
        """
        Give apps a tracking status, dated today where it changes.

        :param status: The status, such as ``playing``.
        :param apps: The apps, each by appid or store URL. One no sync has fetched yet is
            fetched by the next.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        appids = [appid_from(app) for app in apps]
        with organizing(self._context, profile) as opened:
            changed, had = statuses.give(opened.engine, status, appids, self._context.today())
            already = f"; {app_count(had)} had it already" if had else ""
            print(f"Gave {status} to {app_count(changed)}{already}.")
            report_unknown(opened.engine, appids)
        return 0

    @refusing
    def clear(self, apps: Sequence[str], *, profile: str | None = None) -> int:
        """
        Take apps' tracking status away.

        :param apps: The apps, each by appid or store URL.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        appids = [appid_from(app) for app in apps]
        with organizing(self._context, profile) as opened:
            cleared = statuses.clear(opened.engine, appids)
        print(f"Cleared the status of {app_count(cleared)}.")
        return 0

    @refusing
    def show(self, status: str | None = None, *, profile: str | None = None) -> int:
        """
        List the apps with a tracking status: appid, status, the day it changed, and name.

        :param status: Only the apps with this status; every tracked app when left out.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            found = statuses.tracked(opened.engine, status)
        if not found:
            print(
                f"No app has the status {status}."
                if status
                else "No app has a tracking status yet."
            )
            return 0
        wide = max(len(str(app.appid)) for app in found)
        named = max(len(app.status) for app in found)
        for app in found:
            name = app.name or _NOT_FETCHED
            print(f"{app.appid:<{wide}}  {app.status:<{named}}  {app.changed}  {name}")
        return 0

    @refusing
    def import_(self, file: Path, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Replace every app's tracking status with a CSV file's, after saying what changes.

        The file needs the columns ``appid`` and ``tracking_status``, as an export of
        ``v_tracked`` or ``tracked_app`` has them; other columns are ignored. An app the file
        leaves out loses its status, and a status it names that doesn't exist is created.

        :param file: The CSV file, UTF-8, separated by commas, semicolons or tabs.
        :param yes: Replace without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        wanted = statuses.read_import(file)
        with organizing(self._context, profile) as opened:
            found = statuses.changes(opened.engine, wanted)
            return replace_after_asking(
                found,
                summary=_summary(found),
                replaced="the tracking statuses",
                kept="the tracking statuses",
                refusal="importing replaces every tracking status; confirm with --yes",
                replace=lambda: statuses.replace(opened.engine, wanted, self._context.today()),
                yes=yes,
            )

    @refusing
    def statuses(self, *, profile: str | None = None) -> int:
        """
        List the tracking statuses in order, each with how many apps have it.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            found = statuses.listed(opened.engine)
        wide = max((len(name) for name, _ in found), default=0)
        for name, count in found:
            print(f"{name:<{wide}}  {count}")
        return 0

    @refusing
    def add_status(self, name: str, *, profile: str | None = None) -> int:
        """
        Add a tracking status, after the others.

        :param name: Its name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            added = statuses.add(opened.engine, name)
        print(f"Added the status {added}.")
        return 0

    @refusing
    def rename_status(self, name: str, new: str, *, profile: str | None = None) -> int:
        """
        Rename a tracking status, on every app that has it too.

        :param name: The status.
        :param new: Its new name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            renamed = statuses.rename(opened.engine, name, new)
        print(f"Renamed {name} to {renamed}.")
        return 0

    @refusing
    def remove_status(
        self, name: str, *, to: str | None = None, profile: str | None = None
    ) -> int:
        """
        Remove a tracking status. One that apps have is removed only by moving them with --to.

        :param name: The status.
        :param to: The status to move its apps to, dated today.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            moved = statuses.remove(opened.engine, name, to=to, today=self._context.today())
        moving = f"Moved {app_count(moved)} to {to} and removed" if to else "Removed"
        print(f"{moving} the status {name}.")
        return 0


def register(app: App, context: Context) -> None:
    """
    Add the ``tracking`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    commands = _Tracking(context)
    tracking = App(
        name="tracking", help="Give apps a tracking status, and customize the statuses."
    )
    tracking.command(commands.give, name="set")
    tracking.command(commands.clear)
    tracking.command(commands.show)
    tracking.command(commands.import_, name="import")
    tracking.command(commands.statuses)
    tracking.command(commands.add_status)
    tracking.command(commands.rename_status)
    tracking.command(commands.remove_status)
    app.command(tracking)
