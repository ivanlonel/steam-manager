"""Tests for keeping a profile's sign-in in the system's credential store."""

# pylint: disable=too-many-lines  # tests mirror src one module to one, and credentials.py is one

import asyncio
import json
import traceback
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, NoReturn, override

import keyring.errors
import pytest
from keyring.backends.fail import Keyring as NoStore

from steam_manager.credentials import (
    ACCESS_SERVICE,
    CELL_SERVICE,
    GOOGLE_SERVICE,
    IGDB_SERVICE,
    ITAD_SERVICE,
    MACHINE_SERVICE,
    NOTION_SERVICE,
    SERVICE,
    CredentialStoreError,
    DamagedGoogleKeyError,
    DamagedItadKeyError,
    DamagedSignInError,
    DamagedTwitchAppError,
    NoCredentialStoreError,
    SignIn,
    access_token,
    forget,
    forget_google_key,
    forget_itad_key,
    forget_machine_id,
    forget_notion_token,
    forget_twitch_app,
    machine_id,
    recall,
    recall_google_key,
    recall_itad_key,
    recall_notion_token,
    recall_twitch_app,
    remember,
    remember_google_key,
    remember_itad_key,
    remember_notion_token,
    remember_twitch_app,
)
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from steam_manager.steam.client import AccountLockedError, LogonRefusedError
from steam_manager.steam.signin import Renewal, SignInError, token_claims
from steam_manager.transport import RequestFailedError
from tests._fakes import FailingWrites, FakeClock, MemoryStore, transport_for
from tests.steam_manager._accounts import ACCESS, REPLACEMENT, Auth
from tests.steam_manager._cm import LICENSES
from tests.steam_manager._steam import FakeSteam, fake_transport
from tests.steam_manager._tokens import CLIENT, MOBILE, fake_token
from tests.steam_manager.cloud._google import KEY

if TYPE_CHECKING:
    from collections.abc import Iterable

    import httpx2

    from tests.steam_manager._cm import Received

NO_STORE: Final = NoStore()  # type: ignore[no-untyped-call]  # keyring leaves __init__ bare
"""What ``keyring.get_keyring()`` gives on a system without a credential store."""
STEAMID: Final = 76561197960287930
"""Steam's documented example SteamID64."""
NOW: Final = datetime(2026, 12, 1, 12, tzinfo=UTC)
"""The time the tests run at."""
TOKEN: Final = fake_token(STEAMID, NOW + timedelta(days=200), audience=CLIENT)
"""A token to keep."""
NEWER: Final = fake_token(STEAMID, NOW + timedelta(days=210), audience=CLIENT)
"""The token of a sign-in made after :data:`TOKEN`'s."""
NAME: Final = "secret-name"
"""The name the profile's account signs in with."""
KEPT: Final = SignIn(TOKEN, renewable=True, account_name=NAME)
"""A sign-in to keep."""
EVENING: Final = token_claims(ACCESS).expires - timedelta(hours=12)
"""Half a day after a renewal gave :data:`ACCESS`, which lasts a day."""


def no_requests(_request: httpx2.Request) -> NoReturn:
    """
    Fail the test when a request is sent.

    :param _request: The request.
    :raise AssertionError: Always.
    """
    message = "no request was expected"
    raise AssertionError(message)


def test_the_store_holds_the_token_whether_it_renews_and_the_name() -> None:
    """One entry per profile, under the application's name and the SteamID, as JSON."""
    store = MemoryStore()

    remember(store, STEAMID, KEPT)

    entry = store.entries[SERVICE, str(STEAMID)]
    assert SERVICE == "steam-manager"
    assert json.loads(entry) == {"token": TOKEN, "renewable": True, "account_name": NAME}


def test_a_pasted_token_kept_without_a_name_still_serves() -> None:
    """An earlier version's entry has no account name, which a pasted token never needs."""
    store = MemoryStore()
    store.entries[SERVICE, str(STEAMID)] = json.dumps({"token": TOKEN, "renewable": False})
    transport = transport_for(no_requests, FakeClock())

    assert asyncio.run(access_token(transport, store, STEAMID, now=NOW)) == TOKEN


def test_a_sign_in_is_kept_per_profile() -> None:
    """Each profile reads back its own sign-in."""
    store = MemoryStore()
    other = fake_token(STEAMID + 1, NOW + timedelta(days=1))

    remember(store, STEAMID, KEPT)
    remember(store, STEAMID + 1, SignIn(other, renewable=False))

    assert recall(store, STEAMID) == KEPT
    assert recall(store, STEAMID + 1) == SignIn(other, renewable=False)
    assert recall(store, STEAMID + 2) is None


def test_forget_says_whether_there_was_one() -> None:
    """Forgetting removes the entry, and tells whether there was one to remove."""
    store = MemoryStore()
    remember(store, STEAMID, KEPT)

    assert forget(store, STEAMID) is True
    assert forget(store, STEAMID) is False
    assert recall(store, STEAMID) is None


