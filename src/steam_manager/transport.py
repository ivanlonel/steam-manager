"""Reach the network for the application: paced, retried, and never showing a secret."""

import asyncio
import contextlib
import email.utils
import http.cookiejar
import logging
import time
import urllib.request
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Literal, Protocol, override

import httpx2
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from steam_manager import __version__

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        Awaitable,
        Callable,
        Collection,
        Mapping,
        Sequence,
    )

TIMEOUT_SECONDS: Final = 120.0
"""
How long one connect, write or read may take before the attempt fails.

It bounds each operation, not the attempt: an answer that keeps arriving slowly takes longer.
"""
MAX_RETRIES: Final = 5
"""Retries after the first attempt, as in the notebooks' ``Retry(total=5)``, unless told fewer."""
FIRST_BACKOFF_SECONDS: Final = 10.0
"""The wait before the first retry when the server gives no ``Retry-After``; it then doubles."""
MAX_BACKOFF_SECONDS: Final = 120.0
"""The longest wait between two attempts when the server gives no ``Retry-After``."""
MAX_RETRY_AFTER_SECONDS: Final = 300.0
"""A ``Retry-After`` longer than this fails the request instead of stalling the sync."""
RETRYABLE_ERRORS: Final = (
    httpx2.TimeoutException,
    httpx2.NetworkError,
    httpx2.RemoteProtocolError,
)
"""Network errors a later attempt can get past; any other httpx2 error fails at once."""
FAILURE_STREAK_LIMIT: Final = 10
"""Failed requests in a row to one host that stop it, and the step, for the rest of the run."""
OFFLINE_STREAK_LIMIT: Final = 3
"""
Requests in a row that got no answer at all: from one host, they stop it; from several, every host.

An answer from any host, whatever its status, starts the count over.
"""
EVERY_HOST: Final = "every host"
""":attr:`FailureStreakError.host` when several hosts gave no answer: the network is down."""
MAX_MESSAGE_BYTES: Final = 64 * 1024 * 1024
"""The longest WebSocket message taken: Steam sends an account's whole licence list as one."""
CLOSE_SECONDS: Final = 2.0
"""How long a WebSocket being closed waits for the server's side of it."""

_LOGGER: Final = logging.getLogger(__name__)


class FetchError(Exception):
    """A request, or a run of them, failed. The message names the endpoint, never the full URL."""


class RequestFailedError(FetchError):
    """A request failed for good: an unexpected status, or a network error that didn't clear."""

    def __init__(
        self,
        method: str,
        endpoint: str,
        *,
        status: int | None,
        reason: str,
        attempts: int,
    ) -> None:
        """
        Describe the failure without the query string, the headers or the answer's body.

        :param method: The HTTP method, such as ``GET``.
        :param endpoint: The URL without its query string, fragment or user info.
        :param status: The last answer's HTTP status, or ``None`` when no answer came.
        :param reason: ``HTTP <status>``, or the name of the network error's class.
        :param attempts: How many times the request was sent.
        """
        noun = "attempt" if attempts == 1 else "attempts"
        super().__init__(f"{method} {endpoint} failed: {reason} after {attempts} {noun}")
        self.method: str = method
        """The HTTP method, such as ``GET``."""
        self.endpoint: str = endpoint
        """The URL without its query string, fragment or user info."""
        self.status: int | None = status
        """The last answer's HTTP status, or ``None`` when no answer came."""
        self.reason: str = reason
        """``HTTP <status>``, or the name of the network error's class."""
        self.attempts: int = attempts
        """How many times the request was sent."""


class ThrottledError(RequestFailedError):
    """A 429 or a 5xx asking for a longer pause than :data:`MAX_RETRY_AFTER_SECONDS`."""

    def __init__(
        self,
        method: str,
        endpoint: str,
        *,
        status: int | None,
        reason: str,
        attempts: int,
        refused_wait: float,
    ) -> None:
        """
        Describe the throttle, as :class:`RequestFailedError` describes a failure.

        :param method: The HTTP method, such as ``GET``.
        :param endpoint: The URL without its query string, fragment or user info.
        :param status: The answer's HTTP status.
        :param reason: ``HTTP <status>``, with the wait asked for.
        :param attempts: How many times the request was sent.
        :param refused_wait: The ``Retry-After`` seconds the server asked for.
        """
        super().__init__(method, endpoint, status=status, reason=reason, attempts=attempts)
        self.refused_wait: float = refused_wait
        """The ``Retry-After`` seconds the server asked for, too long to wait in place."""


