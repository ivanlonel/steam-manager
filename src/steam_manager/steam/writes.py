"""Change the signed-in account's lists on Steam: its wishlist, followed and ignored apps."""

import json
import secrets
from dataclasses import dataclass, field
from enum import IntEnum
from typing import TYPE_CHECKING, Final, Self

import httpx2

from steam_manager.steam.account import ACCOUNT_INTERVAL
from steam_manager.steam.webapi import STORE, call, is_json
from steam_manager.transport import endpoint_of

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from steam_manager.transport import Transport

__all__ = [
    "ABOUT_ONE_APP",
    "IgnoreReason",
    "StoreLogin",
    "WriteRefusedError",
    "add_to_wishlist",
    "follow",
    "ignore",
    "remove_from_wishlist",
    "reorder_wishlist",
]

_NO_SUCH_APP: Final = "no such app"
"""Why Steam refuses an app it doesn't have."""
_NO_CHANGE: Final = "nothing changed"
"""Why it refuses to follow an app already followed, or to unfollow one that isn't."""
_WISHLIST_REFUSALS: Final = {"2": "already on it", "42": "already off it", "8": _NO_SUCH_APP}
"""Why it refuses a wishlist write, by its ``x-eresult`` (recorded live on 2026-12-15)."""
ABOUT_ONE_APP: Final = frozenset({_NO_CHANGE, *_WISHLIST_REFUSALS.values()})
"""The refusals that tell of one app alone, so that Steam may well take the next."""


class IgnoreReason(IntEnum):
    """Why an app is ignored, by Steam's number."""

    NOT_INTERESTED = 0
    """The user isn't interested in it."""
    OWNED_ELSEWHERE = 2
    """The user has it on another store or console."""

    @property
    def label(self) -> str:
        """The reason in words, as the database keeps it."""
        return self.name.lower().replace("_", " ")


@dataclass(frozen=True, slots=True)
class StoreLogin:
    """What signs a change in to the store: the account's token, and a session of its own."""

    steamid: int
    """The account's SteamID64."""
    token: str = field(repr=False)
    """Its access token."""
    sessionid: str = field(repr=False)
    """The session, any text: the store only checks that the cookie and the form agree."""

    @classmethod
    def new(cls, steamid: int, token: str) -> Self:
        """
        Draw a session for an account.

        :param steamid: The account's SteamID64.
        :param token: Its access token.
        :return: The login.
        """
        return cls(steamid, token, secrets.token_hex(12))

    def headers(self) -> dict[str, str]:
        """
        Write the login as the cookies the store reads.

        :return: The ``Cookie`` header.
        """
        cookies = f"steamLoginSecure={self.steamid}%7C%7C{self.token}; sessionid={self.sessionid}"
        return {"Cookie": cookies}


class WriteRefusedError(Exception):
    """Steam refused to change one app, or the wishlist's order, which stays as it was."""

    def __init__(self, response: httpx2.Response, appid: int | None, reason: str) -> None:
        """
        Name the endpoint and the app, never the URL's query string.

        :param response: Steam's answer.
        :param appid: The app, or ``None`` for the whole order.
        :param reason: Why, as far as the answer tells.
        """
        what = "the order" if appid is None else f"app {appid}"
        super().__init__(f"{endpoint_of(response.url)} refused {what}: {reason}")
        self.appid: int | None = appid
        """The app, or ``None`` for the whole order."""
        self.reason: str = reason
        """Why, as far as the answer tells."""


async def _write_wishlist(transport: Transport, method: str, token: str, appid: int) -> None:
    """
    Send one of the wishlist's writes.

    :param transport: Sends the request.
    :param method: The method.
    :param token: The account's access token.
    :param appid: The app.
    :raise WriteRefusedError: When Steam refused the app.
    """
    response = await call(
        transport,
        "IWishlistService",
        method,
        interval=ACCOUNT_INTERVAL,
        input_json={"appid": appid},
        params={"access_token": token},
        post=True,
    )
    if (eresult := response.headers.get("x-eresult")) != "1":
        reason = _WISHLIST_REFUSALS.get(eresult or "", f"EResult {eresult}")
        raise WriteRefusedError(response, appid, reason)