@pytest.mark.parametrize(
    "entry",
    [
        "not json",
        "[]",
        "{}",
        '{"token": 1, "renewable": true}',
        '{"token": "t", "renewable": "yes"}',
        '{"token": "t", "renewable": true, "account_name": null}',
    ],
)
def test_a_damaged_entry_is_a_damaged_sign_in(entry: str) -> None:
    """An entry that isn't a sign-in as this program keeps one is damaged, and says so."""
    store = MemoryStore()
    store.entries[SERVICE, str(STEAMID)] = entry
    message = f"the sign-in kept for {STEAMID} is damaged: run steam-manager signout"

    with pytest.raises(DamagedSignInError, match=f"^{message}$"):
        recall(store, STEAMID)


def test_a_damaged_entry_is_never_quoted() -> None:
    """A damaged entry can hold a token: neither the error nor its chain quotes it."""
    store = MemoryStore()
    store.entries[SERVICE, str(STEAMID)] = '{"token": "secret-abc", "renewable": "secret-def"'

    with pytest.raises(DamagedSignInError) as caught:
        recall(store, STEAMID)

    assert "secret-" not in str(caught.value)
    assert caught.value.__suppress_context__


def test_forget_clears_a_damaged_entry() -> None:
    """A damaged entry is forgotten like any other."""
    store = MemoryStore()
    store.entries[SERVICE, str(STEAMID)] = "not json"

    assert forget(store, STEAMID) is True
    assert recall(store, STEAMID) is None


def test_the_sign_ins_repr_never_shows_its_token_or_its_name() -> None:
    """A sign-in in a traceback or a log line shows whether it renews, and nothing else."""
    shown = repr(KEPT)

    assert TOKEN not in shown
    assert NAME not in shown


def test_no_credential_store_raises_credential_store_error() -> None:
    """A system without a store says so in a line, whatever was asked of it."""
    message = (
        "this system has no credential store steam-manager can use, so it can't keep a sign-in"
    )

    for attempt in (
        lambda: remember(NO_STORE, STEAMID, KEPT),
        lambda: recall(NO_STORE, STEAMID),
        lambda: forget(NO_STORE, STEAMID),
    ):
        with pytest.raises(CredentialStoreError) as caught:
            attempt()
        assert str(caught.value) == message


class LockedStore(MemoryStore):
    """A store that refuses every request, as a locked keychain does."""

    @override
    def get_password(self, service: str, username: str) -> NoReturn:
        """
        Refuse.

        :param service: Ignored.
        :param username: Ignored.
        :raise keyring.errors.KeyringError: Always, quoting what it was given.
        """
        message = f"{service} {username} {TOKEN}"
        raise keyring.errors.KeyringError(message)


def test_a_store_that_fails_raises_credential_store_error_without_its_message() -> None:
    """A store's own message could quote anything, so only its kind is shown."""
    with pytest.raises(CredentialStoreError) as caught:
        recall(LockedStore(), STEAMID)

    assert str(caught.value) == "the system's credential store failed (KeyringError)"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


class error(Exception):  # noqa: N801, N818  # named as pywintypes names it
    """Stands for Windows' ``pywintypes.error``, which keyring lets through unwrapped."""


class NoLogonSessionStore(MemoryStore):
    """A store with no logon session to read, as Windows' is under OpenSSH or a scheduled task."""

    @override
    def get_password(self, service: str, username: str) -> NoReturn:
        """
        Refuse, as Windows' credential manager does with error 1312.

        :param service: Ignored.
        :param username: Ignored.
        :raise error: Always, quoting what it was given.
        """
        raise error(1312, "CredRead", f"{service} {username} {TOKEN}")


def test_a_store_error_keyring_doesnt_wrap_raises_credential_store_error() -> None:
    """A backend's own error, such as Windows' with no logon session, is no traceback."""
    with pytest.raises(CredentialStoreError) as caught:
        recall(NoLogonSessionStore(), STEAMID)

    assert str(caught.value) == "the system's credential store failed (error)"
    assert caught.value.__cause__ is None


def test_no_sign_in_gives_no_access_token() -> None:
    """A profile that never signed in reads public data only, and asks Steam nothing."""
    transport = transport_for(no_requests, FakeClock())

    assert asyncio.run(access_token(transport, MemoryStore(), STEAMID, now=NOW)) is None


def test_a_renewable_sign_in_mints_an_access_token() -> None:
    """A sign-in's refresh token logs the profile on, which buys it an access token."""
    auth = Auth()
    store = MemoryStore()
    remember(store, STEAMID, KEPT)

    token = asyncio.run(
        access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW)
    )

    assert token == ACCESS
    assert auth.logons == [(STEAMID, TOKEN)]


def signed_in() -> MemoryStore:
    """
    Make the store of a profile that signed in, and synced since.

    :return: The store, which holds the sign-in, the machine ID, the cell ID and the access token.
    """
    store = MemoryStore()
    remember(store, STEAMID, KEPT)
    store.entries[MACHINE_SERVICE, str(STEAMID)] = "this computer"
    store.entries[CELL_SERVICE, str(STEAMID)] = "31"
    store.entries[ACCESS_SERVICE, str(STEAMID)] = ACCESS
    return store


