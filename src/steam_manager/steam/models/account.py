"""Payload models of an account's lists: the public ones, and those only a sign-in reads."""

from collections.abc import Mapping
from typing import Self

from pydantic import Json, JsonValue, model_validator

from steam_manager.steam.models.base import SteamModel

__all__ = [
    "AchievementProgressItem",
    "AppliedTagItem",
    "AppliedTagsAnswer",
    "FollowedAppsAnswer",
    "FollowedAppsResponse",
    "GameNote",
    "GameNotesAnswer",
    "GameNotesResponse",
    "GameWithNotes",
    "GamesWithNotesAnswer",
    "GamesWithNotesResponse",
    "LastPlayedTimesAnswer",
    "LastPlayedTimesResponse",
    "LibraryCollection",
    "LibraryCollectionEntry",
    "LibraryCollectionsAnswer",
    "OwnedGame",
    "OwnedGamesAnswer",
    "OwnedGamesResponse",
    "PlayedGame",
    "PrivateAppList",
    "PrivateAppsAnswer",
    "PrivateAppsResponse",
    "StoreUserdataAnswer",
    "WishlistAnswer",
    "WishlistCategoriesAnswer",
    "WishlistCategoriesResponse",
    "WishlistCategory",
    "WishlistItem",
    "WishlistMembership",
    "WishlistResponse",
]


class WishlistItem(SteamModel):
    """An app on a wishlist."""

    appid: int | None = None
    """The app."""
    priority: int | None = None
    """Its rank on the wishlist; 0 means unranked."""
    date_added: int | None = None
    """When it was added, in epoch seconds."""


class WishlistResponse(SteamModel):
    """The ``response`` of ``GetWishlist``."""

    items: tuple[WishlistItem, ...] = ()
    """The apps on the wishlist."""


class WishlistAnswer(SteamModel):
    """The answer of ``GetWishlist``."""

    response: WishlistResponse | None = None
    """The wishlist."""


class FollowedAppsResponse(SteamModel):
    """The ``response`` of ``GetGamesFollowed``."""

    appids: tuple[int, ...] = ()
    """The apps the account follows."""


class FollowedAppsAnswer(SteamModel):
    """The answer of ``GetGamesFollowed``."""

    response: FollowedAppsResponse | None = None
    """The followed apps."""


class OwnedGame(SteamModel):
    """An app in a library, with its playtime in minutes."""

    appid: int | None = None
    """The app."""
    name: str | None = None
    """Its name in the library, which often differs from the store's."""
    sort_as: str | None = None
    """The name the library sorts it by, when not its name."""
    playtime_2weeks: int | None = None
    """Minutes played in the last two weeks."""
    playtime_forever: int | None = None
    """Minutes played ever."""
    playtime_windows_forever: int | None = None
    """Minutes played on Windows."""
    playtime_mac_forever: int | None = None
    """Minutes played on macOS."""
    playtime_linux_forever: int | None = None
    """Minutes played on Linux."""
    playtime_deck_forever: int | None = None
    """Minutes played on a Steam Deck."""
    playtime_disconnected: int | None = None
    """Minutes played offline."""
    rtime_last_played: int | None = None
    """When it was last played, in epoch seconds; 0 means never."""
    img_icon_url: str | None = None
    """The hash naming its icon."""
    capsule_filename: str | None = None
    """The file name of its library capsule."""
    has_community_visible_stats: bool | None = None
    """Whether its stats show in the community."""
    has_workshop: bool | None = None
    """Whether it has a workshop."""
    has_market: bool | None = None
    """Whether its items trade on the community market."""
    has_dlc: bool | None = None
    """Whether it has downloadable content."""
    has_leaderboards: bool | None = None
    """Whether it has leaderboards."""
    family_shared: bool | None = None
    """Whether the library holds it through a family member's licence."""
    content_descriptorids: tuple[int, ...] = ()
    """Its mature content descriptors."""


class OwnedGamesResponse(SteamModel):
    """The ``response`` of ``GetOwnedGames``."""

    game_count: int | None = None
    """How many apps the library holds."""
    games: tuple[OwnedGame, ...] = ()
    """The apps."""


class OwnedGamesAnswer(SteamModel):
    """The answer of ``GetOwnedGames``."""

    response: OwnedGamesResponse | None = None
    """The library."""


