"""Tests for finding a tag by its name."""

from typing import TYPE_CHECKING

import pytest

from steam_manager.applied_tags import AppTags, FoundTag, find_tag, known_tags, tags_of
from steam_manager.organize.common import UserDataError
from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from sqlalchemy import Engine

TAGS = (
    "INSERT INTO tag VALUES (1664, 'Puzzle'), (1685, 'Co-op'), (7, NULL), (21, 'RPG'),"
    " (1743, 'Combat'), (3993, 'Combat'), (5000, '1984')"
)
"""Tags Steam lists, one without a name, and two that share one, as in French."""
VOTES = (
    "INSERT INTO applied_tag VALUES (620, 90001, 'Portals  & cake', 'applied'),"
    " (620, 90002, 'rpg', 'applied'), (620, 8, NULL, 'applied')"
)
"""Tags of the user's that Steam doesn't list, one a listed tag's name in another case."""


@pytest.fixture(name="engine")
def engine_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Open a database that holds those tags, as a sync of the app 620 leaves it.

    :param tmp_path: The folder.
    :yield: The database.
    """
    with first_opened(tmp_path / "steam.sqlite") as engine:
        with engine.begin() as connection:
            for statement in (
                "INSERT INTO loaded_answer VALUES ('steam', 'tags', '', '', '2026-12-17', 0)",
                "INSERT INTO app (appid) VALUES (620), (400)",
                TAGS,
                VOTES,
            ):
                connection.exec_driver_sql(statement)
        yield engine


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("Puzzle", FoundTag(1664, "Puzzle")),
        ("pUZZLE", FoundTag(1664, "Puzzle")),
        ("portals & cake", FoundTag(90001, "Portals  & cake")),
        ("rpg", FoundTag(90002, "rpg")),  # the exact one, though Steam lists another
        ("Rpg", FoundTag(21, "RPG")),  # neither is exact: the one Steam lists
        ("Puzle", None),
        ("3993", FoundTag(3993, "Combat")),
        ("1984", FoundTag(5000, "1984")),  # a name before a number
        ("7", None),
    ],
)
def test_a_tag_is_found_by_its_name(engine: Engine, name: str, found: FoundTag | None) -> None:
    """The exact name wins, then one alike but for its case or spaces, Steam's own first."""
    assert find_tag(engine, name) == found


@pytest.mark.parametrize("name", ["Combat", "combat "])
def test_a_name_two_tags_share_is_refused(engine: Engine, name: str) -> None:
    """Either could be meant, and a tag is a public vote: their numbers tell them apart."""
    with pytest.raises(UserDataError) as caught:
        find_tag(engine, name)

    assert str(caught.value) == ("2 tags are called Combat: name one by its number, 1743 or 3993")


def test_no_tag_is_known_before_a_sync(tmp_path: Path) -> None:
    """With Steam's tags never fetched, a name isn't called unknown: what to run is said."""
    with (
        first_opened(tmp_path / "steam.sqlite") as engine,
        pytest.raises(UserDataError, match="no sync has fetched Steam's tags yet") as caught,
    ):
        find_tag(engine, "Puzzle")

    assert caught.value.advice == "run steam-manager sync lookups"


def test_known_tags_are_steams_and_the_users(engine: Engine) -> None:
    """Each name is offered once, whatever the case's order, and a nameless tag isn't."""
    assert known_tags(engine) == [
        "1984",
        "Co-op",
        "Combat",
        "Portals  & cake",
        "Puzzle",
        "RPG",
        "rpg",
    ]


@pytest.mark.parametrize("name", ["", "  ", "Puz\x1bzle"])
def test_a_tag_no_change_can_name_isnt_offered(engine: Engine, name: str) -> None:
    """A blank name, or one with a control character, would be refused once chosen."""
    with engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO tag VALUES (6000, ?)", (name,))

    assert name not in known_tags(engine)


def test_tags_of_an_app_tell_what_the_user_said_of_each(engine: Engine) -> None:
    """The app's own come heaviest first, without those reported, which can't be again."""
    with engine.begin() as connection:
        for statement in (
            "INSERT INTO loaded_answer VALUES ('steam', 'applied_tags', '620', '', '2026', 0)",
            "INSERT INTO app_tag VALUES (620, 1685, 10), (620, 1664, 90), (620, 21, 50)",
            "INSERT INTO app_tag VALUES (620, 7, 99), (400, 1664, 5)",
            "INSERT INTO applied_tag VALUES (620, 21, 'RPG', 'reported')",
        ):
            connection.exec_driver_sql(statement)

    assert tags_of(engine, 620) == AppTags(
        read=True,
        applied=[FoundTag(90001, "Portals  & cake"), FoundTag(90002, "rpg")],
        reported=[FoundTag(21, "RPG")],
        shown=["Puzzle", "Co-op"],
    )
    assert tags_of(engine, 400) == AppTags(read=False, applied=[], reported=[], shown=["Puzzle"])