def test_a_kept_token_serves_without_a_logon() -> None:
    """What a renewal bought serves the day's other commands, once Steam says it still takes it."""
    auth = Auth()
    store = MemoryStore()
    remember(store, STEAMID, KEPT)
    steam = FakeSteam(auth=auth, token=ACCESS)

    tokens = [
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=EVENING))
        for _ in range(3)
    ]

    assert tokens == [ACCESS] * 3
    assert auth.logons == [(STEAMID, TOKEN)]
    assert ACCESS_SERVICE == "steam-manager-access"
    assert store.entries[ACCESS_SERVICE, str(STEAMID)] == ACCESS
    asked = [path for path, _ in steam.asked if "ISteamDirectory" not in path]
    assert asked == ["/IAccountPrivateAppsService/GetPrivateAppList/v1/"] * 2


def test_a_renewal_is_told_once_it_is_kept() -> None:
    """What it brought, such as the licenses, reaches the caller; a kept token brings nothing."""
    store = MemoryStore()
    remember(store, STEAMID, KEPT)
    steam = FakeSteam(auth=Auth(), token=ACCESS)
    told: list[tuple[Renewal, str]] = []

    def renewed(renewal: Renewal) -> None:
        told.append((renewal, store.entries[ACCESS_SERVICE, str(STEAMID)]))

    for _ in range(2):
        transport = fake_transport(steam)
        asyncio.run(access_token(transport, store, STEAMID, now=EVENING, renewed=renewed))

    assert told == [(Renewal(ACCESS, licenses=LICENSES), ACCESS)]


@pytest.mark.parametrize(
    ("left", "logons"), [(timedelta(hours=6, seconds=1), 0), (timedelta(hours=6), 1)]
)
def test_a_token_near_its_end_is_renewed(left: timedelta, logons: int) -> None:
    """A token serves only while it lasts longer than any run it could end in the middle of."""
    auth = Auth()
    now = token_claims(ACCESS).expires - left
    transport = fake_transport(FakeSteam(auth=auth, token=ACCESS))

    assert asyncio.run(access_token(transport, signed_in(), STEAMID, now=now)) == ACCESS

    assert len(auth.logons) == logons


@pytest.mark.parametrize("status", [401, 403])
def test_a_kept_token_steam_refuses_is_renewed(status: int) -> None:
    """A token Steam ended early is found out by the command that would use it, and replaced."""
    auth = Auth()
    steam = FakeSteam(
        auth=auth, fail=lambda request: status if "Private" in request.url.path else None
    )

    token = asyncio.run(access_token(fake_transport(steam), signed_in(), STEAMID, now=EVENING))

    assert token == ACCESS
    assert steam.asked[0][1] == {"access_token": ACCESS}
    assert auth.logons == [(STEAMID, TOKEN)]


def test_a_lock_that_ends_needs_no_new_sign_in() -> None:
    """The sign-in of an account Steam has locked is kept as it is, and serves once that ends."""
    auth = Auth()
    auth.locked = True
    steam = FakeSteam(auth=auth)
    store = MemoryStore()
    remember(store, STEAMID, KEPT)

    with pytest.raises(AccountLockedError):
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=NOW))
    assert recall(store, STEAMID) == KEPT
    assert (ACCESS_SERVICE, str(STEAMID)) not in store.entries

    auth.locked = False
    token = asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=NOW))
    assert token == ACCESS
    assert recall(store, STEAMID) == KEPT


def test_a_sign_in_ended_at_steam_is_noticed_at_once() -> None:
    """Neither the kept token nor the sign-in serves: the same command says so."""
    auth = Auth()
    auth.logon_eresult = 26
    steam = FakeSteam(auth=auth)

    with pytest.raises(SignInError):
        asyncio.run(access_token(fake_transport(steam), signed_in(), STEAMID, now=EVENING))


def test_a_kept_token_steam_doesnt_answer_about_stays() -> None:
    """An outage says nothing about the token: it is an error, and no logon is tried meanwhile."""
    store = signed_in()
    steam = FakeSteam(fail=lambda _request: 503)

    with pytest.raises(RequestFailedError, match="GetPrivateAppList/v1/ failed: HTTP 503"):
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=EVENING))

    assert store.entries == signed_in().entries


@pytest.mark.parametrize("entry", ["", "not a token", fake_token(STEAMID + 1, NOW)])
def test_a_kept_token_that_cant_serve_is_renewed(entry: str) -> None:
    """A damaged token, or another account's, counts as none: it never goes to Steam."""
    auth = Auth()
    store = signed_in()
    store.entries[ACCESS_SERVICE, str(STEAMID)] = entry
    steam = FakeSteam(auth=auth, token=ACCESS)

    assert asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=EVENING)) == ACCESS

    assert len(auth.logons) == 1
    assert not [path for path, _ in steam.asked if "Private" in path]
    assert store.entries[ACCESS_SERVICE, str(STEAMID)] == ACCESS


def test_signing_in_again_or_out_drops_the_kept_token() -> None:
    """A kept token goes with the sign-in that bought it, whatever takes that one's place."""
    again, out = signed_in(), signed_in()

    remember(again, STEAMID, replace(KEPT, token=NEWER))
    forget(out, STEAMID)

    assert (ACCESS_SERVICE, str(STEAMID)) not in again.entries
    assert (ACCESS_SERVICE, str(STEAMID)) not in out.entries


