"""Tests for what the commands and the server say about a profile."""

import asyncio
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
)
from steam_manager.credentials import (
    SignIn,
    recall,
    recall_google_key,
    recall_itad_key,
    recall_notion_token,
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
from tests.steam_manager._accounts import GABEN, Auth, fake_context
from tests.steam_manager._accounts import add_profile as profile_for_gaben
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.cloud._google import KEY
from tests.steam_manager.test_credentials import LockedStore

if TYPE_CHECKING:
    from tests._fakes import MemoryStore


def test_itad_line_gives_no_command_advice(store: MemoryStore) -> None:
    """On with no key kept, the line says so and names no command: the server has none."""
    settings = Settings(steamid=GABEN, home_country="BR", itad=True)

    assert itad_line(store, settings) == NO_ITAD_KEY == "IsThereAnyDeal: on, but no key is kept"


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


def test_remove_profile_signs_out_forgets_and_deletes(home: Path, store: MemoryStore) -> None:
    """Removing signs the profile out at Steam, forgets its keys, then deletes its folder."""
    folder = profile_for_gaben(home)
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))
    remember_twitch_app(store, GABEN, TwitchApp("secret-id", "secret-client"))
    remember_itad_key(store, GABEN, ItadKey("secret-itad"))
    remember_notion_token(store, GABEN, "secret-notion")
    remember_google_key(store, GABEN, KEY)

    asyncio.run(remove_profile(fake_context(home, FakeSteam(fail=auth), store), folder))

    assert recall_notion_token(store, GABEN) is None
    assert recall_google_key(store, GABEN) is None
    assert not any(home.iterdir())
    assert auth.revoked == [auth.refresh]
    assert recall(store, GABEN) is None
    assert recall_twitch_app(store, GABEN) is None
    assert recall_itad_key(store, GABEN) is None


def test_a_held_folder_keeps_the_profile(
    home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder another program holds stays whole, signed in, with its keys; the error says why."""
    folder = profile_for_gaben(home)
    auth = Auth()
    sign_in = SignIn(auth.refresh, renewable=True)
    remember(store, GABEN, sign_in)
    remember_twitch_app(store, GABEN, TwitchApp("secret-id", "secret-client"))
    remember_itad_key(store, GABEN, ItadKey("secret-itad"))

    def in_use(self: Path, _target: Path) -> Path:
        raise PermissionError(13, "The process cannot access the file", str(self))

    monkeypatch.setattr(Path, "rename", in_use)

    with pytest.raises(ProfileChangeError) as caught:
        asyncio.run(remove_profile(fake_context(home, FakeSteam(fail=auth), store), folder))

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
