"""Tests for syncs as the commands and the server run them, printing nothing."""

import asyncio
import io
from typing import TYPE_CHECKING

from steam_manager.actions.sync import run_sync
from steam_manager.cli.output import PlainProgress
from steam_manager.credentials import SignIn, remember
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.cli.conftest import ACCESS, GABEN, Auth, add_profile, fake_context

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore


def test_a_run_of_chosen_apps_asks_them_alone_without_signing_in(
    home: Path, store: MemoryStore
) -> None:
    """Chosen apps are asked again each run, alone, and the sign-in isn't renewed for them."""
    folder = add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))
    steam = FakeSteam(fail=auth, token=ACCESS, wishlist=[400], followed=[])
    context = fake_context(home, steam, store)

    for _ in range(2):
        outcome = asyncio.run(
            run_sync(context, folder, appids=[620], progress=PlainProgress(io.StringIO()))
        )
        assert outcome.code == 0

    assert steam.items_asked("BR") == [620, 620]
    assert not {"GenerateAccessTokenForApp", "GetWishlist"} & set(steam.methods())