def test_a_token_bought_while_signing_out_isnt_kept() -> None:
    """A profile signed out during a renewal keeps nothing of it, though the run goes on."""
    auth = Auth()
    store = MemoryStore()
    remember(store, STEAMID, KEPT)

    def signed_out(received: Received) -> list[bytes]:
        forget(store, STEAMID)
        return auth(received)

    steam = FakeSteam(auth=signed_out)

    assert asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=NOW)) == ACCESS

    assert {service for service, _ in store.entries} == {MACHINE_SERVICE}


def test_every_logon_is_from_the_same_computer() -> None:
    """Each logon names the profile's machine ID, so Steam sees one computer, not a new one."""
    store = MemoryStore()
    remember(store, STEAMID, KEPT)
    steam = FakeSteam(auth=Auth())

    for days in range(2):
        later = NOW + timedelta(days=days)
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=later))

    sent = [received.body for received in steam.servers.received if received.number == 5514]
    assert len(sent) == 2
    assert len(set(sent)) == 1


def test_every_logon_names_the_account_and_the_cell_id_steam_last_gave() -> None:
    """The first logon names cell ID 0, and each later one what the last was answered with."""
    auth = Auth()
    store = MemoryStore()
    remember(store, STEAMID, KEPT)

    for auth.cell_id in (31, 4, 0):
        steam = FakeSteam(auth=auth)
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=NOW))

    assert auth.named == [(NAME, 0), (NAME, 31), (NAME, 4)]
    assert CELL_SERVICE == "steam-manager-cell"
    assert store.entries[CELL_SERVICE, str(STEAMID)] == "4"  # an answer without one leaves it


class RefusingStore(MemoryStore):
    """A store that refuses one service's entries, as Windows' does one longer than it holds."""

    def __init__(self, refused: str) -> None:
        """
        Make an empty store.

        :param refused: The service.
        """
        super().__init__()
        self._refused = refused

    @override
    def set_password(self, service: str, username: str, password: str) -> None:
        """
        Write an entry, unless it is the refused service's.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :param password: Its secret.
        :raise RuntimeError: For the refused service.
        """
        if service == self._refused:
            raise RuntimeError
        super().set_password(service, username, password)


@pytest.mark.parametrize(
    ("refused", "named"),
    [(ACCESS_SERVICE, [(NAME, 0), (NAME, 31)]), (CELL_SERVICE, [(NAME, 0)])],
    ids=["access token", "cell ID"],
)
def test_an_entry_the_store_refuses_leaves_the_other_kept(
    refused: str, named: list[tuple[str, int]]
) -> None:
    """Losing the access token costs each command a logon; losing the cell ID costs none."""
    auth = Auth()
    auth.cell_id = 31
    store = RefusingStore(refused)
    remember(store, STEAMID, KEPT)

    for _ in range(2):
        transport = fake_transport(FakeSteam(auth=auth, token=ACCESS))
        asyncio.run(access_token(transport, store, STEAMID, now=EVENING))

    assert auth.named == named


@pytest.mark.parametrize("entry", ["", "not a number", "-1", str(2**32)])
def test_a_cell_id_no_logon_can_name_counts_as_none(entry: str) -> None:
    """A damaged cell ID gives way to 0, as before Steam gave any, and then to Steam's."""
    auth = Auth()
    auth.cell_id = 4
    store = signed_in()
    store.entries[CELL_SERVICE, str(STEAMID)] = entry

    asyncio.run(access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW))

    assert auth.named == [(NAME, 0)]
    assert store.entries[CELL_SERVICE, str(STEAMID)] == "4"


@pytest.mark.parametrize(
    "old",
    [
        replace(KEPT, token=fake_token(STEAMID, NOW + timedelta(days=200), audience=MOBILE)),
        SignIn("secret-not-a-token", renewable=True, account_name=NAME),
        replace(KEPT, account_name=""),
    ],
    ids=["the mobile app's", "not a token", "no account name"],
)
def test_an_old_sign_in_sends_nothing(old: SignIn) -> None:
    """A sign-in an earlier version made, or a text that isn't a token, never goes to Steam."""
    store = MemoryStore()
    remember(store, STEAMID, old)
    steam = FakeSteam()

    with pytest.raises(SignInError, match="an earlier version's"):
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=NOW))

    assert not steam.asked
    assert not steam.servers.dialled
    assert recall(store, STEAMID) == old


def test_a_logon_refused_for_now_keeps_the_sign_in() -> None:
    """A refusal that isn't the sign-in's end, such as a rate limit, leaves it to try again."""
    auth = Auth()
    auth.logon_eresult = 84
    store = MemoryStore()
    remember(store, STEAMID, KEPT)

    with pytest.raises(LogonRefusedError, match="EResult 84"):
        asyncio.run(access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW))

    assert recall(store, STEAMID) == KEPT


def test_a_refresh_token_steam_replaces_is_kept() -> None:
    """A sync lets Steam replace the refresh token, and keeps the new one with the same name."""
    auth = Auth()
    auth.replacement = REPLACEMENT
    store = MemoryStore()
    remember(store, STEAMID, auth.sign_in)

    token = asyncio.run(
        access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW)
    )

    assert token == ACCESS
    assert recall(store, STEAMID) == SignIn(REPLACEMENT, renewable=True, account_name=NAME)
    assert store.entries[ACCESS_SERVICE, str(STEAMID)] == ACCESS


