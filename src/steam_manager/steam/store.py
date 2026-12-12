"""Ask the Steam store: the catalog listing, the store items, and the names they refer to."""

import itertools
import re
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from pydantic import JsonValue, TypeAdapter

from steam_manager.answers import Answer, Kind
from steam_manager.steam.webapi import (
    STORE,
    call,
    is_json,
    item_answer,
    report_left_out,
    report_unknown,
    response_answer,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Iterable, Mapping, MutableSet, Sequence

    import httpx2

    from steam_manager.transport import Transport

FULL_DATA_REQUEST: Final[Mapping[str, bool | int]] = {
    "include_all_purchase_options": True,
    "include_assets": True,
    "include_assets_without_overrides": True,
    "include_basic_info": True,
    "include_extra_details": True,
    "include_full_description": True,
    "include_included_items": True,
    "include_links": True,
    "include_optin_registration_tags": True,
    "include_platforms": True,
    "include_ratings": True,
    "include_release": True,
    "include_reviews": True,
    "include_screenshots": True,
    "include_supported_languages": True,
    "include_tag_count": 100,
    "include_trailers": True,
}
"""What a full entry asks for: every data flag the notebooks set."""
_STORE_PAGE: Final = re.compile(
    r"(?:https?://)?store\.steampowered\.com/(?:agecheck/)?app/([0-9]+)(?:[/?#].*)?", re.IGNORECASE
)
_LAST_APPID: Final = 2**32 - 1
_USER_INFO: Final = re.compile(r"^((?:[a-z][a-z0-9+.-]*:)?//)?[^/]*@", re.IGNORECASE)
"""A URL's user name and password, which a message never shows."""
LIGHT_DATA_REQUEST: Final[Mapping[str, bool]] = {"include_reviews": True}
"""What a light entry asks for; the name, type and a few more fields come anyway."""
API_LANGUAGES: Final[Mapping[str, int]] = MappingProxyType(
    {
        "english": 0,
        "german": 1,
        "french": 2,
        "italian": 3,
        "koreana": 4,
        "spanish": 5,
        "schinese": 6,
        "tchinese": 7,
        "russian": 8,
        "thai": 9,
        "japanese": 10,
        "portuguese": 11,
        "polish": 12,
        "danish": 13,
        "dutch": 14,
        "finnish": 15,
        "norwegian": 16,
        "swedish": 17,
        "hungarian": 18,
        "czech": 19,
        "romanian": 20,
        "turkish": 21,
        "brazilian": 22,
        "bulgarian": 23,
        "greek": 24,
        "arabic": 25,
        "ukrainian": 26,
        "latam": 27,
        "vietnamese": 28,
        "indonesian": 30,
    }
)
"""
Steam's API language codes, with the ELanguage number :func:`store_categories` takes for each.

The codes are the Steamworks language page's (checked 2026-11-28), matched by name to the
loader's ELanguage names. Malay has a code but no known number, so it is left out.
"""

PAGE_SIZE: Final = 1000
"""Apps per listing page: ``Query`` returns 1,000 at most, whatever it is asked for."""
BATCH_SIZE: Final = 100
"""Apps per ``GetItems`` batch with the full data request; 300 fails."""
LISTING_TOLERANCE: Final = 0.001
"""How far a listing's count may stray from its total while apps appear and vanish."""
QUERY_INTERVAL: Final = 0.5
"""Seconds between listing pages, as the notebooks paused."""
ITEMS_INTERVAL: Final = 1.0
"""Seconds between ``GetItems`` batches."""
LOOKUP_INTERVAL: Final = 1.0
"""Seconds before a lookup, asked once per sync."""
GENRES_INTERVAL: Final = 1.5
"""Seconds between two ``appdetails`` requests, as the notebooks paused."""
PLAYERS_INTERVAL: Final = 0.2
"""Seconds between two player counts, as the notebooks paused."""

QUERY_FIELDS: Final = frozenset(
    {"metadata.total_matching_records", "metadata.start", "metadata.count", "ids", "store_items"}
)
"""What a ``Query`` page holds besides new fields: the items, their ids, and the paging."""
ITEMS_FIELDS: Final = frozenset({"store_items"})
"""What a ``GetItems`` answer holds besides new fields."""

_ITEMS: Final = TypeAdapter(list[dict[str, JsonValue]])
_INT: Final = TypeAdapter(int)


class ListingMismatchError(ValueError):
    """A listing's count strayed too far from the total Steam reported: the paging broke."""

    def __init__(self, country: str, unique: int, total: int) -> None:
        """
        Describe the mismatch.

        :param country: The store country listed.
        :param unique: How many different apps the pages held.
        :param total: How many Steam said there are.
        """
        super().__init__(f"the {country} listing held {unique} apps of the {total} reported")
        self.country: str = country
        """The store country listed."""
        self.unique: int = unique
        """How many different apps the pages held."""
        self.total: int = total
        """How many Steam said there are."""


class NotAnAppError(ValueError):
    """What the user named an app by is neither an appid nor a store page's URL."""


def appid_from(text: str) -> int:
    """
    Read an app as a user names it: by its appid, or by its store page's URL.

    :param text: Such as ``620`` or ``https://store.steampowered.com/app/620/Portal_2/``.
    :return: The appid.
    :raise NotAnAppError: When *text* is neither, or names no possible appid. The message never
        shows a query string or fragment, which a pasted URL can carry a token in, nor a user
        name and password.
    """
    found = text.strip()
    if not (found.isascii() and found.isdigit()):
        page = _STORE_PAGE.fullmatch(found)
        found = page[1] if page else ""
    # Zeros before it don't count, and past 4,300 digits int() refuses: no appid has over ten.
    digits = found.lstrip("0")
    if digits and len(digits) <= len(str(_LAST_APPID)) and int(digits) <= _LAST_APPID:
        return int(digits)
    # The user info first, up to its last "@", so a malformed password shows none of itself.
    shown = re.split(r"[?#]", _USER_INFO.sub(r"\1", text.strip()), maxsplit=1)[0]
    message = f"{shown!r} isn't an appid or a store URL such as {STORE}/app/620/"
    raise NotAnAppError(message)


def _requires(keys: Sequence[str]) -> Callable[[httpx2.Response], str | None]:
    """
    Make a check that rejects a Web API answer whose response object lacks one of *keys*.

    :param keys: The keys the response object must hold.
    :return: The check.
    """

    def check(response: httpx2.Response) -> str | None:
        found = response.json()["response"]
        return next((f"no {key}" for key in keys if key not in found), None)

    return check


def _items_problem(found: Mapping[str, JsonValue]) -> str | None:
    """
    Tell why the store items of a response object can't be read.

    :param found: The response object.
    :return: Why, or ``None`` when it holds a list of objects, each with an integer ``id``.
    """
    if "store_items" not in found:
        return "no store_items"
    items = found["store_items"]
    if not isinstance(items, list) or not all(
        isinstance(item, dict) and isinstance(item.get("id"), int) for item in items
    ):
        return "a store item without an id"
    return None


def _items_check(response: httpx2.Response) -> str | None:
    """
    Reject a ``GetItems`` answer whose store items can't be read.

    :param response: The answer.
    :return: Why it is rejected, or ``None``.
    """
    return _items_problem(response.json()["response"])


def _page_check(start: int) -> Callable[[httpx2.Response], str | None]:
    """
    Make a check for the ``Query`` page that starts at *start*.

    A page past the total has no store items, and is accepted: apps left the catalog while it
    was listed, and the listing ends there.

    :param start: Where the page starts.
    :return: The check.
    """

    def check(response: httpx2.Response) -> str | None:
        page = response.json()["response"]
        if "metadata" not in page:
            return "no metadata"
        metadata = page["metadata"]
        total = metadata.get("total_matching_records") if isinstance(metadata, dict) else None
        if not isinstance(total, int):
            return "no total_matching_records"
        if "store_items" not in page and total <= start:
            return None
        return _items_problem(page)

    return check


def _store_items(response: httpx2.Response) -> list[dict[str, JsonValue]]:
    """
    Read the store items of an answer that its check accepted.

    :param response: The answer.
    :return: The items, as Steam sent them; none on a page past the total.
    """
    return _ITEMS.validate_python(response.json()["response"].get("store_items", []))


async def list_apps(
    transport: Transport,
    *,
    country: str,
    language: str = "english",
    on_total: Callable[[int], None] | None = None,
) -> AsyncGenerator[Answer]:
    """
    List every game, mod and software a store sells, as light entries and then the listing.

    :param transport: Sends the requests.
    :param country: The store country, such as ``BR``.
    :param language: Steam's name for the language of the answers, such as ``english``.
    :param on_total: Told the total Steam reports, before the first page's apps, then how many
        apps the store listed: an app can come or go between two pages.
    :yield: A light entry per app as the pages arrive, then the ``listing`` answer.
    :raise ListingMismatchError: After the last page, when the apps listed stray more than
        :data:`LISTING_TOLERANCE` from the total Steam reported.
    :raise RequestFailedError: When a page still fails after its retries, such as one whose
        store items lack an id.
    :raise FailureStreakError: Instead, when the host stopped.
    """
    seen: set[int] = set()
    reported: set[str] = set()
    start, total = 0, 1
    arrived = datetime.now(UTC)
    while start < total:
        response = await call(
            transport,
            "IStoreQueryService",
            "Query",
            interval=QUERY_INTERVAL,
            input_json={
                # sort 2 is ascending appid: the default sort repeats and skips apps when paged.
                "query": {
                    "start": start,
                    "count": PAGE_SIZE,
                    "sort": 2,
                    "filters": {
                        "type_filters": {
                            "include_games": True,
                            "include_mods": True,
                            "include_software": True,
                        }
                    },
                },
                "context": {"language": language, "country_code": country},
                "data_request": LIGHT_DATA_REQUEST,
            },
            check=_page_check(start),
        )
        arrived = datetime.now(UTC)
        page = response.json()["response"]
        report_unknown("Query", page, QUERY_FIELDS, reported)
        total = _INT.validate_python(page["metadata"]["total_matching_records"])
        if on_total is not None and start == 0:
            on_total(total)
        for item in _store_items(response):
            appid = _INT.validate_python(item["id"])
            if appid not in seen:
                seen.add(appid)
                yield item_answer(
                    Kind.STORE_ITEM_LIGHT,
                    item,
                    key=str(appid),
                    country=country,
                    fetched_at=arrived,
                )
        start += PAGE_SIZE
    if abs(len(seen) - total) > total * LISTING_TOLERANCE:
        raise ListingMismatchError(country, len(seen), total)
    if on_total is not None:
        on_total(len(seen))
    listing = {"total_matching_records": total, "appids": sorted(seen)}
    # Dated when its last page arrived: the listing is built from the pages, not sent.
    yield item_answer(Kind.LISTING, listing, key="", country=country, fetched_at=arrived)


async def get_items(
    transport: Transport,
    appids: Iterable[int],
    *,
    country: str,
    language: str = "english",
    reported: MutableSet[str] | None = None,
) -> AsyncGenerator[Answer]:
    """
    Fetch full entries, 100 apps per request, keyed by each app's id.

    :param transport: Sends the requests.
    :param appids: The apps to fetch; repeats are asked once.
    :param country: The store country, such as ``BR``.
    :param language: Steam's name for the language of the answers, such as ``english``.
    :param reported: The envelope's fields logged so far in the run, which gains new ones, so a
        run asking batch after batch logs each once; a set of its own when ``None``.
    :yield: A full entry per app Steam answered for, as the batches arrive. An app the country
        doesn't sell comes back with ``success`` 15, and is an answer too.
    :raise RequestFailedError: When a batch still fails after its retries, such as one whose
        store items lack an id.
    :raise FailureStreakError: Instead, when the host stopped.
    """
    reported = set() if reported is None else reported
    for batch in itertools.batched(sorted(set(appids)), BATCH_SIZE, strict=False):
        response = await call(
            transport,
            "IStoreBrowseService",
            "GetItems",
            interval=ITEMS_INTERVAL,
            input_json={
                "ids": [{"appid": appid} for appid in batch],
                "context": {"language": language, "country_code": country},
                "data_request": FULL_DATA_REQUEST,
            },
            check=_items_check,
        )
        arrived = datetime.now(UTC)
        report_unknown("GetItems", response.json()["response"], ITEMS_FIELDS, reported)
        answered: set[int] = set()
        for item in _store_items(response):
            # Never `appid`: delisted apps come back with 0 there.
            appid = _INT.validate_python(item["id"])
            answered.add(appid)
            yield item_answer(
                Kind.STORE_ITEM, item, key=str(appid), country=country, fetched_at=arrived
            )
        report_left_out(f"GetItems in {country}", batch, answered)


async def store_categories(transport: Transport, *, elanguage: int = 0) -> Answer:
    """
    Fetch the names of the store categories, such as single-player.

    :param transport: Sends the request.
    :param elanguage: Steam's number for the language of the names; 0 is English.
    :return: The answer, keyed by *elanguage*.
    """
    response = await call(
        transport,
        "IStoreBrowseService",
        "GetStoreCategories",
        interval=LOOKUP_INTERVAL,
        params={"elanguage": str(elanguage)},
        check=_requires(["categories"]),
    )
    return response_answer(Kind.STORE_CATEGORIES, response, key=str(elanguage))


async def tag_list(transport: Transport, *, language: str = "english") -> Answer:
    """
    Fetch the names of the tags.

    :param transport: Sends the request.
    :param language: Steam's name for the language of the names, such as ``english``.
    :return: The answer, keyed by *language*.
    """
    response = await call(
        transport,
        "IStoreService",
        "GetTagList",
        interval=LOOKUP_INTERVAL,
        params={"language": language},
        check=_requires(["tags"]),
    )
    return response_answer(Kind.TAGS, response, key=language)


async def app_genres(
    transport: Transport, appid: int, *, country: str, language: str = "english"
) -> Answer:
    """
    Fetch one app's genres with their names: no endpoint lists genres by id.

    :param transport: Sends the request.
    :param appid: An app with a genre whose name is still unknown.
    :param country: The store country to ask in, such as ``BR``: one that sells the app.
    :param language: Steam's name for the language of the names, such as ``english``.
    :return: The ``appdetails`` answer, keyed by *appid*.
    """
    response = await transport.get(
        f"{STORE}/api/appdetails",
        interval=GENRES_INTERVAL,
        params={"appids": str(appid), "filters": "genres", "l": language, "cc": country},
        check=is_json,
    )
    return response_answer(Kind.APP_GENRES, response, key=str(appid))


async def current_players(transport: Transport, appid: int) -> Answer:
    """
    Fetch how many people play one app now.

    :param transport: Sends the request.
    :param appid: The app.
    :return: The answer, keyed by *appid*. A 404 is an answer too: Steam has no figure.
    """
    response = await call(
        transport,
        "ISteamUserStats",
        "GetNumberOfCurrentPlayers",
        interval=PLAYERS_INTERVAL,
        params={"appid": str(appid)},
        allow={404},
    )
    return response_answer(Kind.CURRENT_PLAYERS, response, key=str(appid))
