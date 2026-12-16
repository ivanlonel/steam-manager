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
    StoreLogin,
    WriteRefusedError,
    add_to_wishlist,
    follow,
    ignore,
    remove_from_wishlist,
    reorder_wishlist,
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

type Send = Callable[[Transport, StoreLogin], Awaitable[None]]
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


@pytest.mark.parametrize(
    ("name", "url", "fields"),
    [
        ("follow", FOLLOW, {}),
        ("unfollow", FOLLOW, {"unfollow": "1"}),
        ("ignore", IGNORE, {"remove": "0", "ignore_reason": "0"}),
        ("unignore", IGNORE, {"remove": "1", "ignore_reason": "0"}),
    ],
)
def test_a_store_write_sends_the_session_as_cookie_and_field(
    name: str, url: str, fields: dict[str, str]
) -> None:
    """The store takes a change only when the form repeats the session its cookie names."""
    answered = httpx2.Response(200, json=True if url == FOLLOW else {"success": True})

    request = sent(SENDS[name], answered)

    assert (request.method, str(request.url)) == ("POST", url)
    assert request.headers["Cookie"] == (
        f"steamLoginSecure={GABEN}%7C%7Csecret-token; sessionid=secret-session"
    )
    assert form(request) == {"sessionid": "secret-session", "appid": str(APPID)} | fields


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

    assert (caught.value.appid, caught.value.reason) == (None, reason)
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
}
"""Each refusal Steam gave, or could, with the write that meets it and the reason told."""


@pytest.mark.parametrize("case", REFUSALS)
def test_a_refusal_is_told_at_once(case: str) -> None:
    """Steam's refusal of one app is an answer, so it isn't retried, and it names the app."""
    name, answered, reason = REFUSALS[case]

    with pytest.raises(WriteRefusedError) as caught:
        sent(SENDS[name], answered())

    assert (caught.value.appid, caught.value.reason) == (APPID, reason)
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
    ],
)
def test_a_refused_login_or_an_outage_is_a_failed_request(
    name: str, status: int, attempts: int
) -> None:
    """Only an answer about the app is a refusal: a page in its place is retried as an outage."""
    html = httpx2.Response(status, text="<html></html>")

    with pytest.raises(RequestFailedError, match=f"after {attempts} attempt"):
        sent(SENDS[name], html)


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