class PlayedGame(SteamModel):
    """When an app was played, in epoch seconds (0 means never), and for how many minutes."""

    appid: int | None = None
    """The app."""
    playtime_2weeks: int | None = None
    """Minutes played in the last two weeks."""
    playtime_forever: int | None = None
    """Minutes played ever."""
    playtime_windows_forever: int | None = None
    """Minutes played on Windows."""
    playtime_mac_forever: int | None = None
    """Minutes played on macOS."""
    playtime_linux_forever: int | None = None
    """Minutes played on Linux."""
    playtime_deck_forever: int | None = None
    """Minutes played on a Steam Deck."""
    playtime_disconnected: int | None = None
    """Minutes played offline."""
    first_playtime: int | None = None
    """When it was first played."""
    first_windows_playtime: int | None = None
    """When it was first played on Windows."""
    first_mac_playtime: int | None = None
    """When it was first played on macOS."""
    first_linux_playtime: int | None = None
    """When it was first played on Linux."""
    first_deck_playtime: int | None = None
    """When it was first played on a Steam Deck."""
    last_playtime: int | None = None
    """When it was last played."""
    last_windows_playtime: int | None = None
    """When it was last played on Windows."""
    last_mac_playtime: int | None = None
    """When it was last played on macOS."""
    last_linux_playtime: int | None = None
    """When it was last played on Linux."""
    last_deck_playtime: int | None = None
    """When it was last played on a Steam Deck."""


class LastPlayedTimesResponse(SteamModel):
    """The ``response`` of ``ClientGetLastPlayedTimes``."""

    games: tuple[PlayedGame, ...] = ()
    """Every app the account played, in its library or not."""


class LastPlayedTimesAnswer(SteamModel):
    """The answer of ``ClientGetLastPlayedTimes``."""

    response: LastPlayedTimesResponse | None = None
    """The play times."""


class PrivateAppList(SteamModel):
    """The apps an account marked private."""

    appids: tuple[int, ...] = ()
    """The apps."""


class PrivateAppsResponse(SteamModel):
    """The ``response`` of ``GetPrivateAppList``."""

    private_apps: PrivateAppList | None = None
    """The list."""


class PrivateAppsAnswer(SteamModel):
    """The answer of ``GetPrivateAppList``."""

    response: PrivateAppsResponse | None = None
    """The private apps."""


class StoreUserdataAnswer(SteamModel):
    """
    The store's userdata. Only the ignored apps are stored; the rest is declared to be named.

    A refused token gets the same keys with every list empty, and ``[]`` where a mapping is
    otherwise sent.
    """

    rgIgnoredApps: dict[int, int] | tuple[()] = ()  # noqa: N815  # Steam's own key
    """The ignored apps, each with the reason it was ignored for."""
    rgWishlist: JsonValue = None  # noqa: N815  # Steam's own key
    """The wishlisted appids."""
    rgOwnedPackages: JsonValue = None  # noqa: N815  # Steam's own key
    """The owned packages."""
    rgOwnedApps: JsonValue = None  # noqa: N815  # Steam's own key
    """The owned appids."""
    rgFollowedApps: JsonValue = None  # noqa: N815  # Steam's own key
    """The followed appids."""
    rgMasterSubApps: JsonValue = None  # noqa: N815  # Steam's own key
    """Apps a master subscription grants."""
    rgPackagesInCart: JsonValue = None  # noqa: N815  # Steam's own key
    """The packages in the cart."""
    rgAppsInCart: JsonValue = None  # noqa: N815  # Steam's own key
    """The apps in the cart."""
    rgRecommendedTags: JsonValue = None  # noqa: N815  # Steam's own key
    """The tags the store recommends to the account."""
    rgIgnoredPackages: JsonValue = None  # noqa: N815  # Steam's own key
    """The ignored packages."""
    rgHardwareUsed: JsonValue = None  # noqa: N815  # Steam's own key
    """The hardware the account used, such as a controller."""
    rgCurators: JsonValue = None  # noqa: N815  # Steam's own key
    """The curators the account follows, by clan id."""
    rgCuratorsIgnored: JsonValue = None  # noqa: N815  # Steam's own key
    """The curators the account ignores."""
    rgCurations: JsonValue = None  # noqa: N815  # Steam's own key
    """What the followed curators said about each app."""
    bShowFilteredUserReviewScores: JsonValue = None  # noqa: N815  # Steam's own key
    """Whether review scores leave out off-topic reviews."""
    rgCreatorsFollowed: JsonValue = None  # noqa: N815  # Steam's own key
    """The creators the account follows."""
    rgCreatorsIgnored: JsonValue = None  # noqa: N815  # Steam's own key
    """The creators the account ignores."""
    rgExcludedTags: JsonValue = None  # noqa: N815  # Steam's own key
    """The tags the store hides from the account."""
    rgExcludedContentDescriptorIDs: JsonValue = None  # noqa: N815  # Steam's own key
    """The mature content descriptors the store hides from the account."""
    rgAutoGrantApps: JsonValue = None  # noqa: N815  # Steam's own key
    """Apps granted automatically."""
    rgRecommendedApps: JsonValue = None  # noqa: N815  # Steam's own key
    """Apps the store recommends to the account."""
    rgPreferredPlatforms: JsonValue = None  # noqa: N815  # Steam's own key
    """The platforms the account prefers."""
    rgPrimaryLanguage: JsonValue = None  # noqa: N815  # Steam's own key
    """The account's language, by Steam's number."""
    rgSecondaryLanguages: JsonValue = None  # noqa: N815  # Steam's own key
    """The account's other languages."""
    bAllowAppImpressions: JsonValue = None  # noqa: N815  # Steam's own key
    """Whether the store may record which apps the account was shown."""
    nCartLineItemCount: JsonValue = None  # noqa: N815  # Steam's own key
    """How many lines the cart holds."""
    nRemainingCartDiscount: JsonValue = None  # noqa: N815  # Steam's own key
    """The cart discount left."""
    nTotalCartDiscount: JsonValue = None  # noqa: N815  # Steam's own key
    """The cart's whole discount."""


