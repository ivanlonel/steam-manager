"""Tests for what every command shares: its questions and its errors."""

import pytest

from steam_manager.actions.context import ProfileChoiceError
from steam_manager.browse.sql import QueryError
from steam_manager.cli.common import asked, confirm, refusing
from steam_manager.organize.common import UserDataError
from steam_manager.profiles import SettingsError
from steam_manager.steam.store import NotAnAppError
from tests.steam_manager.cli.conftest import Terminal


@pytest.mark.parametrize("typed", ["y\n", " YES\n"])
def test_confirm_agrees_on_a_yes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], typed: str
) -> None:
    """Only y or yes, in any case and spaced, agrees, after the question."""
    monkeypatch.setattr("sys.stdin", Terminal(typed))

    assert confirm("Go? [y/N] ")
    assert capsys.readouterr().out == "Go? [y/N] "


@pytest.mark.parametrize("typed", ["n\n", "\n", "sure\n"])
def test_confirm_refuses_anything_else(monkeypatch: pytest.MonkeyPatch, typed: str) -> None:
    """Anything but a yes, Enter alone included, is a no."""
    monkeypatch.setattr("sys.stdin", Terminal(typed))

    assert confirm("Go? [y/N] ") is False


def test_input_that_ends_answers_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows the null device passes for a terminal, but nobody there can answer."""
    monkeypatch.setattr("sys.stdin", Terminal(""))

    assert asked("Go? [y/N] ", yes=False) is None


@pytest.mark.parametrize(
    "error",
    [
        UserDataError('no list "Co-op"'),
        ProfileChoiceError("no profile yet"),
        SettingsError("settings.json isn't valid"),
        NotAnAppError("'x' isn't an appid"),
        QueryError('no such column: "rating"'),
    ],
)
def test_refusing_turns_the_users_errors_into_a_line(
    error: ValueError, capsys: pytest.CaptureFixture[str]
) -> None:
    """What the user asked or gave, that can't be done, ends the command with one error line."""

    @refusing
    def command() -> int:
        raise error

    assert command() == 1
    assert capsys.readouterr().err == f"error: {error}\n"


def test_refusing_lets_any_other_value_error_through() -> None:
    """A ValueError the user's data didn't cause, such as a loader's bug, stays a traceback."""

    @refusing
    def command() -> int:
        message = "a bug"
        raise ValueError(message)

    with pytest.raises(ValueError, match=r"^a bug$"):
        command()
