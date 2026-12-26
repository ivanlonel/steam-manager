"""A Steam write as its command and the web server run it, and what a ranking or a match sends."""

from dataclasses import replace
from typing import TYPE_CHECKING, Final

# The docs read the annotations of run_write.
lazy from collections.abc import Sequence
lazy from pathlib import Path

from steam_manager.actions.summaries import sync_summary
from steam_manager.actions.sync import SyncOutcome, access
from steam_manager.browse.grid import sorted_appids
from steam_manager.presets import Ranking
from steam_manager.profiles import open_profile, read_settings, save_settings
from steam_manager.ranking import RankPlan, keep_places, kept_ranks, plan_ranking
from steam_manager.steam.signin import SignInError
from steam_manager.sync import SyncReport, showing
from steam_manager.wishlist_categories import find_category
from steam_manager.writes import (
    Write,
    WriteAction,
    apply_category_change,
    apply_write,
    plan_write,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from sqlalchemy import Engine

    from steam_manager.actions.context import Context
    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import Progress
    from steam_manager.transport import Transport
    from steam_manager.wishlist_categories import CategoryChange
    from steam_manager.writes import WritePlan

__all__ = [
    "MATCH",
    "asked_ranking",
    "keep_ranking",
    "match_category",
    "ranking_plan",
    "run_category_change",
    "run_write",
]

MATCH: Final = "category match"
"""What errors call a match: it can have one half, which alone would name another change."""


def asked_ranking(kept: Ranking | None, by: str | None, keep: str | None) -> Ranking | None:
    """
    Read the ranking asked, each part left out being the profile's own.

    :param kept: The profile's ranking, if it keeps one.
    :param by: The order given, if any.
    :param keep: The ranks to keep given, if any.
    :return: The ranking, or ``None`` when neither gives an order.
    """
    if by is None:
        if kept is None:
            return None
        by = kept.by
    if keep is None:
        keep = kept.keep if kept else ""
    return Ranking(by=by.strip(), keep=keep.strip())


def ranking_plan(engine: Engine, ranking: Ranking) -> RankPlan:
    """
    Work out what a ranking would change on the wishlist, as the last sync left it.

    :param engine: The profile database, which is only read.
    :param ranking: The sort, over the columns of the wishlist's report, and the ranks to keep;
        apps it leaves equal stay in the order they have.
    :return: Every app with its new rank.
    :raise steam_manager.browse.sql.QueryError: When the sort is empty, or SQLite refuses it.
    :raise UserDataError: When the ranks to keep can't be read, or there is no wishlist.
    """
    kept = kept_ranks(ranking.keep)
    wanted = sorted_appids(engine, "v_wishlist", order=ranking.by, ties="original_sort_order")
    return plan_ranking(engine, keep_places(engine, wanted, kept))


def keep_ranking(folder: Path, ranking: Ranking) -> None:
    """
    Keep a ranking in the profile's settings, for the next one to start from.

    :param folder: The profile's folder.
    :param ranking: The ranking, which the user agreed to send.
    :raise SettingsError: When the profile's settings can't be read or saved.
    """
    settings = read_settings(folder)
    if settings.ranking != ranking:
        save_settings(folder, settings.model_copy(update={"ranking": ranking}))


def match_category(
    engine: Engine, category: str, appids: Iterable[int], *, create: bool = False
) -> list[WritePlan]:
    """
    Work out what makes a wishlist category hold exactly some apps, as the last sync left it.

    :param engine: The profile database, which is only read.
    :param category: The category's name.
    :param appids: The apps it is to hold.
    :param create: Whether to create it when the wishlist has none of that name, for good.
    :return: The apps to put in it, then those to take out: each half that changes something, or
        the first alone when neither does. The first one says which apps aren't on the wishlist.
    :raise UserDataError: When the wishlist has no such category and none is to be created, or no
        signed-in sync has fetched them.
    """
    wanted = dict.fromkeys(appids)
    putting = Write(WriteAction.CATEGORY_ADD, category=category, create=create)
    put_in = plan_write(engine, putting, wanted)
    found = find_category(engine, put_in.write.category)
    extra = sorted(found.apps - wanted.keys()) if found else []
    if not extra:
        return [put_in]
    take_out = plan_write(engine, replace(put_in.write, action=WriteAction.CATEGORY_REMOVE), extra)
    if put_in.changing:
        return [put_in, take_out]
    off, empties = put_in.off_wishlist, not put_in.unchanged
    return [replace(take_out, off_wishlist=off, empties=empties)]


async def _signed_in(
    context: Context,
    folder: Path,
    what: str,
    send: Callable[[OpenProfile, Transport, str], Awaitable[tuple[bool, list[str], SyncReport]]],
    *,
    progress: Progress,
) -> SyncOutcome:
    """
    Change the account on Steam with the profile's sign-in.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param what: The change, for a missing sign-in to name.
    :param send: Sends the change, given the open profile, the transport and the access token.
        It returns whether all went well, what it did, and what its fetches did.
    :param progress: Shows the sign-in's renewal and the profile's opening.
    :return: What the run ended with.
    """
    async with context.connect() as transport:
        found = await access(context, transport, folder, progress)
        if found.token is None:
            # Signing in helps when there is no sign-in, or Steam ended it; no other failure.
            why = found.refused
            parts = [str(why)] if why else []
            if why is None or isinstance(why, SignInError):
                parts.append("run steam-manager signin")
            return SyncOutcome(1, [], [f"error: {what} needs a sign-in: {'; '.join(parts)}"])
        with open_profile(folder, opening=lambda: showing(progress, "opening", None)) as opened:
            complete, lines, fetches = await send(opened, transport, found.token)
            # Opening loaded what an interrupted sync archived: its findings are reported too,
            # but another list's answers don't change the code.
            fetches.load.merge(opened.report)
            fetches.fetched.update(found.fetched)
    return SyncOutcome(0 if complete else 1, [*lines, *sync_summary(fetches)], [])


async def run_write(
    context: Context,
    folder: Path,
    writes: Sequence[tuple[Write, Sequence[int]]],
    *,
    progress: Progress,
    what: str = "",
) -> SyncOutcome:
    """
    Change the account's lists on Steam, printing nothing: the outcome says it all.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param writes: The changes, which the user agreed to, one after the other, each with the
        apps to change; for a ranking, the wishlist's whole new order.
    :param progress: Shows the parts as they run.
    :param what: What a missing sign-in's error calls the changes; the first one's when empty.
    :return: What the run ended with: code 1 when the profile has no sign-in that can serve, which
        sends nothing, when an app failed or wasn't sent, or when the list couldn't be fetched.
    :raise SettingsError: When the profile's settings can't be read.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's files.
    :raise sqlalchemy.exc.DatabaseError: When the profile's archive or database isn't SQLite.
    :raise DatabaseVersionError: When a newer release migrated the profile's database.
    :raise ArchiveVersionError: When a newer release wrote the profile's archive.
    :raise ArchiveLayoutError: When the profile's archive holds tables an archive doesn't.
    """

    async def send(
        opened: OpenProfile, transport: Transport, token: str
    ) -> tuple[bool, list[str], SyncReport]:
        complete, fetches = True, SyncReport()
        lines: list[str] = []
        for write, appids in writes:
            report = await apply_write(
                opened, transport, token, write, appids, now=context.now, progress=progress
            )
            complete = complete and report.complete
            lines += report.lines()
            fetches.merge(report.fetches)
        return complete, lines, fetches

    asked = what or writes[0][0].action
    return await _signed_in(context, folder, asked, send, progress=progress)


async def run_category_change(
    context: Context, folder: Path, change: CategoryChange, *, progress: Progress
) -> SyncOutcome:
    """
    Rename a wishlist category on Steam, or turn its notifications on or off, printing nothing.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param change: The change, which the user agreed to.
    :param progress: Shows the parts as they run.
    :return: What the run ended with: code 1 when the profile has no sign-in that can serve, which
        sends nothing, when Steam didn't make the change, or when the wishlist couldn't be fetched
        after it.
    :raise SettingsError: When the profile's settings can't be read.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's files.
    :raise sqlalchemy.exc.DatabaseError: When the profile's archive or database isn't SQLite.
    :raise DatabaseVersionError: When a newer release migrated the profile's database.
    :raise ArchiveVersionError: When a newer release wrote the profile's archive.
    :raise ArchiveLayoutError: When the profile's archive holds tables an archive doesn't.
    """

    async def send(
        opened: OpenProfile, transport: Transport, token: str
    ) -> tuple[bool, list[str], SyncReport]:
        why, fetches = await apply_category_change(
            opened, transport, token, change, now=context.now, progress=progress
        )
        line = change.done() if why is None else f"Failed: {why}"
        return why is None and not fetches.unread, [line], fetches

    return await _signed_in(context, folder, change.action, send, progress=progress)
