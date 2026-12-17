"""Tests for what only a signed-in account can read: its library, play times and lists."""

import asyncio
import json
import string
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qs

import httpx2
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from steam_manager.answers import Kind
from steam_manager.steam.account import (
    SIGNED_OUT,
    achievement_progress,
    applied_tags,
    game_notes,
    games_with_notes,
    last_played_times,
    notes_key,
    owned_games,
    private_apps,
    store_userdata,
    wishlist_categories,
    wishlist_memberships,
)
from steam_manager.transport import FAILURE_STREAK_LIMIT, MAX_RETRIES, RequestFailedError
from tests._fakes import FakeClock, recorder, transport_for
from tests.steam_manager._steam import Item, store_page
from tests.steam_manager._tokens import fake_token

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from steam_manager.answers import Answer
    from steam_manager.transport import Transport

FIXTURES: Final = Path(__file__).parents[2] / "fixtures" / "steam" / "account"
GABEN: Final = 76561197960287930
"""A public SteamID64, the one every fixture is sanitized to."""
TOKEN: Final = fake_token(GABEN, datetime(2030, 1, 1, tzinfo=UTC))
"""Stands in for an access token."""


def fixture(name: str) -> object:
    """
    Read a recorded answer.

    :param name: The fixture's name, without ``.json``.
    :return: Its JSON.
    """
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


def sent_input(request: httpx2.Request) -> dict[str, object]:
    """
    Read the ``input_json`` a request carried, in its query string or its form body.

    :param request: The request.
    :return: The input.
    """
    fields = dict(request.url.params) | {
        key: values[0] for key, values in parse_qs(request.content.decode()).items()
    }
    found: dict[str, object] = json.loads(fields["input_json"])
    return found


type Fetch = Callable[[Transport], Awaitable[object]]
"""One endpoint's function, its arguments filled in."""

WEB_API_FETCHES: Final[dict[str, tuple[Fetch, str]]] = {
    "owned_games": (
        lambda transport: owned_games(transport, GABEN, TOKEN, language="english"),
        "/IPlayerService/GetOwnedGames/v1/",
    ),
    "last_played_times": (
        lambda transport: last_played_times(transport, GABEN, TOKEN),
        "/IPlayerService/ClientGetLastPlayedTimes/v1/",
    ),
    "private_apps": (
        lambda transport: private_apps(transport, GABEN, TOKEN),
        "/IAccountPrivateAppsService/GetPrivateAppList/v1/",
    ),
    "wishlist_categories": (
        lambda transport: wishlist_categories(transport, GABEN, TOKEN),
        "/IWishlistService/GetWishlistCategories/v1/",
    ),
    "wishlist_memberships": (
        lambda transport: wishlist_memberships(
            transport, GABEN, TOKEN, language="english", country="BR"
        ),
        "/IWishlistService/GetWishlistSortedFiltered/v1/",
    ),
    "games_with_notes": (
        lambda transport: games_with_notes(transport, GABEN, TOKEN),
        "/IUserGameNotesService/GetGamesWithNotes/v1/",
    ),
    "game_notes": (
        lambda transport: game_notes(transport, TOKEN, {"appid": 620}),
        "/IUserGameNotesService/GetNotesForGame/v1/",
    ),
    "achievement_progress": (
        lambda transport: achievement_progress(
            transport, GABEN, TOKEN, [620, 570], language="english"
        ),
        "/IPlayerService/GetAchievementsProgress/v1/",
    ),
}
"""Every Web API method a signed-in account reads, with its path."""
POSTED: Final = ("games_with_notes", "game_notes", "achievement_progress")
"""The methods that answer nothing but a POST."""


@pytest.mark.parametrize("name", WEB_API_FETCHES)
def test_each_endpoint_sends_the_token_as_access_token(name: str) -> None:
    """The access token travels as the ``access_token`` parameter, never in the path."""
    fetch, path = WEB_API_FETCHES[name]
    handler, requests = recorder(json={"response": {}})

    asyncio.run(fetch(transport_for(handler, FakeClock())))

    assert requests[0].url.path == path
    assert requests[0].url.params["access_token"] == TOKEN
    assert TOKEN not in requests[0].url.path