def unwritable(raised: type[Exception] = RuntimeError) -> FailingWrites:
    """
    Make a store that can't write any more, holding a profile's sign-in and machine ID.

    :param raised: What a write raises.
    :return: The store.
    """
    store = FailingWrites(raised)
    entry = {"token": TOKEN, "renewable": True, "account_name": NAME}
    store.entries[SERVICE, str(STEAMID)] = json.dumps(entry)
    store.entries[MACHINE_SERVICE, str(STEAMID)] = "this computer"
    return store


@pytest.mark.parametrize("given", [None, TOKEN], ids=["no refresh token", "the same one"])
def test_a_store_that_cannot_keep_the_token_still_serves(
    caplog: pytest.LogCaptureFixture, given: str | None
) -> None:
    """Most renewals leave the refresh token as it is, so a failed write costs one more logon."""
    auth = Auth()
    auth.replacement = given
    store = unwritable()

    token = asyncio.run(
        access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW)
    )

    assert token == ACCESS
    assert not auth.revoked
    assert recall(store, STEAMID) == KEPT
    failed = "the system's credential store failed (RuntimeError)"
    assert caplog.messages == [
        f"the access token can't be kept, so the next command logs on to Steam again: {failed}",
        f"the cell ID can't be kept, so the next logon names an earlier one: {failed}",
    ]


@pytest.mark.parametrize(
    ("revocation", "ending"),
    [
        (1, "the sign-in was ended at Steam"),
        (
            2,
            (
                "ending the sign-in at Steam failed: remove steam-manager from the account's "
                "authorized devices"
            ),
        ),
    ],
)
def test_a_replacement_the_store_cant_keep_is_ended(revocation: int, ending: str) -> None:
    """A new refresh token nothing keeps is revoked, not left working out of reach."""
    auth = Auth()
    auth.replacement = REPLACEMENT
    auth.revocation = revocation
    auth.cell_id = 31
    store = unwritable()

    with pytest.raises(CredentialStoreError) as caught:
        asyncio.run(access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW))

    assert str(caught.value) == f"the system's credential store failed (RuntimeError); {ending}"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    assert auth.revoked == [REPLACEMENT]
    assert auth.logons == [(STEAMID, TOKEN), (STEAMID, REPLACEMENT)]
    assert auth.named == [(NAME, 0), (NAME, 31)]


def test_a_replacement_steam_doesnt_answer_to_end_is_to_be_removed_by_hand() -> None:
    """When Steam can't be reached to end it either, the error says where to remove the sign-in."""
    auth = Auth()
    auth.replacement = REPLACEMENT

    def unreachable(received: Received) -> Iterable[bytes | None]:
        return [None] if "RevokeToken" in received.header.target_job_name else auth(received)

    steam = FakeSteam(auth=unreachable)

    with pytest.raises(CredentialStoreError, match="; ending the sign-in at Steam failed: remove"):
        asyncio.run(access_token(fake_transport(steam), unwritable(), STEAMID, now=NOW))


@pytest.mark.parametrize(
    "meanwhile", [None, replace(KEPT, token=NEWER)], ids=["signed out", "signed in again"]
)
def test_signing_out_or_in_during_a_renewal_isnt_undone(meanwhile: SignIn | None) -> None:
    """A replacement of a sign-in no longer kept is ended; the store's own sign-in serves."""
    auth = Auth()
    auth.replacement = REPLACEMENT
    store = MemoryStore()
    remember(store, STEAMID, auth.sign_in)

    def another_command_runs(received: Received) -> list[bytes]:
        answer = auth(received)
        if auth.replacement is not None and "Generate" in received.header.target_job_name:
            auth.replacement = None  # the first renewal's alone, which Steam just answered with
            forget(store, STEAMID)
            if meanwhile is not None:
                remember(store, STEAMID, meanwhile)
        return answer

    transport = fake_transport(FakeSteam(auth=another_command_runs))
    told: list[Renewal] = []
    token = asyncio.run(access_token(transport, store, STEAMID, now=NOW, renewed=told.append))

    assert token == (None if meanwhile is None else ACCESS)
    assert recall(store, STEAMID) == meanwhile
    assert auth.revoked == [REPLACEMENT]
    assert len(told) == (0 if meanwhile is None else 1)  # none of the renewal that was ended


def test_a_replacement_signed_out_of_that_steam_doesnt_end_is_to_be_removed_by_hand() -> None:
    """Who signed out during the renewal is told where to remove it, not to sign in again."""
    auth = Auth()
    auth.replacement = REPLACEMENT
    store = MemoryStore()
    remember(store, STEAMID, auth.sign_in)

    def signed_out(received: Received) -> Iterable[bytes | None]:
        forget(store, STEAMID)
        return [None] if "RevokeToken" in received.header.target_job_name else auth(received)

    steam = FakeSteam(auth=signed_out)
    message = "^the profile was signed out, or in again, meanwhile; ending the sign-in .* remove"

    with pytest.raises(CredentialStoreError, match=message):
        asyncio.run(access_token(fake_transport(steam), store, STEAMID, now=NOW))

    assert recall(store, STEAMID) is None


