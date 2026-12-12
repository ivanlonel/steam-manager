"""Tests for IGDB's answers about an app, against answers recorded from IGDB."""

import asyncio
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast
from urllib.parse import parse_qs

import httpx2
import pytest
from hypothesis import given, settings
from pydantic import ValidationError

from steam_manager.answers import Kind
from steam_manager.igdb import (
    IGDB,
    IgdbAppAnswer,
    TwitchApp,
    TwitchRefusedError,
    app_token,
    igdb_apps,
    revoke_token,
)
from steam_manager.steam.models.base import unknown_fields
from steam_manager.transport import RequestFailedError
from tests._fakes import FakeClock, transport_for
from tests.steam_manager.test_transport import SECRETS, everything_shown, forms

if TYPE_CHECKING:
    from collections.abc import Callable

    from steam_manager.answers import Answer

FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "igdb"
"""The answers recorded from IGDB and Twitch, and the answers about apps built from them."""
APP: Final = TwitchApp("client-id", "secret-client")
"""A Twitch app; its secret is never sent anywhere but Twitch's token request."""
PUBLIC: Final = (620, 440, 570, 1145360, 292030, 7, 999999999)
"""The appids the recorded answers were asked for; IGDB knows no game for the last two."""


def test_an_igdb_answer_reads_every_field() -> None:
    """An answer gives the game the appid names, and that game's times, with nothing unknown."""
    answer = IgdbAppAnswer.model_validate_json((FIXTURES / "igdb_app-620.json").read_bytes())

    [external] = answer.external_games
    [time] = answer.game_time_to_beats
    assert (external.id, external.uid) == (15150, "620")
    assert external.game is not None
    assert (external.game.id, external.game.name) == (72, "Portal 2")
    assert (time.id, time.game_id) == (56, 72)
    assert (time.hastily, time.normally, time.completely, time.count) == (
        16650,
        37269,
        97500,
        36,
    )
    assert unknown_fields(answer) == []


def test_an_answer_for_an_appid_igdb_doesnt_know_holds_two_empty_lists() -> None:
    """The answer built for an appid IGDB doesn't know reads as two empty lists."""
    answer = IgdbAppAnswer.model_validate_json((FIXTURES / "igdb_app-unknown.json").read_bytes())

    assert (answer.external_games, answer.game_time_to_beats) == ((), ())


@pytest.mark.parametrize("body", [{"external_games": []}, {"game_time_to_beats": []}])
def test_an_answer_missing_a_list_is_malformed(body: dict[str, list[object]]) -> None:
    """Both lists are always built, so an answer lacking one isn't one this application made."""
    with pytest.raises(ValidationError):
        IgdbAppAnswer.model_validate_json(json.dumps(body))


def test_a_figure_igdb_sends_as_null_is_blank() -> None:
    """A time IGDB has no figure for reads as blank, whether left out or sent as null."""
    answer = IgdbAppAnswer.model_validate(
        {
            "external_games": [{"id": 1, "uid": "10"}],
            "game_time_to_beats": [{"id": 2, "game_id": 3, "hastily": None, "count": 1}],
        }
    )

    [time] = answer.game_time_to_beats
    assert (time.hastily, time.normally, time.completely) == (None, None, None)
    assert answer.external_games[0].game is None


def recorded(name: str) -> object:
    """
    Read a recorded answer.

    :param name: Its file's name, without ``.json``.
    :return: The answer, as JSON data.
    """
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


type Handler = Callable[[httpx2.Request], httpx2.Response]


