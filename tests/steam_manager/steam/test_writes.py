"""Tests for the requests that change the signed-in account's lists on Steam."""

import asyncio
import json
import string
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qs

import httpx2
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from steam_manager.steam.writes import (
    IgnoreReason,
    Sorted,
    StoreLogin,
    TagVote,
    WriteRefusedError,
    add_to_wishlist,
    follow,
    ignore,
    notify_category,
    remove_from_wishlist,
    rename_category,
    reorder_wishlist,
    sort_in_category,
    vote_tag,
)
from steam_manager.transport import RequestFailedError
from tests._fakes import FakeClock, transport_for

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from steam_manager.transport import Transport

GABEN: Final = 76561197960287930
"""A public SteamID64."""
APPID: Final = 620
"""The app every test writes about."""
LOGIN: Final = StoreLogin(GABEN, "secret-token", "secret-session")
"""Stands in for a login to the store."""
WISHLIST: Final = "https://api.steampowered.com/IWishlistService"
"""Where the wishlist's writes go."""
FOLLOW: Final = "https://store.steampowered.com/explore/followgame/"
"""Where following goes."""
IGNORE: Final = "https://store.steampowered.com/recommended/ignorerecommendation/"
"""Where ignoring goes."""
RANK: Final = "https://store.steampowered.com/wishlist/action"
"""Where ranking the wishlist goes."""
TAG: Final = "https://store.steampowered.com/tagdata/tagapp"
"""Where applying, reporting and withdrawing a tag go."""

type Send = Callable[[Transport, StoreLogin], Awaitable[object]]
"""One write about :data:`APPID`, given what sends it and the login."""

SENDS: Final[dict[str, Send]] = {
    "add": lambda transport, login: add_to_wishlist(transport, login.token, APPID),
    "remove": lambda transport, login: remove_from_wishlist(transport, login.token, APPID),
    "follow": lambda transport, login: follow(transport, login, APPID, on=True),
    "unfollow": lambda transport, login: follow(transport, login, APPID, on=False),
    "ignore": lambda transport, login: ignore(
        transport, login, APPID, IgnoreReason.NOT_INTERESTED
    ),
    "unignore": lambda transport, login: ignore(transport, login, APPID, None),
    "rank": lambda transport, login: reorder_wishlist(transport, login, {APPID: 1, 400: 2}),
    "put in": lambda transport, login: sort_in_category(
        transport, login.token, [APPID, 400], 100001, remove=False
    ),
    "create": lambda transport, login: sort_in_category(
        transport, login.token, [APPID], "Co-op", remove=False
    ),
    "take out": lambda transport, login: sort_in_category(
        transport, login.token, [APPID], 100001, remove=True
    ),
    "rename": lambda transport, login: rename_category(transport, login.token, 100001, "Duo"),
    "notify": lambda transport, login: notify_category(transport, login.token, 100001, on=True),
    "apply": lambda transport, login: vote_tag(
        transport, login, APPID, "Puzzle", tagid=1664, vote=TagVote.APPLIED
    ),
    "apply a new one": lambda transport, login: vote_tag(
        transport, login, APPID, "Portals & cake", tagid=None, vote=TagVote.APPLIED
    ),
    "report": lambda transport, login: vote_tag(
        transport, login, APPID, "Puzzle", tagid=1664, vote=TagVote.REPORTED
    ),
    "withdraw": lambda transport, login: vote_tag(
        transport, login, APPID, "Puzzle", tagid=1664, vote=None
    ),
}
"""Every write."""


def sent(send: Send, answered: httpx2.Response, login: StoreLogin = LOGIN) -> httpx2.Request:
    """
    Send one write, Steam answering it.

    :param send: The write.
    :param answered: Steam's answer.
    :param login: The login.
    :return: The request, when it was the only one.
    """
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return answered

    asyncio.run(send(transport_for(handler, FakeClock()), login))
    assert len(requests) == 1
    return requests[0]


