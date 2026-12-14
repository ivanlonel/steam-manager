"""Tests for the tracking commands: give apps a tracking status, and customize the statuses."""

import io
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import insert

from steam_manager.db.schema.apps import App
from steam_manager.organize import statuses
from steam_manager.organize.statuses import Tracked
from steam_manager.profiles import DATABASE_FILE
from tests.steam_manager._accounts import NOW, add_profile
from tests.steam_manager._database import first_opened
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.cli.conftest import Run

TODAY: Final = NOW.astimezone().date().isoformat()
"""The day the commands run on, on this computer's clock, as a status records it."""


def _tracked(folder: Path) -> list[Tracked]:
    """
    Read a profile's tracked apps.

    :param folder: The profile's folder.
    :return: The apps, as ``statuses.tracked`` lists them.
    """
    with first_opened(folder / DATABASE_FILE) as engine:
        return statuses.tracked(engine)


def test_set_gives_apps_named_by_appid_or_url_a_status(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Apps named by appid or store URL get the status, and those no sync fetched are named."""
    folder = add_profile(home)

    url = "https://store.steampowered.com/app/440/Team_Fortress_2/"
    assert run("tracking", "set", "playing", "620", url) == 0

    assert capsys.readouterr().out.splitlines() == [
        "Gave playing to 2 apps.",
        "Not in the database yet; the next sync fetches them: 440, 620",
    ]
    assert _tracked(folder) == [
        Tracked(440, None, "playing", TODAY),
        Tracked(620, None, "playing", TODAY),
    ]


def test_set_names_no_app_the_database_knows(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An app a sync fetched already isn't named as one the next sync fetches."""
    folder = add_profile(home)
    with first_opened(folder / DATABASE_FILE) as engine, engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])

    assert run("tracking", "set", "playing", "620") == 0

    assert capsys.readouterr().out == "Gave playing to 1 app.\n"
    assert _tracked(folder) == [Tracked(620, "Portal 2", "playing", TODAY)]