def igdb(external: object = None, times: object = None) -> tuple[Handler, list[httpx2.Request]]:
    """
    Answer Twitch's token request and IGDB's two endpoints, keeping every request.

    :param external: What ``external_games`` answers, or the recorded answer.
    :param times: What ``game_time_to_beats`` answers, or the recorded answer.
    :return: The handler, and the requests it received, in order.
    """
    requests: list[httpx2.Request] = []
    bodies = {
        "/oauth2/token": recorded("token"),
        "/v4/external_games": external,
        "/v4/game_time_to_beats": times,
    }
    # The recorded rows, of which IGDB sends those the query asks for, by the field naming each.
    kept = {
        "/v4/external_games": ("uid", recorded("external_games")),
        "/v4/game_time_to_beats": ("game_id", recorded("game_time_to_beats")),
    }

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        path = request.url.path
        body = bodies[path]
        if body is None:
            key, rows = kept[path]
            ids = re.search(r"= \(([^)]*)\)", request.content.decode())
            assert ids is not None
            wanted = {part.strip('"') for part in ids[1].split(",")}
            listed = cast("list[dict[str, object]]", rows)
            body = [row for row in listed if str(row[key]) in wanted]
        return body if isinstance(body, httpx2.Response) else httpx2.Response(200, json=body)

    return handler, requests


def asked(appids: tuple[int, ...] | list[int], handler: Handler) -> list[Answer]:
    """
    Ask IGDB about *appids* through *handler*.

    :param appids: The appids.
    :param handler: Answers the requests.
    :return: The answers.
    """
    answers, failures = asyncio.run(
        igdb_apps(transport_for(handler, FakeClock()), APP, "ACCESS_TOKEN", appids)
    )
    assert failures == []
    return answers


def test_the_token_request_sends_the_secret_in_the_body() -> None:
    """The client ID and secret go in a form body, never in the URL, and the token comes back."""
    handler, requests = igdb()

    minted = asyncio.run(app_token(transport_for(handler, FakeClock()), APP))

    assert minted == "ACCESS_TOKEN"
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "https://id.twitch.tv/oauth2/token"
    assert parse_qs(request.content.decode()) == {
        "client_id": ["client-id"],
        "client_secret": ["secret-client"],
        "grant_type": ["client_credentials"],
    }


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (403, recorded("refused_token")),
        (400, {"status": 400, "message": "invalid client"}),
    ],
)
def test_a_refused_secret_raises_twitch_refused(status: int, body: object) -> None:
    """A wrong secret (403) or an unknown client ID (400) is asked once and names the status."""
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(status, json=body)

    with pytest.raises(TwitchRefusedError) as raised:
        asyncio.run(app_token(transport_for(handler, FakeClock()), APP))

    assert str(raised.value) == f"Twitch refused the client ID and secret (HTTP {status})"
    assert raised.value.status == status
    assert len(requests) == 1


def test_an_answer_without_a_token_is_a_failure() -> None:
    """A 200 without an access token is retried, then reported by its endpoint."""
    handler, _requests = igdb()

    def tokenless(request: httpx2.Request) -> httpx2.Response:
        handler(request)
        return httpx2.Response(200, json={"token_type": "bearer"})

    with pytest.raises(RequestFailedError) as raised:
        asyncio.run(app_token(transport_for(tokenless, FakeClock()), APP))

    assert str(raised.value) == (
        "POST https://id.twitch.tv/oauth2/token failed: HTTP 200, no access_token after 6 attempts"
    )


def test_a_token_answer_that_isnt_json_is_a_failure() -> None:
    """An error page sent as a 200 for the token is retried, then reported by its endpoint."""

    def page(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, text="<html>")

    with pytest.raises(RequestFailedError, match="HTTP 200, not JSON after 6 attempts"):
        asyncio.run(app_token(transport_for(page, FakeClock()), APP))


def test_revoking_sends_the_token_in_a_form_body() -> None:
    """The client ID and the token go in a form body to Twitch, never in the URL."""
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200)

    asyncio.run(revoke_token(transport_for(handler, FakeClock()), APP, "ACCESS_TOKEN"))

    assert len(requests) == 1
    request = requests[0]
    assert (request.method, str(request.url)) == ("POST", "https://id.twitch.tv/oauth2/revoke")
    assert parse_qs(request.content.decode()) == {
        "client_id": ["client-id"],
        "token": ["ACCESS_TOKEN"],
    }