def form(request: httpx2.Request) -> dict[str, str]:
    """
    Read a request's form.

    :param request: The request.
    :return: Each field's value.
    """
    return {name: values[0] for name, values in parse_qs(request.content.decode()).items()}


def wishlist_answer(eresult: str) -> httpx2.Response:
    """
    Answer as the wishlist's writes do, recorded live on 2026-12-15.

    :param eresult: The ``x-eresult`` header.
    :return: The answer.
    """
    body = {"response": {"wishlist_count": 3082} if eresult == "1" else {}}
    return httpx2.Response(200, json=body, headers={"x-eresult": eresult})


@pytest.mark.parametrize(
    ("name", "method"), [("add", "AddToWishlist"), ("remove", "RemoveFromWishlist")]
)
def test_a_wishlist_write_posts_the_appid_with_the_token(name: str, method: str) -> None:
    """The app goes in the form, and the token names the account in the query string."""
    request = sent(SENDS[name], wishlist_answer("1"))

    assert request.method == "POST"
    assert str(request.url.copy_with(query=None)) == f"{WISHLIST}/{method}/v1/"
    assert dict(request.url.params) == {"access_token": "secret-token"}
    assert json.loads(form(request)["input_json"]) == {"appid": APPID}


def sorted_answer(**apps: list[int] | None) -> httpx2.Response:
    r"""
    Answer as Steam does to apps put in a category, recorded live on 2026-12-16.

    :param \*\*apps: The lists it sends, ``appids_updated`` and ``appids_failed``: none when empty.
    :return: The answer.
    """
    category = {
        "categoryid": "100001",
        "name": "Co-op",
        "item_count": 2,
        "notification_opt_in": False,
    }
    body = {"response": {"category": category, **apps}}
    return httpx2.Response(200, json=body, headers={"x-eresult": "1"})


@pytest.mark.parametrize(
    ("name", "method", "asked"),
    [
        (
            "put in",
            "SetWishlistItemCategoryBulk",
            {"appids": [APPID, 400], "categoryid": "100001", "remove": False},
        ),
        (
            "create",
            "SetWishlistItemCategoryBulk",
            {"appids": [APPID], "category_name": "Co-op", "remove": False},
        ),
        (
            "take out",
            "SetWishlistItemCategoryBulk",
            {"appids": [APPID], "categoryid": "100001", "remove": True},
        ),
        ("rename", "RenameWishlistCategory", {"categoryid": "100001", "name": "Duo"}),
        (
            "notify",
            "SetWishlistCategoryNotifications",
            {"categories": [{"categoryid": "100001", "notification_opt_in": True}]},
        ),
    ],
)
def test_a_category_write_posts_its_input_with_the_token(
    name: str, method: str, asked: dict[str, object]
) -> None:
    """A category goes by its id, as text, and only one to create by its name."""
    request = sent(SENDS[name], sorted_answer())

    assert request.method == "POST"
    assert str(request.url.copy_with(query=None)) == f"{WISHLIST}/{method}/v1/"
    assert dict(request.url.params) == {"access_token": "secret-token"}
    assert json.loads(form(request)["input_json"]) == asked


@pytest.mark.parametrize(
    ("lists", "failed"),
    [
        ({"appids_updated": [APPID, 400]}, set()),
        ({"appids_updated": [400], "appids_failed": [APPID]}, {APPID}),
        ({}, set()),  # a repeat: the apps were so already
        ({"appids_updated": [APPID, 400], "appids_failed": None}, set()),
    ],
)
def test_sorting_tells_the_category_and_the_apps_steam_passed_over(
    lists: dict[str, list[int] | None], failed: set[int]
) -> None:
    """The answer gives the id of a category just created, and the apps it didn't take."""

    async def put_in() -> Sorted:
        transport = transport_for(lambda _: sorted_answer(**lists), FakeClock())
        return await sort_in_category(
            transport, "secret-token", [APPID, 400], "Co-op", remove=False
        )

    assert asyncio.run(put_in()) == Sorted(100001, frozenset(failed))


