"""Tests for keeping a profile's Twitch app and IsThereAnyDeal key, each checked first."""

import asyncio
import json
from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.actions.keys import KeyRefusedError, keep_itad_key, keep_twitch_app
from steam_manager.credentials import NoCredentialStoreError, recall_itad_key, recall_twitch_app
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from tests.steam_manager._steam import IGDB_FIXTURES, FakeSteam, refused_by_itad
from tests.steam_manager.cli.conftest import GABEN, NO_STORE, fake_context

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from pathlib import Path

    from steam_manager.credentials import Credentials
    from tests._fakes import MemoryStore

CLIENT_ID: Final = "secret-id-7f3a"
"""A Twitch app's client ID."""
UNSEEN: Final = "secret-client-9b1c"
"""Its client secret, typed unseen."""
KEY: Final = "secret-itad-4e2d"
"""An IsThereAnyDeal key."""


def keeping(
    what: str, home: Path, steam: FakeSteam, store: Credentials, value: str
) -> Coroutine[None, None, None]:
    """
    Keep a Twitch app or an IsThereAnyDeal key for Gabe Newell's profile.

    :param what: ``twitch`` for a Twitch app whose client ID is ``value``, ``itad`` for a key.
    :param home: The data folder.
    :param steam: What the services answer.
    :param store: The credential store.
    :param value: The client ID or the key.
    :return: The keeping, to run.
    """
    context = fake_context(home, steam, store)
    if what == "twitch":
        return keep_twitch_app(context, GABEN, value, UNSEEN)
    return keep_itad_key(context, GABEN, value)


@pytest.mark.parametrize(
    ("what", "value", "named"),
    [("twitch", "\N{BYTE ORDER MARK}id", "client ID"), ("itad", "k\x00e\x00y\x00", "key")],
)
def test_a_key_that_isnt_printable_ascii_sends_nothing(
    home: Path, store: MemoryStore, what: str, value: str, named: str
) -> None:
    """A client ID or key with a byte order mark, or saved as UTF-16, is refused unasked."""
    steam = FakeSteam()

    with pytest.raises(KeyRefusedError) as caught:
        asyncio.run(keeping(what, home, steam, store, value))

    assert str(caught.value) == (
        f"the {named} holds a character that isn't printable ASCII, as a file saved as UTF-16 or "
        "with a byte order mark does: nothing was kept"
    )
    assert not steam.asked
    assert recall_twitch_app(store, GABEN) is None
    assert recall_itad_key(store, GABEN) is None


@pytest.mark.parametrize(
    ("client_id", "secret", "message"),
    [
        ("", UNSEEN, "no client ID was given"),
        (CLIENT_ID, "  ", "no client secret was given"),
    ],
)
def test_a_twitch_app_needs_both(
    home: Path, store: MemoryStore, client_id: str, secret: str, message: str
) -> None:
    """An empty client ID or secret keeps nothing and asks Twitch nothing."""
    steam = FakeSteam()

    with pytest.raises(KeyRefusedError, match=rf"^{message}$"):
        asyncio.run(keep_twitch_app(fake_context(home, steam, store), GABEN, client_id, secret))

    assert not steam.asked


def test_a_key_needs_text(home: Path, store: MemoryStore) -> None:
    """A blank key keeps nothing and asks IsThereAnyDeal nothing."""
    steam = FakeSteam()

    with pytest.raises(KeyRefusedError, match=r"^no key was given$"):
        asyncio.run(keeping("itad", home, steam, store, "  "))

    assert not steam.asked


@pytest.mark.parametrize("what", ["twitch", "itad"])
def test_a_store_that_cant_keep_it_fails_before_any_request(home: Path, what: str) -> None:
    """With no credential store, nothing is sent to be checked."""
    steam = FakeSteam()

    with pytest.raises(NoCredentialStoreError):
        asyncio.run(keeping(what, home, steam, NO_STORE, CLIENT_ID if what == "twitch" else KEY))

    assert not steam.asked


def test_a_twitch_app_twitch_refuses_is_not_kept(home: Path, store: MemoryStore) -> None:
    """A client ID and secret Twitch refuses are never kept, and the refusal holds neither."""
    body = json.loads((IGDB_FIXTURES / "refused_token.json").read_bytes())
    steam = FakeSteam(
        fail=lambda request: (
            httpx2.Response(403, json=body) if request.url.path == "/oauth2/token" else None
        )
    )

    with pytest.raises(KeyRefusedError) as caught:
        asyncio.run(keeping("twitch", home, steam, store, CLIENT_ID))

    assert str(caught.value) == (
        "Twitch refused the client ID and secret (HTTP 403): nothing was kept"
    )
    assert recall_twitch_app(store, GABEN) is None


def test_the_checking_token_is_revoked_once_kept(home: Path, store: MemoryStore) -> None:
    """The Twitch app is kept before the token that checked it is ended."""
    kept_at_revoke: list[TwitchApp | None] = []

    def watching(request: httpx2.Request) -> None:
        if request.url.path == "/oauth2/revoke":
            kept_at_revoke.append(recall_twitch_app(store, GABEN))

    steam = FakeSteam(fail=watching)

    asyncio.run(keeping("twitch", home, steam, store, CLIENT_ID))

    assert steam.methods() == ["token", "revoke"]
    assert kept_at_revoke == [TwitchApp(CLIENT_ID, UNSEEN)]


def test_a_key_is_kept_once_checked(home: Path, store: MemoryStore) -> None:
    """The key is checked with IsThereAnyDeal, then kept, without its surrounding spaces."""
    steam = FakeSteam()

    asyncio.run(keeping("itad", home, steam, store, f" {KEY}\n"))

    assert steam.methods() == ["lookup", "prices"]
    assert recall_itad_key(store, GABEN) == ItadKey(KEY)


def test_a_key_itad_refuses_is_not_kept(home: Path, store: MemoryStore) -> None:
    """A key IsThereAnyDeal refuses is never kept, and the refusal doesn't hold it."""
    with pytest.raises(KeyRefusedError) as caught:
        asyncio.run(keeping("itad", home, FakeSteam(fail=refused_by_itad), store, KEY))

    assert str(caught.value) == "IsThereAnyDeal refused the API key (HTTP 403): nothing was kept"
    assert recall_itad_key(store, GABEN) is None
