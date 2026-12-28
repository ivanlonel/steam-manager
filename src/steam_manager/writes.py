"""
Preview a change to the account's lists on Steam, then send it, and log each app it changes.

An app goes in a request of its own, but a ranking, which is one order, goes whole in one, and a
wishlist category takes up to 256 apps at a time. A tag is the exception among the lists: Steam has
none of the apps it is on, so the run reads the store page of each app instead.

The preview reads the lists as the last sync left them. The run fetches the list again first, so
that it sends only what still changes and logs what the list really held, and again at the end,
so that the database shows the result. Each app is logged before it is sent: a removal loses its
rank and date for good, and a ranking every old rank, so a run cut off must leave them in the log.
"""

# pylint: disable=too-many-lines  # the preview, the run and the report share each write's words

import json
import math
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import partial
from itertools import batched
from typing import TYPE_CHECKING, Final, NamedTuple, Protocol, override

from sqlalchemy import bindparam, insert, select, update
from sqlalchemy.exc import OperationalError

from steam_manager.answers import Kind
from steam_manager.applied_tags import find_tag
from steam_manager.db.app_names import app_name
from steam_manager.db.engine import is_busy
from steam_manager.db.reports.wishlist import rank_order
from steam_manager.db.schema.account import (
    AppliedTag,
    FollowedApp,
    IgnoredApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.classification import AppTag
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.user_tables import SteamWrite
from steam_manager.organize.common import (
    BATCH,
    NOT_FETCHED,
    UserDataError,
    app_count,
    clean_name,
    require_loaded,
    writing,
)
from steam_manager.ranking import RANK_ACTION, plan_ranking
from steam_manager.steam.account import SIGNED_OUT
from steam_manager.steam.writes import (
    ABOUT_ONE_APP,
    CATEGORY_BATCH,
    IgnoreReason,
    StoreLogin,
    TagVote,
    WriteRefusedError,
    add_to_wishlist,
    follow,
    ignore,
    notify_category,
    remove_from_wishlist,
    rename_category,
    reorder_wishlist,
    sort_in_category,
    vote_tag,
)
from steam_manager.sync import Step, SyncReport, showing, sync
from steam_manager.transport import FailureStreakError, FetchError, RequestFailedError
from steam_manager.wishlist_categories import find_category

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Collection,
        Generator,
        Iterable,
        Mapping,
        Sequence,
    )
    from datetime import datetime

    from sqlalchemy import Connection, Engine

    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import Progress
    from steam_manager.transport import Transport
    from steam_manager.wishlist_categories import CategoryChange

__all__ = [
    "TAG_BATCH",
    "Planned",
    "Write",
    "WriteAction",
    "WritePlan",
    "WriteReport",
    "apply_category_change",
    "apply_write",
    "plan_write",
]

_SHOWN: Final = 10
"""How many apps a preview or a report names."""
_MINUTE: Final = 60
"""How many apps a run changes in a minute: more than these, and the preview says how long."""
_PAGE_SECONDS: Final = 1.5
"""How long an app's store page takes a run, its pause included (checked live 2026-12-16)."""
_REFUSED: Final = 10
"""How many changes in a row fail before a run ends, as a rate limit or a lost login fails all."""
TAG_BATCH: Final = 100
"""How many apps a tag run reads, changes and reads again at a time, so a refusal shows soon."""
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
    CATEGORY_ADD = "category add"
    """Put wishlisted apps in one of its categories."""
    CATEGORY_REMOVE = "category remove"
    """Take them out of it."""
    FOLLOW = "follow"
    """Follow apps."""
    UNFOLLOW = "unfollow"
    """Stop following them."""
    IGNORE = "ignore"
    """Ignore apps in the store, for a reason."""
    UNIGNORE = "unignore"
    """Stop ignoring them."""
    TAG_ADD = "tag add"
    """Apply a tag to apps."""
    TAG_REMOVE = "tag remove"
    """Withdraw a tag applied to them."""
    TAG_REPORT = "tag report"
    """Report a tag as wrong for them."""
    TAG_UNREPORT = "tag unreport"
    """Take the report back."""