def test_set_counts_the_apps_that_had_the_status(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An app that had the status already is counted apart."""
    add_profile(home)
    run("tracking", "set", "playing", "620")
    capsys.readouterr()

    assert run("tracking", "set", "playing", "620") == 0

    assert (
        capsys.readouterr().out.splitlines()[0] == "Gave playing to 0 apps; 1 app had it already."
    )


@pytest.mark.parametrize(
    ("tokens", "error"),
    [
        (
            ("finished", "620"),
            # A status is checked once the profile is open, and its first open loads.
            (
                "opening: done\n"
                'error: no status "finished"; the statuses are: backlog, playing, played,'
                " dropped, on-hold\n"
            ),
        ),
        (
            ("playing", "620", "portal"),
            # An app is checked before the profile opens.
            (
                "error: 'portal' isn't an appid or a store URL such as"
                " https://store.steampowered.com/app/620/\n"
            ),
        ),
    ],
    ids=["status", "app"],
)
def test_set_refused_writes_nothing(
    run: Run,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    tokens: tuple[str, ...],
    error: str,
) -> None:
    """An unknown status, or an argument that names no app, ends the command, changing nothing."""
    folder = add_profile(home)

    assert run("tracking", "set", *tokens) == 1

    assert capsys.readouterr().err == error
    assert _tracked(folder) == []


def test_clear_counts_the_apps_that_had_a_status(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Clearing counts only the apps that had a status."""
    folder = add_profile(home)
    run("tracking", "set", "playing", "620")
    capsys.readouterr()

    assert run("tracking", "clear", "620", "440") == 0

    assert capsys.readouterr().out == "Cleared the status of 1 app.\n"
    assert _tracked(folder) == []


def test_show_lists_the_tracked_apps(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each tracked app shows its status, its day and its name, or that no sync fetched it."""
    add_profile(home)
    assert run("tracking", "show") == 0
    assert run("tracking", "show", "playing") == 0
    run("tracking", "set", "playing", "620")
    capsys.readouterr()

    assert run("tracking", "show") == 0
    shown = capsys.readouterr().out

    assert shown == f"620  playing  {TODAY}  (not fetched yet)\n"


def test_show_says_when_there_is_nothing(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no app tracked, or none with the status asked, it says so."""
    add_profile(home)

    run("tracking", "show")
    run("tracking", "show", "playing")

    assert capsys.readouterr().out.splitlines() == [
        "No app has a tracking status yet.",
        "No app has the status playing.",
    ]


def test_statuses_lists_each_with_its_apps(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The statuses come in order, each with how many apps have it."""
    add_profile(home)
    run("tracking", "set", "playing", "620")
    capsys.readouterr()

    assert run("tracking", "statuses") == 0

    assert [line.split() for line in capsys.readouterr().out.splitlines()] == [
        ["backlog", "0"],
        ["playing", "1"],
        ["played", "0"],
        ["dropped", "0"],
        ["on-hold", "0"],
    ]


def test_statuses_are_added_renamed_and_removed(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A status is added, renamed and removed, each saying what it did."""
    add_profile(home)

    assert run("tracking", "add-status", "finished") == 0
    assert run("tracking", "rename-status", "on-hold", "paused") == 0
    assert run("tracking", "remove-status", "paused") == 0

    assert capsys.readouterr().out.splitlines() == [
        "Added the status finished.",
        "Renamed on-hold to paused.",
        "Removed the status paused.",
    ]


def test_removing_a_status_apps_have_needs_to(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A status apps have is removed only by moving them, dated today."""
    folder = add_profile(home)
    run("tracking", "set", "on-hold", "620")
    capsys.readouterr()

    assert run("tracking", "remove-status", "on-hold") == 1
    assert capsys.readouterr().err == (
        'error: 1 app has the status "on-hold": move them with --to <status>\n'
    )
    assert run("tracking", "remove-status", "on-hold", "--to", "dropped") == 0

    assert capsys.readouterr().out == "Moved 1 app to dropped and removed the status on-hold.\n"
    assert _tracked(folder) == [Tracked(620, None, "dropped", TODAY)]


def _csv(tmp_path: Path, text: str) -> str:
    """
    Write a file to import.

    :param tmp_path: Where it goes.
    :param text: Its text.
    :return: Its path, as a command line names it.
    """
    path = tmp_path / "statuses.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_import_asks_then_replaces(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """It says what it would change and asks; a no keeps every status, a yes replaces them."""
    folder = add_profile(home)
    run("tracking", "set", "playing", "620")
    path = _csv(tmp_path, "appid,tracking_status\n440,finished\n")
    capsys.readouterr()

    monkeypatch.setattr("sys.stdin", Terminal("n\n"))
    assert run("tracking", "import", path) == 0
    kept = capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))
    assert run("tracking", "import", path) == 0
    replaced = capsys.readouterr().out

    summary = (
        "The file gives 1 app a status, changes 0 and clears 1;"
        " it creates the statuses: finished.\n"
        "Replace the tracking statuses? [y/N] "
    )
    assert kept == f"{summary}Kept the tracking statuses.\n"
    assert replaced == f"{summary}Replaced the tracking statuses.\n"
    assert _tracked(folder) == [Tracked(440, None, "finished", TODAY)]


def test_import_without_a_terminal_needs_yes(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Piped input can't confirm: a script says --yes."""
    folder = add_profile(home)
    path = _csv(tmp_path, "appid,tracking_status\n440,played\n")
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))

    assert run("tracking", "import", path) == 1
    assert capsys.readouterr().err == (
        "opening: done\nerror: importing replaces every tracking status; confirm with --yes\n"
    )
    assert _tracked(folder) == []
    assert run("tracking", "import", path, "--yes") == 0
    assert _tracked(folder) == [Tracked(440, None, "played", TODAY)]


def test_import_of_what_is_there_changes_nothing(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file that changes nothing says so, and asks nothing."""
    add_profile(home)
    run("tracking", "set", "playing", "620")
    path = _csv(tmp_path, "appid,tracking_status\n620,playing\n")
    capsys.readouterr()

    assert run("tracking", "import", path) == 0

    assert capsys.readouterr().out == "Nothing to change.\n"


def test_import_of_a_bad_file_is_one_error(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file the import can't read ends the command with one error line."""
    add_profile(home)
    path = _csv(tmp_path, "appid,status\n620,playing\n")

    assert run("tracking", "import", path) == 1

    assert capsys.readouterr().err == (
        f"error: {path} has no column tracking_status; it needs appid and tracking_status\n"
    )
