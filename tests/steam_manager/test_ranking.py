"""Tests for working out the wishlist's new order, and the one an undo puts back."""

import json
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import insert

from steam_manager.db.schema.account import WishlistItem
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.user_tables import SteamWrite
from steam_manager.organize.common import UserDataError
from steam_manager.ranking import (
    RANK_ACTION,
    keep_places,
    kept_ranks,
    last_ranking,
    order_before,
    plan_ranking,
)
from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

    from sqlalchemy import Engine

PRIORITIES: Final = {10: 1, 20: 2, 30: 4, 40: None, 50: None}
"""The test wishlist: Steam's numbers skip 3, and two apps are unranked, so 30 is third."""


RENUMBERED: Final = (
    "keep their rank but are renumbered, as Steam's numbers skip some or are missing."
)
"""How the preview tells of the apps sent without moving."""


@pytest.fixture(name="engine")
def engine_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Open a database whose wishlist is :data:`PRIORITIES`, the unranked 50 added before 40.

    :param tmp_path: Where the file goes.
    :yield: Its engine.
    """
    with first_opened(tmp_path / "steam.sqlite") as engine:
        with engine.begin() as connection:
            for position, (appid, priority) in enumerate(PRIORITIES.items()):
                name = None if appid == 50 else f"App {appid}"
                connection.execute(insert(App).values(appid=appid, name=name))
                connection.execute(
                    insert(WishlistItem).values(
                        appid=appid,
                        position=position,
                        priority=priority,
                        date_added=f"2026-01-{30 - appid // 2:02} 00:00:00",
                    )
                )
        yield engine


def log(
    engine: Engine, at: str, before: Mapping[int, int | None], *, outcome: str = "done"
) -> None:
    """
    Log a ranking.

    :param engine: The database.
    :param at: When it was sent.
    :param before: The apps it sent, each with the number Steam had for it.
    :param outcome: What became of it.
    """
    rows = [
        {
            "written_at": at,
            "action": RANK_ACTION,
            "appid": appid,
            "outcome": outcome,
            "before": json.dumps({"priority": priority}),
            "rank": rank,
        }
        for rank, (appid, priority) in enumerate(before.items(), start=1)
    ]
    with engine.begin() as connection:
        connection.execute(insert(SteamWrite), rows)


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("1-3, 5", [range(1, 4), range(5, 6)]),
        ("1 - 20,101-150", [range(1, 21), range(101, 151)]),
        ("2-4,3-9", [range(2, 5), range(3, 10)]),
        ("7-7,", [range(7, 8)]),
        ("", []),
        (" ", []),
    ],
)
def test_kept_ranks(text: str, kept: list[range]) -> None:
    """Ranges and single ranks are separated by commas, and an empty text keeps none."""
    assert kept_ranks(text) == kept


@pytest.mark.parametrize("bad", ["20-1", "0", "0-5", "abc", "1-2-3", "-5", "1.5", "9" * 5000])
def test_kept_ranks_refuses_what_is_no_range(bad: str) -> None:
    """A part that is no range from 1 up is named, rather than skipped."""
    with pytest.raises(UserDataError, match="isn't a range of ranks") as caught:
        kept_ranks(f"1-3,{bad}")

    assert f'"{bad[:20]}' in str(caught.value)
    assert len(str(caught.value)) < 200


@pytest.mark.parametrize(
    ("kept", "expected"),
    [
        ("", [50, 40, 30, 20, 10]),
        ("1", [10, 50, 40, 30, 20]),
        ("3", [50, 40, 30, 20, 10]),  # third on the page, though Steam's number for it is 4
        ("4", [40, 30, 20, 50, 10]),  # unranked, and fourth by its date
        ("1-2,2-3", [10, 20, 30, 50, 40]),
        ("4-900", [30, 20, 10, 50, 40]),
        ("900-950", [50, 40, 30, 20, 10]),
    ],
)
def test_keep_places_moves_the_others_around_the_kept(
    engine: Engine, kept: str, expected: list[int]
) -> None:
    """An app at a kept rank stays there, and the others take the other ranks in order."""
    assert keep_places(engine, [50, 40, 30, 20, 10], kept_ranks(kept)) == expected


def test_keep_places_names_each_wishlisted_app_once(engine: Engine) -> None:
    """Whatever the sort names, the order holds the whole wishlist: the apps left out go last."""
    assert keep_places(engine, [99, 30, 30], []) == [30, 10, 20, 50, 40]


def test_plan_ranking_tells_what_moves_from_what_is_renumbered(engine: Engine) -> None:
    """Closing a gap sends an app that keeps its rank, as does giving an unranked one a number."""
    plan = plan_ranking(engine, [20, 10, 30, 50, 40])

    assert [(app.appid, app.rank, app.now, app.priority) for app in plan.apps] == [
        (20, 1, 2, 2),
        (10, 2, 1, 1),
        (30, 3, 3, 4),
        (50, 4, 4, None),
        (40, 5, 5, None),
    ]
    assert [app.appid for app in plan.moved] == [20, 10]
    assert [app.appid for app in plan.sent] == [20, 10, 30, 50, 40]


def test_plan_ranking_skips_apps_gone_and_puts_the_new_last(engine: Engine) -> None:
    """The order may be older than the wishlist: only its apps are ranked, every one of them."""
    plan = plan_ranking(engine, [99, 40, 20])

    assert [app.appid for app in plan.apps] == [40, 20, 10, 30, 50]


def test_a_plan_shows_the_first_moves_and_counts_the_rest(engine: Engine) -> None:
    """The preview gives new and old ranks, and says why apps that don't move are sent too."""
    with engine.begin() as connection:
        for appid in range(100, 111):
            connection.execute(insert(App).values(appid=appid, name=f"App {appid}"))
            connection.execute(
                insert(WishlistItem).values(appid=appid, position=appid, priority=appid)
            )
    last = [10, 20, 30, *range(110, 99, -1), 50, 40]

    assert plan_ranking(engine, last).lines() == [
        "As of the last sync, 10 of 16 apps change rank:",
        "  4. 110 App 110, now 14",
        "  5. 109 App 109, now 13",
        "  6. 108 App 108, now 12",
        "  7. 107 App 107, now 11",
        "  8. 106 App 106, now 10",
        "  10. 104 App 104, now 8",
        "  11. 103 App 103, now 7",
        "  12. 102 App 102, now 6",
        "  13. 101 App 101, now 5",
        "  14. 100 App 100, now 4",
        f"4 others {RENUMBERED}",
        "The write log keeps the old order, which an undo puts back.",
    ]
    assert plan_ranking(engine, [*last[:3], *last[4:], last[3]]).lines()[11] == "  ...and 3 more"
    assert plan_ranking(engine, last).lines(named=0) == [
        "As of the last sync, 10 of 16 apps change rank.",
        f"4 others {RENUMBERED}",
        "The write log keeps the old order, which an undo puts back.",
    ]


