"""Ask IGDB which games an app is, and how long they take to beat."""

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, cast

from steam_manager.answers import Answer, Kind
from steam_manager.steam.models.base import SteamModel
from steam_manager.steam.webapi import is_json
from steam_manager.transport import FetchError, RequestFailedError

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, MutableSequence, Sequence

    import httpx2

    from steam_manager.transport import Transport

__all__ = [
    "API",
    "IGDB",
    "IGDB_BATCH",
    "IGDB_INTERVAL",
    "IGDB_LIMIT",
    "REFUSED",
    "REVOKE_URL",
    "STEAM_SOURCE",
    "TOKEN_URL",
    "TWITCH_INTERVAL",
    "ExternalGame",
    "IgdbAppAnswer",
    "IgdbGame",
    "TimeToBeat",
    "TwitchApp",
    "TwitchRefusedError",
    "app_token",
    "igdb_apps",
    "revoke_token",
]

IGDB: Final = "igdb"
"""The source of the answers built from IGDB's."""
API: Final = "https://api.igdb.com/v4"
"""IGDB's API, which takes Apicalypse queries as POST bodies."""
TOKEN_URL: Final = "https://id.twitch.tv/oauth2/token"  # noqa: S105  # a URL, not a secret
"""Where a Twitch app trades its client ID and secret for an app token."""
REVOKE_URL: Final = "https://id.twitch.tv/oauth2/revoke"
"""Where an app token is ended before it lapses."""
STEAM_SOURCE: Final = 1
"""IGDB's ``external_game_source`` for Steam."""
IGDB_BATCH: Final = 250
"""
Appids asked in one request. The spike of 2026-12-09 found 0.58 rows per appid, far under
:data:`IGDB_LIMIT`.
"""
IGDB_LIMIT: Final = 500
"""The most rows IGDB sends in one answer: an answer that long may have been cut short."""
IGDB_INTERVAL: Final = 0.25
"""Seconds between two requests to IGDB, which allows four a second."""
TWITCH_INTERVAL: Final = 1.0
"""Seconds between two token requests to Twitch."""
REFUSED: Final = frozenset({400, 403})
"""Twitch's statuses for credentials it refuses: 400 for an unknown client ID, 403 for a wrong
secret (the spike of 2026-12-09)."""


_LOGGER: Final = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TwitchApp:
    """The Twitch app a user registered, whose client ID and secret ask IGDB."""

    client_id: str
    """The app's client ID."""
    client_secret: str = field(repr=False)
    """The app's secret, sent only in Twitch's token request."""


class TwitchRefusedError(Exception):
    """Twitch refused a Twitch app's client ID and secret; the message never quotes either."""

    def __init__(self, status: int) -> None:
        """
        Name the status Twitch refused the credentials with.

        :param status: The answer's HTTP status.
        """
        super().__init__(f"Twitch refused the client ID and secret (HTTP {status})")
        self.status: int = status
        """The answer's HTTP status."""


class IgdbGame(SteamModel):
    """An IGDB game, as an external game names it."""

    id: int
    """IGDB's id of the game."""
    name: str | None = None
    """The game's name on IGDB."""


class ExternalGame(SteamModel):
    """IGDB's record that an id on another service, here a Steam appid, is one of its games."""

    id: int
    """IGDB's id of the record."""
    uid: str
    """The other service's id: the appid, as text."""
    game: IgdbGame | None = None
    """The game the appid is."""


class TimeToBeat(SteamModel):
    """
    How long a game takes to beat, averaged over IGDB's users' submissions, in seconds.

    A figure IGDB has no submission for is left out, or sent as ``null``: either reads as blank.
    """

    id: int
    """IGDB's id of the record."""
    game_id: int
    """The game it times."""
    hastily: int | None = None
    """To its credits, without spending notable time on extras."""
    normally: int | None = None
    """To its credits, mixing in some extras."""
    completely: int | None = None
    """To 100% completion."""
    count: int | None = None
    """How many submissions the figures average."""


class IgdbAppAnswer(SteamModel):
    """
    What IGDB says about one app, built from its two answers: each row as IGDB sent it.

    Both lists are always built, empty for an appid IGDB doesn't know: an answer missing one is
    malformed.
    """

    external_games: tuple[ExternalGame, ...]
    """The rows that name the appid, each with its game."""
    game_time_to_beats: tuple[TimeToBeat, ...]
    """The times of the games those rows name."""