class ReadOnceStore(MemoryStore):
    """A store whose sign-ins read once each, as a keychain that locks in between does."""

    def __init__(self) -> None:
        """Start empty and unread."""
        super().__init__()
        self._read = False

    @override
    def get_password(self, service: str, username: str) -> str | None:
        """
        Read an entry, a sign-in only once.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :return: Its secret, or ``None`` when there is none.
        :raise RuntimeError: From a sign-in's second read on.
        """
        if service == SERVICE:
            if self._read:
                raise RuntimeError
            self._read = True
        return super().get_password(service, username)


def test_a_replacement_is_ended_when_the_store_cant_be_read_again() -> None:
    """A store that fails before the write leaves no new refresh token working out of reach."""
    auth = Auth()
    auth.replacement = REPLACEMENT
    store = ReadOnceStore()
    remember(store, STEAMID, auth.sign_in)

    with pytest.raises(CredentialStoreError, match=r"; the sign-in was ended at Steam$"):
        asyncio.run(access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW))

    assert auth.revoked == [REPLACEMENT]


def test_a_store_gone_once_it_was_read_is_a_failure() -> None:
    """
    A store missing only when a new refresh token comes is a failed store, not a missing one.

    With a missing one no sign-in can have been kept, which a sync ends with code 0.
    """
    auth = Auth()
    auth.replacement = REPLACEMENT
    store = unwritable(keyring.errors.NoKeyringError)

    with pytest.raises(CredentialStoreError) as caught:
        asyncio.run(access_token(fake_transport(FakeSteam(auth=auth)), store, STEAMID, now=NOW))

    assert not isinstance(caught.value, NoCredentialStoreError)


def test_a_pasted_token_is_used_until_it_expires() -> None:
    """A pasted token isn't renewable: it is the access token itself while it lasts."""
    store = MemoryStore()
    remember(store, STEAMID, SignIn(TOKEN, renewable=False))
    transport = transport_for(no_requests, FakeClock())

    assert asyncio.run(access_token(transport, store, STEAMID, now=NOW)) == TOKEN


def test_a_pasted_token_of_another_account_raises() -> None:
    """A token kept by hand for another account never serves this profile."""
    store = MemoryStore()
    remember(
        store, STEAMID, SignIn(fake_token(STEAMID + 1, NOW + timedelta(hours=1)), renewable=False)
    )
    transport = transport_for(no_requests, FakeClock())

    with pytest.raises(SignInError, match=f"belongs to account {STEAMID + 1}"):
        asyncio.run(access_token(transport, store, STEAMID, now=NOW))


def test_an_expired_pasted_token_raises() -> None:
    """Once a pasted token expires, the user is told when, and to copy a new one."""
    store = MemoryStore()
    expired = fake_token(STEAMID, datetime(2026, 11, 30, 18, 30, tzinfo=UTC))
    remember(store, STEAMID, SignIn(expired, renewable=False))
    transport = transport_for(no_requests, FakeClock())

    with pytest.raises(SignInError) as caught:
        asyncio.run(access_token(transport, store, STEAMID, now=NOW))

    assert str(caught.value) == "the token expired at 2026-11-30 18:30 UTC: copy a new one"


def test_the_machine_id_is_made_once_per_profile() -> None:
    """A profile's machine ID is made at random the first time, and the same from then on."""
    store = MemoryStore()

    made = machine_id(store, STEAMID)

    assert MACHINE_SERVICE == "steam-manager-machine"
    assert store.entries == {(MACHINE_SERVICE, str(STEAMID)): made}
    assert machine_id(store, STEAMID) == made
    assert len({made, machine_id(store, STEAMID + 1), machine_id(MemoryStore(), STEAMID)}) == 3


def test_the_machine_id_and_the_cell_id_outlive_a_sign_out() -> None:
    """Signing out and in again is the same computer's to Steam, in the same place."""
    store = signed_in()

    forget(store, STEAMID)

    assert store.entries == {
        (MACHINE_SERVICE, str(STEAMID)): "this computer",
        (CELL_SERVICE, str(STEAMID)): "31",
    }


def test_a_forgotten_machine_id_is_made_anew() -> None:
    """Forgetting a machine ID, with its cell ID, says whether there was one; the next is new."""
    store = MemoryStore()
    made = machine_id(store, STEAMID)
    store.entries[CELL_SERVICE, str(STEAMID)] = "31"

    assert forget_machine_id(store, STEAMID) is True
    assert not store.entries
    assert forget_machine_id(store, STEAMID) is False
    assert machine_id(store, STEAMID) != made


def test_a_machine_id_that_cant_be_kept_is_an_error() -> None:
    """A store that can't write gives no machine ID, which would change at every logon."""
    with pytest.raises(CredentialStoreError, match="credential store failed"):
        machine_id(FailingWrites(), STEAMID)


TWITCH: Final = TwitchApp("client-id", "secret-client")
"""A Twitch app to keep."""


