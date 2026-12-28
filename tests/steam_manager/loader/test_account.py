"""Tests for turning an account's public lists into rows, against recorded lists."""

import json
from collections import Counter
from pathlib import Path
from typing import Final

from steam_manager.loader.account import (
    applied,
    categories,
    followed,
    ignored,
    library_collections,
    wishlist,
)
from steam_manager.loader.rows import Findings, Rows
from steam_manager.steam.models.account import (
    AppliedTagsAnswer,
    FollowedAppsAnswer,
    LibraryCollectionsAnswer,
    StoreUserdataAnswer,
    WishlistAnswer,
    WishlistCategoriesAnswer,
    WishlistMembership,
)

FIXTURES: Final = Path(__file__).parents[2] / "fixtures" / "steam"
"""The recorded Steam answers."""
ACCOUNT: Final = FIXTURES / "account"
"""The recorded answers of a signed-in account."""


def test_the_wishlist_keeps_steams_order() -> None:
    """Positions count from 1 in Steam's order, and an unranked app has no priority."""
    answer = WishlistAnswer.model_validate_json((FIXTURES / "wishlist.json").read_bytes())
    rows, findings = Rows(), Findings()

    wishlist(answer, rows, findings)

    assert rows.tables["wishlist_item"] == [
        {"appid": 620, "position": 1, "priority": 1, "date_added": "2023-11-14 22:13:20"},
        {"appid": 400, "position": 2, "priority": 2, "date_added": "2023-11-15 22:13:20"},
        {"appid": 70, "position": 3, "priority": None, "date_added": "2023-11-16 22:13:20"},
    ]
    assert findings.unknown == Counter()


def test_followed_apps() -> None:
    """Each followed app is a row."""
    answer = FollowedAppsAnswer.model_validate_json((FIXTURES / "followed_apps.json").read_bytes())
    rows, findings = Rows(), Findings()

    followed(answer, rows, findings)

    assert rows.tables["followed_app"] == [{"appid": 620}, {"appid": 400}, {"appid": 70}]
    assert findings.unknown == Counter()


def test_an_empty_answer_gives_no_rows() -> None:
    """An answer without its response object lists nothing."""
    rows = Rows()

    wishlist(WishlistAnswer(), rows, Findings())
    followed(FollowedAppsAnswer(), rows, Findings())

    assert not rows.tables


def test_ignored_reasons_read_as_the_notebook_wrote_them() -> None:
    """Reasons 0 and 2 are named as Augmented Steam documents them; any other keeps its number."""
    answer = StoreUserdataAnswer.model_validate_json(
        (ACCOUNT / "store_userdata.json").read_bytes()
    )
    rows, findings = Rows(), Findings()

    ignored(answer, rows, findings)

    assert rows.tables["ignored_app"] == [
        {"appid": 492140, "reason": "7"},
        {"appid": 1172470, "reason": "not interested"},
        {"appid": 2073850, "reason": "owned elsewhere"},
    ]
    assert findings.unknown == Counter()


def test_a_userdata_field_nothing_declares_is_reported() -> None:
    """Only the ignored apps are stored, but a key Steam adds is still reported."""
    data = json.loads((ACCOUNT / "store_userdata.json").read_bytes())
    data["rgSomethingNew"] = [1]
    rows, findings = Rows(), Findings()

    ignored(StoreUserdataAnswer.model_validate(data), rows, findings)

    assert findings.unknown == Counter({"store_userdata.rgSomethingNew": 1})


def test_each_vote_on_a_tag_is_a_row() -> None:
    """A tag the user applied and one they reported differ by the vote, with the page's names."""
    answer = AppliedTagsAnswer.model_validate_json((ACCOUNT / "applied_tags.json").read_bytes())
    rows, findings = Rows(), Findings()

    applied(620, answer, rows, findings)

    assert rows.tables["applied_tag"] == [
        {"appid": 620, "tagid": 1664, "name": "Puzzle", "vote": "applied"},
        {"appid": 620, "tagid": 21, "name": "Adventure", "vote": "reported"},
    ]
    assert findings.unknown == Counter()


