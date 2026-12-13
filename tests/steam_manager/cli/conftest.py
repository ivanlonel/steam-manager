"""Fixtures for the command line: a data folder of its own, and a fake Steam to talk to."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import TYPE_CHECKING, Final, Protocol, override
from urllib.parse import parse_qsl

import httpx2
import pytest
from keyring.backends.fail import Keyring as NoStore

from steam_manager.cli import ask_secret, make_app
from steam_manager.cli.common import Context
from steam_manager.profiles import SETTINGS_FILE, Settings, create_profile, read_settings
from tests._fakes import MemoryStore
from tests.steam_manager._steam import FakeSteam, fake_transport, recorded
from tests.steam_manager._tokens import MODULUS, fake_token

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping, Sequence
    from pathlib import Path

    from cyclopts import App

    from steam_manager.credentials import Credentials
    from steam_manager.transport import Transport

NOW: Final = datetime(2026, 11, 28, 12, tzinfo=UTC)
"""The time the commands run at."""
GABEN: Final = 76561197960287930
"""A public profile's SteamID64."""
OTHER: Final = 76561197960287931
"""Another account's SteamID64."""
NO_STORE: Final = NoStore()  # type: ignore[no-untyped-call]  # keyring leaves __init__ bare
"""What ``keyring.get_keyring()`` gives on a system without a credential store."""
ACCESS: Final = fake_token(GABEN, NOW + timedelta(days=1), audience=("web", "mobile"))
"""The access token every renewal gives."""
REPLACEMENT: Final = fake_token(
    GABEN, NOW + timedelta(days=400), audience=("web", "renew", "derive", "mobile")
)
"""A refresh token to put in an :class:`Auth`'s :attr:`~Auth.replacement`."""
KEY: Final = f"{MODULUS:x}"
"""The modulus of the RSA key a password sign-in is given, in hexadecimal."""


class Auth:  # pylint: disable=too-many-instance-attributes  # each scripts one answer
    """Answers Steam's sign-in methods as the spike recorded them, as FakeSteam's ``fail``."""

    def __init__(
        self,
        polls: Sequence[str] = ("poll_pending", "poll_approved"),
        *,
        account: int = GABEN,
        confirmations: Sequence[int] | None = None,
    ) -> None:
        """
        Script the sign-in.

        :param polls: The recorded answer to each poll, under ``signin/``, the last repeated;
            ``expired`` for a sign-in Steam ended, ``interrupt`` for a Ctrl-C.
        :param account: The account that approves, or whose account name is typed.
        :param confirmations: The Steam Guard confirmations a password sign-in is offered; the
            recorded ones when ``None``.
        """
        self.polls = list(polls)
        """The answers to the polls still to come."""
        self.account = account
        """The account that approves, or whose account name is typed."""
        self.confirmations = confirmations
        """The Steam Guard confirmations a password sign-in is offered, or the recorded ones."""
        self.begin_eresult = "1"
        """The ``x-eresult`` a password sign-in's beginning gets: 5 for a wrong password."""
        self.code = "BCDFG"
        """The right Steam Guard code; any other gets 88."""
        self.codes: list[str] = []
        """Each Steam Guard code sent, in order."""
        self.refresh = fake_token(
            account,
            NOW + timedelta(days=200),
            audience=("web", "renew", "derive", "mobile"),
        )
        """The refresh token an approval gives."""
        self.replacement: str | None = None
        """The refresh token a renewal that lets Steam replace it gives; no recording has one."""
        self.polled: list[str] = []
        """The client id of each poll, in order."""
        self.revoked: list[str] = []
        """Each token revoked, in order."""
        self.revocation = "1"
        """The ``x-eresult`` a revocation gets."""

    def __call__(self, request: httpx2.Request) -> httpx2.Response | None:
        """
        Answer a sign-in request, and leave any other to FakeSteam.

        :param request: The request.
        :return: The answer, or ``None`` for a request that isn't a sign-in's.
        :raise KeyboardInterrupt: When the poll answering is ``interrupt``.
        """
        interface, method = request.url.path.split("/")[1:3]
        if interface != "IAuthenticationService":
            return None
        sent = dict(request.url.params) | dict(parse_qsl(request.content.decode()))
        posted = json.loads(sent["input_json"]) if "input_json" in sent else sent
        eresult, name = (
            "1",
            {
                "BeginAuthSessionViaQR": "begin_qr",
                "GenerateAccessTokenForApp": "renewal",
                "RevokeToken": "refused",
                "GetPasswordRSAPublicKey": "rsa_key",
            }.get(method, ""),
        )
        if method == "BeginAuthSessionViaCredentials":
            return self._begun()
        if method == "UpdateAuthSessionWithSteamGuardCode":
            self.codes.append(posted["code"])
            eresult, name = (
                ("1", "code_accepted") if posted["code"] == self.code else ("88", "code_refused")
            )
        if method == "PollAuthSessionStatus":
            self.polled.append(posted["client_id"])
            name = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
            if name == "interrupt":
                raise KeyboardInterrupt
            if name == "expired":
                eresult, name = "9", "refused"
        if method == "RevokeToken":
            self.revoked.append(posted["token"])
            eresult = self.revocation
        text = json.dumps(recorded(f"signin/{name}.json"))
        text = text.replace("REFRESH_TOKEN", self.refresh).replace("ACCESS_TOKEN", ACCESS)
        text = text.replace("MODULUS", KEY)
        if self.replacement is not None and posted.get("renewal_type") == 1:
            answer = {"access_token": ACCESS, "refresh_token": self.replacement}
            text = json.dumps({"response": answer})
        return httpx2.Response(200, text=text, headers={"x-eresult": eresult})

    def _begun(self) -> httpx2.Response:
        """
        Answer the beginning of a password sign-in.

        :return: The recorded answer, naming :attr:`account` and offering
            :attr:`confirmations`, or a refusal with :attr:`begin_eresult`.
        """
        headers = {"x-eresult": self.begin_eresult}
        if self.begin_eresult != "1":
            return httpx2.Response(
                200, json=recorded("signin/begin_refused.json"), headers=headers
            )
        answer = recorded("signin/begin_password.json")
        assert answer is not None
        answer["response"]["steamid"] = str(self.account)
        if self.confirmations is not None:
            answer["response"]["allowed_confirmations"] = [
                {"confirmation_type": confirmation} for confirmation in self.confirmations
            ]
        return httpx2.Response(200, json=answer, headers=headers)