@pytest.mark.parametrize("name", WEB_API_FETCHES)
def test_post_methods_are_posted(name: str) -> None:
    """GetGamesWithNotes, GetNotesForGame and GetAchievementsProgress answer only a POST."""
    fetch, _ = WEB_API_FETCHES[name]
    handler, requests = recorder(json={"response": {}})

    asyncio.run(fetch(transport_for(handler, FakeClock())))

    assert requests[0].method == ("POST" if name in POSTED else "GET")


def test_owned_games_asks_for_every_game_the_account_has() -> None:
    """App info, every free game, played or not, family licences, and unvetted apps too."""
    handler, requests = recorder(json=fixture("owned_games"))

    answer = asyncio.run(
        owned_games(transport_for(handler, FakeClock()), GABEN, TOKEN, language="english")
    )

    sent = sent_input(requests[0])
    assert sent.pop("skip_unvetted_apps") is False
    flags = (
        "include_appinfo",
        "include_extended_appinfo",
        "include_played_free_games",
        "include_free_sub",
        "include_family_licenses",
        "include_all_free_games",
    )
    assert sent == {"steamid": str(GABEN), "language": "english"} | dict.fromkeys(flags, True)
    assert (answer.kind, answer.key, answer.country) == (Kind.OWNED_GAMES, str(GABEN), "")


@pytest.mark.parametrize(
    ("fetch", "kind", "sent"),
    [
        (
            lambda transport: last_played_times(transport, GABEN, TOKEN),
            Kind.LAST_PLAYED_TIMES,
            {"min_last_played": 0},
        ),
        (lambda transport: private_apps(transport, GABEN, TOKEN), Kind.PRIVATE_APPS, None),
        (
            lambda transport: wishlist_categories(transport, GABEN, TOKEN),
            Kind.WISHLIST_CATEGORIES,
            None,
        ),
        (
            lambda transport: games_with_notes(transport, GABEN, TOKEN),
            Kind.GAMES_WITH_NOTES,
            None,
        ),
    ],
)
def test_an_account_list_is_keyed_by_steamid(
    fetch: Callable[[Transport], Awaitable[Answer]], kind: Kind, sent: object
) -> None:
    """Each one-request list is the account's, whatever input it needs."""
    handler, requests = recorder(json={"response": {}})

    answer = asyncio.run(fetch(transport_for(handler, FakeClock())))

    assert (answer.kind, answer.key, answer.country) == (kind, str(GABEN), "")
    assert (sent_input(requests[0]) if sent is not None else None) == sent


SHORTCUT: Final = {"shortcutid": 3000000001, "shortcut_name": "A non-Steam game"}
"""A non-Steam game, as ``GetNotesForGame`` asks for one."""


@pytest.mark.parametrize(
    ("game", "sent", "key"),
    [
        ({"appid": 620, "last_modified": 1700000000, "note_count": 1}, {"appid": 620}, "620"),
        (SHORTCUT, SHORTCUT, "shortcut-3000000001"),
        ({"appid": 0, **SHORTCUT, "note_count": 1}, SHORTCUT, "shortcut-3000000001"),
    ],
    ids=["steam", "shortcut", "shortcut-with-appid-0"],
)
def test_game_notes_are_keyed_by_appid_or_shortcut(
    game: dict[str, object], sent: dict[str, object], key: str
) -> None:
    """
    A game is asked by the fields ``GetNotesForGame`` takes, whatever the list sent with it.

    A Steam game's notes are keyed by its appid, a non-Steam game's by its shortcut, as the
    loader reads them.
    """
    handler, requests = recorder(json=fixture("game_notes"))

    answer = asyncio.run(game_notes(transport_for(handler, FakeClock()), TOKEN, game))

    assert sent_input(requests[0]) == sent | {"include_content": True}
    assert (answer.kind, answer.key, answer.country) == (Kind.GAME_NOTES, key, "")


