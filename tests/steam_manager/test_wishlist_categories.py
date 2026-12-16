"""Tests for the wishlist's categories: reading them, and finding one by its name."""

import asyncio
import re
from typing import TYPE_CHECKING

import pytest

from steam_manager.organize.common import UserDataError
from steam_manager.profiles import open_profile
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.sync import Step, sync
from steam_manager.wishlist_categories import (
    Category,
    CategoryChange,
    categories,
    change_of,
    find_category,
)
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


@pytest.mark.parametrize(
    ("name", "asked"),
    [
        ("Co-op ", "co-op"),
        ("Play  together", "play together"),
        ("Play\N{NO-BREAK SPACE}together", "Play together"),
        ("E\N{COMBINING ACUTE ACCENT}pico", "\N{LATIN SMALL LETTER E WITH ACUTE}pico"),
    ],
)
def test_a_category_is_found_whatever_its_spaces_and_accents(
    profile: OpenProfile, name: str, asked: str
) -> None:
    """A name that looks the same is the same one: creating it again couldn't be undone."""
    load(profile, {7: FakeCategory(name, {620}), 8: FakeCategory("Duo", set())})

    found = find_category(profile.engine, asked)

    assert found is not None
    assert (found.categoryid, found.name) == (7, name)
    assert change_of(profile.engine, asked, to=asked).needed
    with pytest.raises(UserDataError, match=r"^the wishlist has a category called .* already$"):
        change_of(profile.engine, "Duo", to=asked)


COOP = Category(7, "Co-op", notifies=False, apps=frozenset({620}))
"""A category, its notifications off."""


@pytest.mark.parametrize(
    ("to", "lines", "done"),
    [
        (
            "Duo",
            ["Rename the wishlist category Co-op to Duo."],
            "Renamed the wishlist category Co-op to Duo.",
        ),
        (
            True,
            ["Turn the notifications of the wishlist category Co-op on."],
            "Turned the notifications of the wishlist category Co-op on.",
        ),
    ],
)
def test_a_change_of_a_category_names_the_old_and_the_new(
    *, to: str | bool, lines: list[str], done: str
) -> None:
    """A rename can be undone from what the preview says, as no log keeps it."""
    change = CategoryChange(COOP, to)

    assert (change.needed, change.lines(), change.done()) == (True, lines, done)


@pytest.mark.parametrize(
    ("to", "line"),
    [
        ("Co-op", "Nothing to change: at the last sync, it was already called Co-op."),
        (False, "Nothing to change: at the last sync, its notifications were already off."),
    ],
)
def test_a_category_already_so_needs_no_change(*, to: str | bool, line: str) -> None:
    """The preview says so in one line, and nothing is to be sent."""
    change = CategoryChange(COOP, to)

    assert (change.needed, change.lines()) == (False, [line])


def test_change_of_finds_the_category_and_cleans_the_name(profile: OpenProfile) -> None:
    """Another case of its own name is a new name for a category."""
    load(profile, {7: FakeCategory("Co-op", {620})})

    assert change_of(profile.engine, " co-op ", to=" CO-OP ") == CategoryChange(COOP, "CO-OP")
    assert change_of(profile.engine, "Co-op", to=True) == CategoryChange(COOP, to=True)


@pytest.mark.parametrize(
    ("name", "to", "message"),
    [
        ("Trio", "Four", "no wishlist category is called Trio"),
        ("Trio", True, "no wishlist category is called Trio"),
        ("Co-op", " ", "a wishlist category needs a name"),
        ("Co-op", "duo", "the wishlist has a category called Duo already"),
        ("Co-op", "a\x1bb", "a wishlist category's name can't hold a control character"),
    ],
)
def test_change_of_refuses_what_cant_be(
    profile: OpenProfile, name: str, *, to: str | bool, message: str
) -> None:
    """Two categories of one name couldn't be told apart, so Steam isn't asked for that."""
    load(profile, {7: FakeCategory("Co-op", {620}), 8: FakeCategory("Duo", set())})

    with pytest.raises(UserDataError, match=re.escape(message)):
        change_of(profile.engine, name, to=to)
