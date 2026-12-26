"""The accounts, sign-ins and contexts the tests share, the command line's and the server's."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import TYPE_CHECKING, Final

from keyring.backends.fail import Keyring as NoStore

from steam_manager.actions.context import Context
from steam_manager.credentials import SignIn
from steam_manager.profiles import Settings, create_profile
from steam_manager.steam import _client_pb2 as pb
from steam_manager.steam.client import Anonymous
from steam_manager.steam.signin import token_claims
from tests.steam_manager._cm import (
    CALLS,
    LICENSES,
    LOGON,
    PRODUCT_INFO,
    packed,
    reply,
    welcomed,
)
from tests.steam_manager._packages import contents, told
from tests.steam_manager._steam import fake_transport
from tests.steam_manager._tokens import CLIENT, MODULUS, fake_token

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Sequence
    from pathlib import Path

    import httpx2
    from google.protobuf.message import Message

    from steam_manager.credentials import Credentials
    from steam_manager.transport import Transport
    from tests.steam_manager._cm import Received

NOW: Final = datetime(2026, 11, 28, 12, tzinfo=UTC)
"""The time the commands run at."""
GABEN: Final = 76561197960287930
"""A public profile's SteamID64."""
OTHER: Final = 76561197960287931
"""Another account's SteamID64."""
NO_STORE: Final = NoStore()  # type: ignore[no-untyped-call]  # keyring leaves __init__ bare
"""What ``keyring.get_keyring()`` gives on a system without a credential store."""
ACCESS: Final = fake_token(GABEN, NOW + timedelta(days=1), audience=("client", "web"))
"""The access token every renewal gives."""
REPLACEMENT: Final = fake_token(GABEN, NOW + timedelta(days=400), audience=CLIENT)
"""A refresh token to put in an :class:`Auth`'s :attr:`~Auth.replacement`."""
FIRST_CLIENT: Final = 1000000000000000001
"""The client id of the first QR code an :class:`Auth` gives; the others count up from there."""
CODE_URL: Final = "https://s.team/q/1/{}"
"""What a QR code holds, given its client id."""


