"""Tests for the sync: what it asks Steam, what it archives, and what it loads."""

# pylint: disable=too-many-lines  # one module per source module; the sync has many behaviours

import asyncio
import gc
import itertools
import json
import logging
import math
import re
import sqlite3
import threading
from collections import Counter
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, NoReturn

import httpx2
import pytest
from sqlalchemy import event, func, insert, select

from steam_manager.answers import Answer, Kind
from steam_manager.archive import Archive
from steam_manager.augmented_steam import AUGMENTED_STEAM
from steam_manager.db.schema.account import (
    AppliedTag,
    IgnoredApp,
    LibraryCollectionApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.augmented import AugmentedApp
from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.db.schema.itad import ItadApp
from steam_manager.db.schema.library import AchievementProgress, GameNote, OwnedGame, PrivateApp
from steam_manager.db.schema.licenses import Package, PackageApp
from steam_manager.db.user_tables import CustomList, CustomListApp, SteamWrite, TrackedApp
from steam_manager.igdb import IGDB, TwitchApp
from steam_manager.itad import ITAD, ItadKey
from steam_manager.loader import LOAD_BATCH
from steam_manager.profiles import ARCHIVE_FILE, Settings, create_profile, open_profile
from steam_manager.steam._client_pb2 import (
    CMsgClientLicenseList,
    CMsgClientPICSProductInfoResponse,
)
from steam_manager.steam.client import Anonymous
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.packages import licenses_answer
from steam_manager.steam.webapi import STEAM
from steam_manager.sync import Step, fetch_full_catalog, showing, stale, sync
from steam_manager.transport import (
    MAX_RETRIES,
    MAX_RETRY_AFTER_SECONDS,
    FailureStreakError,
    RequestFailedError,
)
from tests._fakes import FakeClock, transport_for
from tests.steam_manager._accounts import Auth
from tests.steam_manager._cm import LOGON, informing, welcoming
from tests.steam_manager._packages import contents
from tests.steam_manager._progress import Recorder
from tests.steam_manager._steam import (
    AUGMENTED,
    IGDB_FIXTURES,
    ITAD_FIXTURES,
    TOKEN,
    FakeCategory,
    FakeSteam,
    fake_transport,
    refused_by_itad,
    sold,
)
from tests.steam_manager._steam_folder import keep_file, one_collection
from tests.steam_manager.loader._archive import put

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence
    from pathlib import Path

    from sqlalchemy.orm import InstrumentedAttribute

    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import SyncReport
    from tests.steam_manager._cm import Reaction

STEAMID: Final = INDIVIDUAL_BASE + 1234
"""The profile's SteamID64."""
ACCOUNT_LISTS: Final = frozenset({Step.LOOKUPS, Step.WISHLIST, Step.FOLLOWED})
"""The steps that ask one request each."""
HOUR: Final = 3600
"""The seconds in Augmented Steam's hour, over which it answers a limited number of requests."""
TWITCH: Final = TwitchApp("client-id", "secret-client")
"""The Twitch app a profile keeps to ask IGDB."""
KEY: Final = ItadKey("secret-itad")
"""The IsThereAnyDeal key a profile keeps."""
LONG_PAUSE: Final = 3000
"""The ``Retry-After`` of the 429s :func:`throttling` sends: over what the transport waits."""


@contextmanager
def opened(
    tmp_path: Path,
    countries: Sequence[str] = ("BR", "US"),
    *,
    augmented: bool = False,
    itad: bool = False,
) -> Generator[OpenProfile]:
    """
    Create a profile and open it.

    :param tmp_path: The data folder.
    :param countries: Its home country, then its fallback countries.
    :param augmented: Whether it asks Augmented Steam's server.
    :param itad: Whether it asks IsThereAnyDeal.
    :yield: The open profile.
    """
    home, *fallbacks = countries
    settings = Settings(
        steamid=STEAMID,
        home_country=home,
        fallback_countries=tuple(fallbacks),
        augmented_steam=augmented,
        itad=itad,
    )
    with open_profile(create_profile(tmp_path, settings)) as profile:
        yield profile


@pytest.fixture(name="profile")
def profile_fixture(tmp_path: Path) -> Generator[OpenProfile]:
    """
    Open a new profile in Brazil, with the US as its fallback.

    :param tmp_path: The data folder.
    :yield: The open profile.
    """
    with opened(tmp_path) as profile:
        yield profile


def run(
    profile: OpenProfile, steam: FakeSteam, *, clock: FakeClock | None = None, **options: object
) -> SyncReport:
    r"""
    Sync a profile against a fake Steam.

    :param profile: The profile.
    :param steam: The fake Steam.
    :param clock: The transport's clock; a new one when ``None``.
    :param \*\*options: The sync's keyword arguments.
    :return: The sync's report.
    """
    transport = transport_for(steam, clock or FakeClock(), steam.servers.dial)
    return asyncio.run(sync(profile, transport, **options))  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]  # each test passes the options it means


def wishlist_apps(profile: OpenProfile) -> list[int]:
    """
    Read the wishlist's apps.

    :param profile: The profile.
    :return: The appids, in the wishlist's order.
    """
    with profile.engine.connect() as connection:
        query = select(WishlistItem.appid).order_by(WishlistItem.position)
        return list(connection.scalars(query))


def archived(profile: OpenProfile, kind: Kind, country: str = "") -> set[str]:
    """
    List the keys of one kind the archive holds in one country.

    :param profile: The profile.
    :param kind: The kind.
    :param country: The country, or ``""``.
    :return: The keys.
    """
    return set(profile.archive.fetched_at(STEAM, kind, country=country))


def test_stale_keys(tmp_path: Path) -> None:
    """A key is stale when missing, or as old as the maximum age or older, in its country."""
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    hour = timedelta(hours=1)
    with Archive(tmp_path / "archive.sqlite") as archive:
        put(archive, Kind.CURRENT_PLAYERS, "1", "", "{}", at=now - 2 * hour)
        put(archive, Kind.CURRENT_PLAYERS, "2", "", "{}", at=now - hour)
        put(archive, Kind.CURRENT_PLAYERS, "3", "", "{}", at=now - hour + timedelta(seconds=1))
        put(archive, Kind.CURRENT_PLAYERS, "4", "BR", "{}", at=now)

        found = stale(
            archive,
            Kind.CURRENT_PLAYERS,
            ["1", "2", "3", "4", "5"],
            country="",
            max_age=hour,
            now=now,
        )

    assert found == ["1", "2", "4", "5"]


def test_a_first_sync_of_the_account_lists(profile: OpenProfile) -> None:
    """The lookups and the account's lists are asked once each, archived and loaded."""
    steam = FakeSteam()

    report = run(profile, steam, steps=ACCOUNT_LISTS)

    assert report.fetched == Counter(
        {"store_categories": 1, "tags": 1, "wishlist": 1, "followed_apps": 1}
    )
    assert (report.failed, report.stopped) == ([], [])
    assert wishlist_apps(profile) == [620, 400, 70]
    assert report.load.loaded["wishlist_item"] == 3
    assert steam.asked[0] == ("/IStoreBrowseService/GetStoreCategories/v1/", {"elanguage": "0"})


def test_a_second_sync_asks_nothing(profile: OpenProfile) -> None:
    """What a sync fetched is fresh for the next one."""
    steam = FakeSteam()
    run(profile, steam, steps=ACCOUNT_LISTS)

    report = run(profile, steam, steps=ACCOUNT_LISTS)

    assert len(steam.asked) == 4
    assert report.fetched == Counter()


def test_force_asks_again(profile: OpenProfile) -> None:
    """A forced sync asks what is fresh too."""
    steam = FakeSteam()
    run(profile, steam, steps=ACCOUNT_LISTS)

    report = run(profile, steam, steps=ACCOUNT_LISTS, force=True)

    assert len(steam.asked) == 8
    assert report.fetched.total() == 4


def test_sync_measures_staleness_from_now(profile: OpenProfile) -> None:
    """An answer's age runs to the time the caller gives, not to this computer's clock."""
    steam = FakeSteam()
    run(profile, steam, steps=ACCOUNT_LISTS)
    later = datetime.now(UTC) + timedelta(days=400)

    run(profile, steam, steps=ACCOUNT_LISTS, now=lambda: later)

    assert len(steam.asked) == 8


def test_a_failed_home_batch_isnt_asked_of_the_fallbacks(profile: OpenProfile) -> None:
    """Apps whose home batch failed have no row yet: no fallback asks them in the same run."""

    def fail(request: httpx2.Request) -> int | None:
        asked = request.url.params.get("input_json", "")
        home = request.url.path.endswith("/GetItems/v1/") and '"country_code":"BR"' in asked
        return 400 if home else None

    steam = FakeSteam(wishlist=[620], followed=[], fail=fail)

    report = run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    assert (steam.items_asked("BR"), steam.items_asked("US")) == ([620], [])
    assert len(report.failed) == 1


def test_steps_run_in_their_own_order(profile: OpenProfile) -> None:
    """Steps run in the sync's order, whatever order they are given in."""
    progress = Recorder()
    steps = [Step.APP_INFO, Step.COLLECTIONS, Step.LICENSES, Step.FOLLOWED, Step.LOOKUPS]

    run(profile, FakeSteam(), steps=steps, access_token=TOKEN, progress=progress)

    parts = [part for part in progress.totals if part != "loading"]
    assert parts == ["lookups", "followed", "packages", "collections", "app info"]


def test_the_augmented_step_starts_after_followed(tmp_path: Path) -> None:
    """Augmented Steam is asked once the account lists are loaded, about their apps."""
    steam = FakeSteam()
    with opened(tmp_path, augmented=True) as profile:
        run(profile, steam, steps=[Step.AUGMENTED, Step.FOLLOWED])

    assert steam.methods() == ["GetGamesFollowed", "app", "app", "app"]


def test_the_augmented_step_runs_alongside_the_later_steps(tmp_path: Path) -> None:
    """The step asks while the later steps run, not after them."""
    steam = FakeSteam()
    with opened(tmp_path, augmented=True) as profile:
        run(profile, steam, steps=[Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED, Step.APPS])

    methods = steam.methods()
    last_items = len(methods) - 1 - methods[::-1].index("GetItems")
    assert methods.index("app") < last_items


def test_missing_apps_go_first_then_the_oldest(tmp_path: Path) -> None:
    """Apps never asked go first, by appid; then the oldest answers."""
    now = datetime.now(UTC)
    body = AUGMENTED.read_text(encoding="utf-8")
    steam = FakeSteam()
    with opened(tmp_path, augmented=True) as profile:
        for appid, days in ((620, 20), (400, 15)):
            at = now - timedelta(days=days)
            put(
                profile.archive,
                Kind.AUGMENTED_APP,
                str(appid),
                "",
                body,
                at=at,
                source=AUGMENTED_STEAM,
            )
        run(profile, steam, steps=[Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED])

    assert steam.augmented_asked() == [70, 620, 400]


@contextmanager
def account_apps(tmp_path: Path) -> Generator[OpenProfile]:
    """
    Open a profile that asks Augmented Steam, its account lists loaded: apps 70, 400 and 620.

    :param tmp_path: The data folder.
    :yield: The open profile.
    """
    with opened(tmp_path, augmented=True) as profile:
        run(profile, FakeSteam(), steps=[Step.WISHLIST, Step.FOLLOWED])
        yield profile


def augmented_keys(profile: OpenProfile) -> set[str]:
    """
    List the apps whose Augmented Steam answer is archived.

    :param profile: The profile.
    :return: Their keys.
    """
    return set(profile.archive.fetched_at(AUGMENTED_STEAM, Kind.AUGMENTED_APP, country=""))


