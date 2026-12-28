"""Tests for profiles: their settings, their folders, and where those folders live."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final, NoReturn, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import insert, select

from steam_manager import profiles
from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.cloud.model import CloudCopy, Platform
from steam_manager.db.engine import open_database
from steam_manager.db.schema.apps import App
from steam_manager.db.steam_schema import ensure_steam_schema
from steam_manager.db.user_tables import CustomList, CustomListApp, TrackedApp, TrackingStatus
from steam_manager.loader import LoadReport, load
from steam_manager.presets import ChartPreset, GridPreset, Ranking
from steam_manager.profiles import (
    ARCHIVE_FILE,
    DATABASE_FILE,
    SETTINGS_FILE,
    Settings,
    SettingsError,
    create_profile,
    default_home,
    keep_copy,
    list_profiles,
    open_profile,
    read_settings,
    save_settings,
)
from steam_manager.steam.community import INDIVIDUAL_BASE
from tests.steam_manager._locks import write_locked
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, MutableMapping, Sequence

    from sqlalchemy import Engine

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
    assert settings.max_age(Kind.APPLIED_TAGS) == timedelta(days=7)


def test_itad_is_off_by_default() -> None:
    """No profile asks IsThereAnyDeal until it says so, even with a key kept."""
    assert Settings(steamid=STEAMID, home_country="BR").itad is False


def test_igdb_answers_age_30_days() -> None:
    """IGDB's answers cover the whole catalog and move slowly, so they are asked monthly."""
    settings = Settings(steamid=STEAMID, home_country="BR")

    assert settings.max_age(Kind.IGDB_APP) == timedelta(days=30)


def test_itad_answers_age_one_day() -> None:
    """IsThereAnyDeal's prices change with each sale, so they are asked daily."""
    settings = Settings(steamid=STEAMID, home_country="BR")

    assert settings.max_age(Kind.ITAD_APP) == timedelta(days=1)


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


@pytest.mark.parametrize(
    "ages",
    [{"store_item_light": "PT1H"}, {"library_collections": "PT1H"}, {"wishlist": "-PT1H"}],
)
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


def test_settings_keep_columns(tmp_path: Path) -> None:
    """A grid's chosen columns round-trip through the settings file; none chosen writes none."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    chosen = Settings(
        steamid=STEAMID, home_country="BR", columns=frozendict({"v_games": ("name", "appid")})
    )

    assert "columns" not in json.loads((folder / SETTINGS_FILE).read_bytes())
    save_settings(folder, chosen)
    assert read_settings(folder) == chosen
    assert json.loads((folder / SETTINGS_FILE).read_bytes())["columns"] == {
        "v_games": ["name", "appid"]
    }


def test_settings_keep_the_ranking(tmp_path: Path) -> None:
    """The ranking round-trips through the settings file, and without one nothing is written."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    assert "ranking" not in json.loads((folder / SETTINGS_FILE).read_bytes())
    chosen = Settings(
        steamid=STEAMID, home_country="BR", ranking=Ranking(by="wilson_score DESC", keep="1-20")
    )

    save_settings(folder, chosen)

    assert read_settings(folder) == chosen
    assert json.loads((folder / SETTINGS_FILE).read_bytes())["ranking"] == {
        "by": "wilson_score DESC",
        "keep": "1-20",
    }