def test_a_plan_that_moves_nothing_says_so(engine: Engine) -> None:
    """Renumbering alone is told apart from a wishlist that is in order already."""
    assert plan_ranking(engine, [10, 20, 30, 50, 40]).lines() == [
        "As of the last sync, no app changes rank.",
        f"3 others {RENUMBERED}",
        "The write log keeps the old order, which an undo puts back.",
    ]
    assert plan_ranking(engine, [20, 10, 30, 50, 40]).lines()[:3] == [
        "As of the last sync, 2 of 5 apps change rank:",
        "  1. 20 App 20, now 2",
        "  2. 10 App 10, now 1",
    ]


def test_a_plan_with_nothing_to_send(engine: Engine) -> None:
    """A wishlist numbered from 1 in this very order needs no request."""
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE wishlist_item SET priority = 3 WHERE appid = 30")
        connection.exec_driver_sql("DELETE FROM wishlist_item WHERE appid IN (40, 50)")

    plan = plan_ranking(engine, [10, 20, 30])

    assert plan.sent == []
    assert plan.lines() == [
        "Nothing to change: at the last sync, the wishlist was in this order already."
    ]


def test_an_app_without_a_name_is_named_as_elsewhere(engine: Engine) -> None:
    """An app no source names yet shows so; one the family shares can have the library's name."""
    order = [50, 10, 20, 30, 40]
    assert plan_ranking(engine, order).lines()[1] == "  1. 50 (not fetched yet), now 4"

    with engine.begin() as connection:
        connection.execute(insert(OwnedGame).values(appid=50, library_name="Shared"))

    assert plan_ranking(engine, order).lines()[1] == "  1. 50 Shared, now 4"


def test_ranking_needs_a_wishlist(tmp_path: Path) -> None:
    """With no app on the wishlist there is nothing to preview, and a sync may bring some."""
    with (
        first_opened(tmp_path / "steam.sqlite") as engine,
        pytest.raises(UserDataError, match="there is no wishlist to rank yet") as caught,
    ):
        plan_ranking(engine, [10])

    assert caught.value.advice == "run steam-manager sync wishlist"


