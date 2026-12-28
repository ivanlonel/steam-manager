"""
The sync: fetch what is stale, archive it as it arrives, and load it after each step.

Steps run in a fixed order, since each reads what the earlier ones loaded. A request that fails
skips its unit of work and is reported; a host that keeps failing ends the step that was
running and gets no more requests, while the later steps go on. Requests in a row that no host
answers, as offline, stop every host: each later step then ends at its first request. A sync run
again continues from what the archive holds.
"""

# pylint: disable=too-many-lines  # one runner per step of a sync, sharing its state

import asyncio
import itertools
import json
import logging
from collections import Counter, deque
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from operator import attrgetter
from typing import TYPE_CHECKING, Final, Protocol, Self, override

from pydantic import ValidationError
from sqlalchemy import func, select, union

from steam_manager.answers import Answer, Kind
from steam_manager.archive import CorruptAnswerError
from steam_manager.augmented_steam import (
    AUGMENTED_ALL_INTERVAL,
    AUGMENTED_INTERVAL,
    AUGMENTED_STEAM,
    MAX_HOUR_WAIT,
    augmented_app,
)
from steam_manager.db.account_apps import ACCOUNT_APPS
from steam_manager.db.schema.account import AppliedTag, WishlistItem
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.classification import AppGenre
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.schema.licenses import License, PackageApp
from steam_manager.db.schema.lookups import Genre
from steam_manager.db.schema.relations import AppDlc, AppDlcDependency, AppRelated
from steam_manager.db.schema.reviews import AppReviewSummary
from steam_manager.db.user_tables import SteamWrite
from steam_manager.igdb import (
    IGDB,
    IGDB_BATCH,
    TwitchRefusedError,
    app_token,
    igdb_apps,
    revoke_token,
)
from steam_manager.itad import ITAD, ITAD_BATCH, ItadRefusedError, itad_apps
from steam_manager.loader import LoadReport, load
from steam_manager.loader.reviews import EXACT_UP_TO
from steam_manager.steam.account import (
    ACHIEVEMENTS_BATCH,
    SIGNED_OUT,
    achievement_progress,
    applied_tags,
    game_notes,
    games_with_notes,
    last_played_times,
    notes_key,
    owned_games,
    private_apps,
    store_userdata,
    wishlist_categories,
    wishlist_memberships,
)
from steam_manager.steam.client import Anonymous, LogonRefusedError, SteamClient
from steam_manager.steam.community import followed_apps, wishlist
from steam_manager.steam.library_collections import CollectionsFileError, library_collections
from steam_manager.steam.models.licenses import LicensesAnswer
from steam_manager.steam.models.listing import ListingAnswer
from steam_manager.steam.packages import PRODUCTS_BATCH, app_info, package_info
from steam_manager.steam.reviews import exact_review_answers, review_histogram
from steam_manager.steam.store import (
    API_LANGUAGES,
    BATCH_SIZE,
    PAGE_SIZE,
    ListingMismatchError,
    app_genres,
    current_players,
    get_items,
    list_apps,
    store_categories,
    tag_list,
)
from steam_manager.steam.webapi import STEAM
from steam_manager.transport import FailureStreakError, RequestFailedError, ThrottledError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Generator, Iterable, Sequence
    from collections.abc import Set as AbstractSet
    from contextlib import AbstractContextManager
    from pathlib import Path

    from sqlalchemy import CompoundSelect, Connection, Select

    from steam_manager.archive import Archive
    from steam_manager.igdb import TwitchApp
    from steam_manager.itad import ItadKey
    from steam_manager.profiles import OpenProfile
    from steam_manager.transport import Transport

# The docs list only these; the names imported from SQLAlchemy stay out of them.
__all__ = [
    "ARCHIVE_CHUNK",
    "QUIET",
    "Part",
    "Progress",
    "Step",
    "SyncReport",
    "fetch_full_catalog",
    "last_write",
    "showing",
    "stale",
    "sync",
]

_LOGGER: Final = logging.getLogger(__name__)

ARCHIVE_CHUNK: Final = 100
"""Answers asked one app at a time that are archived together, so a stop loses few."""
FAILED_BATCHES: Final = 3
"""
Failed batches in a row that end the licenses, app-info, itad and igdb steps: each batch's requests
are retried, and a host failing every one would otherwise add its backoff to each batch left.
"""
_NEVER: Final = datetime.min.replace(tzinfo=UTC)
"""When an answer never archived was fetched, for ordering: before any other."""
_WRITES: Final = {
    Kind.WISHLIST: (
        "wishlist add",
        "wishlist remove",
        "wishlist rank",
        "category add",
        "category remove",
    ),
    Kind.FOLLOWED_APPS: ("follow", "unfollow"),
    Kind.STORE_USERDATA: ("ignore", "unignore"),
    Kind.APPLIED_TAGS: ("tag add", "tag remove", "tag report", "tag unreport"),
}
"""The Steam writes that change each list, or an app's tags, as the write log names them."""

# The apps the account apps point at, one level deep: an included app comes with its short
# record, and bundles are out. The parent game sits on the app's own row; a DLC's page names
# the DLC it requires.
_REFERENCES: Final[CompoundSelect[int]] = union(
    select(AppRelated.related_appid).where(
        AppRelated.appid.in_(ACCOUNT_APPS), AppRelated.kind != "included_app"
    ),
    select(AppDlc.dlc_appid).where(AppDlc.appid.in_(ACCOUNT_APPS)),
    select(AppDlcDependency.dependency_appid).where(AppDlcDependency.appid.in_(ACCOUNT_APPS)),
    select(App.parent_appid).where(App.appid.in_(ACCOUNT_APPS), App.parent_appid.is_not(None)),
)
_LICENSED: Final[Select[int]] = select(PackageApp.appid).where(
    PackageApp.packageid.in_(select(License.packageid))
)
"""The apps of the account's licenses, ended ones included: the store names only half of them."""