class Run(Protocol):
    """Run the command line in the test's data folder."""

    def __call__(
        self,
        *tokens: str,
        steam: FakeSteam | None = None,
        environ: Mapping[str, str] | None = None,
        credentials: Credentials | None = None,
        typed: str = "",
    ) -> int:
        r"""
        Run one command.

        :param \*tokens: The command line, without the program's name.
        :param steam: What Steam answers; its defaults when ``None``.
        :param environ: Variables to add to the environment.
        :param credentials: The credential store; the test's own when ``None``.
        :param typed: What the user types when asked for a secret.
        :return: The command's exit code.
        """
        ...


class Terminal(StringIO):
    """Standard input typed at a terminal: the text a person answers with."""

    @override
    def isatty(self) -> bool:
        """
        Say it is a terminal.

        :return: ``True``.
        """
        return True


# Fixtures are named apart from their functions, so tests can take them as arguments without
# shadowing a module-level name (pylint's redefined-outer-name).
@pytest.fixture(name="home")
def home_fixture(tmp_path: Path) -> Path:
    """
    Name the data folder, not yet created, as on a first run.

    :param tmp_path: pytest's temporary folder for the test.
    :return: The data folder.
    """
    return tmp_path / "home"


@pytest.fixture(name="store")
def store_fixture() -> MemoryStore:
    """
    Make the credential store the commands use, empty.

    :return: The store.
    """
    return MemoryStore()


@pytest.fixture(name="run")
def run_fixture(home: Path, store: MemoryStore) -> Run:
    """
    Build a runner of the command line in *home*.

    :param home: The data folder.
    :param store: The credential store the commands use.
    :return: The runner.
    """

    def run(
        *tokens: str,
        steam: FakeSteam | None = None,
        environ: Mapping[str, str] | None = None,
        credentials: Credentials | None = None,
        typed: str = "",
    ) -> int:
        @asynccontextmanager
        async def connect() -> AsyncGenerator[Transport]:
            yield fake_transport(steam or FakeSteam())

        app = make_app(
            environ={"STEAM_MANAGER_HOME": str(home), **(environ or {})},
            connect=connect,
            now=lambda: NOW,
            credentials=lambda: credentials or store,
            read_secret=lambda _prompt: typed,
        )
        code = app(tokens, result_action="return_value")
        assert isinstance(code, int)
        return code

    return run


def fake_context(home: Path, steam: FakeSteam, store: Credentials) -> Context:
    """
    Build what the commands run with, as ``make_app`` does, against a fake Steam.

    :param home: The data folder.
    :param steam: What Steam answers.
    :param store: The credential store.
    :return: The context, at :data:`NOW`.
    """

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        yield fake_transport(steam)

    return Context(
        home=home,
        environ={"STEAM_MANAGER_HOME": str(home)},
        connect=connect,
        now=lambda: NOW,
        credentials=lambda: store,
        read_secret=lambda _prompt: "",
    )


def add_profile(home: Path, steamid: int = GABEN) -> Path:
    """
    Create a profile in Brazil, as ``profile add`` does.

    :param home: The data folder.
    :param steamid: The account.
    :return: The profile's folder.
    """
    return create_profile(home, Settings(steamid=steamid, home_country="BR"))


def itad_on(folder: Path) -> None:
    """
    Turn IsThereAnyDeal on in a profile's settings, as an edit of the file does.

    :param folder: The profile's folder.
    """
    settings = read_settings(folder).model_copy(update={"itad": True})
    (folder / SETTINGS_FILE).write_bytes(settings.model_dump_json().encode())


def piped_app(home: Path, store: Credentials) -> App:
    """
    Build the command line as ``main`` does, reading secrets as piped in, against a fake Steam.

    :param home: The data folder.
    :param store: The credential store.
    :return: The command line.
    """

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        yield fake_transport(FakeSteam())

    return make_app(
        environ={"STEAM_MANAGER_HOME": str(home)},
        connect=connect,
        now=lambda: NOW,
        credentials=lambda: store,
        read_secret=ask_secret,
    )
