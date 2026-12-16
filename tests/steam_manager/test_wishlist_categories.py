"""Tests for the wishlist's categories: reading them, and finding one by its name."""

import asyncio
from typing import TYPE_CHECKING

import pytest

from steam_manager.organize.common import UserDataError
from steam_manager.profiles import open_profile
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.sync import Step, sync
from steam_manager.wishlist_categories import Category, categories, find_category
from tests.steam_manager._database import portal_profile
from tests.steam_manager._steam import TOKEN, FakeCategory, FakeSteam, fake_transport

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

    from steam_manager.profiles import OpenProfile


@pytest.fixture(name="profile")
def profile_fixture(tmp_path: Path) -> Generator[OpenProfile]:
    """
    Open a profile that no sync filled yet.

    :param tmp_path: The data folder.
    :yield: The open profile.
    """
    with open_profile(portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)) as opened:
        yield opened


def load(profile: OpenProfile, found: Mapping[int, FakeCategory]) -> None:
    """
    Load a wishlist of Portal 2 (620) and Portal (400) with its categories.

    :param profile: The profile.
    :param found: The categories, by id.
    """
    steam = FakeSteam(wishlist=[620, 400], categories=found)
    steps = {Step.WISHLIST}
    asyncio.run(sync(profile, fake_transport(steam), steps=steps, access_token=TOKEN))


def test_categories_come_by_name_with_their_apps(profile: OpenProfile) -> None:
    """An empty category is one too, and its notifications are told."""
    load(profile, {9: FakeCategory("Duo", set(), notifies=True), 7: FakeCategory("co-op", {620})})

    assert categories(profile.engine) == [
        Category(7, "co-op", notifies=False, apps=frozenset({620})),
        Category(9, "Duo", notifies=True, apps=frozenset()),
    ]


def test_categories_no_sync_has_fetched_arent_none(profile: OpenProfile) -> None:
    """A sync without a sign-in never asks for them, so the advice alone can't promise them."""
    asyncio.run(sync(profile, fake_transport(FakeSteam()), steps={Step.WISHLIST}))

    with pytest.raises(UserDataError) as caught:
        categories(profile.engine)

    assert str(caught.value) == "no signed-in sync has fetched the wishlist's categories yet"
    assert caught.value.advice == "run steam-manager sync wishlist"


def test_a_category_is_found_whatever_the_case(profile: OpenProfile) -> None:
    """The exact name comes first, so two that differ by case alone can both be named."""
    load(
        profile,
        {
            7: FakeCategory("Co-op", set()),
            8: FakeCategory("CO-OP", set()),
            9: FakeCategory("Duo", set()),
        },
    )

    found = [find_category(profile.engine, name) for name in ("CO-OP", "Co-op", "duo", "Trio")]

    assert [each and each.categoryid for each in found] == [8, 7, 9, None]


@pytest.mark.parametrize(
    ("names", "asked"), [(("Co-op", "CO-OP"), "co-op"), (("Duo", "Duo"), "Duo")]
)
def test_a_name_two_categories_share_is_refused(
    profile: OpenProfile, names: tuple[str, str], asked: str
) -> None:
    """Which one was meant isn't known, and Steam tells them apart only by id."""
    load(profile, {7: FakeCategory(names[0], set()), 8: FakeCategory(names[1], set())})

    with pytest.raises(UserDataError) as caught:
        find_category(profile.engine, asked)

    assert str(caught.value) == (
        f"2 wishlist categories are called {asked}: rename one on the store's page"
    )
