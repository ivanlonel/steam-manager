"""Tests for signing a profile in and out from its Profile page."""

# pylint: disable=too-many-lines  # tests mirror src one module to one, and web/signin.py is one

import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final, override

import pytest

from steam_manager.actions.signin import APPROVE, CODE, LEFT_BEHIND, SCAN, SIGNED_IN
from steam_manager.credentials import SignIn, recall, remember
from steam_manager.steam.signin import Guard
from steam_manager.web.common import changing_profile
from steam_manager.web.signin import signin_routes
from tests.steam_manager._accounts import FIRST_CLIENT, Auth
from tests.steam_manager._cm import reply
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager._tokens import CLIENT, MOBILE, fake_token
from tests.steam_manager.test_credentials import LockedStore
from tests.steam_manager.web.conftest import (
    NOON,
    STEAMID,
    sent,
    serving,
    syncing,
    web_profile,
)

if TYPE_CHECKING:
    import threading
    from collections.abc import Iterable
    from contextlib import AbstractContextManager
    from pathlib import Path

    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient
    from httpx2 import Response

    from steam_manager.web.syncs import Runs
    from tests._fakes import MemoryStore
    from tests.steam_manager._cm import Received

RUNNING: Final = (
    f"a sync or a Steam write is running for {STEAMID}: wait for it to end, or stop it"
)
"""What a sign-in or sign-out says while the profile's sync runs."""
NOTHING: Final = {"error": f"no sign-in is going on for {STEAMID}"}
"""What a code or a poll says when no sign-in waits."""
CHANGING: Final = f"{STEAMID}'s sign-in or profile is changing: try again once that ends"
"""What a sync's start says while the profile's sign-in or the profile changes."""
BUSY: Final = {"error": f"the sign-in of {STEAMID} is changing: try again in a moment"}
"""What another change of the sign-in, or a removal, says meanwhile."""
FIRST_QR: Final = int(NOON.timestamp() * 1000)
"""The number of the first QR code a server started at :data:`NOON` gives: its start, in ms."""


def earlier(store: MemoryStore, audience: tuple[str, ...] = CLIENT) -> SignIn:
    """
    Keep a sign-in the profile had before.

    :param store: The credential store.
    :param audience: What its token is for; :data:`MOBILE` for one an earlier version made.
    :return: The sign-in.
    """
    token = fake_token(STEAMID, NOON + timedelta(days=100), audience=audience)
    kept = SignIn(token, renewable=True, account_name="gaben")
    remember(store, STEAMID, kept)
    return kept


def hung_up(steam: FakeSteam) -> None:
    """
    Wait until no connection to Steam's client servers is open.

    :param steam: The fake Steam.
    """
    deadline = time.monotonic() + 10
    while steam.servers.open:
        assert time.monotonic() < deadline, "the connection stayed open"
        time.sleep(0.01)


