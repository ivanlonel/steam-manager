"""Profiles: one folder per Steam account, holding its settings, database and raw archive."""

import os
import sys
import tempfile
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from operator import attrgetter
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Final, Protocol

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.browse.grid import BUILT_IN
from steam_manager.cloud.model import CloudCopy
from steam_manager.db.engine import open_database
from steam_manager.db.reports import create_views
from steam_manager.db.schema.progress import LoadedArchive
from steam_manager.db.steam_schema import ensure_steam_schema
from steam_manager.db.user_schema import upgrade_user_tables
from steam_manager.loader import LoadReport, load, rebuild
from steam_manager.organize.common import seen_name
from steam_manager.presets import ChartPreset, GridPreset, Ranking
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.store import API_LANGUAGES

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping
    from contextlib import AbstractContextManager

    from sqlalchemy import Engine

# The docs list only these; the names imported from Pydantic and the standard library stay out.
__all__ = [
    "ARCHIVE_FILE",
    "DATABASE_FILE",
    "MAX_AGES",
    "REFUSES_REPLACING_READ_FILES",
    "REPLACE_SECONDS",
    "SETTINGS_FILE",
    "OpenProfile",
    "ProfileFiles",
    "Settings",
    "SettingsError",
    "create_profile",
    "default_home",
    "keep_copy",
    "list_profiles",
    "open_profile",
    "read_settings",
    "save_settings",
]

MAX_AGES: Final[Mapping[Kind, timedelta]] = MappingProxyType(
    {
        Kind.STORE_CATEGORIES: timedelta(days=7),
        Kind.TAGS: timedelta(days=7),
        # One request each: a sync run again within the hour, after an interruption, skips them.
        Kind.WISHLIST: timedelta(hours=1),
        Kind.FOLLOWED_APPS: timedelta(hours=1),
        Kind.OWNED_GAMES: timedelta(hours=1),
        Kind.LAST_PLAYED_TIMES: timedelta(hours=1),
        Kind.PRIVATE_APPS: timedelta(hours=1),
        Kind.STORE_USERDATA: timedelta(hours=1),
        Kind.WISHLIST_CATEGORIES: timedelta(hours=1),
        Kind.WISHLIST_ITEM_CATEGORIES: timedelta(hours=1),
        Kind.GAMES_WITH_NOTES: timedelta(hours=1),
        Kind.ACHIEVEMENT_PROGRESS: timedelta(days=1),
        Kind.GAME_NOTES: timedelta(days=1),
        # A page per app, whose tags change only as the user votes.
        Kind.APPLIED_TAGS: timedelta(days=7),
        # What a package holds rarely changes, and a new license's is asked at once.
        Kind.PACKAGE_INFO: timedelta(days=7),
        Kind.APP_INFO: timedelta(days=7),
        Kind.LISTING: timedelta(days=7),
        Kind.STORE_ITEM: timedelta(days=1),
        Kind.CURRENT_PLAYERS: timedelta(days=1),
        Kind.APP_REVIEWS: timedelta(days=7),
        Kind.REVIEW_HISTOGRAM: timedelta(days=7),
        Kind.AUGMENTED_APP: timedelta(days=14),
        # The whole catalog is asked at once, and averages over many players move slowly.
        Kind.IGDB_APP: timedelta(days=30),
        # Prices change with each sale.
        Kind.ITAD_APP: timedelta(days=1),
        # An app's answer covers the genres it left unnamed for a month: it may gain one since.
        Kind.APP_GENRES: timedelta(days=30),
    }
)
"""
How old each kind of answer may grow before a sync fetches it again, unless a profile says.

Light entries go stale with their listing, so they have no age of their own. Nor have the licenses,
which come whenever the sign-in is renewed, or the library collections, which every sync reads
again from the Steam client's file. Genre names are asked only for a genre that has no name; an
app's answer covers the genres it holds while it is fresh.
"""
SETTINGS_FILE: Final = "settings.json"
"""A profile's settings, inside its folder."""
DATABASE_FILE: Final = "steam.sqlite"
"""A profile's database, inside its folder."""
ARCHIVE_FILE: Final = "archive.sqlite"
"""A profile's raw archive, inside its folder."""
REPLACE_SECONDS: Final = 1.0
"""
How long a settings read or save tries again while Windows refuses it: a file being read can't be
replaced, and one being replaced can't be read.
"""
REFUSES_REPLACING_READ_FILES: Final = sys.platform == "win32"
"""
Whether this system refuses to replace a file being read, as Windows does: elsewhere a refused read
or save is final at once, as a read-only file's is.
"""

