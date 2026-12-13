"""Tests for IsThereAnyDeal's answers about an app, against its recorded answers."""

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import httpx2
import pytest
from hypothesis import given, settings
from pydantic import ValidationError

from steam_manager.answers import Kind
from steam_manager.itad import (
    ITAD,
    ItadAppAnswer,
    ItadKey,
    ItadRefusedError,
    ItadUncheckedError,
    check_key,
    itad_apps,
)
from steam_manager.steam.models.base import unknown_fields
from steam_manager.transport import FetchError, RequestFailedError
from tests._fakes import FakeClock, transport_for
from tests.steam_manager.test_transport import SECRETS, everything_shown, forms

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from steam_manager.answers import Answer

FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "itad"
"""The answers recorded from IsThereAnyDeal, and the answers about apps built from them."""
KEY: Final = ItadKey("secret-key")
"""An API key; it travels in its header alone."""
PUBLIC: Final = (620, 440, 1145360, 292030, 228980)
"""The appids the recorded answers were asked for; IsThereAnyDeal knows no game for the last."""
LOOKUP: Final = "/lookup/id/shop/61/v1"
"""The path of the lookup, which names the game each Steam appid is."""
PRICES: Final = "/games/prices/v3"
"""The path of the prices."""
LOWS: Final = "/games/historylow/v1"
"""The path of the historical lows."""


def test_an_itad_answer_reads_every_field() -> None:
    """An answer gives the app's game, its deals, its lows and its historical low, all known."""
    answer = ItadAppAnswer.model_validate_json((FIXTURES / "itad_app-620.json").read_bytes())

    assert answer.game == "018d937f-21e1-728e-86d7-9acb3c59f2bb"
    assert answer.prices is not None
    assert answer.prices.id == answer.game
    lows = answer.prices.history_low
    assert lows.all_time is not None
    assert lows.y1 is not None
    assert lows.m3 is not None
    assert (lows.all_time.amount_int, lows.y1.amount_int, lows.m3.amount_int) == (99, 199, 199)
    [deal] = answer.prices.deals
    assert (deal.shop.id, deal.shop.name) == (61, "Steam")
    assert (deal.price.amount, deal.price.amount_int, deal.price.currency) == (9.99, 999, "USD")
    assert (deal.regular.amount_int, deal.cut) == (999, 0)
    assert deal.store_low is not None
    assert deal.store_low.amount_int == 99
    assert (deal.voucher, deal.flag, deal.drm, deal.expiry) == (None, None, (), None)
    assert [platform.name for platform in deal.platforms] == ["Windows", "Linux"]
    assert deal.timestamp == "2026-10-08T19:19:57+02:00"
    assert deal.url == "https://itad.link/018d9386-b04c-7082-93ee-cf4eb9246544/?app=fixture"
    assert answer.history_low is not None
    assert answer.history_low.id == answer.game
    low = answer.history_low.low
    assert (low.shop.id, low.price.amount_int, low.regular.amount_int, low.cut) == (
        61,
        99,
        999,
        90,
    )
    assert low.timestamp == "2019-06-26T06:04:36+02:00"
    assert unknown_fields(answer) == []


def test_an_unknown_app_reads_as_no_game() -> None:
    """The answer built for an appid IsThereAnyDeal doesn't know names no game and no prices."""
    answer = ItadAppAnswer.model_validate_json((FIXTURES / "itad_app-unknown.json").read_bytes())

    assert (answer.game, answer.prices, answer.history_low) == (None, None, None)


@pytest.mark.parametrize(
    "body",
    [
        {"game": None, "prices": None},
        {"game": None, "history_low": None},
        {"prices": None, "history_low": None},
    ],
)
def test_an_answer_missing_a_key_is_malformed(body: dict[str, None]) -> None:
    """All three keys are always built, so an answer lacking one isn't one built here."""
    with pytest.raises(ValidationError):
        ItadAppAnswer.model_validate_json(json.dumps(body))


def recorded(name: str) -> Any:  # noqa: ANN401  # JSON data a test edits in place
    """
    Read a recorded answer.

    :param name: Its file's name, without ``.json``.
    :return: The answer, as JSON data.
    """
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


type Handler = Callable[[httpx2.Request], httpx2.Response]


def itad(
    lookup: object = None, prices: object = None, lows: object = None
) -> tuple[Handler, list[httpx2.Request]]:
    """
    Answer IsThereAnyDeal's three endpoints, keeping every request.

    :param lookup: What the lookup answers, or ``None`` for the recorded ids asked.
    :param prices: What the prices answer, or ``None`` for the recorded items asked.
    :param lows: What the historical lows answer, or ``None`` for the recorded items asked.
    :return: The handler, and the requests it received, in order.
    """
    requests: list[httpx2.Request] = []
    answering = {LOOKUP: lookup, PRICES: prices, LOWS: lows}

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        path = request.url.path
        body = answering[path]
        if body is None:
            ids = json.loads(request.content)
            if path == LOOKUP:
                body = {shop_id: recorded("lookup")[shop_id] for shop_id in ids}
            else:
                items = recorded("prices" if path == PRICES else "historylow")
                body = [item for item in items if item["id"] in ids]
        return body if isinstance(body, httpx2.Response) else httpx2.Response(200, json=body)

    return handler, requests


