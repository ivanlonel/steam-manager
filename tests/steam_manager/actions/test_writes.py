"""Tests for a Steam write as its command and the server run it, printing nothing."""

import asyncio
from contextlib import ExitStack
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qs

import httpx2
import pytest
from sqlalchemy import func, select

from steam_manager.actions.writes import (
    MATCH,
    match_category,
    run_category_change,
    run_write,
)
from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.credentials import SignIn, remember
from steam_manager.db.schema.licenses import License
from steam_manager.db.user_tables import SteamWrite
from steam_manager.organize.common import UserDataError
from steam_manager.profiles import ARCHIVE_FILE, DATABASE_FILE, open_profile
from steam_manager.sync import Step, sync
from steam_manager.wishlist_categories import Category, CategoryChange, categories, change_of
from steam_manager.writes import Write, WriteAction
from tests.steam_manager._accounts import ACCESS, GABEN, NO_STORE, Auth, add_profile, fake_context
from tests.steam_manager._locks import write_locked
from tests.steam_manager._progress import Recorder
from tests.steam_manager._steam import FakeCategory, FakeSteam, fake_transport
from tests.steam_manager.loader._archive import put

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from steam_manager.actions.sync import SyncOutcome
    from steam_manager.credentials import Credentials
    from tests._fakes import MemoryStore

ADD = Write(WriteAction.WISHLIST_ADD)
"""Adding to the wishlist."""


def ran(
    home: Path, store: Credentials, steam: FakeSteam, progress: Recorder | None = None
) -> SyncOutcome:
    """
    Add app 620 to a new profile's wishlist.

    :param home: The data folder.
    :param store: The credential store.
    :param steam: The fake Steam.
    :param progress: Records the parts, when given.
    :return: The outcome.
    """
    return asyncio.run(
        run_write(
            fake_context(home, steam, store),
            add_profile(home),
            [(ADD, [620])],
            progress=progress or Recorder(),
        )
    )


def log_size(home: Path) -> int | None:
    """
    Count the write log's rows.

    :param home: The data folder, with one profile.
    :return: How many.
    """
    with open_profile(home / str(GABEN)) as opened, opened.engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(SteamWrite))


def test_run_write_renews_the_sign_in_then_tells_what_it_did(
    home: Path, store: MemoryStore
) -> None:
    """The apps come first, then what fetching the list found, as a sync tells it."""
    auth = Auth()
    remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, token=ACCESS, wishlist=[])
    progress = Recorder()

    outcome = ran(home, store, steam, progress)

    assert (outcome.code, outcome.notes) == (0, [])
    assert outcome.summary[0] == "Added 1 app to the wishlist."
    assert outcome.summary[1].startswith("Fetched ")
    assert steam.wishlist == [620]
    assert log_size(home) == 1
    assert next(iter(progress.totals)) == "sign-in"
    assert progress.totals["wishlist add"] == 1


def test_a_write_that_renews_keeps_the_licenses(home: Path, store: MemoryStore) -> None:
    """Its logon brings the licenses, which are kept; their packages wait for a sync."""
    auth = Auth()
    remember(store, GABEN, auth.sign_in)

    outcome = ran(home, store, FakeSteam(auth=auth, token=ACCESS, wishlist=[]))

    assert ": licenses 1, wishlist " in outcome.summary[1]
    with open_profile(home / str(GABEN)) as opened, opened.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(License)) == 2
    assert not auth.packages_asked


def test_run_write_ends_0_whatever_another_list_held(home: Path, store: MemoryStore) -> None:
    """An answer of another kind that opening the profile can't read is told, and fails nothing."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.LISTING, "", "BR", '{"appids": "not a list"}')
    steam = FakeSteam(token=ACCESS, wishlist=[])

    outcome = asyncio.run(
        run_write(fake_context(home, steam, store), folder, [(ADD, [620])], progress=Recorder())
    )

    assert outcome.code == 0
    assert any("listing" in line for line in outcome.summary)


def test_run_write_ends_1_when_an_app_failed(home: Path, store: MemoryStore) -> None:
    """A run that didn't change every app says which, and its code is 1."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    steam = FakeSteam(
        token=ACCESS,
        wishlist=[],
        fail=lambda request: 403 if "AddToWishlist" in request.url.path else None,
    )

    outcome = ran(home, store, steam)

    assert outcome.code == 1
    assert outcome.summary[0] == "1 app failed: 620 (not fetched yet) (HTTP 403)."