def throttling(
    pattern: Sequence[bool], *, then: bool, pause: int = LONG_PAUSE
) -> Callable[[httpx2.Request], httpx2.Response | None]:
    """
    Throttle Augmented Steam's requests: each as *pattern* says, in order, then as *then* says.

    :param pattern: Whether each of the first requests gets a 429.
    :param then: Whether the later ones do.
    :param pause: The ``Retry-After`` each 429 sends.
    :return: A :attr:`FakeSteam.fail` that sends the 429s.
    """
    queue = iter(pattern)

    def fail(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path.startswith("/app/") and next(queue, then):
            return httpx2.Response(429, headers={"Retry-After": str(pause)})
        return None

    return fail


class Hourly:
    """Augmented Steam's server under its limit: some answers each hour, then 429s to its end."""

    def __init__(self, clock: FakeClock, answers: int) -> None:
        """
        Set the limit.

        :param clock: Tells the hour.
        :param answers: How many of its requests an hour are answered.
        """
        self._clock = clock
        self._answers = answers
        self._asked: Counter[int] = Counter()
        self.waits: list[int] = []
        """Each ``Retry-After`` sent, in order."""

    def __call__(self, request: httpx2.Request) -> httpx2.Response | None:
        """
        Throttle a request to the server once its hour's answers are spent.

        :param request: Any request.
        :return: A 429 until the hour ends, or ``None`` to answer as usual.
        """
        if not request.url.path.startswith("/app/"):
            return None
        hour = int(self._clock.now // HOUR)
        self._asked[hour] += 1
        if self._asked[hour] <= self._answers:
            return None
        self.waits.append(math.ceil((hour + 1) * HOUR - self._clock.now))
        return httpx2.Response(429, headers={"Retry-After": str(self.waits[-1])})


async def forever(_seconds: float) -> None:
    """
    Wait for good, as for a server's hour that never ends.

    :param _seconds: How long the wait was asked to be.
    """
    await asyncio.Event().wait()


def test_the_step_resumes_when_the_hour_resets_during_the_sync(tmp_path: Path) -> None:
    """Throttled twice, the step waits out the server's hour while the sync runs, then asks on."""
    clock = FakeClock()
    server = Hourly(clock, answers=1)
    steam = FakeSteam(fail=server)
    answered: set[str] = set()
    every_app = asyncio.Event()

    async def handler(request: httpx2.Request) -> httpx2.Response:
        # The rest of the sync outlasts the waits: its players wait for every app's answer, or
        # a few seconds, so that a step that gives up fails the test instead of hanging it.
        if request.url.path.endswith("/GetNumberOfCurrentPlayers/v1/"):
            with suppress(TimeoutError):
                await asyncio.wait_for(every_app.wait(), timeout=5)
        response = steam(request)
        if request.url.path.startswith("/app/") and response.status_code == httpx2.codes.OK:
            answered.add(request.url.path.split("/")[2])
            if answered == {"70", "400", "620"}:
                every_app.set()
        return response

    steps = [Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED, Step.APPS]
    with opened(tmp_path, augmented=True) as profile:
        transport = transport_for(handler, clock)
        report = asyncio.run(sync(profile, transport, steps=steps, sleep=clock.sleep))
        keys = augmented_keys(profile)

    assert keys == {"70", "400", "620"}
    assert (report.waiting, report.stopped) == (0, [])
    assert server.waits[-1] in clock.sleeps


def test_the_step_stops_waiting_when_the_rest_ends(tmp_path: Path) -> None:
    """A wait for the server's hour ends with the rest of the sync; the apps not asked wait."""
    steam = FakeSteam(fail=throttling([False], then=True))
    steps = [Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED, Step.APPS]
    with opened(tmp_path, augmented=True) as profile:
        report = run(profile, steam, steps=steps, sleep=forever)
        keys = augmented_keys(profile)

    assert keys == {"70"}
    assert (report.waiting, report.stopped) == (2, [])


def test_a_pause_past_the_hour_ends_the_paced_step(tmp_path: Path) -> None:
    """A pause longer than the server's hour isn't waited, even paced: the step ends, saying so."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    steam = FakeSteam(fail=throttling([], then=True, pause=7200))
    with account_apps(tmp_path) as profile:
        report = run(profile, steam, steps=[Step.AUGMENTED], augmented_all=True, sleep=sleep)

    assert (report.waiting, report.paused, waits) == (3, 7200, [])


def test_augmented_all_asks_every_app_across_hours(tmp_path: Path) -> None:
    """The paced mode asks 18 s apart, and waits out each hour until every app is asked."""
    clock = FakeClock()
    steam = FakeSteam(fail=Hourly(clock, answers=1))
    options = {"steps": [Step.AUGMENTED], "augmented_all": True, "sleep": clock.sleep}
    with account_apps(tmp_path) as profile:
        report = run(profile, steam, clock=clock, **options)
        keys = augmented_keys(profile)

    assert keys == {"70", "400", "620"}
    assert report.waiting == 0
    assert [wait for wait in clock.sleeps if wait <= MAX_RETRY_AFTER_SECONDS] == [18.0] * 4


def test_a_cancelled_sync_keeps_what_the_augmented_step_got(tmp_path: Path) -> None:
    """A sync cancelled while the step waits archives what it got, and leaves no task behind."""
    steam = FakeSteam(fail=throttling([False], then=True))

    async def cancel_while_waiting(profile: OpenProfile) -> None:
        waiting = asyncio.Event()

        async def sleep(_seconds: float) -> None:
            waiting.set()
            await asyncio.Event().wait()

        options = {"steps": [Step.AUGMENTED], "augmented_all": True, "sleep": sleep}
        syncing = asyncio.create_task(sync(profile, fake_transport(steam), **options))  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]  # the options a paced sync takes
        await waiting.wait()
        syncing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await syncing
        assert asyncio.all_tasks() == {asyncio.current_task()}

    with account_apps(tmp_path) as profile:
        asyncio.run(cancel_while_waiting(profile))
        keys = augmented_keys(profile)

    assert keys == {"70"}


def test_a_step_that_raises_cancels_the_augmented_step(tmp_path: Path) -> None:
    """A bug in a later step cancels the waiting step: what it got is archived, no task is left."""
    throttle = throttling([False], then=True)

    def fail(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path.endswith("/GetNumberOfCurrentPlayers/v1/"):
            message = "a bug in a later step"
            raise RuntimeError(message)
        return throttle(request)

    async def sync_until_the_bug(profile: OpenProfile) -> None:
        transport = fake_transport(FakeSteam(fail=fail))
        with pytest.raises(RuntimeError):
            await sync(profile, transport, steps=[Step.AUGMENTED, Step.APPS], sleep=forever)
        assert asyncio.all_tasks() == {asyncio.current_task()}

    with account_apps(tmp_path) as profile:
        asyncio.run(sync_until_the_bug(profile))
        keys = augmented_keys(profile)

    assert keys == {"70"}


def test_a_step_that_raises_retrieves_the_augmented_steps_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A step that raises after the augmented step stopped leaves asyncio nothing to log."""

    def fail(request: httpx2.Request) -> int | None:
        if request.url.path.endswith("/GetNumberOfCurrentPlayers/v1/"):
            message = "a bug in a later step"
            raise RuntimeError(message)
        return 500 if request.url.path.startswith("/app/") else None

    with opened(tmp_path, ["BR"], augmented=True) as profile:
        lists = FakeSteam(wishlist=range(1, 13), followed=[])
        run(profile, lists, steps=[Step.WISHLIST, Step.FOLLOWED])
        steam = FakeSteam(wishlist=range(1, 13), followed=[], fail=fail)
        with pytest.raises(RuntimeError):
            run(profile, steam, steps=[Step.AUGMENTED, Step.APPS])
        gc.collect()

    assert len(steam.augmented_asked()) == 10 * (MAX_RETRIES + 1)
    assert not [record for record in caplog.records if record.name == "asyncio"]


def test_a_failed_augmented_request_skips_only_its_app(tmp_path: Path) -> None:
    """A request that fails for another reason is reported, and the step asks the next app."""
    steam = FakeSteam(fail=lambda request: 400 if request.url.path == "/app/70/v2" else None)
    with account_apps(tmp_path) as profile:
        report = run(profile, steam, steps=[Step.AUGMENTED])
        keys = augmented_keys(profile)

    [failed] = report.failed
    assert "api.augmentedsteam.com/app/70/v2" in failed
    assert keys == {"400", "620"}
    assert (report.waiting, report.stopped) == (0, [])


def test_a_spent_hour_leaves_every_app_waiting(tmp_path: Path) -> None:
    """An hour spent before the sync, as the browser extension shares it: two 429s, then none."""
    steam = FakeSteam(fail=throttling([], then=True))
    steps = [Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED]
    with opened(tmp_path, augmented=True) as profile:
        report = run(profile, steam, steps=steps, sleep=FakeClock().sleep)

    assert len(steam.augmented_asked()) == 2
    assert (report.waiting, report.stopped) == (3, [])


def test_a_lone_429_is_asked_again(tmp_path: Path) -> None:
    """A single 429 doesn't pause the step: its app is asked again after the next one."""
    steam = FakeSteam(fail=throttling([True], then=False))
    steps = [Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED]
    with opened(tmp_path, augmented=True) as profile:
        report = run(profile, steam, steps=steps, sleep=FakeClock().sleep)
        keys = augmented_keys(profile)

    assert steam.augmented_asked() == [70, 400, 70, 620]
    assert keys == {"70", "400", "620"}
    assert report.waiting == 0


def test_an_hour_that_brings_no_answer_ends_the_step(tmp_path: Path) -> None:
    """A server still throttling after its hour ends the step, even in the paced mode."""
    steam = FakeSteam(fail=throttling([False], then=True))
    waits = FakeClock()
    options = {"steps": [Step.AUGMENTED], "augmented_all": True, "sleep": waits.sleep}
    with account_apps(tmp_path) as profile:
        report = run(profile, steam, clock=FakeClock(), **options)
        keys = augmented_keys(profile)

    assert keys == {"70"}
    assert report.waiting == 2
    assert waits.sleeps == [LONG_PAUSE]


def test_a_wait_past_the_hour_ends_the_step(tmp_path: Path) -> None:
    """A 429 asking for a day isn't the server's hour: even the paced mode stops, unwaiting."""

    def fail(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path.startswith("/app/"):
            return httpx2.Response(429, headers={"Retry-After": "86400"})
        return None

    waits = FakeClock()
    options = {"steps": [Step.AUGMENTED], "augmented_all": True, "sleep": waits.sleep}
    with account_apps(tmp_path) as profile:
        report = run(profile, FakeSteam(fail=fail), clock=FakeClock(), **options)

    assert not waits.sleeps
    assert report.waiting == 3


def test_the_wait_shows_as_a_part(tmp_path: Path) -> None:
    """While the step waits out the server's hour, a part says so, and until when."""
    recorder = Recorder()
    options = {
        "steps": [Step.AUGMENTED],
        "augmented_all": True,
        "sleep": FakeClock().sleep,
        "progress": recorder,
        "now": lambda: datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
    }
    with account_apps(tmp_path) as profile:
        run(profile, FakeSteam(fail=throttling([False], then=True)), clock=FakeClock(), **options)

    # LONG_PAUSE is 50 minutes.
    begin = "begin augmented: waiting for the server's hour, until 10:50 UTC: None"
    assert begin in recorder.events
    assert recorder.events[recorder.events.index(begin) + 1] == "end"


def test_the_augmented_step_asks_each_account_app(tmp_path: Path) -> None:
    """Each account app is asked once, archived under its source and loaded; fresh ones wait."""
    steam = FakeSteam(wishlist=[620, 400], followed=[70, 620])
    steps = [Step.WISHLIST, Step.FOLLOWED, Step.AUGMENTED]
    with opened(tmp_path, augmented=True) as profile:
        run(profile, steam, steps=steps)
        first = steam.augmented_asked()
        steam.asked.clear()
        run(profile, steam, steps=steps)
        keys = set(profile.archive.fetched_at(AUGMENTED_STEAM, Kind.AUGMENTED_APP, country=""))
        with profile.engine.connect() as connection:
            rows = connection.scalars(select(AugmentedApp.appid)).all()

    assert first == [70, 400, 620]
    assert steam.augmented_asked() == []
    assert keys == {"70", "400", "620"}
    assert sorted(rows) == [70, 400, 620]


def test_an_app_never_asked_is_stale_whatever_the_maximum_age(tmp_path: Path) -> None:
    """No maximum age, however long, makes an app Augmented Steam was never asked about fresh."""
    settings = Settings(
        steamid=STEAMID,
        home_country="BR",
        augmented_steam=True,
        max_ages=frozendict({Kind.AUGMENTED_APP: timedelta.max}),
    )
    steam = FakeSteam(wishlist=[620], followed=[])
    with open_profile(create_profile(tmp_path, settings)) as profile:
        run(profile, steam, steps=[Step.WISHLIST, Step.AUGMENTED])

    assert steam.augmented_asked() == [620]


def test_the_augmented_step_waits_for_consent(profile: OpenProfile) -> None:
    """A profile that hasn't opted in never tells Augmented Steam an appid, whatever runs."""
    steam = FakeSteam()

    run(profile, steam)
    run(profile, steam, steps=[Step.WISHLIST, Step.AUGMENTED])

    assert steam.augmented_asked() == []


def test_a_failed_request_is_reported_and_the_sync_goes_on(profile: OpenProfile) -> None:
    """A request that fails is reported by its endpoint alone, and the rest of the sync lands."""

    def fail(request: httpx2.Request) -> int | None:
        return 400 if request.url.path.endswith("/GetTagList/v1/") else None

    report = run(profile, FakeSteam(fail=fail), steps=ACCOUNT_LISTS)

    assert len(report.failed) == 1
    assert "GetTagList" in report.failed[0]
    assert "?" not in report.failed[0]
    assert wishlist_apps(profile) == [620, 400, 70]


def test_the_catalog_lists_every_country(profile: OpenProfile) -> None:
    """A fallback's light entries are archived only for the apps the home store doesn't list."""
    steam = FakeSteam(listings={"BR": [10, 20], "US": [20, 30]})

    report = run(profile, steam, steps={Step.CATALOG})

    assert archived(profile, Kind.STORE_ITEM_LIGHT, "BR") == {"10", "20"}
    assert archived(profile, Kind.STORE_ITEM_LIGHT, "US") == {"30"}
    assert archived(profile, Kind.LISTING, "BR") == archived(profile, Kind.LISTING, "US") == {""}
    assert report.fetched == Counter({"store_item_light": 3, "listing": 2})
    with profile.engine.connect() as connection:
        listed = {row.appid: row.is_listed for row in connection.execute(select(App))}
    assert listed == {10: True, 20: True, 30: True}


def test_a_fresh_listing_isnt_asked_again(profile: OpenProfile) -> None:
    """A country listed within its maximum age is not listed again."""
    steam = FakeSteam(listings={"BR": [10], "US": [30]})
    run(profile, steam, steps={Step.CATALOG})

    run(profile, steam, steps={Step.CATALOG})

    assert steam.methods() == ["Query", "Query"]


def test_a_listing_that_misses_its_total_is_skipped(profile: OpenProfile) -> None:
    """A listing far from Steam's total is reported and not archived; other countries list."""
    steam = FakeSteam(listings={"BR": [10, 20], "US": [20, 30]}, totals={"BR": 5000})

    report = run(profile, steam, steps={Step.CATALOG})

    assert len(report.failed) == 1
    assert "BR" in report.failed[0]
    assert archived(profile, Kind.LISTING, "BR") == set()
    assert archived(profile, Kind.LISTING, "US") == {""}


def test_light_entries_are_archived_a_page_at_a_time(profile: OpenProfile) -> None:
    """A listing that fails on its second page keeps its first page's light entries."""

    def fail(request: httpx2.Request) -> int | None:
        second_page = '"start":1000' in request.url.params.get("input_json", "")
        return 400 if second_page else None

    steam = FakeSteam(listings={"BR": range(1, 1501)}, fail=fail)

    report = run(profile, steam, steps={Step.CATALOG})

    assert len(archived(profile, Kind.STORE_ITEM_LIGHT, "BR")) == 1000
    assert archived(profile, Kind.LISTING, "BR") == set()
    assert len(report.failed) == 1


def first_asked(request: httpx2.Request) -> int | None:
    """
    Tell which app a ``GetItems`` request asks first.

    :param request: Any request.
    :return: The first appid of a ``GetItems`` request, else ``None``.
    """
    if not request.url.path.endswith("/GetItems/v1/"):
        return None
    return int(json.loads(request.url.params["input_json"])["ids"][0]["appid"])


def test_account_apps_and_their_references_get_full_entries(tmp_path: Path) -> None:
    """The apps the account apps point at get full entries too, once, but not included apps."""
    steam = FakeSteam(wishlist=[620, 2778580], followed=[1778820])
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.FOLLOWED, Step.APPS})

    asked = steam.items_asked("BR")
    account = [620, 1778820, 2778580]
    # 620's DLC, 2778580's parent game, and 1778820's demo.
    assert asked[:3] == account
    assert {323180, 1245620, 2524440} <= set(asked[3:])
    assert len(asked) == len(set(asked))
    # Apps 620 and 2778580 include, and nothing points at otherwise.
    assert not {104600, 240, 10, 80, 2778590, 2855520} & set(asked)


def test_an_app_with_a_tracking_status_or_in_a_list_is_an_account_app(tmp_path: Path) -> None:
    """An app the user only tracks or only lists gets what every account app gets."""
    steam = FakeSteam(wishlist=[], followed=[])
    with opened(tmp_path, ["BR"], augmented=True) as profile:
        with profile.engine.begin() as connection:
            row = {
                "appid": 620,
                "tracking_status": "playing",
                "tracking_status_changed": "2026-12-08",
            }
            connection.execute(insert(TrackedApp), [row])
            connection.execute(insert(CustomList), [{"name": "Co-op"}])
            connection.execute(insert(CustomListApp), [{"custom_list": "Co-op", "appid": 440}])

        run(profile, steam, steps={Step.APPS, Step.REVIEWS, Step.AUGMENTED})

        histograms = archived(profile, Kind.REVIEW_HISTOGRAM)
    asked = steam.items_asked("BR")
    assert asked[:2] == [440, 620]
    assert 323180 in asked[2:]  # 620's DLC, an app it points at
    assert {"440", "620"} <= histograms
    assert steam.augmented_asked() == [440, 620]


def test_a_dlc_an_account_dlc_requires_gets_a_full_entry(tmp_path: Path) -> None:
    """The DLC an account DLC requires gets a full entry, as the account app's own DLC do."""
    dependency = {"appid": 6, "packageid": 7, "required": True}
    details = {"dlc_for_purchase": {"dependencies": [dependency]}}
    steam = FakeSteam(wishlist=[5], followed=[], items={(5, "BR"): sold(5, extra_details=details)})
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    assert steam.items_asked("BR") == [5, 6]


def test_fallbacks_ask_only_what_earlier_countries_dont_sell(tmp_path: Path) -> None:
    """A fallback asks for what no earlier country sells; what nobody sells, every one asks."""
    items = {(620, "BR"): sold(620), (12170, "US"): sold(12170)}
    steam = FakeSteam(wishlist=[620, 12170, 99], followed=[], items=items)
    with opened(tmp_path, ["BR", "US", "JP"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    assert steam.items_asked("BR") == [99, 620, 12170]
    assert steam.items_asked("US") == [99, 12170]
    assert steam.items_asked("JP") == [99]


def test_a_stale_home_light_entry_doesnt_hide_an_app_from_the_fallbacks(tmp_path: Path) -> None:
    """An app home listed once but now says it doesn't sell is asked in the fallback."""
    items = {(777, "US"): sold(777)}
    steam = FakeSteam(listings={"BR": [777]}, wishlist=[777], followed=[], items=items)
    with opened(tmp_path) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.CATALOG, Step.APPS})

    assert steam.items_asked("BR") == [777]
    assert steam.items_asked("US") == [777]


def test_a_home_short_record_doesnt_hide_an_app_from_the_fallbacks(tmp_path: Path) -> None:
    """An app home doesn't sell is asked in the fallback, whatever another app's record says."""
    nested = {"included_apps": [sold(778)]}
    items = {(5, "BR"): sold(5, included_items=nested), (778, "US"): sold(778)}
    steam = FakeSteam(wishlist=[5, 778], followed=[], items=items)
    with opened(tmp_path) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    assert steam.items_asked("US") == [778]


def test_a_failed_batch_skips_only_that_batch(tmp_path: Path) -> None:
    """A batch that fails is reported, and the next batch's apps are still archived."""
    steam = FakeSteam(
        wishlist=range(1, 151), followed=[], fail=lambda r: 400 if first_asked(r) == 1 else None
    )
    with opened(tmp_path, ["BR"]) as profile:
        report = run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        entries = archived(profile, Kind.STORE_ITEM, "BR")

    assert entries == {str(appid) for appid in range(101, 151)}
    assert len(report.failed) == 1
    assert "GetItems" in report.failed[0]


def test_a_streak_stops_only_its_host(tmp_path: Path) -> None:
    """A host failing ten requests in a row ends its step; what came is loaded, others go on."""

    def fail(request: httpx2.Request) -> int | None:
        appid = first_asked(request)
        return 503 if appid is not None and appid > 200 else None

    steam = FakeSteam(wishlist=range(1, 1201), followed=[], fail=fail)
    steps = {Step.WISHLIST, Step.APPS, Step.AUGMENTED}
    with opened(tmp_path, ["BR"], augmented=True) as profile:
        report = run(profile, steam, steps=steps)
        with profile.engine.connect() as connection:
            described = connection.scalar(select(func.count()).where(App.success.is_not(None)))
        stopped_after = [name for name in steam.methods() if name != "app"]
        augmented = steam.augmented_asked()
        steam.asked.clear()
        steam.fail = lambda _request: None
        run(profile, steam, steps=steps)

    [stopped] = report.stopped
    assert "api.steampowered.com" in stopped
    # Augmented Steam's host went on, after the step that stopped.
    assert augmented == list(range(1, 1201))
    # Two batches, then ten that fail after five retries each, and nothing more.
    assert stopped_after == ["GetWishlist"] + ["GetItems"] * 62
    assert described == 200
    # The account apps still stale; then what 570 and 620, among them, point at.
    assert steam.items_asked("BR")[:1000] == list(range(201, 1201))


def test_a_host_stopped_once_is_reported_once(profile: OpenProfile) -> None:
    """A later step refused by a host that stopped sends nothing, and adds no second line."""
    sent: list[httpx2.Request] = []

    def long_pause(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(429, headers={"Retry-After": "600"})

    steps = [Step.WISHLIST, Step.FOLLOWED]
    report = asyncio.run(sync(profile, transport_for(long_pause, FakeClock()), steps=steps))

    assert len(report.stopped) == 1
    assert [request.url.path for request in sent] == ["/IWishlistService/GetWishlist/v1/"]


def test_current_players_for_account_apps(profile: OpenProfile) -> None:
    """How many play each account app is fetched, and stored on the app."""
    run(profile, FakeSteam(), steps={Step.WISHLIST, Step.FOLLOWED, Step.APPS})

    with profile.engine.connect() as connection:
        players = connection.execute(
            select(App.appid, App.current_players).where(App.appid.in_([620, 400, 70]))
        )
        found = {row.appid: row.current_players for row in players}

    assert archived(profile, Kind.CURRENT_PLAYERS) == {"620", "400", "70"}
    assert found == {620: 7, 400: 7, 70: 7}


def test_genre_names_are_asked_once_per_unnamed_genre(tmp_path: Path) -> None:
    """One app is asked per genre without a name; its other genres need no call of their own."""
    info = {
        (appid, "BR"): sold(appid, extra_details={"links_and_info": {"genreids": genres}})
        for appid, genres in ((620, [1, 25]), (2, [25, 37]))
    }
    steam = FakeSteam(wishlist=[620, 2], followed=[], items=info)
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    asked = [params["appids"] for path, params in steam.asked if path == "/api/appdetails"]
    assert asked == ["620", "2"]


def test_app_genres_asks_the_store_that_described_the_app(tmp_path: Path) -> None:
    """A genre's name is asked where its app's page answers: in the store that described it."""
    info = {(5, "US"): sold(5, extra_details={"links_and_info": {"genreids": [1]}})}
    steam = FakeSteam(wishlist=[5], followed=[], items=info)
    with opened(tmp_path, ["BR", "US"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    assert [params["cc"] for path, params in steam.asked if path == "/api/appdetails"] == ["US"]


def _genres_asked(steam: FakeSteam) -> list[str]:
    """
    List the apps asked for genre names, in order.

    :param steam: The fake Steam.
    :return: Each request's appid.
    """
    return [params["appids"] for path, params in steam.asked if path == "/api/appdetails"]


def _unnamed_genre() -> FakeSteam:
    """
    Make a Steam whose app 2 has genre 37, which its genres answer leaves unnamed.

    :return: The fake Steam.
    """
    info = {(2, "BR"): sold(2, extra_details={"links_and_info": {"genreids": [37]}})}
    return FakeSteam(wishlist=[2], followed=[], items=info)


def test_a_genre_asked_before_is_not_asked_again(tmp_path: Path) -> None:
    """A holder whose answer named no genre isn't asked again: Steam never names that genre."""
    steam = _unnamed_genre()
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        first = _genres_asked(steam)
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})

    assert first == ["2"]
    assert _genres_asked(steam) == ["2"]


def test_a_holder_is_asked_again_once_its_answer_is_a_month_old(tmp_path: Path) -> None:
    """A holder's answer covers its genres for 30 days: it may have gained a named one since."""
    steam = _unnamed_genre()
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        for days in (29, 31):
            later = datetime.now(UTC) + timedelta(days=days)
            run(profile, steam, steps={Step.WISHLIST, Step.APPS}, now=lambda later=later: later)

    assert _genres_asked(steam) == ["2", "2"]  # at first, and at 31 days, not at 29


def test_force_asks_genre_names_again(tmp_path: Path) -> None:
    """A forced sync asks a genre's holder again, as it fetches every other answer again."""
    steam = _unnamed_genre()
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        run(profile, steam, steps={Step.WISHLIST, Step.APPS}, force=True)

    assert _genres_asked(steam) == ["2", "2"]


def test_a_report_says_whether_its_apps_were_chosen(profile: OpenProfile) -> None:
    """A sync of chosen apps says so in its report, which words what waits for it."""
    whole = run(profile, FakeSteam(), steps=[Step.LOOKUPS])
    chosen = run(profile, FakeSteam(), steps=[Step.APPS], apps=[620], force=True)

    assert (whole.chosen, chosen.chosen) == (False, True)


def test_chosen_apps_ask_their_own_unnamed_genres(tmp_path: Path) -> None:
    """A sync of chosen apps asks about their own unnamed genres, and asks no other app."""
    info = {
        (2, "BR"): sold(2, extra_details={"links_and_info": {"genreids": [37]}}),
        (3, "BR"): sold(3, extra_details={"links_and_info": {"genreids": [38]}}),
    }
    steam = FakeSteam(wishlist=[2, 3], followed=[], items=info)
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        steam.asked.clear()
        run(profile, steam, steps=[Step.APPS], apps=[2], force=True)

    assert _genres_asked(steam) == ["2"]


def reviews_asked(steam: FakeSteam) -> list[tuple[int, int]]:
    """
    List the exact review totals asked, in order.

    :param steam: The fake Steam.
    :return: Each request's app and purchase type.
    """
    return [
        (params["input_json"]["appid"], params["input_json"]["purchase_type"])
        for path, params in steam.asked
        if path.endswith("/GetAppReviews/v1/")
    ]


def summary(count: int) -> dict[str, object]:
    """
    Make a store item's review summaries.

    :param count: The reviews counted without the ones Steam filters out.
    :return: The ``reviews`` field.
    """
    return {"summary_filtered": {"review_count": count, "percent_positive": 90, "review_score": 8}}


def test_exact_counts_for_account_apps_above_100_reviews(tmp_path: Path) -> None:
    """Exact totals are asked for account apps above 100 reviews, by the app's purchase type."""
    items = {(5, "BR"): sold(5, reviews=summary(99))}
    steam = FakeSteam(wishlist=[620, 5], followed=[], items=items)
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS, Step.REVIEWS})

    assert reviews_asked(steam) == [(620, 0)]


