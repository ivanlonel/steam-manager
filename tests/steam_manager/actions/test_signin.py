"""Tests for ending a profile's sign-in, which the commands and the server share."""

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

from steam_manager.actions.signin import sign_out
from steam_manager.credentials import SignIn, recall, remember
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._tokens import fake_token
from tests.steam_manager.cli.conftest import GABEN, NOW, Auth, fake_context

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore


def test_sign_out_revokes_then_forgets(home: Path, store: MemoryStore) -> None:
    """A renewable sign-in is revoked at Steam, then forgotten."""
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    signed_in = asyncio.run(sign_out(fake_context(home, FakeSteam(fail=auth), store), GABEN))

    assert signed_in
    assert auth.revoked == [auth.refresh]
    assert recall(store, GABEN) is None


def test_a_pasted_token_is_only_forgotten(home: Path, store: MemoryStore) -> None:
    """A token pasted from the browser can't be revoked from here, so Steam isn't asked."""
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW + timedelta(hours=1)), renewable=False))
    steam = FakeSteam()

    assert asyncio.run(sign_out(fake_context(home, steam, store), GABEN))
    assert steam.methods() == []
    assert recall(store, GABEN) is None


def test_sign_out_without_a_sign_in_says_so(home: Path, store: MemoryStore) -> None:
    """With nothing kept, nothing is asked and the answer says it wasn't signed in."""
    steam = FakeSteam()

    assert not asyncio.run(sign_out(fake_context(home, steam, store), GABEN))
    assert steam.methods() == []