@pytest.mark.parametrize(("name", "tries"), [("create", 1), ("put in", 6)])
def test_a_category_is_created_by_one_request_alone(name: str, tries: int) -> None:
    """A lost answer asked again by name could create it twice, and Steam can't delete one."""
    requests: list[httpx2.Request] = []

    def lost(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        message = "no answer"
        raise httpx2.ReadTimeout(message, request=request)

    async def send_both() -> None:
        transport = transport_for(lost, FakeClock())
        with pytest.raises(RequestFailedError):
            await SENDS[name](transport, LOGIN)
        with pytest.raises(RequestFailedError):  # the next request is retried as ever
            await SENDS["rename"](transport, LOGIN)

    asyncio.run(send_both())

    assert len(requests) == tries + 6


@pytest.mark.parametrize("category", [None, {}, {"categoryid": None}, {"categoryid": "x"}])
def test_a_category_answered_without_its_id_is_a_refusal(category: object) -> None:
    """Steam said yes about nothing that can be named, so the apps are told as failed."""
    answer = httpx2.Response(
        200, json={"response": {"category": category}}, headers={"x-eresult": "1"}
    )

    with pytest.raises(WriteRefusedError, match=r"no category in the answer$"):
        sent(SENDS["create"], answer)


@pytest.mark.parametrize(
    ("name", "answered", "said"),
    [
        ("put in", wishlist_answer("8"), "refused category 100001: EResult 8"),
        ("create", wishlist_answer("84"), "refused category Co-op: EResult 84"),
        ("take out", wishlist_answer("1"), "refused category 100001: no category in the answer"),
        ("rename", wishlist_answer("15"), "refused category 100001: EResult 15"),
        ("notify", wishlist_answer("15"), "refused category 100001: EResult 15"),
    ],
)
def test_a_refused_category_write_names_the_category(
    name: str, answered: httpx2.Response, said: str
) -> None:
    """The refusal is about the category, so its message names it and no app."""
    with pytest.raises(WriteRefusedError) as caught:
        sent(SENDS[name], answered)

    assert str(caught.value).startswith(f"{WISHLIST}/")
    assert str(caught.value).endswith(said)
    assert said.endswith(caught.value.reason)


@pytest.mark.parametrize(
    ("name", "url", "fields"),
    [
        ("follow", FOLLOW, {}),
        ("unfollow", FOLLOW, {"unfollow": "1"}),
        ("ignore", IGNORE, {"remove": "0", "ignore_reason": "0"}),
        ("unignore", IGNORE, {"remove": "1", "ignore_reason": "0"}),
        ("apply", TAG, {"tag": "Puzzle", "tagid": "1664"}),
        ("apply a new one", TAG, {"tag": "Portals & cake"}),
        ("report", TAG, {"tag": "Puzzle", "tagid": "1664", "reporttype": "2"}),
        ("withdraw", TAG, {"tag": "Puzzle", "tagid": "1664", "withdraw": "1"}),
    ],
)
def test_a_store_write_sends_the_session_as_cookie_and_field(
    name: str, url: str, fields: dict[str, str]
) -> None:
    """The store takes a change only when the form repeats the session its cookie names."""
    bodies = {FOLLOW: True, IGNORE: {"success": True}, TAG: {"tagid": 1664, "name": "Puzzle"}}

    request = sent(SENDS[name], httpx2.Response(200, json=bodies[url]))

    assert (request.method, str(request.url)) == ("POST", url)
    assert request.headers["Cookie"] == (
        f"steamLoginSecure={GABEN}%7C%7Csecret-token; sessionid=secret-session"
    )
    assert form(request) == {"sessionid": "secret-session", "appid": str(APPID)} | fields


@pytest.mark.parametrize("tagid", [99, "99"], ids=["number", "text"])
def test_a_new_tags_id_comes_with_the_answer(tagid: object) -> None:
    """Steam names the tag it took, which the next apps are sent with."""
    answer = httpx2.Response(200, json={"tagid": tagid, "name": "Portals & cake"})

    async def apply() -> int:
        return await vote_tag(
            transport_for(lambda _: answer, FakeClock()),
            LOGIN,
            APPID,
            "Portals & cake",
            tagid=None,
            vote=TagVote.APPLIED,
        )

    assert asyncio.run(apply()) == 99


def test_ignore_sends_the_reason() -> None:
    """An app the user owns elsewhere is ignored for that reason, number 2."""

    async def owned_elsewhere(transport: Transport, login: StoreLogin) -> None:
        await ignore(transport, login, APPID, IgnoreReason.OWNED_ELSEWHERE)

    request = sent(owned_elsewhere, httpx2.Response(200, json={"success": True}))

    assert form(request)["ignore_reason"] == "2"


def test_a_ranking_posts_every_app_as_the_stores_page_does() -> None:
    """One request holds the whole order, marked as the page's own action, the login as cookie."""
    request = sent(SENDS["rank"], httpx2.Response(200, json={"data": {"result": 1}}))

    assert (request.method, str(request.url)) == ("POST", RANK)
    assert request.headers["Content-Type"] == "application/json; charset=utf-8"
    assert request.headers["x-valve-request-type"] == "mutationAction"
    assert request.headers["Cookie"].startswith(f"steamLoginSecure={GABEN}%7C%7Csecret-token;")
    assert json.loads(request.content) == {
        "m": "Reorder",
        "mp": [[{"appid": APPID, "priority": 1}, {"appid": 400, "priority": 2}]],
    }


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"data": {"result": 15}}, "EResult 15"),  # recorded live without the login, 2026-12-16
        ({"data": {}}, "EResult None"),
        ({"data": None}, "EResult None"),
        ([], "EResult None"),
    ],
)
def test_a_refused_ranking_names_no_app(answer: object, reason: str) -> None:
    """Steam takes or refuses an order whole, so the refusal names the endpoint and no app."""
    with pytest.raises(WriteRefusedError) as caught:
        sent(SENDS["rank"], httpx2.Response(200, json=answer))

    assert caught.value.reason == reason
    assert str(caught.value) == f"{RANK} refused the order: {reason}"


