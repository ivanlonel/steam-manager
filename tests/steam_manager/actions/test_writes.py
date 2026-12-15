"""Tests for a Steam write as its command and the server run it, printing nothing."""

import asyncio
from typing import TYPE_CHECKING

import httpx2
from sqlalchemy import func, select

from steam_manager.actions.writes import run_write
from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.credentials import SignIn, remember
from steam_manager.db.user_tables import SteamWrite
from steam_manager.profiles import ARCHIVE_FILE, open_profile
from steam_manager.writes import Write, WriteAction
from tests.steam_manager._accounts import ACCESS, GABEN, NO_STORE, Auth, add_profile, fake_context
from tests.steam_manager._progress import Recorder
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.loader._archive import put

if TYPE_CHECKING:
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
            ADD,
            [620],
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
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))
    steam = FakeSteam(fail=auth, token=ACCESS, wishlist=[])
    progress = Recorder()

    outcome = ran(home, store, steam, progress)

    assert (outcome.code, outcome.notes) == (0, [])
    assert outcome.summary[0] == "Added 1 app to the wishlist."
    assert outcome.summary[1].startswith("Fetched ")
    assert steam.wishlist == [620]
    assert log_size(home) == 1
    assert next(iter(progress.totals)) == "sign-in"
    assert progress.totals["wishlist add"] == 1


def test_run_write_ends_0_whatever_another_list_held(home: Path, store: MemoryStore) -> None:
    """An answer of another kind that opening the profile can't read is told, and fails nothing."""
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.LISTING, "", "BR", '{"appids": "not a list"}')
    steam = FakeSteam(token=ACCESS, wishlist=[])

    outcome = asyncio.run(
        run_write(fake_context(home, steam, store), folder, ADD, [620], progress=Recorder())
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


def refused(request: httpx2.Request) -> httpx2.Response | None:
    """
    Refuse to renew a sign-in, as Steam does for one that was revoked.

    :param request: The request.
    :return: The refusal, or ``None`` for another request.
    """
    if "GenerateAccessTokenForApp" not in request.url.path:
        return None
    return httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "8"})


def test_run_write_says_to_sign_in_again_when_steam_ended_the_sign_in(
    home: Path, store: MemoryStore
) -> None:
    """A sign-in Steam refuses to renew sends nothing, and is told to sign in again."""
    remember(store, GABEN, SignIn(Auth().refresh, renewable=True))
    steam = FakeSteam(fail=refused, wishlist=[])

    outcome = ran(home, store, steam)

    assert outcome.code == 1
    assert " ".join(outcome.notes) == (
        "error: wishlist add needs a sign-in: Steam no longer accepts this sign-in, which "
        "expired or was revoked; run steam-manager signin"
    )
    assert steam.wishlist == []


def test_run_write_without_a_credential_store_says_so(home: Path) -> None:
    """With nowhere to keep a sign-in, signing in wouldn't help, so it isn't advised."""
    outcome = ran(home, NO_STORE, FakeSteam(wishlist=[]))

    assert " ".join(outcome.notes) == (
        "error: wishlist add needs a sign-in: this system has no credential store steam-manager "
        "can use, so it can't keep a sign-in"
    )
