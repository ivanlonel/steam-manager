"""Tests for signing a profile in, by QR code, password or pasted token, and signing it out."""

import sys
from datetime import timedelta
from io import StringIO
from typing import TYPE_CHECKING, Final

import pytest
import segno
from rich.console import Console

from steam_manager.actions.signin import LEFT_BEHIND
from steam_manager.cli.signin import code_display, code_lines
from steam_manager.credentials import MACHINE_SERVICE, SERVICE, SignIn, recall, remember
from steam_manager.steam import _client_pb2 as pb
from tests._fakes import FailingWrites, MemoryStore
from tests.steam_manager._accounts import (
    ACCESS,
    CODE_URL,
    FIRST_CLIENT,
    GABEN,
    NO_STORE,
    NOW,
    OTHER,
    REPLACEMENT,
    Auth,
    add_profile,
)
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._tokens import CLIENT, MOBILE, fake_token
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.cli.conftest import Run

URL: Final = CODE_URL.format(FIRST_CLIENT)
"""What a QR sign-in's first code holds."""
RENEWED: Final = CODE_URL.format(FIRST_CLIENT + 1)
"""What the code Steam renews it to holds."""
EARLIER: Final = fake_token(GABEN, NOW + timedelta(days=100), audience=CLIENT)
"""The refresh token of the sign-in a profile had, when it has one."""
OLD: Final = fake_token(GABEN, NOW + timedelta(days=100), audience=MOBILE)
"""The refresh token of a sign-in an earlier version made."""
SIGNED_IN: Final = "Signed in; the sign-in is kept in the system's credential store."
"""What a successful sign-in prints last."""
AUTHORIZED: Final = "the account's authorized devices"
"""Where a sign-in steam-manager couldn't end is removed by hand."""
TYPED: Final = "secret-password"
"""What the user types, unseen, as the password."""
OR_APPROVED: Final = (
    "Steam Guard code from the Steam Mobile App, or Enter once approved in the app: "
)
"""What a password sign-in asks when Steam takes the mobile app's code or its approval."""


def typing(monkeypatch: pytest.MonkeyPatch, lines: str) -> None:
    """
    Type the answers a password sign-in asks for in sight: the account name, then the codes.

    :param monkeypatch: pytest's patcher.
    :param lines: The answers, each ended by a line break.
    """
    monkeypatch.setattr("sys.stdin", Terminal(lines))


def asked(steam: FakeSteam) -> list[str]:
    """
    Name the sign-in methods called, in order.

    :param steam: The fake Steam.
    :return: Each call's method.
    """
    return [
        name.removeprefix("Authentication.").removesuffix("#1") for name, _ in steam.servers.calls
    ]


def test_a_code_is_drawn_two_rows_per_line() -> None:
    """Each character stands for two modules, the upper and the lower, dark ones drawn."""
    rows = [[int(bool(module)) for module in row] for row in segno.make_qr(URL).matrix_iter()]
    rows += [[0] * len(rows[0])] * (len(rows) % 2)

    drawn = [[" ▀▄█".index(char) for char in line] for line in code_lines(URL)]

    assert [[char & 1 for char in line] for line in drawn] == rows[0::2]
    assert [[char >> 1 for char in line] for line in drawn] == rows[1::2]


def test_the_code_is_pure_black_on_pure_white() -> None:
    """A scanner wants dark modules on light: pure colors, which no terminal theme remaps."""
    screen = Terminal()
    console = Console(file=screen, force_terminal=True, color_system="truecolor")

    with code_display(console) as show:
        show(URL)

    assert "38;2;0;0;0" in screen.getvalue()
    assert "48;2;255;255;255" in screen.getvalue()


def test_a_renewed_code_is_drawn_over_the_old_one_on_a_terminal() -> None:
    """The cursor goes back up over the old code, so only the code to scan shows."""
    screen = Terminal()
    console = Console(file=screen, force_terminal=True, color_system="truecolor")

    with code_display(console) as show:
        show(URL)
        show(RENEWED)

    output = screen.getvalue()
    assert "\x1b[1A" in output
    assert code_lines(RENEWED)[0] in output
    assert "Steam renewed" not in output