async def add_to_wishlist(transport: Transport, token: str, appid: int) -> None:
    """
    Put an app on the account's wishlist, unranked and dated today.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param appid: The app.
    :raise WriteRefusedError: When Steam refused it: it is on it already, or there is no such
        app.
    """
    await _write_wishlist(transport, "AddToWishlist", token, appid)


async def remove_from_wishlist(transport: Transport, token: str, appid: int) -> None:
    """
    Take an app off the account's wishlist, its rank, date and categories with it.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param appid: The app.
    :raise WriteRefusedError: When Steam refused it, such as one already off it.
    """
    await _write_wishlist(transport, "RemoveFromWishlist", token, appid)


async def reorder_wishlist(
    transport: Transport, login: StoreLogin, ranks: Mapping[int, int]
) -> None:
    """
    Give apps of the account's wishlist new ranks, all in one request, as the store's page does.

    Steam leaves the apps not named as they are, and passes over one no longer on the wishlist.

    :param transport: Sends the request.
    :param login: What signs it in to the store.
    :param ranks: Each app's rank, from 1; 0 unranks one.
    :raise WriteRefusedError: When Steam refused the order, as it does without the login.
    """
    pairs = [{"appid": appid, "priority": rank} for appid, rank in ranks.items()]
    response = await transport.post(
        f"{STORE}/wishlist/action",
        interval=ACCOUNT_INTERVAL,
        content=json.dumps({"m": "Reorder", "mp": [pairs]}, separators=(",", ":")),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "x-valve-request-type": "mutationAction",
            **login.headers(),
        },
        check=is_json,
    )
    answer = response.json()
    data = answer.get("data") if isinstance(answer, dict) else None
    if (result := data.get("result") if isinstance(data, dict) else None) != 1:
        raise WriteRefusedError(response, None, f"EResult {result}")


async def _write_store(
    transport: Transport,
    path: str,
    login: StoreLogin,
    appid: int,
    fields: Mapping[str, str],
    *,
    allow: Collection[int] = (),
) -> httpx2.Response:
    """
    Send one of the store's writes; a page in place of its JSON is an outage, and retried.

    :param transport: Sends the request.
    :param path: The endpoint's path in the store.
    :param login: What signs it in.
    :param appid: The app.
    :param fields: The form's other fields.
    :param allow: Statuses besides 2xx that are answers about the app.
    :return: Steam's answer.
    """
    return await transport.post(
        f"{STORE}/{path}/",
        interval=ACCOUNT_INTERVAL,
        data={"sessionid": login.sessionid, "appid": str(appid), **fields},
        headers=login.headers(),
        allow=allow,
        check=is_json,
    )


async def follow(transport: Transport, login: StoreLogin, appid: int, *, on: bool) -> None:
    """
    Follow an app, or stop following it.

    :param transport: Sends the request.
    :param login: What signs it in to the store.
    :param appid: The app.
    :param on: Whether to follow it.
    :raise WriteRefusedError: When Steam refused it: no such app, or one already so, which it
        answers with a 500.
    """
    absent, unchanged = httpx2.codes.NOT_FOUND, httpx2.codes.INTERNAL_SERVER_ERROR
    response = await _write_store(
        transport,
        "explore/followgame",
        login,
        appid,
        {} if on else {"unfollow": "1"},
        allow=(absent, unchanged),
    )
    if response.json() is not True:
        reason = _NO_SUCH_APP if response.status_code == absent else _NO_CHANGE
        raise WriteRefusedError(response, appid, reason)


async def ignore(
    transport: Transport, login: StoreLogin, appid: int, reason: IgnoreReason | None
) -> None:
    """
    Ignore an app, or stop ignoring it; one already ignored takes the new reason.

    :param transport: Sends the request.
    :param login: What signs it in to the store.
    :param appid: The app.
    :param reason: Why it is ignored, or ``None`` to stop ignoring it.
    :raise WriteRefusedError: When Steam refused it.
    """
    fields = {"remove": str(int(reason is None)), "ignore_reason": str(int(reason or 0))}
    response = await _write_store(
        transport, "recommended/ignorerecommendation", login, appid, fields
    )
    if response.json() != {"success": True}:
        raise WriteRefusedError(response, appid, "no reason given")
