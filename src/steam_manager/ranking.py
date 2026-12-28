"""
Work out a new order for the wishlist, and the one an undo puts back; nothing here asks Steam.

A rank is an app's place, from 1, as the store's wishlist page counts it. Steam keeps a number for
each app instead, its priority, which may skip some and is missing for an unranked app. A ranking
numbers the whole wishlist by place, as the page does after a drag.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Final, NamedTuple

from sqlalchemy import and_, func, not_, or_, select

from steam_manager.answers import Kind
from steam_manager.db.app_names import app_name
from steam_manager.db.reports.wishlist import rank_order
from steam_manager.db.schema.account import WishlistItem
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.user_tables import SteamWrite
from steam_manager.organize.common import NOT_FETCHED, UserDataError
from steam_manager.sync import last_write

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from sqlalchemy import Connection, Engine, Row

    type _Item = Row[int, int | None, str | None, str | None]

__all__ = [
    "RANK_ACTION",
    "RankPlan",
    "Ranked",
    "keep_places",
    "kept_ranks",
    "last_ranking",
    "order_before",
    "plan_ranking",
]

RANK_ACTION: Final = "wishlist rank"
"""What the write log calls a ranking."""
_SHOWN: Final = 10
"""How many apps a preview names."""
_RANGE: Final = re.compile(r"([0-9]{1,9})(?:\s*-\s*([0-9]{1,9}))?")
"""A range of ranks such as ``1-20``, or one rank."""


class Ranked(NamedTuple):
    """An app of the wishlist with its new rank."""

    appid: int
    """The app."""
    name: str | None
    """Its name, or ``None`` when no sync has fetched it yet."""
    rank: int
    """Its new rank, which is also the number to send."""
    now: int
    """Its rank now."""
    priority: int | None
    """The number Steam keeps for it, or ``None`` for an unranked app."""


@dataclass(frozen=True, slots=True)
class RankPlan:
    """What a ranking would change, as the database has the wishlist."""

    apps: list[Ranked]
    """The whole wishlist, in its new order."""

    @property
    def moved(self) -> list[Ranked]:
        """The apps whose rank changes."""
        return [app for app in self.apps if app.rank != app.now]

    @property
    def sent(self) -> list[Ranked]:
        """The apps whose number changes, so the ones to send: one can keep its rank."""
        return [app for app in self.apps if app.rank != app.priority]

    def lines(self, *, named: int = _SHOWN) -> list[str]:
        """
        Tell the preview, for the user to agree to.

        :param named: How many of the apps that change rank to name; 0 leaves them to a table.
        :return: How many apps change rank, the first of them with both ranks, how many more, and
            how many others are only renumbered; or one line when nothing would change.
        """
        moved, sent = self.moved, self.sent
        if not sent:
            return ["Nothing to change: at the last sync, the wishlist was in this order already."]
        lines = ["As of the last sync, no app changes rank."]
        if moved:
            count = f"{len(moved)} of {len(self.apps)} apps"
            lines = [f"As of the last sync, {count} change rank{':' if named else '.'}"]
            lines += [
                f"  {app.rank}. {app.appid} {app.name or NOT_FETCHED}, now {app.now}"
                for app in moved[:named]
            ]
        if 0 < named < len(moved):
            lines.append(f"  ...and {len(moved) - named} more")
        if still := sum(app.rank == app.now for app in sent):
            others = (
                "other keeps its rank but is" if still == 1 else "others keep their rank but are"
            )
            lines.append(
                f"{still} {others} renumbered, as Steam's numbers skip some or are missing."
            )
        return [*lines, "The write log keeps the old order, which an undo puts back."]


def kept_ranks(text: str) -> list[range]:
    """
    Read the ranks whose apps stay where they are.

    :param text: Ranges and single ranks separated by commas, such as ``1-20,101-150``; empty for
        none.
    :return: The ranges, which may overlap.
    :raise UserDataError: When a part isn't a range, ends before it starts, or starts below 1.
    """
    kept = []
    for part in filter(None, map(str.strip, text.split(","))):
        found = _RANGE.fullmatch(part)
        first = int(found[1]) if found else 0
        last = int(found[2] or first) if found else 0
        if not 1 <= first <= last:
            message = (
                f'"{part[: _SHOWN * 2]}" isn\'t a range of ranks: write them from 1, '
                "such as 1-20,101-150"
            )
            raise UserDataError(message)
        kept.append(range(first, last + 1))
    return kept


def _wishlist(connection: Connection) -> list[_Item]:
    """
    Read the wishlist as the last sync left it.

    :param connection: The profile database.
    :return: Each app's appid, priority, date added and name, by rank.
    :raise UserDataError: When there is none.
    """
    query = (
        select(
            WishlistItem.appid,
            WishlistItem.priority,
            WishlistItem.date_added,
            app_name(App.name, WishlistItem.appid).label("name"),
        )
        .join(App, App.appid == WishlistItem.appid)
        .order_by(*rank_order(WishlistItem))
    )
    if not (found := list(connection.execute(query))):
        message = "there is no wishlist to rank yet"
        raise UserDataError(message, advice="run steam-manager sync wishlist")
    return found


def _check_current(connection: Connection) -> None:
    """
    Refuse a wishlist that a Steam write may have changed since it was fetched.

    A run fetches the list again at its end. Cut off before, or without an answer, it leaves the
    old one here: ranks to keep would be read off it, and an undo would put back the wrong order.

    :param connection: The profile database.
    :raise UserDataError: When the write log's last change of the wishlist isn't in it yet.
    """
    written = last_write(connection, Kind.WISHLIST)
    loaded = select(func.max(LoadedAnswer.fetched_at)).where(
        LoadedAnswer.kind == str(Kind.WISHLIST)
    )
    if written is None or (found := connection.scalar(loaded)) is None:
        return
    fetched = datetime.fromisoformat(found).replace(microsecond=0)
    # The log counts in seconds. A list fetched in the same one came after a ranking when it shows
    # a rank that gave, as an app is sent only for a number it doesn't have.
    shown = (
        select(SteamWrite.writeid)
        .join(WishlistItem, WishlistItem.appid == SteamWrite.appid)
        .where(
            SteamWrite.action == RANK_ACTION,
            SteamWrite.written_at == f"{written:%Y-%m-%d %H:%M:%S}",
            SteamWrite.rank == WishlistItem.priority,
        )
        .limit(1)
    )
    if fetched < written or (fetched == written and connection.scalar(shown) is None):
        message = "the wishlist here was fetched before the last Steam write to it"
        raise UserDataError(message, advice="run steam-manager sync wishlist")


def _whole(wanted: Iterable[int], now: Sequence[int]) -> list[int]:
    """
    Make an order hold each app of the wishlist once, and no other.

    :param wanted: The order, which may lack apps and name others.
    :param now: The wishlist, by rank.
    :return: The order, the apps it lacks last.
    """
    held = set(now)
    return [appid for appid in dict.fromkeys((*wanted, *now)) if appid in held]


def keep_places(engine: Engine, wanted: Iterable[int], kept: Sequence[range]) -> list[int]:
    """
    Leave the apps at some ranks where they are, and fill the other ranks in an order.

    :param engine: The profile database, which is only read.
    :param wanted: The order.
    :param kept: The ranks that keep their apps; those past the wishlist's end keep none.
    :return: The whole wishlist's new order.
    :raise UserDataError: When there is no wishlist, or a Steam write changed it since.
    """
    with engine.connect() as connection:
        _check_current(connection)
        now = [row.appid for row in _wishlist(connection)]
    staying = {
        appid for rank, appid in enumerate(now, start=1) if any(rank in span for span in kept)
    }
    moving = iter([appid for appid in _whole(wanted, now) if appid not in staying])
    return [appid if appid in staying else next(moving) for appid in now]


def plan_ranking(engine: Engine, appids: Iterable[int]) -> RankPlan:
    """
    Work out what putting the wishlist in an order would change.

    :param engine: The profile database, which is only read.
    :param appids: The order: an app no longer on the wishlist is skipped, and one it lacks goes
        last, so an order worked out before a sync still holds.
    :return: Every app of the wishlist with its new rank.
    :raise UserDataError: When there is no wishlist.
    """
    with engine.connect() as connection:
        now = {row.appid: (rank, row) for rank, row in enumerate(_wishlist(connection), start=1)}
    return RankPlan(
        [
            Ranked(appid, now[appid][1].name, rank, now[appid][0], now[appid][1].priority)
            for rank, appid in enumerate(_whole(appids, list(now)), start=1)
        ]
    )


def last_ranking(engine: Engine) -> str | None:
    """
    Find the ranking an undo takes back: the last one that Steam took.

    One whose answer never came, logged as unanswered or failed, counts when the wishlist shows a
    rank it gave: an app is sent only for a number it doesn't have, so Steam took it after all.
    One that Steam refused (with an ``EResult``'s number) never does, whatever the wishlist shows.

    :param engine: The profile database.
    :return: When it was sent, in UTC, which names its rows in the write log; or ``None``.
    """
    query = (
        select(SteamWrite.written_at)
        .outerjoin(WishlistItem, WishlistItem.appid == SteamWrite.appid)
        .where(
            SteamWrite.action == RANK_ACTION,
            or_(
                SteamWrite.outcome == "done",
                and_(
                    WishlistItem.priority == SteamWrite.rank,
                    not_(SteamWrite.outcome.bool_op("GLOB")("failed: EResult [0-9]*")),
                ),
            ),
        )
        .order_by(SteamWrite.writeid.desc())
        .limit(1)
    )
    with engine.connect() as connection:
        return connection.scalar(query)


def order_before(engine: Engine) -> list[int]:
    """
    Work out the wishlist's order before the last ranking, from the numbers the write log kept.

    :param engine: The profile database, which is only read.
    :return: The order: the apps that ranking sent by their old numbers, among the others by
        Steam's own.
    :raise UserDataError: When the log holds no ranking, there is no wishlist, or a Steam write
        changed it since it was fetched.
    """
    with engine.connect() as connection:
        _check_current(connection)
    if (written := last_ranking(engine)) is None:
        message = "the write log holds no ranking to undo"
        raise UserDataError(message)
    logged = select(SteamWrite.appid, SteamWrite.before).where(
        SteamWrite.action == RANK_ACTION, SteamWrite.written_at == written
    )
    with engine.connect() as connection:
        found = _wishlist(connection)
        before = {
            row.appid: json.loads(row.before)["priority"] for row in connection.execute(logged)
        }

    def place(row: _Item) -> tuple[bool, int, str, int]:
        number: int | None = before.get(row.appid, row.priority)
        return number is None, number or 0, row.date_added or "", row.appid

    return [row.appid for row in sorted(found, key=place)]