def test_a_twitch_app_is_kept_per_profile() -> None:
    """One entry per profile, under IGDB's own service name and the SteamID, as JSON."""
    store = MemoryStore()

    remember_twitch_app(store, STEAMID, TWITCH)

    assert IGDB_SERVICE == "steam-manager-igdb"
    assert json.loads(store.entries[IGDB_SERVICE, str(STEAMID)]) == {
        "client_id": "client-id",
        "client_secret": "secret-client",
    }
    assert recall_twitch_app(store, STEAMID) == TWITCH
    assert recall_twitch_app(store, STEAMID + 1) is None


def test_forgetting_a_twitch_app_says_whether_there_was_one() -> None:
    """Forgetting removes the entry, and tells whether there was one to remove."""
    store = MemoryStore()
    remember_twitch_app(store, STEAMID, TWITCH)

    assert forget_twitch_app(store, STEAMID) is True
    assert forget_twitch_app(store, STEAMID) is False
    assert recall_twitch_app(store, STEAMID) is None


def test_the_sign_in_and_the_twitch_app_never_touch_each_other() -> None:
    """Signing out keeps the Twitch app, and forgetting the Twitch app keeps the sign-in."""
    store = MemoryStore()
    remember(store, STEAMID, KEPT)
    remember_twitch_app(store, STEAMID, TWITCH)

    forget(store, STEAMID)
    kept_app = recall_twitch_app(store, STEAMID)
    remember(store, STEAMID, KEPT)
    forget_twitch_app(store, STEAMID)

    assert kept_app == TWITCH
    assert recall(store, STEAMID) == KEPT


@pytest.mark.parametrize(
    "entry",
    [
        "not json",
        "[]",
        "{}",
        '{"client_id": "secret-id"}',
        '{"client_id": 1, "client_secret": "secret-x"}',
        '{"client_id": "secret-id", "client_secret": null}',
        # Blank, as a hand edit can leave them: no Twitch app has such a client ID or secret.
        '{"client_id": "", "client_secret": "secret-x"}',
        '{"client_id": "secret-id", "client_secret": " "}',
    ],
)
def test_a_damaged_twitch_app_names_the_profile_and_never_quotes_it(entry: str) -> None:
    """An entry that isn't a Twitch app as this program keeps one is damaged, and says so."""
    store = MemoryStore()
    store.entries[IGDB_SERVICE, str(STEAMID)] = entry
    message = f"the Twitch app kept for {STEAMID} is damaged: run steam-manager igdb keep"

    with pytest.raises(DamagedTwitchAppError, match=f"^{message}$") as caught:
        recall_twitch_app(store, STEAMID)

    assert isinstance(caught.value, CredentialStoreError)
    assert "secret-" not in "".join(traceback.format_exception(caught.value))


def test_the_twitch_apps_repr_never_shows_its_secret() -> None:
    """A Twitch app in a traceback or a log line shows its client ID, never its secret."""
    assert "secret-client" not in repr(TWITCH)


def test_no_credential_store_cant_keep_a_twitch_app() -> None:
    """A system without a store says it can't keep a Twitch app, whatever was asked of it."""
    message = (
        "this system has no credential store steam-manager can use, so it can't keep a Twitch app"
    )

    for attempt in (
        lambda: remember_twitch_app(NO_STORE, STEAMID, TWITCH),
        lambda: recall_twitch_app(NO_STORE, STEAMID),
        lambda: forget_twitch_app(NO_STORE, STEAMID),
    ):
        with pytest.raises(NoCredentialStoreError) as caught:
            attempt()
        assert str(caught.value) == message


ITAD_KEY: Final = ItadKey("secret-itad")
"""An IsThereAnyDeal key to keep."""


def test_an_itad_key_is_kept_per_profile() -> None:
    """One entry per profile, under IsThereAnyDeal's own service name and the SteamID."""
    store = MemoryStore()

    remember_itad_key(store, STEAMID, ITAD_KEY)

    assert ITAD_SERVICE == "steam-manager-itad"
    assert store.entries[ITAD_SERVICE, str(STEAMID)] == "secret-itad"
    assert recall_itad_key(store, STEAMID) == ITAD_KEY
    assert recall_itad_key(store, STEAMID + 1) is None


def test_forgetting_an_itad_key_says_whether_there_was_one() -> None:
    """Forgetting removes the entry, and tells whether there was one, without the others'."""
    store = MemoryStore()
    remember(store, STEAMID, KEPT)
    remember_twitch_app(store, STEAMID, TWITCH)
    remember_itad_key(store, STEAMID, ITAD_KEY)

    assert forget_itad_key(store, STEAMID) is True
    assert forget_itad_key(store, STEAMID) is False
    assert recall_itad_key(store, STEAMID) is None
    assert recall(store, STEAMID) == KEPT
    assert recall_twitch_app(store, STEAMID) == TWITCH


@pytest.mark.parametrize("entry", ["", " ", "\t\n"])
def test_a_blank_itad_key_is_damaged(entry: str) -> None:
    """A blank entry, as a hand edit can leave it, is no key: it is damaged, and says so."""
    store = MemoryStore()
    store.entries[ITAD_SERVICE, str(STEAMID)] = entry
    message = f"the IsThereAnyDeal key kept for {STEAMID} is damaged: run steam-manager itad keep"

    with pytest.raises(DamagedItadKeyError, match=f"^{message}$") as caught:
        recall_itad_key(store, STEAMID)

    assert isinstance(caught.value, CredentialStoreError)
    assert forget_itad_key(store, STEAMID) is True


