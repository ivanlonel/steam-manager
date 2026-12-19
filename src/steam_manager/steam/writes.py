"""
Change the signed-in account's lists on Steam, and the tags it applies to apps.

Its lists are its wishlist, with the wishlist's categories, its follows and its ignores.
"""

import json
import secrets
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NamedTuple, Self

import httpx2

from steam_manager.steam.account import ACCOUNT_INTERVAL
from steam_manager.steam.webapi import STORE, call, is_json
from steam_manager.transport import endpoint_of

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from steam_manager.transport import Transport

__all__ = [
    "ABOUT_ONE_APP",
    "CATEGORY_BATCH",
    "IgnoreReason",
    "Sorted",
    "StoreLogin",
    "TagVote",
    "WriteRefusedError",
    "add_to_wishlist",
    "follow",
    "ignore",
    "notify_category",
    "remove_from_wishlist",
    "rename_category",
    "reorder_wishlist",
    "sort_in_category",
    "vote_tag",
]

_NO_SUCH_APP: Final = "no such app"
"""Why Steam refuses an app it doesn't have."""
_NO_CHANGE: Final = "nothing changed"
"""Why it refuses to follow an app already followed, or to unfollow one that isn't."""
_WISHLIST_REFUSALS: Final = {"2": "already on it", "42": "already off it", "8": _NO_SUCH_APP}
"""Why it refuses a wishlist write, by its ``x-eresult`` (recorded live on 2026-12-15)."""
ABOUT_ONE_APP: Final = frozenset({_NO_CHANGE, *_WISHLIST_REFUSALS.values()})
"""The refusals that tell of one app alone, so that Steam may well take the next."""
CATEGORY_BATCH: Final = 256
"""The most apps one request sorts into a category, as the store's wishlist page sends them."""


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


class TagVote(StrEnum):
    """What the user told Steam of a tag on an app, as the database keeps it."""

    APPLIED = "applied"
    """It fits the app: the user applied it."""
    REPORTED = "reported"
    """It is wrong for the app: the user reported it."""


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


class Sorted(NamedTuple):
    """What Steam made of apps put in a category, or taken out of it."""

    categoryid: int
    """The category, which the request created when it named a new one."""
    failed: frozenset[int]
    """The apps it passed over, such as one off the wishlist; not those already so."""


class WriteRefusedError(Exception):
    """Steam refused to change an app, a category or the wishlist's order: it stays as it was."""

    def __init__(self, response: httpx2.Response, what: str, reason: str) -> None:
        """
        Name the endpoint and what it refused, never the URL's query string.

        :param response: Steam's answer.
        :param what: What it refused, such as ``app 620``.
        :param reason: Why, as far as the answer tells.
        """
        super().__init__(f"{endpoint_of(response.url)} refused {what}: {reason}")
        self.reason: str = reason
        """Why, as far as the answer tells."""
        self.outright: bool = response.headers.get("x-eresult", "1") != "1"
        """Whether Steam said no, rather than yes, or nothing, without telling what it did."""


async def _write_wishlist(
    transport: Transport,
    method: str,
    token: str,
    asked: Mapping[str, object],
    *,
    what: str,
    refusals: Mapping[str, str] = MappingProxyType({}),
    retry: bool = True,
) -> httpx2.Response:
    """
    Send one of the wishlist's writes.

    :param transport: Sends the request.
    :param method: The method.
    :param token: The account's access token.
    :param asked: The method's input.
    :param what: What it changes, for a refusal to name.
    :param refusals: What is known of its refusals, by ``x-eresult``.
    :param retry: Whether to send it again when it fails.
    :return: Steam's answer.
    :raise WriteRefusedError: When Steam refused it.
    """
    response = await call(
        transport,
        "IWishlistService",
        method,
        interval=ACCOUNT_INTERVAL,
        input_json=asked,
        params={"access_token": token},
        post=True,
        retry=retry,
    )
    if (eresult := response.headers.get("x-eresult")) != "1":
        reason = "no EResult" if eresult is None else refusals.get(eresult, f"EResult {eresult}")
        raise WriteRefusedError(response, what, reason)
    return response


async def add_to_wishlist(transport: Transport, token: str, appid: int) -> None:
    """
    Put an app on the account's wishlist, unranked and dated today.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param appid: The app.
    :raise WriteRefusedError: When Steam refused it: it is on it already, or there is no such
        app.
    """
    await _write_wishlist(
        transport,
        "AddToWishlist",
        token,
        {"appid": appid},
        what=f"app {appid}",
        refusals=_WISHLIST_REFUSALS,
    )


async def remove_from_wishlist(transport: Transport, token: str, appid: int) -> None:
    """
    Take an app off the account's wishlist, its rank, date and categories with it.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param appid: The app.
    :raise WriteRefusedError: When Steam refused it, such as one already off it.
    """
    await _write_wishlist(
        transport,
        "RemoveFromWishlist",
        token,
        {"appid": appid},
        what=f"app {appid}",
        refusals=_WISHLIST_REFUSALS,
    )


