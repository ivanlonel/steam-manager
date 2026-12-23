"""Signing a profile in and out from its Profile page, a request at a time."""

import asyncio
import threading
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from io import BytesIO
from itertools import count
from typing import TYPE_CHECKING, Final

import httpx2
import segno
from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from steam_manager.actions.signin import (
    APPROVE,
    CODE,
    LEFT_BEHIND,
    SIGNED_IN,
    confirmations,
    discard,
    owned,
    pasted_token,
    ready,
    sign_out,
)
from steam_manager.credentials import CredentialStoreError, SignIn, keep, remember
from steam_manager.steam.client import Logon, SteamClient
from steam_manager.steam.signin import (
    Guard,
    PasswordChallenge,
    QrChallenge,
    SignInError,
    begin_password,
    begin_qr,
    poll_password,
    poll_qr,
    submit_code,
)
from steam_manager.transport import FetchError, RequestFailedError
from steam_manager.web.common import changing_profile, hurried, refused, served_profile

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine, Generator, Mapping

    from fastapi import FastAPI

    from steam_manager.actions.context import Connect, Context
    from steam_manager.web.common import WebProfile
    from steam_manager.web.syncs import Runs

__all__ = ["signin_routes"]

_FAILURES: Final = (SignInError, FetchError, CredentialStoreError)
"""What ends a sign-in in the browser with a message: Steam's refusal, no answer, the store."""
_REFUSED_CODE: Final = "Steam refused that code; try again."
"""What a wrong Steam Guard code answers; the sign-in still waits for the right one."""
_IDLE_SECONDS: Final = 60.0
"""How long a connection to Steam stays open with nothing asked, as when a page is left."""


@dataclass(frozen=True, slots=True)
class _Pending:
    """A sign-in Steam began for a profile, waiting for the account's owner."""

    challenge: QrChallenge | PasswordChallenge
    """What Steam began: a QR code to scan, or a password to confirm."""
    machine: str = field(repr=False)
    """The profile's machine ID, which the logon that ends or renews the sign-in names."""
    guard: Guard | None = None
    """The kind of Steam Guard code a password sign-in asks for, or ``None``."""
    qr: int | None = None
    """The number of the QR code that waits, new for each code; ``None`` for a password's."""

    def waiting(self) -> JSONResponse:
        """
        Tell a page that the sign-in waits, and with which QR code, or that it is by password.

        :return: ``waiting`` and the code's number, so every tab draws one that Steam renewed;
            or ``waiting`` and ``password``, so a tab still showing a code hides it.
        """
        answer: dict[str, object] = {"state": "waiting"}
        if isinstance(self.challenge, PasswordChallenge):
            return JSONResponse(answer | {"password": True})
        return JSONResponse(answer if self.qr is None else answer | {"qr": self.qr})


class _Beginning:
    """A sign-in asked of Steam, which hasn't answered yet: Cancel can drop it already."""


class _Kept:
    """The last sign-in was approved and kept, as every other tab that asks is told."""


class _Password(BaseModel):
    """A password sign-in's beginning."""

    account_name: str
    """The name the account signs in with."""
    password: str
    """Its password."""


class _Code(BaseModel):
    """A Steam Guard code."""

    code: str
    """The code, as the email or the app gave it."""


class _Token(BaseModel):
    """A pasted ``steamLoginSecure`` cookie."""

    token: str
    """The cookie's value, or a bare token."""


def _begun(
    challenge: PasswordChallenge, guard: Guard | None, approval: Guard | None
) -> JSONResponse:
    """
    Tell the page what a password sign-in Steam began waits for.

    :param challenge: The sign-in.
    :param guard: The kind of code to ask for, or ``None``.
    :param approval: The approval Steam takes instead, or ``None``.
    :return: ``code`` with the code's label and any approval, ``approve`` with where to
        approve, or ``waiting`` when there is nothing to confirm; each with the poll interval.
    """
    approve = APPROVE[approval] if approval is not None else None
    answer: dict[str, object] = {"state": "waiting"}
    if guard is not None:
        answer = {"state": "code", "label": CODE[guard], "approval": approve}
    elif approve is not None:
        answer = {"state": "approve", "approval": approve}
    return JSONResponse(answer | {"interval": challenge.interval})


