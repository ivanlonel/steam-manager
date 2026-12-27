"""
Payload models of app info: what Steam tells its own client about an app.

Steam sends it over its client protocol, as a message: the raw archive holds its JSON form, by the
fields' names, with the app's contents as the text they are.
"""

from pydantic import Base64Bytes, Field, field_validator

from steam_manager.steam.models.base import SteamModel

__all__ = [
    "AppCommon",
    "AppContents",
    "AppInfoAnswer",
    "Depot",
    "DepotConfig",
    "DepotManifest",
    "DepotManifests",
]


class AppInfoAnswer(SteamModel):
    """
    What Steam tells of an app (``CMsgClientPICSProductInfoResponse.AppInfo``).

    Only one that came with contents is archived.
    """

    appid: int = 0
    """The app."""
    change_number: int | None = None
    """The last change made to it."""
    missing_token: bool = False
    """Whether Steam held a part back."""
    sha: Base64Bytes | None = None
    """The SHA-1 of the contents as Steam sent them, without the zero byte that ends them."""
    buffer: str
    """The contents, in KeyValues text."""
    only_public: bool = False
    """Whether the contents are only what Steam tells anyone."""
    size: int | None = None
    """How many bytes the contents were, with that zero byte."""


class AppCommon(SteamModel):
    """What an app is."""

    name: str | None = None
    """Its name."""
    type: str | None = None
    """What it is, in a word, such as ``Game`` or ``game``."""
    oslist: str = ""
    """The systems it is for, with commas between them: ``windows,macos,linux``."""


class DepotConfig(SteamModel):
    """When Steam installs a depot. A condition that isn't there, or is blank, holds for all."""

    oslist: str = ""
    """The systems it is for, with commas between them."""
    osarch: str = ""
    """The width of the systems it is for: ``32`` or ``64``."""
    language: str = ""
    """The language it is for, such as ``english``."""
    lowviolence: str = ""
    """``1`` when it is for the low-violence version alone."""
    steamdeck: str = ""
    """``1`` when it is for the Steam Deck alone."""
    highqualityaudio: str = ""
    """``1`` when it is a soundtrack in high quality, which Steam installs only when told to."""
    realm: str = ""
    """The Steam it is for: ``steamglobal`` or ``steamchina``."""


class DepotManifest(SteamModel):
    """A version of a depot."""

    size: int
    """How many bytes it installs."""
    download: int
    """How many bytes it downloads."""


class DepotManifests(SteamModel):
    """The versions of a depot, by the branch that has them."""

    public: DepotManifest | None = None
    """The one everyone gets."""


class Depot(SteamModel):
    """A set of files an app is made of."""

    config: DepotConfig = DepotConfig()
    """When Steam installs it."""
    manifests: DepotManifests = DepotManifests()
    """Its versions."""
    dlcappid: str = ""
    """The DLC it belongs to."""
    sharedinstall: str = ""
    """A number when it is installed once for all apps, as a redistributable is."""


class AppContents(SteamModel):
    """What an app's contents say, of which only what has a column is declared."""

    appid: int = 0
    """The app; 0 when they name none, as no app has that number."""
    common: AppCommon = AppCommon()
    """What it is."""
    depots: dict[str, Depot] = Field(default_factory=dict)
    """Its depots, by their numbers."""

    @field_validator("depots", mode="before")
    @classmethod
    def _numbered(cls, listed: object) -> object:
        """
        Leave out what isn't a depot: Steam lists an app's branches and settings among them.

        :param listed: What Steam lists.
        :return: What of it goes by a number.
        """
        if isinstance(listed, dict):
            return {name: held for name, held in listed.items() if name.isdecimal()}
        return listed