_SORTING: Final = frozenset({WriteAction.CATEGORY_ADD, WriteAction.CATEGORY_REMOVE})
"""The actions that change which apps a wishlist category holds."""
_VOTES: Final[Mapping[WriteAction, TagVote | None]] = {
    WriteAction.TAG_ADD: TagVote.APPLIED,
    WriteAction.TAG_REMOVE: None,
    WriteAction.TAG_REPORT: TagVote.REPORTED,
    WriteAction.TAG_UNREPORT: None,
}
"""What each action on a tag leaves the user saying of it."""
_TAKEN_BACK: Final = {
    WriteAction.TAG_REMOVE: TagVote.APPLIED,
    WriteAction.TAG_UNREPORT: TagVote.REPORTED,
}
"""What the two that leave nothing take back; they leave the other as it is."""
_REPLACED: Final = {
    WriteAction.TAG_ADD: "your report of it",
    WriteAction.TAG_REPORT: "the tag you applied",
}
"""What the other two can replace, as an app holds one vote of the user's on a tag."""
_PASSED_OVER: Final = {
    WriteAction.CATEGORY_ADD: "off the wishlist, or in too many categories",
    WriteAction.CATEGORY_REMOVE: "off the wishlist",
}
"""Why Steam left an app as it was, though it took the request: it names the apps alone."""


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
    asked: str = "{}"
    """The apps it was to change; a category's say which way, as a match changes it both ways."""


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
    WriteAction.CATEGORY_ADD: _Words(
        Step.WISHLIST,
        "Put {} in {category}",
        "Put {} in {category}",
        "in {category}",
        "Put in a wishlist category",
        "{} to go in {category}",
    ),
    WriteAction.CATEGORY_REMOVE: _Words(
        Step.WISHLIST,
        "Take {} out of {category}",
        "Took {} out of {category}",
        "out of {category}",
        "Take out of a wishlist category",
        "{} to come out of {category}",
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
    WriteAction.TAG_ADD: _Words(
        Step.APPLIED_TAGS,
        "Apply the tag {tag} to {}",
        "Applied the tag {tag} to {}",
        "tagged {tag} by you",
        "Apply a tag",
    ),
    WriteAction.TAG_REMOVE: _Words(
        Step.APPLIED_TAGS,
        "Withdraw the tag {tag} from {}",
        "Withdrew the tag {tag} from {}",
        "without the tag {tag} from you",
        "Withdraw a tag",
    ),
    WriteAction.TAG_REPORT: _Words(
        Step.APPLIED_TAGS,
        "Report the tag {tag} as wrong on {}",
        "Reported the tag {tag} as wrong on {}",
        "reported as wrongly tagged {tag}",
        "Report a tag as wrong",
    ),
    WriteAction.TAG_UNREPORT: _Words(
        Step.APPLIED_TAGS,
        "Take back the report of the tag {tag} on {}",
        "Took back the report of the tag {tag} on {}",
        "without a report of the tag {tag} from you",
        "Take back the report of a tag",
    ),
}
"""How each action is told."""


@dataclass(frozen=True, slots=True)
class Write:
    """What to change: an action, why for an ignore, and which wishlist category or tag."""

    action: WriteAction
    """The action."""
    reason: IgnoreReason = IgnoreReason.NOT_INTERESTED
    """Why the apps are to be ignored; no other action reads it."""
    category: str = ""
    """The name of the category that takes the apps, or loses them; no other action reads it."""
    create: bool = False
    """
    Whether to create that category when the wishlist has none of its name, for good, or to apply
    a tag Steam doesn't list.
    """
    tag: str = ""
    """The name of the tag to apply, report or withdraw; no other action reads it."""
    tagid: int | None = None
    """Its id, as two tags can share a name; ``None`` to find it by that, or for a new one."""

    @property
    def step(self) -> Step:
        """The step of a sync that fetches the list it changes."""
        return _WORDS[self.action].step

    @property
    def state(self) -> str:
        """What an app it changed is, such as ``off the wishlist``."""
        return self._told(_WORDS[self.action].state, 0)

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
        return self._told(_WORDS[self.action].plan, count)

    def done(self, count: int) -> str:
        """
        Say what it did.

        :param count: To how many apps.
        :return: Such as ``Removed 3 apps from the wishlist``.
        """
        return self._told(_WORDS[self.action].done, count)

    def asked(self, count: int) -> str:
        """
        Name the apps it was to change, and which way when a match changes others the other way.

        :param count: How many.
        :return: Such as ``3 apps``, or ``3 apps to go in Co-op``.
        """
        return self._told(_WORDS[self.action].asked, count)

    def _told(self, words: str, count: int) -> str:
        """
        Fill in an action's words.

        :param words: The words, ``{}`` standing for the apps.
        :param count: How many apps.
        :return: The words with the apps, the reason, the category and the tag.
        """
        return words.format(
            app_count(count), reason=self.reason.label, category=self.category, tag=self.tag
        )

    def already(self, count: int, *, was: bool = False) -> str:
        """
        Count the apps already in place.

        :param count: How many.
        :param was: Whether to tell it in the past: as of the last sync, or before the others
            changed.
        :return: Such as ``2 apps are already off the wishlist``.
        """
        one, many = ("was", "were") if was else ("is", "are")
        return f"{app_count(count)} {one if count == 1 else many} already {self.state}"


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
            case {"vote": TagVote.APPLIED}:
                return f"{self}, which you applied it to"
            case {"vote": TagVote.REPORTED}:
                return f"{self}, which you reported it on"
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


def _off_wishlist(appids: Sequence[int]) -> list[str]:
    """
    Say that apps can't go in a category.

    :param appids: The apps that aren't on the wishlist.
    :return: The sentence, or nothing when there are none.
    """
    if not appids:
        return []
    isnt, them = ("isn't", "it") if len(appids) == 1 else ("aren't", "them")
    return [f"{app_count(len(appids))} {isnt} on the wishlist, so no category can hold {them}."]


def _without_tag(appids: Sequence[int], tag: str) -> list[str]:
    """
    Say that a tag can't be reported on apps.

    :param appids: The apps that don't show it.
    :param tag: Its name.
    :return: The sentence, or nothing when there are none.
    """
    if not appids:
        return []
    doesnt = "doesn't" if len(appids) == 1 else "don't"
    return [f"{app_count(len(appids))} {doesnt} show the tag {tag}, so there is none to report."]


