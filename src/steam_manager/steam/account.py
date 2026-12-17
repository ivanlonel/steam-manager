"""Ask Steam what only a signed-in account can read: its library, play times and own lists."""

import json
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from steam_manager.answers import Kind
from steam_manager.steam.webapi import (
    STORE,
    call,
    item_answer,
    refusal,
    report_left_out,
    report_unknown,
    response_answer,
)
from steam_manager.transport import RequestFailedError

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableSet, Sequence

    import httpx2

    from steam_manager.answers import Answer
    from steam_manager.transport import Transport

__all__ = [
    "ACCOUNT_INTERVAL",
    "ACHIEVEMENTS_BATCH",
    "MEMBERSHIPS_PAGE",
    "SIGNED_OUT",
    "achievement_progress",
    "applied_tags",
    "game_notes",
    "games_with_notes",
    "last_played_times",
    "notes_key",
    "owned_games",
    "private_apps",
    "store_userdata",
    "wishlist_categories",
    "wishlist_memberships",
]

ACCOUNT_INTERVAL: Final = 1.0
"""Seconds before each request about a signed-in account."""
ACHIEVEMENTS_BATCH: Final = 100
"""The most apps one ``GetAchievementsProgress`` request may ask about."""
MEMBERSHIPS_PAGE: Final = 1000
"""The page size asked of ``GetWishlistSortedFiltered``, which may answer every item anyway."""
SIGNED_OUT: Final = "signed out: the token was refused"
"""Why a store page isn't the account's: every page after it would be refused alike."""

_ELSEWHERE: Final = 302
"""The status of a page sent to another address, as a delisted app's is to the store's home."""
_HOME: Final = re.compile(r"(?:https?://[^/]+)?/(?:\?.*)?")
_LOGIN: Final = re.compile(r"https?://login\.|(?:https?://[^/]+)?/login\b")


async def owned_games(transport: Transport, steamid: int, token: str, *, language: str) -> Answer:
    """
    Fetch an account's library: every game, free ones never played included.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64.
    :param token: Its access token.
    :param language: Steam's name for the language of the answer, such as ``english``.
    :return: The answer, keyed by *steamid*.
    """
    response = await call(
        transport,
        "IPlayerService",
        "GetOwnedGames",
        interval=ACCOUNT_INTERVAL,
        input_json={
            "steamid": str(steamid),
            "language": language,
            "include_appinfo": True,
            "include_extended_appinfo": True,
            "include_played_free_games": True,
            "include_free_sub": True,
            "include_family_licenses": True,
            # Free games never played too, as the community's games page counts them; the
            # notebook's input left them out (checked live, 2026-12-02).
            "include_all_free_games": True,
            "skip_unvetted_apps": False,
        },
        params={"access_token": token},
    )
    return response_answer(Kind.OWNED_GAMES, response, key=str(steamid))


async def last_played_times(transport: Transport, steamid: int, token: str) -> Answer:
    """
    Fetch when an account first and last played each app, the library's or not.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64, which keys the answer.
    :param token: Its access token, which names the account to Steam.
    :return: The answer, keyed by *steamid*.
    """
    response = await call(
        transport,
        "IPlayerService",
        "ClientGetLastPlayedTimes",
        interval=ACCOUNT_INTERVAL,
        input_json={"min_last_played": 0},
        params={"access_token": token},
    )
    return response_answer(Kind.LAST_PLAYED_TIMES, response, key=str(steamid))


async def private_apps(transport: Transport, steamid: int, token: str) -> Answer:
    """
    Fetch the apps an account marked private.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64, which keys the answer.
    :param token: Its access token, which names the account to Steam.
    :return: The answer, keyed by *steamid*.
    """
    response = await call(
        transport,
        "IAccountPrivateAppsService",
        "GetPrivateAppList",
        interval=ACCOUNT_INTERVAL,
        params={"access_token": token},
    )
    return response_answer(Kind.PRIVATE_APPS, response, key=str(steamid))


async def wishlist_categories(transport: Transport, steamid: int, token: str) -> Answer:
    """
    Fetch the categories an account sorts its wishlist into.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64, which keys the answer.
    :param token: Its access token, which names the account to Steam.
    :return: The answer, keyed by *steamid*.
    """
    response = await call(
        transport,
        "IWishlistService",
        "GetWishlistCategories",
        interval=ACCOUNT_INTERVAL,
        params={"access_token": token},
        check=refusal,
    )
    return response_answer(Kind.WISHLIST_CATEGORIES, response, key=str(steamid))