def test_a_failed_revocation_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Twitch refusing to end a token is logged by its endpoint alone; the token lapses anyway."""

    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(400, json={"status": 400, "message": "Invalid token"})

    asyncio.run(revoke_token(transport_for(handler, FakeClock()), APP, "secret-token"))

    assert "POST https://id.twitch.tv/oauth2/revoke failed: HTTP 400" in caplog.text
    assert "secret-token" not in caplog.text


def test_igdb_apps_sends_the_queries_and_headers() -> None:
    """Both queries go as text bodies, with the client ID, the token and JSON asked for."""
    handler, requests = igdb()

    asked([620, 440], handler)

    assert [(str(request.url), request.content.decode()) for request in requests] == [
        (
            "https://api.igdb.com/v4/external_games",
            (
                'fields uid,game.name; where external_game_source = 1 & uid = ("620","440"); '
                "limit 500;"
            ),
        ),
        (
            "https://api.igdb.com/v4/game_time_to_beats",
            (
                "fields game_id,hastily,normally,completely,count; where game_id = (72,891); "
                "limit 500;"
            ),
        ),
    ]
    for request in requests:
        assert request.headers["Client-ID"] == "client-id"
        assert request.headers["Authorization"] == "Bearer ACCESS_TOKEN"
        assert request.headers["Accept"] == "application/json"


def test_each_appid_gets_its_share_of_both_answers() -> None:
    """Each appid asked gets one answer, in order: its rows, and its game's times, as sent."""
    handler, _requests = igdb()

    answers = asked(PUBLIC, handler)

    assert [(answer.source, answer.kind, answer.key, answer.country) for answer in answers] == [
        (IGDB, Kind.IGDB_APP, str(appid), "") for appid in PUBLIC
    ]
    by_key = {answer.key: json.loads(answer.body) for answer in answers}
    assert by_key["620"] == recorded("igdb_app-620")
    assert by_key["999999999"] == recorded("igdb_app-unknown")
    assert len({answer.fetched_at for answer in answers}) == 1


def test_a_batch_with_no_game_asks_once() -> None:
    """When no appid of a batch names a game, the times aren't asked, and each gets two lists."""
    handler, requests = igdb(external=[])

    answers = asked([7, 999999999], handler)

    assert [request.url.path for request in requests] == ["/v4/external_games"]
    assert [json.loads(answer.body) for answer in answers] == [recorded("igdb_app-unknown")] * 2


def _named(appids: list[int], count: int) -> list[dict[str, object]]:
    """
    Build ``count`` rows of ``external_games``, spread over *appids*, each naming its own game.

    :param appids: The appids.
    :param count: How many rows.
    :return: The rows, as IGDB sends them.
    """
    return [
        {"id": row, "uid": str(appids[row % len(appids)]), "game": {"id": row, "name": "G"}}
        for row in range(count)
    ]


def test_a_full_answer_is_asked_again_in_halves() -> None:
    """500 rows may be cut short, so the batch is asked again as two halves, each whole."""
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.url.path == "/v4/game_time_to_beats":
            return httpx2.Response(200, json=[])
        query = request.content.decode()
        if '"1","2","3","4"' in query:
            return httpx2.Response(200, json=_named([1, 2, 3, 4], 500))
        return httpx2.Response(200, json=_named([1, 2] if '"1"' in query else [3, 4], 4))

    answers = asked([1, 2, 3, 4], handler)

    assert [
        request.content.decode().split("uid = ")[1].split(")")[0]
        for request in requests
        if request.url.path == "/v4/external_games"
    ] == ['("1","2","3","4"', '("1","2"', '("3","4"']
    assert [answer.key for answer in answers] == ["1", "2", "3", "4"]
    assert [len(json.loads(answer.body)["external_games"]) for answer in answers] == [2] * 4