class Step(StrEnum):
    """A part of the sync, named as the command line names it."""

    LOOKUPS = "lookups"
    """The names of the store categories and the tags."""
    WISHLIST = "wishlist"
    """The account's wishlist."""
    FOLLOWED = "followed"
    """The apps the account follows."""
    IGNORED = "ignored"
    """The apps the account ignores in the store; only when signed in."""
    LIBRARY = "library"
    """
    The library, play times, private apps and the games with notes, then each owned app's
    achievement progress and each game's notes; only when signed in.
    """
    APPLIED_TAGS = "applied-tags"
    """
    The tags the user applied or reported, from the store page of each app known to have one, or
    of each chosen app; only when signed in.
    """
    LICENSES = "licenses"
    """
    What each package the account has a license of holds, asked without the account; only when
    signed in, as the licenses themselves come whenever the sign-in is renewed.
    """
    COLLECTIONS = "collections"
    """
    The library collections that the Steam client on this computer keeps in a file: no server is
    asked anything.
    """
    APP_INFO = "app-info"
    """
    What Steam tells its own client of each account app, each app of the account's licenses, or
    each chosen app: how large it is, how it starts, where its saves are. It is asked without the
    account.
    """
    AUGMENTED = "augmented"
    """
    HowLongToBeat's times, player peaks, critic and user scores and widescreen grades for the
    account apps, or the chosen apps, from Augmented Steam; only for a profile that opted in. It
    starts once the account lists are loaded and runs alongside the later steps.
    """
    CATALOG = "catalog"
    """Each country's listing, and a light entry per app listed."""
    APPS = "apps"
    """Full entries for the account apps and the apps they reference, and their figures."""
    ITAD = "itad"
    """
    IsThereAnyDeal's prices for the account apps, or the chosen apps, in the home country; only
    for a profile that turned it on and keeps a key. It runs once the apps are fetched, so each
    has its row.
    """
    IGDB = "igdb"
    """
    IGDB's game and time to beat for every app in the catalog; only for a profile that keeps a
    Twitch app. It runs once the apps are fetched, so an app tracked before any sync is asked.
    """
    REVIEWS = "reviews"
    """Exact review totals and review histograms."""


class Part(Protocol):
    """One part of a run's progress, open until it ends; parts may overlap."""

    def resize(self, total: int) -> None:
        """
        Set the part's total once it is known, as a listing learns it from its first page.

        :param total: The total.
        """

    def advance(self, done: int) -> None:
        """
        Advance the part.

        :param done: How much more is done.
        """

    def fail(self) -> None:
        """Mark the part failed; it still ends."""

    def end(self) -> None:
        """End the part."""


class Progress(Protocol):
    """What a sync tells of its progress, a part at a time, for the command line to show."""

    def begin(self, part: str, total: int | None) -> Part:
        """
        Begin a part.

        :param part: Its name, such as ``catalog BR``.
        :param total: How much it has to do; ``None`` until a listing knows, and for a load.
        :return: The part, to advance and end.
        """


class _Quiet(Progress, Part):
    """A progress that shows nothing, and is each of its own parts."""

    @override
    def begin(self, part: str, total: int | None) -> Part:
        """
        Show nothing.

        :param part: The part's name.
        :param total: Its total.
        :return: This progress, as the part.
        """
        return self

    @override
    def resize(self, total: int) -> None:
        """
        Show nothing.

        :param total: The part's new total.
        """

    @override
    def advance(self, done: int) -> None:
        """
        Show nothing.

        :param done: How many more are done.
        """

    @override
    def fail(self) -> None:
        """Show nothing."""

    @override
    def end(self) -> None:
        """Show nothing."""


QUIET: Final[Progress] = _Quiet()
"""The progress a sync shows by default: none."""


@contextmanager
def showing(progress: Progress, name: str, total: int | None) -> Generator[Part]:
    """
    Show a part of a run while the block runs.

    :param progress: The run's progress.
    :param name: The part's name.
    :param total: How much it has to do, or ``None``.
    :yield: The part; it ends with the block, however the block ends, failed when the block
        raised an error or Ctrl-C interrupted it. A cancellation, which a sync's first Ctrl-C
        is, doesn't fail it: a load raises its cancellation only once it has ended, and a step's
        count tells how far it got.
    :raise Exception: What the block raised, once the part is marked failed.
    :raise KeyboardInterrupt: When Ctrl-C stopped the block, once the part is marked failed.
    """
    part = progress.begin(name, total)
    try:
        yield part
    except Exception, KeyboardInterrupt:
        part.fail()
        raise
    finally:
        part.end()


@dataclass
class SyncReport:  # pylint: disable=too-many-instance-attributes  # a field per line it reports
    """What a sync fetched, what failed, and what its loads found."""

    fetched: Counter[str] = field(default_factory=Counter)
    """Answers archived, by kind."""
    failed: list[str] = field(default_factory=list)
    """What failed after its retries, by name alone: a request's endpoint, or the client's file."""
    load: LoadReport = field(default_factory=LoadReport)
    """What every load of the sync did and found, added up."""
    stopped: list[str] = field(default_factory=list)
    """
    Why requests to a host, or a step's batches, stopped: one line per host or step that kept
    failing; the later steps went on without it.
    """
    waiting: int = 0
    """
    Stale account apps, or chosen apps, the augmented step didn't ask about. The next sync of
    them asks the apps never asked first, then those whose answers are oldest.
    """
    paused: int = 0
    """
    The seconds of the pause Augmented Steam's server asked for, longer than its hour, that ended
    the augmented step; 0 when none did.
    """
    unlicensed: bool = False
    """
    Whether the licenses step asked nothing because the archive holds no licenses it can read, as
    when the sign-in wasn't renewed yet.
    """
    uncollected: bool = False
    """
    Whether the collections step found none of the account's, as on a computer where its owner
    never signed in to Steam.
    """
    igdb_refused: str = ""
    """Why Twitch refused the Twitch app's client ID and secret, which ended the igdb step."""
    igdb_unlisted: bool = False
    """
    Whether the igdb step asked nothing because no store's catalog is listed yet: IGDB would have
    learned the account's apps alone.
    """
    itad_refused: str = ""
    """
    Why IsThereAnyDeal refused the key, which ended the itad step, such as ``the key was refused
    (HTTP 403)``.
    """
    chosen: bool = False
    """Whether chosen apps stood in for the account apps: only a sync of them asks what waits."""

    @property
    def unread(self) -> bool:
        """Whether a request failed, a host stopped, or an answer couldn't be read."""
        return bool(self.failed or self.stopped or self.load.malformed)

    def merge(self, after: Self) -> None:
        """
        Add a later fetch of the same lists; a host that stopped before is told once.

        :param after: The report of the later one.
        """
        self.fetched.update(after.fetched)
        self.failed += after.failed
        self.stopped += [line for line in after.stopped if line not in self.stopped]
        self.load.merge(after.load)


def _now() -> datetime:
    """
    Tell the time.

    :return: Now, in UTC.
    """
    return datetime.now(UTC)


def _logged(written_at: str) -> datetime:
    """
    Read a time of the write log.

    :param written_at: The time, as the log keeps it.
    :return: It, in UTC and in whole seconds.
    """
    return datetime.fromisoformat(f"{written_at}+00:00")


def _older(fetched: datetime, written: datetime) -> bool:
    """
    Tell whether an answer may have come before a write.

    :param fetched: When it arrived.
    :param written: When the write was sent, by the log.
    :return: Whether it may have: the log counts in seconds, so one of the same second may.
    """
    return fetched.replace(microsecond=0) <= written