class WishlistCategory(SteamModel):
    """A category a wishlist is sorted into."""

    categoryid: int | None = None
    """The category, which Steam sends as text."""
    name: str | None = None
    """Its name."""
    item_count: int | None = None
    """How many apps it holds."""
    notification_opt_in: bool | None = None
    """Whether the account is told about its apps' sales."""


class WishlistCategoriesResponse(SteamModel):
    """The ``response`` of ``GetWishlistCategories``."""

    categories: tuple[WishlistCategory, ...] = ()
    """The categories."""


class WishlistCategoriesAnswer(SteamModel):
    """The answer of ``GetWishlistCategories``."""

    response: WishlistCategoriesResponse | None = None
    """The categories."""


class WishlistMembership(SteamModel):
    """A wishlisted app as ``GetWishlistSortedFiltered`` sends it: what its categories are."""

    appid: int | None = None
    """The app."""
    priority: int | None = None
    """Its rank, which the wishlist holds."""
    date_added: int | None = None
    """When it was added, which the wishlist holds."""
    store_item: JsonValue = None
    """A partial store item, which its full entry holds."""
    category_ids: tuple[int, ...] = ()
    """Its categories, which Steam sends as text; absent when it has none."""


class AchievementProgressItem(SteamModel):
    """How far an account got through one app's achievements."""

    appid: int | None = None
    """The app."""
    unlocked: int | None = None
    """How many it unlocked."""
    total: int | None = None
    """How many the app has."""
    percentage: float | None = None
    """The share unlocked, as a percentage: derived."""
    all_unlocked: bool | None = None
    """Whether every one is unlocked: derived."""
    cache_time: int | None = None
    """When Steam worked the figures out, in epoch seconds."""
    vetted: bool | None = None
    """Whether Steam vetted the app's achievements."""
    groups_completed_base: int | None = None
    """The base game's achievement groups completed."""
    groups_total_base: int | None = None
    """The base game's achievement groups."""
    groups_completed_dlc: int | None = None
    """The downloadable content's achievement groups completed."""
    groups_total_dlc: int | None = None
    """The downloadable content's achievement groups."""
    base_game_total: int | None = None
    """How many achievements the base game has."""


class GameWithNotes(SteamModel):
    """A game an account wrote notes about: a Steam app, or a non-Steam shortcut."""

    appid: int | None = None
    """The app, for a Steam game."""
    shortcutid: int | None = None
    """The shortcut, for a non-Steam game."""
    shortcut_name: str | None = None
    """The shortcut's name."""
    last_modified: int | None = None
    """When a note was last changed, in epoch seconds, which the notes hold."""
    note_count: int | None = None
    """How many notes it has, which the notes hold."""