def test_catalog_reviews_go_largest_first(tmp_path: Path) -> None:
    """On request, every app above 100 reviews gets exact totals, the most reviewed first."""
    counts = {1: 200, 2: 5000, 3: 150}
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        for appid, count in counts.items():
            body = json.dumps(sold(appid, reviews=summary(count)))
            put(archive, Kind.STORE_ITEM_LIGHT, str(appid), "BR", body)
    steam = FakeSteam(reviews={appid: (count, 0) for appid, count in counts.items()})
    with open_profile(folder) as profile:
        run(profile, steam, steps={Step.REVIEWS})
        account_only = reviews_asked(steam)
        run(profile, steam, steps={Step.REVIEWS}, catalog_reviews=True)

    assert account_only == []
    assert reviews_asked(steam) == [(2, 0), (1, 0), (3, 0)]


def test_review_staleness_reads_the_apps_own_purchase_type(tmp_path: Path) -> None:
    """A free app's fresh totals are those of all purchases: they aren't asked again."""
    steam = FakeSteam(wishlist=[620, 570], followed=[], reviews={570: (2_500_000, 314_930)})
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS, Step.REVIEWS})
        first = reviews_asked(steam)
        run(profile, steam, steps={Step.REVIEWS})

    assert first == [(570, 1), (620, 0)]
    assert reviews_asked(steam) == first