def _unchanged(already: str, unchanged: Sequence[int], left_out: Sequence[str]) -> list[str]:
    """
    Say that nothing would change, and why.

    :param already: What the apps in place are.
    :param unchanged: The apps in place.
    :param left_out: What is said of the apps the change can't be made to.
    :return: The sentence, and another for the apps left out beside some in place.
    """
    if left_out and not unchanged:
        return [f"Nothing to change: {left_out[0]}", *left_out[1:]]
    return [f"Nothing to change: {already}.", *left_out]


@dataclass(frozen=True, slots=True)
class WritePlan:  # pylint: disable=too-many-instance-attributes  # a field per line it tells
    """What a write would change, as the database has the account's lists."""

    write: Write
    """The write; a category's has the name Steam has, and creates it only if it must."""
    changing: list[Planned]
    """The apps it changes, in the order given."""
    unchanged: list[int]
    """The apps already in place, which it doesn't send."""
    off_wishlist: list[int] = field(default_factory=list)
    """The apps no category can take, as they aren't on the wishlist."""
    categoryid: int | None = None
    """The category, or ``None`` for one to create, and for any other change."""
    empties: bool = False
    """Whether a match's filter keeps no app the category can hold, which leaves it empty."""
    unread: int = 0
    """How many of the changing apps no sync has read for the user's tags."""
    untold: int = 0
    """How many a tag is to be reported on although the database doesn't know their tags."""
    without_tag: list[int] = field(default_factory=list)
    """The apps a tag can't be reported on, as they don't show it."""

    def _left_out(self) -> list[str]:
        """
        Say which apps the change can't be made to.

        :return: A sentence for those off the wishlist, and one for those without the tag.
        """
        return _off_wishlist(self.off_wishlist) + _without_tag(self.without_tag, self.write.tag)

    def _tag_lines(self) -> list[str]:
        """
        Tell what is particular to a tag.

        :return: The apps whose tags aren't known, those never read, the votes it replaces, a name
            Steam doesn't list, that a tag is public, and how long a long run takes.
        """
        lines: list[str] = []
        replaced = _REPLACED.get(self.write.action)
        if self.untold:
            lines.append(
                f"The database has no tags for {self.untold} of them: Steam may refuse the "
                "report there."
            )
        if self.unread:
            were = "was" if self.unread == 1 else "were"
            finding = f" Where it finds {replaced}, this replaces it." if replaced else ""
            lines.append(
                f"{self.unread} of the apps to change {were} never read for your tags: the run "
                f"reads each app's store page first, and sends only what changes.{finding}"
            )
        if replacing := sum(each.before is not None for each in self.changing):
            lines.append(f"On {replacing} of them this replaces {replaced}.")
        if self.write.create:
            lines.append(
                f"Steam lists no tag called {self.write.tag}: this may add it for everyone to see."
            )
        if self.write.action is WriteAction.TAG_ADD:
            lines.append(
                "A tag is a public vote: Steam counts it in the tags everyone sees on the app."
            )
        if self.write.action is WriteAction.TAG_REPORT:
            lines.append(
                "A report is a public vote: Steam counts it against the tag everyone sees on the "
                "app."
            )
        # Each page is read, and once more after the change, which is a request too.
        seconds = _PAGE_SECONDS * (3 * len(self.changing) + len(self.unchanged))
        if seconds > _MINUTE:
            lines.append(
                f"It takes about {math.ceil(seconds / _MINUTE)} minutes, as each app's store page "
                "is read before and after."
            )
        return lines

    def lines(self) -> list[str]:
        """
        Tell the preview, for the user to agree to.

        :return: The change, the first ten apps with what each loses, how many more, how many are
            in place already, have no name there or can't be changed, what Steam forgets, keeps
            for good or shows everyone, and how long a long run takes; or why nothing would
            change.
        """
        already = self.write.already(len(self.unchanged), was=True)
        if not self.changing:
            return _unchanged(f"at the last sync, {already}", self.unchanged, self._left_out())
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
        lines += self._left_out()
        if self.write.action in _VOTES:
            return lines + self._tag_lines()
        if self.empties:
            lines.append(
                "The filter keeps no app of the wishlist: this leaves "
                f"{self.write.category} empty."
            )
        if self.write.create:
            lines.append(
                f"It creates the category {self.write.category}, which Steam can rename but not "
                "delete."
            )
        if self.write.action is WriteAction.WISHLIST_REMOVE:
            lines.append(
                "Steam forgets each one's rank, date and categories: added back, it comes "
                "unranked, dated that day."
            )
        if count > _MINUTE and self.write.action not in _SORTING:
            lines.append(
                f"It takes about {math.ceil(count / _MINUTE)} minutes, at one app a second."
            )
        return lines


