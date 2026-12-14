"""Tests for the igdb commands: keeping and forgetting the Twitch app a profile asks IGDB with."""

import io
import json
from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.credentials import IGDB_SERVICE, recall_twitch_app, remember_twitch_app
from steam_manager.igdb import TwitchApp
from tests._fakes import FailingWrites
from tests.steam_manager._accounts import GABEN, NO_STORE, add_profile
from tests.steam_manager._steam import IGDB_FIXTURES, FakeSteam
from tests.steam_manager.cli.conftest import Terminal, piped_app

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run

CLIENT_ID: Final = "secret-id-7f3a"
"""The client ID the user types; never printed back."""
UNSEEN: Final = "secret-client-9b1c"
"""The client secret the user types, unseen."""
KEPT: Final = (
    f"Kept the Twitch app for {GABEN}: each sync asks IGDB about every app in the catalog.\n"
)
"""What keeping a Twitch app says."""


def typing(monkeypatch: pytest.MonkeyPatch, lines: str) -> None:
    """
    Type, at a terminal, what ``igdb keep`` asks for in sight: the client ID.

    :param monkeypatch: pytest's patcher.
    :param lines: The answers, each ended by a line break.
    """
    monkeypatch.setattr("sys.stdin", Terminal(lines))


def refusing(status: int) -> FakeSteam:
    """
    Make a Steam whose Twitch refuses every client ID and secret.

    :param status: The refusal's status, 403 for a wrong secret.
    :return: The fake.
    """
    body = json.loads((IGDB_FIXTURES / "refused_token.json").read_bytes())

    def fail(request: httpx2.Request) -> httpx2.Response | None:
        return httpx2.Response(status, json=body) if request.url.path == "/oauth2/token" else None

    return FakeSteam(fail=fail)