def last_write(connection: Connection, kind: Kind) -> datetime | None:
    """
    Tell when one of the account's lists was last sent a change, as the write log has it.

    :param connection: The profile database.
    :param kind: The list's kind.
    :return: The time, in UTC and in whole seconds, or ``None`` when no change was sent.
    """
    query = select(func.max(SteamWrite.written_at)).where(SteamWrite.action.in_(_WRITES[kind]))
    written = connection.scalar(query)
    return None if written is None else _logged(written)


def stale(
    archive: Archive,
    kind: Kind,
    keys: Iterable[str],
    *,
    country: str,
    max_age: timedelta,
    now: datetime,
    source: str = STEAM,
) -> list[str]:
    """
    Pick the keys whose answer is missing, or as old as *max_age* or older.

    :param archive: The raw archive.
    :param kind: The answers' kind.
    :param keys: The keys to look at.
    :param country: The store country the answers were asked in, or ``""``.
    :param max_age: How old an answer may be and still be fresh, exclusive.
    :param now: The time to measure ages from.
    :param source: Whose answers count; an import's never make a fetch fresh.
    :return: The stale keys, in the order given.
    """
    fetched = archive.fetched_at(source, kind, country=country)
    return [key for key in keys if key not in fetched or now - fetched[key] >= max_age]


