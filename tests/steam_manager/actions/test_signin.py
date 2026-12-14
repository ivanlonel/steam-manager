"""Tests for signing a profile in and out, the work the commands and the server share."""

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from steam_manager.actions.signin import confirmations, pasted_token, sign_out
from steam_manager.credentials import SignIn, recall, remember
from steam_manager.steam.signin import Guard, PasswordChallenge, SignInError
from tests.steam_manager._accounts import GABEN, NOW, Auth, fake_context
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._tokens import fake_token

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests._fakes import MemoryStore


def test_sign_out_revokes_then_forgets(home: Path, store: MemoryStore) -> None:
    """A renewable sign-in is revoked at Steam, then forgotten."""
    auth = Auth()
    remember(store, GABEN, SignIn(auth.refresh, renewable=True))

    signed_in = asyncio.run(sign_out(fake_context(home, FakeSteam(fail=auth), store), GABEN))

    assert signed_in
    assert auth.revoked == [auth.refresh]
    assert recall(store, GABEN) is None


def test_a_pasted_token_is_only_forgotten(home: Path, store: MemoryStore) -> None:
    """A token pasted from the browser can't be revoked from here, so Steam isn't asked."""
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW + timedelta(hours=1)), renewable=False))
    steam = FakeSteam()

    assert asyncio.run(sign_out(fake_context(home, steam, store), GABEN))
    assert steam.methods() == []
    assert recall(store, GABEN) is None


def test_sign_out_without_a_sign_in_says_so(home: Path, store: MemoryStore) -> None:
    """With nothing kept, nothing is asked and the answer says it wasn't signed in."""
    steam = FakeSteam()

    assert not asyncio.run(sign_out(fake_context(home, steam, store), GABEN))
    assert steam.methods() == []


def challenge_for(steamid: int, guards: Sequence[int]) -> PasswordChallenge:
    """
    Make the challenge Steam answers a password with.

    :param steamid: The account the name belongs to.
    :param guards: The confirmations Steam takes.
    :return: The challenge.
    """
    return PasswordChallenge(
        client_id="1",
        request_id="secret-request",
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