def fetched(engine: Engine, at: str) -> None:
    """
    Record when the wishlist the database holds was fetched, as a load does.

    :param engine: The database.
    :param at: When, as ISO 8601 text.
    """
    answer = {"source": "steam", "kind": "wishlist", "key": "1", "country": ""}
    with engine.begin() as connection:
        connection.execute(insert(LoadedAnswer).values(**answer, fetched_at=at, describes=False))


@pytest.mark.parametrize("outcome", ["done", "unanswered", "failed: HTTP 500"])
@pytest.mark.parametrize("at", ["2026-12-16T09:59:59.900000+00:00", "2026-12-16T10:00:00+00:00"])
def test_a_wishlist_older_than_its_last_write_is_refused(
    engine: Engine, at: str, outcome: str
) -> None:
    """A run cut off before it fetched the list again left the old one, whose ranks mislead."""
    fetched(engine, at)
    log(engine, "2026-12-16 08:00:00", {20: 1, 10: 2})
    log(engine, "2026-12-16 10:00:00", {20: 2, 10: 1}, outcome=outcome)

    for work in (order_before, lambda engine: keep_places(engine, [50], [])):
        with pytest.raises(UserDataError, match="fetched before the last Steam write") as caught:
            work(engine)
        assert caught.value.advice == "run steam-manager sync wishlist"


@pytest.mark.parametrize(
    ("at", "rank"), [("2026-12-16T10:00:00.7+00:00", {10: 2}), ("2026-12-16T10:00:01+00:00", {})]
)
def test_a_wishlist_fetched_after_its_last_write_is_ranked(
    engine: Engine, at: str, rank: dict[int, int]
) -> None:
    """One fetched within the second of the write is the new one when it shows a rank it gave."""
    fetched(engine, at)
    log(engine, "2026-12-16 10:00:00", rank or {20: 2}, outcome="unanswered")
    with engine.begin() as connection:
        # Another list's write, later, says nothing of the wishlist.
        follow = {"written_at": "2026-12-16 11:00:00", "action": "follow", "appid": 10}
        connection.execute(insert(SteamWrite).values(**follow, outcome="done"))

    assert keep_places(engine, [50], [])[0] == 50


LOST: Final = ("unanswered", "failed: HTTP 500", "failed: EResult None")
"""What the log says of a ranking with no answer, or one that tells nothing: it may be taken."""


@pytest.mark.parametrize("outcome", [*LOST, "failed: EResult 15"])
def test_an_undo_needs_a_ranking_that_steam_took(engine: Engine, outcome: str) -> None:
    """A ranking the wishlist shows nothing of, and whose answer didn't come, changed nothing."""
    log(engine, "2026-12-16 10:00:00", {20: 2, 10: 1}, outcome=outcome)

    assert last_ranking(engine) is None
    with pytest.raises(UserDataError, match="the write log holds no ranking to undo"):
        order_before(engine)


@pytest.mark.parametrize("outcome", LOST)
def test_an_undo_finds_a_ranking_whose_answer_was_lost(engine: Engine, outcome: str) -> None:
    """Steam took it after all when the wishlist, fetched since, shows a rank it gave."""
    log(engine, "2026-12-16 09:00:00", {20: 1, 10: 2})
    log(engine, "2026-12-16 10:00:00", {10: 2, 20: 1}, outcome=outcome)

    assert last_ranking(engine) == "2026-12-16 10:00:00"
    assert order_before(engine)[:2] == [20, 10]


def test_an_undo_passes_over_a_ranking_steam_refused(engine: Engine) -> None:
    """Steam said no: a rank the wishlist shows since came from its own page, not from that."""
    log(engine, "2026-12-16 09:00:00", {20: 1, 10: 2})
    log(engine, "2026-12-16 10:00:00", {10: 2, 20: 1}, outcome="failed: EResult 15")

    assert last_ranking(engine) == "2026-12-16 09:00:00"


def test_an_undo_puts_back_the_order_before_the_last_ranking(engine: Engine) -> None:
    """The log's numbers sort the apps it sent, and Steam's own the rest; a failed one is none."""
    log(engine, "2026-12-16 09:00:00", {30: 1, 10: 9})
    log(engine, "2026-12-16 10:00:00", {10: 3, 20: None, 30: 1})
    log(engine, "2026-12-16 11:00:00", {20: 2, 10: 1}, outcome="failed: HTTP 500")

    assert last_ranking(engine) == "2026-12-16 10:00:00"
    # 30 and 10 by the log; 50, 40 and 20 unranked, by the dates they were added.
    assert order_before(engine) == [30, 10, 50, 40, 20]
