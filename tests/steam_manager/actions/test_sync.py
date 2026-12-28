"""Tests for syncs as the commands and the server run them, printing nothing."""

import asyncio
import io
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import DatabaseError

from steam_manager.actions.context import reported
from steam_manager.actions.sync import Access, run_full_catalog, run_sync
from steam_manager.cli.output import PlainProgress
from steam_manager.credentials import remember
from steam_manager.db.schema.licenses import License
from steam_manager.profiles import DATABASE_FILE, open_profile
from steam_manager.sync import Step
from tests.steam_manager._accounts import ACCESS, GABEN, Auth, add_profile, fake_context
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._steam_folder import keep_file

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore


@pytest.mark.parametrize("signed_in", [True, False])
def test_a_run_of_chosen_apps_asks_them_alone(
    home: Path, store: MemoryStore, *, signed_in: bool
) -> None:
    """Chosen apps are asked again each run, alone, with their store pages when signed in."""
    folder = add_profile(home)
    auth = Auth()
    if signed_in:
        remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, token=ACCESS, wishlist=[400], followed=[])
    context = fake_context(home, steam, store)

    for _ in range(2):
        outcome = asyncio.run(
            run_sync(context, folder, appids=[620], progress=PlainProgress(io.StringIO()))
        )
        assert outcome.code == 0

    assert steam.items_asked("BR") == [620, 620]
    assert steam.pages_asked() == ([620, 620] if signed_in else [])
    assert auth.apps_asked == [[620], [620]]
    assert "GetWishlist" not in steam.methods()
    assert not auth.packages_asked


def test_a_sync_of_chosen_apps_reads_no_collections(
    home: Path, store: MemoryStore, tmp_path: Path
) -> None:
    """The collections are the account's, not an app's: only a sync of the account reads them."""
    folder = add_profile(home)
    keep_file(tmp_path / "steam", GABEN)
    context = replace(
        fake_context(home, FakeSteam(), store), steam_folders=lambda: [tmp_path / "steam"]
    )

    def summary(appids: list[int] | None) -> str:
        started = run_sync(context, folder, appids=appids, progress=PlainProgress(io.StringIO()))
        return "\n".join(asyncio.run(started).summary)

    assert "library" not in summary([620]).lower()
    assert "library_collections 1" in summary(None)


def test_the_licenses_outlive_a_run_that_opens_no_profile(home: Path, store: MemoryStore) -> None:
    """No other logon may come for a day, so its licenses are archived before anything can fail."""
    folder = add_profile(home)
    auth = Auth()
    remember(store, GABEN, auth.sign_in)
    (folder / DATABASE_FILE).write_bytes(b"not a database, though its name says so" * 100)
    context = fake_context(home, FakeSteam(auth=auth, token=ACCESS), store)

    with pytest.raises(DatabaseError):
        asyncio.run(run_sync(context, folder, progress=PlainProgress(io.StringIO())))

    (folder / DATABASE_FILE).unlink()
    with open_profile(folder) as opened, opened.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(License)) == 2


def test_an_access_never_shows_its_token() -> None:
    """What a sign-in gave a run, in a traceback, shows everything but the access token."""
    assert repr(Access("secret-token", pasted=True)) == (
        "Access(refused=None, pasted=True, fetched=())"
    )


@pytest.mark.parametrize("run", ["sync", "catalog"])
def test_a_profile_file_that_isnt_sqlite_is_let_through(
    home: Path, store: MemoryStore, run: str
) -> None:
    """A database that isn't SQLite raises the error ``reported`` names, for its one line."""
    folder = add_profile(home)
    (folder / DATABASE_FILE).write_bytes(b"not a database, though its name says so" * 100)
    context = fake_context(home, FakeSteam(), store)
    quiet = PlainProgress(io.StringIO())
    started = (
        run_sync(context, folder, steps=[Step.LOOKUPS], progress=quiet)
        if run == "sync"
        else run_full_catalog(context, folder, progress=quiet)
    )

    with pytest.raises(DatabaseError) as caught:
        asyncio.run(started)

    assert reported(caught.value) == (
        "this profile's archive or database can't be read as SQLite (file is not a database)"
    )