def test_igdb_keep_checks_then_keeps(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The client ID and secret are checked with Twitch, then kept in the credential store."""
    add_profile(home)
    steam = FakeSteam()
    typing(monkeypatch, f"{CLIENT_ID}\n")

    assert run("igdb", "keep", steam=steam, typed=UNSEEN) == 0

    # The token that checked them is ended at once.
    assert steam.methods() == ["token", "revoke"]
    assert recall_twitch_app(store, GABEN) == TwitchApp(CLIENT_ID, UNSEEN)
    assert capsys.readouterr().out == f"Twitch app's client ID: {KEPT}"


@pytest.mark.parametrize("client_id", [f"\ufeff{CLIENT_ID}", "i\x00d\x00"])
def test_igdb_keep_refuses_a_client_id_that_isnt_printable_ascii(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    client_id: str,
) -> None:
    """A client ID with a byte order mark, or saved as UTF-16, is refused unasked."""
    add_profile(home)
    steam = FakeSteam()
    typing(monkeypatch, f"{client_id}\n")

    assert run("igdb", "keep", steam=steam, typed=UNSEEN) == 1

    assert not steam.asked
    assert recall_twitch_app(store, GABEN) is None
    assert capsys.readouterr().err == (
        "error: the client ID holds a character that isn't printable ASCII, as a file saved as "
        "UTF-16 or with a byte order mark does: nothing was kept\n"
    )


def test_igdb_keep_keeps_before_ending_the_checking_token(
    run: Run, home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Twitch app is kept before its checking token is ended, so a slow end loses nothing."""
    add_profile(home)
    typing(monkeypatch, f"{CLIENT_ID}\n")
    kept_at_revoke: list[TwitchApp | None] = []

    def watching(request: httpx2.Request) -> None:
        if request.url.path == "/oauth2/revoke":
            kept_at_revoke.append(recall_twitch_app(store, GABEN))

    assert run("igdb", "keep", steam=FakeSteam(fail=watching), typed=UNSEEN) == 0

    assert kept_at_revoke == [TwitchApp(CLIENT_ID, UNSEEN)]


@pytest.mark.parametrize("status", [400, 403])
def test_refused_credentials_are_not_kept(  # pylint: disable=too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    """Credentials Twitch refuses, a typo or a secret made again since, are never kept."""
    add_profile(home)
    typing(monkeypatch, f"{CLIENT_ID}\n")

    assert run("igdb", "keep", steam=refusing(status), typed=UNSEEN) == 1

    assert recall_twitch_app(store, GABEN) is None
    assert capsys.readouterr().err == (
        f"error: Twitch refused the client ID and secret (HTTP {status}): nothing was kept\n"
    )


def test_igdb_keep_when_twitch_doesnt_answer(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Credentials Twitch can't check aren't kept, and the failure names the endpoint."""
    add_profile(home)
    typing(monkeypatch, f"{CLIENT_ID}\n")
    steam = FakeSteam(fail=lambda request: 500 if request.url.path == "/oauth2/token" else None)

    assert run("igdb", "keep", steam=steam, typed=UNSEEN) == 1

    assert recall_twitch_app(store, GABEN) is None
    assert capsys.readouterr().err == (
        "error: Twitch didn't answer (POST https://id.twitch.tv/oauth2/token failed: HTTP 500 "
        "after 6 attempts): nothing was kept\n"
    )


@pytest.mark.parametrize(
    ("lines", "secret", "message"),
    [
        ("\n", UNSEEN, "no client ID was given"),
        ("", UNSEEN, "no client ID was given"),
        (f"{CLIENT_ID}\n", "  ", "no client secret was given"),
    ],
)
def test_igdb_keep_needs_both(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lines: str,
    secret: str,
    message: str,
) -> None:
    """An empty answer, or input that ended, keeps nothing and asks Twitch nothing."""
    add_profile(home)
    steam = FakeSteam()
    typing(monkeypatch, lines)

    assert run("igdb", "keep", steam=steam, typed=secret) == 1

    assert not steam.asked
    assert capsys.readouterr().err == f"error: {message}\n"


def test_igdb_keep_reads_two_lines_without_a_terminal(
    home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Piped in, the client ID is the first line and the secret the second."""
    add_profile(home)
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{CLIENT_ID}\n{UNSEEN}\n"))

    app = piped_app(home, store)

    assert app(("igdb", "keep"), result_action="return_value") == 0
    assert recall_twitch_app(store, GABEN) == TwitchApp(CLIENT_ID, UNSEEN)


def test_igdb_keep_never_prints_the_secret_or_the_id(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Neither the client ID nor the secret is printed, kept or refused."""
    add_profile(home)
    typing(monkeypatch, f"{CLIENT_ID}\n{CLIENT_ID}\n")

    run("igdb", "keep", typed=UNSEEN)
    run("igdb", "keep", steam=refusing(403), typed=UNSEEN)

    shown = "".join(capsys.readouterr())
    assert "Kept the Twitch app" in shown
    assert "Twitch refused" in shown
    assert CLIENT_ID not in shown
    assert UNSEEN not in shown


def test_igdb_keep_without_a_store_says_so(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A system that can't keep a Twitch app says so before asking for one."""
    add_profile(home)
    steam = FakeSteam()
    typing(monkeypatch, f"{CLIENT_ID}\n")

    assert run("igdb", "keep", steam=steam, credentials=NO_STORE, typed=UNSEEN) == 1

    assert not steam.asked
    assert capsys.readouterr() == (
        "",
        (
            "error: this system has no credential store steam-manager can use, so it can't keep "
            "a Twitch app\n"
        ),
    )


def test_igdb_keep_replaces_a_damaged_entry(
    run: Run, home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A damaged entry is what keeping again is for: it is replaced."""
    add_profile(home)
    store.entries[IGDB_SERVICE, str(GABEN)] = "not json"
    typing(monkeypatch, f"{CLIENT_ID}\n")

    assert run("igdb", "keep", typed=UNSEEN) == 0
    assert recall_twitch_app(store, GABEN) == TwitchApp(CLIENT_ID, UNSEEN)


def test_igdb_forget(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Forgetting the Twitch app turns IGDB off, and says whether there was one."""
    add_profile(home)
    remember_twitch_app(store, GABEN, TwitchApp(CLIENT_ID, UNSEEN))

    assert run("igdb", "forget") == 0
    assert run("igdb", "forget") == 0

    assert recall_twitch_app(store, GABEN) is None
    assert capsys.readouterr().out == (
        f"Forgot the Twitch app kept for {GABEN}.\nNo Twitch app was kept for {GABEN}.\n"
    )


def test_igdb_forget_without_a_store_says_so(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no credential store, there is nothing to forget, and the command says why."""
    add_profile(home)

    assert run("igdb", "forget", credentials=NO_STORE) == 1
    assert capsys.readouterr().err == (
        "error: this system has no credential store steam-manager can use, so it can't keep a "
        "Twitch app\n"
    )


def test_a_store_that_cant_write_keeps_nothing(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Credentials Twitch accepted that the store then fails to keep end with the store's line."""
    add_profile(home)
    typing(monkeypatch, f"{CLIENT_ID}\n")

    assert run("igdb", "keep", credentials=FailingWrites(), typed=UNSEEN) == 1
    assert (
        capsys.readouterr().err == "error: the system's credential store failed (RuntimeError)\n"
    )
