"""Tests for the commands that change the account's lists on Steam."""

from typing import TYPE_CHECKING

import pytest

from steam_manager.credentials import SignIn, remember
from steam_manager.profiles import DATABASE_FILE
from tests.steam_manager._accounts import ACCESS, GABEN, add_profile
from tests.steam_manager._database import first_opened
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run


@pytest.fixture(name="folder")
def folder_fixture(home: Path, store: MemoryStore) -> Path:
    """
    Create a signed-in profile.

    :param home: The data folder.
    :param store: The credential store.
    :return: The profile's folder.
    """
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    return add_profile(home)


def logged(folder: Path) -> list[tuple[str, int, str | None, str]]:
    """
    Read the write log.

    :param folder: The profile's folder.
    :return: Each row's action, app, reason and outcome, in order.
    """
    query = "SELECT action, appid, reason, outcome FROM steam_write ORDER BY writeid"
    with first_opened(folder / DATABASE_FILE) as engine, engine.connect() as connection:
        return [tuple(row) for row in connection.exec_driver_sql(query)]


def synced(run: Run, steam: FakeSteam, capsys: pytest.CaptureFixture[str]) -> None:
    """
    Sync the followed apps, then forget what was asked and printed.

    :param run: Runs a command.
    :param steam: The fake Steam.
    :param capsys: Captures what is printed.
    """
    assert run("sync", "followed", steam=steam) == 0
    steam.asked.clear()
    capsys.readouterr()


def test_wishlist_remove_prints_the_preview_then_the_summary(
    run: Run,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A yes to the preview sends the change; the summary says what became of it."""
    steam = FakeSteam(token=ACCESS, wishlist=[620, 400])
    assert run("sync", "wishlist", steam=steam) == 0
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))

    url = "https://store.steampowered.com/app/620/Portal_2/"
    assert run("wishlist", "remove", url, "70", steam=steam) == 0

    assert steam.wishlist == [400]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Remove 1 app from the wishlist:"
    assert lines[1].startswith("  620 ")
    assert lines[2] == "At the last sync, 1 app was already off the wishlist."
    asked = next(line for line in lines if line.startswith("Go ahead? [y/N] "))
    assert asked == "Go ahead? [y/N] Removed 1 app from the wishlist."
    assert any(line.startswith("Fetched ") for line in lines)
    assert logged(folder) == [("wishlist remove", 620, None, "done")]


@pytest.mark.parametrize(
    ("tokens", "before", "row"),
    [
        (["wishlist", "add"], False, ("wishlist add", 620, None, "done")),
        (["follow"], False, ("follow", 620, None, "done")),
        (["unfollow"], True, ("unfollow", 620, None, "done")),
        (["ignore"], False, ("ignore", 620, "not interested", "done")),
        (["ignore", "--owned-elsewhere"], False, ("ignore", 620, "owned elsewhere", "done")),
        (["unignore"], True, ("unignore", 620, None, "done")),
    ],
)
def test_each_command_sends_its_own_change(
    run: Run,
    folder: Path,
    tokens: list[str],
    before: bool,  # noqa: FBT001  # pytest passes a parameter by name
    row: tuple[str, int, str | None, str],
) -> None:
    """With ``--yes`` nothing is asked, and each command's change reaches Steam and the log."""
    apps = [620] if before else []
    steam = FakeSteam(token=ACCESS, wishlist=[], followed=apps, ignored=apps)
    assert run("sync", "wishlist", "followed", "ignored", steam=steam) == 0

    assert run(*tokens, "620", "--yes", steam=steam) == 0

    assert logged(folder) == [row]


def test_answering_no_sends_nothing(
    run: Run, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Anything but a yes leaves Steam as it is, which the command says."""
    steam = FakeSteam(token=ACCESS, followed=[])
    synced(run, steam, capsys)
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))

    assert run("follow", "620", steam=steam) == 0

    assert capsys.readouterr().out.endswith("Go ahead? [y/N] Nothing was sent.\n")
    assert not steam.asked
    assert logged(folder) == []


def test_a_write_without_a_terminal_needs_yes(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A script can't answer, so without ``--yes`` the preview is shown and nothing is sent."""
    steam = FakeSteam(token=ACCESS, followed=[])
    synced(run, steam, capsys)

    assert run("follow", "620", steam=steam) == 1

    output = capsys.readouterr()
    assert output.out.startswith("Follow 1 app:\n")
    assert output.err.splitlines()[-1] == (
        "error: follow changes the account on Steam; confirm with --yes"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_a_write_without_a_sign_in_sends_nothing(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile that isn't signed in is told how to, and no request goes out."""
    folder = add_profile(home)
    steam = FakeSteam(followed=[])
    synced(run, steam, capsys)

    assert run("follow", "620", "--yes", steam=steam) == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: follow needs a sign-in: run steam-manager signin"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_a_list_no_sync_has_fetched_is_refused(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Before the list's first sync, no preview can be shown, so nothing is asked or sent."""
    steam = FakeSteam(token=ACCESS, ignored=[620])

    assert run("unignore", "620", "--yes", steam=steam) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.splitlines()[-1] == (
        "error: no sync has fetched the ignored apps yet: run steam-manager sync ignored"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_nothing_to_change_exits_0_without_asking(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With every app in place already, no question is asked and nothing is sent."""
    steam = FakeSteam(token=ACCESS, followed=[])
    synced(run, steam, capsys)

    assert run("unfollow", "620", steam=steam) == 0

    assert capsys.readouterr().out == (
        "Nothing to change: at the last sync, 1 app was already not followed.\n"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_a_bad_app_is_refused_before_anything_opens(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An argument that names no app ends the command before the profile opens."""
    assert run("wishlist", "add", "620", "Portal 2", "--yes") == 1

    assert capsys.readouterr().err.startswith("error: ")
    assert not (folder / DATABASE_FILE).exists()