@pytest.fixture(name="brief")
def brief_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Close a connection to Steam as soon as nothing is asked through it, not after a minute.

    :param monkeypatch: Changes how long it stays open.
    """
    monkeypatch.setattr("steam_manager.web.signin._IDLE_SECONDS", 0.0)


@pytest.mark.parametrize(
    "steps",
    [
        [("signin/qr", {})],
        [
            ("signin/password", {"account_name": "gaben", "password": "pw"}),
            ("signin/code", {"code": "BCDFG"}),
        ],
    ],
    ids=["qr", "password"],
)
def test_polls_share_one_connection(
    tmp_path: Path, store: MemoryStore, steps: list[tuple[str, dict[str, str]]]
) -> None:
    """A sign-in asks Steam all it asks through one connection, which a stopped server closes."""
    auth = Auth(
        ("pending", "pending", "approved"), account=STEAMID, confirmations=[Guard.DEVICE_CODE]
    )
    steam = FakeSteam(auth=auth)
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        for path, body in steps:
            sent(client, path, body)
        polls = [sent(client, "signin/poll").json()["state"] for _ in range(3)]
        held = steam.servers.open

    assert polls == ["waiting", "waiting", "signed-in"]
    assert len(steam.servers.dialled) == 1
    assert (held, steam.servers.open) == (1, 0)


@pytest.mark.usefixtures("brief")
def test_a_sign_in_nobody_polls_closes_its_connection(tmp_path: Path, store: MemoryStore) -> None:
    """A page left or closed leaves no connection open for long, though its sign-in still waits."""
    steam = FakeSteam(auth=Auth(account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        sent(client, "signin/qr")
        hung_up(steam)
        code = client.get(f"/p/{STEAMID}/signin/qr.svg")

    assert len(steam.servers.dialled) == 1
    assert code.status_code == 200


def test_a_poll_keeps_the_connection_open_for_longer(
    tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each question starts the minute anew: a sign-in still polled never loses its connection."""
    monkeypatch.setattr("steam_manager.web.signin._IDLE_SECONDS", 0.2)
    steam = FakeSteam(auth=Auth(("pending",), account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        sent(client, "signin/qr")
        monkeypatch.setattr("steam_manager.web.signin._IDLE_SECONDS", 60.0)
        sent(client, "signin/poll")
        time.sleep(0.4)
        held = steam.servers.open

    assert held == 1


@pytest.mark.usefixtures("brief")
def test_a_poll_after_that_connects_again(tmp_path: Path, store: MemoryStore) -> None:
    """A page that comes back, as from the phone's app, goes on with the same sign-in."""
    auth = Auth(("approved",), account=STEAMID)
    steam = FakeSteam(auth=auth)
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        sent(client, "signin/qr")
        hung_up(steam)
        polled = sent(client, "signin/poll").json()

    assert polled == {"state": "signed-in", "message": SIGNED_IN}
    assert auth.polled == [FIRST_CLIENT]
    assert len(steam.servers.dialled) == 2


@pytest.mark.usefixtures("brief")
def test_a_long_outage_never_ends_a_sign_in(tmp_path: Path, store: MemoryStore) -> None:
    """However many polls find Steam failing in a row, the sign-in waits, and one can end it."""
    steam = FakeSteam(auth=Auth(("approved",), account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        sent(client, "signin/qr")
        hung_up(steam)
        steam.fail = lambda _request: 503
        outage = [sent(client, "signin/poll").json() for _ in range(12)]
        steam.fail = lambda _request: None
        polled = sent(client, "signin/poll").json()

    assert outage == [{"state": "waiting", "qr": FIRST_QR}] * 12
    assert polled["state"] == "signed-in"


def test_qr_sign_in_keeps_the_approved_sign_in(tmp_path: Path, store: MemoryStore) -> None:
    """The old sign-in ends, the code is served unstored, and the approved sign-in is kept."""
    old = earlier(store)
    auth = Auth(account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        begun = sent(client, "signin/qr")
        revoked = list(auth.revoked)
        code = client.get(f"/p/{STEAMID}/signin/qr.svg")
        polls = [sent(client, "signin/poll").json() for _ in range(2)]
        after = client.get(f"/p/{STEAMID}/signin/qr.svg")

    assert begun.json() == {"state": "scan", "interval": 5, "qr": FIRST_QR}
    assert revoked == [old.token]
    assert code.status_code == 200
    assert code.headers["content-type"].startswith("image/svg+xml")
    assert code.headers["cache-control"] == "no-store"
    assert "<svg" in code.text
    assert polls == [
        {"state": "waiting", "qr": FIRST_QR},
        {"state": "signed-in", "message": SIGNED_IN},
    ]
    assert recall(store, STEAMID) == auth.sign_in
    assert after.status_code == 404


def test_a_renewed_qr_code_is_served(tmp_path: Path, store: MemoryStore) -> None:
    """A code Steam renews replaces the one served, and later polls ask about its client id."""
    auth = Auth(("renewed", "approved"), account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        first = client.get(f"/p/{STEAMID}/signin/qr.svg").text
        renewed = sent(client, "signin/poll").json()
        second = client.get(f"/p/{STEAMID}/signin/qr.svg").text
        approved = sent(client, "signin/poll").json()

    assert renewed == {"state": "waiting", "qr": FIRST_QR + 1}
    assert first != second
    assert approved["state"] == "signed-in"
    assert auth.polled == [FIRST_CLIENT, FIRST_CLIENT + 1]


def test_every_tab_hears_of_a_renewed_qr_code(tmp_path: Path, store: MemoryStore) -> None:
    """Whichever tab's poll got it, the next one's says which code waits, and so does a new one."""
    auth = Auth(("renewed", "pending"), account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        polls = [sent(client, "signin/poll").json() for _ in range(2)]
        again = sent(client, "signin/qr").json()

    assert polls == [{"state": "waiting", "qr": FIRST_QR + 1}] * 2
    # Never a number shown before: another tab would keep its old code.
    assert again["qr"] == FIRST_QR + 2


def test_qr_numbers_go_on_past_a_restart(tmp_path: Path, store: MemoryStore) -> None:
    """A server started later never gives a QR code a number the one before it gave."""
    profile = web_profile(tmp_path)
    renewing = Auth(("renewed", "pending"), account=STEAMID)
    with serving(profile, tmp_path, store, FakeSteam(auth=renewing)) as client:
        first = sent(client, "signin/qr").json()["qr"]
        renewed = sent(client, "signin/poll").json()["qr"]
    later_start = NOON + timedelta(seconds=1)
    with serving(
        profile, tmp_path, store, FakeSteam(auth=Auth(account=STEAMID)), now=later_start
    ) as client:
        later = sent(client, "signin/qr").json()["qr"]

    assert later > max(first, renewed)


def test_a_password_sign_in_tells_polls_so(tmp_path: Path, store: MemoryStore) -> None:
    """A tab still showing a QR code hears that a password sign-in replaced it."""
    auth = Auth(("pending",), account=STEAMID, confirmations=[Guard.NONE])
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})
        polled = sent(client, "signin/poll").json()

    assert polled == {"state": "waiting", "password": True}


def test_qr_approved_by_another_account_keeps_nothing(tmp_path: Path, store: MemoryStore) -> None:
    """Another account's approval is ended at Steam, nothing is kept, and the sign-in is over."""
    auth = Auth(("approved",), account=STEAMID + 1)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        refused = sent(client, "signin/poll")
        again = sent(client, "signin/poll")

    assert refused.status_code == 400
    assert refused.json() == {
        "error": f"the account that approved is {STEAMID + 1}, not this profile's {STEAMID}: "
        "nothing was kept"
    }
    assert auth.named == [(auth.account_name, 0)]  # its own name, not the profile's
    assert auth.revoked == [auth.refresh]
    assert recall(store, STEAMID) is None
    assert (again.status_code, again.json()) == (409, NOTHING)


def test_a_second_qr_beginning_replaces_the_first(tmp_path: Path, store: MemoryStore) -> None:
    """Begun twice, as from two tabs, the newest sign-in is the one polled."""
    auth = Auth(account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        sent(client, "signin/qr")
        sent(client, "signin/poll")

    assert auth.polled == [FIRST_CLIENT + 1]


def test_a_sign_in_over_an_old_one_says_what_is_left(tmp_path: Path, store: MemoryStore) -> None:
    """The page tells where to end an earlier version's sign-in, even after a try that failed."""
    earlier(store, MOBILE)
    auth = Auth(("expired", "approved"), account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        failed = sent(client, "signin/poll")
        sent(client, "signin/qr")
        polled = sent(client, "signin/poll").json()
        cancelled = sent(client, "signin/cancel").json()  # another tab's

    told = {"state": "signed-in", "message": f"{SIGNED_IN} {LEFT_BEHIND}"}
    assert failed.status_code == 400
    assert (polled, cancelled) == (told, told)
    assert (auth.logons, auth.revoked) == ([], [])


def test_what_an_old_sign_in_left_is_said_once(tmp_path: Path, store: MemoryStore) -> None:
    """A later sign-in doesn't repeat it: the steam-manager Steam lists by then is the new one."""
    earlier(store, MOBILE)
    auth = Auth(["approved"], account=STEAMID)
    said = []
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        for _ in range(2):
            sent(client, "signin/qr")
            said.append(sent(client, "signin/poll").json()["message"])

    assert said == [f"{SIGNED_IN} {LEFT_BEHIND}", SIGNED_IN]


def test_a_token_over_an_old_sign_in_says_what_is_left(tmp_path: Path, store: MemoryStore) -> None:
    """A pasted token replaces an earlier version's sign-in unsent, and the page says so, once."""
    earlier(store, MOBILE)
    token = fake_token(STEAMID, NOON + timedelta(hours=1))
    with serving(web_profile(tmp_path), tmp_path, store) as client:
        said = [sent(client, "signin/token", {"token": token}).json() for _ in range(2)]

    assert said == [{"message": f"{SIGNED_IN} {LEFT_BEHIND}"}, {"message": SIGNED_IN}]


def test_password_with_a_code(tmp_path: Path, store: MemoryStore) -> None:
    """A code Steam refuses can be typed again; the right one, then a poll, signs in."""
    old = earlier(store)
    auth = Auth(("approved",), account=STEAMID, confirmations=[Guard.DEVICE_CODE])
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        begun = sent(client, "signin/password", {"account_name": " gaben ", "password": "pw"})
        revoked = list(auth.revoked)
        wrong = sent(client, "signin/code", {"code": "xxxxx"})
        right = sent(client, "signin/code", {"code": " bcdfg "})
        polled = sent(client, "signin/poll").json()

    assert begun.json() == {
        "state": "code",
        "label": CODE[Guard.DEVICE_CODE],
        "approval": None,
        "interval": 5,
    }
    assert revoked == [old.token]
    assert (wrong.status_code, wrong.json()) == (
        400,
        {"error": "Steam refused that code; try again."},
    )
    assert right.status_code == 204
    assert auth.codes == ["XXXXX", "BCDFG"]
    assert polled == {"state": "signed-in", "message": SIGNED_IN}
    assert recall(store, STEAMID) == auth.sign_in


def test_a_password_steam_approves_says_where(tmp_path: Path, store: MemoryStore) -> None:
    """Offered approvals alone, the page is told where to approve; offered nothing, to wait."""
    approve = Auth(account=STEAMID, confirmations=[Guard.EMAIL_CONFIRMATION])
    bare = Auth(account=STEAMID, confirmations=[Guard.NONE])
    body = {"account_name": "gaben", "password": "pw"}
    profile = web_profile(tmp_path)
    with serving(profile, tmp_path, store, FakeSteam(auth=approve)) as client:
        approving = sent(client, "signin/password", body).json()
    with serving(profile, tmp_path, store, FakeSteam(auth=bare)) as client:
        waiting = sent(client, "signin/password", body).json()

    assert approving == {
        "state": "approve",
        "approval": "Approve the sign-in by the link in the email Steam sent.",
        "interval": 5,
    }
    assert waiting == {"state": "waiting", "interval": 5}


def test_a_wrong_password_keeps_the_sign_in_it_had(tmp_path: Path, store: MemoryStore) -> None:
    """Steam refusing the password leaves the profile's sign-in as it was."""
    old = earlier(store)
    auth = Auth(account=STEAMID)
    auth.begin_eresult = 5
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        answer = sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})

    assert answer.status_code == 400
    assert not auth.revoked
    assert recall(store, STEAMID) == old


def test_another_accounts_name_keeps_nothing(tmp_path: Path, store: MemoryStore) -> None:
    """An account name that is another account's is refused, and no sign-in waits."""
    old = earlier(store)
    auth = Auth(account=STEAMID + 1)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        answer = sent(client, "signin/password", {"account_name": "other", "password": "pw"})
        polled = sent(client, "signin/poll")

    assert answer.json() == {
        "error": f"the account name is account {STEAMID + 1}'s, not this profile's {STEAMID}: "
        "nothing was kept"
    }
    assert (polled.status_code, polled.json()) == (409, NOTHING)
    assert recall(store, STEAMID) == old


def test_pasted_token(tmp_path: Path, store: MemoryStore) -> None:
    """A cookie pasted from the browser is kept, not renewable, in place of the old sign-in."""
    old = earlier(store)
    auth = Auth(account=STEAMID)
    token = fake_token(STEAMID, NOON + timedelta(hours=1))
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        answer = sent(client, "signin/token", {"token": f"{STEAMID}%7C%7C{token}"})

    assert answer.json() == {"message": SIGNED_IN}
    assert auth.revoked == [old.token]
    assert recall(store, STEAMID) == SignIn(token, renewable=False)


def test_an_expired_token_is_refused(tmp_path: Path, store: MemoryStore) -> None:
    """An expired token says when it expired, and the old sign-in stays."""
    old = earlier(store)
    token = fake_token(STEAMID, NOON - timedelta(hours=1))
    with serving(web_profile(tmp_path), tmp_path, store) as client:
        answer = sent(client, "signin/token", {"token": token})

    assert answer.status_code == 400
    assert answer.json()["error"].startswith("the token expired at ")
    assert recall(store, STEAMID) == old


def test_sign_out(tmp_path: Path, store: MemoryStore) -> None:
    """Signing out ends the sign-in at Steam; a second time there is none."""
    old = earlier(store)
    auth = Auth(account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        answers = [sent(client, "signout").json() for _ in range(2)]

    assert answers == [{"message": "Signed out."}, {"message": "Not signed in."}]
    assert auth.revoked == [old.token]
    assert recall(store, STEAMID) is None


def test_sign_in_while_its_sync_runs_answers_409(tmp_path: Path) -> None:
    """While the profile's sync runs, nothing signs it in or out, and the run goes on."""
    with syncing(web_profile(tmp_path), tmp_path) as client:
        answers = [
            sent(client, path, body)
            for path, body in [
                ("signin/qr", None),
                ("signin/password", {"account_name": "gaben", "password": "pw"}),
                ("signin/token", {"token": "secret-token"}),
                ("signin/code", {"code": "BCDFG"}),
                ("signin/poll", None),
                ("signout", None),
            ]
        ]

    assert [(answer.status_code, answer.json()) for answer in answers] == [
        (409, {"error": RUNNING})
    ] * 6


def test_poll_with_nothing_pending_answers_409(client: TestClient) -> None:
    """A code or a poll with no sign-in going on is refused, saying so."""
    for path, body in [("signin/poll", None), ("signin/code", {"code": "BCDFG"})]:
        answer = sent(client, path, body)
        assert (answer.status_code, answer.json()) == (409, NOTHING)
    assert client.get(f"/p/{STEAMID}/signin/qr.svg").status_code == 404


def test_no_password_code_or_token_in_any_answer(tmp_path: Path, store: MemoryStore) -> None:
    """No answer or page repeats a password, a code or a token sent, nor a body it can't read."""
    auth = Auth(account=STEAMID, confirmations=[Guard.EMAIL_CODE])
    auth.code = "secret-right"
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        answers = [
            sent(client, "signin/password", {"account_name": "gaben", "password": "secret-pw"}),
            sent(client, "signin/code", {"code": "secret-code"}),
            sent(client, "signin/token", {"token": "secret-token"}),
            sent(client, "signin/password", {"account_name": "gaben", "password": 31415926}),
            sent(client, "signin/code", {"code": 27182818}),
            client.get(f"/p/{STEAMID}/profile"),
        ]

    assert [answer.status_code for answer in answers[1:5]] == [400] * 4
    for answer in answers:
        for secret in (
            "secret-pw",
            "SECRET-CODE",
            "secret-code",
            "secret-token",
            "31415926",
            "27182818",
        ):
            assert secret not in answer.text


def test_what_a_sign_in_cant_use_is_refused_before_steam(
    tmp_path: Path, store: MemoryStore
) -> None:
    """An empty name or code asks Steam nothing; a code for a QR sign-in has nowhere to go."""
    auth = Auth(("approved",), account=STEAMID, confirmations=[Guard.EMAIL_CODE])
    steam = FakeSteam(auth=auth)
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        nameless = sent(client, "signin/password", {"account_name": " ", "password": "pw"})
        asked = steam.methods()
        sent(client, "signin/qr")
        qr_code = sent(client, "signin/code", {"code": "BCDFG"})
        sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})
        empty = sent(client, "signin/code", {"code": " "})
        right = sent(client, "signin/code", {"code": "BCDFG"})

    assert (nameless.status_code, nameless.json()) == (400, {"error": "no account name was given"})
    assert asked == []
    assert (qr_code.status_code, qr_code.json()) == (
        409,
        {"error": "this sign-in asks for no code"},
    )
    assert (empty.status_code, empty.json()) == (400, {"error": "no code was given"})
    assert right.status_code == 204
    assert auth.codes == ["BCDFG"]


def test_profile_page_offers_each_sign_in(client: TestClient) -> None:
    """The Sign-in section holds the sign-in line, a QR code, a password, a token and sign-out."""
    page = client.get(f"/p/{STEAMID}/profile").text
    section = page[page.index('<section id="signin"') : page.index('<section id="settings"')]

    assert "<p>Signed in: no</p>" in section
    assert '<button type="button" id="signin-qr">Sign in with a QR code</button>' in section
    assert f'<img id="signin-image" alt="{SCAN}">' in section
    assert '<input name="account_name" autocomplete="username" required>' in section
    assert (
        '<input type="password" name="password" autocomplete="current-password" required>'
        in section
    )
    assert '<input name="code" autocomplete="one-time-code" required>' in section
    assert f'<form data-post="/p/{STEAMID}/signin/token">' in section
    assert '<input type="password" name="token" autocomplete="off" required>' in section
    assert (
        f'<form data-post="/p/{STEAMID}/signout" data-confirm="Sign out? Steam ends the sign-in;'
        ' syncs read public data only until you sign in again.">'
    ) in section
    assert '<script type="module" src="/static/signin.js"></script>' in page


def test_a_refused_token_leaves_a_waiting_sign_in(tmp_path: Path, store: MemoryStore) -> None:
    """A token that can't be kept changes nothing: a QR sign-in begun before still waits."""
    auth = Auth(account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        refused = sent(client, "signin/token", {"token": "garbage"})
        polled = sent(client, "signin/poll").json()

    assert refused.json() == {"error": "that isn't a Steam sign-in token"}
    assert polled == {"state": "waiting", "qr": FIRST_QR}


def test_a_store_that_fails_refuses_a_sign_in_and_a_sign_out(tmp_path: Path) -> None:
    """A credential store that can't be read keeps a sign-in from beginning, and a sign-out."""
    store = LockedStore()
    steam = FakeSteam(auth=Auth(account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        answers = [sent(client, path) for path in ("signin/qr", "signout")]

    assert [answer.status_code for answer in answers] == [400, 400]
    assert all("credential store failed" in answer.json()["error"] for answer in answers)
    assert steam.methods() == []


def test_a_code_steam_refuses_otherwise_ends_the_sign_in(
    tmp_path: Path, store: MemoryStore
) -> None:
    """A code Steam refuses for another reason than being wrong ends the sign-in, saying why."""
    auth = Auth(account=STEAMID, confirmations=[Guard.EMAIL_CODE])

    def ended(received: Received) -> list[bytes]:
        if "UpdateAuthSessionWithSteamGuard" in received.header.target_job_name:
            return [reply(received, b"", 9)]
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=ended)) as client:
        sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})
        code = sent(client, "signin/code", {"code": "BCDFG"})
        polled = sent(client, "signin/poll")

    assert (code.status_code, code.json()) == (
        400,
        {"error": "Steam refused the code (EResult 9)"},
    )
    assert (polled.status_code, polled.json()) == (409, NOTHING)


def test_a_code_steam_doesnt_answer_can_be_sent_again(tmp_path: Path, store: MemoryStore) -> None:
    """A code Steam never took leaves the sign-in waiting for it."""
    auth = Auth(account=STEAMID, confirmations=[Guard.EMAIL_CODE])
    down: list[str] = []

    def outage(received: Received) -> Iterable[bytes | None]:
        method = received.header.target_job_name
        if "UpdateAuthSessionWithSteamGuard" in method and len(down) < 2:
            down.append(method)
            return [None]
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=outage)) as client:
        sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})
        codes = [sent(client, "signin/code", {"code": "BCDFG"}) for _ in range(2)]

    assert [code.status_code for code in codes] == [400, 204]
    assert "failed: ConnectionClosedError after 2 attempts" in codes[0].json()["error"]


