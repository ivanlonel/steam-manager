"""Ask Augmented Steam's server what it gathers about an app beyond Steam."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from pydantic import Field

from steam_manager.answers import Answer, Kind
from steam_manager.steam.models.base import SteamModel
from steam_manager.steam.webapi import is_json

if TYPE_CHECKING:
    import httpx2

    from steam_manager.transport import Transport

__all__ = [
    "API",
    "AUGMENTED_ALL_INTERVAL",
    "AUGMENTED_INTERVAL",
    "AUGMENTED_STEAM",
    "MAX_HOUR_WAIT",
    "AugmentedAppAnswer",
    "Hltb",
    "Players",
    "Reviews",
    "Score",
    "Wsgf",
    "augmented_app",
]

AUGMENTED_STEAM: Final = "augmented_steam"
"""The source of the answers the server sends."""
API: Final = "https://api.augmentedsteam.com"
"""The server the Augmented Steam extension asks; it takes no key."""
AUGMENTED_INTERVAL: Final = 1.0
"""
Seconds between two apps: the server publishes no limit, and an app it hasn't cached costs it
several requests of its own.
"""
AUGMENTED_ALL_INTERVAL: Final = 18.0
"""Seconds between requests that stay within the server's 200 an hour: 3,600 / 200."""
MAX_HOUR_WAIT: Final = 3900.0
"""The longest ``Retry-After`` waited out: the server's hour, with five minutes to spare."""


class Players(SteamModel):
    """How many play the app, as IsThereAnyDeal counts them."""

    recent: int | None = None
    """How many played it lately; Steam's current count is stored instead."""
    peak_today: int | None = None
    """The most who played it at once today."""
    peak_all: int | None = None
    """The most who ever played it at once."""


class Wsgf(SteamModel):
    """The Widescreen Gaming Forum's grades of the app, each as the forum writes it."""

    url: str | None = None
    """The forum's page about the app."""
    wide: str | None = None
    """Its grade on a widescreen display."""
    ultrawide: str | None = None
    """Its grade on an ultrawide display."""
    multi_monitor: str | None = None
    """Its grade across several monitors."""
    four_k: str | None = Field(default=None, alias="4k")
    """Its grade at 4K; the server names it ``4k``."""


class Hltb(SteamModel):
    """HowLongToBeat's times, in whole minutes; the server sends ``None`` for no time."""

    story: int | None = None
    """The main story."""
    extras: int | None = None
    """The main story and its extras."""
    complete: int | None = None
    """Everything, as completionists play it."""
    url: str | None = None
    """HowLongToBeat's page about the app."""


class Score(SteamModel):
    """A site's score of the app."""

    score: int | None = None
    """The score, out of 100."""
    verdict: str | None = None
    """The site's word for it, such as ``Strong``."""
    url: str | None = None
    """The site's page about the app."""


class Reviews(SteamModel):
    """Scores from outside Steam."""

    metauser: Score | None = None
    """Metacritic's users' score; Steam carries Metacritic's critics' score."""
    opencritic: Score | None = None
    """OpenCritic's score."""


class AugmentedAppAnswer(SteamModel):
    """
    What the server says about one app; it answers even for an app it doesn't know.

    Each section is sent, if only as ``null``: an answer missing one is malformed.
    """

    family_sharing: bool | None
    """
    Whether the app can be shared with family. Not stored: the server says so for every app
    its exclusion list lacks, unknown apps among them, and Steam's store category says it.
    """
    players: Players | None
    """How many play the app."""
    wsgf: Wsgf | None
    """The widescreen grades, when the forum has a page about the app."""
    hltb: Hltb | None
    """HowLongToBeat's times, when it knows the app."""
    reviews: Reviews | None
    """Scores from outside Steam."""


def _has_sections(response: httpx2.Response) -> str | None:
    """
    Reject an answer that isn't JSON, or lacks one of the sections the server always sends.

    :param response: The answer.
    :return: Why it is rejected, or ``None``.
    """
    if (problem := is_json(response)) is not None:
        return problem
    body = response.json()
    found = body if isinstance(body, dict) else {}
    # pylint: disable-next=not-an-iterable  # pydantic's model_fields is a dict on the class
    missing = [name for name in AugmentedAppAnswer.model_fields if name not in found]
    return f"no {', '.join(missing)}" if missing else None


async def augmented_app(
    transport: Transport, appid: int, *, interval: float = AUGMENTED_INTERVAL
) -> Answer:
    """
    Fetch what the server gathers about one app.

    :param transport: Sends the request.
    :param appid: The app.
    :param interval: The seconds to leave after the previous request to the server.
    :return: The answer, keyed by *appid*.
    :raise ThrottledError: When the server's hourly limit is spent: the caller waits it out.
    """
    response = await transport.get(
        f"{API}/app/{appid}/v2", interval=interval, check=_has_sections, waits_out=True
    )
    return Answer(
        AUGMENTED_STEAM, Kind.AUGMENTED_APP, str(appid), "", response.text, datetime.now(UTC)
    )