class _Sync:  # pylint: disable=too-many-instance-attributes  # a run's options, state and report
    """One run of the sync: what it archived since its last load, and its report."""

    def __init__(
        self,
        profile: OpenProfile,
        transport: Transport,
        *,
        force: bool,
        now: Callable[[], datetime],
        progress: Progress,
        augmented_all: bool = False,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        chosen: frozenset[int] | None = None,
    ) -> None:
        """
        Prepare a run.

        :param profile: The open profile.
        :param transport: Sends the requests.
        :param force: Whether to fetch fresh answers too.
        :param now: Tells the time staleness is measured from.
        :param progress: Shows each part of the run.
        :param augmented_all: Whether the augmented step asks every stale app, paced to the
            server's limit, and the run waits for it.
        :param sleep: Waits out the server's hour.
        :param chosen: The apps the per-app steps ask about instead of the account apps, or
            ``None``.
        """
        self._profile = profile
        self._transport = transport
        self._force = force
        self._now = now
        self._progress = progress
        self._augmented_all = augmented_all
        self._sleep = sleep
        self._chosen = chosen
        self._pending: list[Answer] = []
        self._unloaded = False
        self._rest_done = asyncio.Event()
        self._background: asyncio.Task[None] | None = None
        # The fields beside batched answers' items logged so far: each is logged once a run.
        self._reported: set[str] = set()
        self.report: SyncReport = SyncReport(chosen=chosen is not None)
        """What the run fetched, what failed, and what its loads found."""

    async def run(self, steps: Iterable[Callable[[], Awaitable[None]]]) -> SyncReport:
        """
        Run steps in order, loading after each, then wait for the augmented step if it started.

        A host that keeps failing ends only its step; when every host stops, as offline, each
        later step ends at its first request.

        :param steps: The steps.
        :return: The report.
        """
        try:
            for step in steps:
                await self._stopping(step())
                await self._load()
            self._rest_done.set()
            if self._background is not None:
                await self._stopping(self._background)
                await self._load()
        finally:
            # Ctrl-C, or a step that raised: what the augmented step got is archived below.
            background = self._background
            if background is not None and not background.done():
                background.cancel()
                with suppress(asyncio.CancelledError):
                    await background
            elif background is not None and not background.cancelled():
                # Read, so asyncio doesn't log it: the error that ended the run propagates.
                background.exception()
            self._flush()
        return self.report

    async def _stopping(self, work: Awaitable[None]) -> None:
        """
        Await a step, recording the host that stopped it, if one did.

        :param work: The step.
        """
        try:
            await work
        except FailureStreakError as error:
            # The transport refuses that host, or every host, from now on; the later steps go on,
            # and one that asks a stopped host ends at once.
            if str(error) not in self.report.stopped:
                self.report.stopped.append(str(error))

    def _part(self, name: str, total: int | None) -> AbstractContextManager[Part]:
        """
        Show a part of the run while the block runs.

        :param name: The part's name.
        :param total: How much it has to do, or ``None``.
        :return: What :func:`showing` returns.
        """
        return showing(self._progress, name, total)

    def _stale(
        self, kind: Kind, keys: Iterable[str], country: str = "", *, source: str = STEAM
    ) -> list[str]:
        """
        Pick the keys this run fetches: the stale ones, or all of them when forced.

        :param kind: The answers' kind.
        :param keys: The keys to look at.
        :param country: The store country, or ``""``.
        :param source: Whose answers count.
        :return: The keys to fetch, in the order given.
        """
        if self._force:
            return list(keys)
        return stale(
            self._profile.archive,
            kind,
            keys,
            country=country,
            max_age=self._profile.settings.max_age(kind),
            now=self._now(),
            source=source,
        )

    def _stale_list(self, kind: Kind) -> list[str]:
        """
        Pick one of the account's lists when it is stale, or older than its last Steam write.

        A write fetches its list before and after, so only one cut off in between leaves it so.

        :param kind: The list's kind.
        :return: The account's SteamID64, the list's key, or nothing while it is fresh.
        """
        key = str(self._profile.settings.steamid)
        if found := self._stale(kind, [key]):
            return found
        with self._profile.engine.connect() as connection:
            written = last_write(connection, kind)
        if written is None:
            return []
        fetched = self._profile.archive.fetched_at(STEAM, kind, country="")[key]
        return [key] if _older(fetched, written) else []

    def _flush(self) -> None:
        """Archive the answers waiting, in one transaction."""
        if self._pending:
            self._profile.archive.put(self._pending)
            self.report.fetched.update(str(answer.kind) for answer in self._pending)
            self._pending.clear()
            self._unloaded = True

    def _add(self, answers: Iterable[Answer], *, chunk: int = ARCHIVE_CHUNK) -> None:
        """
        Queue answers for the archive, archiving the queue once it holds a chunk.

        :param answers: The answers.
        :param chunk: How many answers to archive at a time.
        """
        self._pending.extend(answers)
        if len(self._pending) >= chunk:
            self._flush()

    def _failed(self, error: Exception) -> None:
        """
        Report a unit of work that failed; the step goes on without it.

        :param error: Why it failed; its message names the endpoint, never the full URL, or the
            Steam client's file, never its folder.
        """
        self.report.failed.append(str(error))

    async def _load(self) -> None:
        """
        Load what was archived since the last load, in a thread: SQLite's writer blocks.

        :raise asyncio.CancelledError: When the sync is cancelled: once the load has ended, however
            often the sync is cancelled meanwhile, and whatever the load raised.
        """
        self._flush()
        if not self._unloaded:
            return
        self._unloaded = False
        with self._part("loading", None):
            # A future, not a task: asyncio.run cancels every task on a second Ctrl-C.
            loading = asyncio.get_running_loop().run_in_executor(
                None,
                partial(
                    load,
                    self._profile.archive,
                    self._profile.engine,
                    countries=self._profile.settings.countries,
                ),
            )
            try:
                found = await asyncio.shield(loading)
            except asyncio.CancelledError:
                # The thread can't stop halfway: the part ends once the load has.
                while not loading.done():
                    with suppress(asyncio.CancelledError):
                        await asyncio.wait([loading])
                loading.exception()  # read: the interrupt outranks what the load raised
                raise
        self.report.load.merge(found)

    def _counted(self, failed: int, source: str, part: Part, *, answered: bool) -> int:
        """
        Count a step's failed batches in a row, ending its part once there are too many.

        :param failed: The failed batches in a row before it.
        :param source: Who failed them, as the summary names it, such as ``IGDB``.
        :param part: The step's progress, failed once the step ends.
        :param answered: Whether the batch was answered.
        :return: The failed batches in a row now: :data:`FAILED_BATCHES` ends the step.
        """
        if answered:
            return 0
        failed += 1
        if failed == FAILED_BATCHES:
            part.fail()
            self.report.stopped.append(f"stopping {source}'s batches: {failed} failed in a row")
        return failed

    async def _one(self, request: Awaitable[Answer | Sequence[Answer]]) -> bool:
        """
        Archive the answer of one request, or its answers, or report its failure.

        :param request: The request.
        :return: Whether it was answered.
        """
        try:
            found = await request
        except RequestFailedError as error:
            self._failed(error)
            return False
        self._add([found] if isinstance(found, Answer) else found)
        return True

    async def _ask_each(
        self,
        part: str,
        requests: Sequence[Callable[[], Awaitable[Answer | Sequence[Answer]]]],
        *,
        stop: bool = False,
    ) -> bool:
        """
        Ask requests one at a time as one part, archiving each answer or reporting its failure.

        :param part: The part's name.
        :param requests: Each request, made when its turn comes.
        :param stop: Whether a failure ends the part, leaving the requests after it unasked.
        :return: Whether every request was answered.
        """
        with self._part(part, len(requests)) as shown:
            for request in requests:
                if not await self._one(request()) and stop:
                    return False
                shown.advance(1)
        return True

    async def lookups(self) -> None:
        """Fetch the names of the store categories and of the tags, in the profile's language."""
        language = self._profile.settings.language
        elanguage = API_LANGUAGES[language]
        requests: list[Callable[[], Awaitable[Answer]]] = []
        if self._stale(Kind.STORE_CATEGORIES, [str(elanguage)]):
            requests.append(partial(store_categories, self._transport, elanguage=elanguage))
        if self._stale(Kind.TAGS, [language]):
            requests.append(partial(tag_list, self._transport, language=language))
        await self._ask_each("lookups", requests)

    async def wishlist(self, token: str | None) -> None:
        """
        Fetch the account's wishlist, and signed in, its categories and each app's.

        :param token: The account's access token, which reads a private profile's wishlist too,
            or ``None``.
        """
        settings = self._profile.settings
        steamid = settings.steamid
        listed = self._stale_list(Kind.WISHLIST)
        requests: list[Callable[[], Awaitable[Answer | Sequence[Answer]]]] = [
            partial(wishlist, self._transport, steamid, token=token) for _ in listed
        ]
        if token is not None:
            requests += [
                partial(wishlist_categories, self._transport, steamid, token)
                # With the wishlist too: an app's category no list names yet would be dropped.
                for _ in listed or self._stale(Kind.WISHLIST_CATEGORIES, [str(steamid)])
            ]
            # One request answers every app: asked with the wishlist, or when an app's is stale.
            apps = map(str, sorted(self._appids(select(WishlistItem.appid))))
            if listed or self._stale(Kind.WISHLIST_ITEM_CATEGORIES, apps):
                requests.append(
                    partial(
                        wishlist_memberships,
                        self._transport,
                        steamid,
                        token,
                        language=settings.language,
                        country=settings.home_country,
                    )
                )
        await self._ask_each("wishlist", requests)

    async def followed(self) -> None:
        """Fetch the apps the account follows."""
        keys = self._stale_list(Kind.FOLLOWED_APPS)
        requests = [partial(followed_apps, self._transport, int(key)) for key in keys]
        await self._ask_each("followed", requests)

    async def ignored(self, token: str) -> None:
        """
        Fetch the apps the account ignores in the store, from its userdata.

        :param token: The account's access token.
        """
        keys = self._stale_list(Kind.STORE_USERDATA)
        requests = [partial(store_userdata, self._transport, int(key), token) for key in keys]
        await self._ask_each("ignored", requests)

    async def library(self, token: str) -> None:
        """
        Fetch the library and the lists beside it, then achievement progress and notes.

        :param token: The account's access token.
        """
        steamid = self._profile.settings.steamid
        language = self._profile.settings.language
        lists: dict[Kind, Callable[[], Awaitable[Answer]]] = {
            Kind.OWNED_GAMES: partial(
                owned_games, self._transport, steamid, token, language=language
            ),
            Kind.LAST_PLAYED_TIMES: partial(last_played_times, self._transport, steamid, token),
            Kind.PRIVATE_APPS: partial(private_apps, self._transport, steamid, token),
            Kind.GAMES_WITH_NOTES: partial(games_with_notes, self._transport, steamid, token),
        }
        requests = [
            request for kind, request in lists.items() if self._stale(kind, [str(steamid)])
        ]
        # A refused token fails every request alike: stop at the first, so that the run of
        # failures never reaches a streak that would stop the host for the later steps.
        if not await self._ask_each("library", requests, stop=True):
            return
        await self._load()
        await self._achievements(token)
        await self._notes(token)

    async def _achievements(self, token: str) -> None:
        """
        Fetch each owned app's achievement progress, a batch of apps at a time.

        :param token: The account's access token.
        """
        steamid = self._profile.settings.steamid
        language = self._profile.settings.language
        owned = map(str, sorted(self._appids(select(OwnedGame.appid))))
        keys = self._stale(Kind.ACHIEVEMENT_PROGRESS, owned)
        with self._part("achievements", len(keys)) as part:
            for batch in itertools.batched(map(int, keys), ACHIEVEMENTS_BATCH, strict=False):
                await self._one(
                    achievement_progress(
                        self._transport,
                        steamid,
                        token,
                        batch,
                        language=language,
                        reported=self._reported,
                    )
                )
                part.advance(len(batch))

    async def _notes(self, token: str) -> None:
        """
        Fetch the notes of each game the latest list of games with notes names.

        :param token: The account's access token.
        """
        steamid = str(self._profile.settings.steamid)
        answer = self._profile.archive.get(STEAM, Kind.GAMES_WITH_NOTES, steamid)
        body = {} if answer is None else json.loads(answer.body)
        listed = body.get("response", {}).get("games_with_notes", [])
        keyed = [(notes_key(game), game) for game in listed]
        if skipped := sum(key is None for key, _ in keyed):
            _LOGGER.warning(
                "games with notes but neither an appid nor a shortcutid, skipped: %d", skipped
            )
        games = {key: game for key, game in keyed if key is not None}
        keys = self._stale(Kind.GAME_NOTES, games)
        requests = [partial(game_notes, self._transport, token, games[key]) for key in keys]
        await self._ask_each("notes", requests)

    async def applied_tags(self, token: str) -> None:
        """
        Read the store page of each app known to have the user's tags, or of each chosen app.

        Steam lists no account's tags, so an app no sync was asked about stays unknown. One a
        Steam write changed since its page was read is read again, whatever its age: only a run
        cut off before it read the page itself leaves one so.

        :param token: The account's access token.
        """
        kind, settings = Kind.APPLIED_TAGS, self._profile.settings
        logged = (
            select(SteamWrite.appid, func.max(SteamWrite.written_at).label("last"))
            .where(SteamWrite.action.in_(_WRITES[kind]))
            .group_by(SteamWrite.appid)
        )
        with self._profile.engine.connect() as connection:
            written = {row.appid: _logged(row.last) for row in connection.execute(logged)}
        chosen = self._chosen
        known = self._appids(select(AppliedTag.appid)) if chosen is None else chosen
        fetched = self._profile.archive.fetched_at(STEAM, kind, country="")
        due = set(map(int, self._stale(kind, map(str, known)))) | {
            appid
            for appid, at in written.items()
            if (chosen is None or appid in chosen)
            and (str(appid) not in fetched or _older(fetched[str(appid)], at))
        }
        with self._part("applied tags", len(due)) as part:
            for appid in sorted(due):
                try:
                    answer = await applied_tags(
                        self._transport,
                        settings.steamid,
                        token,
                        appid,
                        language=settings.language,
                    )
                except RequestFailedError as error:
                    self._failed(error)
                    if SIGNED_OUT in error.reason:
                        part.fail()  # every page after it would be refused alike
                        return
                else:
                    self._add([answer])
                part.advance(1)

    def _package_tokens(self) -> dict[int, int]:
        """
        Read which packages the account has licenses of, from the licenses last archived.

        :return: Each package's access token, by its number; none when no licenses can be read.
        """
        steamid = str(self._profile.settings.steamid)
        try:
            answer = self._profile.archive.get(STEAM, Kind.LICENSES, steamid)
            licenses = LicensesAnswer.model_validate_json(answer.body).licenses if answer else ()
        except CorruptAnswerError, ValidationError:
            return {}  # the load reports it
        # One of a package's licenses can come without the token: any that has it is read after.
        ordered = sorted(licenses, key=attrgetter("access_token"))
        return {license_.package_id: license_.access_token for license_ in ordered}

    async def licenses(self) -> None:
        """
        Ask what the packages of the account's licenses hold, in batches, as the anonymous user.

        The licenses aren't asked for: the last renewal of the sign-in brought them. A refused
        logon ends the step: every batch after would be refused too.
        """
        tokens = self._package_tokens()
        self.report.unlicensed = not tokens

        def ask(client: SteamClient, batch: Sequence[int]) -> Awaitable[Sequence[Answer]]:
            asked = {packageid: tokens[packageid] for packageid in batch}
            return package_info(client, asked, reported=self._reported)

        await self._ask_products("packages", self._stale(Kind.PACKAGE_INFO, map(str, tokens)), ask)

    async def collections(self, folders: Iterable[Path]) -> None:
        """
        Read the library collections that the Steam client on this computer keeps in a file.

        They are read every time, forced or not. A file that can't be read, or that holds none,
        leaves those of the last sync that read some.

        :param folders: Where the client's folder can be.
        """
        with self._part("collections", None) as part:
            try:
                found = library_collections(folders, self._profile.settings.steamid)
            except CollectionsFileError as error:
                part.fail()
                self._failed(error)
                return
        self.report.uncollected = found is None
        if found is not None:
            self._add([found])

    async def app_info(self) -> None:
        """
        Ask what Steam tells its own client of each app, in batches, as the anonymous user.

        It asks about the account apps and the apps of the account's licenses, or about the chosen
        apps alone.
        """
        apps = self._account_apps()
        if self._chosen is None:
            apps |= self._appids(_LICENSED)
        keys = self._stale(Kind.APP_INFO, map(str, apps))
        await self._ask_products("app info", keys, partial(app_info, reported=self._reported))

    async def _ask_products(
        self,
        name: str,
        keys: Iterable[str],
        ask: Callable[[SteamClient, Sequence[int]], Awaitable[Sequence[Answer]]],
    ) -> None:
        """
        Ask about packages or apps in batches, as the anonymous user, over one connection.

        A refused logon ends the step: every batch after would be refused too.

        :param name: The step's part of the progress.
        :param keys: The numbers of the packages or the apps.
        :param ask: Asks about a batch of them.
        """
        numbers = sorted(map(int, keys))
        with self._part(name, len(numbers)) as part:
            failed = 0
            try:
                async with SteamClient(self._transport, Anonymous()) as client:
                    for batch in itertools.batched(numbers, PRODUCTS_BATCH, strict=False):
                        answered = await self._one(ask(client, batch))
                        part.advance(len(batch))
                        failed = self._counted(failed, "Steam", part, answered=answered)
                        if failed == FAILED_BATCHES:
                            return
            except LogonRefusedError as error:
                part.fail()
                self._failed(error)

    async def catalog(self) -> None:
        """List each country whose listing is stale, the home country first."""
        settings = self._profile.settings
        for place, country in enumerate(settings.countries):
            due = bool(self._stale(Kind.LISTING, [""], country))
            # A listing learns its total from its first page.
            with self._part(f"catalog {country}", None if due else 0) as part:
                if due:
                    await self._list(country, self._listed(settings.countries[:place]), part)

    def _listed(self, countries: Iterable[str]) -> set[int]:
        """
        Read the apps the latest archived listings of some countries hold.

        :param countries: The countries.
        :return: The appids.
        """
        found: set[int] = set()
        for country in countries:
            answer = self._profile.archive.get(STEAM, Kind.LISTING, "", country)
            if answer is not None:
                found.update(ListingAnswer.model_validate_json(answer.body).appids)
        return found

    async def _list(self, country: str, earlier: Collection[int], part: Part) -> None:
        """
        List one country, archiving its light entries a page at a time, then its listing.

        :param country: The country.
        :param earlier: The apps earlier countries list, whose light entries this one skips.
        :param part: Shows the listing's progress.
        """
        language = self._profile.settings.language
        try:
            async for answer in list_apps(
                self._transport, country=country, language=language, on_total=part.resize
            ):
                if answer.kind is not Kind.LISTING:
                    part.advance(1)
                if answer.kind is Kind.LISTING or int(answer.key) not in earlier:
                    self._add([answer], chunk=PAGE_SIZE)
        except (RequestFailedError, ListingMismatchError) as error:
            part.fail()
            self._failed(error)
        self._flush()

    def _appids(self, query: Select[int] | CompoundSelect[int]) -> set[int]:
        """
        Read appids from the database.

        :param query: A query of one column of appids.
        :return: The appids.
        """
        with self._profile.engine.connect() as connection:
            return set(connection.scalars(query))

    def _account_apps(self, among: Select[int] | None = None) -> set[int]:
        """
        Read the apps the per-app steps ask about: the chosen apps, or else the account apps.

        Chosen apps never reach SQL: thousands of them would pass SQLite's limit on bound values.

        :param among: A query of the appids the apps must be among, or ``None`` for any.
        :return: The apps.
        """
        if self._chosen is None:
            return self._appids(
                ACCOUNT_APPS if among is None else among.where(App.appid.in_(ACCOUNT_APPS))
            )
        return set(self._chosen) if among is None else self._appids(among) & self._chosen

    async def apps(self) -> None:
        """
        Fetch full entries for the account apps and what they point at, and their figures.

        Chosen apps get theirs alone: the apps they point at aren't asked, and only the chosen
        apps are asked about their own unnamed genres.
        """
        account = self._account_apps()
        await self._entries(account, "full entries")
        if self._chosen is None:
            await self._entries(self._appids(_REFERENCES) - account, "referenced apps")
        keys = self._stale(Kind.CURRENT_PLAYERS, map(str, sorted(account)))
        requests = [partial(current_players, self._transport, int(key)) for key in keys]
        await self._ask_each("players", requests)
        await self._genres(self._chosen)

    async def _entries(self, appids: AbstractSet[int], part: str) -> None:
        """
        Fetch the stale full entries of some apps, a country at a time, loading after each.

        The home country is asked for every app, and each fallback for the apps no earlier
        country sells. What an earlier country answered in this run tells; for the other apps,
        the loaded rows do. An app whose request failed waits for the next run, whatever its
        row says: no later country asks it in this one.

        :param appids: The apps.
        :param part: What the apps are, naming each country's part with the country.
        """
        settings = self._profile.settings
        # A row can say an app is sold while its own full entry from that country says it
        # isn't: the loader ranks an older light entry, or a short record nested in another
        # app, above an answer that failed. This run's answers outweigh the row.
        settled: set[int] = set()
        unsold_now: set[int] = set()
        for place, country in enumerate(settings.countries):
            wanted = appids
            if place:
                rows = select(App.appid).where(
                    App.success == 1, App.store_country.in_(settings.countries[:place])
                )
                wanted = appids - ((self._appids(rows) - unsold_now) | settled)
            keys = self._stale(Kind.STORE_ITEM, map(str, sorted(wanted)), country)
            with self._part(f"{part} {country}", len(keys)) as shown:
                await self._pass(country, keys, settled, unsold_now, part=shown)
            await self._load()

    async def _pass(
        self,
        country: str,
        keys: Iterable[str],
        settled: set[int],
        unsold_now: set[int],
        *,
        part: Part,
    ) -> None:
        """
        Fetch some apps' full entries from one country, in batches, advancing after each.

        :param country: The country.
        :param keys: The apps' keys.
        :param settled: Gains each app no later country asks: the country's answer says it is
            sold, or its batch failed.
        :param unsold_now: Gains each app the country's answer says isn't.
        :param part: Shows the pass's progress.
        """
        language = self._profile.settings.language
        for batch in itertools.batched(map(int, keys), BATCH_SIZE, strict=False):
            try:
                answers = [
                    answer
                    async for answer in get_items(
                        self._transport,
                        batch,
                        country=country,
                        language=language,
                        reported=self._reported,
                    )
                ]
            except RequestFailedError as error:
                self._failed(error)
                settled.update(batch)
            else:
                for answer in answers:
                    sells = json.loads(answer.body).get("success") == 1
                    (settled if sells else unsold_now).add(int(answer.key))
                self._add(answers)
            # A batch that failed is done too: the part still reaches its total.
            part.advance(len(batch))

    async def _genres(  # pylint: disable=too-many-locals  # the holders, each kept by genre and app
        self, among: AbstractSet[int] | None = None
    ) -> None:
        """
        Ask one app per genre without a name, skipping the genres an app asked before has.

        An app whose answer is fresh covers its genres too, unless forced: its answer left them
        unnamed, as Steam leaves some genres out of the very apps that list them. Once stale, it
        is asked again, as it may hold a genre it gained since. Each app is asked in the store
        that described it: another store may not sell it.

        :param among: The only apps that may be asked, such as the chosen apps; ``None`` for any.
        """
        query = (
            select(AppGenre.genreid, AppGenre.appid, App.store_country)
            .join(Genre, Genre.genreid == AppGenre.genreid)
            .join(App, App.appid == AppGenre.appid)
            .where(Genre.name.is_(None))
            .order_by(AppGenre.genreid, AppGenre.appid)
        )
        holders: dict[int, list[int]] = {}
        held: dict[int, set[int]] = {}
        settings = self._profile.settings
        stores: dict[int, str] = {}
        with self._profile.engine.connect() as connection:
            for genreid, appid, store in connection.execute(query):
                if among is not None and appid not in among:
                    continue  # filtered here: a search's apps would pass SQLite's bound values
                holders.setdefault(genreid, []).append(appid)
                held.setdefault(appid, set()).add(genreid)
                stores[appid] = store or settings.home_country
        stale_apps = set(self._stale(Kind.APP_GENRES, map(str, held)))
        covered = {
            genre for app, genres in held.items() if str(app) not in stale_apps for genre in genres
        }
        asked: list[int] = []
        for genreid, appids in holders.items():
            if genreid not in covered:
                covered |= held[appids[0]]
                asked.append(appids[0])
        requests = [
            partial(
                app_genres,
                self._transport,
                app,
                country=stores[app],
                language=settings.language,
            )
            for app in asked
        ]
        await self._ask_each("genres", requests)

    async def reviews(self, *, catalog: bool) -> None:
        """
        Fetch exact review totals where Steam's percentage can't give them, then histograms.

        :param catalog: Whether every app above :data:`~steam_manager.loader.reviews.EXACT_UP_TO`
            reviews gets exact totals, not only the account apps; the most reviewed go first.
            Ignored when chosen apps stand in: they alone get exact totals.
        """
        query = (
            select(App.appid, App.is_free, AppReviewSummary.review_count)
            .join(AppReviewSummary, AppReviewSummary.appid == App.appid)
            .where(
                AppReviewSummary.scope == "filtered", AppReviewSummary.review_count > EXACT_UP_TO
            )
            .order_by(AppReviewSummary.review_count.desc(), App.appid)
        )
        if not catalog and self._chosen is None:
            query = query.where(App.appid.in_(ACCOUNT_APPS))
        with self._profile.engine.connect() as connection:
            # Keyed by the purchase type whose totals match the app's count: 1 if free, else 0.
            targets = {
                f"{row.appid}:{1 if row.is_free else 0}": row
                for row in connection.execute(query)
                if self._chosen is None or row.appid in self._chosen
            }
        keys = self._stale(Kind.APP_REVIEWS, targets)
        with self._part("review totals", len(keys)) as part:
            for key in keys:
                row = targets[key]
                try:
                    self._add(
                        await exact_review_answers(
                            self._transport,
                            row.appid,
                            is_free=bool(row.is_free),
                            review_count=row.review_count,
                        )
                    )
                except RequestFailedError as error:
                    self._failed(error)
                part.advance(1)
        language = self._profile.settings.language
        keys = self._stale(Kind.REVIEW_HISTOGRAM, map(str, sorted(self._account_apps())))
        requests = [
            partial(review_histogram, self._transport, int(key), language=language) for key in keys
        ]
        await self._ask_each("histograms", requests)

    async def itad(self, key: ItadKey) -> None:
        """
        Ask IsThereAnyDeal about every stale account app, or chosen app, in batches, at home.

        A refused key ends the step: every batch after would be refused too.

        :param key: The profile's IsThereAnyDeal key.
        """
        home = self._profile.settings.home_country
        account = self._account_apps(select(App.appid))
        keys = self._stale(Kind.ITAD_APP, map(str, sorted(account)), home, source=ITAD)
        with self._part("itad", len(keys)) as part:
            failed = 0
            try:
                for batch in itertools.batched(map(int, keys), ITAD_BATCH, strict=False):
                    answered = await self._one(
                        itad_apps(self._transport, key, batch, country=home)
                    )
                    part.advance(len(batch))
                    failed = self._counted(failed, "IsThereAnyDeal", part, answered=answered)
                    if failed == FAILED_BATCHES:
                        return
            except ItadRefusedError as error:
                part.fail()
                self.report.itad_refused = f"the key was refused (HTTP {error.status})"

    async def igdb(self, app: TwitchApp) -> None:
        """
        Ask IGDB about every stale app in the catalog, in batches, with a token minted for it.

        Nothing is asked until a store's catalog is listed: the account's apps alone would tell
        IGDB, and Twitch, which apps are the account's. Chosen apps are asked whatever is listed:
        the owner chose to tell IGDB which apps were chosen (2026-12-13). The token is ended once
        the step is done.

        :param app: The profile's Twitch app.
        :raise FailureStreakError: When a host stopped, once the token is ended, as for any other
            error.
        """
        archive, countries = self._profile.archive, self._profile.settings.countries
        if self._chosen is not None:
            catalog: Iterable[str] = map(str, sorted(self._chosen))
        else:
            # Only among a listed catalog's apps does IGDB learn nothing about the account.
            listed = any(
                archive.get(STEAM, Kind.LISTING, "", country) is not None for country in countries
            )
            self.report.igdb_unlisted = not listed
            catalog = map(str, sorted(self._appids(select(App.appid)))) if listed else ()
        keys = self._stale(Kind.IGDB_APP, catalog, source=IGDB)
        with self._part("igdb", len(keys)) as part:
            if not keys:
                return  # no token minted: Twitch caps a Twitch app's live tokens
            try:
                token = await app_token(self._transport, app)
            except TwitchRefusedError as error:
                part.fail()
                self.report.igdb_refused = str(error)
                return
            except RequestFailedError as error:
                part.fail()
                self._failed(error)
                return
            try:
                await self._igdb_batches(app, token, keys, part)
            except Exception:
                # Not on Ctrl-C, which isn't an Exception: the run ends now, and the token lapses.
                await revoke_token(self._transport, app, token)
                raise
            await revoke_token(self._transport, app, token)

    async def _igdb_batches(
        self, app: TwitchApp, token: str, keys: Sequence[str], part: Part
    ) -> None:
        """
        Ask IGDB about the stale apps, a batch at a time, archiving each batch's answers.

        :param app: The profile's Twitch app.
        :param token: The app token minted for the step.
        :param keys: The stale apps.
        :param part: The step's progress.
        """
        failed = 0
        for batch in itertools.batched(map(int, keys), IGDB_BATCH, strict=False):
            answered = False
            try:
                answers, failures = await igdb_apps(self._transport, app, token, batch)
            except RequestFailedError as error:
                self._failed(error)
            else:
                answered = True
                self._add(answers)
                for failure in failures:
                    self._failed(failure)
            part.advance(len(batch))
            failed = self._counted(failed, "IGDB", part, answered=answered)
            if failed == FAILED_BATCHES:
                return

    async def augmented(self) -> None:
        """Start asking Augmented Steam about the stale account or chosen apps, meanwhile."""
        fetched = self._profile.archive.fetched_at(AUGMENTED_STEAM, Kind.AUGMENTED_APP, country="")
        now, max_age = self._now(), self._profile.settings.max_age(Kind.AUGMENTED_APP)
        # Stale as stale() decides, read from the stamps that order them: apps never asked
        # first, by appid, as the sort is stable; then the oldest answers.
        keys = sorted(
            (
                key
                for key in map(str, sorted(self._account_apps()))
                if self._force or key not in fetched or now - fetched[key] >= max_age
            ),
            key=lambda key: fetched.get(key, _NEVER),
        )
        self._background = asyncio.create_task(self._augment(deque(keys)))

    async def _augment(self, keys: deque[str]) -> None:
        """
        Ask about each app in turn, waiting out the server's hour when it throttles twice in a row.

        A lone 429's app is asked again after the next app. An hour that brings no answer ends
        the step, as does, outside the paced mode, the end of the rest of the run.

        :param keys: The apps, in the order to ask them; those left are counted as waiting.
        """
        interval = AUGMENTED_ALL_INTERVAL if self._augmented_all else AUGMENTED_INTERVAL
        throttled = False  # the previous request got a 429
        answered = True  # since the last wait
        try:
            with self._part("augmented", len(keys)) as part:
                while keys:
                    try:
                        answer = await augmented_app(
                            self._transport, int(keys[0]), interval=interval
                        )
                    except ThrottledError as throttle:
                        # After the next app; asked again at once when it is the last.
                        keys.insert(1, keys.popleft())
                        if not throttled:
                            throttled = True
                            continue
                        throttled = False
                        if not answered or not await self._wait_out(throttle.refused_wait):
                            break
                        answered = False
                        continue
                    except RequestFailedError as error:
                        self._failed(error)
                    else:
                        self._add([answer])
                    keys.popleft()
                    throttled = False
                    answered = True
                    part.advance(1)
        finally:
            self.report.waiting = len(keys)

    async def _wait_out(self, seconds: float) -> bool:
        """
        Wait out the server's hour, or, outside the paced mode, until the rest of the run ends.

        A wait longer than :data:`MAX_HOUR_WAIT` isn't the server's hour, and isn't waited.

        :param seconds: The hour's remaining seconds, as the server's ``Retry-After`` says.
        :return: Whether the wait ran its course.
        """
        if seconds > MAX_HOUR_WAIT:
            self.report.paused = round(seconds)
            return False
        if not self._augmented_all and self._rest_done.is_set():
            return False
        until = (self._now() + timedelta(seconds=seconds)).astimezone(UTC)
        with self._part(
            f"augmented: waiting for the server's hour, until {until:%H:%M} UTC", None
        ):
            if self._augmented_all:
                await self._sleep(seconds)
                return True
            sleeping = asyncio.ensure_future(self._sleep(seconds))
            ending = asyncio.ensure_future(self._rest_done.wait())
            try:
                done, _ = await asyncio.wait(
                    {sleeping, ending}, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                sleeping.cancel()
                ending.cancel()
                await asyncio.gather(sleeping, ending, return_exceptions=True)
            return sleeping in done

    async def full_catalog(self) -> None:
        """Fetch a full entry for every app a store of the profile lists."""
        listed = self._appids(select(App.appid).where(App.is_listed.is_(True)))
        await self._entries(listed, "full entries")


async def sync(  # noqa: PLR0913  # pylint: disable=too-many-locals  # one keyword per option and credential the command passes
    profile: OpenProfile,
    transport: Transport,
    *,
    steps: Collection[Step] = tuple(Step),
    force: bool = False,
    catalog_reviews: bool = False,
    augmented_all: bool = False,
    now: Callable[[], datetime] = _now,
    progress: Progress = QUIET,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    access_token: str | None = None,
    igdb: TwitchApp | None = None,
    itad: ItadKey | None = None,
    apps: Collection[int] | None = None,
    steam_folders: Iterable[Path] = (),
) -> SyncReport:
    """
    Fetch what is stale, archiving it as it arrives and loading it after each step.

    :param profile: The open profile.
    :param transport: Sends the requests.
    :param steps: The steps to run; they run in :class:`Step`'s order, whatever order this is.
        ``augmented`` runs only when the profile opted in, ``ignored``, ``library``,
        ``applied-tags`` and ``licenses`` only with *access_token*, ``itad`` only with *itad*
        for a profile that turned it on, and ``igdb`` only with *igdb*.
    :param force: Whether to fetch fresh answers too.
    :param catalog_reviews: Whether to fetch exact review totals for every app with enough
        reviews, not only for the account apps.
    :param augmented_all: Whether ``augmented`` asks every stale account app, 18 s apart so the
        server's hourly limit holds, and the sync waits for it.
    :param now: Tells the time staleness is measured from.
    :param progress: Shows each part of the sync as it runs.
    :param sleep: Waits out Augmented Steam's hour.
    :param access_token: The account's access token, which adds the steps that need a sign-in
        and the wishlist's categories; ``None`` leaves them out.
    :param igdb: The profile's Twitch app, which adds the ``igdb`` step; ``None`` leaves it out.
    :param itad: The profile's IsThereAnyDeal key, which adds the ``itad`` step when the profile
        turned it on; ``None`` leaves it out.
    :param apps: Chosen apps, which the per-app steps (``applied-tags``, ``app-info``, ``apps``,
        ``augmented``, ``itad``, ``igdb`` and ``reviews``) ask about instead of the account
        apps: ``apps`` asks no app they point at, ``igdb`` asks them though no catalog is listed,
        and ``reviews`` gets exact totals for them alone. ``None`` asks about the account apps.
    :param steam_folders: Where the Steam client's folder can be on this computer, which
        ``collections`` reads.
    :return: What the sync fetched, what failed, what its loads found, why it stopped, and how
        many apps wait for Augmented Steam.
    """
    run = _Sync(
        profile,
        transport,
        force=force,
        now=now,
        progress=progress,
        augmented_all=augmented_all,
        sleep=sleep,
        chosen=None if apps is None else frozenset(apps),
    )
    signed_in: dict[Step, Callable[[], Awaitable[None]]] = (
        {}
        if access_token is None
        else {
            Step.IGNORED: partial(run.ignored, access_token),
            Step.LIBRARY: partial(run.library, access_token),
            Step.APPLIED_TAGS: partial(run.applied_tags, access_token),
            Step.LICENSES: run.licenses,
        }
    )
    actions: dict[Step, Callable[[], Awaitable[None]]] = {
        Step.LOOKUPS: run.lookups,
        Step.WISHLIST: partial(run.wishlist, access_token),
        Step.FOLLOWED: run.followed,
        **signed_in,
        Step.COLLECTIONS: partial(run.collections, steam_folders),
        Step.APP_INFO: run.app_info,
        Step.AUGMENTED: run.augmented,
        Step.CATALOG: run.catalog,
        Step.APPS: run.apps,
        **({} if itad is None else {Step.ITAD: partial(run.itad, itad)}),
        **({} if igdb is None else {Step.IGDB: partial(run.igdb, igdb)}),
        Step.REVIEWS: partial(run.reviews, catalog=catalog_reviews),
    }
    # Each request tells the server an account app: only with the profile's consent.
    if not profile.settings.augmented_steam:
        del actions[Step.AUGMENTED]
    # Each request tells IsThereAnyDeal the account apps: only with the profile's consent too.
    if not profile.settings.itad:
        actions.pop(Step.ITAD, None)
    return await run.run(action for step, action in actions.items() if step in steps)


async def fetch_full_catalog(
    profile: OpenProfile,
    transport: Transport,
    *,
    force: bool = False,
    now: Callable[[], datetime] = _now,
    progress: Progress = QUIET,
) -> SyncReport:
    """
    Fetch a full entry for every app a store of the profile lists, as the catalog last showed.

    It is resumable: a run stopped halfway fetches, when run again, only what is still stale.

    :param profile: The open profile, its catalog listed.
    :param transport: Sends the requests.
    :param force: Whether to fetch fresh full entries too.
    :param now: Tells the time staleness is measured from.
    :param progress: Shows each country's part as it runs.
    :return: What it fetched, what failed, what its loads found, and why it stopped.
    """
    run = _Sync(profile, transport, force=force, now=now, progress=progress)
    return await run.run([run.full_catalog])
