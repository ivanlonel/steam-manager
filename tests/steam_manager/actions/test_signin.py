"""Tests for signing a profile in and out, the work the commands and the server share."""

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from steam_manager.actions.signin import (
    LEFT_BEHIND,
    confirmations,
    owned,
    pasted_token,
    ready,
    sign_out,
)
from steam_manager.credentials import (
    CELL_SERVICE,
    CredentialStoreError,
    SignIn,
    machine_id,
    recall,
    remember,
)
from steam_manager.steam.client import Logon
from steam_manager.steam.signin import Guard, PasswordChallenge, SignInError
from tests._fakes import FailingWrites
from tests.steam_manager._accounts import GABEN, NOW, OTHER, Auth, fake_context
from tests.steam_manager._steam import FakeSteam, fake_transport
from tests.steam_manager._tokens import MOBILE, fake_token

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests._fakes import MemoryStore


def test_sign_out_revokes_then_forgets(home: Path, store: MemoryStore) -> None:
    """A renewable sign-in is revoked at Steam, by a logon like any other, then forgotten."""
    auth = Auth()
    remember(store, GABEN, auth.sign_in)
    store.entries[CELL_SERVICE, str(GABEN)] = "31"

    said = asyncio.run(sign_out(fake_context(home, FakeSteam(auth=auth), store), GABEN))

    assert said == "Signed out."
    assert auth.logons == [(GABEN, auth.refresh)]
    assert auth.named == [(auth.account_name, 31)]
    assert auth.revoked == [auth.refresh]
    assert recall(store, GABEN) is None


@pytest.mark.parametrize(
    ("logon", "revocation", "why"),
    [
        (1, 2, "Steam didn't revoke the sign-in (EResult 2)"),
        (84, 1, "Steam refused the logon after too many attempts (EResult 84)"),
        (
            None,
            1,
            "CALL Authentication.RevokeToken failed: ConnectionClosedError after 3 attempts",
        ),
    ],
    ids=["refused", "refused for now", "no answer"],
)
def test_a_sign_in_that_cant_be_ended_is_kept(
    home: Path, store: MemoryStore, logon: int | None, revocation: int, why: str
) -> None:
    """Whatever keeps Steam from ending a sign-in, it says that it is kept, and what to do."""
    auth = Auth()
    auth.revocation = revocation
    auth.logon_eresult = logon or 1
    steam = FakeSteam(auth=auth if logon else lambda _received: [None])
    kept = auth.sign_in
    remember(store, GABEN, kept)

    with pytest.raises(SignInError) as caught:
        asyncio.run(sign_out(fake_context(home, steam, store), GABEN))

    assert str(caught.value) == (
        f"{why}, so the profile's sign-in is still kept: try again later, or remove "
        "steam-manager from the account's authorized devices on Steam"
    )
    assert recall(store, GABEN) == kept


def test_an_old_sign_in_is_forgotten_and_steam_not_told(home: Path, store: MemoryStore) -> None:
    """An earlier version's sign-in is never sent to Steam, so what is left there is said."""
    old = fake_token(GABEN, NOW + timedelta(days=200), audience=MOBILE)
    remember(store, GABEN, SignIn(old, renewable=True))
    steam = FakeSteam()

    said = asyncio.run(sign_out(fake_context(home, steam, store), GABEN))

    assert said == LEFT_BEHIND
    assert "authorized devices" in said
    assert not steam.asked
    assert recall(store, GABEN) is None


def test_ready_gives_the_machine_id(store: MemoryStore) -> None:
    """A store that can keep a sign-in gives the machine ID its logons will name."""
    assert ready(store, GABEN) == machine_id(store, GABEN)


def test_a_store_that_cant_write_isnt_ready() -> None:
    """A store that reads but can't write is found out before a sign-in begins, not after."""
    with pytest.raises(CredentialStoreError):
        ready(FailingWrites(), GABEN)


def test_another_accounts_sign_in_is_ended_as_its_own() -> None:
    """What another account approved is ended with that account logged on, not the profile's."""
    auth = Auth(account=OTHER)
    transport = fake_transport(FakeSteam(auth=auth))

    with pytest.raises(SignInError, match="nothing was kept"):
        asyncio.run(
            owned(transport, Logon(GABEN, auth.refresh, "this computer", auth.account_name))
        )

    assert auth.logons == [(OTHER, auth.refresh)]
    assert auth.revoked == [auth.refresh]