_APP: Final = "steam-manager"
_COUNTRY_LENGTH: Final = 2


def _country(code: str) -> str:
    """
    Read a country code typed loosely, such as ``br`` with a space around it.

    :param code: The code.
    :return: It stripped and upper-cased, such as ``BR``.
    :raise ValueError: When it isn't two ASCII letters.
    """
    found = code.strip().upper()
    if not (len(found) == _COUNTRY_LENGTH and found.isascii() and found.isalpha()):
        message = f"a country is two letters, such as BR, not {code!r}"
        raise ValueError(message)
    return found


def _language(code: str) -> str:
    """
    Accept one of Steam's API language codes only: a typo would silently give English.

    :param code: The code, such as ``brazilian``.
    :return: The code.
    :raise ValueError: When Steam has no such code.
    """
    if code not in API_LANGUAGES:
        message = f"{code!r} isn't a Steam language code, such as english or brazilian"
        raise ValueError(message)
    return code


def _aged(kind: Kind) -> Kind:
    """
    Accept a kind of answer only when it has a maximum age.

    :param kind: The kind.
    :return: The kind.
    :raise ValueError: When it has none.
    """
    if kind not in MAX_AGES:
        message = f"{kind} has no maximum age"
        raise ValueError(message)
    return kind


class Settings(BaseModel):
    """What a profile is about, and how its sync behaves."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    steamid: Annotated[int, Field(gt=INDIVIDUAL_BASE, lt=INDIVIDUAL_BASE + 2**32)]
    """The account's SteamID64."""
    home_country: str
    """The store country whose prices the reports show."""
    # Validated by default too, so that a home in the US drops the default fallback.
    fallback_countries: tuple[str, ...] = Field(default=("US",), validate_default=True)
    """Countries asked, in order, for the apps the earlier ones don't sell."""
    language: Annotated[str, AfterValidator(_language)] = "english"
    """Steam's API code for the language of the answers, such as ``english``."""
    max_ages: frozendict[
        Annotated[Kind, AfterValidator(_aged)], Annotated[timedelta, Field(ge=0)]
    ] = Field(default_factory=frozendict)
    """The user's own maximum ages; every other kind takes :data:`MAX_AGES`'."""
    augmented_steam: bool = False
    """Whether a sync asks Augmented Steam's server about the account apps, telling it the ids."""
    itad: bool = False
    """Whether a sync asks IsThereAnyDeal for the account apps' prices, with the key kept."""
    columns: frozendict[str, tuple[str, ...]] = Field(
        default_factory=frozendict, exclude_if=lambda columns: not columns
    )
    """The columns the user chose to show in each grid, in order; others show their defaults."""
    ranking: Ranking | None = Field(default=None, exclude_if=lambda ranking: ranking is None)
    """The ranking last sent to Steam, which the next one starts from."""
    grid_presets: frozendict[str, frozendict[str, GridPreset]] = Field(
        default_factory=frozendict, exclude_if=lambda presets: not presets
    )
    """The user's presets of each grid, by its name, then by theirs."""
    chart_presets: frozendict[str, frozendict[str, ChartPreset]] = Field(
        default_factory=frozendict, exclude_if=lambda presets: not presets
    )
    """The user's presets of each grid's chart, by the grid's name, then by theirs."""
    ranking_presets: frozendict[str, frozendict[str, Ranking]] = Field(
        default_factory=frozendict, exclude_if=lambda presets: not presets
    )
    """The user's rankings, under ``v_wishlist``, by their name."""
    cloud_copies: frozendict[str, CloudCopy] = Field(
        default_factory=frozendict, exclude_if=lambda copies: not copies
    )
    """The cloud copies the user exports to and imports from, by the name they gave each."""

    @field_validator("home_country")
    @classmethod
    def _home(cls, code: str) -> str:
        """
        Normalize the home country.

        :param code: The country, as typed.
        :return: It stripped and upper-cased.
        """
        return _country(code)

    @field_validator("fallback_countries")
    @classmethod
    def _fallbacks(cls, codes: tuple[str, ...], info: ValidationInfo) -> tuple[str, ...]:
        """
        Normalize the fallbacks, dropping the home country and repeats, keeping the first of each.

        :param codes: The fallbacks, as typed.
        :param info: The fields validated before, the home country among them.
        :return: What remains, in order.
        """
        home = info.data.get("home_country")
        found = dict.fromkeys(_country(code) for code in codes)
        return tuple(country for country in found if country != home)

    @field_validator("grid_presets", "chart_presets", "ranking_presets")
    @classmethod
    def _names_apart[P](
        cls, presets: frozendict[str, frozendict[str, P]], info: ValidationInfo
    ) -> frozendict[str, frozendict[str, P]]:
        """
        Refuse two presets of a grid that one name finds, as the commands and the pages find one.

        :param presets: The presets, by grid, then by name.
        :param info: Which setting holds them.
        :return: Them, as they are.
        :raise ValueError: When two of a grid's names differ only in case or spacing, or a grid
            preset takes the name of one steam-manager brings.
        """
        for grid, named in presets.items():
            built = BUILT_IN.get(grid, {}) if info.field_name == "grid_presets" else {}
            seen = {seen_name(name): name for name in built}
            for name in named:
                if (other := seen.setdefault(seen_name(name), name)) in built:
                    message = (
                        f"{grid}: {name!r} takes the name of {other!r}, a preset steam-manager "
                        "brings"
                    )
                    raise ValueError(message)
                if other != name:
                    message = f"{grid}: {other!r} and {name!r} differ only in case or spacing"
                    raise ValueError(message)
        return presets

    @field_validator("cloud_copies")
    @classmethod
    def _copies_apart(cls, copies: frozendict[str, CloudCopy]) -> frozendict[str, CloudCopy]:
        """
        Refuse two cloud copies that one name finds.

        :param copies: The copies, by name.
        :return: Them, as they are.
        :raise ValueError: When two names differ only in case or spacing.
        """
        seen: dict[str, str] = {}
        for name in copies:
            if (other := seen.setdefault(seen_name(name), name)) != name:
                message = f"{other!r} and {name!r} differ only in case or spacing"
                raise ValueError(message)
        return copies

    @property
    def countries(self) -> tuple[str, ...]:
        """The home country, then the fallbacks in order."""
        return (self.home_country, *self.fallback_countries)

    def max_age(self, kind: Kind) -> timedelta:
        """
        Tell how old an answer of one kind may grow before a sync fetches it again.

        :param kind: A kind in :data:`MAX_AGES`.
        :return: The user's age for it, else the default.
        """
        return self.max_ages.get(kind, MAX_AGES[kind])


