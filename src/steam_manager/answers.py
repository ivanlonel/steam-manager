"""Raw answers: what a source returned for one key, as the raw archive keeps it."""

from dataclasses import dataclass
from enum import StrEnum
lazy from datetime import datetime


class Kind(StrEnum):
    """What an answer is about; the raw archive keeps the latest answer of each kind and key."""

    STORE_ITEM = "store_item"
    """A full entry: everything the store returns for one app."""
    STORE_ITEM_LIGHT = "store_item_light"
    """A light entry: one app's name, type and review summary, from a listing."""
    LISTING = "listing"
    """The appids a store lists, with the total it reported."""
    STORE_CATEGORIES = "store_categories"
    """The names of the store categories."""
    TAGS = "tags"
    """The names of the tags."""
    APP_GENRES = "app_genres"
    """One app's genres, with their names: no endpoint lists genres by id."""
    APP_REVIEWS = "app_reviews"
    """One app's exact review totals, for one purchase type."""
    REVIEW_HISTOGRAM = "review_histogram"
    """One app's reviews over time."""
    CURRENT_PLAYERS = "current_players"
    """How many people play one app now."""
    WISHLIST = "wishlist"
    """An account's wishlist."""
    FOLLOWED_APPS = "followed_apps"
    """The apps an account follows."""
    REVIEW_TOTALS = "review_totals"
    """An app's exact positive and negative review totals, as an import carries them."""
    AUGMENTED_APP = "augmented_app"
    """
    One app's figures as Augmented Steam's server gathers them: HowLongToBeat's times, player
    peaks, critic and user scores, widescreen grades.
    """
    OWNED_GAMES = "owned_games"
    """A signed-in account's library, with each app's playtime."""
    LAST_PLAYED_TIMES = "last_played_times"
    """When a signed-in account first and last played each app, per platform."""
    PRIVATE_APPS = "private_apps"
    """The apps a signed-in account marked private."""
    STORE_USERDATA = "store_userdata"
    """What the store knows of a signed-in account, its ignored apps among it."""
    WISHLIST_CATEGORIES = "wishlist_categories"
    """The categories a signed-in account sorts its wishlist into."""
    WISHLIST_ITEM_CATEGORIES = "wishlist_item_categories"
    """The wishlist categories one app belongs to, beside a partial store item."""
    ACHIEVEMENT_PROGRESS = "achievement_progress"
    """How many of one app's achievements a signed-in account unlocked."""
    GAMES_WITH_NOTES = "games_with_notes"
    """The games a signed-in account wrote notes about."""
    GAME_NOTES = "game_notes"
    """A signed-in account's notes about one game, Steam's or not."""
    APPLIED_TAGS = "applied_tags"
    """The tags a signed-in account applied to one app, or reported on it, from its store page."""
    IGDB_APP = "igdb_app"
    """One app's IGDB games, which its appid names, with their times to beat."""
    ITAD_APP = "itad_app"
    """One app's IsThereAnyDeal game, with its prices and its historical low."""
    LICENSES = "licenses"
    """A signed-in account's licenses, which Steam sends at each logon."""
    PACKAGE_INFO = "package_info"
    """What one package of the account's licenses holds, its apps among it."""
    APP_INFO = "app_info"
    """What Steam tells its own client of one app."""
    LIBRARY_COLLECTIONS = "library_collections"
    """An account's library collections, as the Steam client on this computer keeps them."""


@dataclass(frozen=True, slots=True)
class Answer:
    """What a source returned for one key, in one country when the answer depends on one."""

    source: str
    """Where the answer came from, such as ``steam``."""
    kind: Kind
    """What the answer is about."""
    key: str
    """What it is about within its kind: an appid, a SteamID, a language."""
    country: str
    """The store country it was asked in, or ``""`` when the answer doesn't depend on one."""
    body: str
    """
    The JSON text the source sent; a batched answer's item is its own share of it, a listing is
    the JSON this application built from the ids of its pages, and an IGDB or IsThereAnyDeal
    answer about an app is its share of that source's answers, built the same way.
    """
    fetched_at: datetime
    """When it arrived, in UTC."""