def test_a_pasted_token_is_only_forgotten(home: Path, store: MemoryStore) -> None:
    """A token pasted from the browser can't be revoked from here, so Steam isn't asked."""
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW + timedelta(hours=1)), renewable=False))
    steam = FakeSteam()

    said = asyncio.run(sign_out(fake_context(home, steam, store), GABEN))

    assert said == "Signed out."
    assert steam.methods() == []
    assert recall(store, GABEN) is None


def test_sign_out_without_a_sign_in_says_so(home: Path, store: MemoryStore) -> None:
    """With nothing kept, nothing is asked and the answer says it wasn't signed in."""
    steam = FakeSteam()

    assert asyncio.run(sign_out(fake_context(home, steam, store), GABEN)) == "Not signed in."
    assert steam.methods() == []


def challenge_for(steamid: int, guards: Sequence[int]) -> PasswordChallenge:
    """
    Make the challenge Steam answers a password with.

    :param steamid: The account the name belongs to.
    :param guards: The confirmations Steam takes.
    :return: The challenge.
    """
    return PasswordChallenge(
        client_id=1,
        request_id=b"secret-request",
        interval=5,
        steamid=steamid,
        guards=frozenset(guards),
    )


@pytest.mark.parametrize(
    ("guards", "expected"),
    [
        ([Guard.EMAIL_CODE], (Guard.EMAIL_CODE, None)),
        (
            [Guard.DEVICE_CODE, Guard.DEVICE_CONFIRMATION],
            (Guard.DEVICE_CODE, Guard.DEVICE_CONFIRMATION),
        ),
        ([Guard.DEVICE_CODE, Guard.EMAIL_CODE], (Guard.EMAIL_CODE, None)),
        ([Guard.EMAIL_CONFIRMATION], (None, Guard.EMAIL_CONFIRMATION)),
        ([Guard.EMAIL_CONFIRMATION, Guard.DEVICE_CONFIRMATION], (None, Guard.DEVICE_CONFIRMATION)),
        ([Guard.NONE], (None, None)),
    ],
)
def test_confirmations_name_the_code_and_the_approval(
    guards: Sequence[int], expected: tuple[Guard | None, Guard | None]
) -> None:
    """The code asked for and the approval waited for are each the first the command prefers."""
    assert confirmations(challenge_for(GABEN, guards), GABEN) == expected


@pytest.mark.parametrize(
    ("steamid", "guards", "message"),
    [
        (
            GABEN + 1,
            [Guard.EMAIL_CODE],
            (
                f"the account name is account {GABEN + 1}'s, not this profile's {GABEN}: "
                "nothing was kept"
            ),
        ),
        (GABEN, [], "Steam offered no way to confirm the sign-in"),
        (
            GABEN,
            [7, 6],
            "Steam asks for a confirmation steam-manager can't give (EAuthSessionGuardType 6, 7)",
        ),
    ],
)
def test_confirmations_refuse_what_cant_be_confirmed(
    steamid: int, guards: Sequence[int], message: str
) -> None:
    """Another account's name, no confirmation, or only unknown ones are refused, as in signin."""
    with pytest.raises(SignInError) as caught:
        confirmations(challenge_for(steamid, guards), GABEN)

    assert str(caught.value) == message


@pytest.mark.parametrize("pasted", ["{steamid}%7C%7C{token}", " {steamid}||{token}\n", "{token}"])
def test_pasted_token_reads_the_cookie_or_a_bare_token(pasted: str) -> None:
    """The cookie, URL-encoded or not, gives its token; a bare token passes as it is."""
    token = fake_token(GABEN, NOW + timedelta(hours=1))

    assert pasted_token(pasted.format(steamid=GABEN, token=token), GABEN, now=NOW) == token


def test_pasted_token_refuses_another_accounts() -> None:
    """A token another account's browser keeps can't serve the profile."""
    token = fake_token(GABEN + 1, NOW + timedelta(hours=1))

    with pytest.raises(SignInError) as caught:
        pasted_token(token, GABEN, now=NOW)

    assert (
        str(caught.value)
        == f"the token belongs to account {GABEN + 1}, not this profile's {GABEN}"
    )
