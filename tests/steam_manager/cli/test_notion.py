"""Tests for the notion commands: keeping and forgetting a profile's Notion token."""

from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.credentials import recall_notion_token, remember_notion_token
from tests.steam_manager._accounts import GABEN, NO_STORE, add_profile
from tests.steam_manager._steam import FakeSteam

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run

UNSEEN: Final = "secret-notion-5d1f"
"""The token the user types, unseen."""


def notion(status: int = 200, workspace: str | None = "Games") -> FakeSteam:
    """
    Make a Notion that answers whose token it was asked with.

    :param status: The answer's status.
    :param workspace: The name of the token's workspace.
    :return: The fake, which keeps what it was asked.
    """
    user = {"object": "user", "type": "bot", "bot": {"workspace_name": workspace}}
    return FakeSteam(fail=lambda _request: httpx2.Response(status, json=user))


@pytest.mark.parametrize(
    ("workspace", "said"),
    [
        ("Games", f"Kept the Notion token for {GABEN}, which reaches the workspace Games.\n"),
        (None, f"Kept the Notion token for {GABEN}.\n"),
    ],
    ids=["named", "unnamed"],
)
def test_notion_keep_checks_then_keeps_the_token(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # fixtures
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    workspace: str | None,
    said: str,
) -> None:
    """Notion is asked whose token it is, which checks it, and then it is kept, never shown."""
    add_profile(home)
    steam = notion(workspace=workspace)

    assert run("notion", "keep", steam=steam, typed=f" {UNSEEN}\n") == 0

    assert [path for path, _ in steam.asked] == ["/v1/users/me"]
    assert recall_notion_token(store, GABEN) == UNSEEN
    assert "".join(capsys.readouterr()) == said


@pytest.mark.parametrize(
    ("status", "typed", "asked", "said"),
    [
        (401, UNSEEN, 1, "Notion refused the token: it is wrong, revoked or expired"),
        (
            404,
            UNSEEN,
            1,
            (
                "Notion didn't answer (GET https://api.notion.com/v1/users/me failed: HTTP 404 "
                "after 1 attempt)"
            ),
        ),
        (200, " ", 0, "no token was given"),
        (
            200,
            f"{UNSEEN}\N{RIGHT SINGLE QUOTATION MARK}",
            0,
            (
                "the token holds a character that isn't printable ASCII, as a file saved as "
                "UTF-16 or with a byte order mark does"
            ),
        ),
        (
            200,
            f"{UNSEEN}\n{UNSEEN}",
            0,
            (
                "the token holds a character that isn't printable ASCII, as a file saved as "
                "UTF-16 or with a byte order mark does"
            ),
        ),
    ],
    ids=["refused", "unanswered", "blank", "not ASCII", "two lines"],
)
def test_a_token_that_isnt_accepted_is_not_kept(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # fixtures
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    status: int,
    typed: str,
    asked: int,
    said: str,
) -> None:
    """Nothing is kept of a token Notion refuses or that can't be one, and it isn't shown."""
    add_profile(home)
    steam = notion(status)

    assert run("notion", "keep", steam=steam, typed=typed) == 1

    assert len(steam.asked) == asked
    assert recall_notion_token(store, GABEN) is None
    kept = "" if said == "no token was given" else ": nothing was kept"
    assert "".join(capsys.readouterr()) == f"error: {said}{kept}\n"


def test_notion_forget_says_whether_one_was_kept(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Forgetting says whether a token was kept, and that Notion still honours it."""
    add_profile(home)
    remember_notion_token(store, GABEN, UNSEEN)

    assert run("notion", "forget") == 0
    assert run("notion", "forget") == 0

    assert recall_notion_token(store, GABEN) is None
    assert capsys.readouterr().out.splitlines() == [
        f"Forgot the Notion token kept for {GABEN}. Notion still accepts it until you revoke it.",
        f"No Notion token was kept for {GABEN}.",
    ]


@pytest.mark.parametrize("command", ["keep", "forget"])
def test_without_a_store_both_say_so(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    """With no credential store, nothing is asked or forgotten, and the command says why."""
    add_profile(home)
    steam = notion()

    assert run("notion", command, steam=steam, credentials=NO_STORE, typed=UNSEEN) == 1

    assert not steam.asked
    assert capsys.readouterr().err == (
        "error: this system has no credential store steam-manager can use, so it can't keep "
        "a Notion token\n"
    )