def test_a_code_taller_than_the_terminal_shows_whole_while_it_waits() -> None:
    """A short terminal, such as an editor's panel, still shows every line of the code to scan."""
    screen = Terminal()
    console = Console(file=screen, force_terminal=True, color_system="truecolor", height=15)

    with code_display(console) as show:
        show(URL)
        waiting = screen.getvalue()

    assert all(line in waiting for line in code_lines(URL))


def test_a_line_on_stderr_shows_above_the_new_code() -> None:
    """A warning written while the code shows, as a retry's, goes above it, not into it."""
    screen = Terminal()
    console = Console(file=screen, force_terminal=True, color_system="truecolor")

    with code_display(console) as show:
        show(URL)
        sys.stderr.write("warning: retrying\n")
        show(RENEWED)

    output = screen.getvalue()
    assert output.count("warning: retrying") == 1
    assert output.index("warning: retrying") < output.rindex(code_lines(RENEWED)[0])


def test_a_renewed_code_is_printed_after_the_old_one_elsewhere() -> None:
    """Output that isn't a terminal can't move up, so the new code follows the old one."""
    page = StringIO()

    with code_display(Console(file=page)) as show:
        show(URL)
        show(RENEWED)

    output = page.getvalue()
    assert "\x1b[" not in output
    first, renewed = output.split("Steam renewed the code; scan this one:\n")
    assert code_lines(URL)[0] in first
    assert code_lines(RENEWED)[0] in renewed