def test_histograms_for_account_apps(profile: OpenProfile) -> None:
    """Every account app gets its review histogram."""
    steam = FakeSteam(wishlist=[620], followed=[])

    run(profile, steam, steps={Step.WISHLIST, Step.REVIEWS})

    assert archived(profile, Kind.REVIEW_HISTOGRAM) == {"620"}
    assert "appreviewhistogram" in steam.methods()


def test_the_full_catalog_fetches_every_listed_app(profile: OpenProfile) -> None:
    """Every app a store lists gets a full entry; a fallback isn't asked what home sells."""
    steam = FakeSteam(
        listings={"BR": [10, 20]}, items={(10, "BR"): sold(10), (20, "BR"): sold(20)}
    )
    run(profile, steam, steps={Step.CATALOG})

    asyncio.run(fetch_full_catalog(profile, fake_transport(steam)))

    assert steam.items_asked("BR") == [10, 20]
    assert steam.items_asked("US") == []


def test_the_full_catalog_resumes(profile: OpenProfile) -> None:
    """A full catalog stopped by a failing host continues with what it didn't archive."""

    def fail(request: httpx2.Request) -> int | None:
        appid = first_asked(request)
        return 503 if appid is not None and appid > 200 else None

    steam = FakeSteam(listings={"BR": range(1, 1201)})
    run(profile, steam, steps={Step.CATALOG})
    steam.fail = fail
    stopped = asyncio.run(fetch_full_catalog(profile, fake_transport(steam)))
    steam.asked.clear()
    steam.fail = lambda _request: None

    asyncio.run(fetch_full_catalog(profile, fake_transport(steam)))

    assert stopped.stopped
    assert steam.items_asked("BR") == list(range(201, 1201))


def test_a_failed_review_request_skips_only_its_app(tmp_path: Path) -> None:
    """An app whose totals fail is reported by its endpoint, and the next app's still land."""

    def fail(request: httpx2.Request) -> int | None:
        asked = request.url.params.get("input_json", "")
        return 400 if "GetAppReviews" in request.url.path and '"appid":570' in asked else None

    steam = FakeSteam(wishlist=[620, 570], followed=[], fail=fail)
    with opened(tmp_path, ["BR"]) as profile:
        report = run(profile, steam, steps={Step.WISHLIST, Step.APPS, Step.REVIEWS})
        totals = archived(profile, Kind.APP_REVIEWS)

    assert totals == {"620:0"}
    assert len(report.failed) == 1
    assert "GetAppReviews" in report.failed[0]
    assert "?" not in report.failed[0]


def test_each_part_reports_its_total_then_reaches_it(profile: OpenProfile) -> None:
    """A whole sync shows each part once, one after another, each reaching its total."""
    progress = Recorder()

    run(profile, FakeSteam(listings={"BR": [620, 400], "US": [620, 70]}), progress=progress)

    assert {
        "lookups", "wishlist", "followed", "catalog BR", "catalog US", "full entries BR",
        "referenced apps BR", "full entries US", "players", "genres", "review totals",
        "histograms", "loading",
    } <= set(progress.totals)  # fmt: skip
    for part, total in progress.totals.items():
        assert (part, progress.done[part]) == (part, total or 0)
    begun = [event.startswith("begin") for event in progress.events if event[0] in "be"]
    assert begun == [True, False] * (len(begun) // 2)


def test_a_part_a_stop_cuts_short_still_ends(tmp_path: Path) -> None:
    """A host that keeps failing ends the part it stopped, short of its total, before the load."""
    steam = FakeSteam(
        wishlist=range(1, 1201),
        followed=[],
        fail=lambda r: 503 if first_asked(r) is not None else None,
    )
    progress = Recorder()
    with opened(tmp_path, ["BR"]) as profile:
        report = run(profile, steam, steps={Step.WISHLIST, Step.APPS}, progress=progress)

    assert report.stopped
    begun = [event.startswith("begin") for event in progress.events if event[0] in "be"]
    assert begun == [True, False] * (len(begun) // 2)
    assert progress.done["full entries BR"] < (progress.totals["full entries BR"] or 0)


def test_a_failed_listing_fails_its_part(profile: OpenProfile) -> None:
    """A listing whose pages fail marks its part failed before it ends."""

    def fail(request: httpx2.Request) -> int | None:
        return 500 if request.url.path.endswith("/Query/v1/") else None

    progress = Recorder()

    run(profile, FakeSteam(fail=fail), steps={Step.CATALOG}, progress=progress)

    start = progress.events.index("begin catalog BR: None")
    assert progress.events[start + 1 : start + 3] == ["fail", "end"]


def test_a_part_whose_block_raised_fails(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A part whose work raised is marked failed, then ended."""

    def broken(*_args: object, **_kwargs: object) -> NoReturn:
        raise RuntimeError

    monkeypatch.setattr("steam_manager.sync.load", broken)
    progress = Recorder()

    with pytest.raises(RuntimeError):
        run(profile, FakeSteam(), steps={Step.WISHLIST}, progress=progress)

    assert progress.events[-3:] == ["begin loading: None", "fail", "end"]


def test_ctrl_c_during_a_load_waits_for_it(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Ctrl-C during a load waits for its thread, which can't stop halfway, and so does a second one.

    A second Ctrl-C makes asyncio cancel every task on its way out. A load that fails meanwhile
    leaves the interrupt to end the sync.
    """
    progress = Recorder()
    entered, release = threading.Event(), threading.Event()

    def slow(*_args: object, **_kwargs: object) -> NoReturn:
        entered.set()
        release.wait(5)
        progress.events.append("load ended")
        message = "the load failed after the interrupt"
        raise RuntimeError(message)

    monkeypatch.setattr("steam_manager.sync.load", slow)

    async def interrupt() -> None:
        transport = transport_for(FakeSteam(), FakeClock())
        task = asyncio.create_task(
            sync(profile, transport, steps={Step.WISHLIST}, progress=progress)
        )
        await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0.05)
        for each in asyncio.all_tasks() - {asyncio.current_task()}:
            each.cancel()
        await asyncio.sleep(0.05)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(interrupt())

    assert progress.events[-2:] == ["load ended", "end"]


def test_a_part_with_nothing_stale_still_shows(profile: OpenProfile) -> None:
    """A part with nothing to fetch begins with a total of 0, and ends."""
    run(profile, FakeSteam(), steps={Step.WISHLIST})
    progress = Recorder()

    run(profile, FakeSteam(), steps={Step.WISHLIST}, progress=progress)

    assert progress.events == ["begin wishlist: 0", "end"]


def test_a_listing_learns_its_total_from_its_first_page(profile: OpenProfile) -> None:
    """A country's listing begins without a total, and learns it before its first app."""
    progress = Recorder()

    run(profile, FakeSteam(listings={"BR": [620, 400]}), steps={Step.CATALOG}, progress=progress)

    start = progress.events.index("begin catalog BR: None")
    assert progress.events[start + 1 : start + 4] == ["resize 2", "advance 1", "advance 1"]


def test_fallback_passes_count_only_the_apps_home_doesnt_sell(tmp_path: Path) -> None:
    """Each fallback's part counts the apps it asks, not the account's."""
    items = {(620, "BR"): sold(620), (12170, "US"): sold(12170)}
    steam = FakeSteam(wishlist=[620, 12170, 99], followed=[], items=items)
    progress = Recorder()
    with opened(tmp_path, ["BR", "US", "JP"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS}, progress=progress)

    assert [progress.totals[f"full entries {country}"] for country in ("BR", "US", "JP")] == [
        3,
        2,
        1,
    ]


def test_a_failed_batch_still_advances(tmp_path: Path) -> None:
    """The apps of a batch that failed count as done: the part still reaches its total."""
    steam = FakeSteam(
        wishlist=range(1, 151), followed=[], fail=lambda r: 400 if first_asked(r) == 1 else None
    )
    progress = Recorder()
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS}, progress=progress)

    assert (progress.totals["full entries BR"], progress.done["full entries BR"]) == (150, 150)


def test_loads_show_as_a_part_without_a_total(profile: OpenProfile) -> None:
    """Each load is a part of its own, with no total and no advance."""
    progress = Recorder()

    run(profile, FakeSteam(), steps={Step.WISHLIST}, progress=progress)

    assert progress.events == [
        "begin wishlist: 1",
        "advance 1",
        "end",
        "begin loading: None",
        "end",
    ]


def test_the_full_catalog_reports_its_progress(profile: OpenProfile) -> None:
    """The full catalog shows its full entries a country at a time."""
    run(profile, FakeSteam(listings={"BR": [620, 400]}), steps={Step.CATALOG})
    progress = Recorder()

    asyncio.run(fetch_full_catalog(profile, fake_transport(FakeSteam()), progress=progress))

    assert (progress.totals["full entries BR"], progress.done["full entries BR"]) == (2, 2)


LIST_METHODS: Final = frozenset({
    "GetOwnedGames", "ClientGetLastPlayedTimes", "GetPrivateAppList", "GetGamesWithNotes",
    "userdata", "GetWishlistCategories", "GetWishlistSortedFiltered",
})  # fmt: skip
"""The account's lists that a sign-in reads, one request each."""
SIGNED_IN_METHODS: Final = LIST_METHODS | {"GetAchievementsProgress", "GetNotesForGame"}
"""Every method only a sign-in reads."""


def signed_in_steps() -> set[Step]:
    """
    Name the steps that read the account's lists.

    :return: The wishlist, the followed apps, and the two that need a sign-in.
    """
    return {Step.WISHLIST, Step.FOLLOWED, Step.IGNORED, Step.LIBRARY}


def appids_in(profile: OpenProfile, column: InstrumentedAttribute[int]) -> set[int]:
    """
    Read one column of a table.

    :param profile: The profile.
    :param column: The column, such as ``OwnedGame.appid``.
    :return: Its values.
    """
    with profile.engine.connect() as connection:
        return set(connection.scalars(select(column)))


def test_without_a_sign_in_no_signed_in_endpoint_is_asked(profile: OpenProfile) -> None:
    """A sync without an access token asks only what a public profile shows."""
    steam = FakeSteam(listings={"BR": [620]})

    run(profile, steam)

    assert not set(steam.methods()) & SIGNED_IN_METHODS
    assert not any("access_token" in params for _, params in steam.asked)


def test_a_signed_in_sync_fills_the_library_and_ignored_apps(profile: OpenProfile) -> None:
    """Signed in, the lists fill the library, ignored and private apps, notes and categories."""
    report = run(profile, FakeSteam(), steps=signed_in_steps(), access_token=TOKEN)

    assert (report.failed, report.stopped) == ([], [])
    assert appids_in(profile, OwnedGame.appid) == {620, 570, 108600}
    assert appids_in(profile, IgnoredApp.appid) == {492140, 1172470, 2073850}
    assert appids_in(profile, PrivateApp.appid) == {108600}
    assert appids_in(profile, AchievementProgress.appid) == {620, 570, 108600}
    assert appids_in(profile, WishlistCategory.categoryid) == {100001, 100002}
    assert appids_in(profile, WishlistItemCategory.appid) == {620, 400}
    with profile.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(GameNote)) == 1


