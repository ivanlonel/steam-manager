"""Tests for profiles: their settings, their folders, and where those folders live."""

import json
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.db.schema.apps import App
from steam_manager.profiles import (
    ARCHIVE_FILE,
    DATABASE_FILE,
    SETTINGS_FILE,
    Settings,
    SettingsError,
    create_profile,
    default_home,
    list_profiles,
    open_profile,
    read_settings,
)
from steam_manager.steam.community import INDIVIDUAL_BASE
from tests.steam_manager._locks import write_locked
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping

STEAMID: Final = INDIVIDUAL_BASE + 1234
"""An individual's SteamID64."""


def test_countries_are_normalized() -> None:
    """Countries are upper-cased and stripped; fallbacks drop the home country and repeats."""
    settings = Settings(
        steamid=STEAMID, home_country=" br ", fallback_countries=("us", "BR", "US")
    )

    assert settings.home_country == "BR"
    assert settings.fallback_countries == ("US",)
    assert settings.countries == ("BR", "US")


@pytest.mark.parametrize("country", ["BRA", "B1", "", "ÉU"])
def test_a_country_must_be_two_letters(country: str) -> None:
    """A country that isn't two ASCII letters is refused, at home or as a fallback."""
    with pytest.raises(ValidationError):
        Settings(steamid=STEAMID, home_country=country)
    with pytest.raises(ValidationError):
        Settings(steamid=STEAMID, home_country="BR", fallback_countries=(country,))


def test_a_home_in_the_us_has_no_fallback_by_default() -> None:
    """The default fallback, the US, is dropped when it is the home country."""
    assert Settings(steamid=STEAMID, home_country="US").countries == ("US",)


def test_an_unknown_language_is_refused() -> None:
    """A language must be one of Steam's API codes: a typo would silently give English."""
    with pytest.raises(ValidationError):
        Settings(steamid=STEAMID, home_country="BR", language="pt-BR")

    settings = Settings(steamid=STEAMID, home_country="BR", language="brazilian")

    assert settings.language == "brazilian"


def test_augmented_steam_is_off_by_default() -> None:
    """No profile tells Augmented Steam its apps until it says so; the answers age two weeks."""
    settings = Settings(steamid=STEAMID, home_country="BR")

    assert settings.augmented_steam is False
    assert settings.max_age(Kind.AUGMENTED_APP) == timedelta(days=14)


def test_augmented_steam_round_trips(tmp_path: Path) -> None:
    """A profile that opts in keeps its choice in its settings file."""
    settings = Settings(steamid=STEAMID, home_country="BR", augmented_steam=True)

    folder = create_profile(tmp_path, settings)

    assert read_settings(folder).augmented_steam is True


def test_max_ages_default_and_override() -> None:
    """A kind takes the default age unless overridden, and only overrides are written."""
    default = Settings(steamid=STEAMID, home_country="BR")
    text = json.dumps(
        {"steamid": STEAMID, "home_country": "BR", "max_ages": {"wishlist": "PT10M"}}
    )
    custom = Settings.model_validate_json(text)

    assert default.max_age(Kind.LISTING) == timedelta(days=7)
    assert custom.max_age(Kind.WISHLIST) == timedelta(minutes=10)
    assert custom.max_age(Kind.LISTING) == timedelta(days=7)
    assert json.loads(custom.model_dump_json())["max_ages"] == {"wishlist": "PT10M"}


@pytest.mark.parametrize("ages", [{"store_item_light": "PT1H"}, {"wishlist": "-PT1H"}])
def test_a_max_age_must_be_known_and_not_negative(ages: dict[str, str]) -> None:
    """A kind without a default age, or a negative age, is refused."""
    text = json.dumps({"steamid": STEAMID, "home_country": "BR", "max_ages": ages})

    with pytest.raises(ValidationError):
        Settings.model_validate_json(text)


def test_settings_are_hashable_and_immutable() -> None:
    """Settings hash like any frozen value, and their maximum ages can't change in place."""
    settings = Settings(
        steamid=STEAMID,
        home_country="BR",
        max_ages=frozendict({Kind.WISHLIST: timedelta(minutes=10)}),
    )

    assert hash(settings) == hash(settings.model_copy())
    with pytest.raises(TypeError):
        cast("MutableMapping[Kind, timedelta]", settings.max_ages)[Kind.WISHLIST] = timedelta(0)


@pytest.mark.parametrize("steamid", [1, INDIVIDUAL_BASE, INDIVIDUAL_BASE + 2**32])
def test_a_steamid_must_be_an_individual_one(steamid: int) -> None:
    """A profile's SteamID64 is a person's: the base plus a 32-bit account id other than 0."""
    with pytest.raises(ValidationError):
        Settings(steamid=steamid, home_country="BR")


def test_windows_without_localappdata_uses_the_user_folder() -> None:
    """Without LOCALAPPDATA, as under some services, Windows' usual place is under the user."""
    expected = Path.home() / "AppData" / "Local" / "steam-manager"

    assert default_home({}, platform="win32") == expected