def test_settings_without_presets_are_written_as_before(tmp_path: Path) -> None:
    """A profile without presets writes the very file it wrote before presets existed."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))

    assert (folder / SETTINGS_FILE).read_text(encoding="utf-8") == (
        f'{{\n  "steamid": {STEAMID},\n  "home_country": "BR",\n  "fallback_countries": [\n'
        '    "US"\n  ],\n  "language": "english",\n  "max_ages": {},\n'
        '  "augmented_steam": false,\n  "itad": false\n}'
    )


def test_settings_keep_presets(tmp_path: Path) -> None:
    """Each kind of preset round-trips through the settings file, by report, then by name."""
    short = GridPreset(where="hltb_story_minutes < 300", order="name", columns=("appid", "name"))
    chosen = Settings(
        steamid=STEAMID,
        home_country="BR",
        grid_presets=frozendict({"v_games": frozendict({"Short": short})}),
        chart_presets=frozendict(
            {"v_games": frozendict({"Years": ChartPreset(kind="line", x="steam_release_date")})}
        ),
        ranking_presets=frozendict(
            {"v_wishlist": frozendict({"Best": Ranking(by="wilson_score DESC", keep="1-20")})}
        ),
    )

    folder = create_profile(tmp_path, chosen)

    assert read_settings(folder) == chosen
    assert json.loads((folder / SETTINGS_FILE).read_bytes())["grid_presets"] == {
        "v_games": {
            "Short": {
                "where": "hltb_story_minutes < 300",
                "order": "name",
                "columns": ["appid", "name"],
            }
        }
    }


def hand_written(tmp_path: Path, **fields: object) -> Path:
    r"""
    Make a profile folder whose settings file was written by hand.

    :param tmp_path: Where the folder goes.
    :param \*\*fields: The settings beside the SteamID and the home country.
    :return: The folder.
    """
    folder = tmp_path / str(STEAMID)
    folder.mkdir()
    settings = {"steamid": STEAMID, "home_country": "BR", **fields}
    (folder / SETTINGS_FILE).write_bytes(json.dumps(settings).encode())
    return folder


@pytest.mark.parametrize(
    ("field", "preset"),
    [
        ("grid_presets", {"where": "owned"}),
        ("chart_presets", {"kind": "bar", "x": "name"}),
        ("ranking_presets", {"by": "name"}),
    ],
)
def test_settings_refuse_preset_names_apart_only_in_case(
    tmp_path: Path, field: str, preset: dict[str, str]
) -> None:
    """Two presets of one grid whose names differ only in case or spacing are refused, by name."""
    folder = hand_written(tmp_path, **{field: {"v_wishlist": {"Short": preset, " short": preset}}})

    with pytest.raises(SettingsError) as caught:
        read_settings(folder)

    assert str(caught.value) == (
        f"{folder / SETTINGS_FILE}: {field}: Value error, "
        "v_wishlist: 'Short' and ' short' differ only in case or spacing"
    )


def test_settings_refuse_a_users_preset_named_as_a_built_in(tmp_path: Path) -> None:
    """A grid preset of the user's can't take the name of one steam-manager brings, in any case."""
    folder = hand_written(tmp_path, grid_presets={"v_games": {"owned": {"where": "owned"}}})

    with pytest.raises(SettingsError) as caught:
        read_settings(folder)

    assert str(caught.value) == (
        f"{folder / SETTINGS_FILE}: grid_presets: Value error, "
        "v_games: 'owned' takes the name of 'Owned', a preset steam-manager brings"
    )


def test_settings_take_one_preset_name_under_two_grids(tmp_path: Path) -> None:
    """The same name, or one in another case, can name a preset of each grid."""
    presets = {"v_games": {"Short": {"where": "owned"}}, "v_wishlist": {"short": {"where": "1"}}}
    folder = hand_written(
        tmp_path, grid_presets=presets, chart_presets={"v_wishlist": {"Owned": {}}}
    )

    settings = read_settings(folder)

    assert set(settings.grid_presets) == {"v_games", "v_wishlist"}
    assert set(settings.chart_presets["v_wishlist"]) == {"Owned"}


TRACKED: Final = CloudCopy(platform=Platform.NOTION, target="0f" * 16, preset="Tracked")
"""A cloud copy not exported yet."""


def test_keep_copy_adds_replaces_and_removes(tmp_path: Path) -> None:
    """A copy is kept beside what the settings hold by then, and the last one leaves nothing."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    before = (folder / SETTINGS_FILE).read_text(encoding="utf-8")
    made = TRACKED.model_copy(update={"table": "1e" * 16, "columns": ("name", "appid")})

    keep_copy(folder, "Games", TRACKED)
    keep_copy(folder, "Other", TRACKED)
    keep_copy(folder, "Games", made)

    assert read_settings(folder).cloud_copies == {"Games": made, "Other": TRACKED}
    assert json.loads((folder / SETTINGS_FILE).read_bytes())["cloud_copies"]["Games"] == {
        "platform": "notion",
        "target": "0f" * 16,
        "preset": "Tracked",
        "table": "1e" * 16,
        "columns": ["name", "appid"],
    }

    keep_copy(folder, "Games", None)
    keep_copy(folder, "Other", None)

    assert (folder / SETTINGS_FILE).read_text(encoding="utf-8") == before


