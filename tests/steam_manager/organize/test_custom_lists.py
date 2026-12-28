"""Tests for the custom lists: named sets of apps, each kept until it is deleted."""

from datetime import date
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import insert

from steam_manager.browse.grid import BUILT_IN
from steam_manager.db.reports import create_views
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import OwnedGame
from steam_manager.export import Format, export
from steam_manager.organize import custom_lists, statuses
from steam_manager.organize.common import Changes, ImportFileError
from steam_manager.organize.custom_lists import Added, ListError

if TYPE_CHECKING:
    from pathlib import Path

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

    assert custom_lists.add(engine, "Co-op", [620, 440]) == Added(2, 0, created=False)
    assert custom_lists.add(engine, "Co-op", [620, 730, 730]) == Added(1, 1, created=False)
    assert custom_lists.add(engine, "Co-op", [440]) == Added(0, 1, created=False)

    assert custom_lists.listed(engine) == [("Co-op", 3)]


MANY: Final = range(1, 1201)
"""More apps than one statement on the narrow engine can name."""


def test_add_names_more_apps_than_a_statement_binds(engine: Engine, narrow_engine: Engine) -> None:
    """Apps past what one statement can name go in the list all the same, and are counted."""
    custom_lists.create(engine, "Co-op")

    assert custom_lists.add(narrow_engine, "Co-op", MANY) == Added(1200, 0, created=False)
    assert custom_lists.add(narrow_engine, "Co-op", MANY) == Added(0, 1200, created=False)


def test_remove_names_more_apps_than_a_statement_binds(
    engine: Engine, narrow_engine: Engine
) -> None:
    """Apps past what one statement can name come out of the list all the same, and are counted."""
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", MANY)

    assert custom_lists.remove(narrow_engine, "Co-op", MANY) == 1200

    assert custom_lists.listed(engine) == [("Co-op", 0)]


def test_add_creates_the_list_when_asked(engine: Engine) -> None:
    """Asked to, adding to a list nobody has creates it, without its spaces."""
    assert custom_lists.add(engine, " favs ", [620, 400], create=True) == Added(2, 0, created=True)

    assert custom_lists.listed(engine) == [("favs", 2)]


def test_known_names_the_lists_there_are(engine: Engine) -> None:
    """A list that exists is known; one that doesn't is refused, naming those there are."""
    custom_lists.create(engine, "Co-op")
    custom_lists.create(engine, "Favorites")

    assert custom_lists.known(engine, "Co-op") == "Co-op"
    with pytest.raises(ListError, match=r'^no list "x"; the lists are: Co-op, Favorites$'):
        custom_lists.known(engine, "x")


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

    assert str(none_yet.value) == "there are no lists yet"
    assert none_yet.value.advice == "create one with steam-manager lists create"
    assert str(unknown.value) == 'no list "Co-op"; the lists are: Backlog picks, Favorites'
    for change in (
        lambda: custom_lists.remove(engine, "Co-op", [620]),
        lambda: custom_lists.rename(engine, "Co-op", "Couch"),
        lambda: custom_lists.delete_list(engine, "Co-op"),
    ):
        with pytest.raises(ListError, match=r'^no list "Co-op"'):
            change()


def test_members_come_by_appid_unknown_ones_without_a_name(engine: Engine) -> None:
    """A list's apps come by appid, named as in v_games; one no sync has fetched has no name."""
    with engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])
        connection.execute(insert(App).values(appid=440))
        connection.execute(insert(OwnedGame).values(appid=440, library_name="Delisted"))
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [999, 620, 440])

    assert custom_lists.members(engine, "Co-op") == [
        (440, "Delisted"),
        (620, "Portal 2"),
        (999, None),
    ]


def test_a_file_names_each_membership_once(tmp_path: Path) -> None:
    """A row per membership; a repeated one counts once, and a row without a list is skipped."""
    path = tmp_path / "lists.csv"
    path.write_text(
        "custom_list,appid\nCo-op,620\nCo-op,620\n,440\nFavorites,440\n", encoding="utf-8"
    )

    assert custom_lists.read_import(path) == {
        "Co-op": frozenset({620}),
        "Favorites": frozenset({440}),
    }


def test_a_file_with_custom_lists_arrays_reads_them(tmp_path: Path) -> None:
    """Without a custom_list column, custom_lists' JSON arrays name each app's lists."""
    path = tmp_path / "lists.csv"
    path.write_text(
        'appid,custom_lists\n620,"[""Co-op"",""Favorites""]"\n440,\n', encoding="utf-8"
    )

    assert custom_lists.read_import(path) == {
        "Co-op": frozenset({620}),
        "Favorites": frozenset({620}),
    }