def test_a_beginning_during_a_poll_is_refused(tmp_path: Path, store: MemoryStore) -> None:
    """Another tab can't begin again while Steam answers a poll, whose sign-in goes on."""
    auth = Auth(("renewed", "pending"), account=STEAMID)
    clients: list[TestClient] = []
    begun_again: list[Response] = []

    def racing(received: Received) -> list[bytes]:
        if "PollAuth" in received.header.target_job_name and not begun_again:
            begun_again.append(sent(clients[0], "signin/qr"))
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signin/qr")
        renewed = sent(client, "signin/poll").json()
        sent(client, "signin/poll")

    assert [(answer.status_code, answer.json()) for answer in begun_again] == [(409, BUSY)]
    assert renewed == {"state": "waiting", "qr": FIRST_QR + 1}
    assert auth.polled == [FIRST_CLIENT, FIRST_CLIENT + 1]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("signin/qr", {}),
        ("signin/password", {"account_name": "gaben", "password": "pw"}),
        ("signin/code", {"code": "BCDFG"}),
        ("signin/token", {"token": "garbage"}),
        ("signout", {}),
        ("remove", {}),
    ],
)
def test_every_route_that_changes_a_sign_in_refuses_while_another_holds_it(
    tmp_path: Path, store: MemoryStore, path: str, body: dict[str, str]
) -> None:
    """While a sign-out ends the sign-in at Steam, any other change of it is refused, undone."""
    old = earlier(store)
    auth = Auth(account=STEAMID)
    clients: list[TestClient] = []
    answers: list[tuple[int, object]] = []
    kept: list[SignIn | None] = []

    def racing(received: Received) -> list[bytes]:
        if "RevokeToken" in received.header.target_job_name and not answers:
            answers.append((0, None))  # marked first: a change let through comes here too
            answer = sent(clients[0], path, body)
            answers[0] = (answer.status_code, answer.json())
            kept.append(recall(store, STEAMID))
        return auth(received)

    steam = FakeSteam(auth=racing)
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        clients.append(client)
        signed_out = sent(client, "signout")

    assert answers == [(409, BUSY)]
    assert kept == [old]
    assert signed_out.json() == {"message": "Signed out."}
    assert auth.revoked == [old.token]