def test_a_field_steam_adds_to_the_users_tags_is_reported() -> None:
    """What says no more than the vote isn't stored, but a field nothing declares is counted."""
    answer = AppliedTagsAnswer.model_validate({"user_tags": [{"tagid": 1664, "votes": 3}]})
    rows, findings = Rows(), Findings()

    applied(620, answer, rows, findings)

    assert findings.unknown == Counter({"applied_tags.user_tags[].votes": 1})


def wishlist_categories() -> WishlistCategoriesAnswer:
    """
    Read the recorded wishlist categories.

    :return: They, validated.
    """
    return WishlistCategoriesAnswer.model_validate_json(
        (ACCOUNT / "wishlist_categories.json").read_bytes()
    )


def memberships() -> list[WishlistMembership]:
    """
    Read the recorded memberships, one per wishlisted app as the archive keeps them.

    :return: They, validated.
    """
    found = json.loads((ACCOUNT / "wishlist_sorted_filtered.json").read_bytes())
    return [WishlistMembership.model_validate(item) for item in found["response"]["items"]]


def test_categories_and_their_memberships() -> None:
    """Each category is a row, and each wishlisted app's place in one is a row."""
    rows, findings = Rows(), Findings()

    categories(
        wishlist_categories(), rows, findings, memberships=memberships(), wishlisted={620, 400, 70}
    )

    assert rows.tables["wishlist_category"] == [
        {"categoryid": 100001, "name": "Category 1", "notification_opt_in": False},
        {"categoryid": 100002, "name": "Category 2", "notification_opt_in": True},
    ]
    assert rows.tables["wishlist_item_category"] == [
        {"appid": 620, "categoryid": 100001},
        {"appid": 620, "categoryid": 100002},
        {"appid": 400, "categoryid": 100001},
    ]
    assert findings.unknown == Counter()
    assert not +findings.mismatches


def test_a_category_count_that_disagrees_is_reported() -> None:
    """A count its memberships don't give, as when a delisted app's are missing, is counted."""
    rows, findings = Rows(), Findings()

    categories(
        wishlist_categories(), rows, findings, memberships=memberships()[1:], wishlisted={400, 70}
    )

    assert +findings.mismatches == Counter({"wishlist_categories.item_count": 2})


def test_memberships_off_the_wishlist_are_left_out_uncounted() -> None:
    """
    An app the wishlist no longer holds, or a category Steam no longer lists, gets no row.

    The archive keeps an app's last answer after it leaves the wishlist, so only the category
    contradicts anything.
    """
    rows, findings = Rows(), Findings()
    stray = WishlistMembership(appid=400, category_ids=(100003,))

    categories(
        wishlist_categories(),
        rows,
        findings,
        memberships=[*memberships(), stray],
        wishlisted={400, 70},
    )

    assert rows.tables["wishlist_item_category"] == [{"appid": 400, "categoryid": 100001}]
    assert findings.mismatches["wishlist_item_categories.on_wishlist"] == 0
    assert findings.mismatches["wishlist_item_categories.category_ids"] == 1


def test_library_collections_give_a_row_per_app() -> None:
    """An app has a row in each collection; a deleted, a dynamic and EA Play's own give none."""
    answer = LibraryCollectionsAnswer.model_validate_json(
        (ACCOUNT / "library_collections.json").read_bytes()
    )
    rows, findings = Rows(), Findings()

    library_collections(answer, rows, findings)

    assert [tuple(row.values()) for row in rows.tables["library_collection_app"]] == [
        (550, "uc-AAAAAAAAAAAA", "Co-op"),
        (620, "uc-AAAAAAAAAAAA", "Co-op"),
        (620, "favorite", "Favorites"),
    ]
    assert findings.unknown == Counter()


def test_a_new_field_of_a_collection_is_reported() -> None:
    """A field the client starts to write is counted, and the collection's apps are stored."""
    value = '{"id": "favorite", "name": "Favorites", "added": [620], "colour": "red"}'
    answer = LibraryCollectionsAnswer.model_validate({"entries": [{"value": value, "new": 1}]})
    rows, findings = Rows(), Findings()

    library_collections(answer, rows, findings)

    assert findings.unknown == Counter(
        {"library_collections.entries[].new": 1, "library_collections.entries[].value.colour": 1}
    )
    assert len(rows.tables["library_collection_app"]) == 1