def test_notes_skip_an_entry_without_an_id(
    profile: OpenProfile, caplog: pytest.LogCaptureFixture
) -> None:
    """A game listed with notes but no id to ask them by is skipped, and the skip is logged."""
    listed = {"response": {"games_with_notes": [{"appid": 620}, {"appid": 0, "note_count": 1}]}}

    def games(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path.endswith("/GetGamesWithNotes/v1/"):
            return httpx2.Response(200, json=listed)
        return None

    steam = FakeSteam(fail=games)
    with caplog.at_level(logging.WARNING, logger="steam_manager.sync"):
        report = run(profile, steam, steps={Step.LIBRARY}, access_token=TOKEN)

    assert report.failed == []
    asked = [params["input_json"] for path, params in steam.asked if "GetNotesForGame" in path]
    assert asked == [{"appid": 620, "include_content": True}]
    logged = [record.getMessage() for record in caplog.records]
    assert logged == ["games with notes but neither an appid nor a shortcutid, skipped: 1"]


def test_library_and_ignored_apps_get_full_entries_and_histograms(tmp_path: Path) -> None:
    """Owned and ignored apps are account apps: they get full entries and review histograms."""
    steam = FakeSteam(wishlist=[], followed=[], owned=[10], ignored=[20])
    with opened(tmp_path, ["BR"]) as profile:
        steps = signed_in_steps() | {Step.APPS, Step.REVIEWS}
        run(profile, steam, steps=steps, access_token=TOKEN)

    assert {10, 20} <= set(steam.items_asked("BR"))
    histograms = {
        int(path.rsplit("/", 1)[1])
        for path, _ in steam.asked
        if path.startswith("/appreviewhistogram/")
    }
    assert {10, 20} <= histograms


def test_achievements_are_asked_for_owned_apps_100_at_a_time(profile: OpenProfile) -> None:
    """Each owned app's progress is asked, 100 apps to a request."""
    steam = FakeSteam(owned=range(1, 251))

    run(profile, steam, steps={Step.LIBRARY}, access_token=TOKEN)

    batches = [
        params["input_json"]["appids"]
        for path, params in steam.asked
        if path.endswith("/GetAchievementsProgress/v1/")
    ]
    assert [len(batch) for batch in batches] == [100, 100, 50]
    assert sorted(itertools.chain.from_iterable(batches)) == list(range(1, 251))


def test_a_new_field_around_batches_is_logged_once_a_run(
    profile: OpenProfile, caplog: pytest.LogCaptureFixture
) -> None:
    """A field Steam adds around every batch's items is logged once a run for each method."""
    steam = FakeSteam(wishlist=range(1, 151), owned=range(1, 151), envelope={"new_field": 1})

    run(profile, steam, steps={Step.WISHLIST, Step.APPS, Step.LIBRARY}, access_token=TOKEN)

    reports = [
        record.getMessage() for record in caplog.records if "new_field" in record.getMessage()
    ]
    assert sorted(reports) == [
        "GetAchievementsProgress sent fields nothing stores: new_field",
        "GetItems sent fields nothing stores: new_field",
    ]


def test_augmented_asks_every_account_app_private_ones_included(tmp_path: Path) -> None:
    """The library and ignored apps join the augmented step, private ones too (owner's call)."""
    steam = FakeSteam(wishlist=[1], followed=[2], owned=[3, 4], ignored=[5], private=[4])
    with opened(tmp_path, ["BR"], augmented=True) as profile:
        steps = signed_in_steps() | {Step.AUGMENTED}
        run(profile, steam, steps=steps, access_token=TOKEN)

    assert set(steam.augmented_asked()) == {1, 2, 3, 4, 5}


def test_a_refused_token_never_empties_a_table(profile: OpenProfile) -> None:
    """A token Steam refuses fails its requests, and every table stays as it was loaded."""
    run(profile, FakeSteam(), steps=signed_in_steps(), access_token=TOKEN)

    report = run(
        profile, FakeSteam(), steps=signed_in_steps(), access_token=f"{TOKEN}-refused", force=True
    )

    assert report.failed
    assert appids_in(profile, OwnedGame.appid) == {620, 570, 108600}
    assert appids_in(profile, IgnoredApp.appid) == {492140, 1172470, 2073850}
    assert appids_in(profile, PrivateApp.appid) == {108600}
    assert appids_in(profile, AchievementProgress.appid) == {620, 570, 108600}
    assert appids_in(profile, WishlistCategory.categoryid) == {100001, 100002}


def test_a_refused_library_request_ends_the_library_step(profile: OpenProfile) -> None:
    """A refused token fails each request alike: one is asked, not enough to stop the host."""
    run(profile, FakeSteam(), steps={Step.LIBRARY}, access_token=TOKEN)
    steam = FakeSteam()

    refused = f"{TOKEN}-refused"
    report = run(profile, steam, steps={Step.LIBRARY}, access_token=refused, force=True)

    assert steam.methods() == ["GetOwnedGames"]
    assert len(report.failed) == 1


def test_the_archive_never_holds_a_token(profile: OpenProfile) -> None:
    """No archived answer, its key or its body, holds the access token."""
    run(profile, FakeSteam(), steps=signed_in_steps(), access_token=TOKEN)

    answers = [answer for answer in profile.archive.answers() if isinstance(answer, Answer)]
    assert {answer.kind for answer in answers} >= {Kind.OWNED_GAMES, Kind.STORE_USERDATA}
    assert not [answer for answer in answers if TOKEN in answer.key + answer.body]


def test_a_sync_run_again_within_the_hour_asks_no_list_again(profile: OpenProfile) -> None:
    """The signed-in lists keep an hour, and progress and notes a day."""
    run(profile, FakeSteam(), steps=signed_in_steps(), access_token=TOKEN)
    steam = FakeSteam()

    run(profile, steam, steps=signed_in_steps(), access_token=TOKEN)

    assert steam.methods() == []


@pytest.mark.parametrize("action", ["wishlist add", "category add", "category remove"])
def test_a_sync_fetches_the_categories_with_the_wishlist(
    profile: OpenProfile, action: str
) -> None:
    """A run cut off after it created a category left the list without it: its apps count on it."""
    run(
        profile,
        FakeSteam(wishlist=[620], categories={}),
        steps={Step.WISHLIST},
        access_token=TOKEN,
    )
    with profile.engine.begin() as connection:
        written = f"{datetime.now(UTC):%Y-%m-%d %H:%M:%S}"
        row = {"written_at": written, "action": action, "appid": 620}
        connection.execute(insert(SteamWrite).values(**row, outcome="unanswered"))
    steam = FakeSteam(wishlist=[620], categories={7: FakeCategory("Co-op", {620})})

    run(profile, steam, steps={Step.WISHLIST}, access_token=TOKEN)

    assert "GetWishlistCategories" in steam.methods()
    assert appids_in(profile, WishlistItemCategory.categoryid) == {7}


def votes_in(profile: OpenProfile) -> dict[int, dict[str | None, str]]:
    """
    Read the user's tags the database has.

    :param profile: The profile.
    :return: By app, each tag's name and whether it is applied or reported.
    """
    found: dict[int, dict[str | None, str]] = {}
    with profile.engine.connect() as connection:
        for row in connection.execute(select(AppliedTag.appid, AppliedTag.name, AppliedTag.vote)):
            found.setdefault(row.appid, {})[row.name] = row.vote
    return found


VOTES: Final = {620: {"Puzzle": "applied", "Action": "reported"}}
"""The tags a user applied and reported, on one app."""


def test_chosen_apps_are_read_for_the_users_tags(profile: OpenProfile) -> None:
    """Steam lists no account's tags, so a sync of chosen apps reads each one's store page."""
    steam = FakeSteam(votes=VOTES)

    report = run(profile, steam, steps=[Step.APPLIED_TAGS], apps=[620, 400], access_token=TOKEN)

    assert (report.failed, report.stopped) == ([], [])
    assert steam.pages_asked() == [400, 620]
    assert votes_in(profile) == VOTES


def test_no_store_page_is_read_without_a_known_tag(profile: OpenProfile) -> None:
    """While no app is known to have a tag of the user's, an ordinary sync reads no page."""
    steam = FakeSteam(wishlist=[620], votes=VOTES)

    run(profile, steam, steps={Step.WISHLIST, Step.APPLIED_TAGS}, access_token=TOKEN)

    assert steam.pages_asked() == []


def test_without_a_sign_in_no_store_page_is_read(profile: OpenProfile) -> None:
    """Signed out, a store page lists no tag of the user's, so none is asked."""
    steam = FakeSteam(votes=VOTES)

    run(profile, steam, steps=[Step.APPLIED_TAGS], apps=[620])

    assert steam.pages_asked() == []


@pytest.mark.parametrize(("days", "asked"), [(6, []), (8, [620])])
def test_an_app_with_the_users_tags_is_read_again_after_a_week(
    profile: OpenProfile, days: int, asked: list[int]
) -> None:
    """Only the apps known to have one are read again: 400, read without any, isn't."""
    options: dict[str, Any] = {"steps": [Step.APPLIED_TAGS], "access_token": TOKEN}
    run(profile, FakeSteam(votes=VOTES), apps=[620, 400], **options)
    steam = FakeSteam(votes=VOTES)
    later = datetime.now(UTC) + timedelta(days=days)

    run(profile, steam, now=lambda: later, **options)

    assert steam.pages_asked() == asked


def log_write(profile: OpenProfile, action: str, appid: int, at: datetime) -> None:
    """
    Log a Steam write whose answer never came, as a run cut off leaves it.

    :param profile: The profile.
    :param action: What was asked.
    :param appid: The app.
    :param at: When it was sent.
    """
    row = {"written_at": f"{at:%Y-%m-%d %H:%M:%S}", "action": action, "appid": appid}
    with profile.engine.begin() as connection:
        connection.execute(insert(SteamWrite).values(**row, outcome="unanswered"))


@pytest.mark.parametrize("action", ["tag add", "tag remove", "tag report", "tag unreport"])
def test_an_app_a_tag_write_changed_since_is_read_again(profile: OpenProfile, action: str) -> None:
    """A run cut off before it read the page again leaves that to the next sync, for its app."""
    options: dict[str, Any] = {"steps": [Step.APPLIED_TAGS], "access_token": TOKEN}
    run(profile, FakeSteam(), apps=[620, 400, 70], **options)
    now = datetime.now(UTC)
    log_write(profile, action, 620, now)
    log_write(profile, action, 400, now - timedelta(days=1))
    log_write(profile, "follow", 70, now)
    steam = FakeSteam(votes=VOTES)

    run(profile, steam, **options)

    assert steam.pages_asked() == [620]
    assert votes_in(profile) == VOTES


def test_a_write_to_another_app_reads_no_page_for_chosen_apps(profile: OpenProfile) -> None:
    """Chosen apps alone are read, even when a write changed another."""
    log_write(profile, "tag add", 400, datetime.now(UTC))
    steam = FakeSteam()

    run(profile, steam, steps=[Step.APPLIED_TAGS], apps=[620], access_token=TOKEN)

    assert steam.pages_asked() == [620]


def test_an_unreadable_store_page_fails_its_app_alone(profile: OpenProfile) -> None:
    """A delisted app's page is elsewhere: it is reported, and the next app's is read."""

    def delisted(request: httpx2.Request) -> httpx2.Response | None:
        home = httpx2.Response(302, headers={"Location": "https://store.steampowered.com/"})
        return home if request.url.path == "/app/400/" else None

    progress = Recorder()
    steam = FakeSteam(votes=VOTES, fail=delisted)

    report = run(
        profile,
        steam,
        steps=[Step.APPLIED_TAGS],
        apps=[620, 400],
        access_token=TOKEN,
        progress=progress,
    )

    assert report.stopped == []
    assert report.failed == [
        (
            "GET https://store.steampowered.com/app/400/ failed: no store page of its own "
            "after 1 attempt"
        )
    ]
    assert votes_in(profile) == VOTES
    assert (progress.totals["applied tags"], progress.done["applied tags"]) == (2, 2)


def test_a_refused_token_ends_the_applied_tags_step(profile: OpenProfile) -> None:
    """Every page would come signed out alike: one app is asked, and the tags known stay."""
    options: dict[str, Any] = {"steps": [Step.APPLIED_TAGS], "apps": [620, 400], "force": True}
    run(profile, FakeSteam(votes=VOTES), access_token=TOKEN, **options)
    steam = FakeSteam()

    report = run(profile, steam, access_token=f"{TOKEN[:-1]}-refused", **options)

    assert set(steam.pages_asked()) == {400}
    assert (len(report.failed), report.stopped) == (1, [])
    assert votes_in(profile) == VOTES


def licensed(
    profile: OpenProfile,
    *packageids: int,
    tokens: Sequence[int] | None = None,
    flags: int = 0,
) -> None:
    r"""
    Archive an account's licenses, as a logon brings them.

    :param profile: The profile.
    :param \*packageids: The package of each license.
    :param tokens: The access token of each license; its package's number when ``None``.
    :param flags: What else Steam says of every license, added up.
    """
    licenses = [
        CMsgClientLicenseList.License(package_id=packageid, access_token=token, flags=flags)
        for packageid, token in zip(packageids, tokens or packageids, strict=True)
    ]
    sent = CMsgClientLicenseList(eresult=1, licenses=licenses)
    profile.archive.put([licenses_answer(STEAMID, sent)])


def test_packages_go_255_at_a_time(profile: OpenProfile) -> None:
    """One logon, as the anonymous user, serves every request for what the packages hold."""
    licensed(profile, *range(1, 257))
    auth, progress = Auth(), Recorder()
    auth.packages = {packageid: contents(packageid) for packageid in range(1, 257)}
    steam = FakeSteam(auth=auth)

    report = run(profile, steam, steps=[Step.LICENSES], access_token=TOKEN, progress=progress)

    assert [len(asked) for asked in auth.packages_asked] == [255, 1]
    assert auth.packages_asked[1] == {256: 256}
    assert (steam.servers.numbers.count(LOGON), auth.logons) == (1, [])
    assert (report.fetched, report.unlicensed) == (Counter({"package_info": 256}), False)
    assert (progress.totals["packages"], progress.done["packages"]) == (256, 256)
    assert appids_in(profile, Package.packageid) == set(range(1, 257))


def ask_packages(profile: OpenProfile, auth: Auth, *, days: int = 0) -> None:
    """
    Run the step that asks what the licenses' packages hold.

    :param profile: The profile, its licenses archived.
    :param auth: Steam's client servers.
    :param days: How many days from now it runs.
    """
    later = datetime.now(UTC) + timedelta(days=days)
    steam = FakeSteam(auth=auth)
    run(profile, steam, steps=[Step.LICENSES], access_token=TOKEN, now=lambda: later)


def test_a_package_is_asked_about_again_after_a_week(profile: OpenProfile) -> None:
    """What a package holds is fresh for a week; one a new license is for is asked at once."""
    auth = Auth()
    auth.packages = {packageid: contents(packageid) for packageid in (1, 2)}

    licensed(profile, 1)
    ask_packages(profile, auth)
    licensed(profile, 1, 2)
    ask_packages(profile, auth, days=6)
    ask_packages(profile, auth, days=6)
    assert auth.packages_asked == [{1: 1}, {2: 2}]

    ask_packages(profile, auth, days=7)
    assert auth.packages_asked[2:] == [{1: 1, 2: 2}]


@pytest.mark.parametrize("tokens", [(5, 0), (0, 5)])
def test_a_package_is_asked_about_with_the_token_a_license_has(
    profile: OpenProfile, tokens: Sequence[int]
) -> None:
    """Of two licenses of a package, one can come without the token that Steam asks for."""
    auth = Auth()
    auth.packages = {1: contents(1, 90)}
    licensed(profile, 1, 1, tokens=tokens)

    ask_packages(profile, auth)

    assert auth.packages_asked == [{1: 5}]


def test_a_package_steam_tells_no_more_of_keeps_its_apps(profile: OpenProfile) -> None:
    """Were Steam to stop telling, no app would lose its license date; each sync asks again."""
    auth = Auth()
    auth.packages = {1: contents(1, 90)}
    licensed(profile, 1)
    ask_packages(profile, auth)
    auth.packages = {}

    ask_packages(profile, auth, days=8)
    ask_packages(profile, auth, days=8)

    assert auth.packages_asked == [{1: 1}] * 3
    assert appids_in(profile, PackageApp.appid) == {90}


def test_a_field_steam_adds_around_packages_is_logged_once_a_run(
    profile: OpenProfile, caplog: pytest.LogCaptureFixture
) -> None:
    """A run asks in batches, and the second brings no news of a field the first had too."""
    licensed(profile, *range(1, 257))
    added = CMsgClientPICSProductInfoResponse.FromString(b"\x98\x01\x05")
    servers = welcoming(informing(added), account=Anonymous.steamid, locked=None, licenses=None)

    run(profile, FakeSteam(auth=servers), steps=[Step.LICENSES], access_token=TOKEN)

    news = [message for message in caplog.messages if "nothing stores" in message]
    assert news == ["ClientPICSProductInfo sent fields nothing stores: 19"]


ANONYMOUS_STEPS: Final = pytest.mark.parametrize(
    ("step", "part"), [(Step.LICENSES, "packages"), (Step.APP_INFO, "app info")]
)
"""The steps that ask as the anonymous user, each with its part of the progress."""


@ANONYMOUS_STEPS
def test_a_refused_anonymous_logon_ends_the_step_alone(
    profile: OpenProfile, step: Step, part: str
) -> None:
    """Every batch would be refused alike, so one logon is sent; the steps after it run."""
    licensed(profile, *range(1, 257))
    run(profile, FakeSteam(wishlist=range(1, 257)), steps=[Step.WISHLIST])
    auth, progress = Auth(), Recorder()
    auth.anonymous_eresult = 84
    steam = FakeSteam(auth=auth)

    report = run(profile, steam, steps=[step, Step.CATALOG], access_token=TOKEN, progress=progress)

    assert report.failed == [
        "Steam refused the anonymous logon after too many attempts (EResult 84)"
    ]
    assert report.stopped == []
    assert steam.servers.numbers.count(LOGON) == 1
    assert progress.events[:3] == [f"begin {part}: 256", "fail", "end"]
    assert report.fetched == Counter({"listing": 2})


@pytest.mark.parametrize(
    "reaction",
    [informing(None), informing(CMsgClientPICSProductInfoResponse(), eresult=84)],
    ids=["dropped", "refused"],
)
@ANONYMOUS_STEPS
def test_three_failed_requests_in_a_row_end_the_step(
    profile: OpenProfile, step: Step, part: str, reaction: Reaction
) -> None:
    """Steam's servers failing one batch after another aren't asked about those left."""
    licensed(profile, *range(1, 4 * 255 + 1))
    run(profile, FakeSteam(wishlist=range(1, 4 * 255 + 1)), steps=[Step.WISHLIST])
    auth = welcoming(reaction, account=Anonymous.steamid, locked=None, licenses=None)
    progress = Recorder()

    report = run(
        profile, FakeSteam(auth=auth), steps=[step], access_token=TOKEN, progress=progress
    )

    assert report.stopped == ["stopping Steam's batches: 3 failed in a row"]
    assert len(report.failed) == 3
    assert report.fetched == Counter()
    assert (progress.totals[part], progress.done[part]) == (4 * 255, 3 * 255)


def test_app_info_asks_about_the_account_apps_and_the_licensed_ones(profile: OpenProfile) -> None:
    """An app of an ended license too: the store names no other. The catalog's own apps aren't."""
    auth = Auth()
    auth.packages = {1: contents(1, 90), 2: contents(2, 205, 620)}
    steam = FakeSteam(auth=auth, wishlist=[620], followed=[400], listings={"BR": [10]})
    licensed(profile, 1)
    run(profile, steam, steps=[Step.CATALOG, Step.LICENSES], access_token=TOKEN)
    licensed(profile, 2, flags=8)

    report = run(
        profile,
        steam,
        steps=[Step.WISHLIST, Step.FOLLOWED, Step.LICENSES, Step.APP_INFO],
        access_token=TOKEN,
    )

    assert auth.apps_asked == [[205, 400, 620]]
    assert report.fetched["app_info"] == 3
    assert appids_in(profile, AppInfo.appid) == {205, 400, 620}


def test_a_sync_of_chosen_apps_asks_app_info_of_them_alone(profile: OpenProfile) -> None:
    """The account's own apps, and its licenses', wait for a sync of their own."""
    auth = Auth()
    steam = FakeSteam(auth=auth, wishlist=[620])
    licensed(profile, 17906)
    run(profile, steam, steps=[Step.WISHLIST, Step.LICENSES], access_token=TOKEN)

    run(profile, steam, steps=[Step.APP_INFO], apps=[400, 10])

    assert auth.apps_asked == [[10, 400]]


def test_app_info_goes_255_at_a_time(profile: OpenProfile) -> None:
    """One logon, as the anonymous user, serves every request, signed in or not."""
    auth, progress = Auth(), Recorder()
    steam = FakeSteam(auth=auth, wishlist=range(1, 257))

    report = run(profile, steam, steps=[Step.WISHLIST, Step.APP_INFO], progress=progress)

    assert auth.apps_asked == [list(range(1, 256)), [256]]
    assert (steam.servers.numbers.count(LOGON), auth.logons) == (1, [])
    assert report.fetched == Counter({"wishlist": 1, "app_info": 256})
    assert (progress.totals["app info"], progress.done["app info"]) == (256, 256)


def ask_apps(profile: OpenProfile, auth: Auth, *appids: int, days: int = 0) -> None:
    r"""
    Run the step that asks for app info.

    :param profile: The profile.
    :param auth: Steam's client servers.
    :param \*appids: The wishlist, whose apps it asks about.
    :param days: How many days from now it runs.
    """
    later = datetime.now(UTC) + timedelta(days=days)
    steam = FakeSteam(auth=auth, wishlist=appids)
    run(profile, steam, steps=[Step.WISHLIST, Step.APP_INFO], now=lambda: later)


def test_an_app_is_asked_about_again_after_a_week(profile: OpenProfile) -> None:
    """App info is fresh for a week; an app that joins the account's is asked about at once."""
    auth = Auth()

    ask_apps(profile, auth, 620)
    ask_apps(profile, auth, 620, 400, days=6)
    ask_apps(profile, auth, 620, 400, days=6)
    assert auth.apps_asked == [[620], [400]]

    ask_apps(profile, auth, 620, 400, days=7)
    assert auth.apps_asked[2:] == [[400, 620]]


def test_an_app_steam_tells_no_more_of_keeps_its_row(profile: OpenProfile) -> None:
    """Were Steam to stop telling, no app would lose its size; each sync asks about it again."""
    auth = Auth()
    ask_apps(profile, auth, 620)
    auth.unknown = {620}

    ask_apps(profile, auth, 620, days=8)
    ask_apps(profile, auth, 620, days=8)

    assert auth.apps_asked == [[620]] * 3
    assert appids_in(profile, AppInfo.appid) == {620}


@pytest.mark.parametrize("damage", ["UPDATE answer SET body = x'6f6f7073'", "DELETE FROM answer"])
def test_licenses_that_cant_be_read_count_as_none(profile: OpenProfile, damage: str) -> None:
    """Damaged licenses, or none, ask about no package: the report says there are none."""
    licensed(profile, 1)
    with closing(sqlite3.connect(profile.folder / ARCHIVE_FILE)) as connection:
        connection.execute(damage)
        connection.commit()

    report = run(profile, FakeSteam(), steps=[Step.LICENSES], access_token=TOKEN)

    assert (report.unlicensed, report.failed, report.stopped) == (True, [], [])


def test_licenses_of_an_unexpected_shape_count_as_none(profile: OpenProfile) -> None:
    """Licenses a load skips, and reports, are none the step can ask about."""
    put(profile.archive, Kind.LICENSES, str(STEAMID), "", '{"licenses": 1}')

    report = run(profile, FakeSteam(), steps=[Step.LICENSES], access_token=TOKEN)

    assert (report.unlicensed, report.failed, report.stopped) == (True, [], [])


def collected(profile: OpenProfile) -> set[tuple[str, int]]:
    """
    Read which apps each library collection has.

    :param profile: The profile.
    :return: The collections' names, each with one of its apps.
    """
    query = select(LibraryCollectionApp.collection, LibraryCollectionApp.appid)
    with profile.engine.connect() as connection:
        return {(each.collection, each.appid) for each in connection.execute(query)}


def test_the_collections_are_read_without_a_request(profile: OpenProfile, tmp_path: Path) -> None:
    """Every sync reads the client's file again, signed in or not, and asks no server anything."""
    steam, progress, folder = FakeSteam(), Recorder(), tmp_path / "steam"
    keep_file(folder, STEAMID)

    report = run(
        profile, steam, steps=[Step.COLLECTIONS], steam_folders=[folder], progress=progress
    )

    assert collected(profile) == {("Co-op", 550), ("Co-op", 620), ("Favorites", 620)}
    assert (report.fetched, report.uncollected) == (Counter({"library_collections": 1}), False)
    assert progress.events[:2] == ["begin collections: None", "end"]

    keep_file(folder, STEAMID, one_collection("Together", 620))
    run(profile, steam, steps=[Step.COLLECTIONS], steam_folders=[folder])

    assert collected(profile) == {("Together", 620)}
    assert (steam.asked, steam.servers.numbers) == ([], [])


def test_a_file_cut_short_keeps_what_was_read(profile: OpenProfile, tmp_path: Path) -> None:
    """A file read while Steam writes it costs nothing, and the next sync reads it whole."""
    steam, progress, folder = FakeSteam(), Recorder(), tmp_path / "steam"
    whole = keep_file(folder, STEAMID).read_text(encoding="utf-8")
    run(profile, steam, steps=[Step.COLLECTIONS], steam_folders=[folder])
    rows = collected(profile)
    archived_before = profile.archive.get(STEAM, Kind.LIBRARY_COLLECTIONS, str(STEAMID))
    keep_file(folder, STEAMID, whole[:100])

    report = run(
        profile, steam, steps=[Step.COLLECTIONS], steam_folders=[folder], progress=progress
    )

    assert report.failed == ["cloud-storage-namespace-1.json: answer: json_invalid"]
    assert (report.stopped, report.uncollected) == ([], False)
    assert progress.events == ["begin collections: None", "fail", "end"]
    assert collected(profile) == rows != set()
    archived_after = profile.archive.get(STEAM, Kind.LIBRARY_COLLECTIONS, str(STEAMID))
    assert archived_after == archived_before

    keep_file(folder, STEAMID, whole)
    report = run(profile, steam, steps=[Step.COLLECTIONS], steam_folders=[folder])

    assert (report.failed, report.fetched) == ([], Counter({"library_collections": 1}))


def test_finding_no_collections_keeps_the_rows(profile: OpenProfile, tmp_path: Path) -> None:
    """On a computer without the account's Steam, what a sync elsewhere read stays."""
    keep_file(tmp_path / "steam", STEAMID)
    run(profile, FakeSteam(), steps=[Step.COLLECTIONS], steam_folders=[tmp_path / "steam"])
    rows = collected(profile)

    report = run(profile, FakeSteam(), steps=[Step.COLLECTIONS], steam_folders=[tmp_path / "no"])

    assert (report.uncollected, report.failed, report.fetched) == (True, [], Counter())
    assert collected(profile) == rows != set()


def test_being_in_a_collection_makes_no_account_app(tmp_path: Path) -> None:
    """A collection can keep a game the account no longer has: it shows, and nobody is asked."""
    auth = Auth()
    steam = FakeSteam(auth=auth, wishlist=[620], followed=[])
    keep_file(tmp_path / "steam", STEAMID, one_collection("Co-op", 99, 620))
    steps = [Step.WISHLIST, Step.COLLECTIONS, Step.APP_INFO, Step.APPS]
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps=steps, steam_folders=[tmp_path / "steam"])
        with profile.engine.connect() as connection:
            query = "SELECT library_collections FROM v_games WHERE appid = 99"
            shown = connection.exec_driver_sql(query).scalars().all()

    assert shown == ['["Co-op"]']
    assert auth.apps_asked == [[620]]
    assert 99 not in steam.items_asked("BR")