def test_writes_are_a_second_apart() -> None:
    """Each write leaves the pause every signed-in request does."""
    clock = FakeClock()
    transport = transport_for(lambda _: httpx2.Response(200, json=True), clock)

    async def twice() -> None:
        await follow(transport, LOGIN, APPID, on=True)
        await follow(transport, LOGIN, 570, on=True)

    asyncio.run(twice())

    assert clock.sleeps == [1.0]


REFUSALS: Final[dict[str, tuple[str, Callable[[], httpx2.Response], str]]] = {
    "add, already on it": ("add", lambda: wishlist_answer("2"), "already on it"),
    "remove, already off it": ("remove", lambda: wishlist_answer("42"), "already off it"),
    "add, no such app": ("add", lambda: wishlist_answer("8"), "no such app"),
    "add, too many": ("add", lambda: wishlist_answer("84"), "EResult 84"),
    "add, no header": ("add", lambda: httpx2.Response(200, json={"response": {}}), "EResult None"),
    "follow, already followed": (
        "follow",
        lambda: httpx2.Response(500, json=False),
        "nothing changed",
    ),
    "follow, no such app": ("follow", lambda: httpx2.Response(404, text="null"), "no such app"),
    "ignore": (
        "ignore",
        lambda: httpx2.Response(200, json={"success": False}),
        "no reason given",
    ),
    "unignore, not the object asked for": (
        "unignore",
        lambda: httpx2.Response(200, json=[]),
        "no reason given",
    ),
    # Recorded live on 2026-12-16, before Steam took any.
    "apply, denied": ("apply", lambda: httpx2.Response(500, json="15"), "EResult 15"),
    "withdraw, denied": ("withdraw", lambda: httpx2.Response(500, json=15), "EResult 15"),
    "report, no tag": ("report", lambda: httpx2.Response(200, json={}), "no tag in the answer"),
    "apply, tag 0": (
        "apply a new one",
        lambda: httpx2.Response(200, json={"tagid": 0}),
        "no tag in the answer",
    ),
    "apply, not an object": (
        "apply",
        lambda: httpx2.Response(200, json=False),
        "no tag in the answer",
    ),
    "apply, another tag": (
        "apply",
        lambda: httpx2.Response(200, json={"tagid": 19, "name": "Action"}),
        "it took another tag",
    ),
}
"""Each refusal Steam gave, or could, with the write that meets it and the reason told."""