@pytest.mark.parametrize(
    "game", [{"appid": 0, "note_count": 1}, {"appid": 0, "shortcutid": 0}], ids=["none", "zero"]
)
def test_notes_key_of_an_entry_without_an_id_is_none(game: dict[str, object]) -> None:
    """A game with neither an appid nor a shortcut id, missing or 0, has no key to fetch by."""
    assert notes_key(game) is None


def test_notes_of_a_game_without_an_id_are_refused() -> None:
    """Notes can't be asked for a game with neither an appid nor a shortcut."""
    handler, requests = recorder(json=fixture("game_notes"))

    with pytest.raises(ValueError, match="neither an appid nor a shortcutid"):
        asyncio.run(game_notes(transport_for(handler, FakeClock()), TOKEN, {"appid": 0}))

    assert not requests


def test_achievement_progress_is_archived_one_answer_per_app() -> None:
    """One request asks for many apps; each app's progress is its own answer."""
    handler, requests = recorder(json=fixture("achievement_progress"))

    found = asyncio.run(
        achievement_progress(
            transport_for(handler, FakeClock()), GABEN, TOKEN, [620, 570], language="english"
        )
    )

    assert sent_input(requests[0]) == {
        "steamid": str(GABEN),
        "language": "english",
        "appids": [620, 570],
        "include_unvetted_apps": True,
    }
    assert [(answer.kind, answer.key, answer.country) for answer in found] == [
        (Kind.ACHIEVEMENT_PROGRESS, "620", ""),
        (Kind.ACHIEVEMENT_PROGRESS, "570", ""),
    ]
    items = fixture("achievement_progress")["response"]["achievement_progress"]  # type: ignore[index]  # ty: ignore[not-subscriptable]  # the fixture's shape is known
    assert [json.loads(answer.body) for answer in found] == items


def test_a_field_beside_the_memberships_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    """Only the items are archived, so a field Steam adds around them is logged."""
    handler, _ = recorder(json={"response": {"items": [{"appid": 620}], "next_index": 1}})

    asyncio.run(
        wishlist_memberships(
            transport_for(handler, FakeClock()), GABEN, TOKEN, language="english", country="BR"
        )
    )

    reports = [record.getMessage() for record in caplog.records]
    assert reports == ["GetWishlistSortedFiltered sent fields nothing stores: next_index"]


def test_a_field_beside_the_achievements_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    """Only each app's progress is archived, so a field Steam adds around it is logged."""
    found = {"achievement_progress": [{"appid": 620}], "new_field": 1}
    handler, _ = recorder(json={"response": found})

    asyncio.run(
        achievement_progress(
            transport_for(handler, FakeClock()), GABEN, TOKEN, [620], language="english"
        )
    )

    assert "GetAchievementsProgress sent fields nothing stores: new_field" in caplog.text


def test_a_field_beside_the_achievements_is_reported_once_per_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A run asks a batch after another; sharing what it reported logs a new field once."""
    found = {"achievement_progress": [{"appid": 620}], "new_field": 1}
    handler, _ = recorder(json={"response": found})
    transport = transport_for(handler, FakeClock())
    reported: set[str] = set()

    async def two_batches() -> None:
        for appid in (620, 570):
            await achievement_progress(
                transport, GABEN, TOKEN, [appid], language="english", reported=reported
            )

    asyncio.run(two_batches())

    assert caplog.text.count("new_field") == 1


def test_achievement_progress_names_left_out_apps(caplog: pytest.LogCaptureFixture) -> None:
    """An app asked that the answer left out is named, as a full entry's batch names its own."""
    handler, _ = recorder(json={"response": {"achievement_progress": [{"appid": 620}]}})

    asyncio.run(
        achievement_progress(
            transport_for(handler, FakeClock()), GABEN, TOKEN, [620, 570], language="english"
        )
    )

    assert "GetAchievementsProgress left out 1 of 2 apps asked: 570" in caplog.text


def test_more_than_100_apps_in_one_achievement_request_is_refused() -> None:
    """GetAchievementsProgress takes 100 apps at most, so more is the caller's mistake."""
    handler, requests = recorder(json=fixture("achievement_progress"))

    with pytest.raises(ValueError, match="100"):
        asyncio.run(
            achievement_progress(
                transport_for(handler, FakeClock()),
                GABEN,
                TOKEN,
                range(101),
                language="english",
            )
        )

    assert not requests