def asked(appids: Sequence[int], handler: Handler, country: str = "US") -> list[Answer]:
    """
    Ask IsThereAnyDeal about *appids* through *handler*.

    :param appids: The appids.
    :param handler: Answers the requests.
    :param country: The home country.
    :return: The answers.
    """
    transport = transport_for(handler, FakeClock())
    return asyncio.run(itad_apps(transport, KEY, appids, country=country))


def game_of(appid: int) -> str:
    """
    Read the game the recorded lookup names for *appid*.

    :param appid: One of the recorded public apps that IsThereAnyDeal knows.
    :return: The game's id.
    """
    game: str = recorded("lookup")[f"app/{appid}"]
    return game


def test_a_batch_becomes_one_answer_per_appid() -> None:
    """Each appid asked gets one answer, in order: its game, and that game's items, as sent."""
    handler, requests = itad()

    answers = asked(PUBLIC, handler)

    assert [(answer.source, answer.kind, answer.key, answer.country) for answer in answers] == [
        (ITAD, Kind.ITAD_APP, str(appid), "US") for appid in PUBLIC
    ]
    by_key = {answer.key: json.loads(answer.body) for answer in answers}
    assert by_key["620"] == recorded("itad_app-620")
    assert by_key["228980"] == recorded("itad_app-unknown")
    assert len({answer.fetched_at for answer in answers}) == 1
    games = [game_of(appid) for appid in PUBLIC[:-1]]
    assert [(str(request.url), json.loads(request.content)) for request in requests] == [
        (
            "https://api.isthereanydeal.com/lookup/id/shop/61/v1",
            [f"app/{appid}" for appid in PUBLIC],
        ),
        ("https://api.isthereanydeal.com/games/prices/v3?country=US", games),
        ("https://api.isthereanydeal.com/games/historylow/v1?country=US", games),
    ]
    for request in requests:
        assert request.method == "POST"
        assert request.headers["ITAD-API-Key"] == "secret-key"
        assert request.headers["Content-Type"] == "application/json"


def test_a_batch_naming_no_game_sends_one_request() -> None:
    """When no appid of a batch names a game, only the lookup is sent, and each names none."""
    handler, requests = itad()

    answers = asked([228980], handler)

    assert [request.url.path for request in requests] == [LOOKUP]
    assert [json.loads(answer.body) for answer in answers] == [recorded("itad_app-unknown")]


def test_two_appids_naming_one_game_each_get_its_items() -> None:
    """A game two appids name is asked once, and both appids' answers hold its items."""
    game = game_of(620)
    handler, requests = itad(lookup={"app/620": game, "app/621": game})

    answers = asked([620, 621], handler)

    assert [json.loads(request.content) for request in requests[1:]] == [[game], [game]]
    assert [json.loads(answer.body) for answer in answers] == [recorded("itad_app-620")] * 2


def test_the_country_is_asked_and_kept() -> None:
    """The prices and the lows are asked for the country given, which each answer keeps."""
    handler, requests = itad()

    answers = asked([620, 440], handler, country="BR")

    assert [dict(request.url.params) for request in requests] == [
        {},
        {"country": "BR"},
        {"country": "BR"},
    ]
    assert [answer.country for answer in answers] == ["BR", "BR"]


@pytest.mark.parametrize(
    "lookup",
    [
        {"app/620": "018d937f-21e1-728e-86d7-9acb3c59f2bb"},
        {},
    ],
)
def test_a_lookup_missing_an_id_is_rejected(lookup: object) -> None:
    """A lookup leaving out an id asked is retried, then a failure: the app would look unknown."""
    handler, requests = itad(lookup=lookup)

    with pytest.raises(RequestFailedError) as raised:
        asked([620, 440], handler)

    assert str(raised.value) == (
        "POST https://api.isthereanydeal.com/lookup/id/shop/61/v1 failed: "
        "HTTP 200, not the ids asked after 6 attempts"
    )
    assert {request.url.path for request in requests} == {LOOKUP}


@pytest.mark.parametrize(
    "lookup",
    [
        {"app/620": None, "app/7": None},
        {"app/620": 7},
        ["app/620"],
    ],
)
def test_a_lookup_naming_an_id_not_asked_is_rejected(lookup: object) -> None:
    """An id not asked, a game of another shape or no object at all is retried, then a failure."""
    handler, _requests = itad(lookup=lookup)

    with pytest.raises(RequestFailedError, match="HTTP 200, not the ids asked after 6 attempts"):
        asked([620], handler)