def test_settings_refuse_copy_names_apart_only_in_case(tmp_path: Path) -> None:
    """Two cloud copies whose names differ only in case or spacing are refused, by name."""
    copy = TRACKED.model_dump()
    folder = hand_written(tmp_path, cloud_copies={"Games": copy, "games ": copy})

    with pytest.raises(SettingsError) as caught:
        read_settings(folder)

    assert str(caught.value) == (
        f"{folder / SETTINGS_FILE}: cloud_copies: Value error, "
        "'Games' and 'games ' differ only in case or spacing"
    )


def test_save_settings_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A save that fails leaves the old settings whole, and no other file behind."""
    settings = Settings(steamid=STEAMID, home_country="BR")
    folder = create_profile(tmp_path, settings)

    def refuse(_path: Path, _target: Path) -> NoReturn:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(SettingsError) as caught:
        save_settings(folder, Settings(steamid=STEAMID, home_country="JP"))

    assert str(caught.value) == f"can't save {folder / SETTINGS_FILE}: No space left on device"
    assert read_settings(folder) == settings
    assert [path.name for path in folder.iterdir()] == [SETTINGS_FILE]


def test_save_settings_waits_out_a_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows, a page reading the file refuses its replace; the save tries again, and saves."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    real = Path.replace
    tries: list[str] = []

    def busy(path: Path, target: Path) -> Path:
        tries.append(target.name)
        if len(tries) < 3:
            raise PermissionError(13, "Access is denied")
        return real(path, target)

    monkeypatch.setattr(Path, "replace", busy)
    monkeypatch.setattr("steam_manager.profiles.REFUSES_REPLACING_READ_FILES", True)
    save_settings(folder, Settings(steamid=STEAMID, home_country="JP"))

    assert tries == [SETTINGS_FILE] * 3
    assert read_settings(folder).home_country == "JP"
    assert [path.name for path in folder.iterdir()] == [SETTINGS_FILE]


def test_read_settings_waits_out_a_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows, a save replacing the file refuses a read; the read tries again, and reads."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    real = Path.read_text
    tries: list[str] = []

    def replacing(path: Path, encoding: str) -> str:
        tries.append(path.name)
        if len(tries) < 3:
            raise PermissionError(13, "Permission denied")
        return real(path, encoding=encoding)

    monkeypatch.setattr(Path, "read_text", replacing)
    monkeypatch.setattr("steam_manager.profiles.REFUSES_REPLACING_READ_FILES", True)

    assert read_settings(folder).home_country == "BR"
    assert tries == [SETTINGS_FILE] * 3


def test_save_settings_gives_up_on_a_file_held_too_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replace refused for longer than its wait fails the save, and the old file stays whole."""
    settings = Settings(steamid=STEAMID, home_country="BR")
    folder = create_profile(tmp_path, settings)

    def held(_path: Path, _target: Path) -> NoReturn:
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(Path, "replace", held)
    monkeypatch.setattr("steam_manager.profiles.REFUSES_REPLACING_READ_FILES", True)
    monkeypatch.setattr("steam_manager.profiles.REPLACE_SECONDS", 0.05)
    with pytest.raises(SettingsError, match="can't save"):
        save_settings(folder, Settings(steamid=STEAMID, home_country="JP"))

    assert read_settings(folder) == settings
    assert [path.name for path in folder.iterdir()] == [SETTINGS_FILE]