def test_an_approval_after_cancel_is_ended_at_steam(tmp_path: Path, store: MemoryStore) -> None:
    """Cancelled while Steam answers a poll with the approval, the sign-in is ended, not kept."""
    auth = Auth(("approved",), account=STEAMID)
    clients: list[TestClient] = []
    cancelled: list[int] = []

    def racing(received: Received) -> list[bytes]:
        if "PollAuth" in received.header.target_job_name:
            cancelled.append(sent(clients[0], "signin/cancel").status_code)
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signin/qr")
        polled = sent(client, "signin/poll")

    assert cancelled == [204]
    assert auth.revoked == [auth.refresh]
    assert recall(store, STEAMID) is None
    assert (polled.status_code, polled.json()) == (200, {"state": "cancelled"})


@pytest.mark.parametrize("answered", [True, False])
def test_an_approval_after_cancel_that_cant_be_ended_says_how(
    tmp_path: Path, store: MemoryStore, *, answered: bool
) -> None:
    """A cancelled sign-in Steam approved but wouldn't end is named, with how to end it."""
    auth = Auth(("approved",), account=STEAMID)
    auth.revocation = 2
    clients: list[TestClient] = []

    def racing(received: Received) -> Iterable[bytes | None]:
        if "PollAuth" in received.header.target_job_name:
            sent(clients[0], "signin/cancel")
        if "RevokeToken" in received.header.target_job_name and not answered:
            return [None]
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signin/qr")
        polled = sent(client, "signin/poll")

    assert polled.status_code == 400
    assert polled.json()["error"].startswith(
        f"the sign-in of {STEAMID} was cancelled once approved, and ending its sign-in failed ("
    )
    assert polled.json()["error"].endswith(
        "): remove steam-manager from that account's authorized devices on Steam"
    )
    assert auth.refresh not in polled.text
    assert recall(store, STEAMID) is None