def test_run_write_refuses_without_a_sign_in(home: Path, store: MemoryStore) -> None:
    """A profile that isn't signed in sends nothing at all, and is told how to sign in."""
    steam = FakeSteam(wishlist=[])

    outcome = ran(home, store, steam)

    assert (outcome.code, outcome.summary) == (1, [])
    assert outcome.notes == ["error: wishlist add needs a sign-in: run steam-manager signin"]
    assert not steam.asked
    assert log_size(home) == 0


def test_a_match_without_a_sign_in_is_named_as_one(home: Path, store: MemoryStore) -> None:
    """Its one half can be a removal, which isn't what the user asked for."""
    taking = [(Write(WriteAction.CATEGORY_REMOVE, category="Co-op"), [620])]
    context = fake_context(home, FakeSteam(), store)

    outcome = asyncio.run(
        run_write(context, add_profile(home), taking, progress=Recorder(), what=MATCH)
    )

    assert outcome.notes == ["error: category match needs a sign-in: run steam-manager signin"]


def test_run_write_says_to_sign_in_again_when_steam_ended_the_sign_in(
    home: Path, store: MemoryStore
) -> None:
    """A sign-in Steam refuses to log on writes nothing, and is told to sign in again."""
    auth = Auth()
    auth.logon_eresult = 26
    remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, wishlist=[])

    outcome = ran(home, store, steam)

    assert outcome.code == 1
    assert " ".join(outcome.notes) == (
        "error: wishlist add needs a sign-in: Steam no longer accepts this sign-in, which "
        "expired or was revoked; run steam-manager signin"
    )
    assert steam.wishlist == []


def test_run_write_on_a_locked_account_sends_nothing(home: Path, store: MemoryStore) -> None:
    """Nothing is changed for an account Steam has locked, and no new sign-in is advised."""
    auth = Auth()
    auth.locked = True
    remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, wishlist=[])

    outcome = ran(home, store, steam)

    assert (outcome.code, outcome.summary) == (1, [])
    assert " ".join(outcome.notes) == (
        "error: wishlist add needs a sign-in: Steam has locked this account, "
        "as the Steam client explains"
    )
    assert steam.wishlist == []


def test_run_write_without_a_credential_store_says_so(home: Path) -> None:
    """With nowhere to keep a sign-in, signing in wouldn't help, so it isn't advised."""
    outcome = ran(home, NO_STORE, FakeSteam(wishlist=[]))

    assert " ".join(outcome.notes) == (
        "error: wishlist add needs a sign-in: this system has no credential store steam-manager "
        "can use, so it can't keep a sign-in"
    )


def coop(*apps: int) -> FakeSteam:
    r"""
    Fake Steam for a wishlist of three apps with one category, Co-op (7).

    :param \*apps: The apps in it.
    :return: The fake Steam.
    """
    held = {7: FakeCategory("Co-op", set(apps))}
    return FakeSteam(token=ACCESS, wishlist=[620, 400, 70], categories=held)


def synced(home: Path, steam: FakeSteam) -> Path:
    """
    Create a profile and load its wishlist, as a signed-in sync does.

    :param home: The data folder.
    :param steam: The fake Steam, which then forgets what it was asked.
    :return: The profile's folder.
    """
    folder = add_profile(home)
    steps = {Step.WISHLIST}
    with open_profile(folder) as opened:
        asyncio.run(sync(opened, fake_transport(steam), steps=steps, access_token=ACCESS))
    steam.asked.clear()
    return folder


