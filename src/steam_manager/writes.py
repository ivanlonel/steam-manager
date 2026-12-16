"""
Preview a change to the account's lists on Steam, then send it, and log each app it changes.

An app goes in a request of its own, but a ranking, which is one order, goes whole in one.

The preview reads the lists as the last sync left them. The run fetches the list again first, so
that it sends only what still changes and logs what the list really held, and again at the end,
so that the database shows the result. Each app is logged before it is sent: a removal loses its
rank and date for good, and a ranking every old rank, so a run cut off must leave them in the log.
"""

import json
import math
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import batched
from typing import TYPE_CHECKING, Final, NamedTuple, override

from sqlalchemy import bindparam, insert, select, update
from sqlalchemy.exc import OperationalError

from steam_manager.answers import Kind
from steam_manager.db.engine import is_busy
from steam_manager.db.reports.wishlist import rank_order
from steam_manager.db.schema.account import (
    FollowedApp,
    IgnoredApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.user_tables import SteamWrite
from steam_manager.organize.common import BATCH, NOT_FETCHED, UserDataError, app_count, writing
from steam_manager.ranking import RANK_ACTION, plan_ranking
from steam_manager.steam.writes import (
    ABOUT_ONE_APP,
    IgnoreReason,
    StoreLogin,
    WriteRefusedError,
    add_to_wishlist,
    follow,
    ignore,
    remove_from_wishlist,
    reorder_wishlist,
)
from steam_manager.sync import Step, SyncReport, showing, sync
from steam_manager.transport import FailureStreakError, RequestFailedError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Sequence
    from datetime import datetime

    from sqlalchemy import Connection, Engine

    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import Progress
    from steam_manager.transport import Transport

__all__ = [
    "Planned",
    "Write",
    "WriteAction",
    "WritePlan",
    "WriteReport",
    "apply_write",
    "plan_write",
]

_SHOWN: Final = 10
"""How many apps a preview or a report names."""
_MINUTE: Final = 60
"""How many apps a run changes in a minute: more than these, and the preview says how long."""
_REFUSED: Final = 10
"""How many changes in a row fail before a run ends, as a rate limit or a lost login fails all."""
_UNANSWERED: Final = "unanswered"
"""A logged app's outcome until Steam answers, and for good when the run is cut off first."""
_LOCKED: Final = "another program is writing this profile's files"
"""Why a run stopped when it couldn't log an app, or load the list it had fetched."""
_LISTS: Final = {
    Step.WISHLIST: (Kind.WISHLIST, "the wishlist"),
    Step.FOLLOWED: (Kind.FOLLOWED_APPS, "the followed apps"),
    Step.IGNORED: (Kind.STORE_USERDATA, "the ignored apps"),
}
"""The answer that holds each list, and what to call the list."""


class WriteAction(StrEnum):
    """A change to one of the account's lists, as the write log and a run's progress name it."""

    WISHLIST_ADD = "wishlist add"
    """Put apps on the wishlist."""
    WISHLIST_REMOVE = "wishlist remove"
    """Take apps off it."""
    WISHLIST_RANK = RANK_ACTION
    """Put it in a new order: the apps are the whole order, sent in one request."""
    FOLLOW = "follow"
    """Follow apps."""
    UNFOLLOW = "unfollow"
    """Stop following them."""
    IGNORE = "ignore"
    """Ignore apps in the store, for a reason."""
    UNIGNORE = "unignore"
    """Stop ignoring them."""


class _Words(NamedTuple):
    """How an action is told, ``{}`` standing for the apps."""

    step: Step
    """The step of a sync that fetches the list it changes."""
    plan: str
    """What it will do."""
    done: str
    """What it did."""
    state: str
    """What an app already in place is."""
    label: str
    """What a button or menu calls it."""


_WORDS: Final = {
    WriteAction.WISHLIST_ADD: _Words(
        Step.WISHLIST,
        "Add {} to the wishlist",
        "Added {} to the wishlist",
        "on the wishlist",
        "Add to the wishlist",
    ),
    WriteAction.WISHLIST_REMOVE: _Words(
        Step.WISHLIST,
        "Remove {} from the wishlist",
        "Removed {} from the wishlist",
        "off the wishlist",
        "Remove from the wishlist",
    ),
    WriteAction.WISHLIST_RANK: _Words(
        Step.WISHLIST, "Rank {}", "Ranked {}", "in place", "Rank the wishlist"
    ),
    WriteAction.FOLLOW: _Words(Step.FOLLOWED, "Follow {}", "Followed {}", "followed", "Follow"),
    WriteAction.UNFOLLOW: _Words(
        Step.FOLLOWED, "Unfollow {}", "Unfollowed {}", "not followed", "Unfollow"
    ),
    WriteAction.IGNORE: _Words(
        Step.IGNORED,
        "Ignore {} as {reason}",
        "Ignored {} as {reason}",
        "ignored as {reason}",
        "Ignore: {reason}",
    ),
    WriteAction.UNIGNORE: _Words(
        Step.IGNORED,
        "Stop ignoring {}",
        "Stopped ignoring {}",
        "not ignored",
        "Stop ignoring",
    ),
}
"""How each action is told."""


@dataclass(frozen=True, slots=True)
class Write:
    """What to change: an action, and why for an ignore."""

    action: WriteAction
    """The action."""
    reason: IgnoreReason = IgnoreReason.NOT_INTERESTED
    """Why the apps are to be ignored; no other action reads it."""

    @property
    def step(self) -> Step:
        """The step of a sync that fetches the list it changes."""
        return _WORDS[self.action].step

    @property
    def label(self) -> str:
        """What a button or menu calls it, such as ``Ignore: not interested``."""
        return _WORDS[self.action].label.format(reason=self.reason.label)

    def plan(self, count: int) -> str:
        """
        Say what it will do.

        :param count: To how many apps.
        :return: Such as ``Remove 3 apps from the wishlist``.
        """
        return _WORDS[self.action].plan.format(app_count(count), reason=self.reason.label)

    def done(self, count: int) -> str:
        """
        Say what it did.

        :param count: To how many apps.
        :return: Such as ``Removed 3 apps from the wishlist``.
        """
        return _WORDS[self.action].done.format(app_count(count), reason=self.reason.label)

    def already(self, count: int, *, was: bool = False) -> str:
        """
        Count the apps already in place.

        :param count: How many.
        :param was: Whether to tell it in the past: as of the last sync, or before the others
            changed.
        :return: Such as ``2 apps are already off the wishlist``.
        """
        one, many = ("was", "were") if was else ("is", "are")
        state = _WORDS[self.action].state.format(reason=self.reason.label)
        return f"{app_count(count)} {one if count == 1 else many} already {state}"


@dataclass(frozen=True, slots=True)
class Planned:
    """An app a write changes."""

    appid: int
    """The app."""
    name: str | None
    """Its name, or ``None`` when no sync has fetched it yet."""
    before: dict[str, object] | None
    """What the change loses: the log's ``before``, or ``None`` when it loses nothing."""
    rank: int | None = None
    """The rank a ranking gives it; no other change gives one."""

    @override
    def __str__(self) -> str:
        """
        Name the app.

        :return: Its appid and name.
        """
        return f"{self.appid} {self.name or NOT_FETCHED}"

    def line(self) -> str:
        """
        Name the app and what the change loses.

        :return: Such as ``620 Portal 2, rank 1, added 2023-11-14, in Co-op``.
        """
        match self.before:
            case {"reason": reason}:
                return f"{self}, ignored as {reason}"
            case {
                "rank": rank,
                "priority": priority,
                "date_added": added,
                "wishlist_categories": [*names],
            }:
                parts = [str(self), f"rank {rank}" if priority else "unranked"]
                parts += [f"added {str(added)[:10]}"] if added else []
                named = [str(name or "a category without a name") for name in names]
                parts += [f"in {', '.join(named)}"] if named else []
                return ", ".join(parts)
            case _:
                return str(self)


@dataclass(frozen=True, slots=True)
class WritePlan:
    """What a write would change, as the database has the account's lists."""

    write: Write
    """The write."""
    changing: list[Planned]
    """The apps it changes, in the order given."""
    unchanged: list[int]
    """The apps already in place, which it doesn't send."""

    def lines(self) -> list[str]:
        """
        Tell the preview, for the user to agree to.

        :return: The change, the first ten apps with what each loses, how many more, how many are
            in place already or have no name there, what Steam forgets, and how long a long run
            takes; or one line when nothing would change.
        """
        already = self.write.already(len(self.unchanged), was=True)
        if not self.changing:
            return [f"Nothing to change: at the last sync, {already}."]
        count = len(self.changing)
        lines = [f"{self.write.plan(count)}:"]
        lines += [f"  {planned.line()}" for planned in self.changing[:_SHOWN]]
        if count > _SHOWN:
            lines.append(f"  ...and {count - _SHOWN} more")
        if self.unchanged:
            lines.append(f"At the last sync, {already}.")
        if unnamed := sum(planned.name is None for planned in self.changing):
            have = "has" if unnamed == 1 else "have"
            lines.append(f"{unnamed} of them {have} no name in the database.")
        if self.write.action is WriteAction.WISHLIST_REMOVE:
            lines.append(
                "Steam forgets each one's rank, date and categories: added back, it comes "
                "unranked, dated that day."
            )
        if count > _MINUTE:
            lines.append(
                f"It takes about {math.ceil(count / _MINUTE)} minutes, at one app a second."
            )
        return lines


@dataclass
class WriteReport:
    """What a write did."""

    write: Write
    """The write."""
    unchanged: list[int]
    """The apps found in place already, which weren't sent."""
    unsent: int
    """How many apps weren't sent, as a host failed first: all of them when the list couldn't be
    fetched, since which would change isn't known."""
    fetches: SyncReport
    """What fetching the list, before and after, did and found."""
    done: list[int] = field(default_factory=list)
    """The apps Steam changed, in order."""
    failed: list[str] = field(default_factory=list)
    """The apps it didn't, each with why, such as ``620 Portal 2 (no such app)``."""
    misplaced: int = 0
    """How many of a ranking's apps show another rank on Steam, though it took the order."""

    @property
    def complete(self) -> bool:
        """Whether every app that would change did, and the database shows it."""
        return not (self.failed or self.unsent or self.misplaced or _unread(self.fetches))

    def lines(self) -> list[str]:
        """
        Tell what became of the apps.

        :return: How many changed, were in place already, failed, naming the first ten, weren't
            sent, and show another rank on Steam: a line for each that isn't none.
        """
        if not (self.done or self.failed or self.unsent):
            return [f"Nothing to change: {self.write.already(len(self.unchanged))}."]
        lines = [f"{self.write.done(len(self.done))}."] if self.done else []
        if self.unchanged:
            lines.append(f"{self.write.already(len(self.unchanged), was=True)}.")
        if self.failed:
            more = len(self.failed) - _SHOWN
            named = ", ".join(self.failed[:_SHOWN]) + (f" and {more} more" if more > 0 else "")
            lines.append(f"{app_count(len(self.failed))} failed: {named}.")
        if self.unsent:
            lines.append(
                f"{app_count(self.unsent)} {'was' if self.unsent == 1 else 'were'}n't sent."
            )
        if self.misplaced:
            lines.append(
                f"Steam shows another rank for {app_count(self.misplaced)}: rank again to send "
                "the rest, or undo."
            )
        return lines


def _unread(fetches: SyncReport) -> bool:
    """
    Tell whether fetching a list left the database without what Steam has.

    :param fetches: What the fetches did and found.
    :return: Whether a request failed, a host stopped, or an answer couldn't be read.
    """
    return bool(fetches.failed or fetches.stopped or fetches.load.malformed)


def _held(connection: Connection, step: Step) -> dict[int, dict[str, object]]:
    """
    Read one of the account's lists, as the last sync left it.

    :param connection: The profile database.
    :param step: The step that fetches the list.
    :return: What it holds for each app, as the log keeps it; nothing for a followed app.
    :raise UserDataError: When no sync has fetched the list: it isn't known, rather than empty.
    """
    kind, called = _LISTS[step]
    loaded = select(LoadedAnswer.kind).where(LoadedAnswer.kind == str(kind)).limit(1)
    if connection.scalar(loaded) is None:
        message = f"no sync has fetched {called} yet"
        raise UserDataError(message, advice=f"run steam-manager sync {step}")
    if step is Step.FOLLOWED:
        return {appid: {} for appid in connection.scalars(select(FollowedApp.appid))}
    if step is Step.IGNORED:
        ignored = connection.execute(select(IgnoredApp.appid, IgnoredApp.reason))
        return {row.appid: {"reason": row.reason} for row in ignored}
    categories: defaultdict[int, list[str | None]] = defaultdict(list)
    placed = select(WishlistItemCategory.appid, WishlistCategory.name).join(WishlistCategory)
    for row in connection.execute(placed.order_by(WishlistCategory.name)):
        categories[row.appid].append(row.name)
    items = select(WishlistItem.appid, WishlistItem.priority, WishlistItem.date_added)
    ranked = connection.execute(items.order_by(*rank_order(WishlistItem)))
    return {
        row.appid: {
            "rank": rank,  # as the store's page counts it; Steam's own number can skip some
            "priority": row.priority,
            "date_added": row.date_added,
            "wishlist_categories": categories[row.appid],
        }
        for rank, row in enumerate(ranked, start=1)
    }


def plan_write(engine: Engine, write: Write, appids: Iterable[int]) -> WritePlan:
    """
    Work out what a write would change, as the database has the account's lists.

    :param engine: The profile database, which is only read.
    :param write: The write.
    :param appids: The apps, each counted once; for a ranking, the wishlist's whole new order.
    :return: The apps it changes, and those already in place.
    :raise UserDataError: When no sync has fetched the list.
    """
    wanted = list(dict.fromkeys(appids))
    names: dict[int, str | None] = {}
    with engine.connect() as connection:
        held = _held(connection, write.step)
        for chunk in batched(wanted, BATCH, strict=False):
            named = select(App.appid, App.name).where(App.appid.in_(chunk))
            names |= {row.appid: row.name for row in connection.execute(named)}
    match write.action:
        case WriteAction.WISHLIST_RANK:
            apps = plan_ranking(engine, wanted).apps if held else []
            changing = [
                Planned(app.appid, app.name, {"priority": app.priority}, app.rank)
                for app in apps
                if app.rank != app.priority
            ]
            return WritePlan(
                write, changing, [app.appid for app in apps if app.rank == app.priority]
            )
        case WriteAction.WISHLIST_ADD | WriteAction.FOLLOW:
            unchanged = [appid for appid in wanted if appid in held]
        case WriteAction.IGNORE:
            so = {"reason": write.reason.label}
            unchanged = [appid for appid in wanted if held.get(appid) == so]
        case _:
            unchanged = [appid for appid in wanted if appid not in held]
    skipped = set(unchanged)
    changing = [
        Planned(appid, names.get(appid), held.get(appid) or None)
        for appid in wanted
        if appid not in skipped
    ]
    return WritePlan(write, changing, unchanged)


async def _send(
    transport: Transport, login: StoreLogin, write: Write, batch: Sequence[Planned]
) -> None:
    """
    Ask Steam to change one app, or to take a whole order.

    :param transport: Sends the request.
    :param login: The account's login.
    :param write: The change.
    :param batch: The app, or every app a ranking gives a new rank.
    """
    appid = batch[0].appid
    match write.action:
        case WriteAction.WISHLIST_RANK:
            ranks = {each.appid: each.rank for each in batch if each.rank is not None}
            await reorder_wishlist(transport, login, ranks)
        case WriteAction.WISHLIST_ADD:
            await add_to_wishlist(transport, login.token, appid)
        case WriteAction.WISHLIST_REMOVE:
            await remove_from_wishlist(transport, login.token, appid)
        case WriteAction.FOLLOW | WriteAction.UNFOLLOW:
            await follow(transport, login, appid, on=write.action is WriteAction.FOLLOW)
        case WriteAction.IGNORE:
            await ignore(transport, login, appid, write.reason)
        case WriteAction.UNIGNORE:
            await ignore(transport, login, appid, None)


def _log(engine: Engine, write: Write, batch: Sequence[Planned], at: datetime) -> list[int]:
    """
    Add apps to the write log before they are sent, in a transaction of its own.

    :param engine: The profile database.
    :param write: The change asked.
    :param batch: The apps one request changes, each with what the list held for it.
    :param at: The time, in UTC.
    :return: Each row's ``writeid``, for :func:`_settle`.
    """
    rows = [
        {
            "written_at": f"{at:%Y-%m-%d %H:%M:%S}",
            "action": str(write.action),
            "appid": each.appid,
            "reason": write.reason.label if write.action is WriteAction.IGNORE else None,
            "outcome": _UNANSWERED,
            "before": None if each.before is None else json.dumps(each.before, ensure_ascii=False),
            "rank": each.rank,
        }
        for each in batch
    ]
    with writing(engine) as connection:
        added = connection.execute(insert(SteamWrite).returning(SteamWrite.writeid), rows)
        return list(added.scalars())


def _settle(engine: Engine, writeids: Iterable[int], outcome: str) -> None:
    """
    Log what Steam answered about apps.

    :param engine: The profile database.
    :param writeids: The apps' rows.
    :param outcome: ``done``, or ``failed:`` and why.
    """
    row = update(SteamWrite).where(SteamWrite.writeid == bindparam("logged"))
    with writing(engine) as connection:
        connection.execute(
            row.values(outcome=outcome), [{"logged": writeid} for writeid in writeids]
        )


async def _change(
    transport: Transport,
    login: StoreLogin,
    engine: Engine,
    batch: Sequence[Planned],
    report: WriteReport,
    *,
    now: Callable[[], datetime],
) -> str | None:
    """
    Log what one request changes, send it, then log and report what Steam answered.

    :param transport: Sends the request.
    :param login: The account's login.
    :param engine: The profile database.
    :param batch: The app, or every app a ranking gives a new rank.
    :param report: The report, which gains the apps once Steam answered.
    :param now: Tells the time, in UTC.
    :return: Why it failed, or ``None`` when Steam made the change.
    :raise FailureStreakError: When the host stopped at this request, which is logged as failed.
    :raise sqlalchemy.exc.OperationalError: When another program holds the database: before the
        request is sent, or after, which leaves its apps logged as unanswered.
    """
    writeids = _log(engine, report.write, batch, now())
    why: str | None = None
    stopped: FailureStreakError | None = None
    try:
        await _send(transport, login, report.write, batch)
    except FailureStreakError as error:
        cause = error.__cause__
        stopped, why = error, cause.reason if isinstance(cause, RequestFailedError) else str(error)
    except (WriteRefusedError, RequestFailedError) as error:
        why = error.reason
    if why is None:
        report.done += [each.appid for each in batch]
    else:
        report.failed += [f"{each} ({why})" for each in batch]
    _settle(engine, writeids, "done" if why is None else f"failed: {why}")
    if stopped is not None:
        raise stopped
    return why


async def _change_all(
    transport: Transport,
    login: StoreLogin,
    engine: Engine,
    changing: Sequence[Planned],
    report: WriteReport,
    *,
    now: Callable[[], datetime],
    progress: Progress,
) -> None:
    """
    Change the apps in turn, until ten in a row fail for more than what Steam says of one app.

    A ranking's apps go together: an order is taken or refused whole.

    :param transport: Sends the requests.
    :param login: The account's login.
    :param engine: The profile database.
    :param changing: The apps.
    :param report: The report, which gains each app once Steam answered, and why the run ended.
    :param now: Tells the time, in UTC.
    :param progress: Shows the write as a part named after its action.
    """
    in_a_row = 0
    # ponytail: one request took 3,019 apps (checked 2026-12-16); split an order if Steam caps it.
    size = len(changing) if report.write.action is WriteAction.WISHLIST_RANK else 1
    with showing(progress, str(report.write.action), len(changing)) as part:
        for batch in batched(changing, size, strict=False):
            why = await _change(transport, login, engine, batch, report, now=now)
            part.advance(len(batch))
            in_a_row = 0 if why is None or why in ABOUT_ONE_APP else in_a_row + 1
            if in_a_row == _REFUSED:
                report.fetches.stopped.append(
                    f"Steam refused {in_a_row} changes in a row, the last one with: {why}"
                )
                return


@contextmanager
def _telling(fetches: SyncReport) -> Generator[None]:
    """
    End a part of the run that a host, or another program's lock, stops, and report why.

    :param fetches: The report, which tells it once.
    :yield: Nothing.
    :raise sqlalchemy.exc.OperationalError: When the database fails for anything but a lock.
    """
    why: str | None = None
    try:
        yield
    except FailureStreakError as error:
        why = str(error)
    except OperationalError as error:
        if not is_busy(error):
            raise
        why = _LOCKED
    if why is not None and why not in fetches.stopped:
        fetches.stopped.append(why)


def _merge(report: SyncReport, after: SyncReport) -> None:
    """
    Add a later fetch of the same list to a report; a host stopped before is told once.

    :param report: The report of the first.
    :param after: The report of the second.
    """
    report.fetched.update(after.fetched)
    report.failed += after.failed
    report.stopped += [line for line in after.stopped if line not in report.stopped]
    report.load.merge(after.load)


def _misplaced(engine: Engine, sent: Iterable[Planned]) -> int:
    """
    Count the apps a ranking sent that don't have their new rank.

    Steam answers for the whole order at once, and nothing says that it took every app of it.

    :param engine: The profile database, with the list as fetched after the ranking.
    :param sent: The apps sent.
    :return: How many are on the wishlist with another number.
    """
    with engine.connect() as connection:
        items = connection.execute(select(WishlistItem.appid, WishlistItem.priority))
        numbers = {row.appid: row.priority for row in items}
    return sum(numbers.get(each.appid, each.rank) != each.rank for each in sent)


async def apply_write(
    profile: OpenProfile,
    transport: Transport,
    token: str,
    write: Write,
    appids: Sequence[int],
    *,
    now: Callable[[], datetime],
    progress: Progress,
) -> WriteReport:
    """
    Change the account's list on Steam, logging each app: one at a time, or a ranking's together.

    An app Steam refuses, or whose request fails, doesn't stop the others; ten in a row do, unless
    Steam has no such apps or they are so already, and so does a host that stops, or another
    program holding the database. Without the list as Steam has it now, nothing is sent.
    Cancelled, it sends nothing more, and the log keeps every app sent, with what it loses.

    :param profile: The open profile.
    :param transport: Sends the requests.
    :param token: The account's access token.
    :param write: The change.
    :param appids: The apps to change; for a ranking, the wishlist's whole new order.
    :param now: Tells the time, in UTC.
    :param progress: Shows the fetches, and the write as a part named after its action.
    :return: What became of each app.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's files before
        anything is sent.
    """

    async def fetch() -> SyncReport:
        return await sync(
            profile,
            transport,
            steps={write.step},
            force=True,
            access_token=token,
            now=now,
            progress=progress,
        )

    fetches = await fetch()
    if _unread(fetches):
        return WriteReport(write, [], len(set(appids)), fetches)
    plan = plan_write(profile.engine, write, appids)
    report = WriteReport(write, plan.unchanged, len(plan.changing), fetches)
    if not plan.changing:
        return report
    login = StoreLogin.new(profile.settings.steamid, token)
    with _telling(fetches):
        await _change_all(
            transport, login, profile.engine, plan.changing, report, now=now, progress=progress
        )
    report.unsent = len(plan.changing) - len(report.done) - len(report.failed)
    with _telling(fetches):
        _merge(fetches, await fetch())
    if write.action is WriteAction.WISHLIST_RANK and report.done and not _unread(fetches):
        report.misplaced = _misplaced(profile.engine, plan.changing)
    return report