@pytest.mark.parametrize(
    ("platform", "environ", "expected"),
    [
        ("win32", {"LOCALAPPDATA": "C:/Local"}, Path("C:/Local/steam-manager")),
        ("darwin", {}, Path.home() / "Library" / "Application Support" / "steam-manager"),
        ("linux", {"XDG_DATA_HOME": "/data"}, Path("/data/steam-manager")),
        ("linux", {}, Path.home() / ".local" / "share" / "steam-manager"),
    ],
)
def test_default_home_per_platform(platform: str, environ: dict[str, str], expected: Path) -> None:
    """The data folder is the platform's own, unless STEAM_MANAGER_HOME names another."""
    elsewhere = environ | {"STEAM_MANAGER_HOME": "/elsewhere"}

    assert default_home(environ, platform=platform) == expected
    assert default_home(elsewhere, platform=platform) == Path("/elsewhere")


def test_a_profile_round_trips(tmp_path: Path) -> None:
    """A profile's settings read back equal, profiles list by SteamID, and none is overwritten."""
    home = tmp_path / "home"
    first = Settings(
        steamid=STEAMID,
        home_country="BR",
        max_ages=frozendict({Kind.WISHLIST: timedelta(minutes=10)}),
    )
    second = Settings(steamid=STEAMID - 1, home_country="JP", language="japanese")

    folder = create_profile(home, first)
    create_profile(home, second)

    assert folder == home / str(STEAMID)
    assert read_settings(folder) == first
    assert list_profiles(home) == ([second, first], [])
    with pytest.raises(FileExistsError):
        create_profile(home, first)


def test_list_profiles_of_a_missing_home_is_empty(tmp_path: Path) -> None:
    """A data folder that doesn't exist yet holds no profile."""
    assert list_profiles(tmp_path / "missing") == ([], [])


def test_list_profiles_reports_a_broken_one_beside_the_others(tmp_path: Path) -> None:
    """A settings file broken by hand is reported, and the other profiles are still listed."""
    good = Settings(steamid=STEAMID, home_country="BR")
    create_profile(tmp_path, good)
    broken = create_profile(tmp_path, Settings(steamid=STEAMID + 1, home_country="BR"))
    (broken / SETTINGS_FILE).write_text("{}", encoding="utf-8")

    found, errors = list_profiles(tmp_path)

    assert found == [good]
    assert [str(broken) in str(error) for error in errors] == [True]


def test_opening_loads_what_was_archived(tmp_path: Path) -> None:
    """Answers archived by a sync that stopped before its load are loaded on the next open."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    with open_profile(folder) as profile, profile.engine.connect() as connection:
        names = connection.scalars(select(App.name).where(App.appid == 620)).all()

    assert names == ["Portal 2"]
    assert profile.report.loaded["app"] >= 1
    assert profile.settings.home_country == "BR"


def test_opening_to_rebuild_skips_the_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rebuild loads the archive once, and runs when the load it replaces would fail."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    monkeypatch.setattr("steam_manager.profiles.load", lambda *_, **__: pytest.fail("loaded"))

    with open_profile(folder, rebuild_all=True) as profile, profile.engine.connect() as connection:
        names = connection.scalars(select(App.name).where(App.appid == 620)).all()

    assert names == ["Portal 2"]
    assert profile.report.loaded["app"] >= 1


def test_unreadable_settings_name_their_file(tmp_path: Path) -> None:
    """A settings file that isn't valid says which file, and what is wrong in it."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    (folder / SETTINGS_FILE).write_text('{"steamid": 1}', encoding="utf-8")

    with pytest.raises(SettingsError, match=r"settings\.json: steamid: .*; home_country: "):
        read_settings(folder)


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        (lambda path: path.write_bytes(b"\xff\xfe{\x00}\x00"), "isn't UTF-8 text"),
        (lambda path: (path.unlink(), path.mkdir()), "can't be read: "),
    ],
    ids=["utf-16", "folder"],
)
def test_settings_that_cant_be_read_name_their_file(
    tmp_path: Path, damage: Callable[[Path], object], reason: str
) -> None:
    """A settings file in another encoding, or one that is a folder, names the file too."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    damage(folder / SETTINGS_FILE)

    with pytest.raises(SettingsError, match=rf"settings\.json: {reason}"):
        read_settings(folder)


def test_settings_an_error_without_strerror_name_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error that carries no system message, only its text, still says why."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))

    def held(_path: Path, *_args: object, **_kwargs: object) -> str:
        message = "held by another program"
        raise OSError(message)

    monkeypatch.setattr(Path, "read_text", held)

    with pytest.raises(SettingsError, match=r"settings\.json: can't be read: held by another"):
        read_settings(folder)


def test_a_current_profile_opens_while_a_sync_writes(tmp_path: Path) -> None:
    """Nothing in opening a profile with nothing to load waits for a write lock."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with open_profile(folder):
        pass

    with (
        write_locked(folder / ARCHIVE_FILE),
        write_locked(folder / DATABASE_FILE),
        open_profile(folder) as profile,
        profile.engine.connect() as connection,
    ):
        names = connection.scalars(select(App.name).where(App.appid == 620)).all()

    assert names == ["Portal 2"]


def test_opening_creates_the_views(tmp_path: Path) -> None:
    """The reports are in the database as views once a profile is open."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))

    with open_profile(folder) as profile, profile.engine.connect() as connection:
        rows = connection.exec_driver_sql("SELECT * FROM v_games").all()

    assert rows == []


def test_opening_closes_both_files(tmp_path: Path) -> None:
    """Leaving the block closes the database and the archive: Windows won't move an open file."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))

    with open_profile(folder):
        pass
    folder.rename(tmp_path / "moved")

    assert (tmp_path / "moved" / ARCHIVE_FILE).exists()