def test_the_signed_in_parts_count_their_requests(profile: OpenProfile) -> None:
    """The wishlist counts its category requests; achievements count apps, notes games."""
    progress = Recorder()

    run(profile, FakeSteam(), steps=signed_in_steps(), access_token=TOKEN, progress=progress)

    parts = ("wishlist", "ignored", "library", "achievements", "notes")
    assert [progress.totals[part] for part in parts] == [3, 1, 4, 3, 2]
    assert [progress.done[part] for part in parts] == [3, 1, 4, 3, 2]


def catalog(profile: OpenProfile, appids: Sequence[int], *, listed: bool = True) -> None:
    """
    Put apps in the catalog, as blank rows a listing or an account list would leave.

    :param profile: The profile.
    :param appids: The apps.
    :param listed: Whether a listing of the home store, holding them, is archived too.
    """
    with profile.engine.begin() as connection:
        connection.execute(insert(App), [{"appid": appid} for appid in appids])
    if listed:
        listing = {"total_matching_records": len(appids), "appids": sorted(appids)}
        put(profile.archive, Kind.LISTING, "", "BR", json.dumps(listing), at=datetime.now(UTC))


def igdb_keys(profile: OpenProfile) -> set[str]:
    """
    List the apps IGDB's answers were archived for.

    :param profile: The profile.
    :return: Their keys.
    """
    return set(profile.archive.fetched_at(IGDB, Kind.IGDB_APP, country=""))