class FailureStreakError(FetchError):
    """A host failed too often in a row, asked for a long pause, or none answers: stop the step."""

    def __init__(self, host: str, count: int, reason: str) -> None:
        """
        Describe why requests to *host* stop.

        :param host: The host that kept failing, or :data:`EVERY_HOST`.
        :param count: How many of its requests failed in a row, this one included.
        :param reason: Why the last one failed, as :attr:`RequestFailedError.reason`.
        """
        noun = "request" if count == 1 else "requests"
        super().__init__(f"stopping requests to {host}: {reason} ({count} failed {noun} in a row)")
        self.host: str = host
        """The host that kept failing, or :data:`EVERY_HOST`."""
        self.count: int = count
        """How many of its requests failed in a row, this one included."""
        self.reason: str = reason
        """Why the last one failed, as :attr:`RequestFailedError.reason`."""


class Socket(Protocol):
    """An open WebSocket that carries bytes, as far as the application uses one."""

    async def send(self, message: bytes, /) -> None:
        """
        Send one message.

        :param message: The message.
        """

    async def recv(self, decode: Literal[False]) -> bytes:
        """
        Wait for the next message. Cancelling it loses none.

        :param decode: Always ``False``: the message comes as bytes.
        :return: The message.
        """

    async def close(self) -> None:
        """Close the socket, whatever its state."""


class _Connect(connect):
    """Opens a WebSocket at the server asked, and nowhere else."""

    @override
    def process_redirect(self, exc: Exception) -> Exception | str:
        """
        Fail at a redirect, which no request follows either.

        :param exc: What the handshake failed with.
        :return: The same.
        """
        return exc


def _proxy_for(url: str) -> str | None:
    """
    Find the proxy an HTTPS request to a server goes through, as httpx2 does.

    Left to choose, websockets prefers a SOCKS proxy, which it needs another package to speak to.

    :param url: The server's URL.
    :return: The proxy's URL, or ``None`` to reach the server without one.
    """
    proxies = urllib.request.getproxies()
    proxy = proxies.get("https") or proxies.get("all")
    if not proxy or urllib.request.proxy_bypass(httpx2.URL(url).netloc.decode()):
        return None
    return proxy if "://" in proxy else f"http://{proxy}"


async def open_socket(url: str) -> Socket:
    """
    Open a WebSocket whose handshake names neither the application nor the library.

    It takes the proxy and the certificates HTTPS requests take. It sends no pings: Steam's client
    servers have a heartbeat of their own.

    :param url: The server's URL.
    :return: The open socket.
    """
    return await _Connect(
        url,
        ssl=httpx2.create_ssl_context() if url.startswith("wss:") else None,
        proxy=_proxy_for(url),
        compression=None,
        user_agent_header=None,
        ping_interval=None,
        close_timeout=CLOSE_SECONDS,
        max_size=MAX_MESSAGE_BYTES,
    )


def endpoint_of(url: httpx2.URL) -> str:
    """
    Name a URL the way errors and logs show it: scheme, host and path only.

    :param url: The full URL, possibly with credentials in its query string or user info.
    :return: ``scheme://host/path``, with a port that isn't the scheme's own, and an IPv6 host in
        its brackets.
    """
    return f"{url.scheme}://{url.netloc.decode('ascii')}{url.path}"