def test_the_itad_keys_repr_never_shows_it() -> None:
    """A key in a traceback or a log line never shows."""
    assert "secret-itad" not in repr(ITAD_KEY)


def test_no_credential_store_cant_keep_an_itad_key() -> None:
    """A system without a store says it can't keep a key, whatever was asked of it."""
    message = (
        "this system has no credential store steam-manager can use, "
        "so it can't keep an IsThereAnyDeal key"
    )

    for attempt in (
        lambda: remember_itad_key(NO_STORE, STEAMID, ITAD_KEY),
        lambda: recall_itad_key(NO_STORE, STEAMID),
        lambda: forget_itad_key(NO_STORE, STEAMID),
    ):
        with pytest.raises(NoCredentialStoreError) as caught:
            attempt()
        assert str(caught.value) == message


def test_a_failing_store_never_quotes_the_itad_key() -> None:
    """A store that fails while reading a key is one error naming its kind, quoting nothing."""
    for attempt in (
        lambda: recall_itad_key(LockedStore(), STEAMID),
        lambda: forget_itad_key(LockedStore(), STEAMID),
    ):
        with pytest.raises(CredentialStoreError) as caught:
            attempt()
        assert str(caught.value) == "the system's credential store failed (KeyringError)"
        assert TOKEN not in "".join(traceback.format_exception(caught.value))


def test_a_notion_token_is_kept_per_profile() -> None:
    """One entry per profile, under Notion's own service name, apart from the other keys."""
    store = MemoryStore()
    remember_itad_key(store, STEAMID, ITAD_KEY)

    remember_notion_token(store, STEAMID, "secret-notion")

    assert NOTION_SERVICE == "steam-manager-notion"
    assert store.entries[NOTION_SERVICE, str(STEAMID)] == "secret-notion"
    assert recall_notion_token(store, STEAMID) == "secret-notion"
    assert recall_notion_token(store, STEAMID + 1) is None
    assert forget_notion_token(store, STEAMID) is True
    assert forget_notion_token(store, STEAMID) is False
    assert recall_notion_token(store, STEAMID) is None
    assert recall_itad_key(store, STEAMID) == ITAD_KEY


def test_a_blank_notion_token_is_none() -> None:
    """A blank entry, as a hand edit can leave it, is no token, and forgetting clears it."""
    store = MemoryStore()
    store.entries[NOTION_SERVICE, str(STEAMID)] = " "

    assert recall_notion_token(store, STEAMID) is None
    assert forget_notion_token(store, STEAMID) is True


def test_no_credential_store_cant_keep_a_notion_token() -> None:
    """A system without a store says it can't keep a token, whatever was asked of it."""
    for attempt in (
        lambda: remember_notion_token(NO_STORE, STEAMID, "secret-notion"),
        lambda: recall_notion_token(NO_STORE, STEAMID),
        lambda: forget_notion_token(NO_STORE, STEAMID),
    ):
        with pytest.raises(NoCredentialStoreError, match=r"so it can't keep a Notion token$"):
            attempt()


def test_a_key_longer_than_an_entry_takes_two() -> None:
    """A service account's key, past what an entry holds, is kept in numbered parts."""
    store = MemoryStore()

    remember_google_key(store, STEAMID, KEY)

    parts = {user: entry for (service, user), entry in store.entries.items()}
    assert sorted(parts) == [f"{STEAMID}:1", f"{STEAMID}:2"]
    assert all(len(entry) <= 1280 for entry in parts.values())
    assert {service for service, _ in store.entries} == {GOOGLE_SERVICE}
    assert recall_google_key(store, STEAMID) == KEY


def test_a_shorter_key_leaves_no_part_of_the_longer() -> None:
    """A key that takes fewer parts than the one it replaces leaves none of the old ones."""
    store = MemoryStore()
    longer = KEY.model_copy(update={"client_email": f"{'x' * 1000}@tests.example"})
    remember_google_key(store, STEAMID, longer)

    remember_google_key(store, STEAMID, KEY)

    assert sorted(user for _, user in store.entries) == [f"{STEAMID}:1", f"{STEAMID}:2"]
    assert recall_google_key(store, STEAMID) == KEY


def test_forget_removes_every_part() -> None:
    """Forgetting a key deletes each of its parts, and says whether there was one."""
    store = MemoryStore()
    remember_google_key(store, STEAMID, KEY)

    assert forget_google_key(store, STEAMID)
    assert not store.entries
    assert not forget_google_key(store, STEAMID)
    assert recall_google_key(store, STEAMID) is None


def test_a_damaged_google_key_is_never_quoted() -> None:
    """Parts that aren't a key say the key is damaged and how to replace it, quoting none."""
    store = MemoryStore()
    store.set_password(GOOGLE_SERVICE, f"{STEAMID}:1", '{"private_key": "secret-part')

    with pytest.raises(DamagedGoogleKeyError) as caught:
        recall_google_key(store, STEAMID)

    assert str(caught.value) == (
        f"the service account's key kept for {STEAMID} is damaged: run steam-manager google keep "
        "<key file>"
    )
    assert "secret" not in "".join(traceback.format_exception(caught.value))