@pytest.mark.parametrize(
    ("path", "body", "reason"),
    [
        (PRICES, [{"id": "not-asked"}], "an item for a game not asked"),
        (LOWS, [{"id": "not-asked"}], "an item for a game not asked"),
        (PRICES, [{"id": [game_of(620)]}], "an item for a game not asked"),
        (PRICES, {"status_code": 400, "reason_phrase": "Bad Request"}, "not a list of items"),
        (LOWS, ["not an item"], "not a list of items"),
        (PRICES, [{"id": game_of(620)}, {"id": game_of(620)}], "two items for one game"),
        (LOWS, [{"id": game_of(620)}, {"id": game_of(620)}], "two items for one game"),
    ],
)
def test_an_answer_that_isnt_the_items_asked_is_refused(
    path: str, body: object, reason: str
) -> None:
    """An item matching no game asked is retried, then a failure: it would be dropped unseen."""
    handler, _requests = itad(**{"prices" if path == PRICES else "lows": body})

    with pytest.raises(RequestFailedError) as raised:
        asked([620], handler)

    assert str(raised.value) == (
        f"POST https://api.isthereanydeal.com{path} failed: HTTP 200, {reason} after 6 attempts"
    )


@pytest.mark.parametrize(("failing", "path"), [("lookup", LOOKUP), ("prices", PRICES)])
def test_an_answer_that_isnt_json_is_refused(failing: str, path: str) -> None:
    """An error page sent as a 200 is retried, then a failure naming its endpoint."""
    handler, _requests = itad(**{failing: httpx2.Response(200, text="<html>")})

    with pytest.raises(RequestFailedError) as raised:
        asked([620], handler)

    assert str(raised.value) == (
        f"POST https://api.isthereanydeal.com{path} failed: HTTP 200, not JSON after 6 attempts"
    )


@pytest.mark.parametrize("failing", ["prices", "lows"])
def test_a_failed_price_request_archives_nothing_of_the_batch(failing: str) -> None:
    """When the prices or the lows fail after the lookup came, no appid of the batch gets one."""
    handler, _requests = itad(**{failing: httpx2.Response(500)})

    with pytest.raises(RequestFailedError, match="failed: HTTP 500 after 6 attempts"):
        asked([620, 440], handler)


def test_a_refused_key_raises_itad_refused() -> None:
    """A key the prices refuse is asked once and names the status, never the key."""
    handler, requests = itad(prices=httpx2.Response(403, json=recorded("refused")))

    with pytest.raises(ItadRefusedError) as raised:
        asked([620], handler)

    assert str(raised.value) == "IsThereAnyDeal refused the API key (HTTP 403)"
    assert raised.value.status == 403
    assert [request.url.path for request in requests] == [LOOKUP, PRICES]


def test_check_key_looks_up_portal_2_then_asks_its_prices() -> None:
    """A key the prices take passes: Portal 2 is looked up, then its prices are asked."""
    handler, requests = itad()

    asyncio.run(check_key(transport_for(handler, FakeClock()), KEY))

    assert [(request.url.path, json.loads(request.content)) for request in requests] == [
        (LOOKUP, ["app/620"]),
        (PRICES, [game_of(620)]),
    ]


def test_check_key_refuses_a_lookup_naming_no_game_for_portal_2() -> None:
    """Without Portal 2's game, nothing checks the key: no prices are asked with an empty list."""
    handler, requests = itad(lookup={"app/620": None})

    with pytest.raises(
        ItadUncheckedError, match="IsThereAnyDeal named no game for app 620, which checks the key"
    ):
        asyncio.run(check_key(transport_for(handler, FakeClock()), KEY))

    assert [request.url.path for request in requests] == [LOOKUP]


def test_check_key_raises_on_a_refused_key() -> None:
    """A key the prices refuse raises ItadRefusedError, naming the status."""
    handler, _requests = itad(prices=httpx2.Response(403, json=recorded("refused")))

    with pytest.raises(ItadRefusedError, match=r"refused the API key \(HTTP 403\)"):
        asyncio.run(check_key(transport_for(handler, FakeClock()), KEY))


@settings(deadline=None)
@given(key=SECRETS)
def test_the_key_travels_in_a_header_and_reaches_no_message_log_or_archive(key: str) -> None:
    """The key goes in its header alone, never the URL, and shows in no message, log or answer."""
    secret = ItadKey(key)
    caught = (FetchError, ItadRefusedError)
    sent: list[httpx2.Request] = []
    shown = [repr(secret)]
    for status in (500, 403):
        failing, requests = itad(prices=httpx2.Response(status, json=recorded("refused")))
        transport = transport_for(failing, FakeClock())
        request = itad_apps(transport, secret, [620], country="US")
        shown.append(everything_shown(request, caught=caught))
        transport = transport_for(failing, FakeClock())
        shown.append(everything_shown(check_key(transport, secret), caught=caught))
        sent += requests
    answering, requests = itad()
    found = asyncio.run(
        itad_apps(transport_for(answering, FakeClock()), secret, PUBLIC, country="US")
    )
    sent += requests
    shown += [answer.body for answer in found]

    everything = "\n".join(shown)
    assert "IsThereAnyDeal refused the API key (HTTP 403)" in everything
    assert not any(form in everything for form in forms(key))
    assert all(request.headers["ITAD-API-Key"] == key for request in sent)
    assert all("key" not in request.url.params for request in sent)
    assert not any(form in str(request.url) for request in sent for form in forms(key))