async def wishlist_memberships(
    transport: Transport, steamid: int, token: str, *, language: str, country: str
) -> list[Answer]:
    """
    Fetch the categories of each wishlisted app, which only the sorted wishlist carries.

    :param transport: Sends the requests.
    :param steamid: The account's SteamID64.
    :param token: Its access token.
    :param language: Steam's name for the language of the store items, such as ``english``.
    :param country: The store country of the store items, such as ``BR``.
    :return: One answer per wishlisted app, keyed by its appid, asked in no country: the
        categories don't depend on one.
    """
    # Each item, and when the page that brought it arrived.
    items: dict[int, tuple[dict[str, Any], datetime]] = {}
    reported: set[str] = set()
    # Paged until a page adds nothing, as the notebook did: one page held every item checked.
    while True:
        response = await call(
            transport,
            "IWishlistService",
            "GetWishlistSortedFiltered",
            interval=ACCOUNT_INTERVAL,
            input_json={
                "steamid": str(steamid),
                "context": {"language": language, "country_code": country},
                "start_index": len(items),
                "page_size": MEMBERSHIPS_PAGE,
            },
            params={"access_token": token},
            check=refusal,
        )
        arrived = datetime.now(UTC)
        found = response.json()["response"]
        report_unknown("GetWishlistSortedFiltered", found, {"items"}, reported)
        page: list[dict[str, Any]] = found.get("items", [])
        new = {item["appid"]: (item, arrived) for item in page if item["appid"] not in items}
        if not new:
            break
        items |= new
    return [
        item_answer(
            Kind.WISHLIST_ITEM_CATEGORIES, item, key=str(appid), country="", fetched_at=arrived
        )
        for appid, (item, arrived) in items.items()
    ]


async def games_with_notes(transport: Transport, steamid: int, token: str) -> Answer:
    """
    Fetch the games an account wrote notes about, Steam's and others.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64, which keys the answer.
    :param token: Its access token, which names the account to Steam.
    :return: The answer, keyed by *steamid*.
    """
    response = await call(
        transport,
        "IUserGameNotesService",
        "GetGamesWithNotes",
        interval=ACCOUNT_INTERVAL,
        params={"access_token": token},
        post=True,
    )
    return response_answer(Kind.GAMES_WITH_NOTES, response, key=str(steamid))


def notes_key(game: Mapping[str, object]) -> str | None:
    """
    Name the key a game's notes are archived under.

    :param game: The game as ``GetGamesWithNotes`` lists it.
    :return: Its appid, or ``shortcut-<id>`` for a non-Steam game, which can come with appid 0;
        ``None`` for a game with neither.
    """
    if appid := game.get("appid"):
        return str(appid)
    if shortcut := game.get("shortcutid"):
        return f"shortcut-{shortcut}"
    return None


async def game_notes(transport: Transport, token: str, game: Mapping[str, object]) -> Answer:
    """
    Fetch an account's notes about one game, with their content.

    :param transport: Sends the request.
    :param token: The account's access token, which names the account to Steam.
    :param game: The game as ``GetGamesWithNotes`` lists it: an ``appid``, or a non-Steam
        game's ``shortcutid`` and ``shortcut_name``.
    :return: The answer, keyed by the appid, or ``shortcut-<id>`` for a non-Steam game.
    :raise ValueError: When the game has neither an appid nor a shortcut to ask by.
    """
    if (key := notes_key(game)) is None:
        message = "the game has neither an appid nor a shortcutid to ask its notes by"
        raise ValueError(message)
    # A non-Steam game can come with appid 0, and the list's other fields aren't the method's.
    appid = game.get("appid")
    shortcut = {name: game[name] for name in ("shortcutid", "shortcut_name") if name in game}
    response = await call(
        transport,
        "IUserGameNotesService",
        "GetNotesForGame",
        interval=ACCOUNT_INTERVAL,
        input_json=({"appid": appid} if appid else shortcut) | {"include_content": True},
        params={"access_token": token},
        post=True,
    )
    return response_answer(Kind.GAME_NOTES, response, key=key)


async def achievement_progress(
    transport: Transport,
    steamid: int,
    token: str,
    appids: Sequence[int],
    *,
    language: str,
    reported: MutableSet[str] | None = None,
) -> list[Answer]:
    """
    Fetch how many achievements an account unlocked in each of up to 100 apps.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64.
    :param token: Its access token.
    :param appids: The apps, :data:`ACHIEVEMENTS_BATCH` at most.
    :param language: Steam's name for the language of the answer, such as ``english``.
    :param reported: The envelope's fields logged so far in the run, which gains new ones, so a
        run asking batch after batch logs each once; a set of its own when ``None``.
    :return: One answer per app Steam answered for, keyed by its appid.
    :raise ValueError: When more than :data:`ACHIEVEMENTS_BATCH` apps are asked.
    """
    if len(appids) > ACHIEVEMENTS_BATCH:
        message = f"GetAchievementsProgress takes {ACHIEVEMENTS_BATCH} apps at most"
        raise ValueError(message)
    response = await call(
        transport,
        "IPlayerService",
        "GetAchievementsProgress",
        interval=ACCOUNT_INTERVAL,
        input_json={
            "steamid": str(steamid),
            "language": language,
            "appids": list(appids),
            "include_unvetted_apps": True,
        },
        params={"access_token": token},
        post=True,
    )
    arrived = datetime.now(UTC)
    found = response.json()["response"]
    report_unknown(
        "GetAchievementsProgress",
        found,
        {"achievement_progress"},
        set() if reported is None else reported,
    )
    items: list[dict[str, Any]] = found.get("achievement_progress", [])
    report_left_out("GetAchievementsProgress", appids, [item["appid"] for item in items])
    return [
        item_answer(
            Kind.ACHIEVEMENT_PROGRESS,
            item,
            key=str(item["appid"]),
            country="",
            fetched_at=arrived,
        )
        for item in items
    ]