def test_memberships_are_archived_one_answer_per_item() -> None:
    """Each wishlisted app's categories are their own answer, asked until a page adds nothing."""
    handler, requests = recorder(json=fixture("wishlist_sorted_filtered"))

    found = asyncio.run(
        wishlist_memberships(
            transport_for(handler, FakeClock()), GABEN, TOKEN, language="english", country="BR"
        )
    )

    assert [sent_input(request) for request in requests] == [
        {
            "steamid": str(GABEN),
            "context": {"language": "english", "country_code": "BR"},
            "start_index": start,
            "page_size": 1000,
        }
        for start in (0, 3)
    ]
    assert [(answer.kind, answer.key, answer.country) for answer in found] == [
        (Kind.WISHLIST_ITEM_CATEGORIES, appid, "") for appid in ("620", "400", "70")
    ]
    items = fixture("wishlist_sorted_filtered")["response"]["items"]  # type: ignore[index]  # ty: ignore[not-subscriptable]  # the fixture's shape is known
    assert [json.loads(answer.body) for answer in found] == items


def test_userdata_sends_the_login_cookie() -> None:
    """The store's userdata reads the access token from the login cookie, not the URL."""
    handler, requests = recorder(json=fixture("store_userdata"))

    answer = asyncio.run(store_userdata(transport_for(handler, FakeClock()), GABEN, TOKEN))

    assert str(requests[0].url) == "https://store.steampowered.com/dynamicstore/userdata/"
    assert requests[0].headers["Cookie"] == f"steamLoginSecure={GABEN}%7C%7C{TOKEN}"
    assert (answer.kind, answer.key, answer.country) == (Kind.STORE_USERDATA, str(GABEN), "")


def refused(request: httpx2.Request) -> httpx2.Response:
    """
    Answer as Steam answers a token it refuses.

    :param request: The request.
    :return: The Web API's 401 page, or the store's userdata with every list empty.
    """
    if request.url.host == "store.steampowered.com":
        return httpx2.Response(
            200, content=(FIXTURES / "store_userdata_refused.json").read_bytes()
        )
    return httpx2.Response(401, html="<html><head><title>401 Unauthorized</title></head></html>")


@pytest.mark.parametrize(
    "fetch",
    [
        lambda transport: owned_games(transport, GABEN, TOKEN, language="english"),
        lambda transport: store_userdata(transport, GABEN, TOKEN),
    ],
    ids=["web api", "userdata"],
)
def test_an_answer_to_a_refused_token_is_a_failure(fetch: Fetch) -> None:
    """A refused token is never read as an empty library or an empty ignored list."""
    with pytest.raises(RequestFailedError):
        asyncio.run(fetch(transport_for(refused, FakeClock())))


def test_a_userdata_page_that_isnt_json_is_a_failure() -> None:
    """The store answers some failures with a page, which is no userdata."""
    handler, _ = recorder(text="<html>Steam is down</html>")

    with pytest.raises(RequestFailedError, match="not JSON"):
        asyncio.run(store_userdata(transport_for(handler, FakeClock()), GABEN, TOKEN))


MINE: Final[list[Item]] = [
    {"tagid": 1664, "name": "Puzzle", "browseable": True, "is_reported": False},
    {"tagid": 99, "name": 'Odd "], [" name/', "browseable": False, "is_reported": True},
]
"""The user's own tags as a store page lists them, one with what would end a list in its name."""


def test_applied_tags_come_from_the_signed_in_store_page() -> None:
    """Only the user's own tags are archived, not the app's, nor the token the page holds too."""
    shown: list[Item] = [{"tagid": 19, "name": "Action ], [", "count": 7, "browseable": True}]
    handler, requests = recorder(text=store_page(620, MINE, shown=shown, token=TOKEN))

    answer = asyncio.run(
        applied_tags(transport_for(handler, FakeClock()), GABEN, TOKEN, 620, language="brazilian")
    )

    assert str(requests[0].url) == "https://store.steampowered.com/app/620/?l=brazilian"
    assert requests[0].headers["Cookie"] == f"steamLoginSecure={GABEN}%7C%7C{TOKEN}"
    assert (answer.kind, answer.key, answer.country) == (Kind.APPLIED_TAGS, "620", "")
    assert json.loads(answer.body) == {"user_tags": MINE}