class Transport:  # pylint: disable=too-many-instance-attributes  # its client, clock and hosts
    """
    Every HTTP request the application sends, and every WebSocket it opens, goes through one.

    A transport belongs to the event loop it first runs in, as its locks do. A host it stops is
    refused for the rest of its life, and so is every host once it stops them all: build one per
    run, never one for a long-lived process.

    Making one sets the ``httpx2``, ``httpcore2`` and ``websockets`` loggers to ``WARNING``, for
    the whole process: below it, they log what may hold a secret.
    """

    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        dial: Callable[[str], Awaitable[Socket]] = open_socket,
    ) -> None:
        """
        Wrap *client*.

        :param client: Sends the requests; :func:`make_client` builds the real one.
        :param clock: A monotonic clock, in seconds.
        :param sleep: Waits the given number of seconds.
        :param dial: Opens a WebSocket, given its URL.
        """
        # httpx2 logs every URL at INFO, query string included; at DEBUG, httpcore2 logs response
        # headers (Set-Cookie among them) and websockets every message. This class logs its own
        # redacted lines. Idempotent: every Transport sets the same levels.
        for name in ("httpx2", "httpcore2", "websockets"):
            logging.getLogger(name).setLevel(logging.WARNING)
        self._client = client
        self._clock = clock
        self._sleep = sleep
        self._dial = dial
        self.retries: int = MAX_RETRIES
        """The retries after a request's first attempt: fewer where a person waits for it."""
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_ended: dict[str, float] = {}
        self._failures_in_a_row: dict[str, int] = {}
        # The host of each request in a row that got no answer at all, from any host.
        self._unanswered: list[str] = []
        # Each stopped host's failed requests in a row, and why the last one failed.
        self._stopped: dict[str, tuple[int, str]] = {}

    async def get(
        self,
        url: str,
        *,
        interval: float,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        allow: Collection[int] = (),
        check: Callable[[httpx2.Response], str | None] | None = None,
        waits_out: bool = False,
    ) -> httpx2.Response:
        """
        Send a GET request and return its answer.

        :param url: The URL, without its query string.
        :param interval: The seconds to leave after the previous request to the same host ended.
        :param params: The query string's parameters.
        :param headers: Headers for this request alone, such as a login cookie.
        :param allow: Statuses besides 2xx that are answers rather than failures, such as 404.
        :param check: Looks at an answer about to be returned and tells why it is a failure
            after all, such as a 200 without the items asked for, or ``None``. A rejected answer
            is retried and counted like a server error. It must not raise.
        :param waits_out: Whether the caller waits out a server that asks for a long pause; that
            answer then neither stops the host nor counts toward its failures in a row.
        :return: The answer. Its ``url`` and ``request`` still hold the full URL, query string
            included: never log or show them.
        :raise ThrottledError: When the server asks for a long pause and the caller waits it out.
        :raise RequestFailedError: When the answer has another status, or none came.
        :raise FailureStreakError: Instead, when the host has now failed ten requests in a row,
            or asked for a long pause, or did before: nothing more is sent to it. Also when
            three requests in a row, to any hosts, got no answer: nothing more is sent at all.
        """
        request = self._client.build_request("GET", url, params=params, headers=headers)
        return await self._request(
            request, allow=allow, check=check, interval=interval, waits_out=waits_out
        )

    async def post(
        self,
        url: str,
        *,
        interval: float,
        params: Mapping[str, str | Sequence[str]] | None = None,
        data: Mapping[str, str] | None = None,
        content: str | None = None,
        headers: Mapping[str, str] | None = None,
        allow: Collection[int] = (),
        check: Callable[[httpx2.Response], str | None] | None = None,
        retry: bool | Collection[int] = True,
    ) -> httpx2.Response:
        """
        Send a POST request with a form or a text body and return its answer, retried as a GET is.

        Nearly every POST the application sends reads, sets a state, as the changes to the
        account's lists do, or does what repeating it would do again, such as a sign-in poll or an
        IGDB query, so a retry is safe; a retried Twitch token request only mints another token.
        Four are exceptions. A renewal whose lost answer held a new refresh token: Steam can
        refuse the old one the retry sends, but giving up would lose the sign-in too.
        ``BeginAuthSessionViaCredentials``, whose retry after a lost answer sends the encrypted
        password again and begins a second sign-in, the one that goes on; the first, whose answer
        was lost, is never approved and lapses. And the request that creates a wishlist category,
        which asked again could create another that nothing deletes: it alone is sent once. A row
        or a database added to Notion is sent again only for the statuses that say it wasn't.

        :param url: The URL, without its query string.
        :param interval: The seconds to leave after the previous request to the same host ended.
        :param params: The query string's parameters; a sequence repeats one.
        :param data: The form body's fields.
        :param content: A text body, sent in UTF-8, such as an IGDB query.
        :param headers: Headers for this request alone.
        :param allow: Statuses besides 2xx that are answers rather than failures.
        :param check: Tells why an answer about to be returned is a failure, or ``None``.
        :param retry: Whether to send it again when it fails, or the statuses alone that are.
        :return: The answer.
        :raise ValueError: When given both a form and a text body: a bug.
        :raise RequestFailedError: When the answer has another status, or none came.
        :raise FailureStreakError: Instead, when the host has now failed ten requests in a row,
            or asked for a long pause, or did before: nothing more is sent to it. Also when
            three requests in a row, to any hosts, got no answer: nothing more is sent at all.
        """
        if data is not None and content is not None:
            message = "a POST takes a form or a text body, not both"
            raise ValueError(message)
        request = self._client.build_request(
            "POST", url, params=params, data=data, content=content, headers=headers
        )
        return await self._request(
            request, allow=allow, check=check, interval=interval, retry=retry
        )

    async def patch(
        self,
        url: str,
        *,
        interval: float,
        content: str,
        headers: Mapping[str, str] | None = None,
        allow: Collection[int] = (),
        check: Callable[[httpx2.Response], str | None] | None = None,
    ) -> httpx2.Response:
        """
        Send a PATCH request with a text body and return its answer, retried as a GET is.

        Each one the application sends sets a state, so a retry is safe.

        :param url: The URL, without its query string.
        :param interval: The seconds to leave after the previous request to the same host ended.
        :param content: The body, sent in UTF-8.
        :param headers: Headers for this request alone.
        :param allow: Statuses besides 2xx that are answers rather than failures.
        :param check: Tells why an answer about to be returned is a failure, or ``None``.
        :return: The answer.
        :raise RequestFailedError: When the answer has another status, or none came.
        :raise FailureStreakError: Instead, when the host has now failed ten requests in a row,
            or asked for a long pause, or did before: nothing more is sent to it. Also when
            three requests in a row, to any hosts, got no answer: nothing more is sent at all.
        """
        request = self._client.build_request("PATCH", url, content=content, headers=headers)
        return await self._request(request, allow=allow, check=check, interval=interval)

    async def dial(self, url: str) -> Socket:
        """
        Open a WebSocket, once: whoever asks decides whether to try again, and where.

        :param url: The server's URL.
        :return: The open socket.
        :raise RequestFailedError: When it can't be opened.
        """
        # The cause never leaves this method: its message can hold the full URL.
        try:
            return await self._dial(url)
        except (WebSocketException, OSError) as error:
            method, reason = "CONNECT", type(error).__name__
        endpoint = endpoint_of(httpx2.URL(url))
        raise RequestFailedError(method, endpoint, status=None, reason=reason, attempts=1)

    @contextlib.asynccontextmanager
    async def paced(self, name: str, interval: float) -> AsyncGenerator[None]:
        """
        Wait for one's turn, for what isn't an HTTP request, such as a call over a WebSocket.

        :param name: What the turns are of.
        :param interval: The seconds to leave after the previous turn by that name ended.
        :yield: Once they have passed; the turn ends with the block.
        """
        await self._pace(name, interval)
        try:
            yield
        finally:
            self._last_ended[name] = self._clock()

    async def _request(  # pylint: disable=too-many-locals  # its options, then what a failure counts
        self,
        request: httpx2.Request,
        *,
        interval: float,
        allow: Collection[int],
        check: Callable[[httpx2.Response], str | None] | None,
        waits_out: bool = False,
        retry: bool | Collection[int] = True,
    ) -> httpx2.Response:
        """
        Send *request* once its host is free, paced and retried, counting its host's failures.

        :param request: The request.
        :param interval: The seconds to leave after the previous request to the same host ended.
        :param allow: Statuses besides 2xx that are answers rather than failures, such as 404.
        :param check: Looks at an answer about to be returned and tells why it is a failure
            after all, such as a 200 without the items asked for, or ``None``. A rejected answer
            is retried and counted like a server error. It must not raise.
        :param waits_out: Whether the caller waits out a server that asks for a long pause.
        :param retry: Whether to send it again when it fails, or the statuses alone that are.
        :return: The answer.
        :raise ThrottledError: When the server asks for a long pause and the caller waits it out.
        :raise RequestFailedError: When the answer has another status, or none came.
        :raise FailureStreakError: Instead, when the host has failed too often in a row, or
            requests in a row got no answer at all.
        """
        endpoint = endpoint_of(request.url)
        host = request.url.host
        # One request in flight per host, so the interval separates one answer from the next
        # request, as the notebooks' pause after each call did.
        lock = self._locks.get(host)
        if lock is None:
            lock = self._locks[host] = asyncio.Lock()
        async with lock:
            for stopped in (EVERY_HOST, host):
                if stopped in self._stopped:
                    raise FailureStreakError(stopped, *self._stopped[stopped])
            try:
                response = await self._send(
                    request,
                    endpoint,
                    host,
                    interval=interval,
                    allow=allow,
                    check=check,
                    retry=retry,
                )
            except RequestFailedError as failure:
                self._unanswered = [*self._unanswered, host] if failure.status is None else []
                throttled = isinstance(failure, ThrottledError)
                if throttled and waits_out:
                    raise
                count = self._failures_in_a_row.get(host, 0) + 1
                self._failures_in_a_row[host] = count
                unanswered = len(self._unanswered)
                # Several hosts not answering means no network: asking each in turn takes hours.
                if unanswered >= OFFLINE_STREAK_LIMIT and len(set(self._unanswered)) > 1:
                    # A request in flight when every host stopped tells the stop as it was.
                    self._stopped.setdefault(EVERY_HOST, (unanswered, failure.reason))
                    raise FailureStreakError(EVERY_HOST, *self._stopped[EVERY_HOST]) from failure
                # A server asking for a long pause gets it, and one that never answers is down:
                # nothing more goes to it this run.
                if (
                    count >= FAILURE_STREAK_LIMIT
                    or throttled
                    or self._unanswered.count(host) >= OFFLINE_STREAK_LIMIT
                ):
                    self._stopped[host] = (count, failure.reason)
                    raise FailureStreakError(host, count, failure.reason) from failure
                raise
            self._failures_in_a_row[host] = 0
            self._unanswered = []
            return response

    async def _send(
        self,
        request: httpx2.Request,
        endpoint: str,
        host: str,
        *,
        interval: float,
        allow: Collection[int],
        check: Callable[[httpx2.Response], str | None] | None,
        retry: bool | Collection[int],
    ) -> httpx2.Response:
        """
        Send *request*, paced and retried, while the caller holds the host's lock.

        :param request: The request to send.
        :param endpoint: The request's URL without its query string.
        :param host: The host whose lock the caller holds.
        :param interval: The seconds to leave after the previous request to *host* ended.
        :param allow: Statuses besides 2xx that are answers rather than failures.
        :param check: Tells why an answer about to be returned is a failure, or ``None``.
        :param retry: Whether to send it again when it fails, or the statuses alone that are.
        :return: The answer.
        :raise RequestFailedError: When the answer has another status, or none came.
        :raise FailureStreakError: When every host stopped while it waited or was in flight.
        """
        attempt = 0
        while True:
            attempt += 1
            await self._pace(host, interval)
            # Other hosts' requests run while this one waits, and may have stopped every host.
            if EVERY_HOST in self._stopped:
                raise FailureStreakError(EVERY_HOST, *self._stopped[EVERY_HOST])
            # The httpx2 exception never leaves this method: its message holds the full URL.
            try:
                # A client passed in may follow redirects; this one never does, so a redirect's
                # target is never asked unpaced.
                response = await self._client.send(request, follow_redirects=False)
            except httpx2.HTTPError as error:
                status, reason = None, type(error).__name__
                wait = backoff_seconds(attempt) if isinstance(error, RETRYABLE_ERRORS) else None
            else:
                status, reason = response.status_code, f"HTTP {response.status_code}"
                _LOGGER.debug("%s %s -> %d", request.method, endpoint, status)
                if not (response.is_success or status in allow):
                    wait = retry_wait(response, attempt)
                elif (problem := None if check is None else check(response)) is None:
                    return response
                else:
                    reason = f"{reason}, {problem}"
                    wait = backoff_seconds(attempt)
            finally:
                self._last_ended[host] = self._clock()
            if EVERY_HOST in self._stopped:  # while this request was in flight
                raise FailureStreakError(EVERY_HOST, *self._stopped[EVERY_HOST])
            if wait is not None and wait > MAX_RETRY_AFTER_SECONDS:
                raise ThrottledError(
                    request.method,
                    endpoint,
                    status=status,
                    reason=f"{reason}, Retry-After {wait:.0f} s",
                    attempts=attempt,
                    refused_wait=wait,
                )
            if wait is None or attempt > self.retries or not _sent_again(status, retry=retry):
                raise RequestFailedError(
                    request.method, endpoint, status=status, reason=reason, attempts=attempt
                )
            _LOGGER.warning(
                "%s %s: %s, retrying in %.0f s (%d of %d)",
                request.method,
                endpoint,
                reason,
                wait,
                attempt,
                self.retries,
            )
            await self._sleep(wait)

    async def _pace(self, host: str, interval: float) -> None:
        """
        Wait until *interval* seconds have passed since the previous request to *host* ended.

        :param host: The host about to be asked.
        :param interval: The seconds to leave between that answer and this request.
        """
        if host in self._last_ended:
            wait = self._last_ended[host] + interval - self._clock()
            if wait > 0:
                await self._sleep(wait)