def _has_token(response: httpx2.Response) -> str | None:
    """
    Reject a token answer that isn't JSON holding an access token, unless it is a refusal.

    :param response: The answer.
    :return: Why it is rejected, or ``None``.
    """
    if response.status_code in REFUSED:
        return None
    if (problem := is_json(response)) is not None:
        return problem
    body = response.json()
    token = body.get("access_token") if isinstance(body, dict) else None
    return None if isinstance(token, str) and token else "no access_token"


async def app_token(transport: Transport, app: TwitchApp) -> str:
    """
    Mint an app token for a Twitch app, for this run alone.

    :param transport: Sends the request.
    :param app: The Twitch app.
    :return: The token.
    :raise TwitchRefusedError: When Twitch refuses the client ID and secret.
    :raise RequestFailedError: When no token came.
    """
    response = await transport.post(
        TOKEN_URL,
        interval=TWITCH_INTERVAL,
        data={
            "client_id": app.client_id,
            "client_secret": app.client_secret,
            "grant_type": "client_credentials",
        },
        allow=REFUSED,
        check=_has_token,
    )
    if response.status_code in REFUSED:
        raise TwitchRefusedError(response.status_code)
    return cast("str", response.json()["access_token"])


async def revoke_token(transport: Transport, app: TwitchApp, token: str) -> None:
    """
    End an app token once a run is done with it, so it holds none of the Twitch app's 25.

    A failure is logged by its endpoint, never raised: the token lapses on its own.

    :param transport: Sends the request.
    :param app: The Twitch app that minted it.
    :param token: The token.
    """
    try:
        await transport.post(
            REVOKE_URL,
            interval=TWITCH_INTERVAL,
            data={"client_id": app.client_id, "token": token},
        )
    except FetchError as error:
        _LOGGER.warning("Twitch didn't end the app token: %s", error)


def _is_rows(response: httpx2.Response) -> str | None:
    """
    Reject an answer that isn't a JSON list of rows, such as an error object.

    :param response: The answer.
    :return: Why it is rejected, or ``None``.
    """
    if (problem := is_json(response)) is not None:
        return problem
    body = response.json()
    if isinstance(body, list) and all(isinstance(row, dict) for row in body):
        return None
    return "not a list of rows"


def _rows_for(key: str, asked: Collection[object]) -> Callable[[httpx2.Response], str | None]:
    """
    Make a check that rejects an answer that isn't rows, or holds one for an id not asked.

    A row matching nothing asked would be dropped unseen: were IGDB to send ``uid`` as a
    number, every app would archive as one IGDB doesn't know.

    :param key: The field each row names its id in, such as ``uid``.
    :param asked: The ids asked, as the rows hold them.
    :return: The check.
    """

    def check(response: httpx2.Response) -> str | None:
        if (problem := _is_rows(response)) is not None:
            return problem
        rows = cast("list[dict[str, object]]", response.json())
        # An id of another shape, such as a list, would make ``in`` raise: it is refused too.
        matched = all(
            isinstance(found := row.get(key), str | int) and found in asked for row in rows
        )
        return None if matched else "a row for an id not asked"

    return check


class _FullAnswerError(Exception):
    """An answer held as many rows as IGDB sends: it may have been cut short."""

    def __init__(self, endpoint: str) -> None:
        """
        Name the endpoint whose answer was full.

        :param endpoint: Its URL.
        """
        super().__init__(endpoint)
        self.endpoint: str = endpoint
        """Its URL."""


async def _rows(
    transport: Transport,
    endpoint: str,
    query: str,
    headers: Mapping[str, str],
    *,
    key: str,
    asked: Collection[object],
) -> list[dict[str, object]]:
    """
    Ask one of IGDB's endpoints.

    :param transport: Sends the request.
    :param endpoint: The endpoint, such as ``external_games``.
    :param query: The Apicalypse query.
    :param headers: The client ID, the token, and JSON asked for.
    :param key: The field each row names its id in.
    :param asked: The ids asked, as the rows hold them.
    :return: The rows, as IGDB sent them.
    :raise _FullAnswerError: When the answer may have been cut short.
    """
    url = f"{API}/{endpoint}"
    check = _rows_for(key, asked)
    response = await transport.post(
        url, interval=IGDB_INTERVAL, content=query, headers=headers, check=check
    )
    rows = cast("list[dict[str, object]]", response.json())
    if len(rows) >= IGDB_LIMIT:
        raise _FullAnswerError(url)
    return rows