@pytest.mark.usefixtures("brief")
def test_a_poll_steam_refuses_ends_the_sign_in(tmp_path: Path, store: MemoryStore) -> None:
    """Asked again for its servers, Steam would refuse a 403 the same way: the sign-in is over."""
    steam = FakeSteam(auth=Auth(account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        sent(client, "signin/qr")
        hung_up(steam)
        steam.fail = lambda _request: 403
        refused = sent(client, "signin/poll")
        again = sent(client, "signin/poll")

    assert refused.status_code == 400
    assert "failed: HTTP 403 after 1 attempt" in refused.json()["error"]
    assert (again.status_code, again.json()) == (409, NOTHING)


def test_a_poll_steam_doesnt_answer_goes_on_waiting(tmp_path: Path, store: MemoryStore) -> None:
    """A poll gives up after one retry, not minutes of them, and the sign-in still waits."""
    auth = Auth(("approved",), account=STEAMID)
    down: list[str] = []

    def outage(received: Received) -> Iterable[bytes | None]:
        method = received.header.target_job_name
        if "PollAuth" in method and len(down) < 2:
            down.append(method)
            return [None]
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=outage)) as client:
        sent(client, "signin/qr")
        polls = [sent(client, "signin/poll").json() for _ in range(2)]

    assert polls == [
        {"state": "waiting", "qr": FIRST_QR},
        {"state": "signed-in", "message": SIGNED_IN},
    ]
    assert len(down) == 2


