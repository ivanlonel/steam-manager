"""Tests for the google commands: keeping and forgetting a service account's key."""

from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.credentials import GOOGLE_SERVICE, recall_google_key, remember_google_key
from tests.steam_manager._accounts import GABEN, NO_STORE, add_profile
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.cloud._google import EMAIL, KEY, PEM, granted, key_file

if TYPE_CHECKING:
    from pathlib import Path

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run

REFUSAL: Final = {"error": "invalid_grant", "error_description": "Invalid JWT Signature."}
"""What Google answers a key it refuses."""
OAUTH_CLIENT: Final = (
    b'{"installed": {"client_id": "1-x.apps.googleusercontent.com", '
    b'"client_secret": "secret-oauth-6d2a", "token_uri": "https://oauth2.googleapis.com/token"}}'
)
"""An OAuth client's file, which the console offers beside a service account's key."""
P12: Final = b"0\x82\t\xa1\x02\x01\x030\x82\tg\x06\t*\x86H\x86\xf7\r\x01\x07\x01secret-p12"
"""The start of a P12 key, the console's other format."""


def google(answer: httpx2.Response | None = None) -> FakeSteam:
    """
    Make a Google that answers each token request alike.

    :param answer: The answer; a token by default.
    :return: The fake, which keeps what it was asked.
    """
    return FakeSteam(fail=lambda _request: answer or granted())


def test_keep_prints_the_email_to_share_with(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Google gives the key a token, the key is kept, and the email to share with is printed."""
    add_profile(home)
    steam = google()

    assert run("google", "keep", str(key_file(tmp_path)), steam=steam) == 0

    assert [path for path, _ in steam.asked] == ["/token"]
    assert recall_google_key(store, GABEN) == KEY
    assert "".join(capsys.readouterr()) == (
        f"Kept the service account's key for {GABEN}. Share each spreadsheet with {EMAIL}, as "
        "an editor.\n"
    )


@pytest.mark.parametrize(
    "content",
    [
        OAUTH_CLIENT,
        P12,
        f'{{"type": "service_account", "private_key": "{PEM[:900]}'.encode(),
        key_file.__doc__.encode() if key_file.__doc__ else b"",
    ],
    ids=["an OAuth client", "a P12 key", "a cut file", "text"],
)
def test_keep_refuses_a_file_that_isnt_a_service_account_key(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # fixtures
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    content: bytes,
) -> None:
    """A file that isn't a service account's key asks nothing, keeps nothing, and shows none."""
    add_profile(home)
    path = tmp_path / "download.json"
    path.write_bytes(content)
    steam = google()

    assert run("google", "keep", str(path), steam=steam) == 1

    assert not steam.asked
    assert recall_google_key(store, GABEN) is None
    said = "".join(capsys.readouterr())
    assert said == (
        f"error: {path} isn't a service account's key: in the Google Cloud console, open the "
        "service account, then Keys, Add key, JSON\n"
    )
    assert "secret" not in said


@pytest.mark.parametrize(
    "field",
    [{"private_key": "secret-not-a-key"}, {"client_email": None}, {"private_key_id": 7}],
    ids=["no RSA key", "no email", "no key id"],
)
def test_keep_refuses_a_key_file_missing_a_part(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # fixtures
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    field: dict[str, object],
) -> None:
    """A key file whose private key, email or key id can't serve is refused as no key."""
    add_profile(home)
    path = key_file(tmp_path, **field)

    assert run("google", "keep", str(path), steam=google()) == 1

    assert recall_google_key(store, GABEN) is None
    said = capsys.readouterr().err
    assert said.startswith(f"error: {path} isn't a service account's key: ")
    assert "secret" not in said


def test_keep_says_a_file_it_cant_read(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A file that isn't there is named, and nothing is asked."""
    add_profile(home)
    path = tmp_path / "missing.json"
    steam = google()

    assert run("google", "keep", str(path), steam=steam) == 1

    assert not steam.asked
    assert capsys.readouterr().err == f"error: can't read {path} (No such file or directory)\n"


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (
            httpx2.Response(400, json=REFUSAL),
            "Google refused the service account's key (invalid_grant: Invalid JWT Signature.)",
        ),
        (
            httpx2.Response(410),
            (
                "Google didn't answer (POST https://oauth2.googleapis.com/token failed: HTTP 410 "
                "after 1 attempt)"
            ),
        ),
    ],
    ids=["refused", "unanswered"],
)
def test_a_key_google_doesnt_accept_is_not_kept(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # fixtures
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    answer: httpx2.Response,
    said: str,
) -> None:
    """Nothing is kept of a key Google refuses or doesn't answer for."""
    add_profile(home)

    assert run("google", "keep", str(key_file(tmp_path)), steam=google(answer)) == 1

    assert recall_google_key(store, GABEN) is None
    assert capsys.readouterr().err == f"error: {said}: nothing was kept\n"


def test_keep_replaces_a_damaged_key(
    run: Run, home: Path, store: MemoryStore, tmp_path: Path
) -> None:
    """A damaged key in the store is no reason to refuse the key that replaces it."""
    add_profile(home)
    store.set_password(GOOGLE_SERVICE, f"{GABEN}:1", "damaged")

    assert run("google", "keep", str(key_file(tmp_path)), steam=google()) == 0

    assert recall_google_key(store, GABEN) == KEY


def test_forget_says_google_still_accepts_it(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Forgetting says whether a key was kept, and that Google accepts it until it is deleted."""
    add_profile(home)
    remember_google_key(store, GABEN, KEY)

    assert run("google", "forget") == 0
    assert run("google", "forget") == 0

    assert recall_google_key(store, GABEN) is None
    assert capsys.readouterr().out.splitlines() == [
        (
            f"Forgot the service account's key kept for {GABEN}. Google accepts it until you "
            "delete it in the Google Cloud console."
        ),
        f"No service account's key was kept for {GABEN}.",
    ]


@pytest.mark.parametrize("command", [["keep", "key.json"], ["forget"]], ids=["keep", "forget"])
def test_without_a_store_both_say_so(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    """With no credential store, no file is read, nothing is asked, and the command says why."""
    add_profile(home)
    steam = google()

    assert run("google", *command, steam=steam, credentials=NO_STORE) == 1

    assert not steam.asked
    assert capsys.readouterr().err == (
        "error: this system has no credential store steam-manager can use, so it can't keep "
        "a service account's key\n"
    )
