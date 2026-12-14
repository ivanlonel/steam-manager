"""Tests for the itad commands: keeping and forgetting a profile's IsThereAnyDeal key."""

import io
from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.credentials import ITAD_SERVICE, recall_itad_key, remember_itad_key
from steam_manager.itad import ItadKey
from tests.steam_manager._accounts import GABEN, NO_STORE, add_profile
from tests.steam_manager._steam import FakeSteam, refused_by_itad
from tests.steam_manager.cli.conftest import itad_on, piped_app

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run

UNSEEN: Final = "secret-itad-4e2d"
"""The key the user types, unseen."""
KEPT: Final = f"Kept the IsThereAnyDeal key for {GABEN}."
"""How keeping a key begins to say so."""
TURN_ON: Final = (
    ' Set "itad": true in the profile\'s settings.json to have each sync ask for prices.'
)
"""What keeping a key adds for a profile that doesn't ask IsThereAnyDeal yet."""


def test_itad_keep_checks_then_keeps_the_key(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The key is checked with IsThereAnyDeal, then kept in the credential store."""
    itad_on(add_profile(home))
    steam = FakeSteam()

    assert run("itad", "keep", steam=steam, typed=UNSEEN) == 0

    assert steam.methods() == ["lookup", "prices"]
    assert recall_itad_key(store, GABEN) == ItadKey(UNSEEN)
    assert capsys.readouterr().out == f"{KEPT}\n"


def test_a_refused_key_is_not_kept(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A key IsThereAnyDeal refuses, a typo or one made again since, is never kept."""
    add_profile(home)

    assert run("itad", "keep", steam=FakeSteam(fail=refused_by_itad), typed=UNSEEN) == 1

    assert recall_itad_key(store, GABEN) is None
    assert capsys.readouterr().err == (
        "error: IsThereAnyDeal refused the API key (HTTP 403): nothing was kept\n"
    )


def test_itad_keep_when_itad_doesnt_answer(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A key IsThereAnyDeal can't check isn't kept, and the failure names the endpoint."""
    add_profile(home)
    steam = FakeSteam(
        fail=lambda request: 500 if request.url.path.startswith("/lookup/") else None
    )

    assert run("itad", "keep", steam=steam, typed=UNSEEN) == 1

    assert recall_itad_key(store, GABEN) is None
    assert capsys.readouterr().err == (
        "error: IsThereAnyDeal didn't answer (POST https://api.isthereanydeal.com/lookup/id/shop/"
        "61/v1 failed: HTTP 500 after 6 attempts): nothing was kept\n"
    )


def test_itad_keep_when_portal_2_has_no_game(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lookup naming no game for the app that checks the key keeps nothing, and says why."""
    add_profile(home)
    steam = FakeSteam(
        fail=lambda request: (
            httpx2.Response(200, json={"app/620": None})
            if request.url.path.startswith("/lookup/")
            else None
        )
    )

    assert run("itad", "keep", steam=steam, typed=UNSEEN) == 1

    assert recall_itad_key(store, GABEN) is None
    assert capsys.readouterr().err == (
        "error: IsThereAnyDeal named no game for app 620, which checks the key: nothing was kept\n"
    )


def test_itad_keep_needs_a_key(run: Run, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A blank answer, or input that ended, keeps nothing and asks IsThereAnyDeal nothing."""
    add_profile(home)
    steam = FakeSteam()

    assert run("itad", "keep", steam=steam, typed="  ") == 1

    assert not steam.asked
    assert capsys.readouterr().err == "error: no key was given\n"


def test_itad_keep_reads_the_key_from_standard_input(
    home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Piped in, the key is the first line."""
    add_profile(home)
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{UNSEEN}\n"))

    app = piped_app(home, store)

    assert app(("itad", "keep"), result_action="return_value") == 0
    assert recall_itad_key(store, GABEN) == ItadKey(UNSEEN)


def test_itad_keep_never_prints_the_key(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The key is never printed, kept or refused."""
    add_profile(home)

    run("itad", "keep", typed=UNSEEN)
    run("itad", "keep", steam=FakeSteam(fail=refused_by_itad), typed=UNSEEN)

    shown = "".join(capsys.readouterr())
    assert KEPT in shown
    assert "refused the API key" in shown
    assert UNSEEN not in shown


def test_itad_keep_says_how_to_turn_it_on(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keeping a key for a profile that doesn't ask IsThereAnyDeal names the setting to change."""
    folder = add_profile(home)

    assert run("itad", "keep", typed=UNSEEN) == 0
    itad_on(folder)
    assert run("itad", "keep", typed=UNSEEN) == 0

    assert capsys.readouterr().out == f"{KEPT}{TURN_ON}\n{KEPT}\n"


def test_itad_keep_without_a_store_says_so(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A system that can't keep a key says so before asking for one."""
    add_profile(home)
    steam = FakeSteam()

    assert run("itad", "keep", steam=steam, credentials=NO_STORE, typed=UNSEEN) == 1

    assert not steam.asked
    assert capsys.readouterr().err == (
        "error: this system has no credential store steam-manager can use, so it can't keep "
        "an IsThereAnyDeal key\n"
    )


def test_itad_keep_replaces_a_damaged_entry(run: Run, home: Path, store: MemoryStore) -> None:
    """A damaged entry is what keeping again is for: it is replaced."""
    add_profile(home)
    store.entries[ITAD_SERVICE, str(GABEN)] = " "

    assert run("itad", "keep", typed=UNSEEN) == 0
    assert recall_itad_key(store, GABEN) == ItadKey(UNSEEN)


def test_itad_forget_says_whether_one_was_kept(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Forgetting says whether a key was kept, and with the setting on, what else to change."""
    folder = add_profile(home)
    remember_itad_key(store, GABEN, ItadKey(UNSEEN))
    assert run("itad", "forget") == 0
    assert run("itad", "forget") == 0
    itad_on(folder)
    remember_itad_key(store, GABEN, ItadKey(UNSEEN))
    assert run("itad", "forget") == 0

    assert recall_itad_key(store, GABEN) is None
    assert capsys.readouterr().out.splitlines() == [
        f"Forgot the IsThereAnyDeal key kept for {GABEN}.",
        f"No IsThereAnyDeal key was kept for {GABEN}.",
        (
            f"Forgot the IsThereAnyDeal key kept for {GABEN}. "
            'Set "itad": false too, or each sync exits 1 asking for one.'
        ),
    ]


def test_itad_forget_without_a_store_says_so(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no credential store, there is nothing to forget, and the command says why."""
    add_profile(home)

    assert run("itad", "forget", credentials=NO_STORE) == 1

    assert capsys.readouterr().err.startswith("error: this system has no credential store")


@pytest.mark.parametrize("typed", [f"\ufeff{UNSEEN}", "s\x00e\x00c\x00r\x00e\x00t\x00"])
def test_itad_keep_refuses_a_key_that_isnt_printable_ascii(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str], typed: str
) -> None:
    """A key read from a file with a byte order mark, or saved as UTF-16, is refused unasked."""
    add_profile(home)
    steam = FakeSteam()

    assert run("itad", "keep", steam=steam, typed=typed) == 1

    assert not steam.asked
    assert recall_itad_key(store, GABEN) is None
    assert capsys.readouterr().err == (
        "error: the key holds a character that isn't printable ASCII, as a file saved as UTF-16 "
        "or with a byte order mark does: nothing was kept\n"
    )