@dataclass
class WriteReport:  # pylint: disable=too-many-instance-attributes  # a field per line it reports
    """What a write did."""

    write: Write
    """The write."""
    unchanged: list[int]
    """The apps found in place already, which weren't sent."""
    unsent: int
    """
    How many apps weren't sent, as a host failed first: all of them when the list couldn't be
    fetched, since which would change isn't known, and each one whose store page couldn't be read
    for the user's tags.
    """
    fetches: SyncReport
    """What fetching the list, before and after, did and found."""
    done: list[int] = field(default_factory=list)
    """The apps Steam changed, in order."""
    failed: list[str] = field(default_factory=list)
    """The apps it didn't, each with why, such as ``620 Portal 2 (no such app)``."""
    misplaced: int = 0
    """
    How many apps Steam shows otherwise, though it took the change: with another rank after a
    ranking, or still in or out of a category, with a tag of the user's or without it.
    """
    off_wishlist: list[int] = field(default_factory=list)
    """The apps no category could take, as they aren't on the wishlist, which weren't sent."""
    categoryid: int | None = None
    """The category, once Steam has it; ``None`` for any other change."""
    tagid: int | None = None
    """The tag, once Steam has it; ``None`` for any other change."""
    without_tag: list[int] = field(default_factory=list)
    """The apps a tag couldn't be reported on, as they don't show it, which weren't sent."""
    replaced: int = 0
    """On how many apps a vote on a tag replaced the user's other one."""
    refused: bool = False
    """Whether Steam refused the last failed request outright, so that it changed nothing."""

    @property
    def complete(self) -> bool:
        """Whether every app that would change did, and the database shows it."""
        return not (self.failed or self.unsent or self.misplaced or self.fetches.unread)

    def lines(self) -> list[str]:
        """
        Tell what became of the apps.

        :return: How many changed, were in place already, couldn't be changed, failed, naming
            the first ten, weren't sent, and show otherwise on Steam, and whether it may have
            created a category all the same: a line for each that isn't none.
        """
        left_out = _off_wishlist(self.off_wishlist) + _without_tag(
            self.without_tag, self.write.tag
        )
        if not (self.done or self.failed or self.unsent):
            already = self.write.already(len(self.unchanged))
            return _unchanged(already, self.unchanged, left_out)
        lines = [f"{self.write.done(len(self.done))}."] if self.done else []
        if self.replaced:
            lost = _REPLACED[self.write.action]
            lines.append(f"On {app_count(self.replaced)} this replaced {lost}.")
        if self.unchanged:
            lines.append(f"{self.write.already(len(self.unchanged), was=True)}.")
        lines += left_out
        if self.failed:
            more = len(self.failed) - _SHOWN
            named = ", ".join(self.failed[:_SHOWN]) + (f" and {more} more" if more > 0 else "")
            lines.append(f"{self.write.asked(len(self.failed))} failed: {named}.")
        if self.unsent:
            lines.append(
                f"{self.write.asked(self.unsent)} {'was' if self.unsent == 1 else 'were'}n't sent."
            )
        creating = self.write.action in _SORTING and self.write.create
        if self.failed and creating and self.categoryid is None and not self.refused:
            lines.append(
                f"Steam may have created the category {self.write.category} all the same: trying "
                "again uses it if so."
            )
        if self.misplaced and self.write.action is not WriteAction.WISHLIST_RANK:
            lines.append(
                f"Steam doesn't show {app_count(self.misplaced)} {self.write.state}, though it "
                "took the change: try again."
            )
        elif self.misplaced:
            lines.append(
                f"Steam shows another rank for {app_count(self.misplaced)}: rank again to send "
                "the rest, or undo."
            )
        return lines


def _held(connection: Connection, step: Step) -> dict[int, dict[str, object]]:
    """
    Read one of the account's lists, as the last sync left it.

    :param connection: The profile database.
    :param step: The step that fetches the list.
    :return: What it holds for each app, as the log keeps it; nothing for a followed app.
    :raise UserDataError: When no sync has fetched the list: it isn't known, rather than empty.
    """
    kind, called = _LISTS[step]
    require_loaded(connection, kind, f"no sync has fetched {called} yet", sync=step)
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


def _plan_sorting(
    engine: Engine,
    write: Write,
    wanted: Sequence[int],
    wishlisted: Collection[int],
    names: Mapping[int, str | None],
) -> WritePlan:
    """
    Work out which apps a wishlist category gains, or loses.

    :param engine: The profile database.
    :param write: The write.
    :param wanted: The apps, each once.
    :param wishlisted: The apps on the wishlist.
    :param names: The apps' names.
    :return: The plan.
    :raise UserDataError: When the wishlist has no such category and the write creates none, as a
        take-out never does, or when the name is blank or shared.
    """
    adding = write.action is WriteAction.CATEGORY_ADD
    name = clean_name(write.category, "wishlist category")
    found = find_category(engine, name)
    if found is None and not (write.create and adding):
        message = f"no wishlist category is called {name}"
        raise UserDataError(message, advice="add --create to create it" if adding else "")
    placed = found.apps if found else frozenset()
    off = [appid for appid in wanted if appid not in wishlisted] if adding else []
    return WritePlan(
        replace(write, category=(found and found.name) or name, create=found is None),
        [
            Planned(appid, names.get(appid), None)
            for appid in wanted
            if (appid in placed) != adding and (appid in wishlisted or not adding)
        ],
        [appid for appid in wanted if (appid in placed) == adding],
        off,
        found and found.categoryid,
    )


