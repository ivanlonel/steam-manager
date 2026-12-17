"""Tests for finding a tag by its name."""

from typing import TYPE_CHECKING

import pytest

from steam_manager.applied_tags import FoundTag, find_tag
from steam_manager.organize.common import UserDataError
from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from pathlib import Path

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
def test_a_tag_is_found_by_its_name(tmp_path: Path, name: str, found: FoundTag | None) -> None:
    """The exact name wins, then one alike but for its case or spaces, Steam's own first."""
    with first_opened(tmp_path / "steam.sqlite") as engine:
        with engine.begin() as connection:
            for statement in (
                "INSERT INTO loaded_answer VALUES ('steam', 'tags', '', '', '2026-12-17', 0)",
                "INSERT INTO app (appid) VALUES (620)",
                TAGS,
                VOTES,
            ):
                connection.exec_driver_sql(statement)

        assert find_tag(engine, name) == found


@pytest.mark.parametrize("name", ["Combat", "combat "])
def test_a_name_two_tags_share_is_refused(tmp_path: Path, name: str) -> None:
    """Either could be meant, and a tag is a public vote: their numbers tell them apart."""
    with first_opened(tmp_path / "steam.sqlite") as engine:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO loaded_answer VALUES ('steam', 'tags', '', '', '2026-12-17', 0)"
            )
            connection.exec_driver_sql(TAGS)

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
