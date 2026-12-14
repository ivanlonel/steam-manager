"""Tests for the lists commands: custom lists of apps, kept until they are deleted."""

import io
from typing import TYPE_CHECKING

from steam_manager.organize import custom_lists
from steam_manager.profiles import DATABASE_FILE
from tests.steam_manager._accounts import add_profile
from tests.steam_manager._database import first_opened
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from tests.steam_manager.cli.conftest import Run


def _lists(folder: Path) -> list[tuple[str, int]]:
    """
    Read a profile's custom lists.

    :param folder: The profile's folder.
    :return: Each list and its count of apps, by name.
    """
    with first_opened(folder / DATABASE_FILE) as engine:
        return custom_lists.listed(engine)


def test_a_list_is_created_renamed_and_deleted(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each says what it did; an empty list is deleted without asking, even from a script."""
    folder = add_profile(home)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))

    assert run("lists", "create", " Co-op ") == 0
    assert run("lists", "rename", "Co-op", "Couch") == 0
    assert run("lists", "delete", "Couch") == 0

    assert capsys.readouterr().out.splitlines() == [
        "Created the list Co-op.",
        "Renamed Co-op to Couch.",
        "Deleted the list Couch.",
    ]
    assert _lists(folder) == []


def test_apps_are_added_and_removed(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Adding counts the apps put in, apart from those there already; removing those taken out."""
    folder = add_profile(home)
    run("lists", "create", "Co-op")
    capsys.readouterr()

    assert run("lists", "add", "Co-op", "620", "https://store.steampowered.com/app/440/") == 0
    assert run("lists", "add", "Co-op", "620") == 0
    assert run("lists", "remove", "Co-op", "620", "730") == 0

    assert capsys.readouterr().out.splitlines() == [
        "Added 2 apps to Co-op.",
        "Not in the database yet; the next sync fetches them: 440, 620",
        "Added 0 apps to Co-op; 1 app was in it already.",
        "Not in the database yet; the next sync fetches it: 620",
        "Took 1 app out of Co-op.",
    ]
    assert _lists(folder) == [("Co-op", 1)]


def test_an_unknown_list_is_one_error(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A list that doesn't exist ends the command, saying how to create one."""
    add_profile(home)

    assert run("lists", "add", "Co-op", "620") == 1

    assert capsys.readouterr().err == (
        "opening: done\n"
        "error: there are no lists yet: create one with steam-manager lists create\n"
    )


def test_deleting_a_list_with_apps_asks_first(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A list holding apps is deleted only on a yes, or with --yes from a script."""
    folder = add_profile(home)
    run("lists", "create", "Co-op")
    run("lists", "add", "Co-op", "620", "440")
    capsys.readouterr()

    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert run("lists", "delete", "Co-op") == 1
    assert capsys.readouterr().err == (
        "error: deleting Co-op takes its 2 apps out of it; confirm with --yes\n"
    )
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))
    assert run("lists", "delete", "Co-op") == 0
    assert (
        capsys.readouterr().out
        == "Delete the list Co-op and its 2 apps? [y/N] Kept the list Co-op.\n"
    )
    assert _lists(folder) == [("Co-op", 2)]
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))
    assert run("lists", "delete", "Co-op") == 0
    assert _lists(folder) == []


def test_show_lists_the_lists_or_a_lists_apps(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a list, each list and its size; with one, its apps; and when there is none."""
    add_profile(home)
    run("lists", "show")
    run("lists", "create", "Favorites")
    run("lists", "show", "Favorites")
    run("lists", "create", "Co-op")
    run("lists", "add", "Co-op", "620")
    capsys.readouterr()

    assert run("lists", "show") == 0
    assert run("lists", "show", "Co-op") == 0

    lines = capsys.readouterr().out.splitlines()
    assert [line.split() for line in lines[:2]] == [["Co-op", "1"], ["Favorites", "0"]]
    assert lines[2:] == ["620  (not fetched yet)"]


def test_show_says_when_there_is_nothing(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no list, or a list holding no app, it says so."""
    add_profile(home)

    run("lists", "show")
    run("lists", "create", "Favorites")
    run("lists", "show", "Favorites")

    assert capsys.readouterr().out.splitlines() == [
        "No custom list yet.",
        "Created the list Favorites.",
        "Favorites holds no app.",
    ]


def test_import_asks_then_replaces(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """It says what it would change and asks; a no keeps every list, a yes replaces their apps."""
    folder = add_profile(home)
    run("lists", "create", "Favorites")
    run("lists", "add", "Favorites", "440")
    path = tmp_path / "lists.csv"
    path.write_text("custom_list,appid\nCo-op,620\n", encoding="utf-8")
    capsys.readouterr()

    monkeypatch.setattr("sys.stdin", Terminal("n\n"))
    assert run("lists", "import", str(path)) == 0
    kept = capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert run("lists", "import", str(path)) == 1
    refused = capsys.readouterr().err
    assert run("lists", "import", str(path), "--yes") == 0
    replaced = capsys.readouterr().out

    summary = "The file puts 1 app in a list and takes 1 app out; it creates the lists: Co-op.\n"
    assert kept == f"{summary}Replace the custom lists' apps? [y/N] Kept the custom lists.\n"
    # The profile was loaded by the commands before: the open shows no part.
    assert refused == "error: importing replaces every list's apps; confirm with --yes\n"
    assert replaced == f"{summary}Replaced the custom lists' apps.\n"
    assert _lists(folder) == [("Co-op", 1), ("Favorites", 0)]


def test_apps_there_already_agree_in_number(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two apps a list held already were in it, not was."""
    add_profile(home)
    run("lists", "create", "Co-op")
    run("lists", "add", "Co-op", "620", "440")
    capsys.readouterr()

    assert run("lists", "add", "Co-op", "620", "440") == 0

    assert capsys.readouterr().out.splitlines()[0] == (
        "Added 0 apps to Co-op; 2 apps were in it already."
    )


def test_import_counts_an_app_joining_two_lists_once(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The question counts apps, not memberships: one app put in two lists is one app."""
    add_profile(home)
    path = tmp_path / "lists.csv"
    path.write_text("custom_list,appid\nCo-op,620\nFavorites,620\n", encoding="utf-8")

    assert run("lists", "import", str(path), "--yes") == 0

    assert capsys.readouterr().out.splitlines()[0] == (
        "The file puts 1 app in a list and takes 0 apps out;"
        " it creates the lists: Co-op, Favorites."
    )


def test_import_of_what_is_there_changes_nothing(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file that changes nothing says so, and asks nothing."""
    add_profile(home)
    run("lists", "create", "Co-op")
    run("lists", "add", "Co-op", "620")
    path = tmp_path / "lists.csv"
    path.write_text("custom_list,appid\nCo-op,620\n", encoding="utf-8")
    capsys.readouterr()

    assert run("lists", "import", str(path)) == 0

    assert capsys.readouterr().out == "Nothing to change.\n"