@pytest.mark.parametrize("case", REFUSALS)
def test_a_refusal_is_told_at_once(case: str) -> None:
    """Steam's refusal of one app is an answer, so it isn't retried, and it names the app."""
    name, answered, reason = REFUSALS[case]

    with pytest.raises(WriteRefusedError) as caught:
        sent(SENDS[name], answered())

    assert caught.value.reason == reason
    assert str(caught.value).startswith("https://")
    assert str(caught.value).endswith(f" refused app {APPID}: {reason}")


@pytest.mark.parametrize(
    ("name", "status", "attempts"),
    [
        ("add", 401, 1),
        ("follow", 401, 1),
        ("ignore", 400, 1),
        ("follow", 500, 6),
        ("rank", 302, 1),
        ("rank", 500, 6),
        ("apply", 500, 6),
    ],
)
def test_a_refused_login_or_an_outage_is_a_failed_request(
    name: str, status: int, attempts: int
) -> None:
    """Only an answer about the app is a refusal: a page in its place is retried as an outage."""
    html = httpx2.Response(status, text="<html></html>")

    with pytest.raises(RequestFailedError, match=f"after {attempts} attempt"):
        sent(SENDS[name], html)


@pytest.mark.parametrize("body", [{"success": False}, None, True, "try later", -1])
def test_a_tag_writes_500_without_a_result_is_an_outage(body: object) -> None:
    """Only Steam's number for a refusal makes a 500 an answer; anything else is tried again."""
    with pytest.raises(RequestFailedError, match="after 6 attempts"):
        sent(SENDS["apply"], httpx2.Response(500, json=body))


def test_a_new_login_draws_its_session() -> None:
    """Two runs don't share a session, and a login's text shows neither secret."""
    one, other = StoreLogin.new(GABEN, "secret-token"), StoreLogin.new(GABEN, "secret-token")

    assert one.sessionid != other.sessionid
    assert repr(one) == f"StoreLogin(steamid={GABEN})"


SECRETS: Final = st.text(alphabet=string.ascii_letters + string.digits, min_size=16).map(
    lambda text: f"secret-{text}"
)
"""Stand-ins for a token or a session, which no message can contain by chance."""


@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(token=SECRETS, sessionid=SECRETS)
def test_no_write_error_names_the_token_or_session(
    caplog: pytest.LogCaptureFixture, token: str, sessionid: str
) -> None:
    """No refusal, failure or log line of any write shows what signs it in."""
    caplog.set_level("DEBUG")
    login = StoreLogin(GABEN, token, sessionid)
    for send in SENDS.values():
        for answered in (
            httpx2.Response(200, json={"response": {}, "success": False}),
            httpx2.Response(403, text=f"{token} {sessionid}"),
            httpx2.Response(500, text="<html></html>"),
        ):
            with pytest.raises((WriteRefusedError, RequestFailedError)) as caught:
                sent(send, answered, login)
            shown = str(caught.value) + repr(caught.value) + caplog.text
            assert token not in shown
            assert sessionid not in shown
    caplog.clear()
