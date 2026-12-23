"""Stand-ins for the network, the clock and the credential store, shared by the tests."""

from typing import NoReturn, override
lazy from collections.abc import Awaitable, Callable, Coroutine, Sequence

import httpx2
import keyring.errors

from steam_manager.transport import Socket, Transport


class FakeClock:
    """A monotonic clock that only moves when the transport sleeps or a handler says so."""

    def __init__(self) -> None:
        """Start at time 0 with no sleeps recorded."""
        self.now: float = 0.0
        """The current time, in seconds."""
        self.sleeps: list[float] = []
        """Every duration the transport slept for, in order."""

    def __call__(self) -> float:
        """
        Tell the current time.

        :return: The current time, in seconds.
        """
        return self.now

    async def sleep(self, seconds: float) -> None:
        """
        Record a sleep and move the clock forward by it.

        :param seconds: How long the transport asked to sleep.
        """
        self.sleeps.append(seconds)
        self.now += seconds


async def no_dial(_url: str) -> NoReturn:
    """
    Fail the test: only one that scripts Steam's client servers connects to them.

    :param _url: The server's URL.
    :raise AssertionError: Always.
    """
    message = "no connection to Steam's client servers was expected"
    raise AssertionError(message)


def transport_for(
    handler: (
        Callable[[httpx2.Request], httpx2.Response]
        | Callable[[httpx2.Request], Coroutine[None, None, httpx2.Response]]
    ),
    clock: FakeClock,
    dial: Callable[[str], Awaitable[Socket]] = no_dial,
) -> Transport:
    """
    Build a transport whose answers come from *handler* and whose time comes from *clock*.

    :param handler: Answers each request the transport sends, at once or awaited.
    :param clock: The clock and sleep the transport uses.
    :param dial: Reaches Steam's client servers, which fails the test unless it is given.
    :return: A transport that never touches the network.
    """
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return Transport(client, clock=clock, sleep=clock.sleep, dial=dial)


def answer(status: int) -> Callable[[httpx2.Request], httpx2.Response]:
    """
    Make a handler that always answers with *status*.

    :param status: The HTTP status of every answer.
    :return: The handler.
    """

    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json={"response": {}})

    return handler


def recorder(
    *, status: int = 200, json: object = None, text: str | None = None
) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[httpx2.Request]]:
    """
    Make a handler that gives the same answer to every request and keeps each request.

    :param status: The HTTP status of the answer.
    :param json: The answer's body as JSON, when *text* is ``None``.
    :param text: The answer's body as text.
    :return: The handler, and the requests it received, in order.
    """
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if text is not None:
            return httpx2.Response(status, text=text)
        return httpx2.Response(status, json=json)

    return handler, requests


class MemoryStore:
    """A credential store that keeps its entries in a dict, as keyring's backends keep them."""

    def __init__(self) -> None:
        """Start empty."""
        self.entries: dict[tuple[str, str], str] = {}
        """Each entry's secret, by service and user name."""

    def get_password(self, service: str, username: str) -> str | None:
        """
        Read an entry.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :return: Its secret, or ``None`` when there is none.
        """
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        """
        Write an entry, replacing any.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :param password: Its secret.
        """
        self.entries[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        """
        Delete an entry.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        """
        del self.entries[service, username]


class LockedServiceStore(MemoryStore):
    """A store that keeps every entry but one service's, at which it fails, as a store can once."""

    def __init__(self, locked: str) -> None:
        """
        Start empty, failing at one service.

        :param locked: The service whose entries can't be read.
        """
        super().__init__()
        self.locked: str = locked
        """The service whose entries can't be read."""

    @override
    def get_password(self, service: str, username: str) -> str | None:
        """
        Read an entry, or fail at the locked service's.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :return: The entry, or ``None``.
        :raise keyring.errors.KeyringLocked: For the locked service.
        """
        if service == self.locked:
            raise keyring.errors.KeyringLocked
        return super().get_password(service, username)


class FailingWrites(MemoryStore):
    """A credential store that reads but can't write, as a locked keychain can."""

    def __init__(self, error: type[Exception] = RuntimeError) -> None:
        """
        Start empty; a test puts what it holds in :attr:`entries`.

        :param error: What a write raises.
        """
        super().__init__()
        self._error = error

    @override
    def set_password(self, service: str, username: str, password: str) -> NoReturn:
        """
        Fail.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :param password: Its secret.
        :raise Exception: Always, the error it was given.
        """
        raise self._error


type Step = int | httpx2.Response | type[httpx2.RequestError]
"""One answer of :func:`answers`: a status, a whole response, or a network error to raise."""


def answers(steps: Sequence[Step]) -> Callable[[httpx2.Request], httpx2.Response]:
    """
    Make a handler that answers each request with the next step, repeating the last one.

    :param steps: The answers, in order.
    :return: The handler.
    """
    remaining = list(steps)

    def handler(request: httpx2.Request) -> httpx2.Response:
        step = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        if isinstance(step, httpx2.Response):
            return step
        if isinstance(step, int):
            return httpx2.Response(step)
        message = "a simulated network error"
        raise step(message, request=request)

    return handler
