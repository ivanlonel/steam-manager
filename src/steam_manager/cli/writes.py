"""The commands that change the account on Steam: its wishlist, follows, ignores and tags."""

import asyncio
from typing import TYPE_CHECKING, Literal

# cyclopts reads the annotations of a command.
lazy from collections.abc import Sequence
lazy from pathlib import Path

from cyclopts import App

from steam_manager.actions.writes import (
    MATCH,
    asked_ranking,
    keep_ranking,
    match_category,
    ranking_plan,
    run_category_change,
    run_write,
)
from steam_manager.browse.grid import filtered_appids, grid_presets
from steam_manager.cli.common import asked, fail, organizing, printed, refusing
from steam_manager.cli.output import stderr_progress
from steam_manager.organize.common import UserDataError
from steam_manager.presets import Ranking, find_preset
from steam_manager.profiles import read_settings
from steam_manager.ranking import last_ranking, order_before, plan_ranking
from steam_manager.steam.store import appid_from
from steam_manager.steam.writes import IgnoreReason
from steam_manager.wishlist_categories import change_of
from steam_manager.writes import Write, WriteAction, plan_write

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from steam_manager.actions.context import Context
    from steam_manager.actions.sync import SyncOutcome
    from steam_manager.sync import Progress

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
        left_out = set(plan.without_tag)  # the run would read the store page of each one
        appids = [appid for appid in appids if appid not in left_out]
        return self._send(opened.folder, [(plan.write, appids)], yes=yes)

    def _send(
        self,
        folder: Path,
        writes: Sequence[tuple[Write, Sequence[int]]],
        *,
        yes: bool,
        ranking: Ranking | None = None,
        what: str = "",
    ) -> int:
        """
        Send writes once the user agrees to their preview.

        :param folder: The profile's folder.
        :param writes: Each write and its apps; for a ranking, the wishlist's whole new order.
        :param yes: Whether ``--yes`` was given.
        :param ranking: The ranking that gave the order, which the profile then keeps.
        :param what: What errors call the changes; the first one's when empty.
        :return: The exit code.
        """

        async def send(progress: Progress) -> SyncOutcome:
            if ranking is not None:
                keep_ranking(folder, ranking)
            return await run_write(self._context, folder, writes, progress=progress, what=what)

        return self._ask(what or writes[0][0].action, send, yes=yes)

    def _change(self, name: str, *, to: str | bool, yes: bool, profile: str | None) -> int:
        """
        Show what becomes of a wishlist category, ask, then send it.

        :param name: The category's name.
        :param to: Its new name, or whether its notifications are to be on.
        :param yes: Whether ``--yes`` was given.
        :param profile: The profile's SteamID, or ``None`` for the only one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            change = change_of(opened.engine, name, to=to)
        print("\n".join(change.lines()))
        if not change.needed:
            return 0

        async def send(progress: Progress) -> SyncOutcome:
            return await run_category_change(
                self._context, opened.folder, change, progress=progress
            )

        return self._ask(change.action, send, yes=yes)

    def _ask(
        self,
        action: str,
        send: Callable[[Progress], Coroutine[None, None, SyncOutcome]],
        *,
        yes: bool,
    ) -> int:
        """
        Ask about the preview just shown, and send the change on a yes.

        :param action: The change, for the error without a terminal to name.
        :param send: Sends it.
        :param yes: Whether ``--yes`` was given.
        :return: The exit code.
        """
        agreed = asked("Go ahead? [y/N] ", yes=yes)
        if agreed is None:
            return fail(f"{action} changes the account on Steam; confirm with --yes")
        if not agreed:
            print("Nothing was sent.")
            return 0
        return printed(asyncio.run(send(stderr_progress(self._context))))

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
    def rank(  # pylint: disable=too-many-locals  # its options, then the ranking they ask for
        self,
        *,
        by: str | None = None,
        keep: str | None = None,
        preset: str | None = None,
        undo: bool = False,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Put the account's Steam wishlist in a new order, after showing the new ranks.

        Without ``--by``, ``--keep`` or ``--preset``, the profile's last ranking says.

        :param by: The order, as an SQL ORDER BY over the columns of the ``v_wishlist`` report,
            such as ``"wilson_score DESC"``.
        :param keep: The ranks whose apps stay where they are, such as ``1-20,101-150``; empty for
            none.
        :param preset: A ranking the browser kept under a name, whatever the case, in place of
            ``--by`` and ``--keep``.
        :param undo: Put back the order from before the last ranking instead.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or Steam refused the order.
        :raise UserDataError: When no order is given and none was kept, the options disagree, or
            no ranking has the preset's name.
        """
        if preset is not None and (by is not None or keep is not None or undo):
            message = "--preset names a whole ranking, so it takes no --by, --keep or --undo"
            raise UserDataError(message)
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
                settings = read_settings(opened.folder)
                ranking = (
                    asked_ranking(settings.ranking, by, keep)
                    if preset is None
                    else find_preset(
                        settings.ranking_presets.get("v_wishlist") or {},
                        preset,
                        report="v_wishlist",
                        what="ranking",
                    )[1]
                )
                if ranking is None:
                    message = (
                        "the profile keeps no ranking yet: give its order with --by, "
                        'such as --by "name"'
                    )
                    raise UserDataError(message)
                plan = ranking_plan(opened.engine, ranking)
                keeping = f", keeping ranks {ranking.keep}" if ranking.keep else ""
                heading = f"Rank the wishlist by {ranking.by}{keeping}."
        print("\n".join([heading, *plan.lines()]))
        if not plan.sent:
            return 0
        appids = [app.appid for app in plan.apps]
        writes = [(Write(WriteAction.WISHLIST_RANK), appids)]
        return self._send(opened.folder, writes, yes=yes, ranking=ranking)

    @refusing
    def category_add(
        self,
        name: str,
        apps: Sequence[str],
        *,
        create: bool = False,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Put wishlisted apps in a category of the wishlist, after showing what would change.

        :param name: The category's name, whatever the case.
        :param apps: The apps, each by appid or store URL; one off the wishlist is left out.
        :param create: Create the category when the wishlist has none of that name. Steam can
            rename one but not delete it.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        write = Write(WriteAction.CATEGORY_ADD, category=name, create=create)
        return self._write(write, apps, yes=yes, profile=profile)

    @refusing
    def category_remove(
        self, name: str, apps: Sequence[str], *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Take apps out of a category of the wishlist, after showing what would change.

        They stay on the wishlist.

        :param name: The category's name, whatever the case.
        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        write = Write(WriteAction.CATEGORY_REMOVE, category=name)
        return self._write(write, apps, yes=yes, profile=profile)

    @refusing
    def category_match(
        self,
        name: str,
        *,
        where: str | None = None,
        preset: str | None = None,
        create: bool = False,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Make a category of the wishlist hold exactly the apps a filter keeps.

        It shows what would go in and what would come out, as of the last sync.

        :param name: The category's name, whatever the case.
        :param where: The filter, as an SQL condition over the columns of the ``v_wishlist``
            report, such as ``"wilson_score >= 90"``; empty for the whole wishlist.
        :param preset: A preset of the ``v_wishlist`` grid, whatever the case, whose filter
            to take in place of ``--where``.
        :param create: Create the category when the wishlist has none of that name. Steam can
            rename one but not delete it.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        :raise UserDataError: When the filter is given both ways, or neither; when the grid has no
            preset of that name; or when the wishlist has no such category and none is to be
            created.
        :raise steam_manager.profiles.SettingsError: When the profile's settings can't be read for
            its presets.
        :raise steam_manager.browse.sql.QueryError: When the filter is refused.
        """
        if (where is None) == (preset is None):
            message = "give the filter with either --where or --preset"
            raise UserDataError(message)
        with organizing(self._context, profile) as opened:
            if preset is not None:
                presets = grid_presets(read_settings(opened.folder), "v_wishlist")
                where = find_preset(presets, preset, report="v_wishlist")[1].where
            # Never None here: the check above leaves one of the two.
            appids = filtered_appids(opened.engine, "v_wishlist", where=where or "", strict=True)
            plans = match_category(opened.engine, name, appids, create=create)
        print("\n".join(line for plan in plans for line in plan.lines()))
        if not plans[0].changing:
            return 0
        # The apps shown, and no other that the filter would keep by then.
        writes = [(plan.write, [each.appid for each in plan.changing]) for plan in plans]
        return self._send(opened.folder, writes, yes=yes, what=MATCH)

    @refusing
    def category_rename(
        self, name: str, new: str, *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Give a category of the wishlist another name.

        :param name: The category's name, whatever the case.
        :param new: Its new name, which no other category has.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when it couldn't be sent, or Steam refused it.
        """
        return self._change(name, to=new, yes=yes, profile=profile)

    @refusing
    def category_notify(
        self,
        name: str,
        state: Literal["on", "off"],
        *,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Turn Steam's notifications about a wishlist category's apps on or off.

        :param name: The category's name, whatever the case.
        :param state: Whether they are to be on.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when it couldn't be sent, or Steam refused it.
        """
        return self._change(name, to=state == "on", yes=yes, profile=profile)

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

    @refusing
    def tag_add(
        self,
        name: str,
        apps: Sequence[str],
        *,
        create: bool = False,
        yes: bool = False,
        profile: str | None = None,
    ) -> int:
        """
        Apply a tag to apps on Steam, after showing what would change.

        A tag is a public vote: Steam counts it in the tags everyone sees on the app.

        :param name: The tag's name, whatever the case.
        :param apps: The apps, each by appid or store URL.
        :param create: Apply the tag even when Steam lists none of that name, which may add it for
            everyone to see.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        write = Write(WriteAction.TAG_ADD, tag=name, create=create)
        return self._write(write, apps, yes=yes, profile=profile)

    @refusing
    def tag_remove(
        self, name: str, apps: Sequence[str], *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Withdraw a tag you applied to apps on Steam, after showing what would change.

        :param name: The tag's name, whatever the case.
        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        write = Write(WriteAction.TAG_REMOVE, tag=name)
        return self._write(write, apps, yes=yes, profile=profile)

    @refusing
    def tag_report(
        self, name: str, apps: Sequence[str], *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Report a tag as wrong for apps on Steam, after showing what would change.

        A report is a public vote: Steam counts it against the tag everyone sees on the app.

        :param name: The tag's name, whatever the case.
        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        write = Write(WriteAction.TAG_REPORT, tag=name)
        return self._write(write, apps, yes=yes, profile=profile)

    @refusing
    def tag_unreport(
        self, name: str, apps: Sequence[str], *, yes: bool = False, profile: str | None = None
    ) -> int:
        """
        Take back your report of a tag on apps, after showing what would change.

        :param name: The tag's name, whatever the case.
        :param apps: The apps, each by appid or store URL.
        :param yes: Send without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when nothing could be sent, or an app failed.
        """
        return self._write(
            Write(WriteAction.TAG_UNREPORT, tag=name), apps, yes=yes, profile=profile
        )


def register(app: App, context: Context) -> None:
    """
    Add the ``wishlist`` and ``tag`` commands, ``follow``, ``ignore`` and their opposites.

    :param app: The command line.
    :param context: What they run with.
    """
    commands = _Writes(context)
    wishlist = App(name="wishlist", help="Change the account's wishlist on Steam.")
    wishlist.command(commands.add)
    wishlist.command(commands.remove)
    wishlist.command(commands.rank)
    category = App(name="category", help="Sort the wishlist into Steam's wishlist categories.")
    category.command(commands.category_add, name="add")
    category.command(commands.category_remove, name="remove")
    category.command(commands.category_match, name="match")
    category.command(commands.category_rename, name="rename")
    category.command(commands.category_notify, name="notify")
    wishlist.command(category)
    app.command(wishlist)
    app.command(commands.follow)
    app.command(commands.unfollow)
    app.command(commands.ignore)
    app.command(commands.unignore)
    tag = App(name="tag", help="Apply tags to apps on Steam, report them, or take either back.")
    tag.command(commands.tag_add, name="add")
    tag.command(commands.tag_remove, name="remove")
    tag.command(commands.tag_report, name="report")
    tag.command(commands.tag_unreport, name="unreport")
    app.command(tag)