@dataclass(slots=True)
class _Line:
    """An open connection to Steam."""

    client: SteamClient
    """What asks through it."""
    closing: AsyncExitStack
    """What closes it."""
    idle: asyncio.Task[None] | None = None
    """What will, unless something is asked again soon."""


class _Lines:
    """
    The connections sign-ins ask Steam through, one per profile, on the server's event loop.

    A sign-in that waits asks every few seconds whether it was approved, so its connection stays
    open from one question to the next, and one begun again soon shares it.
    """

    def __init__(self, connect: Connect) -> None:
        """
        Start with none open.

        :param connect: Opens a transport.
        """
        self._connect = connect
        self._open: dict[int, _Line] = {}
        self._loop: asyncio.AbstractEventLoop  # known once the server serves

    @asynccontextmanager
    async def serving(self, _app: FastAPI) -> AsyncGenerator[None]:
        """
        Use the server's event loop while it serves, then close every connection left.

        :param _app: The application.
        :yield: Once, while the server serves.
        """
        self._loop = asyncio.get_running_loop()
        yield
        for line in list(self._open.values()):
            await line.closing.aclose()

    def ask[T](
        self, steamid: int, question: Callable[[SteamClient], Coroutine[None, None, T]]
    ) -> T:
        """
        Ask Steam something for a profile's sign-in, from a request's thread.

        :param steamid: The profile's SteamID64.
        :param question: Asks it.
        :return: The answer.
        """
        return asyncio.run_coroutine_threadsafe(self._ask(steamid, question), self._loop).result()

    async def _ask[T](
        self, steamid: int, question: Callable[[SteamClient], Coroutine[None, None, T]]
    ) -> T:
        """
        Ask through the profile's connection, opened when there is none.

        :param steamid: The profile's SteamID64.
        :param question: What to ask.
        :return: The answer.
        :raise BaseException: What the question raised, once the connection is closed.
        """
        if (line := self._open.get(steamid)) is None:
            async with AsyncExitStack() as opening:
                transport = await opening.enter_async_context(self._connect())
                client = await opening.enter_async_context(SteamClient(transport))
                line = self._open[steamid] = _Line(client, opening.pop_all())
        if line.idle is not None:
            line.idle.cancel()
        try:
            answer = await question(line.client)
        except BaseException:
            # Its transport counts failures for good: after enough, it would ask nothing more.
            await self._close(steamid)
            raise
        line.idle = asyncio.create_task(self._close_idle(steamid))
        return answer

    async def _close_idle(self, steamid: int) -> None:
        """
        Close a profile's connection in a while.

        :param steamid: The profile's SteamID64.
        """
        await asyncio.sleep(_IDLE_SECONDS)
        await self._close(steamid)

    async def _close(self, steamid: int) -> None:
        """
        Close a profile's connection: from now on, a question opens another.

        :param steamid: The profile's SteamID64.
        """
        await self._open.pop(steamid).closing.aclose()