@pytest.mark.parametrize(
    ("answered", "status"), [("expired", 400), ("renewed", 200), ("pending", 200)]
)
def test_a_poll_answered_after_cancel_brings_nothing_back(
    tmp_path: Path, store: MemoryStore, answered: str, status: int
) -> None:
    """Cancelled while Steam answers a poll, a sign-in stays gone, whatever Steam answers."""
    auth = Auth((answered, "pending"), account=STEAMID)
    clients: list[TestClient] = []

    def racing(received: Received) -> list[bytes]:
        if "PollAuth" in received.header.target_job_name:
            sent(clients[0], "signin/cancel")
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signin/qr")
        polled = sent(client, "signin/poll")
        later = sent(client, "signin/poll")

    assert polled.status_code == status
    assert (later.status_code, later.json()) == (409, NOTHING)
    assert len(auth.polled) == 1


def test_two_tabs_polls_leave_each_other_waiting(tmp_path: Path, store: MemoryStore) -> None:
    """A poll sent while another tab's goes on answers that the sign-in waits, as it does."""
    auth = Auth(("approved",), account=STEAMID)
    clients: list[TestClient] = []
    other: list[Response] = []

    def racing(received: Received) -> list[bytes]:
        if "PollAuth" in received.header.target_job_name:
            other.append(sent(clients[0], "signin/poll"))
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signin/qr")
        polled = sent(client, "signin/poll").json()

    assert [(answer.status_code, answer.json()) for answer in other] == [
        (200, {"state": "waiting", "qr": FIRST_QR})
    ]
    assert polled == {"state": "signed-in", "message": SIGNED_IN}