def backoff_seconds(attempt: int) -> float:
    """
    Tell how long to wait after failed attempt number *attempt* when the server says nothing.

    :param attempt: The attempt that failed, counting from 1.
    :return: 10 seconds, doubling with each attempt, at most 120.
    """
    return min(FIRST_BACKOFF_SECONDS * 2.0 ** (attempt - 1), MAX_BACKOFF_SECONDS)


def _http_date(value: str) -> datetime | None:
    """
    Read an HTTP date, such as a ``Date`` header's.

    :param value: The date, as in ``Wed, 21 Oct 2015 07:28:00 GMT``.
    :return: The time, or ``None`` when *value* isn't a date.
    """
    try:
        when = email.utils.parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    # A "-0000" zone: the date is in UTC, but parses without a zone.
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def retry_after_seconds(value: str, *, sent: datetime | None = None) -> float | None:
    """
    Read a ``Retry-After`` header: a number of seconds, or an HTTP date.

    :param value: The header's value.
    :param sent: When the answer was sent, from its ``Date`` header: a date counts from it, so a
        clock here that runs fast or slow doesn't change the wait. ``None`` counts from now.
    :return: The seconds to wait (0 for a date already past), or ``None`` when it is neither.
    """
    if value.isdecimal():
        return float(value)
    when = _http_date(value)
    if when is None:
        return None
    start = datetime.now(UTC) if sent is None else sent
    return max(0.0, (when - start).total_seconds())


