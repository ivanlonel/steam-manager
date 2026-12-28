"""Tests for the account list models, against fixtures written by hand: no account's data."""

import json
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from pydantic import ValidationError

from steam_manager.steam.models.account import (
    AchievementProgressItem,
    AppliedTagsAnswer,
    FollowedAppsAnswer,
    GameNotesAnswer,
    GamesWithNotesAnswer,
    LastPlayedTimesAnswer,
    LibraryCollectionEntry,
    LibraryCollectionsAnswer,
    OwnedGamesAnswer,
    PrivateAppsAnswer,
    StoreUserdataAnswer,
    WishlistAnswer,
    WishlistCategoriesAnswer,
    WishlistMembership,
)
from steam_manager.steam.models.base import unknown_fields

if TYPE_CHECKING:
    from steam_manager.steam.models.base import SteamModel

FIXTURES: Final = Path(__file__).parents[3] / "fixtures" / "steam"
"""The Steam answers, recorded or written."""


def test_the_wishlist_is_fully_declared() -> None:
    """A wishlist item has its app, rank and date; rank 0 is unranked."""
    answer = WishlistAnswer.model_validate_json((FIXTURES / "wishlist.json").read_bytes())

    assert unknown_fields(answer) == []
    assert answer.response is not None
    assert [item.priority for item in answer.response.items] == [1, 2, 0]


def test_the_followed_apps_are_fully_declared() -> None:
    """Followed apps are a list of appids."""
    answer = FollowedAppsAnswer.model_validate_json((FIXTURES / "followed_apps.json").read_bytes())

    assert unknown_fields(answer) == []
    assert answer.response is not None
    assert answer.response.appids == (620, 400, 70)


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("owned_games", OwnedGamesAnswer),
        ("last_played_times", LastPlayedTimesAnswer),
        ("private_apps", PrivateAppsAnswer),
        ("store_userdata", StoreUserdataAnswer),
        ("store_userdata_refused", StoreUserdataAnswer),
        ("wishlist_categories", WishlistCategoriesAnswer),
        ("games_with_notes", GamesWithNotesAnswer),
        ("game_notes", GameNotesAnswer),
        ("applied_tags", AppliedTagsAnswer),
        ("library_collections", LibraryCollectionsAnswer),
    ],
)
def test_each_recorded_answer_validates_with_no_unknown_fields(
    name: str, model: type[SteamModel]
) -> None:
    """Every field the spike saw is declared, the userdata's too, so none is reported unknown."""
    answer = model.model_validate_json((FIXTURES / "account" / f"{name}.json").read_bytes())

    assert unknown_fields(answer) == []


@pytest.mark.parametrize(
    ("name", "key", "model"),
    [
        ("wishlist_sorted_filtered", "items", WishlistMembership),
        ("achievement_progress", "achievement_progress", AchievementProgressItem),
    ],
)
def test_each_archived_item_validates_with_no_unknown_fields(
    name: str, key: str, model: type[SteamModel]
) -> None:
    """An answer archived one item at a time is modeled one item at a time."""
    found = json.loads((FIXTURES / "account" / f"{name}.json").read_bytes())

    items = [model.model_validate(item) for item in found["response"][key]]

    assert [unknown_fields(item) for item in items] == [[] for _ in items]


def test_ignored_apps_map_an_appid_to_its_reason() -> None:
    """``rgIgnoredApps`` keys appids as text; a refused token sends ``[]`` in its place."""
    found, refused = (
        StoreUserdataAnswer.model_validate_json(
            (FIXTURES / "account" / f"{name}.json").read_bytes()
        )
        for name in ("store_userdata", "store_userdata_refused")
    )

    assert found.rgIgnoredApps == {492140: 7, 1172470: 0, 2073850: 2}
    assert not refused.rgIgnoredApps


def test_category_ids_sent_as_text_are_numbers() -> None:
    """Wishlist categories and their memberships come as text, and are read as numbers."""
    categories = WishlistCategoriesAnswer.model_validate_json(
        (FIXTURES / "account" / "wishlist_categories.json").read_bytes()
    )
    found = json.loads((FIXTURES / "account" / "wishlist_sorted_filtered.json").read_bytes())
    memberships = [WishlistMembership.model_validate(item) for item in found["response"]["items"]]

    assert categories.response is not None
    assert [category.categoryid for category in categories.response.categories] == [
        100001,
        100002,
    ]
    assert [item.category_ids for item in memberships] == [(100001, 100002), (100001,), ()]


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"key": "user-collections.favorite"}, id="neither"),
        pytest.param({"value": None}, id="no collection in it"),
        pytest.param(
            {"value": '{"id": "favorite", "name": "Favorites", "added": []}', "is_deleted": True},
            id="both",
        ),
    ],
)
def test_an_entry_has_a_collection_or_is_deleted(entry: dict[str, object]) -> None:
    """An entry that is neither, or both, isn't of the shape the client writes, so it's refused."""
    with pytest.raises(ValidationError, match="either a collection or the mark"):
        LibraryCollectionEntry.model_validate(entry)