@pytest.mark.parametrize(
    ("path", "body"),
    [("signin/qr", {}), ("signin/password", {"account_name": "gaben", "password": "pw"})],
)
def test_a_sign_in_cancelled_while_it_begins_doesnt_wait(
    tmp_path: Path, store: MemoryStore, path: str, body: dict[str, str]
) -> None:
    """Cancelled before Steam answered its beginning, a sign-in is gone: no poll finds it."""
    auth = Auth(account=STEAMID)
    clients: list[TestClient] = []
    cancelled: list[int] = []

    def racing(received: Received) -> list[bytes]:
        if "BeginAuth" in received.header.target_job_name:
            cancelled.append(sent(clients[0], "signin/cancel").status_code)
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        begun = sent(client, path, body)
        code = client.get(f"/p/{STEAMID}/signin/qr.svg")
        polled = sent(client, "signin/poll")

    assert cancelled == [204]
    assert (begun.status_code, begun.json()) == (200, {"state": "cancelled"})
    assert code.status_code == 404
    assert (polled.status_code, polled.json()) == (409, NOTHING)


def test_a_password_sign_in_cancelled_while_it_begins_keeps_the_one_before(
    tmp_path: Path, store: MemoryStore
) -> None:
    """Backing out before Steam answered leaves the profile signed in as it was."""
    auth = Auth(account=STEAMID)
    kept = auth.sign_in
    remember(store, STEAMID, kept)
    clients: list[TestClient] = []

    def racing(received: Received) -> list[bytes]:
        if "BeginAuth" in received.header.target_job_name:
            sent(clients[0], "signin/cancel")
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        begun = sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})

    assert begun.json() == {"state": "cancelled"}
    assert not auth.revoked
    assert recall(store, STEAMID) == kept


