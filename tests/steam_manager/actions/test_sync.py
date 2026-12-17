"""Tests for syncs as the commands and the server run them, printing nothing."""

import asyncio
import io
from typing import TYPE_CHECKING

import pytest
from sqlalchemy.exc import DatabaseError

from steam_manager.actions.context import reported
from steam_manager.actions.sync import run_full_catalog, run_sync
from steam_manager.cli.output import PlainProgress
from steam_manager.credentials import SignIn, remember
from steam_manager.profiles import DATABASE_FILE
from steam_manager.sync import Step
from tests.steam_manager._accounts import ACCESS, GABEN, Auth, add_profile, fake_context
from tests.steam_manager._steam import FakeSteam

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
        remember(store, GABEN, SignIn(auth.refresh, renewable=True))
    steam = FakeSteam(fail=auth, token=ACCESS, wishlist=[400], followed=[])
    context = fake_context(home, steam, store)

    for _ in range(2):
        outcome = asyncio.run(
            run_sync(context, folder, appids=[620], progress=PlainProgress(io.StringIO()))
        )
        assert outcome.code == 0

    assert steam.items_asked("BR") == [620, 620]
    assert steam.pages_asked() == ([620, 620] if signed_in else [])
    assert "GetWishlist" not in steam.methods()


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
