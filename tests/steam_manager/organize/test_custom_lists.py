"""Tests for the custom lists: named sets of apps, each kept until it is deleted."""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import insert

from steam_manager.db.schema.apps import App
from steam_manager.organize import custom_lists
from steam_manager.organize.custom_lists import ListError

if TYPE_CHECKING:
    from sqlalchemy import Engine


def test_a_list_created_keeps_its_name_and_stays_while_empty(engine: Engine) -> None:
    """A list is created empty, named as typed but for its surrounding spaces, and it stays."""
    assert custom_lists.create(engine, " Co-op ") == "Co-op"

    assert custom_lists.listed(engine) == [("Co-op", 0)]


def test_a_list_needs_a_name(engine: Engine) -> None:
    """A list of spaces alone is refused."""
    with pytest.raises(ValueError, match="needs a name"):
        custom_lists.create(engine, "  ")


def test_a_name_taken_is_refused(engine: Engine) -> None:
    """Creating or renaming to a list that exists is refused, naming it."""
    custom_lists.create(engine, "Co-op")
    custom_lists.create(engine, "Favorites")

    with pytest.raises(ListError, match=r'^there is already a list "Co-op"$'):
        custom_lists.create(engine, "Co-op")
    with pytest.raises(ListError, match=r'^there is already a list "Favorites"$'):
        custom_lists.rename(engine, "Co-op", "Favorites")


def test_lists_come_by_name_with_their_sizes(engine: Engine) -> None:
    """Each list comes in name order with how many apps it holds."""
    for name in ("Favorites", "Co-op"):
        custom_lists.create(engine, name)
    custom_lists.add(engine, "Co-op", [620, 440])

    assert custom_lists.listed(engine) == [("Co-op", 2), ("Favorites", 0)]


def test_adding_counts_only_the_apps_it_puts_in(engine: Engine) -> None:
    """Apps already in the list stay once, and only the others are counted."""
    custom_lists.create(engine, "Co-op")

    assert custom_lists.add(engine, "Co-op", [620, 440]) == 2
    assert custom_lists.add(engine, "Co-op", [620, 730, 730]) == 1
    assert custom_lists.add(engine, "Co-op", [440]) == 0

    assert custom_lists.listed(engine) == [("Co-op", 3)]


def test_removing_counts_only_the_apps_it_takes_out(engine: Engine) -> None:
    """Apps not in the list are ignored, and only the others are counted."""
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [620, 440])

    assert custom_lists.remove(engine, "Co-op", [620, 730]) == 1

    assert custom_lists.listed(engine) == [("Co-op", 1)]


def test_renaming_a_list_carries_its_apps(engine: Engine) -> None:
    """A list renamed keeps its apps."""
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [620])

    assert custom_lists.rename(engine, "Co-op", " Couch co-op ") == "Couch co-op"

    assert custom_lists.listed(engine) == [("Couch co-op", 1)]


def test_renaming_a_list_to_its_own_name_changes_nothing(engine: Engine) -> None:
    """Renaming a list to the name it has is no conflict."""
    custom_lists.create(engine, "Co-op")

    assert custom_lists.rename(engine, "Co-op", "Co-op") == "Co-op"

    assert custom_lists.listed(engine) == [("Co-op", 0)]


def test_deleting_a_list_takes_its_apps_out(engine: Engine) -> None:
    """A list deleted goes with its apps, and says how many it held."""
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [620, 440])

    assert custom_lists.delete_list(engine, "Co-op") == 2

    assert custom_lists.listed(engine) == []


def test_an_unknown_list_names_the_lists(engine: Engine) -> None:
    """A list that doesn't exist is refused, naming the ones there are, or how to create one."""
    with pytest.raises(ListError) as none_yet:
        custom_lists.add(engine, "Co-op", [620])
    custom_lists.create(engine, "Favorites")
    custom_lists.create(engine, "Backlog picks")
    with pytest.raises(ListError) as unknown:
        custom_lists.members(engine, "Co-op")

    assert str(none_yet.value) == (
        "there are no lists yet: create one with steam-manager lists create"
    )
    assert str(unknown.value) == 'no list "Co-op"; the lists are: Backlog picks, Favorites'
    for change in (
        lambda: custom_lists.remove(engine, "Co-op", [620]),
        lambda: custom_lists.rename(engine, "Co-op", "Couch"),
        lambda: custom_lists.delete_list(engine, "Co-op"),
    ):
        with pytest.raises(ListError, match=r'^no list "Co-op"'):
            change()


def test_members_come_by_appid_unknown_ones_without_a_name(engine: Engine) -> None:
    """A list's apps come by appid, those no sync has fetched without a name."""
    with engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [999, 620])

    assert custom_lists.members(engine, "Co-op") == [(620, "Portal 2"), (999, None)]