class GamesWithNotesResponse(SteamModel):
    """The ``response`` of ``GetGamesWithNotes``."""

    games_with_notes: tuple[GameWithNotes, ...] = ()
    """The games."""


class GamesWithNotesAnswer(SteamModel):
    """The answer of ``GetGamesWithNotes``."""

    response: GamesWithNotesResponse | None = None
    """The games with notes."""


class GameNote(SteamModel):
    """A note an account wrote about a game."""

    id: str | None = None
    """The note."""
    appid: int | None = None
    """The app, for a Steam game."""
    shortcut_name: str | None = None
    """The shortcut's name, for a non-Steam game."""
    shortcutid: int | None = None
    """The shortcut, for a non-Steam game."""
    ordinal: int | None = None
    """Its place among the game's notes."""
    title: str | None = None
    """Its title."""
    content: str | None = None
    """Its text, in Steam's markup."""
    time_created: int | None = None
    """When it was written, in epoch seconds."""
    time_modified: int | None = None
    """When it was last changed, in epoch seconds."""


class GameNotesResponse(SteamModel):
    """The ``response`` of ``GetNotesForGame``."""

    notes: tuple[GameNote, ...] = ()
    """The game's notes."""


class GameNotesAnswer(SteamModel):
    """The answer of ``GetNotesForGame``."""

    response: GameNotesResponse | None = None
    """The notes."""


class AppliedTagItem(SteamModel):
    """A tag the user applied to an app, or reported on it, as the app's store page lists it."""

    tagid: int | None = None
    """The tag."""
    name: str | None = None
    """Its name, in the language the page was asked in."""
    browseable: bool | None = None
    """Whether the store has a page of the apps with it: nothing of the user's, so not stored."""
    is_reported: bool | None = None
    """Whether the user reported it as wrong for the app (1), rather than applied it (null)."""
    report_type: int | None = None
    """What kind of report, 2 in those seen, or null: no more than the vote, so not stored."""
    weight: int | None = None
    """1 for a tag applied, -1 for one reported: no more than the vote either, so not stored."""


class AppliedTagsAnswer(SteamModel):
    """The user's own tags on one app, which is all that is archived of the app's store page."""

    user_tags: tuple[AppliedTagItem, ...]
    """The tags."""


class LibraryCollection(SteamModel):
    """A group of games in the library of the Steam client."""

    id: str
    """The collection, such as ``favorite``, or ``uc-`` and random letters."""
    name: str
    """Its name."""
    added: tuple[int, ...] = ()
    """
    Its apps; of a dynamic one, only those the user put in by hand. The one that Steam makes for EA
    Play goes without: the client writes its id and name alone, and works its apps out.
    """
    removed: tuple[int, ...] = ()
    """The apps the user took out by hand, which the client reads for a dynamic one alone."""
    filterSpec: Mapping[str, JsonValue] | None = None  # noqa: N815  # Steam's own key
    """The filter from which the client works out the apps of a dynamic one; no other has it."""


class LibraryCollectionEntry(SteamModel):
    """What the client's file keeps under a collection's key: the collection, or that it's gone."""

    key: str | None = None
    """The key: ``user-collections.`` and the collection's id."""
    timestamp: int | None = None
    """When the collection last changed, in epoch seconds."""
    version: str | None = None
    """The number Steam's servers gave the change."""
    value: Json[LibraryCollection] | None = None
    """The collection, which the file holds as JSON text."""
    is_deleted: bool = False
    """Whether the user deleted it."""
    conflictResolutionMethod: str | None = None  # noqa: N815  # Steam's own key
    """How Steam merges the changes of two computers."""
    strMethodId: str | None = None  # noqa: N815  # Steam's own key
    """The name of that way."""

    @model_validator(mode="after")
    def _has_one(self) -> Self:
        """
        Refuse an entry that isn't of the shape the client writes.

        :return: The entry.
        :raise ValueError: When it has neither a collection nor the mark of a deleted one, or both.
        """
        if (self.value is None) is not self.is_deleted:
            message = "an entry has either a collection or the mark of a deleted one"
            raise ValueError(message)
        return self


class LibraryCollectionsAnswer(SteamModel):
    """The entries of the library collections, all that is archived of the client's file."""

    entries: tuple[LibraryCollectionEntry, ...]
    """The entries, those of deleted collections among them."""