def test_igdb_asks_every_stale_catalog_app_in_batches(profile: OpenProfile) -> None:
    """Every app in the catalog is asked, 250 at a time; within 30 days, only when forced."""
    catalog(profile, range(1, 252))
    steam = FakeSteam()

    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)
    first = steam.igdb_asked()
    steam.asked.clear()
    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)
    fresh = steam.igdb_asked()
    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH, force=True)

    assert first == [list(range(1, 251)), [251]]
    assert fresh == []
    assert steam.igdb_asked() == first
    assert igdb_keys(profile) == {str(appid) for appid in range(1, 252)}


def test_igdb_waits_for_a_catalog_listing(profile: OpenProfile) -> None:
    """Until a store's catalog is listed, IGDB would learn the account's apps alone: none asked."""
    catalog(profile, [620], listed=False)
    steam = FakeSteam()

    waiting = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)
    asked_before = steam.methods()
    catalog(profile, [400])
    listed = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert (waiting.igdb_unlisted, asked_before) == (True, [])
    assert (listed.igdb_unlisted, steam.igdb_asked()) == (False, [[400, 620]])


def test_igdb_runs_after_apps_and_before_reviews(profile: OpenProfile) -> None:
    """The step asks once the apps' full entries are in, so a newly tracked app is asked too."""
    catalog(profile, [400])
    steam = FakeSteam(wishlist=[620], followed=[])

    run(profile, steam, steps=[Step.REVIEWS, Step.IGDB, Step.APPS, Step.WISHLIST], igdb=TWITCH)

    methods = steam.methods()
    assert methods.index("token") > methods.index("GetItems")
    assert methods.index("game_time_to_beats") < methods.index("GetAppReviews")
    assert list(Step).index(Step.IGDB) == list(Step).index(Step.ITAD) + 1


def test_without_a_twitch_app_there_is_no_igdb_step(profile: OpenProfile) -> None:
    """A profile that keeps no Twitch app never asks Twitch or IGDB, whatever steps run."""
    catalog(profile, [620])
    steam = FakeSteam()

    run(profile, steam, steps=[Step.IGDB])
    run(profile, steam)

    assert not {"token", "external_games", "game_time_to_beats"} & set(steam.methods())


def test_nothing_stale_mints_no_token(profile: OpenProfile) -> None:
    """With every app fresh, or no app at all, Twitch isn't asked for a token."""
    steam = FakeSteam()
    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)
    empty = steam.methods()
    catalog(profile, [620])
    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)
    steam.asked.clear()

    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert empty == []
    assert steam.methods() == []


def test_twitch_refusing_ends_the_step_and_the_rest_runs(profile: OpenProfile) -> None:
    """Credentials Twitch refuses end the step, the report says so, and the later steps run."""
    catalog(profile, [400])
    refused = json.loads((IGDB_FIXTURES / "refused_token.json").read_bytes())

    def fail(request: httpx2.Request) -> httpx2.Response | None:
        return httpx2.Response(403, json=refused) if request.url.path == "/oauth2/token" else None

    steam = FakeSteam(wishlist=[620], followed=[], fail=fail)

    report = run(profile, steam, steps=[Step.WISHLIST, Step.IGDB, Step.REVIEWS], igdb=TWITCH)

    assert report.igdb_refused == "Twitch refused the client ID and secret (HTTP 403)"
    assert report.failed == []
    assert steam.igdb_asked() == []
    assert steam.methods()[-1] == "appreviewhistogram"


def test_a_token_that_never_comes_is_reported_and_igdb_isnt_asked(profile: OpenProfile) -> None:
    """A token request that keeps failing is reported by its endpoint, and nothing more is sent."""
    catalog(profile, [620])
    steam = FakeSteam(fail=lambda request: 500 if request.url.path == "/oauth2/token" else None)

    report = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert report.failed == [
        "POST https://id.twitch.tv/oauth2/token failed: HTTP 500 after 6 attempts"
    ]
    assert report.igdb_refused == ""
    assert steam.igdb_asked() == []


def test_a_failed_batch_is_reported_and_the_next_is_asked(profile: OpenProfile) -> None:
    """A batch that fails is reported and archives nothing; the next batch is asked as usual."""
    catalog(profile, range(1, 252))

    def fail(request: httpx2.Request) -> int | None:
        return 500 if '("1",' in request.content.decode() else None

    steam = FakeSteam(fail=fail)

    report = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert report.failed == [
        "POST https://api.igdb.com/v4/external_games failed: HTTP 500 after 6 attempts"
    ]
    assert igdb_keys(profile) == {"251"}


def test_the_igdb_step_revokes_its_token(profile: OpenProfile) -> None:
    """The token minted for the step is ended once the step is done with it."""
    catalog(profile, [620])
    steam = FakeSteam()

    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    twitch = {"token", "external_games", "game_time_to_beats", "revoke"}
    assert [method for method in steam.methods() if method in twitch] == [
        "token",
        "external_games",
        "game_time_to_beats",
        "revoke",
    ]
    [revoked] = [params for path, params in steam.asked if path == "/oauth2/revoke"]
    assert revoked == {"client_id": TWITCH.client_id, "token": "ACCESS_TOKEN"}


def test_an_igdb_step_ending_early_still_revokes_its_token(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step a stopped host ends still ends its token."""
    catalog(profile, [620])
    steam = FakeSteam()

    host = "api.igdb.com"

    async def stopped(*_args: object) -> NoReturn:
        raise FailureStreakError(host, 10, "HTTP 500")

    monkeypatch.setattr("steam_manager.sync.igdb_apps", stopped)

    run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert [method for method in steam.methods() if method in {"token", "revoke"}] == [
        "token",
        "revoke",
    ]


def test_an_igdb_step_failing_unexpectedly_still_revokes_its_token(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step a bug ends still ends its token before the error goes on."""
    catalog(profile, [620])
    steam = FakeSteam()
    message = "a bug"

    async def broken(*_args: object) -> NoReturn:
        raise RuntimeError(message)

    monkeypatch.setattr("steam_manager.sync.igdb_apps", broken)

    with pytest.raises(RuntimeError, match=r"^a bug$"):
        run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert "revoke" in steam.methods()


def test_an_app_igdb_answers_in_full_fails_alone(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An appid whose 500 rows may be cut is reported; the rest of its batch is archived."""
    catalog(profile, [1, 2])
    endpoint = "https://api.igdb.com/v4/external_games"
    failure = RequestFailedError("POST", endpoint, status=200, reason="HTTP 200", attempts=1)
    unknown = '{"external_games": [], "game_time_to_beats": []}'

    async def full(*_args: object) -> tuple[list[Answer], list[RequestFailedError]]:
        return [Answer(IGDB, Kind.IGDB_APP, "2", "", unknown, datetime.now(UTC))], [failure]

    monkeypatch.setattr("steam_manager.sync.igdb_apps", full)

    report = run(profile, FakeSteam(), steps=[Step.IGDB], igdb=TWITCH)

    assert report.failed == [str(failure)]
    assert igdb_keys(profile) == {"2"}


def test_the_igdb_part_counts_apps_and_begins_when_nothing_is_stale(
    profile: OpenProfile,
) -> None:
    """The step's part counts the apps asked, and begins even with none: as every part does."""
    empty, counted = Recorder(), Recorder()

    run(profile, FakeSteam(), steps=[Step.IGDB], igdb=TWITCH, progress=empty)
    catalog(profile, range(1, 252))
    run(profile, FakeSteam(), steps=[Step.IGDB], igdb=TWITCH, progress=counted)

    assert empty.events == ["begin igdb: 0", "end"]
    assert (counted.totals["igdb"], counted.done["igdb"]) == (251, 251)


def test_twitch_refusing_fails_the_igdb_part(profile: OpenProfile) -> None:
    """A refusal, or a token that never comes, ends the part failed, with nothing asked."""
    catalog(profile, [620])
    refused, unanswered = Recorder(), Recorder()

    def refuse(request: httpx2.Request) -> httpx2.Response | None:
        return httpx2.Response(403, json={}) if request.url.path == "/oauth2/token" else None

    def drop(request: httpx2.Request) -> int | None:
        return 500 if request.url.path == "/oauth2/token" else None

    run(profile, FakeSteam(fail=refuse), steps=[Step.IGDB], igdb=TWITCH, progress=refused)
    run(profile, FakeSteam(fail=drop), steps=[Step.IGDB], igdb=TWITCH, progress=unanswered)

    assert refused.events == ["begin igdb: 1", "fail", "end"]
    assert unanswered.events == ["begin igdb: 1", "fail", "end"]


def test_igdb_answers_load_into_igdb_app(profile: OpenProfile) -> None:
    """What IGDB says about an app reaches its row: the game matched and its times."""
    steam = FakeSteam(wishlist=[620], followed=[], listings={"BR": [620], "US": []})

    report = run(profile, steam, steps=[Step.WISHLIST, Step.CATALOG, Step.IGDB], igdb=TWITCH)

    with profile.engine.connect() as connection:
        rows = connection.execute(
            select(IgdbApp.appid, IgdbApp.igdb_game_name, IgdbApp.igdb_normally_minutes)
        ).all()
    assert [tuple(row) for row in rows] == [(620, "Portal 2", 621)]
    assert report.fetched[Kind.IGDB_APP] == 1


def test_the_itad_step_asks_the_stale_account_apps_in_the_home_country(tmp_path: Path) -> None:
    """Stale account apps go in the home country: a fresh answer isn't, one from abroad is."""
    body = (ITAD_FIXTURES / "itad_app-620.json").read_text(encoding="utf-8")
    steam = FakeSteam(wishlist=[620, 440, 292030], followed=[])
    with opened(tmp_path, itad=True) as profile:
        now = datetime.now(UTC)
        put(profile.archive, Kind.ITAD_APP, "620", "BR", body, at=now, source=ITAD)
        put(profile.archive, Kind.ITAD_APP, "440", "US", body, at=now, source=ITAD)

        report = run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY)

        asked_in = set(profile.archive.fetched_at(ITAD, Kind.ITAD_APP, country="BR"))
    assert steam.itad_asked() == [[440, 292030]]
    assert [params["country"] for path, params in steam.asked if path.startswith("/games/")] == [
        "BR",
        "BR",
    ]
    assert report.fetched[Kind.ITAD_APP] == 2
    assert asked_in == {"440", "620", "292030"}


def test_itad_asks_in_batches_of_200(tmp_path: Path) -> None:
    """The account apps are asked 200 at a time, the most a request for prices takes."""
    steam = FakeSteam(wishlist=range(1, 202), followed=[])
    with opened(tmp_path, itad=True) as profile:
        run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY)

    assert steam.itad_asked() == [list(range(1, 201)), [201]]