def test_a_profile_removed_before_its_sign_in_changes_keeps_no_token(
    tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removed whole between a request's arrival and its hold, a profile gets no sign-in back."""
    clients: list[TestClient] = []
    removed: list[int] = []

    def paused(runs: Runs, steamid: int) -> AbstractContextManager[JSONResponse | None]:
        removed.append(sent(clients[0], "remove").status_code)
        return changing_profile(runs, steamid)

    monkeypatch.setattr("steam_manager.web.signin.changing_profile", paused)
    token = fake_token(STEAMID, NOON + timedelta(hours=1))
    steam = FakeSteam(auth=Auth(account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        clients.append(client)
        answer = sent(client, "signin/token", {"token": token})

    assert len(removed) == 1
    assert answer.status_code == 404
    assert recall(store, STEAMID) is None


class _CheckedWrites(dict[int, object]):
    """The sign-ins that wait, noting each write made while their lock is free."""

    def __init__(self, lock: threading.Lock) -> None:
        """
        Start empty.

        :param lock: The lock every write must hold.
        """
        super().__init__()
        self.lock = lock
        """The lock every write must hold."""
        self.unlocked: list[str] = []
        """The writes made without it."""

    @override
    def __setitem__(self, key: int, value: object) -> None:
        """
        Note a write without the lock, then make it.

        :param key: The profile.
        :param value: The sign-in that waits.
        """
        if not self.lock.locked():
            self.unlocked.append("set")
        super().__setitem__(key, value)

    @override
    def __delitem__(self, key: int) -> None:
        """
        Note a removal without the lock, then make it.

        :param key: The profile.
        """
        if not self.lock.locked():
            self.unlocked.append("delete")
        super().__delitem__(key)

    @override
    def pop(self, *args: Any) -> Any:
        """
        Note a removal without the lock, then make it.

        :param args: The profile, and what a missing one gives.
        :return: The sign-in that waited, or what a missing one gives.
        """
        if not self.lock.locked():
            self.unlocked.append("pop")
        return super().pop(*args)


def test_every_write_of_a_waiting_sign_in_holds_the_lock(
    tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every route changes the sign-ins that wait only while it holds their lock."""
    checked: list[_CheckedWrites] = []
    real = signin_routes.__globals__["_SignIns"].__init__  # a private class, by its module

    def init(self: object, *args: object) -> None:
        real(self, *args)
        fields = vars(self)
        checked.append(_CheckedWrites(fields["_lock"]))
        fields["_pending"] = checked[-1]

    monkeypatch.setattr("steam_manager.web.signin._SignIns.__init__", init)
    polls = ("renewed", "approved")
    auth = Auth(polls, account=STEAMID, confirmations=[Guard.DEVICE_CODE])
    token = fake_token(STEAMID, NOON + timedelta(hours=1))
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        statuses = [
            sent(client, path, body).status_code
            for path, body in (
                ("signin/qr", {}),
                ("signin/poll", {}),  # renews its code
                ("signin/cancel", {}),
                ("signin/password", {"account_name": "gaben", "password": "pw"}),
                ("signin/code", {"code": auth.code}),
                ("signin/poll", {}),  # approved
                ("signin/token", {"token": f"{STEAMID}%7C%7C{token}"}),
                ("signin/qr", {}),
                ("signout", {}),
            )
        ]

    assert statuses == [200, 200, 204, 200, 204, 200, 200, 200, 200]
    assert checked[0].unlocked == []


def test_cancel_drops_the_waiting_sign_in(tmp_path: Path, store: MemoryStore) -> None:
    """A cancelled sign-in no longer waits: a poll after it says none goes on."""
    with serving(
        web_profile(tmp_path), tmp_path, store, FakeSteam(auth=Auth(account=STEAMID))
    ) as client:
        sent(client, "signin/qr")
        cancelled = sent(client, "signin/cancel")
        polled = sent(client, "signin/poll")

    assert cancelled.status_code == 204
    assert (polled.status_code, polled.json()) == (409, NOTHING)


def test_every_tab_learns_of_an_approval(tmp_path: Path, store: MemoryStore) -> None:
    """A tab that cancels or polls shows the profile signed in, as it is; signed out, none does."""
    auth = Auth(("approved",), account=STEAMID)
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        sent(client, "signin/qr")
        sent(client, "signin/poll")  # another tab's, which keeps the approval
        cancels = [sent(client, "signin/cancel") for _ in range(2)]  # two more tabs'
        kept = recall(store, STEAMID)
        polled = sent(client, "signin/poll")
        sent(client, "signout")
        later = sent(client, "signin/cancel"), sent(client, "signin/poll")

    told = (200, {"state": "signed-in", "message": SIGNED_IN})
    answers = [(answer.status_code, answer.json()) for answer in (*cancels, polled)]
    assert answers == [told, told, told]
    assert kept == auth.sign_in
    assert [answer.status_code for answer in later] == [204, 409]


def test_a_sync_waits_for_a_sign_out(tmp_path: Path, store: MemoryStore) -> None:
    """A sync started while a sign-out ends the sign-in at Steam is refused, saying why."""
    earlier(store)
    auth = Auth(account=STEAMID)
    clients: list[TestClient] = []
    starts: list[Response] = []

    def racing(received: Received) -> list[bytes]:
        if "RevokeToken" in received.header.target_job_name and not starts:
            starts.append(sent(clients[0], "sync/run", {"steps": ["lookups"]}))
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        signed_out = sent(client, "signout")

    assert signed_out.json() == {"message": "Signed out."}
    assert (starts[0].status_code, starts[0].json()) == (409, {"error": CHANGING})


def test_password_with_a_code_or_an_approval(tmp_path: Path, store: MemoryStore) -> None:
    """Offered a code and an approval, the page asks for the code and says where to approve."""
    auth = Auth(account=STEAMID, confirmations=[Guard.DEVICE_CODE, Guard.DEVICE_CONFIRMATION])
    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=auth)) as client:
        begun = sent(client, "signin/password", {"account_name": "gaben", "password": "pw"})

    assert begun.json() == {
        "state": "code",
        "label": CODE[Guard.DEVICE_CODE],
        "approval": APPROVE[Guard.DEVICE_CONFIRMATION],
        "interval": 5,
    }


def test_an_empty_password_is_refused(tmp_path: Path, store: MemoryStore) -> None:
    """A password sign-in with no password is refused before Steam is asked."""
    steam = FakeSteam(auth=Auth(account=STEAMID))
    with serving(web_profile(tmp_path), tmp_path, store, steam) as client:
        answer = sent(client, "signin/password", {"account_name": "gaben", "password": ""})

    assert (answer.status_code, answer.json()) == (400, {"error": "no password was given"})
    assert steam.methods() == []
