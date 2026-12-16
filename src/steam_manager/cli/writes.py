"""The commands that change the account's lists on Steam: its wishlist, follows and ignores."""

import asyncio
from typing import TYPE_CHECKING

# cyclopts reads the annotations of a command.
lazy from collections.abc import Sequence
lazy from pathlib import Path

from cyclopts import App

from steam_manager.actions.writes import keep_ranking, ranking_plan, run_write
from steam_manager.cli.common import asked, fail, organizing, printed, refusing
from steam_manager.cli.output import stderr_progress
from steam_manager.organize.common import UserDataError
from steam_manager.profiles import Ranking, read_settings
from steam_manager.ranking import last_ranking, order_before, plan_ranking
from steam_manager.steam.store import appid_from
from steam_manager.steam.writes import IgnoreReason
from steam_manager.writes import Write, WriteAction, plan_write

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["register"]


def _ranking(kept: Ranking | None, by: str | None, keep: str | None) -> Ranking:
    """
    Read the ranking asked, each part left out being the profile's own.

    :param kept: The profile's ranking, if it keeps one.
    :param by: The order given, if any.
    :param keep: The ranks to keep given, if any.
    :return: The ranking.
    :raise UserDataError: When there is no order.
    """
    if by is None:
        if kept is None:
            message = (
                'the profile keeps no ranking yet: give its order with --by, such as --by "name"'
            )
            raise UserDataError(message)
        by = kept.by
    if keep is None:
        keep = kept.keep if kept else ""
    return Ranking(by=by.strip(), keep=keep.strip())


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
        return self._send(opened.folder, write, appids, yes=yes)

    def _send(
        self,
        folder: Path,
        write: Write,
        appids: Sequence[int],
        *,
        yes: bool,
        ranking: Ranking | None = None,
    ) -> int:
        """
        Send a write once the user agrees to its preview.

        :param folder: The profile's folder.
        :param write: The write.
        :param appids: The apps; for a ranking, the wishlist's whole new order.
        :param yes: Whether ``--yes`` was given.
        :param ranking: The ranking that gave the order, which the profile then keeps.
        :return: The exit code.
        """
        agreed = asked("Go ahead? [y/N] ", yes=yes)
        if agreed is None:
            return fail(f"{write.action} changes the account on Steam; confirm with --yes")
        if not agreed:
            print("Nothing was sent.")
            return 0
        if ranking is not None:
            keep_ranking(folder, ranking)
        progress = stderr_progress(self._context)
        return printed(
            asyncio.run(run_write(self._context, folder, write, appids, progress=progress))
        )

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
    def rank(
        self,
        *,
        by: str | None = None,
        keep: str | None = None,
        undo: bool = False,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Put the account's Steam wishlist in a new order, after showing the new ranks.

        Without ``--by`` or ``--keep``, the profile's last ranking says.

        :param by: The order, as an SQL ORDER BY over the columns of the ``v_wishlist`` report,
            such as ``"wilson_score DESC"``.
        :param keep: The ranks whose apps stay where they are, such as ``1-20,101-150``; empty for
            none.
        :param undo: Put back the order from before the last ranking instead.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or Steam refused the order.
        :raise UserDataError: When no order is given and none was kept, or the options disagree.
        """
        if undo and (by is not None or keep is not None):
            message = "--undo puts an old order back, so it takes no --by or --keep"
            raise UserDataError(message)
        ranking: Ranking | None = None
        with organizing(self._context, profile) as opened:
            if undo:
                plan = plan_ranking(opened.engine, order_before(opened.engine))
                heading = (
                    "Put back the wishlist's order from before the ranking of "
                    f"{last_ranking(opened.engine)} UTC."
                )
            else:
                ranking = _ranking(read_settings(opened.folder).ranking, by, keep)
                plan = ranking_plan(opened.engine, ranking)
                keeping = f", keeping ranks {ranking.keep}" if ranking.keep else ""
                heading = f"Rank the wishlist by {ranking.by}{keeping}."
        print("\n".join([heading, *plan.lines()]))
        if not plan.sent:
            return 0
        appids = [app.appid for app in plan.apps]
        write = Write(WriteAction.WISHLIST_RANK)
        return self._send(opened.folder, write, appids, yes=yes, ranking=ranking)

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
    wishlist.command(commands.rank)
    app.command(wishlist)
    app.command(commands.follow)
    app.command(commands.unfollow)
    app.command(commands.ignore)
    app.command(commands.unignore)