class _SignIns:  # pylint: disable=too-many-instance-attributes  # what the routes share
    """The sign-in routes' work, around the sign-ins that wait for their owners."""

    def __init__(
        self, served: Mapping[int, WebProfile], context: Context, runs: Runs, lines: _Lines
    ) -> None:
        """
        Hold what the routes share.

        :param served: The profiles, by SteamID64.
        :param context: What the server runs with.
        :param runs: The syncs.
        :param lines: The connections the sign-ins ask Steam through.
        """
        self._served = served
        self._context = context
        self._runs = runs
        self._lines = lines
        self._pending: dict[int, _Pending | _Beginning | _Kept] = {}
        # What a sign-in says once kept, for a profile whose earlier version's sign-in was
        # forgotten: a first try that fails mustn't lose it.
        self._said: dict[int, str] = {}
        # No number twice, so a tab never takes a new code for its own, nor one a server gave
        # before a restart. ponytail: one number per Steam answer, so a later start in milliseconds
        # is above the last number given, unless the clock goes back; a random start avoids that.
        self._codes = count(int(self._context.now().timestamp() * 1000))
        # Cancel takes no hold: a poll's renewal or end must not undo it.
        self._lock = threading.Lock()

    @contextmanager
    def _checked(self, steamid: int) -> Generator[Response | None]:
        """
        Find the profile, then hold it against a sync's start and any other change of its sign-in.

        :param steamid: The profile's SteamID64.
        :yield: A 409 while its sync runs or another change goes on, or ``None`` while it is held.
        """
        with changing_profile(self._runs, steamid) as refusal:
            # Found once held: a removal that ended in between would leave its sign-in behind.
            served_profile(self._served, steamid)
            yield refusal

    def _set(self, steamid: int, pending: _Pending | _Beginning | _Kept | None) -> None:
        """
        Make a sign-in the one that waits for the profile's owner, or drop the one that waits.

        :param steamid: The profile's SteamID64.
        :param pending: The sign-in, one beginning, word that it was kept, or ``None``.
        """
        with self._lock:
            if pending is None:
                self._pending.pop(steamid, None)
            else:
                self._pending[steamid] = pending

    def _waiting(self, steamid: int) -> _Pending | Response:
        """
        Find the sign-in that waits for the profile's owner.

        :param steamid: The profile's SteamID64.
        :return: It; ``signed-in`` when another tab's poll kept the last one; or a 409 saying
            there is none.
        """
        sign_in = self._pending.get(steamid)
        if isinstance(sign_in, _Kept):
            return self._signed_in(steamid)
        if not isinstance(sign_in, _Pending):
            message = f"no sign-in is going on for {steamid}"
            return JSONResponse({"error": message}, status_code=409)
        return sign_in

    def _still(self, steamid: int) -> Response:
        """
        Tell a tab whose poll another change kept out that the sign-in waits.

        :param steamid: The profile's SteamID64.
        :return: ``waiting``, with the number of the QR code that waits, if one does.
        """
        if isinstance(sign_in := self._pending.get(steamid), _Pending):
            return sign_in.waiting()
        return JSONResponse({"state": "waiting"})

    def _asking_code(self, steamid: int) -> tuple[_Pending, PasswordChallenge, Guard] | Response:
        """
        Find the password sign-in that waits for a Steam Guard code.

        :param steamid: The profile's SteamID64.
        :return: It, its challenge and the kind of code, or a 409 when none waits for one.
        """
        if isinstance(sign_in := self._waiting(steamid), Response):
            return sign_in
        if not isinstance(sign_in.challenge, PasswordChallenge) or sign_in.guard is None:
            return JSONResponse({"error": "this sign-in asks for no code"}, status_code=409)
        return sign_in, sign_in.challenge, sign_in.guard

    def _signed_in(self, steamid: int) -> JSONResponse:
        """
        Tell a page that the sign-in was approved and kept, by its own poll or another tab's.

        :param steamid: The profile's SteamID64.
        :return: ``signed-in`` with the message.
        """
        message = self._said.get(steamid, SIGNED_IN)
        return JSONResponse({"state": "signed-in", "message": message})

    async def _end_previous(self, steamid: int) -> None:
        """
        End the sign-in a new one replaces, so that none is left working out of reach.

        :param steamid: The profile's SteamID64.
        :raise SignInError: When Steam didn't revoke it.
        :raise FetchError: When Steam can't be reached.
        :raise CredentialStoreError: When the store fails.
        """
        if await sign_out(self._context, steamid) == LEFT_BEHIND:
            self._said[steamid] = f"{SIGNED_IN} {LEFT_BEHIND}"

    def qr(self, steamid: int) -> Response:
        """
        Begin a QR sign-in, ending the one the profile had.

        :param steamid: The profile's SteamID64.
        :return: ``scan``, the poll interval and the code's number; ``cancelled`` when Cancel
            came before Steam's answer; or why it can't begin.
        """
        with self._checked(steamid) as refusal:
            if refusal is not None:
                return refusal
            self._set(steamid, beginning := _Beginning())

            try:
                machine = ready(self._context.credentials(), steamid)
                asyncio.run(self._end_previous(steamid))
                challenge = self._lines.ask(steamid, begin_qr)
            except _FAILURES as error:
                self._settle(steamid, beginning, None)
                return refused(error)
            qr = next(self._codes)
            if not self._settle(steamid, beginning, _Pending(challenge, machine, qr=qr)):
                return JSONResponse({"state": "cancelled"})
            return JSONResponse({"state": "scan", "interval": challenge.interval, "qr": qr})

    def qr_code(self, steamid: int) -> Response:
        """
        Draw the QR code of the sign-in that waits, black on white with its quiet zone.

        :param steamid: The profile's SteamID64.
        :return: The code as SVG, never stored.
        :raise HTTPException: 404 when no QR sign-in waits.
        """
        served_profile(self._served, steamid)
        sign_in = self._pending.get(steamid)
        if not isinstance(sign_in, _Pending) or not isinstance(sign_in.challenge, QrChallenge):
            raise HTTPException(status_code=404, detail=f"no QR sign-in waits for {steamid}")
        svg = BytesIO()
        segno.make_qr(sign_in.challenge.url).save(
            svg, kind="svg", scale=6, dark="#000", light="#fff"
        )
        return Response(
            svg.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"}
        )

    def password(self, steamid: int, body: _Password) -> Response:
        """
        Begin a password sign-in, ending the one the profile had once Steam accepts the password.

        :param steamid: The profile's SteamID64.
        :param body: The account name and password.
        :return: What the sign-in waits for; ``cancelled`` when Cancel came before Steam's answer;
            or why it can't begin.
        """
        with self._checked(steamid) as refusal:
            if refusal is not None:
                return refusal
            self._set(steamid, beginning := _Beginning())

            def begin() -> tuple[PasswordChallenge, str, Guard | None, Guard | None]:
                name = body.account_name.strip()
                if not name or not body.password:
                    message = f"no {'account name' if not name else 'password'} was given"
                    raise SignInError(message)
                machine = ready(self._context.credentials(), steamid)
                challenge = self._lines.ask(
                    steamid, partial(begin_password, account_name=name, password=body.password)
                )
                guard, approval = confirmations(challenge, steamid)
                if self._pending.get(steamid) is beginning:  # a Cancel keeps it
                    asyncio.run(self._end_previous(steamid))  # as a mistyped password does
                return challenge, machine, guard, approval

            try:
                challenge, machine, guard, approval = begin()
            except _FAILURES as error:
                self._settle(steamid, beginning, None)
                return refused(error)
            if not self._settle(steamid, beginning, _Pending(challenge, machine, guard)):
                return JSONResponse({"state": "cancelled"})
            return _begun(challenge, guard, approval)

    def code(self, steamid: int, body: _Code) -> Response:
        """
        Send a Steam Guard code for the password sign-in that waits.

        :param steamid: The profile's SteamID64.
        :param body: The code.
        :return: 204 once Steam took it; ``signed-in`` when another tab's poll kept the approval
            first; 400 for a wrong one, which can be typed again.
        """
        with self._checked(steamid) as refusal:
            if refusal is not None:
                return refusal
            if isinstance(asked := self._asking_code(steamid), Response):
                return asked
            found, challenge, guard = asked
            if not (typed := body.code.strip().upper()):
                return refused(SignInError("no code was given"))

            try:
                accepted = self._lines.ask(
                    steamid, lambda client: submit_code(client, challenge, typed, guard)
                )
            except _FAILURES as error:
                if not isinstance(error, FetchError):  # else the code can be sent again
                    self._settle(steamid, found, None)
                return refused(error)
            if not accepted:
                return JSONResponse({"error": _REFUSED_CODE}, status_code=400)
            return Response(status_code=204)

    def poll(self, steamid: int) -> Response:
        """
        Ask Steam once whether the sign-in that waits was approved, and keep it once it was.

        :param steamid: The profile's SteamID64.
        :return: ``waiting``, also when Steam doesn't answer or another tab's request goes on, with
            the number of the QR code that waits; ``signed-in`` with the message; or
            ``cancelled`` when Cancel dropped it meanwhile: an approval is then ended at Steam, not
            kept.
        """
        with self._checked(steamid) as refusal:
            if refusal is not None:
                # Another change of the sign-in, such as another tab's poll, ends in a moment: the
                # page asks again. A run doesn't.
                return refusal if self._runs.running() == steamid else self._still(steamid)
            if isinstance(sign_in := self._waiting(steamid), Response):
                return sign_in

            try:
                refresh, renewed = self._approval(steamid, sign_in.challenge)
                if refresh is None:
                    return self._goes_on(steamid, sign_in, renewed)
                kept = asyncio.run(self._keep(steamid, sign_in, refresh))
            except _FAILURES as error:
                self._settle(steamid, sign_in, None)
                return refused(error)
            if not kept:
                return JSONResponse({"state": "cancelled"})
            self._set(steamid, _Kept())
            return self._signed_in(steamid)

    def _approval(
        self, steamid: int, challenge: QrChallenge | PasswordChallenge
    ) -> tuple[str | None, QrChallenge | None]:
        """
        Ask Steam once whether a sign-in was approved.

        :param steamid: The profile's SteamID64.
        :param challenge: The sign-in.
        :return: Its refresh token, or ``None`` while it waits, also when Steam doesn't answer;
            and the QR code Steam renewed, if it did.
        :raise SignInError: When Steam ended it.
        :raise FetchError: When Steam refuses the question itself.
        """
        try:
            if isinstance(challenge, PasswordChallenge):
                return self._lines.ask(steamid, partial(poll_password, challenge=challenge)), None
            approval = self._lines.ask(steamid, partial(poll_qr, challenge=challenge))
        except RequestFailedError as error:
            if error.status is None or httpx2.codes.is_server_error(error.status):
                return None, None  # Steam is out of reach: the page asks again
            raise
        return approval.refresh_token, approval.challenge

    async def _keep(self, steamid: int, sign_in: _Pending, refresh: str) -> bool:
        """
        Keep an approved sign-in, unless Cancel dropped it meanwhile: it is then ended at Steam.

        :param steamid: The profile's SteamID64.
        :param sign_in: The sign-in that waited.
        :param refresh: Its refresh token.
        :return: Whether it was kept.
        :raise SignInError: When another account approved it, or it couldn't be ended.
        :raise CredentialStoreError: When it can't be kept.
        """
        logon = Logon(steamid, refresh, sign_in.machine)
        async with self._context.connect() as transport:
            await owned(transport, logon)
            if not self._settle(steamid, sign_in, None):
                why = f"the sign-in of {steamid} was cancelled once approved"
                await discard(transport, logon, why=why)
                return False
            await keep(transport, self._context.credentials(), logon)
            return True

    def _goes_on(self, steamid: int, sign_in: _Pending, renewed: QrChallenge | None) -> Response:
        """
        Leave a polled sign-in waiting, with the QR code Steam renewed, if it did.

        :param steamid: The profile's SteamID64.
        :param sign_in: The sign-in the poll asked about.
        :param renewed: The new code, or ``None``.
        :return: ``waiting``, or ``cancelled`` when Cancel dropped it meanwhile.
        """
        then = sign_in
        if renewed is not None:
            then = replace(sign_in, challenge=renewed, qr=next(self._codes))
        if not self._settle(steamid, sign_in, then):
            return JSONResponse({"state": "cancelled"})
        return then.waiting()

    def _settle(self, steamid: int, polled: _Pending | _Beginning, then: _Pending | None) -> bool:
        """
        Replace or drop a polled sign-in, or one that began, unless Cancel dropped it meanwhile.

        :param steamid: The profile's SteamID64.
        :param polled: The sign-in the poll asked about, or the one that was beginning.
        :param then: What waits from now on, such as it with a renewed QR code; ``None`` for
            nothing.
        :return: Whether it still waited, so that Cancel can't drop it once it is taken to be kept.
        """
        with self._lock:
            if self._pending.get(steamid) is not polled:
                return False
            if then is None:
                del self._pending[steamid]
            else:
                self._pending[steamid] = then
            return True

    def forget(self, steamid: int) -> None:
        """
        Forget a removed profile's sign-in, waiting or kept: a tab left open hears nothing of it.

        :param steamid: The profile's SteamID64.
        """
        self._set(steamid, None)
        self._said.pop(steamid, None)

    def token(self, steamid: int, body: _Token) -> Response:
        """
        Keep a pasted token in place of the profile's sign-in.

        :param steamid: The profile's SteamID64.
        :param body: The pasted cookie or token.
        :return: The message, or why it was refused.
        """
        with self._checked(steamid) as refusal:
            if refusal is not None:
                return refusal

            async def paste() -> None:
                ready(self._context.credentials(), steamid)
                pasted = pasted_token(body.token, steamid, now=self._context.now())
                await self._end_previous(steamid)
                remember(self._context.credentials(), steamid, SignIn(pasted, renewable=False))

            try:
                asyncio.run(paste())
            except _FAILURES as error:
                return refused(error)  # nothing changed: a sign-in that waits goes on waiting
            self._set(steamid, None)  # replaced, so a later approval mustn't undo it
            return JSONResponse({"message": self._said.get(steamid, SIGNED_IN)})

    def cancel(self, steamid: int) -> Response:
        """
        Drop the sign-in that waits, as the page's Cancel does; Steam's side of it expires.

        It is never refused, as the page hides Cancel once it is clicked: a poll going on
        checks that its sign-in still waits before it keeps an approval.

        :param steamid: The profile's SteamID64.
        :return: 204; or ``signed-in`` with the message when another tab's poll kept the approval.
        """
        served_profile(self._served, steamid)
        with self._lock:
            if isinstance(self._pending.get(steamid), _Kept):
                return self._signed_in(steamid)
            self._pending.pop(steamid, None)
        return Response(status_code=204)

    def signout(self, steamid: int) -> Response:
        """
        End the profile's sign-in at Steam, then forget it.

        :param steamid: The profile's SteamID64.
        :return: The message, or why it failed.
        """
        with self._checked(steamid) as refusal:
            if refusal is not None:
                return refusal
            self._set(steamid, None)
            try:
                said = asyncio.run(sign_out(self._context, steamid))
            except _FAILURES as error:
                return refused(error)
            return JSONResponse({"message": said})