def _pages(engine: Engine) -> dict[int, str]:
    """
    Tell which apps were read for the user's tags, with any or with none.

    :param engine: The profile database.
    :return: When each one's store page was fetched, by appid.
    """
    loaded = select(LoadedAnswer.key, LoadedAnswer.fetched_at).where(
        LoadedAnswer.kind == str(Kind.APPLIED_TAGS)
    )
    with engine.connect() as connection:
        return {int(row.key): row.fetched_at for row in connection.execute(loaded)}


def _votes(connection: Connection, tagid: int | None) -> dict[int, str]:
    """
    Read what the user said of a tag, on the apps read for it.

    :param connection: The profile database.
    :param tagid: The tag.
    :return: By app, whether it is applied or reported.
    """
    said = select(AppliedTag.appid, AppliedTag.vote).where(AppliedTag.tagid == tagid)
    return {row.appid: row.vote for row in connection.execute(said)}


def _tagged(connection: Connection, tagid: int | None) -> tuple[set[int], set[int]]:
    """
    Tell which apps show a tag, of those whose tags the database has.

    Most of the catalog has none here: its light entries bring reviews alone.

    :param connection: The profile database.
    :param tagid: The tag.
    :return: The apps whose tags it has, and those of them that show this one.
    """
    known = connection.scalars(select(AppTag.appid).distinct())
    shown = connection.scalars(select(AppTag.appid).where(AppTag.tagid == tagid))
    return set(known), set(shown)


def _tag_named(engine: Engine, write: Write) -> tuple[str, int | None]:
    """
    Tell which tag a write names.

    :param engine: The profile database.
    :param write: The write.
    :return: The tag's name as Steam writes it, and its id; ``None`` for one it doesn't list, which
        the write may add.
    :raise UserDataError: When no tag has the name and the write may not add it, as only applying
        one may; when the name is blank; or when no sync has fetched Steam's tags.
    """
    if write.tagid is not None:
        return write.tag, write.tagid
    name = clean_name(write.tag, "tag")
    if (found := find_tag(engine, name)) is not None:
        return found.name, found.tagid
    message = f"Steam lists no tag called {name}"
    if write.action is not WriteAction.TAG_ADD:
        message = f"{message}, and none read so far is yours"
        raise UserDataError(message)
    if not write.create:
        raise UserDataError(message, advice="add --create to apply it all the same")
    return name, None


def _plan_tagging(
    engine: Engine, write: Write, wanted: Sequence[int], names: Mapping[int, str | None]
) -> WritePlan:
    """
    Work out which apps a tag is to be applied to, reported on or withdrawn from.

    An app no sync has read for the user's tags may hold any vote, so it counts as changing. So
    does one to report the tag on whose tags the database lacks, as it may show it.

    :param engine: The profile database.
    :param write: The write.
    :param wanted: The apps, each once.
    :param names: The apps' names.
    :return: The plan.
    :raise UserDataError: As :func:`_tag_named` raises it.
    """
    name, tagid = _tag_named(engine, write)
    read = _pages(engine)
    with engine.connect() as connection:
        votes = _votes(connection, tagid)
        known, shown = set[int](), set[int]()
        if (vote := _VOTES[write.action]) is TagVote.REPORTED:
            known, shown = _tagged(connection, tagid)
    if vote is None:
        in_place = {
            appid
            for appid in wanted
            if appid in read and votes.get(appid) != _TAKEN_BACK[write.action]
        }
    else:
        in_place = {appid for appid in wanted if votes.get(appid) == vote}
    without = (known - shown).intersection(wanted) - in_place
    changing = [
        Planned(
            appid,
            names.get(appid),
            # A withdrawal's name says what it loses, as an unfollow's does.
            {"vote": votes[appid]} if vote is not None and appid in votes else None,
        )
        for appid in wanted
        if appid not in in_place and appid not in without
    ]
    return WritePlan(
        replace(write, tag=name, tagid=tagid, create=tagid is None),
        changing,
        [appid for appid in wanted if appid in in_place],
        unread=sum(each.appid not in read for each in changing),
        untold=sum(vote is TagVote.REPORTED and each.appid not in known for each in changing),
        without_tag=[appid for appid in wanted if appid in without],
    )


def plan_write(engine: Engine, write: Write, appids: Iterable[int]) -> WritePlan:
    """
    Work out what a write would change, as the database has the account's lists.

    :param engine: The profile database, which is only read.
    :param write: The write.
    :param appids: The apps, each counted once; for a ranking, the wishlist's whole new order.
    :return: The apps it changes, and those already in place.
    :raise UserDataError: When no sync has fetched the list, or Steam's tags, the wishlist hasn't
        the category, or Steam the tag.
    """
    wanted = list(dict.fromkeys(appids))
    names: dict[int, str | None] = {}
    with engine.connect() as connection:
        held = {} if write.action in _VOTES else _held(connection, write.step)
        for chunk in batched(wanted, BATCH, strict=False):
            named = select(App.appid, app_name(App.name, App.appid)).where(App.appid.in_(chunk))
            names |= dict(connection.execute(named).all())
    if write.action in _VOTES:
        return _plan_tagging(engine, write, wanted, names)
    if write.action in _SORTING:
        return _plan_sorting(engine, write, wanted, held, names)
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
    transport: Transport, login: StoreLogin, report: WriteReport, batch: Sequence[Planned]
) -> frozenset[int]:
    """
    Ask Steam to change one app, to take a whole order, or to sort apps into a category.

    :param transport: Sends the request.
    :param login: The account's login.
    :param report: The report, with the change; it gains the id of a category or tag created.
    :param batch: The app, every app a ranking gives a new rank, or those a category takes.
    :return: The apps Steam passed over, though it took the request.
    """
    write, appid = report.write, batch[0].appid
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
        case WriteAction.CATEGORY_ADD | WriteAction.CATEGORY_REMOVE:
            report.categoryid, passed_over = await sort_in_category(
                transport,
                login.token,
                [each.appid for each in batch],
                write.category if report.categoryid is None else report.categoryid,
                remove=write.action is WriteAction.CATEGORY_REMOVE,
            )
            return passed_over
        case action:
            report.tagid = await vote_tag(
                transport, login, appid, write.tag, tagid=report.tagid, vote=_VOTES[action]
            )
    return frozenset()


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
            "category": write.category if write.action in _SORTING else None,
            "tag": write.tag if write.action in _VOTES else None,
        }
        for each in batch
    ]
    with writing(engine) as connection:
        added = connection.execute(insert(SteamWrite).returning(SteamWrite.writeid), rows)
        return list(added.scalars())