def test_without_the_setting_and_a_key_there_is_no_itad_step(tmp_path: Path) -> None:
    """The step runs only for a profile that turned IsThereAnyDeal on and keeps a key."""
    steam = FakeSteam(wishlist=[620], followed=[])
    with opened(tmp_path / "off") as profile:
        run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY)
        run(profile, steam, itad=KEY)
    with opened(tmp_path / "keyless", itad=True) as profile:
        run(profile, steam, steps=[Step.WISHLIST, Step.ITAD])

    assert steam.itad_asked() == []


def test_itad_runs_after_apps_and_before_igdb(tmp_path: Path) -> None:
    """The step asks once the apps' full entries are in, so every account app has its row."""
    steam = FakeSteam(wishlist=[620], followed=[])
    with opened(tmp_path, itad=True) as profile:
        run(profile, steam, steps=[Step.ITAD, Step.APPS, Step.WISHLIST], itad=KEY)

    methods = steam.methods()
    assert methods.index("lookup") > len(methods) - 1 - methods[::-1].index("GetItems")
    assert list(Step).index(Step.ITAD) == list(Step).index(Step.APPS) + 1


def test_a_refused_key_ends_the_itad_step_and_the_rest_runs(tmp_path: Path) -> None:
    """A refused key ends the step at its first batch; the report says so and the rest runs."""
    steam = FakeSteam(wishlist=range(620, 821), followed=[], fail=refused_by_itad)
    with opened(tmp_path, itad=True) as profile:
        report = run(profile, steam, steps=[Step.WISHLIST, Step.ITAD, Step.REVIEWS], itad=KEY)

        kept = profile.archive.fetched_at(ITAD, Kind.ITAD_APP, country="BR")
    assert report.itad_refused == "the key was refused (HTTP 403)"
    assert report.failed == []
    assert steam.itad_asked() == [list(range(620, 820))]
    assert kept == {}
    assert steam.methods()[-1] == "appreviewhistogram"


def test_a_refused_key_fails_the_itad_part(tmp_path: Path) -> None:
    """The step's part counts the apps to ask, and a refused key fails it."""
    refused = Recorder()
    steam = FakeSteam(wishlist=[620], followed=[], fail=refused_by_itad)
    with opened(tmp_path, itad=True) as profile:
        run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY, progress=refused)

    start = refused.events.index("begin itad: 1")
    assert refused.events[start : start + 3] == ["begin itad: 1", "fail", "end"]


def test_itad_answers_load_into_itad_app(tmp_path: Path) -> None:
    """What IsThereAnyDeal says about an account app reaches its row, in the home country."""
    steam = FakeSteam(wishlist=[620], followed=[])
    with opened(tmp_path, itad=True) as profile:
        report = run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY)

        with profile.engine.connect() as connection:
            rows = connection.execute(
                select(ItadApp.appid, ItadApp.country, ItadApp.itad_best_shop)
            ).all()
    assert [tuple(row) for row in rows] == [(620, "BR", "Steam")]
    assert report.fetched[Kind.ITAD_APP] == 1


def failing(path: str, *appids: int) -> Callable[[httpx2.Request], int | None]:
    """
    Fail the requests to *path* that name any of *appids*, with HTTP 500.

    :param path: The endpoint's path, such as IGDB's ``/v4/external_games``.
    :param appids: The apps whose batches fail.
    :return: What a :class:`FakeSteam` takes as ``fail``.
    """
    named = {str(appid) for appid in appids}

    def fail(request: httpx2.Request) -> int | None:
        if not request.url.path.startswith(path):
            return None
        return (
            500 if named & set(re.findall(r'"(?:app/)?(\d+)"', request.content.decode())) else None
        )

    return fail


def test_a_failed_itad_batch_is_reported_and_the_next_archived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch that fails is reported by its endpoint, and the next batch is still asked."""
    monkeypatch.setattr("steam_manager.sync.ITAD_BATCH", 1)
    steam = FakeSteam(wishlist=[440, 620], followed=[], fail=failing("/lookup/", 440))
    with opened(tmp_path, itad=True) as profile:
        report = run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY)

        kept = set(profile.archive.fetched_at(ITAD, Kind.ITAD_APP, country="BR"))
    assert [line.split(" failed:")[0] for line in report.failed] == [
        "POST https://api.isthereanydeal.com/lookup/id/shop/61/v1"
    ]
    assert (kept, report.stopped) == ({"620"}, [])


def test_three_failed_itad_batches_end_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three failed batches in a row end the step, which says so; the later steps still run."""
    monkeypatch.setattr("steam_manager.sync.ITAD_BATCH", 1)
    steam = FakeSteam(wishlist=range(1, 6), followed=[], fail=failing("/lookup/", *range(1, 6)))
    with opened(tmp_path, itad=True) as profile:
        report = run(profile, steam, steps=[Step.WISHLIST, Step.ITAD, Step.REVIEWS], itad=KEY)

    assert sorted({batch[0] for batch in steam.itad_asked()}) == [1, 2, 3]
    assert len(report.failed) == 3
    assert report.stopped == ["stopping IsThereAnyDeal's batches: 3 failed in a row"]
    assert steam.methods()[-1] == "appreviewhistogram"


def test_a_batch_between_failed_itad_batches_starts_the_count_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only failed batches in a row end the step: one that succeeds starts the count again."""
    monkeypatch.setattr("steam_manager.sync.ITAD_BATCH", 1)
    steam = FakeSteam(wishlist=range(1, 6), followed=[], fail=failing("/lookup/", 1, 2, 4, 5))
    with opened(tmp_path, itad=True) as profile:
        report = run(profile, steam, steps=[Step.WISHLIST, Step.ITAD], itad=KEY)

    assert sorted({batch[0] for batch in steam.itad_asked()}) == [1, 2, 3, 4, 5]
    assert (len(report.failed), report.stopped) == (4, [])


def test_a_failed_igdb_batch_is_reported_and_the_next_archived(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch IGDB fails is reported by its endpoint, and the next batch is still asked."""
    monkeypatch.setattr("steam_manager.sync.IGDB_BATCH", 1)
    catalog(profile, [1, 2])
    steam = FakeSteam(fail=failing("/v4/external_games", 1))

    report = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert [line.split(" failed:")[0] for line in report.failed] == [
        "POST https://api.igdb.com/v4/external_games"
    ]
    assert (igdb_keys(profile), report.stopped) == ({"2"}, [])


def test_three_failed_igdb_batches_end_the_step(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three failed batches in a row end the step, which says so, and its token is ended."""
    monkeypatch.setattr("steam_manager.sync.IGDB_BATCH", 1)
    catalog(profile, range(1, 6))
    steam = FakeSteam(fail=failing("/v4/external_games", *range(1, 6)))

    report = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert sorted({batch[0] for batch in steam.igdb_asked()}) == [1, 2, 3]
    assert len(report.failed) == 3
    assert report.stopped == ["stopping IGDB's batches: 3 failed in a row"]
    assert steam.methods()[-1] == "revoke"


def test_igdb_batches_answered_full_end_no_streak(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch whose every app came back full was answered: IGDB works, so no streak ends it."""
    monkeypatch.setattr("steam_manager.sync.IGDB_BATCH", 1)
    monkeypatch.setattr("steam_manager.igdb.IGDB_LIMIT", 0)  # every answer is full
    catalog(profile, range(1, 6))
    steam = FakeSteam()

    report = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH)

    assert sorted({batch[0] for batch in steam.igdb_asked()}) == [1, 2, 3, 4, 5]
    assert (len(report.failed), report.stopped) == (5, [])


@pytest.mark.parametrize(
    ("error", "events"),
    [
        (KeyboardInterrupt, ["begin opening: None", "fail", "end"]),
        (asyncio.CancelledError, ["begin opening: None", "end"]),
    ],
    ids=["ctrl-c", "cancelled"],
)
def test_a_part_ctrl_c_stops_ends_failed(
    error: type[BaseException], events: Sequence[str]
) -> None:
    """A part Ctrl-C stops midway ends failed; one a load's cancellation ends doesn't."""
    recorder = Recorder()

    def stopped() -> NoReturn:
        with showing(recorder, "opening", None):
            raise error

    with pytest.raises(error):
        stopped()

    assert recorder.events == events


def test_chosen_apps_alone_get_full_entries_and_players(tmp_path: Path) -> None:
    """Chosen apps stand in for the account apps, and no app the account's point at is asked."""
    steam = FakeSteam(wishlist=[2778580], followed=[])
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        steam.asked.clear()

        run(profile, steam, steps={Step.APPS}, apps=[620], force=True)

    players = [
        params["appid"]
        for path, params in steam.asked
        if path == "/ISteamUserStats/GetNumberOfCurrentPlayers/v1/"
    ]
    # The account's 2778580 and its parent game, 1245620, which a forced sync asks again, aren't.
    assert steam.items_asked("BR") == [620]
    assert players == ["620"]


def test_chosen_apps_alone_get_review_totals_and_histograms(tmp_path: Path) -> None:
    """Chosen apps above 100 reviews get exact totals, and histograms, and no account app does."""
    steam = FakeSteam(wishlist=[620, 570], followed=[], reviews={570: (2_500_000, 314_930)})
    with opened(tmp_path, ["BR"]) as profile:
        run(profile, steam, steps={Step.WISHLIST, Step.APPS})
        steam.asked.clear()

        run(profile, steam, steps={Step.REVIEWS}, apps=[570])

        histograms = archived(profile, Kind.REVIEW_HISTOGRAM)
    assert reviews_asked(steam) == [(570, 1)]
    assert histograms == {"570"}


def test_chosen_apps_alone_go_to_itad(tmp_path: Path) -> None:
    """IsThereAnyDeal is asked about the chosen apps, not the other account apps."""
    steam = FakeSteam(wishlist=[620, 440], followed=[])
    with opened(tmp_path, itad=True) as profile:
        run(profile, steam, steps=[Step.WISHLIST])

        run(profile, steam, steps=[Step.ITAD], itad=KEY, apps=[440])

    assert steam.itad_asked() == [[440]]


def test_chosen_apps_go_to_igdb_without_a_listing(profile: OpenProfile) -> None:
    """IGDB is asked about chosen apps though no catalog is listed: the owner chose to tell it."""
    catalog(profile, [620, 400], listed=False)
    steam = FakeSteam()

    report = run(profile, steam, steps=[Step.IGDB], igdb=TWITCH, apps=[620])

    assert steam.igdb_asked() == [[620]]
    assert not report.igdb_unlisted


def test_chosen_apps_alone_go_to_augmented_steam(tmp_path: Path) -> None:
    """Augmented Steam is asked about the chosen apps, not the other account apps."""
    steam = FakeSteam(wishlist=[620, 400], followed=[])
    with opened(tmp_path, augmented=True) as profile:
        run(profile, steam, steps=[Step.WISHLIST])

        run(profile, steam, steps=[Step.AUGMENTED], apps=[400])

    assert steam.augmented_asked() == [400]


def test_many_chosen_apps_stay_under_sqlites_limit(tmp_path: Path) -> None:
    """1,200 chosen apps never reach a query whole: only the loader's own batches bind many."""
    bound: list[int] = []
    steam = FakeSteam(wishlist=[620], followed=[])
    with opened(tmp_path, ["BR"], itad=True) as profile:

        @event.listens_for(profile.engine, "before_cursor_execute")
        def count(  # SQLAlchemy's signature for the event
            _connection: object,
            _cursor: object,
            _statement: str,
            parameters: Sequence[object],
            _context: object,
            executemany: bool,  # noqa: FBT001  # passed by position
        ) -> None:
            # Every statement counts, not only a SELECT: a DELETE could bind the chosen apps too.
            if not executemany:
                bound.append(len(parameters))

        run(
            profile,
            steam,
            steps=[Step.APPS, Step.ITAD, Step.IGDB, Step.REVIEWS],
            apps=range(1, 1201),
            itad=KEY,
            igdb=TWITCH,
        )

    assert bound
    # The loader reads LOAD_BATCH keys at a time, some in two forms each.
    assert max(bound) <= 2 * LOAD_BATCH + 2
    assert len(steam.items_asked("BR")) == 1200