def test_bad_list_rows_are_named_by_line(tmp_path: Path) -> None:
    """A cell that isn't a JSON array of names, or a bad appid, is named by its line."""
    path = tmp_path / "lists.csv"
    path.write_text('appid,custom_lists\n620,Co-op\nx,"[""Co-op""]"\n70,"[1]"\n', encoding="utf-8")

    with pytest.raises(ImportFileError) as error:
        custom_lists.read_import(path)

    assert str(error.value) == (
        f"{path}: line 2: custom_lists isn't a JSON array of names; line 3: 'x' isn't an appid"
        " or a store URL such as https://store.steampowered.com/app/620/; line 4: custom_lists"
        " isn't a JSON array of names"
    )


def test_a_list_name_holding_a_control_character_is_a_bad_row(tmp_path: Path) -> None:
    """A name with a control character is refused by its line, in either column's form."""
    path = tmp_path / "lists.csv"
    path.write_text('appid,custom_list\n620,"Co\x07op"\n440,Co-op\n', encoding="utf-8")
    arrays = tmp_path / "tracked.csv"
    arrays.write_text('appid,custom_lists\n620,"[""Co\\u001bop""]"\n', encoding="utf-8")

    with pytest.raises(ImportFileError) as error:
        custom_lists.read_import(path)
    with pytest.raises(ImportFileError) as from_arrays:
        custom_lists.read_import(arrays)

    assert str(error.value) == (
        f"{path}: line 2: a custom list's name can't hold a control character, as 'Co\\x07op' does"
    )
    assert str(from_arrays.value) == (
        f"{arrays}: line 2: a custom list's name can't hold a control character,"
        " as 'Co\\x1bop' does"
    )


def test_a_file_without_a_list_column_names_both(tmp_path: Path) -> None:
    """A file with neither list column says which it needs."""
    path = tmp_path / "lists.csv"
    path.write_text("appid,list\n620,Co-op\n", encoding="utf-8")

    with pytest.raises(
        ImportFileError,
        match=r"no column custom_list; it needs appid and custom_list, or custom_lists as v_",
    ):
        custom_lists.read_import(path)


def test_replacing_lists_creates_new_ones_and_empties_the_rest(engine: Engine) -> None:
    """The file becomes every membership: lists it names are created, others kept empty."""
    for name in ("Co-op", "Favorites"):
        custom_lists.create(engine, name)
    custom_lists.add(engine, "Co-op", [620])
    custom_lists.add(engine, "Favorites", [440])
    wanted = {"Co-op": frozenset({620, 70}), "New": frozenset({10})}

    expected = Changes(added=2, changed=0, removed=1, created=("New",))
    assert custom_lists.changes(engine, wanted) == expected
    assert custom_lists.replace(engine, wanted) == expected

    assert custom_lists.listed(engine) == [("Co-op", 2), ("Favorites", 0), ("New", 1)]


def test_replacing_lists_with_what_they_hold_changes_nothing(engine: Engine) -> None:
    """A file giving every list the apps it has creates, adds and removes nothing."""
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [620])

    assert custom_lists.replace(engine, {"Co-op": frozenset({620})}) == Changes()

    assert custom_lists.members(engine, "Co-op") == [(620, None)]


def test_a_tracked_export_imports_both(engine: Engine, tmp_path: Path) -> None:
    """The Tracked preset's export gives the statuses and the memberships, which change nothing."""
    create_views(engine, home_country="BR")
    statuses.give(engine, "playing", [620], date(2026, 12, 8))
    custom_lists.create(engine, "Co-op")
    custom_lists.add(engine, "Co-op", [620, 440, 999_999_001])  # the last, no sync fetched
    path = tmp_path / "tracked.csv"
    with path.open("wb") as stream:
        export(engine, "v_games", Format.CSV, stream, preset=BUILT_IN["v_games"]["Tracked"])

    tracked = statuses.read_import(path)
    wanted = custom_lists.read_import(path)
    assert tracked == {620: "playing"}
    assert wanted == {"Co-op": frozenset({440, 620, 999_999_001})}
    assert statuses.changes(engine, tracked) == Changes()
    assert custom_lists.changes(engine, wanted) == Changes()


def test_lists_of_reads_an_apps_lists(engine: Engine) -> None:
    """An app's custom lists read back by name; an app in none has none."""
    custom_lists.add(engine, "b-list", [620], create=True)
    custom_lists.add(engine, "A-list", [620, 440], create=True)
    custom_lists.create(engine, "empty")

    assert custom_lists.lists_of(engine, 620) == ["A-list", "b-list"]
    assert not custom_lists.lists_of(engine, 730)