def retry_wait(response: httpx2.Response, attempt: int) -> float | None:
    """
    Tell how long to wait before retrying after *response*, or that retrying is pointless.

    :param response: An answer that is neither a success nor allowed.
    :param attempt: The attempt that got it, counting from 1.
    :return: The seconds to wait, which the caller refuses when over
        :data:`MAX_RETRY_AFTER_SECONDS`, or ``None`` when the status isn't worth retrying.
    """
    if response.status_code != httpx2.codes.TOO_MANY_REQUESTS and not response.is_server_error:
        return None
    header = response.headers.get("Retry-After")
    date = response.headers.get("Date")
    sent = None if date is None else _http_date(date)
    asked = None if header is None else retry_after_seconds(header, sent=sent)
    return backoff_seconds(attempt) if asked is None else asked


def _sent_again(status: int | None, *, retry: bool | Collection[int]) -> bool:
    """
    Tell whether the caller lets a request that failed be sent again.

    :param status: The answer's status, or ``None`` when none came.
    :param retry: Whether it does, or the statuses alone it does for.
    :return: Whether it does.
    """
    return retry if isinstance(retry, bool) else status in retry


def make_client() -> httpx2.AsyncClient:
    """
    Build the HTTP client the application uses, which names itself.

    It never follows a redirect, and keeps no cookie a server sets, so a login cookie goes only
    where a request puts it.

    :return: A client to pass to :class:`Transport`, and to close when done.
    """
    return httpx2.AsyncClient(
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
        # No domain is allowed: a cookie Steam sets, a renewed login among them, is dropped.
        cookies=http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(allowed_domains=())),
        headers={
            "User-Agent": f"steam-manager/{__version__} (+https://github.com/ivanlonel/steam-manager)"
        },
    )