def default_home(environ: Mapping[str, str], *, platform: str = sys.platform) -> Path:
    """
    Find the data folder that holds every profile.

    :param environ: The environment, such as :data:`os.environ`.
    :param platform: The platform, as :data:`sys.platform` names it.
    :return: ``STEAM_MANAGER_HOME`` when set, else the platform's local user-data folder:
        local rather than roaming on Windows, since an archive reaches gigabytes. Without
        ``LOCALAPPDATA``, as under some services, Windows' usual place for it is used.
    """
    if home := environ.get("STEAM_MANAGER_HOME"):
        return Path(home)
    if platform == "win32":
        local = environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / _APP
    if platform == "darwin":
        return Path.home() / "Library" / "Application Support" / _APP
    data = environ.get("XDG_DATA_HOME")
    return (Path(data) if data else Path.home() / ".local" / "share") / _APP


def create_profile(home: Path, settings: Settings) -> Path:
    """
    Create a profile's folder, named by its SteamID, and write its settings there.

    :param home: The data folder, created when missing.
    :param settings: The profile's settings.
    :return: The profile's folder.
    :raise FileExistsError: When the account already has a profile.
    """
    folder = home / str(settings.steamid)
    folder.mkdir(parents=True)
    (folder / SETTINGS_FILE).write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    return folder