def test_a_signed_out_page_is_no_empty_list() -> None:
    """A page that isn't the account's lists no tag of the user's: a failure, tried again."""
    handler, requests = recorder(text=store_page(620, [], signed_in=False))

    with pytest.raises(RequestFailedError, match="signed out"):
        asyncio.run(
            applied_tags(
                transport_for(handler, FakeClock()), GABEN, TOKEN, 620, language="english"
            )
        )

    assert len(requests) == MAX_RETRIES + 1


@pytest.mark.parametrize(
    "page",
    [
        "<script>g_AccountID = 22202;</script>",
        store_page(400, MINE),
        store_page(620, MINE).partition("is_reported")[0],
        store_page(620, []).replace("[]", "null"),
    ],
    ids=["no call", "another app's", "cut short", "no list"],
)
def test_a_page_without_the_apps_tags_is_a_failure(page: str) -> None:
    """A page that gives no tags to read is told by its app's address, and asked once."""
    handler, requests = recorder(text=page)

    with pytest.raises(RequestFailedError, match=r"/app/620/ failed: no tags on the page"):
        asyncio.run(
            applied_tags(
                transport_for(handler, FakeClock()), GABEN, TOKEN, 620, language="english"
            )
        )

    assert len(requests) == 1


def test_apps_without_a_store_page_dont_stop_the_store() -> None:
    """Steam sends a delisted app's page home: each fails alone, however many come in a row."""
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(302, headers={"Location": "https://store.steampowered.com/"})

    transport = transport_for(handler, FakeClock())

    async def ask_each() -> None:
        for appid in range(1, FAILURE_STREAK_LIMIT + 2):
            with pytest.raises(RequestFailedError, match="no store page"):
                await applied_tags(transport, GABEN, TOKEN, appid, language="english")

    asyncio.run(ask_each())

    assert len(requests) == FAILURE_STREAK_LIMIT + 1


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        ("https://login.steampowered.com/jwt/refresh?redir=app%2F620", SIGNED_OUT),
        ("https://store.steampowered.com/login/?redir=app%2F620", SIGNED_OUT),
        ("/login/", SIGNED_OUT),
        ("https://store.steampowered.com/agecheck/app/620/", "sent to another page"),
        ("https://store.steampowered.com/app/400/Portal/", "sent to another page"),
        (None, "sent to another page"),
    ],
)
def test_a_page_sent_elsewhere_isnt_called_missing(location: str | None, reason: str) -> None:
    """Only the store's home stands for no page: a login refuses the token, which ends a step."""
    headers = {} if location is None else {"Location": location}
    transport = transport_for(lambda _: httpx2.Response(302, headers=headers), FakeClock())

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(applied_tags(transport, GABEN, TOKEN, 620, language="english"))

    assert caught.value.reason == reason
    assert "redir" not in str(caught.value)


SECRETS: Final = st.text(
    alphabet=string.ascii_letters + string.digits + string.punctuation, min_size=16
).map(lambda text: f"secret-{text}")
"""Stand-ins for a token, which no message can contain by chance."""


@settings(deadline=None)
@given(token=SECRETS)
def test_no_token_in_a_failure(token: str) -> None:
    """A refused token's failure, on either host, never shows the token."""
    for fetch in (
        owned_games(transport_for(refused, FakeClock()), GABEN, token, language="english"),
        store_userdata(transport_for(refused, FakeClock()), GABEN, token),
        applied_tags(transport_for(refused, FakeClock()), GABEN, token, 620, language="english"),
    ):
        with pytest.raises(RequestFailedError) as caught:
            asyncio.run(fetch)

        assert token not in str(caught.value) + repr(caught.value)
