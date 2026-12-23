"""Tests for what the commands and the server say about a profile."""

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from steam_manager.actions.profiles import (
    NO_ITAD_KEY,
    ProfileChangeError,
    add_profile,
    invalid,
    itad_line,
    remove_profile,
    sign_in_line,
)
from steam_manager.actions.signin import LEFT_BEHIND
from steam_manager.credentials import (
    ACCESS_SERVICE,
    CELL_SERVICE,
    SignIn,
    machine_id,
    recall,
    recall_itad_key,
    recall_twitch_app,
    remember,
    remember_google_key,
    remember_itad_key,
    remember_notion_token,
    remember_twitch_app,
)
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from steam_manager.profiles import SETTINGS_FILE, Settings, read_settings
from steam_manager.steam.community import INDIVIDUAL_BASE
from tests.steam_manager._accounts import GABEN, NOW, Auth, fake_context
from tests.steam_manager._accounts import add_profile as profile_for_gaben
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._tokens import CLIENT, MOBILE, fake_token
from tests.steam_manager.cloud._google import KEY
from tests.steam_manager.test_credentials import LockedStore

if TYPE_CHECKING:
    from tests._fakes import MemoryStore


def test_itad_line_gives_no_command_advice(store: MemoryStore) -> None:
    """On with no key kept, the line says so and names no command: the server has none."""
    settings = Settings(steamid=GABEN, home_country="BR", itad=True)

    assert itad_line(store, settings) == NO_ITAD_KEY == "IsThereAnyDeal: on, but no key is kept"


@pytest.mark.parametrize(
    ("audience", "line"),
    [
        (CLIENT, "Signed in: until 2027-06-16 12:00 UTC"),
        (MOBILE, "Signed in: no, an earlier version's sign-in is no longer used: sign in again"),
    ],
)
def test_sign_in_line_tells_an_old_sign_in(
    store: MemoryStore, audience: tuple[str, ...], line: str
) -> None:
    """An earlier version's sign-in is no sign-in, however long its token would last."""
    token = fake_token(GABEN, NOW + timedelta(days=200), audience=audience)
    remember(store, GABEN, SignIn(token, renewable=True, account_name="secret-name"))

    assert sign_in_line(store, GABEN, NOW) == line


def test_invalid_names_each_setting() -> None:
    """Each failure names its setting, then why, one after the other."""
    with pytest.raises(ValidationError) as caught:
        Settings(steamid=GABEN, home_country="B", language="klingon")

    assert invalid(caught.value) == (
        "home_country: Value error, a country is two letters, such as BR, not 'B'; "
        "language: Value error, 'klingon' isn't a Steam language code, such as english or "
        "brazilian"
    )


def test_add_profile_twice_says_it_exists(home: Path, store: MemoryStore) -> None:
    """A second profile for an account is refused, naming the first one's folder, which stays."""
    context = fake_context(home, FakeSteam(), store)
    settings = Settings(steamid=INDIVIDUAL_BASE + 1, home_country="BR")
    folder = asyncio.run(add_profile(context, str(GABEN), settings))

    with pytest.raises(ProfileChangeError) as caught:
        asyncio.run(add_profile(context, str(GABEN), settings.model_copy(update={"itad": True})))

    assert str(caught.value) == f"the account has a profile already: {folder}"
    assert read_settings(folder) == settings.model_copy(update={"steamid": GABEN})


def test_removing_a_profile_forgets_everything(home: Path, store: MemoryStore) -> None:
    """Removing signs the profile out at Steam, forgets all the store holds, deletes its folder."""
    folder = profile_for_gaben(home)
    auth = Auth()
    remember(store, GABEN, auth.sign_in)
    remember_twitch_app(store, GABEN, TwitchApp("secret-id", "secret-client"))
    remember_itad_key(store, GABEN, ItadKey("secret-itad"))
    remember_notion_token(store, GABEN, "secret-notion")
    remember_google_key(store, GABEN, KEY)
    machine_id(store, GABEN)
    store.entries[ACCESS_SERVICE, str(GABEN)] = "secret-access"
    store.entries[CELL_SERVICE, str(GABEN)] = "31"

    said = asyncio.run(remove_profile(fake_context(home, FakeSteam(auth=auth), store), folder))

    assert said == f"Removed {folder}."
    assert not any(home.iterdir())
    assert auth.revoked == [auth.refresh]
    assert not store.entries


def test_removing_a_profile_says_what_an_old_sign_in_leaves(
    home: Path, store: MemoryStore
) -> None:
    """A removal can't end an earlier version's sign-in at Steam, and says so."""
    folder = profile_for_gaben(home)
    old = fake_token(GABEN, NOW + timedelta(days=200), audience=MOBILE)
    remember(store, GABEN, SignIn(old, renewable=True))

    said = asyncio.run(remove_profile(fake_context(home, FakeSteam(), store), folder))

    assert said == f"Removed {folder}. {LEFT_BEHIND}"
    assert not store.entries


def test_a_held_folder_keeps_the_profile(
    home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder another program holds stays whole, signed in, with its keys; the error says why."""
    folder = profile_for_gaben(home)
    auth = Auth()
    sign_in = auth.sign_in
    remember(store, GABEN, sign_in)
    remember_twitch_app(store, GABEN, TwitchApp("secret-id", "secret-client"))
    remember_itad_key(store, GABEN, ItadKey("secret-itad"))

    def in_use(self: Path, _target: Path) -> Path:
        raise PermissionError(13, "The process cannot access the file", str(self))

    monkeypatch.setattr(Path, "rename", in_use)

    with pytest.raises(ProfileChangeError) as caught:
        asyncio.run(remove_profile(fake_context(home, FakeSteam(auth=auth), store), folder))

    assert str(caught.value) == (
        f"can't remove {folder}: The process cannot access the file; close what has its files open"
    )
    assert (folder / SETTINGS_FILE).exists()
    assert not auth.revoked
    assert recall(store, GABEN) == sign_in
    assert recall_twitch_app(store, GABEN) == TwitchApp("secret-id", "secret-client")
    assert recall_itad_key(store, GABEN) == ItadKey("secret-itad")


def test_a_failed_sign_out_puts_the_folder_back(home: Path) -> None:
    """A credential store that fails keeps the profile where it was, and the error says so."""
    folder = profile_for_gaben(home)

    with pytest.raises(ProfileChangeError) as caught:
        asyncio.run(remove_profile(fake_context(home, FakeSteam(), LockedStore()), folder))

    assert str(caught.value).endswith(f"; {folder} was kept")
    assert [path.name for path in home.iterdir()] == [folder.name]
    assert (folder / SETTINGS_FILE).exists()
