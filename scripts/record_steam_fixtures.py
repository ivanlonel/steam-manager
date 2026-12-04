"""
Record the Steam answers in tests/fixtures/steam/: public store data only, never account data.

Run it by hand, on the network: ``uv run python scripts/record_steam_fixtures.py``. It writes
each answer as indented JSON, then prints which case each store item covers, so an app that no
longer shows its case can be swapped. Name store items, such as ``620-BR 19500-US``, to record
only those: a run without names rewrites every file STORE_ITEMS names, values the tests pin
included. The wishlist and followed-apps fixtures are written by hand instead: they would hold
an account's data.
"""

import asyncio
import contextlib
import json
import re
import sys
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Final

from steam_manager.steam.reviews import app_reviews, review_histogram
from steam_manager.steam.store import (
    app_genres,
    current_players,
    get_items,
    list_apps,
    store_categories,
    tag_list,
)
from steam_manager.transport import Transport, make_client

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

FIXTURES: Final = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "steam"
"""Where the fixtures go."""
STORE_ITEMS: Final[dict[str, str]] = {
    "620-BR": "Portal 2: a paid game with packages, bundles, trailers and requirements",
    "620-US": "Portal 2 again, priced in dollars",
    "570-BR": "Dota 2: a free game",
    "2778580-BR": "Elden Ring: Shadow of the Erdtree: a DLC",
    "108600-BR": "Project Zomboid: an Early Access game",
    "546560-BR": "Half-Life: Alyx: VR only",
    "1778820-BR": "Tekken 8: a season pass",
    "1172470-BR": "Apex Legends: anticheat details",
    "2073850-BR": "The Finals: generative AI declared",
    "12170-BR": "Grand Theft Auto (1997): delisted, sold by neither store",
    "19500-BR": "Eternity's Child: not sold in Brazil",
    "19500-US": "Eternity's Child: sold in the US, with a price",
    "2919080-BR": "Overlay Playtest: a playtest",
}
"""The store items recorded, as ``<appid>-<country>``, with the case each stands for."""
NAME: Final = re.compile(r"(\d+)-([A-Z]{2})")
"""A store item's name: its appid and the store country it is asked in."""


def save(name: str, body: str) -> None:
    """
    Write an answer's JSON, indented, under :data:`FIXTURES`.

    :param name: The path below :data:`FIXTURES`, such as ``store_item/620-BR.json``.
    :param body: The answer's JSON text.
    """
    path = FIXTURES / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
    path.write_text(f"{text}\n", encoding="utf-8", newline="\n")


def without_reviews(body: str) -> str:
    """
    Empty the review list and the cursor of a ``GetAppReviews`` answer, keeping its totals.

    :param body: The answer's JSON text.
    :return: The same answer without the review, whose author is another account, and without
        the cursor that points past it.
    """
    answer = json.loads(body)
    answer["response"]["reviews"] = []
    answer["response"]["cursor"] = ""
    return json.dumps(answer)


def cases(item: Mapping[str, object]) -> list[str]:
    """
    Name the cases a store item shows, so a fixture that stopped showing its case is noticed.

    :param item: A store item.
    :return: The cases, such as ``early access`` or ``success 15``.
    """
    extra = item.get("extra_details")
    details = extra if isinstance(extra, dict) else {}
    platforms = item.get("platforms")
    included = item.get("included_items")
    shown = {
        f"type {item.get('type')}": True,
        f"success {item.get('success')}": item.get("success") != 1,
        "free": bool(item.get("is_free")),
        "early access": bool(item.get("is_early_access")),
        "vr": isinstance(platforms, dict) and "vr_support" in platforms,
        "season pass": "season_pass" in details,
        "anticheat": "anticheat" in details,
        "generative AI": "ai_generation_service" in details,
        "bundles": isinstance(included, dict) and bool(included.get("included_bundles")),
    }
    return [name for name, present in shown.items() if present]


def parse(names: Iterable[str]) -> list[tuple[str, int]]:
    """
    Read store items' names, ordered by country.

    :param names: Names such as ``620-BR``.
    :return: Each item's country and appid.
    :raise SystemExit: When a name isn't an appid, a hyphen and a country.
    """
    found: list[tuple[str, int]] = []
    for name in names:
        if not (match := NAME.fullmatch(name)):
            message = f"{name} isn't <appid>-<country>, such as 620-BR"
            raise SystemExit(message)
        found.append((match[2], int(match[1])))
    return sorted(found)


async def record(names: Iterable[str], *, everything: bool) -> None:
    """
    Record the named store items, and every other fixture when asked to.

    :param names: The store items, such as ``620-BR``.
    :param everything: Whether to record the lookups, the light entry, the reviews, the review
        histogram and the players too.
    """
    async with make_client() as client:
        transport = Transport(client)
        for country, items in groupby(parse(names), key=lambda item: item[0]):
            appids = [appid for _, appid in items]
            async for answer in get_items(transport, appids, country=country):
                save(f"store_item/{answer.key}-{country}.json", answer.body)
                print(f"{answer.key}-{country}", ", ".join(cases(json.loads(answer.body))))
        if not everything:
            return
        async with contextlib.aclosing(list_apps(transport, country="BR")) as listing:
            light = await anext(listing)  # the first app of the first page is enough
        save(f"store_item_light/{light.key}-BR.json", light.body)
        save("store_categories.json", (await store_categories(transport)).body)
        save("tags.json", (await tag_list(transport)).body)
        save("app_genres-620.json", (await app_genres(transport, 620, country="BR")).body)
        reviews = await app_reviews(transport, 620, purchase_type=0)
        save("app_reviews-620-0.json", without_reviews(reviews.body))
        save("review_histogram-620.json", (await review_histogram(transport, 620)).body)
        save("current_players-570.json", (await current_players(transport, 570)).body)


if __name__ == "__main__":
    asyncio.run(record(sys.argv[1:] or list(STORE_ITEMS), everything=len(sys.argv) == 1))