@pytest.mark.parametrize(
    ("held", "appids", "plans"),
    [
        ([620, 400], [400, 70], [("category add", [70], []), ("category remove", [620], [])]),
        ([620], [620, 400], [("category add", [400], [])]),
        ([620, 400], [620, 999], [("category remove", [400], [999])]),
        ([620], [], [("category remove", [620], [])]),
        ([620], [620], [("category add", [], [])]),
        ([], [999], [("category add", [], [999])]),
    ],
)
def test_a_match_puts_in_what_is_missing_and_takes_out_the_rest(
    home: Path,
    held: list[int],
    appids: list[int],
    plans: list[tuple[str, list[int], list[int]]],
) -> None:
    """A half with nothing to do is dropped; the apps off the wishlist are told all the same."""
    with open_profile(synced(home, coop(*held))) as opened:
        found = match_category(opened.engine, "co-op", appids)

    assert [
        (str(plan.write.action), [each.appid for each in plan.changing], plan.off_wishlist)
        for plan in found
    ] == plans
    assert {plan.write.category for plan in found} == {"Co-op"}


@pytest.mark.parametrize(
    ("appids", "empties"), [([], True), ([999], True), ([400], False), ([620], False)]
)
def test_a_match_that_empties_the_category_says_why(
    home: Path, appids: list[int], *, empties: bool
) -> None:
    """A filter with a mistake in it often keeps nothing, which the apps taken out don't tell."""
    with open_profile(synced(home, coop(620, 70))) as opened:
        plans = match_category(opened.engine, "Co-op", appids)

    told = "The filter keeps no app of the wishlist: this leaves Co-op empty."
    assert (told in plans[-1].lines()) == empties


def test_a_match_creates_a_category_only_when_told(home: Path) -> None:
    """A new category holds nothing to take out."""
    with open_profile(synced(home, coop())) as opened:
        with pytest.raises(UserDataError, match="no wishlist category is called Duo"):
            match_category(opened.engine, "Duo", [620])
        (plan,) = match_category(opened.engine, "Duo", [620], create=True)

    assert (plan.write.create, [each.appid for each in plan.changing]) == (True, [620])


MATCHED: Final = {
    "": (["Put 1 app in Co-op.", "Took 1 app out of Co-op."], {400, 70}),
    '"remove":false': (
        [
            "1 app to go in Co-op failed: 70 (not fetched yet) (HTTP 403).",
            "Took 1 app out of Co-op.",
        ],
        {400},
    ),
    '"remove":true': (
        [
            "Put 1 app in Co-op.",
            "1 app to come out of Co-op failed: 620 (not fetched yet) (HTTP 403).",
        ],
        {620, 400, 70},
    ),
}
"""What a match says and leaves in the category, by the half that fails."""