def _game(row: Mapping[str, object]) -> int | None:
    """
    Read the IGDB game a row of ``external_games`` names.

    :param row: The row.
    :return: The game's id, or ``None`` when it names none.
    """
    game = row.get("game")
    found = game.get("id") if isinstance(game, dict) else None
    return found if isinstance(found, int) else None


async def _batch(
    transport: Transport, headers: Mapping[str, str], appids: Sequence[int]
) -> list[Answer]:
    """
    Ask IGDB about one batch of appids: the games they name, then those games' times.

    :param transport: Sends the requests.
    :param headers: The client ID, the token, and JSON asked for.
    :param appids: The appids.
    :return: One answer per appid, in the order given.
    :raise _FullAnswerError: When an answer may have been cut short.
    """
    uids = ",".join(f'"{appid}"' for appid in appids)
    external = await _rows(
        transport,
        "external_games",
        f"fields uid,game.name; where external_game_source = {STEAM_SOURCE} & uid = ({uids}); "
        f"limit {IGDB_LIMIT};",
        headers,
        key="uid",
        asked={str(appid) for appid in appids},
    )
    named = {appid: [row for row in external if row.get("uid") == str(appid)] for appid in appids}
    games = sorted(
        {game for rows in named.values() for row in rows if (game := _game(row)) is not None}
    )
    times: list[dict[str, object]] = []
    if games:
        times = await _rows(
            transport,
            "game_time_to_beats",
            f"fields game_id,hastily,normally,completely,count; "
            f"where game_id = ({','.join(map(str, games))}); limit {IGDB_LIMIT};",
            headers,
            key="game_id",
            asked=set(games),
        )
    return _shares(named, times, datetime.now(UTC))


def _shares(
    named: Mapping[int, Sequence[Mapping[str, object]]],
    times: Sequence[Mapping[str, object]],
    fetched_at: datetime,
) -> list[Answer]:
    """
    Build each appid's answer from its share of IGDB's two answers.

    :param named: The rows of ``external_games`` naming each appid, in the order asked.
    :param times: The rows of ``game_time_to_beats``.
    :param fetched_at: When the last of the two answers came.
    :return: One answer per appid, its rows as IGDB sent them.
    """
    answers = []
    for appid, rows in named.items():
        own = {_game(row) for row in rows} - {None}
        body = {
            "external_games": rows,
            "game_time_to_beats": [time for time in times if time.get("game_id") in own],
        }
        text = json.dumps(body, ensure_ascii=False)
        answers.append(Answer(IGDB, Kind.IGDB_APP, str(appid), "", text, fetched_at))
    return answers


async def igdb_apps(
    transport: Transport, app: TwitchApp, token: str, appids: Sequence[int]
) -> tuple[list[Answer], list[RequestFailedError]]:
    """
    Ask IGDB which games each appid names, and how long those games take to beat.

    A batch whose answer may have been cut short is asked again as two halves, down to one
    appid, whose answer is then a failure of its own. An appid IGDB doesn't know gets an
    answer of two empty lists.

    :param transport: Sends the requests.
    :param app: The Twitch app.
    :param token: Its app token.
    :param appids: The appids, at most :data:`IGDB_BATCH` of them.
    :return: One answer per appid, in the order given, but for an appid whose own answer was
        full; and a failure for each such appid.
    :raise RequestFailedError: When a request failed: no answer of the batch comes.
    """
    headers = {
        "Client-ID": app.client_id,
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    failures: list[RequestFailedError] = []
    return await _halving(transport, headers, appids, failures), failures


async def _halving(
    transport: Transport,
    headers: Mapping[str, str],
    appids: Sequence[int],
    failures: MutableSequence[RequestFailedError],
) -> list[Answer]:
    """
    Ask about a batch, asking again in halves while an answer may have been cut short.

    :param transport: Sends the requests.
    :param headers: The client ID, the token, and JSON asked for.
    :param appids: The appids.
    :param failures: Where the failure of one appid whose answer was full goes.
    :return: One answer per appid, in the order given, but those that failed.
    :raise RequestFailedError: When a request failed.
    """
    try:
        return await _batch(transport, headers, appids)
    except _FullAnswerError as full:
        if len(appids) == 1:
            reason = f"HTTP 200 with {IGDB_LIMIT} rows for app {appids[0]}, IGDB's most,"
            failures.append(
                RequestFailedError("POST", full.endpoint, status=200, reason=reason, attempts=1)
            )
            return []
    half = len(appids) // 2
    first = await _halving(transport, headers, appids[:half], failures)
    return [*first, *await _halving(transport, headers, appids[half:], failures)]