def _waiting[T](attempt: Callable[[], T]) -> T:
    """
    Try a read or a replace of the settings file again while Windows refuses it.

    On Windows, a file being read can't be replaced, and one being replaced can't be read.
    Elsewhere nothing refuses either for a moment, so a refusal is final at once.

    :param attempt: The read or the replace.
    :return: What it returns.
    :raise PermissionError: When it is refused: at once off Windows, and on Windows after
        :data:`REPLACE_SECONDS`.
    """
    deadline = time.monotonic() + REPLACE_SECONDS
    while True:
        try:
            return attempt()
        except PermissionError:
            if not REFUSES_REPLACING_READ_FILES or time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def save_settings(folder: Path, settings: Settings) -> None:
    """
    Replace a profile's settings all at once: a save that fails leaves the old file whole.

    The new file reaches the disk before it takes the old one's place, which a reader holding the
    old one can refuse for up to :data:`REPLACE_SECONDS`.

    :param folder: The profile's folder.
    :param settings: Its new settings.
    :raise SettingsError: When the new file can't be written or put in place; the old one stays.
    """
    path = folder / SETTINGS_FILE
    try:
        handle, name = tempfile.mkstemp(prefix=f".{SETTINGS_FILE}.", dir=folder)
        written = Path(name)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(settings.model_dump_json(indent=2).encode())
                stream.flush()
                os.fsync(stream.fileno())
            _waiting(partial(written.replace, path))
        except BaseException:
            written.unlink(missing_ok=True)
            raise
    except OSError as error:
        message = f"can't save {path}: {error.strerror or error}"
        raise SettingsError(message) from error


def keep_copy(folder: Path, name: str, copy: CloudCopy | None) -> None:
    """
    Keep a cloud copy in a profile's settings, or take it out.

    The settings are read again first: an export runs for minutes, while the user may change them.

    :param folder: The profile's folder.
    :param name: The copy's name, as the settings spell it.
    :param copy: The copy, replacing any of that name, or ``None`` to take it out.
    :raise SettingsError: When the settings can't be read or saved.
    """
    settings = read_settings(folder)
    copies = dict(settings.cloud_copies)
    if copy is None:
        copies.pop(name, None)
    else:
        copies[name] = copy
    save_settings(folder, settings.model_copy(update={"cloud_copies": frozendict(copies)}))


class SettingsError(ValueError):
    """A profile's settings file can't be read or saved, or isn't valid settings."""


def read_settings(folder: Path) -> Settings:
    """
    Read a profile's settings, waiting out a save that replaces them.

    :param folder: The profile's folder.
    :return: Its settings.
    :raise SettingsError: When the file can't be read, isn't valid or names another SteamID than
        the folder's; the message names it and each problem.
    """
    path = folder / SETTINGS_FILE
    try:
        settings = Settings.model_validate_json(
            _waiting(partial(path.read_text, encoding="utf-8"))
        )
    except UnicodeDecodeError:
        message = f"{path}: isn't UTF-8 text"
        raise SettingsError(message) from None
    except OSError as error:
        message = f"{path}: can't be read: {error.strerror or error}"
        raise SettingsError(message) from error
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, problem['loc'])) or 'file'}: {problem['msg']}"
            for problem in error.errors()
        )
        message = f"{path}: {problems}"
        raise SettingsError(message) from error
    # A tool that reads JSON numbers as doubles, such as JavaScript or jq 1.6, rounds a SteamID64:
    # the profile would then sync another account.
    if str(settings.steamid) != folder.name:
        message = f"{path}: steamid: {settings.steamid} isn't {folder.name}, the folder's name"
        raise SettingsError(message)
    return settings