def test_a_refused_save_fails_at_once_off_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only Windows refuses to replace a file being read: elsewhere a refusal is final at once."""
    settings = Settings(steamid=STEAMID, home_country="BR")
    folder = create_profile(tmp_path, settings)
    tries: list[str] = []

    def refused(_path: Path, target: Path) -> NoReturn:
        tries.append(target.name)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "replace", refused)
    monkeypatch.setattr("steam_manager.profiles.REFUSES_REPLACING_READ_FILES", False)
    with pytest.raises(SettingsError, match="can't save"):
        save_settings(folder, Settings(steamid=STEAMID, home_country="JP"))

    assert tries == [SETTINGS_FILE]
    assert read_settings(folder) == settings


def test_save_settings_syncs_the_file_before_it_replaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new file reaches the disk before it takes the old one's place."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    events: list[str] = []
    real_sync, real_replace = os.fsync, Path.replace

    def synced(descriptor: int) -> None:
        events.append("fsync")
        real_sync(descriptor)

    def replaced(path: Path, target: Path) -> Path:
        events.append("replace")
        return real_replace(path, target)

    monkeypatch.setattr(os, "fsync", synced)
    monkeypatch.setattr(Path, "replace", replaced)
    save_settings(folder, Settings(steamid=STEAMID, home_country="JP"))

    assert events == ["fsync", "replace"]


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


def test_opening_shows_as_a_block_around_the_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The load runs in the opening block, after the upgrade and before the views and the body."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    events: list[str] = []

    def loading(archive: Archive, engine: Engine, *, countries: Sequence[str]) -> LoadReport:
        events.append("load")
        return load(archive, engine, countries=countries)

    def noting(name: str) -> Callable[..., None]:
        real = getattr(profiles, name)

        def noted(*args: object, **kwargs: object) -> None:
            events.append(name)
            real(*args, **kwargs)

        return noted

    for name in ("upgrade_user_tables", "ensure_steam_schema", "create_views"):
        monkeypatch.setattr(f"steam_manager.profiles.{name}", noting(name))

    @contextmanager
    def opening() -> Generator[None]:
        events.append("began")
        yield
        events.append("ended")

    monkeypatch.setattr("steam_manager.profiles.load", loading)

    with open_profile(folder, opening=opening):
        events.append("body")

    assert events == [
        "upgrade_user_tables",
        "ensure_steam_schema",
        "began",
        "load",
        "ended",
        "create_views",
        "body",
    ]


def test_opening_without_a_load_shows_no_block(tmp_path: Path) -> None:
    """An open that skips the load, as a command on the user's own data does, shows nothing."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with open_profile(folder):
        pass
    began: list[str] = []

    @contextmanager
    def opening() -> Generator[None]:
        began.append("began")
        yield

    with open_profile(folder, skip_load=True, opening=opening):
        pass

    assert not began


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


def test_settings_naming_another_steamid_than_their_folder_are_refused(tmp_path: Path) -> None:
    """A SteamID that isn't its folder's name, as a tool that rounds it writes, is refused."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    path = folder / SETTINGS_FILE
    rounded = int(float(STEAMID))
    path.write_text(
        json.dumps(json.loads(path.read_text(encoding="utf-8")) | {"steamid": rounded}),
        encoding="utf-8",
    )

    with pytest.raises(
        SettingsError, match=rf"settings\.json: steamid: {rounded} isn't {STEAMID}, "
    ):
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


def _age_steam_tables(folder: Path) -> None:
    """
    Make a profile's Steam tables look built by an older release, whose schema was different.

    :param folder: The profile's folder.
    """
    with closing(sqlite3.connect(folder / DATABASE_FILE)) as connection:
        connection.execute("UPDATE steam_schema SET fingerprint = 'older'")
        connection.commit()


def _organize(engine: Engine) -> None:
    """
    Give app 620 a tracking status and put it in a custom list, as the user would.

    :param engine: The profile database.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(TrackedApp),
            [
                {
                    "appid": 620,
                    "tracking_status": "playing",
                    "tracking_status_changed": "2026-12-08",
                }
            ],
        )
        connection.execute(insert(CustomList), [{"name": "Co-op"}])
        connection.execute(insert(CustomListApp), [{"custom_list": "Co-op", "appid": 620}])


