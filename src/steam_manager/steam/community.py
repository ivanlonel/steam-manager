"""Ask the Steam community: who a profile is, and the public lists of an account."""

import re
from typing import TYPE_CHECKING, Final

from steam_manager.answers import Answer, Kind
from steam_manager.steam.webapi import call, refusal, response_answer

if TYPE_CHECKING:
    import httpx2

    from steam_manager.transport import Transport

COMMUNITY: Final = "https://steamcommunity.com"
"""The host of community profiles."""
PROFILE_INTERVAL: Final = 1.0
"""Seconds before a profile lookup, done once per profile."""
LIST_INTERVAL: Final = 1.0
"""Seconds before an account's list, asked once per sync."""

STEAMID64_DIGITS: Final = 17
"""The digits of a SteamID64."""
INDIVIDUAL_BASE: Final = 76561197960265728
"""The SteamID64 of account 0 of an individual: every person's ID adds a 32-bit account id."""

_PROFILE_URL: Final = re.compile(
    r"(?:https?://)?(?:www\.)?steamcommunity\.com/(profiles|id)/([A-Za-z0-9_-]+)(?:[/?#].*)?",
    re.IGNORECASE,
)
_VANITY_NAME: Final = re.compile(r"(?!\d+$)[A-Za-z0-9_-]+")  # digits alone are a bad SteamID
# Read with a regular expression, not an XML parser: the answer comes from the network.
_STEAMID_ELEMENT: Final = re.compile(rf"<steamID64>(\d{{{STEAMID64_DIGITS}}})</steamID64>")


def _steamid(text: str) -> int | None:
    """
    Read *text* as an individual's SteamID64.

    :param text: Candidate digits.
    :return: The SteamID64, or ``None`` when *text* isn't one.
    """
    if not (len(text) == STEAMID64_DIGITS and text.isascii() and text.isdigit()):
        return None
    steamid = int(text)
    return steamid if INDIVIDUAL_BASE < steamid < INDIVIDUAL_BASE + 2**32 else None


class ProfileNotFoundError(ValueError):
    """The text given names no Steam profile."""

    def __init__(self, profile: str) -> None:
        """
        Name the text that matched no profile.

        :param profile: The SteamID64, profile URL or vanity name given.
        """
        # The message never shows a query string or fragment: a pasted URL can carry a token.
        shown = re.split(r"[?#]", profile, maxsplit=1)[0]
        super().__init__(f"no Steam profile matches {shown!r}")
        self.profile: str = profile
        """The SteamID64, profile URL or vanity name given."""


def _profile_xml(response: httpx2.Response) -> str | None:
    """
    Tell why an answer to a profile lookup isn't the profile's XML, such as a rate-limit page.

    :param response: The answer.
    :return: Why it is a failure, or ``None`` when it holds a SteamID or Steam's error element.
    """
    if "<steamID64>" in response.text or "<error>" in response.text:
        return None
    return "not a profile's XML"


async def resolve_steamid(transport: Transport, profile: str) -> int:
    """
    Find the SteamID64 of a profile, given that ID, the profile's URL or its vanity name.

    :param transport: Sends the lookup a vanity URL needs.
    :param profile: A SteamID64, a ``steamcommunity.com/profiles/<id>`` URL, a
        ``steamcommunity.com/id/<name>`` vanity URL, or its bare name.
    :return: The SteamID64.
    :raise ProfileNotFoundError: When *profile* is none of those, or no profile has the vanity.
    :raise FetchError: When the lookup gets no answer, or only pages that aren't the XML.
    """
    text = profile.strip()
    if (steamid := _steamid(text)) is not None:
        return steamid
    if (url := _PROFILE_URL.fullmatch(text)) is not None:
        kind, name = url.groups()
    elif _VANITY_NAME.fullmatch(text):
        kind, name = "id", text
    else:
        raise ProfileNotFoundError(profile)
    if kind.lower() == "profiles":
        if (steamid := _steamid(name)) is not None:
            return steamid
        raise ProfileNotFoundError(profile)
    response = await transport.get(
        f"{COMMUNITY}/id/{name}",
        interval=PROFILE_INTERVAL,
        params={"xml": "1"},
        check=_profile_xml,
    )
    # A vanity nobody has comes back as a 200 holding an <error> element.
    found = _STEAMID_ELEMENT.search(response.text)
    if found is None or (steamid := _steamid(found.group(1))) is None:
        raise ProfileNotFoundError(profile)
    return steamid


async def wishlist(transport: Transport, steamid: int, *, token: str | None = None) -> Answer:
    """
    Fetch an account's wishlist, which needs no login when the profile is public.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64.
    :param token: The account's access token, which reads a private profile's wishlist too.
    :return: The answer, keyed by *steamid*.
    """
    params = {"steamid": str(steamid)} | ({} if token is None else {"access_token": token})
    response = await call(
        transport,
        "IWishlistService",
        "GetWishlist",
        interval=LIST_INTERVAL,
        params=params,
        # Signed out, how Steam answers for a private profile's wishlist isn't known.
        check=None if token is None else refusal,
    )
    return response_answer(Kind.WISHLIST, response, key=str(steamid))


async def followed_apps(transport: Transport, steamid: int) -> Answer:
    """
    Fetch the apps an account follows, which needs no login.

    :param transport: Sends the request.
    :param steamid: The account's SteamID64.
    :return: The answer, keyed by *steamid*.
    """
    response = await call(
        transport,
        "IStoreService",
        "GetGamesFollowed",
        interval=LIST_INTERVAL,
        params={"steamid": str(steamid)},
    )
    return response_answer(Kind.FOLLOWED_APPS, response, key=str(steamid))
