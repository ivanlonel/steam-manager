"""Tests for the profile commands: adding, listing, showing and removing profiles."""

import io
import json
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, override

import keyring.errors
import pytest

from steam_manager.actions.context import ProfileChoiceError
from steam_manager.actions.signin import LEFT_BEHIND
from steam_manager.credentials import (
    GOOGLE_SERVICE,
    IGDB_SERVICE,
    ITAD_SERVICE,
    NOTION_SERVICE,
    SERVICE,
    SignIn,
    forget_itad_key,
    recall,
    recall_itad_key,
    recall_twitch_app,
    remember,
    remember_google_key,
    remember_itad_key,
    remember_notion_token,
    remember_twitch_app,
)
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from steam_manager.profiles import SETTINGS_FILE
from tests._fakes import LockedServiceStore, MemoryStore
from tests.steam_manager._accounts import GABEN, NO_STORE, NOW, OTHER, Auth, add_profile
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._tokens import MOBILE, fake_token
from tests.steam_manager.cli.conftest import Terminal, itad_on
from tests.steam_manager.cloud._google import EMAIL, KEY

if TYPE_CHECKING:
    from tests.steam_manager.cli.conftest import Run


def test_profile_add_takes_a_profile_url(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile URL is read for its SteamID, and the settings are written normalized."""
    url = f"https://steamcommunity.com/profiles/{GABEN}"

    code = run("profile", "add", url, "--country", "br", "--fallback", "us", "--fallback", "GB")

    assert code == 0
    folder = home / str(GABEN)
    settings = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
    assert (settings["home_country"], settings["fallback_countries"]) == ("BR", ["US", "GB"])
    assert str(folder) in capsys.readouterr().out


def test_empty_fallback_asks_no_fallback_country(run: Run, home: Path) -> None:
    """--empty-fallback leaves the profile without a fallback country: only home is asked."""
    assert run("profile", "add", str(GABEN), "--country", "BR", "--empty-fallback") == 0

    settings = json.loads((home / str(GABEN) / SETTINGS_FILE).read_text(encoding="utf-8"))
    assert settings["fallback_countries"] == []


def test_profile_add_can_turn_on_augmented_steam(run: Run, home: Path) -> None:
    """The profile can opt in to Augmented Steam when it is added."""
    assert run("profile", "add", str(GABEN), "--country", "BR", "--augmented-steam") == 0

    settings = json.loads((home / str(GABEN) / SETTINGS_FILE).read_text(encoding="utf-8"))
    assert settings["augmented_steam"] is True


def test_profile_add_itad_sets_it(run: Run, home: Path) -> None:
    """The profile can turn IsThereAnyDeal on when it is added; the key is kept apart."""
    assert run("profile", "add", str(GABEN), "--country", "BR", "--itad") == 0

    settings = json.loads((home / str(GABEN) / SETTINGS_FILE).read_text(encoding="utf-8"))
    assert settings["itad"] is True


def test_profile_add_refuses_a_bad_country(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A country that isn't two letters names the setting and creates nothing."""
    code = run("profile", "add", str(GABEN), "--country", "BRA")

    assert code == 1
    error = capsys.readouterr().err
    assert "home_country" in error
    assert "two letters" in error
    assert not home.exists()


def test_profile_add_refuses_an_account_with_a_profile(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Adding an account twice keeps the first profile and says where it is."""
    folder = add_profile(home)

    assert run("profile", "add", str(GABEN), "--country", "US") == 1
    assert str(folder) in capsys.readouterr().err


def test_profile_add_refuses_what_isnt_a_profile(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """Text that is neither a SteamID nor a profile URL is an error, not a guess."""
    assert run("profile", "add", "not a profile", "--country", "BR") == 1
    assert "not a profile" in capsys.readouterr().err


def test_add_refuses_bad_settings_before_asking_steam(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """Settings are checked before the vanity lookup, so a typo costs no request."""
    steam = FakeSteam()

    assert run("profile", "add", "somebody", "--country", "BRA", steam=steam) == 1

    assert "home_country" in capsys.readouterr().err
    assert not steam.asked


def test_add_reports_a_failed_lookup(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    """A lookup Steam keeps failing is an error naming the page, not a traceback."""
    steam = FakeSteam(fail=lambda _request: 500)

    assert run("profile", "add", "somebody", "--country", "BR", steam=steam) == 1

    error = capsys.readouterr().err
    assert error.startswith("error: GET https://steamcommunity.com/id/somebody failed: ")
    assert "Traceback" not in error


def test_a_failed_lookup_never_shows_the_query_string(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pasted URL can carry a token: a failed lookup's message leaves its query string out."""
    steam = FakeSteam(fail=lambda _request: 500)
    url = "https://steamcommunity.com/id/somebody?token=secret-x"

    assert run("profile", "add", url, "--country", "BR", steam=steam) == 1

    captured = capsys.readouterr()
    assert "secret-x" not in captured.out + captured.err
    assert [path for path, _ in steam.asked if "somebody" in path]


def test_profile_list_shows_each_profile(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each profile shows its SteamID, its countries and its language."""
    add_profile(home)
    add_profile(home, OTHER)

    assert run("profile", "list") == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"{GABEN}  BR  fallback US  english", f"{OTHER}  BR  fallback US  english"]


def test_list_shows_the_good_profiles_when_one_is_broken(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A broken settings file is an error of its own; the readable profiles are still listed."""
    add_profile(home)
    broken = add_profile(home, OTHER)
    (broken / SETTINGS_FILE).write_text("{}", encoding="utf-8")

    assert run("profile", "list") == 1

    captured = capsys.readouterr()
    assert captured.out.splitlines() == [f"{GABEN}  BR  fallback US  english"]
    assert captured.err.startswith(f"error: {broken / SETTINGS_FILE}: ")


def test_profile_list_without_profiles_says_how_to_add_one(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty list says what to do next."""
    assert run("profile", "list") == 0
    assert "profile add" in capsys.readouterr().out


def test_profile_show_names_the_folder(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Show prints where the profile's files are, then its settings."""
    folder = add_profile(home)

    assert run("profile", "show") == 0

    out = capsys.readouterr().out
    assert out.splitlines()[0] == str(folder)
    assert '"home_country": "BR"' in out


def test_profile_remove_asks_first(run: Run, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On a terminal, only a yes removes the profile."""
    folder = add_profile(home)
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))

    assert run("profile", "remove") == 0
    assert folder.exists()

    monkeypatch.setattr("sys.stdin", Terminal("y\n"))

    assert run("profile", "remove") == 0
    assert not folder.exists()


def test_remove_at_end_of_input_keeps_the_profile(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Input that ends before an answer, as Ctrl-Z or Windows' null device do, is no answer."""
    folder = add_profile(home)
    monkeypatch.setattr("sys.stdin", Terminal(""))

    assert run("profile", "remove") == 1
    assert folder.exists()
    output = capsys.readouterr()
    assert output.out.endswith(" and write log? [y/N] \n")
    assert output.err.endswith("; confirm with --yes\n")


def test_profile_remove_yes_skips_the_question(run: Run, home: Path) -> None:
    """--yes removes the profile without asking."""
    folder = add_profile(home)

    assert run("profile", "remove", "--yes", "--profile", str(GABEN)) == 0
    assert not folder.exists()


def test_profile_remove_refuses_without_a_terminal(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Piped input can't confirm: a script must say --yes."""
    folder = add_profile(home)
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))

    assert run("profile", "remove") == 1
    assert folder.exists()
    assert capsys.readouterr().err == (
        f"error: removing {folder} deletes its archive, which takes hours to fetch again, and its"
        " tracking statuses, custom lists and write log; confirm with --yes\n"
    )


def test_profile_remove_keeps_a_profile_whose_folder_is_in_use(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A folder Windows won't move, as while a SQL tool has its database open, stays whole."""
    folder = add_profile(home)

    def in_use(self: Path, _target: Path) -> Path:
        raise PermissionError(13, "The process cannot access the file", str(self))

    monkeypatch.setattr(Path, "rename", in_use)

    assert run("profile", "remove", "--yes") == 1
    assert (folder / SETTINGS_FILE).exists()
    assert "close" in capsys.readouterr().err


def test_a_failed_remove_without_strerror_says_why(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An error that carries no system message, only its text, still says why."""
    folder = add_profile(home)

    def held(_self: Path, _target: Path) -> Path:
        message = "held open by another program"
        raise OSError(message)

    monkeypatch.setattr(Path, "rename", held)

    assert run("profile", "remove", "--yes") == 1
    assert f"can't remove {folder}: held open by another program;" in capsys.readouterr().err


def test_profile_show_says_whether_signed_in(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sign-in shows when it ends; never the token."""
    add_profile(home)
    auth = Auth()

    run("profile", "show")
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))
    run("profile", "show")
    run("profile", "show", credentials=NO_STORE)

    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("Signed")]
    assert lines == [
        "Signed in: no",
        "Signed in: until 2027-06-16 12:00 UTC",
        (
            "Signed in: unknown, this system has no credential store steam-manager can use, "
            "so it can't keep a sign-in"
        ),
    ]


def test_profile_show_says_whether_igdb_is_on(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """IGDB is on while a Twitch app is kept; three keys' lines follow, and the sign-in is last."""
    add_profile(home)

    run("profile", "show")
    remember_twitch_app(store, GABEN, TwitchApp("secret-id", "secret-client"))
    run("profile", "show")
    run("profile", "show", credentials=LockedServiceStore(IGDB_SERVICE))

    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("IGDB")] == [
        "IGDB: off",
        "IGDB: on",
        "IGDB: unknown, the system's credential store failed (KeyringLocked)",
    ]
    assert [lines[index + 4] for index, line in enumerate(lines) if line.startswith("IGDB")] == [
        "Signed in: no"
    ] * 3
    assert not [line for line in lines if "secret-" in line]


def test_profile_show_says_whether_it_asks_itad(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The setting and the key, together, right after IGDB's line; the key itself never shows."""
    folder = add_profile(home)

    run("profile", "show")
    remember_itad_key(store, GABEN, ItadKey("secret-itad"))
    run("profile", "show")
    itad_on(folder)
    run("profile", "show")
    forget_itad_key(store, GABEN)
    run("profile", "show")
    run("profile", "show", credentials=LockedServiceStore(ITAD_SERVICE))

    lines = capsys.readouterr().out.splitlines()
    shown = [index for index, line in enumerate(lines) if line.startswith("IsThereAnyDeal")]
    assert [lines[index] for index in shown] == [
        "IsThereAnyDeal: off",
        "IsThereAnyDeal: off, a key is kept",
        "IsThereAnyDeal: on",
        "IsThereAnyDeal: on, but no key is kept: run steam-manager itad keep",
        "IsThereAnyDeal: unknown, the system's credential store failed (KeyringLocked)",
    ]
    assert [lines[index - 1] for index in shown] == ["IGDB: off"] * 5
    assert not [line for line in lines if "secret-" in line]


def test_profile_show_says_whether_a_notion_token_is_kept(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The line tells whether a token is kept, right after IsThereAnyDeal's, never the token."""
    add_profile(home)

    run("profile", "show")
    remember_notion_token(store, GABEN, "secret-notion")
    run("profile", "show")
    run("profile", "show", credentials=LockedServiceStore(NOTION_SERVICE))

    lines = capsys.readouterr().out.splitlines()
    shown = [index for index, line in enumerate(lines) if line.startswith("Notion")]
    assert [lines[index] for index in shown] == [
        "Notion: no token is kept",
        "Notion: a token is kept",
        "Notion: unknown, the system's credential store failed (KeyringLocked)",
    ]
    assert [lines[index - 1] for index in shown] == ["IsThereAnyDeal: off"] * 3
    assert not [line for line in lines if "secret-" in line]


def test_profile_show_says_whether_a_google_key_is_kept(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The line names the service account whose key is kept, after Notion's, never the key."""
    add_profile(home)

    run("profile", "show")
    remember_google_key(store, GABEN, KEY)
    run("profile", "show")
    run("profile", "show", credentials=LockedServiceStore(GOOGLE_SERVICE))

    lines = capsys.readouterr().out.splitlines()
    shown = [index for index, line in enumerate(lines) if line.startswith("Google Sheets")]
    assert [lines[index] for index in shown] == [
        "Google Sheets: no service account's key is kept",
        f"Google Sheets: the key of {EMAIL} is kept",
        "Google Sheets: unknown, the system's credential store failed (KeyringLocked)",
    ]
    assert [lines[index - 1] for index in shown] == ["Notion: no token is kept"] * 3
    assert not [line for line in lines if "secret-" in line]


def test_itad_off_with_a_failing_store_says_off(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the setting off, the profile doesn't ask IsThereAnyDeal, whatever the store says."""
    add_profile(home)

    run("profile", "show", credentials=LockedServiceStore(ITAD_SERVICE))

    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("IsThereAnyDeal")] == ["IsThereAnyDeal: off"]


def test_show_with_a_damaged_sign_in(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A damaged entry is shown as such, with what clears it."""
    add_profile(home)
    store.entries[SERVICE, str(GABEN)] = "not json"

    assert run("profile", "show") == 0

    assert capsys.readouterr().out.splitlines()[-1] == (
        f"Signed in: unknown, the sign-in kept for {GABEN} is damaged: run steam-manager signout"
    )


def test_show_with_a_kept_token_that_isnt_one(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A kept token that can't be read shows as unknown, never as a traceback or the token."""
    add_profile(home)
    remember(store, GABEN, SignIn("secret-not-a-token", renewable=True))

    assert run("profile", "show") == 0

    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("Signed in: unknown, ")
    assert "secret-" not in last


def test_show_with_an_expired_pasted_token(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pasted token that expired signs nothing in, and says when it expired."""
    add_profile(home)
    expired = NOW - timedelta(hours=1)
    remember(store, GABEN, SignIn(fake_token(GABEN, expired), renewable=False))

    assert run("profile", "show") == 0

    assert capsys.readouterr().out.splitlines()[-1] == (
        f"Signed in: no, the pasted token expired at {expired:%Y-%m-%d %H:%M} UTC"
    )


def test_profile_remove_signs_out(run: Run, home: Path, store: MemoryStore) -> None:
    """A removed profile's sign-in is revoked at Steam and forgotten, not left behind."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    assert run("profile", "remove", "--yes", steam=FakeSteam(auth=auth)) == 0

    assert recall(store, GABEN) is None
    assert auth.revoked == [auth.refresh]


def test_profile_remove_says_what_an_old_sign_in_leaves(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """An earlier version's sign-in goes with its profile, and its owner told where to end it."""
    folder = add_profile(home)
    old = fake_token(GABEN, NOW + timedelta(days=200), audience=MOBILE)
    remember(store, GABEN, SignIn(old, renewable=True))

    assert run("profile", "remove", "--yes") == 0

    assert capsys.readouterr().out == f"Removed {folder}. {LEFT_BEHIND}\n"


def test_profile_remove_without_a_credential_store_still_removes(run: Run, home: Path) -> None:
    """Where no sign-in can be kept, none is left to sign out of."""
    folder = add_profile(home)

    assert run("profile", "remove", "--yes", credentials=NO_STORE) == 0
    assert not folder.exists()


class LockedStore(MemoryStore):
    """A store that refuses every request, as a locked keychain does."""

    @override
    def get_password(self, service: str, username: str) -> NoReturn:
        """
        Refuse.

        :param service: Ignored.
        :param username: Ignored.
        :raise keyring.errors.KeyringLocked: Always.
        """
        raise keyring.errors.KeyringLocked


def test_profile_remove_forgets_the_twitch_app(run: Run, home: Path, store: MemoryStore) -> None:
    """A removed profile's Twitch app is forgotten with its sign-in, not left in the store."""
    add_profile(home)
    remember_twitch_app(store, GABEN, TwitchApp("secret-id", "secret-client"))

    assert run("profile", "remove", "--yes") == 0

    assert recall_twitch_app(store, GABEN) is None


def test_profile_remove_forgets_the_itad_key(run: Run, home: Path, store: MemoryStore) -> None:
    """A removed profile's IsThereAnyDeal key is forgotten with its sign-in and Twitch app."""
    add_profile(home)
    remember_itad_key(store, GABEN, ItadKey("secret-itad"))

    assert run("profile", "remove", "--yes") == 0

    assert recall_itad_key(store, GABEN) is None


def test_profile_remove_keeps_a_profile_whose_store_failed(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store that holds a sign-in but fails can't sign it out: the profile stays, for a retry."""
    folder = add_profile(home)

    assert run("profile", "remove", "--yes", credentials=LockedStore()) == 1

    assert folder.exists()
    assert capsys.readouterr().err == (
        f"error: the system's credential store failed (KeyringLocked); {folder} was kept\n"
    )


@pytest.mark.parametrize("locked", [IGDB_SERVICE, ITAD_SERVICE, NOTION_SERVICE])
def test_profile_remove_keeps_the_profile_when_forgetting_fails_after_the_signout(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str], locked: str
) -> None:
    """Signed out, but its Twitch app or key not forgotten, the profile stays, for a rerun."""
    folder = add_profile(home)
    store = LockedServiceStore(locked)
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    assert run("profile", "remove", "--yes", steam=FakeSteam(auth=auth), credentials=store) == 1

    assert folder.exists()
    assert auth.revoked == [auth.refresh]
    assert recall(store, GABEN) is None
    assert capsys.readouterr().err == (
        f"error: the system's credential store failed (KeyringLocked); {folder} was kept\n"
    )


def test_profile_remove_keeps_a_profile_steam_didnt_sign_out(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sign-in Steam didn't revoke keeps its profile, so sign-out can be tried again."""
    folder = add_profile(home)
    auth = Auth()
    auth.revocation = 2
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    assert run("profile", "remove", "--yes", steam=FakeSteam(auth=auth)) == 1

    assert folder.exists()
    assert "didn't revoke" in capsys.readouterr().err


def test_profile_remove_without_a_profile_removes_nothing(run: Run, home: Path) -> None:
    """An unknown SteamID is an error, and the profiles stay."""
    folder = add_profile(home)

    with pytest.raises(ProfileChoiceError, match=str(GABEN)):
        run("profile", "remove", "--yes", "--profile", str(OTHER))

    assert folder.exists()