def _settle(engine: Engine, whys: Mapping[int, str | None]) -> None:
    """
    Log what Steam answered about apps.

    :param engine: The profile database.
    :param whys: By each app's row, why it failed, or ``None`` when Steam changed it.
    """
    row = update(SteamWrite).where(SteamWrite.writeid == bindparam("logged"))
    with writing(engine) as connection:
        connection.execute(
            row.values(outcome=bindparam("answered")),
            [
                {"logged": writeid, "answered": "done" if why is None else f"failed: {why}"}
                for writeid, why in whys.items()
            ],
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
    :param batch: The apps the request names.
    :param report: The report, which gains the apps once Steam answered.
    :param now: Tells the time, in UTC.
    :return: Why it failed, or ``None`` when Steam took it, even if it passed over some apps.
    :raise FailureStreakError: When the host stopped at this request, which is logged as failed.
    :raise sqlalchemy.exc.OperationalError: When another program holds the database: before the
        request is sent, or after, which leaves its apps logged as unanswered.
    """
    writeids = _log(engine, report.write, batch, now())
    why: str | None = None
    stopped: FailureStreakError | None = None
    passed_over: frozenset[int] = frozenset()
    try:
        passed_over = await _send(transport, login, report, batch)
    except FailureStreakError as error:
        cause = error.__cause__
        stopped, why = error, cause.reason if isinstance(cause, RequestFailedError) else str(error)
    except (WriteRefusedError, RequestFailedError) as error:
        why = error.reason
        report.refused = isinstance(error, WriteRefusedError) and error.outright
    whys = [
        _PASSED_OVER[report.write.action] if each.appid in passed_over else why for each in batch
    ]
    for each, reason in zip(batch, whys, strict=True):
        if reason is None:
            report.done.append(each.appid)
        else:
            report.failed.append(f"{each} ({reason})")
    _settle(engine, dict(zip(writeids, whys, strict=True)))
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
    in_a_row: int = 0,
) -> int:
    """
    Change the apps in turn, until ten in a row fail for more than what Steam says of one app.

    A ranking's apps go together: an order is taken or refused whole. A category's go by 256, and
    a request that fails to create one ends the run: asked again by name, Steam could make two.

    :param transport: Sends the requests.
    :param login: The account's login.
    :param engine: The profile database.
    :param changing: The apps.
    :param report: The report, which gains each app once Steam answered, and why the run ended.
    :param now: Tells the time, in UTC.
    :param progress: Shows the write as a part named after its action.
    :param in_a_row: How many changes failed so in a row before these, as a tag run's last batch
        tells.
    :return: How many failed so in a row at the end: ten when that ended the run.
    """
    # ponytail: one request took 3,019 apps (checked 2026-12-16); split an order if Steam caps it.
    size = len(changing) if report.write.action is WriteAction.WISHLIST_RANK else 1
    if sorting := report.write.action in _SORTING:
        size = CATEGORY_BATCH
    with showing(progress, str(report.write.action), len(changing)) as part:
        for batch in batched(changing, size, strict=False):
            why = await _change(transport, login, engine, batch, report, now=now)
            part.advance(len(batch))
            if report.write.create and sorting and report.categoryid is None:
                return in_a_row
            in_a_row = 0 if why is None or why in ABOUT_ONE_APP else in_a_row + 1
            if in_a_row == _REFUSED:
                report.fetches.stopped.append(
                    f"Steam refused {in_a_row} changes in a row, the last one with: {why}"
                )
                return in_a_row
    return in_a_row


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


def _unsorted(engine: Engine, report: WriteReport) -> int:
    """
    Count the apps Steam said it put in a category, or took out, that don't show so.

    The category is found by its id: its name may have changed, or become another's too.

    :param engine: The profile database, with the wishlist as fetched after the write.
    :param report: The report.
    :return: How many; none of an app that left the wishlist since, or of a category that went.
    """
    categoryid = report.categoryid
    placed = select(WishlistItemCategory.appid).where(
        WishlistItemCategory.categoryid == categoryid
    )
    with engine.connect() as connection:
        listed = connection.scalar(
            select(WishlistCategory.categoryid).where(WishlistCategory.categoryid == categoryid)
        )
        members = set(connection.scalars(placed))
        wishlisted = set(connection.scalars(select(WishlistItem.appid)))
    if listed is None:
        return 0
    adding = report.write.action is WriteAction.CATEGORY_ADD
    return sum(appid in wishlisted and (appid in members) != adding for appid in report.done)


def _unshown(engine: Engine, report: WriteReport, read: Collection[int]) -> int:
    """
    Count the apps whose tag Steam said it changed, and whose page doesn't show it.

    :param engine: The profile database, with the pages as read after the write.
    :param report: The report.
    :param read: The apps whose page was read again; of the others nothing is known.
    :return: How many.
    """
    with engine.connect() as connection:
        votes = _votes(connection, report.tagid)
    vote = _VOTES[report.write.action]
    return sum(appid in read and votes.get(appid) != vote for appid in report.done)


async def _fetch(
    profile: OpenProfile,
    transport: Transport,
    token: str,
    step: Step,
    *,
    now: Callable[[], datetime],
    progress: Progress,
    apps: Collection[int] | None = None,
) -> SyncReport:
    """
    Fetch one of the account's lists, or the user's tags on some apps, whatever its age.

    :param profile: The open profile.
    :param transport: Sends the requests.
    :param token: The account's access token.
    :param step: The step of a sync that fetches it.
    :param now: Tells the time, in UTC.
    :param progress: Shows the step.
    :param apps: The apps whose store pages to read for the user's tags; a list names none.
    :return: What it did and found.
    """
    return await sync(
        profile,
        transport,
        steps={step},
        force=True,
        access_token=token,
        now=now,
        progress=progress,
        apps=apps,
    )


class _Fetch(Protocol):
    """Fetches the user's tags on some apps, as :func:`_fetch` given all but them does."""

    async def __call__(self, *, apps: Collection[int]) -> SyncReport:
        """
        Fetch them.

        :param apps: The apps whose store pages to read.
        :return: What it did and found.
        """


class _Change(Protocol):
    """Sends changes, as :func:`_change_all` given its transport, login and engine does."""

    async def __call__(
        self, changing: Sequence[Planned], report: WriteReport, *, in_a_row: int
    ) -> int:
        """
        Send them.

        :param changing: The apps.
        :param report: The report, which gains each app once Steam answered.
        :param in_a_row: How many changes failed in a row before these.
        :return: How many failed in a row at the end.
        """


async def _read_pages(
    profile: OpenProfile,
    fetch: _Fetch,
    fetches: SyncReport,
    appids: Collection[int],
) -> set[int]:
    """
    Read apps' store pages for the user's tags, and tell which of them could be.

    :param profile: The open profile.
    :param fetch: Fetches the tags of the ``apps`` it is given.
    :param fetches: The report, which gains what it did.
    :param appids: The apps.
    :return: Those whose page was read now: what an older sync read of the others may be gone.
    """
    before = _pages(profile.engine)
    with _telling(fetches):
        fetches.merge(await fetch(apps=appids))
    after = _pages(profile.engine)
    odd = {each.key for each in fetches.load.malformed if each.kind == Kind.APPLIED_TAGS}
    return {
        appid
        for appid in appids
        if after.get(appid) != before.get(appid) and str(appid) not in odd
    }


async def _apply_tag(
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
    Change the user's tag on apps, each in a request of its own, between two looks at its page.

    The run goes :data:`TAG_BATCH` apps at a time: it reads their pages, sends what changes, and
    reads those pages again before the next apps. An app whose page can't be read isn't sent, and
    doesn't stop the others.

    :param profile: The open profile.
    :param transport: Sends the requests.
    :param token: The account's access token.
    :param write: The change.
    :param appids: The apps to change.
    :param now: Tells the time, in UTC.
    :param progress: Shows the fetches, and the write as a part named after its action.
    :return: What became of each app.
    :raise sqlalchemy.exc.OperationalError: When the database fails for anything but a lock.
    """
    fetch = partial(_fetch, profile, transport, token, write.step, now=now, progress=progress)
    change = partial(
        _change_all,
        transport,
        StoreLogin.new(profile.settings.steamid, token),
        profile.engine,
        now=now,
        progress=progress,
    )
    wanted = list(dict.fromkeys(appids))
    report = WriteReport(write, [], 0, SyncReport())
    in_a_row = 0  # the changes Steam refused in a row, which count across batches
    for start in range(0, len(wanted), TAG_BATCH):
        batch = wanted[start : start + TAG_BATCH]
        streak = await _tag_batch(profile, fetch, change, batch, report, in_a_row=in_a_row)
        if streak is None:
            report.unsent += len(wanted) - start - len(batch)
            break
        in_a_row = streak
    return report


async def _tag_batch(
    profile: OpenProfile,
    fetch: _Fetch,
    change: _Change,
    apps: Sequence[int],
    report: WriteReport,
    *,
    in_a_row: int,
) -> int | None:
    """
    Change the user's tag on some apps of a run, between two looks at their pages.

    :param profile: The open profile.
    :param fetch: Fetches the tags of the ``apps`` it is given.
    :param change: Sends the changes it is given, as :func:`_change_all` does.
    :param apps: The apps, each once.
    :param report: The run's report, which gains what became of them.
    :param in_a_row: How many changes Steam refused in a row before them.
    :return: How many changes it refused in a row after them; ``None`` when the run is to end.
    :raise sqlalchemy.exc.OperationalError: When the database fails for anything but a lock.
    """
    fetches = report.fetches
    read = await _read_pages(profile, fetch, fetches, apps)
    if fetches.stopped or any(SIGNED_OUT in each for each in fetches.failed):
        report.unsent += len(apps)
        return None
    if not read:
        report.unsent += len(apps)
        return in_a_row
    try:
        plan = plan_write(profile.engine, report.write, [appid for appid in apps if appid in read])
    except UserDataError as error:  # the user's own tag is gone from the apps since the preview
        fetches.stopped.append(str(error))
        report.unsent += len(apps)
        return None
    if report.tagid is None:
        report.write, report.tagid = plan.write, plan.write.tagid
    report.unchanged += plan.unchanged
    report.without_tag += plan.without_tag
    answered = len(report.done) + len(report.failed)  # by the batches before
    if plan.changing:
        with _telling(fetches):
            in_a_row = await change(plan.changing, report, in_a_row=in_a_row)
    count = len(report.done) + len(report.failed) - answered
    sent = [each.appid for each in plan.changing[:count]]
    report.unsent += len(apps) - len(plan.unchanged) - len(plan.without_tag) - len(sent)
    report.replaced += len(
        set(report.done).intersection(each.appid for each in plan.changing if each.before)
    )
    if sent:
        read = await _read_pages(profile, fetch, fetches, sent)
        report.misplaced += _unshown(profile.engine, report, read)
    return None if fetches.stopped else in_a_row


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
    Change the account's list on Steam, logging each app: one by one, or a request's together.

    An app Steam refuses, or whose request fails, doesn't stop the others; ten in a row do, unless
    Steam has no such apps or they are so already, and so does a host that stops, or another
    program holding the database. Without the list as Steam has it now, or the category the user
    agreed to, nothing is sent.
    Cancelled, it sends nothing more, and the log keeps every app sent, with what it loses.

    :param profile: The open profile.
    :param transport: Sends the requests.
    :param token: The account's access token.
    :param write: The change.
    :param appids: The apps to change; for a ranking, the wishlist's whole new order.
    :param now: Tells the time, in UTC.
    :param progress: Shows the fetches, and the write as a part named after its action.
    :return: What became of each app.
    """
    if write.action in _VOTES:
        return await _apply_tag(
            profile, transport, token, write, appids, now=now, progress=progress
        )
    fetch = partial(_fetch, profile, transport, token, write.step, now=now, progress=progress)
    fetches = SyncReport()
    with _telling(fetches):
        fetches.merge(await fetch())
    if fetches.unread:
        return WriteReport(write, [], len(set(appids)), fetches)
    try:
        plan = plan_write(profile.engine, write, appids)
    except UserDataError as error:  # the category is gone since the preview
        fetches.stopped.append(str(error))
        return WriteReport(write, [], len(set(appids)), fetches)
    report = WriteReport(
        plan.write,
        plan.unchanged,
        len(plan.changing),
        fetches,
        off_wishlist=plan.off_wishlist,
        categoryid=plan.categoryid,
    )
    if not plan.changing:
        return report
    login = StoreLogin.new(profile.settings.steamid, token)
    with _telling(fetches):
        await _change_all(
            transport, login, profile.engine, plan.changing, report, now=now, progress=progress
        )
    report.unsent = len(plan.changing) - len(report.done) - len(report.failed)
    with _telling(fetches):
        fetches.merge(await fetch())
    if report.done and not fetches.unread:
        if write.action is WriteAction.WISHLIST_RANK:
            report.misplaced = _misplaced(profile.engine, plan.changing)
        elif write.action in _SORTING:
            report.misplaced = _unsorted(profile.engine, report)
    return report


async def apply_category_change(
    profile: OpenProfile,
    transport: Transport,
    token: str,
    change: CategoryChange,
    *,
    now: Callable[[], datetime],
    progress: Progress,
) -> tuple[str | None, SyncReport]:
    """
    Rename a wishlist category, or turn its notifications on or off, then fetch the wishlist.

    It names no app, so the log keeps nothing of it. The wishlist is fetched after a failure too,
    as Steam's answer may be all that was lost.

    :param profile: The open profile.
    :param transport: Sends the requests.
    :param token: The account's access token.
    :param change: The change.
    :param now: Tells the time, in UTC.
    :param progress: Shows the fetch.
    :return: Why it failed, or ``None`` when Steam made the change; and what the fetch did.
    """
    why: str | None = None
    categoryid = change.category.categoryid
    try:
        if isinstance(change.to, str):
            await rename_category(transport, token, categoryid, change.to)
        else:
            await notify_category(transport, token, categoryid, on=change.to)
    except (WriteRefusedError, FetchError) as error:
        why = str(error)
    fetches = SyncReport()
    with _telling(fetches):
        fetches.merge(
            await _fetch(profile, transport, token, Step.WISHLIST, now=now, progress=progress)
        )
    return why, fetches