@pytest.mark.parametrize("failing", MATCHED)
def test_a_match_sends_and_logs_both_halves(home: Path, store: MemoryStore, failing: str) -> None:
    """One half's failure doesn't stop the other, but the run ends well only when both do."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    steam = coop(620, 400)
    folder = synced(home, steam)
    with open_profile(folder) as opened:
        plans = match_category(opened.engine, "Co-op", [400, 70])

    def fail(request: httpx2.Request) -> int | None:
        asked = parse_qs(request.content.decode()).get("input_json", [""])[0]
        return 403 if failing and failing in asked else None

    steam.fail = fail

    writes = [(plan.write, [each.appid for each in plan.changing]) for plan in plans]
    context = fake_context(home, steam, store)
    outcome = asyncio.run(run_write(context, folder, writes, progress=Recorder()))

    assert outcome.code == (1 if failing else 0)
    assert steam.categories is not None
    said, left = MATCHED[failing]
    assert (outcome.summary[:2], steam.categories[7].apps) == (said, left)
    assert len([line for line in outcome.summary if line.startswith("Fetched ")]) == 1
    assert log_size(home) == 2


def changed(home: Path, store: Credentials, steam: FakeSteam, *, to: str | bool) -> SyncOutcome:
    """
    Rename the category Co-op, or turn its notifications on or off, in a new profile.

    :param home: The data folder.
    :param store: The credential store.
    :param steam: The fake Steam.
    :param to: The new name, or whether to turn the notifications on.
    :return: The outcome.
    """
    failing, steam.fail = steam.fail, lambda _request: None
    folder = synced(home, steam)
    steam.fail = failing
    with open_profile(folder) as opened:
        change = change_of(opened.engine, "Co-op", to=to)
    context = fake_context(home, steam, store)
    return asyncio.run(run_category_change(context, folder, change, progress=Recorder()))


def known(home: Path) -> Category | None:
    """
    Read the category from the profile's database.

    :param home: The data folder, with one profile.
    :return: The category Steam calls 7.
    """
    with open_profile(home / str(GABEN)) as opened:
        found = [each for each in categories(opened.engine) if each.categoryid == 7]
    return found[0] if found else None


@pytest.mark.parametrize(
    ("to", "method", "line"),
    [
        ("Duo", "RenameWishlistCategory", "Renamed the wishlist category Co-op to Duo."),
        (
            True,
            "SetWishlistCategoryNotifications",
            "Turned the notifications of the wishlist category Co-op on.",
        ),
    ],
)
def test_a_category_change_is_one_request_then_a_fetch(
    home: Path, store: MemoryStore, *, to: str | bool, method: str, line: str
) -> None:
    """The wishlist fetched after it brings the database what Steam has, and nothing is logged."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    steam = coop(620)

    outcome = changed(home, store, steam, to=to)

    assert (outcome.code, outcome.summary[0], outcome.notes) == (0, line, [])
    assert steam.methods()[:2] == [method, "GetWishlist"]
    assert steam.methods().count(method) == 1
    found = known(home)
    assert found is not None
    assert (found.name, found.notifies) == ((to, False) if isinstance(to, str) else ("Co-op", to))
    assert log_size(home) == 0


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (
            lambda: httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "15"}),
            "/IWishlistService/RenameWishlistCategory/v1/ refused category 7: EResult 15",
        ),
        (lambda: 403, "HTTP 403"),
    ],
)
def test_a_category_change_steam_refuses_ends_1(
    home: Path, store: MemoryStore, answer: Callable[[], int | httpx2.Response], why: str
) -> None:
    """The wishlist is fetched all the same: the answer may be all that was lost."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    steam = coop(620)
    steam.fail = lambda request: answer() if "Rename" in request.url.path else None

    outcome = changed(home, store, steam, to="Duo")

    assert outcome.code == 1
    assert outcome.summary[0].startswith("Failed: ")
    assert why in outcome.summary[0]
    assert ACCESS not in " ".join(outcome.summary)
    assert "GetWishlistCategories" in steam.methods()


def test_a_category_change_needs_a_sign_in(home: Path, store: MemoryStore) -> None:
    """Without one nothing is sent, and the error names the change."""
    steam = coop(620)

    outcome = changed(home, store, steam, to="Duo")

    assert outcome.code == 1
    assert outcome.notes == ["error: category rename needs a sign-in: run steam-manager signin"]
    assert not steam.asked


def test_a_category_changed_under_a_lock_is_told(home: Path, store: MemoryStore) -> None:
    """The change is made, so a load that another program blocks doesn't hide it."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    steam = coop(620)
    folder = synced(home, steam)
    change = CategoryChange(Category(7, "Co-op", notifies=False, apps=frozenset()), "Duo")

    with ExitStack() as held:

        def lock(request: httpx2.Request) -> None:
            if "Rename" in request.url.path:
                held.enter_context(write_locked(folder / DATABASE_FILE))

        steam.fail = lock
        context = fake_context(home, steam, store)
        sending = run_category_change(context, folder, change, progress=Recorder())
        outcome = asyncio.run(sending)

    assert outcome.code == 1
    assert outcome.summary[0] == "Renamed the wishlist category Co-op to Duo."
    assert "Stopped: another program is writing this profile's files" in outcome.summary
