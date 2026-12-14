"""Tests for what the commands and the server run with: choosing the profile, and the date."""

import shutil
from datetime import UTC, date, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from steam_manager.actions.context import PROFILE_ENV, Context, ProfileChoiceError
from steam_manager.profiles import SETTINGS_FILE
from tests._fakes import MemoryStore
from tests.steam_manager.cli.conftest import GABEN, OTHER, add_profile

if TYPE_CHECKING:
    from collections.abc import Mapping
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

    from steam_manager.transport import Transport


def unused() -> AbstractAsyncContextManager[Transport]:
    """
    Stand in for the connection of a command that never talks to Steam.

    :return: Nothing: it fails the test.
    """
    pytest.fail("the command talked to Steam")


def context(home: Path, environ: Mapping[str, str] | None = None) -> Context:
    """
    Make the context of a command that never talks to Steam.

    :param home: The data folder.
    :param environ: The environment.
    :return: The context.
    """
    return Context(home, environ or {}, unused, lambda: datetime.now(UTC), MemoryStore, str)


def test_one_profile_is_implied(home: Path) -> None:
    """With a single profile, a command needs no choice."""
    folder = add_profile(home)

    assert context(home).profile(None) == folder


def test_no_profile_says_how_to_add_one(home: Path) -> None:
    """A first run is told to add a profile, and nothing is created."""
    with pytest.raises(ProfileChoiceError, match="profile add"):
        context(home).profile(None)

    assert not home.exists()


def test_several_profiles_need_a_choice(home: Path) -> None:
    """Without a choice among several, the error names each, and how to choose."""
    add_profile(home)
    add_profile(home, OTHER)

    with pytest.raises(ProfileChoiceError, match=f"--profile.*{PROFILE_ENV}") as caught:
        context(home).profile(None)

    assert str(GABEN) in str(caught.value)
    assert str(OTHER) in str(caught.value)


def test_an_unknown_profile_is_refused(home: Path) -> None:
    """A SteamID with no profile names the ones there are."""
    add_profile(home)

    with pytest.raises(ProfileChoiceError, match=str(GABEN)) as caught:
        context(home).profile(str(OTHER))

    assert str(OTHER) in str(caught.value)


def test_an_unknown_profile_from_the_environment_names_the_variable(home: Path) -> None:
    """A SteamID the environment chose, with no profile, is named as the variable's."""
    add_profile(home)

    with pytest.raises(ProfileChoiceError, match=f"{OTHER} \\(from {PROFILE_ENV}\\)") as caught:
        context(home, {PROFILE_ENV: str(OTHER)}).profile(None)

    assert str(GABEN) in str(caught.value)


def test_an_unknown_profile_from_the_option_names_no_variable(home: Path) -> None:
    """A SteamID given with --profile isn't blamed on the environment."""
    add_profile(home)

    with pytest.raises(ProfileChoiceError) as caught:
        context(home, {PROFILE_ENV: str(GABEN)}).profile(str(OTHER))

    assert PROFILE_ENV not in str(caught.value)


def test_the_environment_chooses_the_profile(home: Path) -> None:
    """STEAM_MANAGER_PROFILE chooses when --profile doesn't, and --profile wins."""
    add_profile(home)
    other = add_profile(home, OTHER)

    assert context(home, {PROFILE_ENV: str(OTHER)}).profile(None) == other
    assert context(home, {PROFILE_ENV: str(OTHER)}).profile(str(GABEN)) == home / str(GABEN)


def test_a_profile_is_chosen_without_reading_the_others(home: Path) -> None:
    """Another profile's broken settings don't stop a command on this one."""
    add_profile(home)
    broken = add_profile(home, OTHER)
    (broken / SETTINGS_FILE).write_text("{", encoding="utf-8")

    assert context(home).profile(str(GABEN)) == home / str(GABEN)


def test_the_choices_are_the_folders(home: Path) -> None:
    """A copied profile folder is a choice of its own, named as its folder is."""
    folder = add_profile(home)
    shutil.copytree(folder, home / f"{GABEN}.bak")

    with pytest.raises(ProfileChoiceError, match=rf"{GABEN}, {GABEN}\.bak$"):
        context(home).profile(None)


@pytest.mark.parametrize(
    ("moment", "today"),
    [
        # Past midnight in UTC, still the evening before three hours west of it.
        (datetime(2027, 1, 1, 1, tzinfo=UTC), date(2026, 12, 31)),
        (datetime(2027, 1, 1, 3, tzinfo=UTC), date(2027, 1, 1)),
    ],
)
def test_today_is_the_local_date(home: Path, moment: datetime, today: date) -> None:
    """The day a change is dated is the computer's, not UTC's."""
    west = Context(
        home, {}, unused, lambda: moment, MemoryStore, str, zone=timezone(timedelta(hours=-3))
    )

    assert west.today() == today