def test_one_appid_at_the_limit_fails_alone() -> None:
    """One appid's 500 rows can't be split further: it fails alone, and the others come."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v4/game_time_to_beats":
            return httpx2.Response(200, json=[])
        query = request.content.decode()
        full = _named([1], 500) if '"1"' in query else []
        return httpx2.Response(200, json=full + (_named([2], 1) if '"2"' in query else []))

    answers, failures = asyncio.run(
        igdb_apps(transport_for(handler, FakeClock()), APP, "ACCESS_TOKEN", [1, 2])
    )

    assert [answer.key for answer in answers] == ["2"]
    assert [str(failure) for failure in failures] == [
        (
            "POST https://api.igdb.com/v4/external_games failed: "
            "HTTP 200 with 500 rows for app 1, IGDB's most, after 1 attempt"
        )
    ]


@pytest.mark.parametrize("body", [{"message": "Syntax Error"}, ["not a row"]])
def test_an_error_object_is_refused(body: object) -> None:
    """An answer that isn't a list of rows is retried, then a failure, and nothing is returned."""
    handler, requests = igdb(external=body)

    with pytest.raises(RequestFailedError) as raised:
        asked([620], handler)

    assert str(raised.value) == (
        "POST https://api.igdb.com/v4/external_games failed: "
        "HTTP 200, not a list of rows after 6 attempts"
    )
    assert len(requests) == 6


@pytest.mark.parametrize(
    ("external", "times", "endpoint"),
    [
        # A uid sent as a number would match no appid asked, and each would archive as unknown.
        ([{"id": 1, "uid": 620, "game": {"id": 72}}], None, "external_games"),
        # An id of a shape no row should have is refused too, never raised.
        ([{"id": 1, "uid": ["620"], "game": {"id": 72}}], None, "external_games"),
        ([{"id": 1, "uid": {"id": 620}, "game": {"id": 72}}], None, "external_games"),
        (None, [{"id": 1, "game_id": 9, "normally": 60}], "game_time_to_beats"),
    ],
)
def test_a_row_for_an_id_not_asked_is_refused(
    external: list[object] | None, times: list[object] | None, endpoint: str
) -> None:
    """A row matching nothing asked is retried, then a failure: it would be dropped unseen."""
    handler, _requests = igdb(external=external, times=times)

    with pytest.raises(RequestFailedError) as raised:
        asked([620], handler)

    assert str(raised.value) == (
        f"POST https://api.igdb.com/v4/{endpoint} failed: "
        "HTTP 200, a row for an id not asked after 6 attempts"
    )


def test_an_answer_that_isnt_json_is_refused() -> None:
    """An error page sent as a 200 is retried, then a failure."""
    handler, _requests = igdb(external=httpx2.Response(200, text="<html>"))

    with pytest.raises(RequestFailedError, match="HTTP 200, not JSON after 6 attempts"):
        asked([620], handler)


def test_a_failed_second_request_archives_nothing_of_the_batch() -> None:
    """When the times fail after the games came, no appid of the batch gets an answer."""
    handler, _requests = igdb(times=httpx2.Response(500))

    with pytest.raises(RequestFailedError, match="game_time_to_beats failed: HTTP 500"):
        asked([620, 440], handler)


@settings(deadline=None)
@given(secret=SECRETS, token=SECRETS)
def test_no_secret_reaches_a_message_a_log_or_the_archive(secret: str, token: str) -> None:
    """The client secret and the token never show in a message, a log, an answer or a repr."""
    app = TwitchApp("client-id", secret)

    def refused(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403, json=recorded("refused_token"))

    shown = [repr(app)]
    for status in (500, 401):
        failing, _requests = igdb(external=httpx2.Response(status))
        transport = transport_for(failing, FakeClock())
        shown.append(everything_shown(igdb_apps(transport, app, token, [620])))
    transport = transport_for(refused, FakeClock())
    shown.append(everything_shown(app_token(transport, app), caught=(TwitchRefusedError,)))
    answering, _requests = igdb()
    shown.append(
        everything_shown(igdb_apps(transport_for(answering, FakeClock()), app, token, PUBLIC))
    )
    found, _failures = asyncio.run(
        igdb_apps(transport_for(answering, FakeClock()), app, token, PUBLIC)
    )
    shown += [answer.body for answer in found]

    everything = "\n".join(shown)
    assert "Twitch refused the client ID and secret (HTTP 403)" in everything
    assert not any(form in everything for form in (*forms(secret), *forms(token)))