async def sort_in_category(
    transport: Transport, token: str, appids: Sequence[int], category: int | str, *, remove: bool
) -> Sorted:
    """
    Put wishlisted apps in a category, or take them out of it, all in one request.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param appids: The apps, up to :data:`CATEGORY_BATCH`.
    :param category: The category's id, or the name of one to create. Steam can't delete a
        category, so one that exists is never named, and a request that names one isn't tried
        again: its answer may be all that was lost.
    :param remove: Whether to take them out.
    :return: The category, and the apps Steam passed over.
    :raise WriteRefusedError: When Steam refused the request whole.
    """
    which: dict[str, object] = (
        {"category_name": category} if isinstance(category, str) else {"categoryid": str(category)}
    )
    what = f"category {category}"
    response = await _write_wishlist(
        transport,
        "SetWishlistItemCategoryBulk",
        token,
        {"appids": list(appids), **which, "remove": remove},
        what=what,
        retry=not isinstance(category, str),
    )
    answer = response.json()["response"]
    try:
        categoryid = int(answer["category"]["categoryid"])
    except (KeyError, TypeError, ValueError) as error:
        raise WriteRefusedError(response, what, "no category in the answer") from error
    return Sorted(categoryid, frozenset(answer.get("appids_failed") or ()))


async def rename_category(transport: Transport, token: str, categoryid: int, name: str) -> None:
    """
    Give one of the wishlist's categories another name.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param categoryid: The category.
    :param name: The new name.
    :raise WriteRefusedError: When Steam refused it.
    """
    asked = {"categoryid": str(categoryid), "name": name}
    what = f"category {categoryid}"
    await _write_wishlist(transport, "RenameWishlistCategory", token, asked, what=what)


async def notify_category(transport: Transport, token: str, categoryid: int, *, on: bool) -> None:
    """
    Turn the notifications about a category's apps on or off.

    :param transport: Sends the request.
    :param token: The account's access token.
    :param categoryid: The category.
    :param on: Whether to turn them on.
    :raise WriteRefusedError: When Steam refused it.
    """
    asked = {"categories": [{"categoryid": str(categoryid), "notification_opt_in": on}]}
    what = f"category {categoryid}"
    await _write_wishlist(transport, "SetWishlistCategoryNotifications", token, asked, what=what)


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
        raise WriteRefusedError(response, "the order", f"EResult {result}")


async def _write_store(
    transport: Transport,
    path: str,
    login: StoreLogin,
    appid: int,
    fields: Mapping[str, str],
    *,
    allow: Collection[int] = (),
    check: Callable[[httpx2.Response], str | None] = is_json,
) -> httpx2.Response:
    """
    Send one of the store's writes; a page in place of its JSON is an outage, and retried.

    :param transport: Sends the request.
    :param path: The endpoint's path in the store.
    :param login: What signs it in.
    :param appid: The app.
    :param fields: The form's other fields.
    :param allow: Statuses besides 2xx that are answers about the app.
    :param check: Tells an outage from such an answer.
    :return: Steam's answer.
    """
    return await transport.post(
        f"{STORE}/{path}",
        interval=ACCOUNT_INTERVAL,
        data={"sessionid": login.sessionid, "appid": str(appid), **fields},
        headers=login.headers(),
        allow=allow,
        check=check,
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
        "explore/followgame/",
        login,
        appid,
        {} if on else {"unfollow": "1"},
        allow=(absent, unchanged),
    )
    if response.json() is not True:
        reason = _NO_SUCH_APP if response.status_code == absent else _NO_CHANGE
        raise WriteRefusedError(response, f"app {appid}", reason)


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
        transport, "recommended/ignorerecommendation/", login, appid, fields
    )
    if response.json() != {"success": True}:
        raise WriteRefusedError(response, f"app {appid}", "no reason given")


def _eresult(response: httpx2.Response) -> str | None:
    """
    Read the number Steam refuses a tag with, all that the body of its 500 holds.

    :param response: The answer.
    :return: The number, or ``None`` when the body holds anything else.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    number = str(body) if isinstance(body, (str, int)) else ""
    return number if number.isdecimal() else None


def _tag_answer(response: httpx2.Response) -> str | None:
    """
    Tell whether Steam answered about the tag: a 500 is a refusal only with Steam's number.

    :param response: The answer.
    :return: ``None`` when it did, else what is wrong with the answer.
    """
    if response.is_success:
        return is_json(response)
    return None if _eresult(response) else "no EResult"


async def vote_tag(
    transport: Transport,
    login: StoreLogin,
    appid: int,
    tag: str,
    *,
    tagid: int | None,
    vote: TagVote | None,
) -> int:
    """
    Apply a tag to an app, report it as wrong for the app, or withdraw either.

    Each sets what the account says of the tag there, so one sent again changes nothing more.
    Steam takes one for an app it doesn't have too: only the app's page tells what it did.

    :param transport: Sends the request.
    :param login: What signs it in to the store.
    :param appid: The app.
    :param tag: The tag's name.
    :param tagid: Its id, or ``None`` for a name Steam doesn't list.
    :param vote: What to say of it, or ``None`` to withdraw what was said.
    :return: The tag's id, as Steam answers with it.
    :raise WriteRefusedError: When Steam refused it, or answered about another tag or none.
    """
    fields = {"tag": tag}
    if tagid is not None:
        fields["tagid"] = str(tagid)
    if vote is None:
        fields["withdraw"] = "1"
    elif vote is TagVote.REPORTED:
        fields["reporttype"] = "2"
    response = await _write_store(
        transport,
        "tagdata/tagapp",
        login,
        appid,
        fields,
        allow=(httpx2.codes.INTERNAL_SERVER_ERROR,),
        check=_tag_answer,
    )
    what = f"app {appid}"
    if not response.is_success:
        raise WriteRefusedError(response, what, f"EResult {_eresult(response)}")
    try:
        taken = int(response.json()["tagid"])
    except (KeyError, TypeError, ValueError) as error:
        raise WriteRefusedError(response, what, "no tag in the answer") from error
    if not taken:
        raise WriteRefusedError(response, what, "no tag in the answer")
    if tagid not in {None, taken}:
        raise WriteRefusedError(response, what, "it took another tag")
    return taken
