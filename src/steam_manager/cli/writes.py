"""The commands that change the account's lists on Steam: its wishlist, follows and ignores."""

import asyncio
from typing import TYPE_CHECKING

# cyclopts reads the annotations of a command.
lazy from collections.abc import Sequence

from cyclopts import App

from steam_manager.actions.writes import run_write
from steam_manager.cli.common import asked, fail, organizing, printed, refusing
from steam_manager.cli.output import stderr_progress
from steam_manager.steam.store import appid_from
from steam_manager.steam.writes import IgnoreReason
from steam_manager.writes import Write, WriteAction, plan_write

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["register"]


class _Writes:
    """The commands that change the account on Steam, as methods that share their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    def _write(self, write: Write, apps: Sequence[str], *, yes: bool, profile: str | None) -> int:
        """
        Show what a write would change, ask, then send it.

        :param write: The write.
        :param apps: The apps, each by appid or store URL.
        :param yes: Whether ``--yes`` was given.
        :param profile: The profile's SteamID, or ``None`` for the only one.
        :return: The exit code.
        """
        appids = [appid_from(app) for app in apps]
        with organizing(self._context, profile) as opened:
            plan = plan_write(opened.engine, write, appids)
        print("\n".join(plan.lines()))
        if not plan.changing:
            return 0
        agreed = asked("Go ahead? [y/N] ", yes=yes)
        if agreed is None:
            return fail(f"{write.action} changes the account on Steam; confirm with --yes")
        if not agreed:
            print("Nothing was sent.")
            return 0
        outcome = asyncio.run(
            run_write(
                self._context,
                opened.folder,
                write,
                appids,
                progress=stderr_progress(self._context),
            )
        )
        return printed(outcome)

    @refusing
    def add(self, apps: Sequence[str], *, yes: bool = False, profile: str | None = None) -> int:
        """
        Put apps on the account's Steam wishlist, after showing what would change.

        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        return self._write(Write(WriteAction.WISHLIST_ADD), apps, yes=yes, profile=profile)

    @refusing
    def remove(self, apps: Sequence[str], *, yes: bool = False, profile: str | None = None) -> int:
        """
        Take apps off the account's Steam wishlist, after showing what it would lose.

        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        return self._write(Write(WriteAction.WISHLIST_REMOVE), apps, yes=yes, profile=profile)

    @refusing
    def follow(self, apps: Sequence[str], *, yes: bool = False, profile: str | None = None) -> int:
        """
        Follow apps on Steam, after showing what would change.

        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        return self._write(Write(WriteAction.FOLLOW), apps, yes=yes, profile=profile)

    @refusing
    def unfollow(
        self, apps: Sequence[str], *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Stop following apps on Steam, after showing what would change.

        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        return self._write(Write(WriteAction.UNFOLLOW), apps, yes=yes, profile=profile)

    @refusing
    def ignore(
        self,
        apps: Sequence[str],
        *,
        owned_elsewhere: bool = False,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Ignore apps in the Steam store, after showing what would change.

        :param apps: The apps, each by appid or store URL.
        :param owned_elsewhere: Say they are played on another platform, rather than that they
            don't interest you.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        reason = IgnoreReason.OWNED_ELSEWHERE if owned_elsewhere else IgnoreReason.NOT_INTERESTED
        return self._write(Write(WriteAction.IGNORE, reason), apps, yes=yes, profile=profile)

    @refusing
    def unignore(
        self, apps: Sequence[str], *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Stop ignoring apps in the Steam store, after showing what would change.

        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        return self._write(Write(WriteAction.UNIGNORE), apps, yes=yes, profile=profile)


def register(app: App, context: Context) -> None:
    """
    Add the ``wishlist`` commands, ``follow``, ``ignore`` and their opposites.

    :param app: The command line.
    :param context: What they run with.
    """
    commands = _Writes(context)
    wishlist = App(name="wishlist", help="Change the account's wishlist on Steam.")
    wishlist.command(commands.add)
    wishlist.command(commands.remove)
    app.command(wishlist)
    app.command(commands.follow)
    app.command(commands.unfollow)
    app.command(commands.ignore)
    app.command(commands.unignore)