def test_signin_shows_a_qr_code_and_keeps_the_refresh_token(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The code is scanned and approved, and the refresh token is kept, renewable."""
    add_profile(home)
    auth = Auth()

    assert run("signin", steam=FakeSteam(auth=auth)) == 0

    out = capsys.readouterr().out
    assert out.startswith(
        "Scan this code with the Steam Mobile App (Steam Guard, then the QR icon) and approve.\n"
    )
    assert all(line in out for line in code_lines(URL))
    assert out.endswith(f"{SIGNED_IN}\n")
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_signin_redraws_a_new_code(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A code Steam renews is shown again, and later polls ask about its client id."""
    add_profile(home)
    auth = Auth(("pending", "renewed", "approved"))

    assert run("signin", steam=FakeSteam(auth=auth)) == 0

    out = capsys.readouterr().out
    assert all(line in out for line in code_lines(RENEWED))
    assert auth.polled == [FIRST_CLIENT, FIRST_CLIENT, FIRST_CLIENT + 1]


def test_signin_again_ends_the_previous_sign_in(run: Run, home: Path, store: MemoryStore) -> None:
    """A new sign-in replaces the last one, revoked first, not left working unreachable."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(EARLIER, renewable=True))

    assert run("signin", steam=FakeSteam(auth=auth)) == 0

    assert auth.revoked == [EARLIER]
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_signin_says_that_the_previous_sign_in_is_the_one_kept(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """When Steam won't end the previous sign-in now, it doesn't read as the new one refused."""
    add_profile(home)
    auth = Auth()
    auth.logon_eresult = 84
    remember(store, GABEN, SignIn(EARLIER, renewable=True))

    assert run("signin", steam=FakeSteam(auth=auth)) == 1

    assert capsys.readouterr().err == (
        "error: Steam refused the logon (EResult 84), so the profile's sign-in is still kept: try "
        "again later, or remove steam-manager from the account's authorized devices on Steam\n"
    )
    assert recall(store, GABEN) == SignIn(EARLIER, renewable=True)


@pytest.mark.parametrize("how", [(), ("--password",), ("--token",)])
def test_signin_over_an_old_sign_in_says_what_is_left(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    how: tuple[str, ...],
) -> None:
    """An earlier version's sign-in is replaced unsent, and its owner told where to remove it."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(OLD, renewable=True))
    typing(monkeypatch, "secret-name\nBCDFG\n")
    pasted = fake_token(GABEN, NOW + timedelta(hours=20))
    secret = pasted if "--token" in how else TYPED

    assert run("signin", *how, steam=FakeSteam(auth=auth), typed=secret) == 0

    out = capsys.readouterr().out
    assert out.count(f"{LEFT_BEHIND}\n") == 1
    assert out.endswith(f"{SIGNED_IN}\n")
    assert (auth.logons, auth.revoked) == ([], [])


@pytest.mark.parametrize("how", [(), ("--password",)])
def test_a_sign_in_is_one_connection(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, how: tuple[str, ...]
) -> None:
    """A whole sign-in, its codes and polls, goes over one connection, closed at its end."""
    add_profile(home)
    steam = FakeSteam(auth=Auth(("pending", "renewed", "approved")))
    typing(monkeypatch, "secret-name\nWRONG\nBCDFG\n")

    assert run("signin", *how, steam=steam, typed=TYPED) == 0

    assert len(steam.servers.dialled) == 1
    assert steam.servers.open == 0


def test_signin_token_keeps_a_sign_in_when_the_new_token_is_refused(
    run: Run, home: Path, store: MemoryStore
) -> None:
    """A mistyped token changes nothing: the old sign-in is ended only for a good one."""
    add_profile(home)
    kept = SignIn(Auth().refresh, renewable=True)
    remember(store, GABEN, kept)

    assert run("signin", "--token", typed="secret-not-a-token") == 1

    assert recall(store, GABEN) == kept


def test_signin_refuses_another_account(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Approved by another account, the sign-in is revoked at Steam and nothing is kept."""
    add_profile(home)
    auth = Auth(account=OTHER)

    assert run("signin", steam=FakeSteam(auth=auth)) == 1

    assert capsys.readouterr().err == (
        f"error: the account that approved is {OTHER}, not this profile's {GABEN}: "
        "nothing was kept\n"
    )
    assert recall(store, GABEN) is None
    assert auth.revoked == [auth.refresh]


def test_signin_token_keeps_a_pasted_token(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pasted token is checked locally and kept as it is, not renewable; Steam isn't asked."""
    add_profile(home)
    steam = FakeSteam()
    token = fake_token(GABEN, NOW + timedelta(hours=20))

    assert run("signin", "--token", steam=steam, typed=f"  {token}\n") == 0

    assert capsys.readouterr().out == f"{SIGNED_IN}\n"
    assert recall(store, GABEN) == SignIn(token, renewable=False)
    assert not steam.asked


@pytest.mark.parametrize("separator", ["%7C%7C", "||"])
def test_signin_token_takes_the_whole_cookie_value(
    run: Run, home: Path, store: MemoryStore, separator: str
) -> None:
    """The steamLoginSecure cookie's value, the SteamID then the token, keeps the token alone."""
    add_profile(home)
    token = fake_token(GABEN, NOW + timedelta(hours=20))

    assert run("signin", "--token", typed=f"{GABEN}{separator}{token}\n") == 0

    assert recall(store, GABEN) == SignIn(token, renewable=False)


@pytest.mark.parametrize(
    ("token", "message"),
    [
        (
            fake_token(OTHER, NOW + timedelta(hours=20)),
            f"the token belongs to account {OTHER}, not this profile's {GABEN}",
        ),
        (
            fake_token(GABEN, NOW - timedelta(hours=1)),
            "the token expired at 2026-11-28 11:00 UTC: copy a new one",
        ),
        ("secret-not-a-token", "that isn't a Steam sign-in token"),
    ],
)
def test_signin_token_refuses_an_expired_or_foreign_token(  # pylint: disable=too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    token: str,
    message: str,
) -> None:
    """A token that can't serve this profile is refused, and isn't echoed back."""
    add_profile(home)

    assert run("signin", "--token", typed=token) == 1

    assert capsys.readouterr().err == f"error: {message}\n"
    assert recall(store, GABEN) is None


def test_signin_without_a_credential_store_fails_cleanly(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With nowhere to keep it, no sign-in is begun: Steam isn't asked, no code is shown."""
    add_profile(home)
    steam = FakeSteam(auth=Auth())

    assert run("signin", steam=steam, credentials=NO_STORE) == 1

    assert capsys.readouterr().err == (
        "error: this system has no credential store steam-manager can use, "
        "so it can't keep a sign-in\n"
    )
    assert not steam.asked


def test_a_store_that_cant_write_begins_no_sign_in(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store that reads but can't write is found out before Steam is asked, not after."""
    add_profile(home)
    steam = FakeSteam(auth=Auth())

    assert run("signin", steam=steam, credentials=FailingWrites()) == 1

    assert capsys.readouterr().err == (
        "error: the system's credential store failed (RuntimeError)\n"
    )
    assert not steam.asked


def test_an_abandoned_signin_keeps_nothing(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A code nobody approved in time, or a Ctrl-C while waiting, leaves no sign-in."""
    add_profile(home)

    assert run("signin", steam=FakeSteam(auth=Auth(("pending", "expired")))) == 1
    assert capsys.readouterr().err == "error: the sign-in wasn't approved in time\n"

    # cyclopts turns Ctrl-C into Python's own exit code, without a traceback.
    with pytest.raises(SystemExit) as caught:
        run("signin", steam=FakeSteam(auth=Auth(("pending", "interrupt"))))
    assert caught.value.code == 130
    assert recall(store, GABEN) is None


def test_no_output_ever_holds_a_token(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Signing in, refused or not, by code, password or paste, syncing and out, never prints a token.

    Nor the account name or password a password sign-in is given.
    """
    add_profile(home)
    add_profile(home, OTHER)
    pasted = fake_token(OTHER, NOW + timedelta(hours=20))
    approvals = [Auth(), Auth(account=OTHER)]
    approvals[0].replacement = REPLACEMENT

    run("signin", "--profile", str(GABEN), steam=FakeSteam(auth=approvals[0]))
    run("signin", "--profile", str(OTHER), steam=FakeSteam(auth=approvals[1]))
    run("sync", "library", "--profile", str(GABEN), steam=FakeSteam(auth=approvals[0]))
    run("signin", "--profile", str(GABEN), "--token", typed=pasted)
    run("signin", "--profile", str(OTHER), "--token", steam=FakeSteam(auth=Auth()), typed=pasted)
    run("signout", "--profile", str(GABEN), steam=FakeSteam(auth=Auth()))
    typing(monkeypatch, "secret-name\nWRONG\nBCDFG\n")
    run(
        "signin",
        "--profile",
        str(GABEN),
        "--password",
        steam=FakeSteam(auth=approvals[0]),
        typed=TYPED,
    )
    typing(monkeypatch, "secret-name\n")
    run(
        "signin",
        "--profile",
        str(GABEN),
        "--password",
        steam=FakeSteam(auth=approvals[1]),
        typed=TYPED,
    )

    shown = "".join(capsys.readouterr())
    tokens = (pasted, ACCESS, approvals[0].refresh, REPLACEMENT, "secret-name", TYPED)
    assert not [token for token in tokens if token in shown]


def test_signin_password_keeps_the_refresh_token(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The account name, the password and the mobile app's code give a renewable sign-in."""
    add_profile(home)
    auth = Auth()
    typing(monkeypatch, "secret-name\nBCDFG\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    out = capsys.readouterr().out
    assert out.startswith(f"Steam account name: {OR_APPROVED}")
    assert out.endswith(f"{SIGNED_IN}\n")
    assert auth.codes == ["BCDFG"]
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_signin_password_ends_the_earlier_sign_in_once_the_password_is_accepted(
    run: Run, home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The profile's earlier sign-in is revoked after Steam accepts the password, not before."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(EARLIER, renewable=True))
    steam = FakeSteam(auth=auth)
    typing(monkeypatch, "secret-name\nBCDFG\n")

    assert run("signin", "--password", steam=steam, typed=TYPED) == 0

    methods = asked(steam)
    assert auth.revoked == [EARLIER]
    assert methods.index("BeginAuthSessionViaCredentials") < methods.index("RevokeToken")
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_a_refused_password_keeps_the_earlier_sign_in(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A mistyped password changes nothing: no code is asked for, and nothing is revoked."""
    add_profile(home)
    auth = Auth()
    auth.begin_eresult = 5
    kept = SignIn(EARLIER, renewable=True)
    remember(store, GABEN, kept)
    typing(monkeypatch, "secret-name\nBCDFG\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 1

    assert capsys.readouterr().err == (
        "error: Steam refused the account name or password (EResult 5)\n"
    )
    assert recall(store, GABEN) == kept
    assert (auth.codes, auth.revoked) == ([], [])


def test_another_accounts_name_is_refused_before_any_code(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The name of another account is refused before Steam Guard: no sign-in exists to end."""
    add_profile(home)
    auth = Auth(account=OTHER)
    kept = SignIn(EARLIER, renewable=True)
    remember(store, GABEN, kept)
    typing(monkeypatch, "secret-name\nBCDFG\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 1

    assert capsys.readouterr().err == (
        f"error: the account name is account {OTHER}'s, not this profile's {GABEN}: "
        "nothing was kept\n"
    )
    assert recall(store, GABEN) == kept
    assert (auth.codes, auth.revoked) == ([], [])


def test_a_wrong_code_is_asked_for_again(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A mistyped or stale code is asked for again, and the next one completes the sign-in."""
    add_profile(home)
    auth = Auth()
    typing(monkeypatch, "secret-name\nWRONG\nBCDFG\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    assert auth.codes == ["WRONG", "BCDFG"]
    assert "Steam refused that code; try again.\n" in capsys.readouterr().out
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_no_code_ends_the_sign_in(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Input that ends where a code is asked for ends the command, never a loop of tries."""
    add_profile(home)
    auth = Auth()
    typing(monkeypatch, "secret-name\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 1

    assert capsys.readouterr().err == "error: no code was given\n"
    assert not auth.codes
    assert recall(store, GABEN) is None


def test_an_email_code_is_asked_for_as_such(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An account whose Steam Guard emails a code is asked for that code, sent as an email's."""
    add_profile(home)
    steam = FakeSteam(auth=Auth(confirmations=(2,)))
    typing(monkeypatch, "secret-name\nBCDFG\n")

    assert run("signin", "--password", steam=steam, typed=TYPED) == 0

    assert "Steam Guard code from the email Steam sent: " in capsys.readouterr().out
    sent = dict(steam.servers.calls)["Authentication.UpdateAuthSessionWithSteamGuardCode#1"]
    code = pb.CAuthentication_UpdateAuthSessionWithSteamGuardCode_Request.FromString(sent)
    assert code.code_type == 2


def test_a_lower_case_code_is_sent_in_capitals(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steam Guard codes are capitals and digits, so a code typed in lower case still works."""
    add_profile(home)
    auth = Auth()
    typing(monkeypatch, "secret-name\n bcdfg \n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    assert auth.codes == ["BCDFG"]


def test_enter_once_approved_in_the_app_waits_for_the_approval(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offered a code and an approval, as Steam offers both, Enter once approved waits for it."""
    add_profile(home)
    auth = Auth()
    typing(monkeypatch, "secret-name\n\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    assert OR_APPROVED in capsys.readouterr().out
    assert not auth.codes
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_a_code_prompt_says_where_an_approval_goes(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Offered an emailed code and an emailed link, the prompt names the link as the approval."""
    add_profile(home)
    typing(monkeypatch, "secret-name\nBCDFG\n")

    assert (
        run("signin", "--password", steam=FakeSteam(auth=Auth(confirmations=(2, 5))), typed=TYPED)
        == 0
    )

    assert (
        "Steam Guard code from the email Steam sent, or Enter once approved by the email's link: "
        in capsys.readouterr().out
    )


def test_enter_is_no_code_when_steam_takes_no_approval(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Offered a code alone, Enter gives no code and ends the command: nothing would approve."""
    add_profile(home)
    auth = Auth(confirmations=(3,))
    typing(monkeypatch, "secret-name\n\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 1

    out, err = capsys.readouterr()
    assert out.endswith("Steam Guard code from the Steam Mobile App: ")
    assert err == "error: no code was given\n"
    assert not auth.codes


def test_an_approval_in_the_app_is_waited_for(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offered only an approval in the mobile app, the sign-in says so and waits for it."""
    add_profile(home)
    auth = Auth(confirmations=(4,))
    typing(monkeypatch, "secret-name\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    assert "Approve the sign-in in the Steam Mobile App.\n" in capsys.readouterr().out
    assert not auth.codes
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_an_account_without_steam_guard_signs_in_at_once(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An account without Steam Guard is asked for no code."""
    add_profile(home)
    auth = Auth(confirmations=(1,))
    typing(monkeypatch, "secret-name\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    assert "Steam Guard" not in capsys.readouterr().out
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_no_confirmation_offered_says_so(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Steam offering no confirmation says so, and the earlier sign-in stays, neither ended."""
    add_profile(home)
    auth = Auth(confirmations=())
    remember(store, GABEN, SignIn(EARLIER, renewable=True))
    typing(monkeypatch, "secret-name\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 1

    assert capsys.readouterr().err == "error: Steam offered no way to confirm the sign-in\n"
    assert not auth.revoked
    assert recall(store, GABEN) == SignIn(EARLIER, renewable=True)


def test_the_earlier_sign_in_ends_before_the_first_code_is_asked(
    run: Run, home: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once Steam accepts the password, the earlier sign-in ends before any code is asked for."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(EARLIER, renewable=True))
    answers = iter(["secret-name", "BCDFG"])
    revoked_by: list[list[str]] = []

    def answering(_prompt: str) -> str:
        revoked_by.append(list(auth.revoked))
        return next(answers)

    monkeypatch.setattr("builtins.input", answering)

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 0

    assert revoked_by == [[], [EARLIER]]


def test_a_guard_it_cant_satisfy_is_named(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A confirmation steam-manager can't give is named, and the earlier sign-in is kept."""
    add_profile(home)
    auth = Auth(confirmations=(6,))
    kept = SignIn(EARLIER, renewable=True)
    remember(store, GABEN, kept)
    typing(monkeypatch, "secret-name\n")

    assert run("signin", "--password", steam=FakeSteam(auth=auth), typed=TYPED) == 1

    assert capsys.readouterr().err == (
        "error: Steam asks for a confirmation steam-manager can't give (EAuthSessionGuardType 6)\n"
    )
    assert recall(store, GABEN) == kept
    assert not auth.revoked


def test_password_and_token_together_ask_nothing(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sign-in is one kind or the other: both is an error before anything is asked."""
    add_profile(home)
    steam = FakeSteam(auth=Auth())

    assert run("signin", "--password", "--token", steam=steam, typed=TYPED) == 1

    assert capsys.readouterr().err == "error: --token and --password can't be used together\n"
    assert not steam.asked


@pytest.mark.parametrize(
    ("lines", "typed", "missing"),
    [
        ("", TYPED, "account name"),
        ("  \n", TYPED, "account name"),
        ("secret-name\n", "", "password"),
    ],
)
def test_nothing_typed_asks_steam_nothing(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lines: str,
    typed: str,
    missing: str,
) -> None:
    """An account name or password left empty, or input that ended, asks Steam nothing."""
    add_profile(home)
    steam = FakeSteam(auth=Auth())
    typing(monkeypatch, lines)

    assert run("signin", "--password", steam=steam, typed=typed) == 1

    assert capsys.readouterr().err == f"error: no {missing} was given\n"
    assert not steam.asked


def test_signout_forgets_and_revokes(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Signing out revokes the sign-in at Steam, then forgets it; twice is harmless."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    assert run("signout", steam=FakeSteam(auth=auth)) == 0
    assert run("signout", steam=FakeSteam(auth=auth)) == 0

    assert capsys.readouterr().out == "Signed out.\nNot signed in.\n"
    assert auth.revoked == [auth.refresh]
    assert recall(store, GABEN) is None


def test_signout_of_an_old_sign_in_says_what_is_left(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """An earlier version's sign-in is forgotten unsent: the line says what its owner must do."""
    add_profile(home)
    remember(store, GABEN, SignIn(OLD, renewable=True))
    steam = FakeSteam()

    assert run("signout", steam=steam) == 0

    assert capsys.readouterr().out == f"{LEFT_BEHIND}\n"
    assert recall(store, GABEN) is None
    assert not steam.asked


def test_signout_ends_the_token_a_sync_replaced(run: Run, home: Path, store: MemoryStore) -> None:
    """Once Steam replaced the refresh token during a sync, signing out revokes the new one."""
    add_profile(home)
    auth = Auth()
    auth.replacement = REPLACEMENT
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    assert run("sync", "library", steam=FakeSteam(auth=auth, token=ACCESS)) == 0
    assert run("signout", steam=FakeSteam(auth=auth)) == 0

    assert auth.revoked == [REPLACEMENT]
    assert recall(store, GABEN) is None


def test_signout_of_a_pasted_token_asks_steam_nothing(
    run: Run, home: Path, store: MemoryStore
) -> None:
    """A pasted token can't be revoked from here; it is forgotten, and expires on its own."""
    add_profile(home)
    steam = FakeSteam()
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW + timedelta(hours=1)), renewable=False))

    assert run("signout", steam=steam) == 0

    assert recall(store, GABEN) is None
    assert not steam.asked


def test_signout_keeps_a_sign_in_steam_didnt_revoke(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Forgetting a sign-in Steam still accepts would leave it working, out of reach."""
    add_profile(home)
    auth = Auth()
    auth.revocation = 2
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    assert run("signout", steam=FakeSteam(auth=auth)) == 1

    assert capsys.readouterr().err == (
        "error: Steam didn't revoke the sign-in (EResult 2), so the profile's sign-in is still "
        "kept: try again later, or remove steam-manager from the account's authorized devices on "
        "Steam\n"
    )
    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_signout_clears_a_damaged_sign_in(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A damaged entry has nothing Steam could revoke: signing out forgets it."""
    add_profile(home)
    store.entries[SERVICE, str(GABEN)] = "not json"
    steam = FakeSteam()

    assert run("signout", steam=steam) == 0

    assert capsys.readouterr().out == "Signed out.\n"
    assert recall(store, GABEN) is None
    assert not steam.asked


def test_signin_replaces_a_damaged_sign_in(run: Run, home: Path, store: MemoryStore) -> None:
    """A damaged entry doesn't stop a new sign-in, which replaces it."""
    add_profile(home)
    store.entries[SERVICE, str(GABEN)] = "not json"
    auth = Auth()

    assert run("signin", steam=FakeSteam(auth=auth)) == 0

    assert recall(store, GABEN) == SignIn(auth.refresh, renewable=True)


def test_another_account_whose_revocation_fails_is_named(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another account's sign-in Steam didn't end is named, with what its owner must do."""
    add_profile(home)
    auth = Auth(account=OTHER)
    auth.revocation = 2

    assert run("signin", steam=FakeSteam(auth=auth)) == 1

    assert capsys.readouterr().err == (
        f"error: the account that approved is {OTHER}, not this profile's {GABEN}, and ending "
        "its sign-in failed (Steam didn't revoke the sign-in (EResult 2)): remove steam-manager "
        "from that account's authorized devices on Steam\n"
    )
    assert recall(store, GABEN) is None


@pytest.mark.parametrize(
    ("revocation", "ending"),
    [
        (1, "the sign-in was ended at Steam"),
        (2, f"ending the sign-in at Steam failed: remove steam-manager from {AUTHORIZED}"),
    ],
)
def test_a_store_that_fails_after_approval_ends_the_sign_in(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str], revocation: int, ending: str
) -> None:
    """An approved sign-in the store can't keep is ended at Steam, not left working unkept."""
    add_profile(home)
    auth = Auth()
    auth.revocation = revocation
    credentials = FailingWrites()
    credentials.entries[MACHINE_SERVICE, str(GABEN)] = "this computer"

    assert run("signin", steam=FakeSteam(auth=auth), credentials=credentials) == 1

    error = f"error: the system's credential store failed (RuntimeError); {ending}\n"
    assert capsys.readouterr().err == error
    assert auth.revoked == [auth.refresh]