def list_profiles(home: Path) -> tuple[list[Settings], list[SettingsError]]:
    """
    Read every profile's settings, so that one broken by hand hides none of the others.

    :param home: The data folder.
    :return: The readable settings, by SteamID, and each broken file's error; both empty when
        the folder doesn't exist yet.
    """
    found: list[Settings] = []
    errors: list[SettingsError] = []
    for path in sorted(home.glob(f"*/{SETTINGS_FILE}")):
        try:
            found.append(read_settings(path.parent))
        except SettingsError as error:
            errors.append(error)
    return sorted(found, key=attrgetter("steamid")), errors


class ProfileFiles(Protocol):
    """Where a profile is, for what works on one whether a command or the server opened it."""

    @property
    def folder(self) -> Path:
        """The profile's folder."""

    @property
    def engine(self) -> Engine:
        """Its database, to read and write."""


@dataclass(frozen=True, slots=True)
class OpenProfile:
    """A profile whose database reflects its archive, ready for a sync or a report."""

    folder: Path
    """The profile's folder."""
    settings: Settings
    """Its settings."""
    archive: Archive
    """Its raw archive."""
    engine: Engine
    """Its database."""
    report: LoadReport
    """What opening it loaded: answers a sync archived but didn't load, after an interruption."""


def _loaded_before(engine: Engine) -> bool:
    """
    Tell whether a load has filled the Steam tables, which a schema change or a stop can undo.

    :param engine: The profile database.
    :return: Whether they record the archive a load reflected.
    """
    with engine.connect() as connection:
        return connection.scalar(select(LoadedArchive.archive_id).limit(1)) is not None


@contextmanager
def open_profile(
    folder: Path,
    *,
    rebuild_all: bool = False,
    skip_load: bool = False,
    opening: Callable[[], AbstractContextManager[object]] = nullcontext,
) -> Generator[OpenProfile]:
    """
    Open a profile, bringing its database up to date with this release and its archive.

    The user's own tables are migrated first, so a database from a newer release is refused
    before anything changes. The Steam tables are recreated when this release's differ, the
    archive is loaded into them, and the reports are written as views. Both files are closed
    when the block ends.

    :param folder: The profile's folder.
    :param rebuild_all: Rebuild the Steam tables from the whole archive instead of loading what
        changed, so a rebuild loads once and runs when a load would fail.
    :param skip_load: Leave what the archive holds that's new for a later open, as a command
        on the user's own data does while a sync runs. Steam tables no load has filled yet, such
        as those a new release recreated, are loaded all the same, or the database would hold no
        app; and a rebuild asked for is never skipped.
    :param opening: Gives the block a load or rebuild runs in, as a progress shows it: after a
        release changes the Steam tables, the open loads the whole archive, which takes minutes.
        An open that skips the load enters no block, so a quick command shows no part.
    :yield: The open profile.
    """
    settings = read_settings(folder)
    with Archive(folder / ARCHIVE_FILE) as archive:
        engine = open_database(folder / DATABASE_FILE)
        try:
            upgrade_user_tables(engine)
            ensure_steam_schema(engine)
            if skip_load and not rebuild_all and _loaded_before(engine):
                report = LoadReport()
            else:
                with opening():
                    report = (rebuild if rebuild_all else load)(
                        archive, engine, countries=settings.countries
                    )
            create_views(engine, home_country=settings.home_country)
            yield OpenProfile(folder, settings, archive, engine, report)
        finally:
            engine.dispose()