def signin_routes(
    app: FastAPI, *, served: Mapping[int, WebProfile], context: Context, runs: Runs
) -> Callable[[int], None]:
    """
    Add the routes the Profile page signs its profile in and out through.

    A sign-in asks Steam through one connection, which closes a minute after its last poll; a poll
    asks once. The sign-in that waits for its owner stays in this server's memory, by profile,
    never a token; a new beginning replaces it, and an error, the end or Cancel drops it.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the server runs with: the credential store, the connection, the time.
    :param runs: The syncs: while a profile's runs, nothing signs it in or out.
    :return: What forgets a removed profile's sign-in, waiting or kept.
    """
    connect = hurried(context.connect)
    lines = _Lines(connect)
    sign_ins = _SignIns(served, replace(context, connect=connect), runs, lines)
    router = APIRouter(lifespan=lines.serving)
    router.post("/p/{steamid}/signin/qr")(sign_ins.qr)
    router.get("/p/{steamid}/signin/qr.svg")(sign_ins.qr_code)
    router.post("/p/{steamid}/signin/password")(sign_ins.password)
    router.post("/p/{steamid}/signin/code")(sign_ins.code)
    router.post("/p/{steamid}/signin/poll")(sign_ins.poll)
    router.post("/p/{steamid}/signin/token")(sign_ins.token)
    router.post("/p/{steamid}/signin/cancel")(sign_ins.cancel)
    router.post("/p/{steamid}/signout")(sign_ins.signout)
    app.include_router(router)
    return sign_ins.forget