def _organized(engine: Engine) -> tuple[list[tuple[int, str, str]], list[tuple[str, int]]]:
    """
    Read what the user organized.

    :param engine: The profile database.
    :return: The tracked apps, and the lists' apps.
    """
    tracked = select(
        TrackedApp.appid, TrackedApp.tracking_status, TrackedApp.tracking_status_changed
    )
    listed = select(CustomListApp.custom_list, CustomListApp.appid)
    with engine.connect() as connection:
        return (
            [(row[0], row[1], row[2]) for row in connection.execute(tracked)],
            [(row[0], row[1]) for row in connection.execute(listed)],
        )


def test_opening_a_profile_from_before_the_user_tables_adds_them(tmp_path: Path) -> None:
    """A profile the last release built gains the user's tables, and keeps its Steam tables."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    engine = open_database(folder / DATABASE_FILE)
    ensure_steam_schema(engine)
    with engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])
    engine.dispose()

    with open_profile(folder) as profile, profile.engine.connect() as connection:
        statuses = connection.scalars(select(TrackingStatus.name)).all()
        names = connection.scalars(select(App.name)).all()

    assert len(statuses) == 5
    assert names == ["Portal 2"]


def test_a_steam_schema_change_keeps_the_users_own_data(tmp_path: Path) -> None:
    """Recreating the Steam tables for a new release leaves every status and list as it was."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with open_profile(folder) as profile:
        _organize(profile.engine)
        with profile.engine.begin() as connection:
            connection.execute(insert(App), [{"appid": 440}])
    _age_steam_tables(folder)

    with open_profile(folder) as profile:
        with profile.engine.connect() as connection:
            apps = connection.scalars(select(App.appid)).all()
        organized = _organized(profile.engine)

    assert apps == []
    assert organized == ([(620, "playing", "2026-12-08")], [("Co-op", 620)])


def test_a_rebuild_keeps_the_users_own_data(tmp_path: Path) -> None:
    """A rebuild empties and refills the Steam tables, never the user's."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with open_profile(folder) as profile:
        _organize(profile.engine)

    with open_profile(folder, rebuild_all=True) as profile:
        organized = _organized(profile.engine)

    assert organized == ([(620, "playing", "2026-12-08")], [("Co-op", 620)])


def test_opening_without_loading_leaves_the_archive_for_later(tmp_path: Path) -> None:
    """A command on the user's own data doesn't load what a sync archived; the next open does."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with open_profile(folder):
        pass
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    with open_profile(folder, skip_load=True) as profile, profile.engine.connect() as connection:
        skipped = connection.scalars(select(App.name)).all()
    with open_profile(folder) as later, later.engine.connect() as connection:
        loaded = connection.scalars(select(App.name).where(App.appid == 620)).all()

    assert profile.report == LoadReport()
    assert skipped == []
    assert loaded == ["Portal 2"]


def test_opening_without_loading_still_loads_recreated_tables(tmp_path: Path) -> None:
    """Steam tables a new release recreated empty are loaded even when the load was skipped."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with open_profile(folder):
        pass
    _age_steam_tables(folder)

    with open_profile(folder, skip_load=True) as profile, profile.engine.connect() as connection:
        names = connection.scalars(select(App.name).where(App.appid == 620)).all()

    assert names == ["Portal 2"]


def test_opening_without_loading_loads_what_an_interrupted_rebuild_left_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steam tables a new release recreated but whose load stopped are loaded, even skipping it."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with open_profile(folder):
        pass
    _age_steam_tables(folder)

    def stopped(*_args: object, **_kwargs: object) -> NoReturn:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr("steam_manager.profiles.load", stopped)
        with pytest.raises(KeyboardInterrupt), open_profile(folder):
            pass

    with open_profile(folder, skip_load=True) as profile, profile.engine.connect() as connection:
        names = connection.scalars(select(App.name).where(App.appid == 620)).all()

    assert names == ["Portal 2"]


def test_a_rebuild_asked_for_is_never_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked both to rebuild and to skip the load, opening rebuilds: the rebuild was asked for."""
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with open_profile(folder):
        pass
    rebuilt: list[bool] = []
    monkeypatch.setattr(
        "steam_manager.profiles.rebuild", lambda *_args, **_kwargs: rebuilt.append(True)
    )

    with open_profile(folder, rebuild_all=True, skip_load=True):
        pass

    assert rebuilt == [True]