class Auth:  # pylint: disable=too-many-instance-attributes  # each scripts one answer
    """Answers logons and sign-ins as Steam's client servers do, as FakeSteam's ``auth``."""

    def __init__(
        self,
        polls: Sequence[str] = ("pending", "approved"),
        *,
        account: int = GABEN,
        confirmations: Sequence[int] = (3, 4),
    ) -> None:
        """
        Script the sign-in.

        :param polls: The answer to each poll, the last repeated: ``pending``, ``approved``,
            ``renewed`` for a new QR code, ``expired`` for a sign-in Steam ended, or
            ``interrupt`` for a Ctrl-C.
        :param account: The account that approves, or whose account name is typed.
        :param confirmations: The Steam Guard confirmations a password sign-in is offered.
        """
        self.polls = list(polls)
        """The answers to the polls still to come."""
        self.account = account
        """The account that approves, or whose account name is typed."""
        self.confirmations = confirmations
        """The Steam Guard confirmations a password sign-in is offered."""
        self.begin_eresult = 1
        """The result a sign-in's beginning gets: 5 for a wrong password."""
        self.code = "BCDFG"
        """The right Steam Guard code; any other gets 88."""
        self.codes: list[str] = []
        """Each Steam Guard code sent, in order."""
        self.refresh = fake_token(account, NOW + timedelta(days=200), audience=CLIENT)
        """The refresh token an approval gives."""
        self.account_name = "secret-name"
        """The name the account signs in with, which an approval gives too."""
        self.replacement: str | None = None
        """The refresh token a renewal that lets Steam replace it gives."""
        self.polled: list[int] = []
        """The client id of each poll, in order."""
        self._clients = count(FIRST_CLIENT)
        self.logon_eresult = 1
        """The result a logon gets."""
        self.locked = False
        """Whether Steam has locked the account, as the state it sends after a logon says."""
        self.logons: list[tuple[int, str]] = []
        """Each logon's account and refresh token, in order."""
        self.cell_id = 0
        """The cell ID a logon is answered with; 0 for none."""
        self.named: list[tuple[str, int]] = []
        """The account name and the cell ID each logon names, in order."""
        self.revoked: list[str] = []
        """Each token revoked, in order."""
        self.revocation = 1
        """The result a revocation gets."""
        self.licenses: pb.CMsgClientLicenseList | None = LICENSES
        """The licenses each logon of the account brings; ``None`` when Steam sends none."""
        self.packages = {17906: contents(17906, 90, 205)}
        """What each package Steam knows holds, by its number."""
        self.packages_asked: list[dict[int, int]] = []
        """The packages each request asks about, with their access tokens, in order."""
        self.anonymous_eresult = 1
        """The result the anonymous user's logon gets."""

    @property
    def sign_in(self) -> SignIn:
        """What a profile keeps of the sign-in an approval gives."""
        return SignIn(self.refresh, renewable=True, account_name=self.account_name)

    def __call__(self, received: Received) -> list[bytes]:
        """
        Answer a logon, a sign-in's call or a question about packages; nothing else.

        :param received: What a client sent.
        :return: The answer.
        :raise KeyboardInterrupt: When the poll answering is ``interrupt``.
        """
        if received.number == PRODUCT_INFO:
            return self._tell(received)
        if received.number == LOGON and received.header.steamid == Anonymous.steamid:
            answer = welcomed(
                account=Anonymous.steamid,
                eresult=self.anonymous_eresult,
                locked=None,
                licenses=None,
            )
            return [answer]
        if received.number == LOGON:
            logon = pb.CMsgClientLogon.FromString(received.body)
            self.logons.append((token_claims(logon.access_token).steamid, logon.access_token))
            self.named.append((logon.account_name, logon.cell_id))
            # It names no account, as Steam's at times: the calls then show whose we take it for.
            return [
                welcomed(
                    account=None,
                    eresult=self.logon_eresult,
                    cell_id=self.cell_id,
                    locked=self.locked,
                    licenses=self.licenses,
                )
            ]
        if received.number not in CALLS:
            return []
        answers: dict[str, Callable[[bytes], tuple[Message, int]]] = {
            "BeginAuthSessionViaQR": self._begin_qr,
            "GetPasswordRSAPublicKey": self._key,
            "BeginAuthSessionViaCredentials": self._begin_password,
            "UpdateAuthSessionWithSteamGuardCode": self._take_code,
            "PollAuthSessionStatus": self._poll,
        }
        if received.number == 151:  # a logged-on client's: Steam refuses these to any other
            assert received.header.steamid in {account for account, _ in self.logons}
            answers = {"GenerateAccessTokenForApp": self._renew, "RevokeToken": self._revoke}
        method = received.header.target_job_name.removeprefix("Authentication.").removesuffix("#1")
        return [reply(received, *answers[method](received.body))]

    def _tell(self, received: Received) -> list[bytes]:
        """
        Tell the anonymous user, and nobody else, what packages hold.

        :param received: The request.
        :return: The answer.
        """
        assert received.header.steamid == Anonymous.steamid
        request = pb.CMsgClientPICSProductInfoRequest.FromString(received.body)
        asked = {package.packageid: package.access_token for package in request.packages}
        self.packages_asked.append(asked)
        answer = pb.CMsgClientPICSProductInfoResponse(
            packages=[
                told(package, self.packages[package])
                for package in asked
                if package in self.packages
            ],
            unknown_packageids=[package for package in asked if package not in self.packages],
        )
        header = pb.CMsgProtoBufHeader(jobid_target=received.header.jobid_source)
        return [packed(8904, answer, header)]

    def _begin_qr(self, _sent: bytes) -> tuple[Message, int]:
        """
        Begin a QR sign-in.

        :param _sent: The request.
        :return: A new code, and :attr:`begin_eresult`.
        """
        client = next(self._clients)
        begun = pb.CAuthentication_BeginAuthSessionViaQR_Response(
            client_id=client,
            challenge_url=CODE_URL.format(client),
            request_id=b"sign-in-request",
            interval=5.0,
        )
        return begun, self.begin_eresult

    @staticmethod
    def _key(_sent: bytes) -> tuple[Message, int]:
        """
        Give the key a password goes encrypted by.

        :param _sent: The request.
        :return: The test key, and 1.
        """
        key = pb.CAuthentication_GetPasswordRSAPublicKey_Response(
            publickey_mod=f"{MODULUS:x}", publickey_exp="010001", timestamp=438355200000
        )
        return key, 1

    def _begin_password(self, _sent: bytes) -> tuple[Message, int]:
        """
        Begin a password sign-in.

        :param _sent: The request.
        :return: What it waits for, or nothing when :attr:`begin_eresult` refuses it; and that.
        """
        begun = pb.CAuthentication_BeginAuthSessionViaCredentials_Response()
        if self.begin_eresult == 1:
            begun = pb.CAuthentication_BeginAuthSessionViaCredentials_Response(
                client_id=1000000000000000003,
                request_id=b"password-request",
                interval=5.0,
                allowed_confirmations=[
                    pb.CAuthentication_AllowedConfirmation(confirmation_type=confirmation)
                    for confirmation in self.confirmations
                ],
                steamid=self.account,
            )
        return begun, self.begin_eresult

    def _take_code(self, sent: bytes) -> tuple[Message, int]:
        """
        Take a Steam Guard code.

        :param sent: The request.
        :return: An empty answer, and 1 for the right code or 88 for a wrong one.
        """
        code = pb.CAuthentication_UpdateAuthSessionWithSteamGuardCode_Request.FromString(sent).code
        self.codes.append(code)
        answer = pb.CAuthentication_UpdateAuthSessionWithSteamGuardCode_Response()
        return answer, 1 if code == self.code else 88

    def _poll(self, sent: bytes) -> tuple[Message, int]:
        """
        Answer a poll with the next of :attr:`polls`.

        :param sent: The request.
        :return: What it brings, and 1; or nothing, and 9 for a sign-in Steam ended.
        :raise KeyboardInterrupt: For ``interrupt``.
        """
        asked = pb.CAuthentication_PollAuthSessionStatus_Request.FromString(sent).client_id
        self.polled.append(asked)
        brings = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        if brings == "interrupt":
            raise KeyboardInterrupt
        answer = pb.CAuthentication_PollAuthSessionStatus_Response()
        if brings == "approved":
            answer.refresh_token = self.refresh
            answer.account_name = self.account_name
        elif brings == "renewed":
            answer.new_client_id = next(self._clients)
            answer.new_challenge_url = CODE_URL.format(answer.new_client_id)
        else:
            assert brings in {"pending", "expired"}
        return answer, 9 if brings == "expired" else 1

    def _renew(self, sent: bytes) -> tuple[Message, int]:
        """
        Renew a sign-in.

        :param sent: The request.
        :return: :data:`ACCESS`, with :attr:`replacement` when the request lets Steam replace the
            refresh token; and 1.
        """
        asked = pb.CAuthentication_AccessToken_GenerateForApp_Request.FromString(sent)
        answer = pb.CAuthentication_AccessToken_GenerateForApp_Response(access_token=ACCESS)
        if self.replacement is not None and asked.renewal_type == 1:
            answer.refresh_token = self.replacement
        return answer, 1

    def _revoke(self, sent: bytes) -> tuple[Message, int]:
        """
        End a sign-in.

        :param sent: The request.
        :return: An empty answer, and :attr:`revocation`.
        """
        self.revoked.append(pb.CAuthentication_Token_Revoke_Request.FromString(sent).token)
        return pb.CAuthentication_Token_Revoke_Response(), self.revocation


def fake_context(
    home: Path, steam: Callable[[httpx2.Request], httpx2.Response], store: Credentials
) -> Context:
    """
    Build what the commands run with, as ``make_app`` does, against a fake Steam.

    :param home: The data folder.
    :param steam: What Steam, or another service, answers.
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