def _signed_in(response: httpx2.Response) -> str | None:
    """
    Tell a signed-in userdata answer from a refusal, which comes back as a 200 with empty lists.

    :param response: The answer.
    :return: ``None`` when it holds owned apps, else what is wrong with it.
    """
    try:
        body = response.json()
    except ValueError:
        return "not JSON"
    # ponytail: an account that owns no app reads as refused, so can't load its ignored apps.
    if isinstance(body, dict) and body.get("rgOwnedApps"):
        return None
    return "no owned apps: the token was refused"


async def store_userdata(transport: Transport, steamid: int, token: str) -> Answer:
    """
    Fetch what the store knows of an account, its ignored apps among it.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64.
    :param token: Its access token, sent in the login cookie.
    :return: The answer, keyed by *steamid*.
    """
    response = await transport.get(
        f"{STORE}/dynamicstore/userdata/",
        interval=ACCOUNT_INTERVAL,
        headers={"Cookie": f"steamLoginSecure={steamid}%7C%7C{token}"},
        check=_signed_in,
    )
    return response_answer(Kind.STORE_USERDATA, response, key=str(steamid))


def _is_the_accounts(response: httpx2.Response) -> str | None:
    """
    Tell an account's store page from a signed-out one, which lists no tag of the user's.

    :param response: The answer.
    :return: ``None`` when it is the account's, or no page at all, else what is wrong with it.
    """
    if response.is_success and not re.search(r"\bg_AccountID\s*=\s*[1-9]", response.text):
        return SIGNED_OUT
    return None


def _missing(location: str) -> str:
    """
    Tell why the store sent an app's page elsewhere, without the address, which may hold a secret.

    :param location: Where it sent it.
    :return: That the app has none, when it is the store's home, as for an app delisted or unknown
        (checked live 2026-12-17); that the token was refused, when it is a login; else neither.
    """
    if _LOGIN.match(location):
        return SIGNED_OUT
    return "no store page of its own" if _HOME.fullmatch(location) else "sent to another page"


def _own_tags(page: str, appid: int) -> list[object] | None:
    """
    Read the user's own tags out of a store page, which hands them to its tagging script.

    The script's call is ``InitAppTagModal(appid, [the app's tags], [the user's], …)``. The lists
    are read as JSON, since a tag's name can hold what would end one.

    :param page: The page.
    :param appid: The app it should be about.
    :return: The tags, or ``None`` when the page gives none to read.
    """
    script = re.search(rf"\bInitAppTagModal\(\s*{appid}\s*,\s*", page)
    if script is None:
        return None
    decoder = json.JSONDecoder()
    try:
        _, end = decoder.raw_decode(page, script.end())
        comma = re.compile(r"\s*,\s*").match(page, end)
        mine, _ = decoder.raw_decode(page, comma.end() if comma else end)
    except ValueError:
        return None
    return mine if isinstance(mine, list) else None


async def applied_tags(
    transport: Transport, steamid: int, token: str, appid: int, *, language: str
) -> Answer:
    """
    Fetch the tags an account applied to one app, or reported on it, from the app's store page.

    Of the page, which holds tokens and the account's name, the answer keeps those tags alone.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64.
    :param token: Its access token, sent in the login cookie.
    :param appid: The app.
    :param language: Steam's name for the language of the tags' names, such as ``english``.
    :return: The answer, keyed by *appid*.
    :raise RequestFailedError: When the store has no page for the app, or one without its tags,
        as for an app it doesn't sell in the account's country. It is asked once, and counts for
        nothing in the host's failures in a row: the next app's page may well be there.
    """
    url = f"{STORE}/app/{appid}/"
    response = await transport.get(
        url,
        interval=ACCOUNT_INTERVAL,
        params={"l": language},
        headers={"Cookie": f"steamLoginSecure={steamid}%7C%7C{token}"},
        allow=(_ELSEWHERE,),
        check=_is_the_accounts,
    )
    arrived = datetime.now(UTC)
    elsewhere = response.status_code == _ELSEWHERE
    tags = None if elsewhere else _own_tags(response.text, appid)
    if tags is None:
        location = response.headers.get("location", "")
        raise RequestFailedError(
            response.request.method,
            url,
            status=response.status_code,
            reason=_missing(location) if elsewhere else "no tags on the page",
            attempts=1,
        )
    return item_answer(
        Kind.APPLIED_TAGS, {"user_tags": tags}, key=str(appid), country="", fetched_at=arrived
    )
