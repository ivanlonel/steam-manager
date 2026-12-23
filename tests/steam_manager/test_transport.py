"""Tests for the HTTP transport: pacing, retries, failures in a row and redaction."""

# pylint: disable=too-many-lines  # tests mirror src one module to one, and transport.py is one

import asyncio
import contextlib
import logging
import ssl
import string
import traceback
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Final, Never, override
from urllib.parse import parse_qs, quote, quote_plus
lazy from collections.abc import AsyncGenerator, Callable, Coroutine, Sequence

import httpx2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from hypothesis import given, settings
from hypothesis import strategies as st
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.server import serve

from steam_manager.transport import (
    FailureStreakError,
    FetchError,
    RequestFailedError,
    Socket,
    ThrottledError,
    Transport,
    endpoint_of,
    make_client,
)
from tests._fakes import FakeClock, Step, answer, answers, recorder, transport_for

if TYPE_CHECKING:
    from pathlib import Path

    from websockets.asyncio.server import ServerConnection
    from websockets.http11 import Request, Response

URL = "https://api.steampowered.com/IStoreQueryService/Query/v1/"
"""An endpoint on Steam's Web API host."""
STORE_URL = "https://store.steampowered.com/appreviewhistogram/620"
"""An endpoint on the store's host."""


def test_get_returns_a_successful_answer() -> None:
    """A 2xx answer comes back as it is."""
    transport = transport_for(answer(200), FakeClock())

    response = asyncio.run(transport.get(URL, interval=0.2))

    assert response.status_code == 200


def test_get_sends_the_params() -> None:
    """The parameters go into the request's query string."""
    seen: list[dict[str, str]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(dict(request.url.params))
        return httpx2.Response(200)

    transport = transport_for(handler, FakeClock())

    asyncio.run(transport.get(URL, interval=0.2, params={"input_json": "{}"}))

    assert seen == [{"input_json": "{}"}]


def test_post_sends_its_data_as_a_form() -> None:
    """A POST's data goes in a form body, and its parameters in the query string."""
    handler, requests = recorder(json={"response": {}})
    transport = transport_for(handler, FakeClock())

    asyncio.run(
        transport.post(URL, interval=0.2, params={"access_token": "t"}, data={"input_json": "{}"})
    )

    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert parse_qs(request.content.decode()) == {"input_json": ["{}"]}
    assert dict(request.url.params) == {"access_token": "t"}


def test_a_post_sends_a_text_body() -> None:
    """A POST's text body, such as an IGDB query, goes as sent, in UTF-8, and not as a form."""
    handler, requests = recorder(json=[])
    transport = transport_for(handler, FakeClock())
    query = 'fields name; where name = "Café";'

    asyncio.run(transport.post(URL, interval=0, content=query))

    assert len(requests) == 1
    request = requests[0]
    assert request.content == query.encode()
    assert "Content-Type" not in request.headers


def test_a_post_with_a_form_and_a_text_body_is_refused() -> None:
    """A POST has one body: given a form and a text both, it is a bug, and nothing is sent."""
    handler, requests = recorder(json={})
    transport = transport_for(handler, FakeClock())

    with pytest.raises(ValueError, match="a form or a text body, not both"):
        asyncio.run(transport.post(URL, interval=0, data={"a": "b"}, content="c"))

    assert not requests


def test_a_post_is_retried_like_a_get() -> None:
    """A POST is retried after a 503 as a GET is, body and all."""
    bodies: list[bytes] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(request.read())
        return httpx2.Response(503 if len(bodies) == 1 else 200)

    transport = transport_for(handler, FakeClock())

    response = asyncio.run(transport.post(URL, interval=0, data={"input_json": "{}"}))

    assert response.status_code == 200
    assert bodies == [b"input_json=%7B%7D", b"input_json=%7B%7D"]


def test_a_request_carries_only_its_own_headers() -> None:
    """A header given to one request, such as a login cookie, isn't sent with the next."""
    handler, requests = recorder(json={})
    transport = transport_for(handler, FakeClock())

    async def two() -> None:
        await transport.get(STORE_URL, interval=0, headers={"Cookie": "steamLoginSecure=x"})
        await transport.get(STORE_URL, interval=0)

    asyncio.run(two())

    assert [request.headers.get("Cookie") for request in requests] == ["steamLoginSecure=x", None]


def test_an_allowed_status_is_returned() -> None:
    """A status the caller allows, such as 404 for "no figure", is an answer, not a failure."""
    transport = transport_for(answer(404), FakeClock())

    response = asyncio.run(transport.get(URL, interval=0.2, allow={404}))

    assert response.status_code == 404


def test_an_unexpected_status_fails_without_retrying() -> None:
    """A 4xx the caller didn't allow fails at once, naming the endpoint and the status."""
    transport = transport_for(answer(400), FakeClock())

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0.2))

    assert caught.value.status == 400
    assert caught.value.attempts == 1
    assert str(caught.value) == f"GET {URL} failed: HTTP 400 after 1 attempt"


def recording(
    clock: FakeClock, *, takes: float = 0.0, status: int = 200
) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[float], list[str]]:
    """
    Make a handler that records when each request arrived and which ``id`` parameter it had.

    :param clock: The clock the arrival times are read from.
    :param takes: How long each answer takes, in seconds of *clock*.
    :param status: The HTTP status of every answer.
    :return: The handler, the arrival times and the ``id`` parameters, in arrival order.
    """
    arrivals: list[float] = []
    ids: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        arrivals.append(clock.now)
        ids.append(request.url.params.get("id", ""))
        clock.now += takes
        return httpx2.Response(status)

    return handler, arrivals, ids


def test_the_first_request_to_a_host_does_not_wait() -> None:
    """Nothing came before the first request to a host, so it goes out at once."""
    clock = FakeClock()
    transport = transport_for(answer(200), clock)

    asyncio.run(transport.get(URL, interval=0.2))

    assert not clock.sleeps


def test_a_second_request_waits_the_interval_after_the_first_ended() -> None:
    """The interval runs from when the previous answer arrived, not from when it was asked."""
    clock = FakeClock()
    handler, arrivals, _ = recording(clock, takes=0.5)
    transport = transport_for(handler, clock)

    async def two() -> None:
        await transport.get(URL, interval=0.2)
        await transport.get(URL, interval=0.2)

    asyncio.run(two())

    assert arrivals == pytest.approx([0.0, 0.7])


def test_each_call_uses_its_own_interval() -> None:
    """Two endpoints on one host keep their own pacing, as the histogram and appdetails do."""
    clock = FakeClock()
    handler, arrivals, _ = recording(clock)
    transport = transport_for(handler, clock)

    async def two() -> None:
        await transport.get(STORE_URL, interval=1.5)
        await transport.get(STORE_URL, interval=1.0)

    asyncio.run(two())

    assert arrivals == pytest.approx([0.0, 1.0])


def test_different_hosts_do_not_wait_for_each_other() -> None:
    """Pacing is per host: a request to the store doesn't wait for one to the Web API."""
    clock = FakeClock()
    transport = transport_for(answer(200), clock)

    async def two() -> None:
        await transport.get(URL, interval=10)
        await transport.get(STORE_URL, interval=10)

    asyncio.run(two())

    assert not clock.sleeps


def test_concurrent_calls_to_one_host_run_one_at_a_time_in_call_order() -> None:
    """Calls made at once to one host go out one by one, paced, in the order they were made."""
    clock = FakeClock()
    handler, arrivals, ids = recording(clock, takes=0.5)
    transport = transport_for(handler, clock)

    async def three() -> None:
        await asyncio.gather(
            *(transport.get(URL, interval=0.2, params={"id": str(n)}) for n in (1, 2, 3))
        )

    asyncio.run(three())

    assert ids == ["1", "2", "3"]
    assert arrivals == pytest.approx([0.0, 0.7, 1.4])


def test_a_redirect_is_a_failure_and_is_not_followed() -> None:
    """A retired endpoint's redirect fails instead of fetching the page it points to."""
    calls: list[httpx2.URL] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url)
        return httpx2.Response(302, headers={"Location": "https://store.steampowered.com/"})

    transport = transport_for(handler, FakeClock())

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.status == 302
    assert len(calls) == 1


def test_a_client_that_follows_redirects_doesnt_through_the_transport() -> None:
    """A client passed in set to follow redirects still fails one, asking its target nothing."""
    calls: list[httpx2.URL] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url)
        if request.url.host == "store.steampowered.com":
            return httpx2.Response(200)
        return httpx2.Response(302, headers={"Location": STORE_URL})

    clock = FakeClock()
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler), follow_redirects=True)
    transport = Transport(client, clock=clock, sleep=clock.sleep)

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.status == 302
    assert calls == [httpx2.URL(URL)]


def test_endpoint_of_keeps_a_port_and_ipv6_brackets() -> None:
    """An endpoint keeps a non-default port and an IPv6 host's brackets, and drops user info."""
    assert endpoint_of(httpx2.URL("http://u:p@[::1]:8080/x?k=v")) == "http://[::1]:8080/x"


def throttled(retry_after: str) -> httpx2.Response:
    """
    Build a 429 answer carrying *retry_after*.

    :param retry_after: The ``Retry-After`` header's value.
    :return: The answer.
    """
    return httpx2.Response(429, headers={"Retry-After": retry_after})


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_a_retryable_status_is_retried(status: int) -> None:
    """Throttling and server errors are retried after the first backoff of ten seconds."""
    clock = FakeClock()
    transport = transport_for(answers([status, 200]), clock)

    response = asyncio.run(transport.get(URL, interval=0))

    assert response.status_code == 200
    assert clock.sleeps == [10.0]


def test_the_backoff_doubles_up_to_two_minutes() -> None:
    """Five retries wait 10, 20, 40, 80 and 120 seconds, then the request fails."""
    clock = FakeClock()
    transport = transport_for(answers([503]), clock)

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.attempts == 6
    assert str(caught.value) == f"GET {URL} failed: HTTP 503 after 6 attempts"
    assert clock.sleeps == [10.0, 20.0, 40.0, 80.0, 120.0]


def test_a_transport_told_fewer_retries_gives_up_sooner() -> None:
    """With one retry, as where a person waits, the second failure is the last."""
    clock = FakeClock()
    transport = transport_for(answers([503]), clock)
    transport.retries = 1

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.attempts == 2
    assert clock.sleeps == [10.0]


def test_a_post_told_not_to_retry_is_sent_once() -> None:
    """Asked again, it could do twice what nothing undoes; the next request is retried as ever."""
    clock = FakeClock()
    transport = transport_for(answers([503]), clock)

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.post(URL, interval=0, retry=False))

    assert caught.value.attempts == 1
    assert not clock.sleeps


def test_a_post_is_sent_again_for_the_statuses_named() -> None:
    """A status that says nothing was done is safe to retry, though others may hide a write."""
    handler, requests = recorder(status=529)
    steps = answers([529, 200])

    def answered(request: httpx2.Request) -> httpx2.Response:
        handler(request)
        return steps(request)

    transport = transport_for(answered, FakeClock())

    response = asyncio.run(transport.post(URL, interval=0, content="{}", retry={429, 529}))

    assert response.status_code == 200
    assert [request.content for request in requests] == [b"{}", b"{}"]


@pytest.mark.parametrize("step", [503, httpx2.ReadTimeout], ids=["503", "no answer"])
def test_a_post_isnt_sent_again_for_any_other_failure(step: Step) -> None:
    """Any other failure, or no answer at all, can come after the write was done."""
    clock = FakeClock()
    transport = transport_for(answers([step, 200]), clock)

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.post(URL, interval=0, retry={429, 529}))

    assert caught.value.attempts == 1
    assert caught.value.status == (503 if step == 503 else None)
    assert not clock.sleeps


def test_patch_sends_its_body_and_is_retried() -> None:
    """A PATCH sends a text body with its headers, again after a 503 as a GET is."""
    handler, requests = recorder(status=200)
    steps = answers([503, 200])

    def answered(request: httpx2.Request) -> httpx2.Response:
        handler(request)
        return steps(request)

    transport = transport_for(answered, FakeClock())
    headers = {"Content-Type": "application/json"}

    asyncio.run(transport.patch(URL, interval=0, content='{"a": 1}', headers=headers))

    assert [request.method for request in requests] == ["PATCH", "PATCH"]
    assert {request.content for request in requests} == {b'{"a": 1}'}
    assert {request.headers["content-type"] for request in requests} == {"application/json"}


def test_patch_fails_an_answer_its_check_refuses() -> None:
    """A 2xx PATCH answer the caller can't read, such as a proxy's page, is a failed request."""
    transport = transport_for(answers([httpx2.Response(200, text="<html>")]), FakeClock())

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.patch(URL, interval=0, content="{}", check=lambda _: "not JSON"))

    assert caught.value.reason == "HTTP 200, not JSON"


def test_retry_after_seconds_replace_the_backoff() -> None:
    """A Retry-After in seconds is the wait, instead of the backoff."""
    clock = FakeClock()
    transport = transport_for(answers([throttled("7"), 200]), clock)

    asyncio.run(transport.get(URL, interval=0))

    assert clock.sleeps == [7.0]


@pytest.mark.parametrize(
    "value",
    ["Wed, 21 Oct 2015 07:28:00 GMT", "Wed, 21 Oct 2015 07:28:00 -0000"],
    ids=["GMT", "no zone"],
)
def test_a_past_retry_after_date_retries_at_once(value: str) -> None:
    """A Retry-After date already past, with or without a time zone, means: go again now."""
    clock = FakeClock()
    transport = transport_for(answers([throttled(value), 200]), clock)

    asyncio.run(transport.get(URL, interval=0))

    assert clock.sleeps == [0.0]


def test_retry_after_as_a_date_counts_from_the_answers_date() -> None:
    """A Retry-After date counts from the answer's own Date, whatever this machine's clock says."""
    clock = FakeClock()
    late = httpx2.Response(
        429,
        headers={
            "Date": "Wed, 21 Oct 2015 07:28:00 GMT",
            "Retry-After": "Wed, 21 Oct 2015 07:28:30 GMT",
        },
    )
    transport = transport_for(answers([late, 200]), clock)

    asyncio.run(transport.get(URL, interval=0))

    assert clock.sleeps == [30.0]


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("301", "HTTP 429, Retry-After 301 s"),
        ("Fri, 01 Jan 2100 00:00:00 GMT", "HTTP 429, Retry-After "),
    ],
)
def test_a_retry_after_over_five_minutes_stops_the_host_at_once(value: str, reason: str) -> None:
    """A server asking for a long pause gets it: the step stops now, sending nothing more."""
    clock = FakeClock()
    calls: list[httpx2.URL] = []
    throttle = answers([throttled(value), 200])

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url)
        return throttle(request)

    transport = transport_for(handler, clock)

    with pytest.raises(FailureStreakError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.reason.startswith(reason)
    assert caught.value.count == 1
    assert isinstance(caught.value.__cause__, ThrottledError)
    assert caught.value.__cause__.attempts == 1
    assert len(calls) == 1
    assert not clock.sleeps


def test_a_caller_that_waits_out_a_429_keeps_its_host() -> None:
    """A caller that waits out the server gets each long 429; the host is never stopped."""
    calls: list[httpx2.URL] = []
    throttle = answers([*[throttled("3000")] * 11, 200])

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url)
        return throttle(request)

    transport = transport_for(handler, FakeClock())

    async def ask() -> httpx2.Response:
        for _ in range(11):
            with pytest.raises(ThrottledError) as caught:
                await transport.get(URL, interval=0, waits_out=True)
            assert caught.value.refused_wait == 3000
        assert len(calls) == 11
        return await transport.get(URL, interval=0)

    assert asyncio.run(ask()).status_code == 200


def test_a_retry_after_of_exactly_five_minutes_is_waited() -> None:
    """Five minutes is the longest wait the transport honours."""
    clock = FakeClock()
    transport = transport_for(answers([throttled("300"), 200]), clock)

    asyncio.run(transport.get(URL, interval=0))

    assert clock.sleeps == [300.0]


@pytest.mark.parametrize("value", ["soon", "-5", ""])
def test_a_malformed_retry_after_falls_back_to_the_backoff(value: str) -> None:
    """A Retry-After that is neither seconds nor a date is ignored."""
    clock = FakeClock()
    transport = transport_for(answers([throttled(value), 200]), clock)

    asyncio.run(transport.get(URL, interval=0))

    assert clock.sleeps == [10.0]


@pytest.mark.parametrize(
    "error", [httpx2.ConnectError, httpx2.ReadTimeout, httpx2.RemoteProtocolError]
)
def test_a_network_error_is_retried(error: type[httpx2.RequestError]) -> None:
    """A refused connection, a timeout or a dropped connection is retried."""
    transport = transport_for(answers([error, 200]), FakeClock())

    response = asyncio.run(transport.get(URL, interval=0))

    assert response.status_code == 200


def test_a_network_error_that_never_clears_fails_naming_its_type() -> None:
    """When the network never answers, the failure has no status and names the error's type."""
    transport = transport_for(answers([httpx2.ConnectError]), FakeClock())

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.status is None
    assert caught.value.reason == "ConnectError"
    assert caught.value.attempts == 6


def test_another_httpx2_error_fails_at_once() -> None:
    """An error that a retry can't fix, such as an unsupported protocol, isn't retried."""
    clock = FakeClock()
    transport = transport_for(answers([httpx2.UnsupportedProtocol]), clock)

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0))

    assert caught.value.attempts == 1
    assert not clock.sleeps


async def fail(transport: Transport, url: str, times: int) -> None:
    """
    Make *times* requests that each fail with a plain :class:`RequestFailedError`.

    :param transport: A transport whose handler answers *url* with a failure.
    :param url: The URL to request.
    :param times: How many failing requests to make.
    """
    for _ in range(times):
        with pytest.raises(RequestFailedError):
            await transport.get(url, interval=0)


def test_the_tenth_failure_in_a_row_stops() -> None:
    """Ten failures in a row on a host stop the step, with the last failure as the cause."""
    transport = transport_for(answers([400]), FakeClock())

    async def ten() -> None:
        await fail(transport, URL, 9)
        await transport.get(URL, interval=0)

    with pytest.raises(FailureStreakError) as caught:
        asyncio.run(ten())

    assert (caught.value.host, caught.value.count) == ("api.steampowered.com", 10)
    assert str(caught.value) == (
        "stopping requests to api.steampowered.com: HTTP 400 (10 failed requests in a row)"
    )
    assert isinstance(caught.value.__cause__, RequestFailedError)


def test_a_success_resets_the_count() -> None:
    """A success between two runs of nine failures means neither run is ten in a row."""
    transport = transport_for(answers([*[400] * 9, 200, 400]), FakeClock())

    async def nineteen() -> None:
        await fail(transport, URL, 9)
        await transport.get(URL, interval=0)
        await fail(transport, URL, 9)

    asyncio.run(nineteen())


def test_failures_on_another_host_do_not_count() -> None:
    """A run of failures on one host doesn't count against another."""
    transport = transport_for(answers([400]), FakeClock())

    async def eighteen() -> None:
        await fail(transport, URL, 9)
        await fail(transport, STORE_URL, 9)

    asyncio.run(eighteen())


def test_a_stopped_host_is_refused_without_a_request() -> None:
    """After a stop, nothing more goes to that host: its next request fails at once, unsent."""
    handler, requests = recorder(status=400)
    transport = transport_for(handler, FakeClock())

    async def eleven() -> None:
        await fail(transport, URL, 9)
        with pytest.raises(FailureStreakError):
            await transport.get(URL, interval=0)
        await transport.get(URL, interval=0)

    with pytest.raises(FailureStreakError) as caught:
        asyncio.run(eleven())

    assert (caught.value.host, caught.value.count) == ("api.steampowered.com", 10)
    assert len(requests) == 10


def unreachable(
    *, answering: str = "", status: int = 500
) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[str]]:
    """
    Make a handler for a network where no host answers, but perhaps one.

    :param answering: The one host that answers; none when empty.
    :param status: The status of its every answer.
    :return: The handler, and the host of each request it received, in order.
    """
    hosts: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hosts.append(request.url.host)
        if request.url.host == answering:
            return httpx2.Response(status)
        message = "a simulated network error"
        raise httpx2.ConnectError(message, request=request)

    return handler, hosts


def test_requests_no_host_answers_stop_every_host() -> None:
    """Three requests in a row that got no answer, whatever their hosts, stop every host."""
    handler, hosts = unreachable()
    transport = transport_for(handler, FakeClock())

    async def four() -> FailureStreakError:
        for url in (URL, STORE_URL):
            with pytest.raises(RequestFailedError):
                await transport.get(url, interval=0)
        with pytest.raises(FailureStreakError):
            await transport.get("https://steamcommunity.com/id/x", interval=0)
        with pytest.raises(FailureStreakError) as caught:
            await transport.get("https://api.augmentedsteam.com/app/620", interval=0)
        return caught.value

    stop = asyncio.run(four())

    assert (stop.host, stop.count) == ("every host", 3)
    assert (
        str(stop) == "stopping requests to every host: ConnectError (3 failed requests in a row)"
    )
    assert "api.augmentedsteam.com" not in hosts
    assert len(hosts) == 18  # three requests of six attempts


def test_one_host_that_never_answers_stops_only_itself() -> None:
    """Three requests in a row one host never answers stop it; a host that answers goes on."""
    handler, hosts = unreachable(answering="api.steampowered.com")
    transport = transport_for(handler, FakeClock())

    async def four() -> FailureStreakError:
        await fail(transport, STORE_URL, 2)
        with pytest.raises(FailureStreakError) as caught:
            await transport.get(STORE_URL, interval=0)
        with pytest.raises(RequestFailedError, match="HTTP 500"):
            await transport.get(URL, interval=0)
        return caught.value

    stop = asyncio.run(four())

    assert (stop.host, stop.count) == ("store.steampowered.com", 3)
    assert hosts.count("api.steampowered.com") == 6


def test_a_success_resets_the_unanswered_streak() -> None:
    """A success from any host ends a run of requests that got no answer."""
    handler, _ = unreachable(answering="api.steampowered.com", status=200)
    transport = transport_for(handler, FakeClock())
    community = "https://steamcommunity.com/id/x"

    async def five() -> None:
        await fail(transport, STORE_URL, 1)
        await fail(transport, community, 1)
        await transport.get(URL, interval=0)
        await fail(transport, STORE_URL, 1)
        await fail(transport, community, 1)

    asyncio.run(five())


def test_an_answer_from_any_host_resets_the_unanswered_streak() -> None:
    """A host that answers, even with a 500, shows the network works: the count starts over."""
    handler, _ = unreachable(answering="store.steampowered.com")
    transport = transport_for(handler, FakeClock())

    async def five() -> None:
        await fail(transport, URL, 2)
        await fail(transport, STORE_URL, 1)
        await fail(transport, URL, 2)

    asyncio.run(five())


AUGMENTED_URL = "https://api.augmentedsteam.com/app/620"
"""An endpoint on Augmented Steam's host."""
COMMUNITY_URL = "https://steamcommunity.com/id/x"
"""A page on the community's host."""


@pytest.mark.parametrize("status", [503, None], ids=["retried", "not-retried"])
def test_a_request_in_flight_when_every_host_stops_tells_the_same_stop(status: int | None) -> None:
    """A request in flight when every host stops sleeps and asks no more, telling the stop."""
    unanswered, hosts = unreachable()
    sent, every_host = asyncio.Event(), asyncio.Event()

    async def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.host != "api.augmentedsteam.com":
            return unanswered(request)
        hosts.append(request.url.host)
        sent.set()
        await every_host.wait()
        if status is not None:
            return httpx2.Response(status)
        message = "a simulated decoding error"
        raise httpx2.DecodingError(message, request=request)

    clock = FakeClock()
    transport = transport_for(handler, clock)

    async def stop_while_in_flight() -> tuple[FailureStreakError, list[float]]:
        in_flight = asyncio.create_task(transport.get(AUGMENTED_URL, interval=0))
        await sent.wait()
        await fail(transport, URL, 1)
        await fail(transport, STORE_URL, 1)
        with pytest.raises(FailureStreakError):
            await transport.get(COMMUNITY_URL, interval=0)
        slept = len(clock.sleeps)
        every_host.set()
        with pytest.raises(FailureStreakError) as caught:
            await in_flight
        return caught.value, clock.sleeps[slept:]

    stop, waits = asyncio.run(stop_while_in_flight())

    assert (stop.host, stop.count, waits) == ("every host", 3, [])
    assert hosts.count("api.augmentedsteam.com") == 1


class GatedClock(FakeClock):
    """A clock whose sleeps end only once the test opens its gate."""

    def __init__(self) -> None:
        """Start at time 0 with the gate shut."""
        super().__init__()
        self.asleep: asyncio.Event = asyncio.Event()
        """Set once the transport has started sleeping."""
        self.gate: asyncio.Event = asyncio.Event()
        """Set by the test to let each sleep end."""

    @override
    async def sleep(self, seconds: float) -> None:
        """
        Signal :attr:`asleep`, wait for :attr:`gate`, then record the sleep.

        :param seconds: How long the transport asked to sleep.
        """
        self.asleep.set()
        await self.gate.wait()
        await super().sleep(seconds)


def test_a_request_pacing_when_every_host_stops_sends_nothing() -> None:
    """A request waiting out its pace when every host stops sends nothing, and tells the stop."""
    hosts: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.augmentedsteam.com":
            return httpx2.Response(200)
        message = "a simulated decoding error"
        raise httpx2.DecodingError(message, request=request)

    clock = GatedClock()
    transport = transport_for(handler, clock)

    async def stop_while_pacing() -> FailureStreakError:
        await transport.get(AUGMENTED_URL, interval=0)
        pacing = asyncio.create_task(transport.get(AUGMENTED_URL, interval=18))
        await clock.asleep.wait()
        await fail(transport, URL, 1)
        await fail(transport, STORE_URL, 1)
        with pytest.raises(FailureStreakError):
            await transport.get(COMMUNITY_URL, interval=0)
        clock.gate.set()
        with pytest.raises(FailureStreakError) as caught:
            await pacing
        return caught.value

    stop = asyncio.run(stop_while_pacing())

    assert (stop.host, hosts.count("api.augmentedsteam.com")) == ("every host", 1)


def test_a_throttle_waited_out_resets_the_unanswered_streak() -> None:
    """A long pause the caller waits out is an answer: the run of requests without one restarts."""
    unanswered, _ = unreachable()

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "api.augmentedsteam.com":
            return httpx2.Response(429, headers={"Retry-After": "3000"})
        return unanswered(request)

    transport = transport_for(handler, FakeClock())

    async def five() -> None:
        await fail(transport, STORE_URL, 1)
        await fail(transport, COMMUNITY_URL, 1)
        with pytest.raises(ThrottledError):
            await transport.get(AUGMENTED_URL, interval=0, waits_out=True)
        await fail(transport, STORE_URL, 1)
        await fail(transport, COMMUNITY_URL, 1)

    asyncio.run(five())


class StuckClock(FakeClock):
    """A clock whose sleeps never end, so a call can be cancelled while it waits."""

    def __init__(self) -> None:
        """Start at time 0 with nobody asleep."""
        super().__init__()
        self.asleep: asyncio.Event = asyncio.Event()
        """Set once the transport has started sleeping."""

    @override
    async def sleep(self, seconds: float) -> None:
        """
        Record the sleep, signal :attr:`asleep`, and wait forever.

        :param seconds: How long the transport asked to sleep.
        """
        self.sleeps.append(seconds)
        self.asleep.set()
        await asyncio.Event().wait()


@pytest.mark.parametrize(
    ("steps", "warm_up", "interval"),
    [([503, 400], False, 0.0), ([200, 400], True, 5.0)],
    ids=["retry wait", "pacing wait"],
)
def test_cancelling_a_waiting_call_releases_the_host(
    steps: Sequence[Step], *, warm_up: bool, interval: float
) -> None:
    """A call cancelled while it waits frees the host, and isn't counted as a failure."""
    clock = StuckClock()
    transport = transport_for(answers(steps), clock)

    async def cancel_then_fail() -> int:
        if warm_up:
            await transport.get(URL, interval=0)
        waiting = asyncio.create_task(transport.get(URL, interval=interval))
        await clock.asleep.wait()
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        # Nine failures, not ten: the cancelled call must not have counted as one.
        for _ in range(9):
            with pytest.raises(RequestFailedError):
                await asyncio.wait_for(transport.get(URL, interval=0), timeout=1)
        with pytest.raises(FailureStreakError) as caught:
            await asyncio.wait_for(transport.get(URL, interval=0), timeout=1)
        return caught.value.count

    assert asyncio.run(cancel_then_fail()) == 10


SECRETS: Final = st.text(
    alphabet=string.ascii_letters + string.digits + string.punctuation, min_size=16
).map(lambda text: f"secret-{text}")
"""
Stand-ins for a token, key or cookie, which no message can contain by chance.

The prefix matters: hypothesis seeds text with the string literals of the imported source
modules, so an unprefixed secret can be ``api.steampowered.com``, which every message names.
"""


def forms(secret: str) -> set[str]:
    """
    List the ways *secret* could appear in a URL or a message.

    :param secret: The secret.
    :return: The secret as it is and percent-encoded both ways.
    """
    return {secret, quote(secret), quote_plus(secret)}


class ListHandler(logging.Handler):
    """Keeps every formatted log record it receives."""

    def __init__(self) -> None:
        """Receive records of every level."""
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []
        """The formatted records, in order."""

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """
        Keep the formatted *record*.

        :param record: A record logged anywhere in the process.
        """
        self.lines.append(self.format(record))


def everything_shown(
    request: Coroutine[object, object, object],
    *,
    caught: tuple[type[Exception], ...] = (FetchError,),
) -> str:
    """
    Run *request* and gather every text a user could see: the log, and the error it raised.

    :param request: A request to the transport; it may raise one of *caught*.
    :param caught: The errors a user sees as a message.
    :return: Every log line at any level, then the error's message, repr and traceback.
    """
    handler = ListHandler()
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    shown: list[str] = []
    try:
        asyncio.run(request)
    except caught as error:
        shown += [str(error), repr(error), "".join(traceback.format_exception(error))]
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    return "\n".join([*handler.lines, *shown])


def test_creating_a_transport_silences_the_loggers_that_show_urls_and_headers() -> None:
    """A transport turns off the URLs httpx2 logs at INFO and httpcore2's headers at DEBUG."""
    # MockTransport never reaches httpcore2, so its loggers are checked directly.
    names = (
        "httpx2",
        "httpcore2.connection",
        "httpcore2.http11",
        "httpcore2.http2",
        "httpcore2.proxy",
        "httpcore2.socks",
    )
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.DEBUG)
    for name in ("httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.NOTSET)
    try:
        transport_for(answer(200), FakeClock())

        assert not [name for name in names if logging.getLogger(name).isEnabledFor(logging.INFO)]
    finally:
        root.setLevel(level)


@settings(deadline=None)
@given(secret=SECRETS)
def test_a_failure_never_shows_the_query_string(secret: str) -> None:
    """A failed request's message, traceback and log hold no part of its query string."""
    transport = transport_for(answers([400]), FakeClock())

    shown = everything_shown(transport.get(URL, interval=0, params={"key": secret, secret: "x"}))

    assert "HTTP 400" in shown
    assert not any(form in shown for form in forms(secret))


@settings(deadline=None)
@given(secret=SECRETS)
def test_retries_and_successes_never_log_the_query_string(secret: str) -> None:
    """Retrying and then succeeding logs the endpoint, never its query string."""
    transport = transport_for(answers([503, 200]), FakeClock())

    shown = everything_shown(transport.get(URL, interval=0, params={"key": secret}))

    assert "retrying" in shown
    assert not any(form in shown for form in forms(secret))


@settings(deadline=None)
@given(secret=SECRETS)
def test_a_failure_streak_never_shows_the_query_string(secret: str) -> None:
    """Stopping after ten failures shows neither the query string nor the failures' URLs."""
    transport = transport_for(answers([400]), FakeClock())

    async def ten() -> None:
        for _ in range(9):
            with pytest.raises(RequestFailedError):
                await transport.get(URL, interval=0, params={"key": secret})
        await transport.get(URL, interval=0, params={"key": secret})

    shown = everything_shown(ten())

    assert "in a row" in shown
    assert not any(form in shown for form in forms(secret))


@settings(deadline=None)
@given(secret=SECRETS)
def test_secrets_outside_the_query_string_never_show(secret: str) -> None:
    """A login cookie, a cookie Steam sets and an answer echoing the request never show."""

    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            500,
            headers={"Set-Cookie": f"sessionid={secret}"},
            content=f'{{"echo": "{secret}"}}'.encode(),
        )

    clock = FakeClock()
    client = httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), cookies={"steamLoginSecure": secret}
    )
    transport = Transport(client, clock=clock, sleep=clock.sleep)

    shown = everything_shown(transport.get(URL, interval=0))

    assert "HTTP 500 after 6 attempts" in shown
    assert not any(form in shown for form in forms(secret))


@settings(deadline=None)
@given(secret=SECRETS)
def test_no_secret_in_a_failed_post_or_its_logs(secret: str) -> None:
    """A POST's token, form body and cookie never show in its log, message or traceback."""
    transport = transport_for(answers([500]), FakeClock())

    shown = everything_shown(
        transport.post(
            URL,
            interval=0,
            params={"access_token": secret},
            data={"input_json": secret},
            headers={"Cookie": f"steamLoginSecure={secret}"},
        )
    )

    assert f"POST {URL} failed: HTTP 500 after 6 attempts" in shown
    assert not any(form in shown for form in forms(secret))


def has_store_items(response: httpx2.Response) -> str | None:
    """
    Reject an answer without ``store_items``, as the store endpoints do.

    :param response: A 2xx answer.
    :return: ``None`` when the answer holds items, else why not.
    """
    return None if "store_items" in response.json()["response"] else "no store_items"


def test_a_failed_check_is_retried() -> None:
    """A 200 the caller rejects is retried after the backoff, like a server error."""
    clock = FakeClock()
    empty = httpx2.Response(200, json={"response": {}})
    full = httpx2.Response(200, json={"response": {"store_items": []}})
    transport = transport_for(answers([empty, full]), clock)

    response = asyncio.run(transport.get(URL, interval=0, check=has_store_items))

    assert response.json()["response"] == {"store_items": []}
    assert clock.sleeps == [10.0]


def test_a_check_that_never_passes_fails_naming_its_reason() -> None:
    """When every answer is rejected, the failure names the status and the check's reason."""
    transport = transport_for(answers([httpx2.Response(200, json={"response": {}})]), FakeClock())

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.get(URL, interval=0, check=has_store_items))

    assert caught.value.reason == "HTTP 200, no store_items"
    assert caught.value.attempts == 6


def test_make_client_identifies_the_application() -> None:
    """The real client names the application, waits two minutes at most, and never redirects."""
    client = make_client()

    assert client.headers["User-Agent"].startswith("steam-manager/")
    assert client.timeout.read == 120.0
    assert client.follow_redirects is False
    asyncio.run(client.aclose())


def test_make_client_keeps_no_cookie() -> None:
    """A cookie Steam sets, such as a renewed login, is never sent with a later request."""
    client = make_client()
    request = httpx2.Request("GET", "https://store.steampowered.com/dynamicstore/userdata/")
    response = httpx2.Response(
        200, headers={"Set-Cookie": "steamLoginSecure=secret-renewed; Path=/"}, request=request
    )

    client.cookies.extract_cookies(response)

    assert not client.cookies
    asyncio.run(client.aclose())


@contextlib.asynccontextmanager
async def serving(
    handler: Callable[[ServerConnection], Coroutine[None, None, None]],
    *,
    refuse: HTTPStatus | None = None,
    location: str = "",
    tls: ssl.SSLContext | None = None,
) -> AsyncGenerator[str]:
    """
    Serve WebSockets on this computer.

    :param handler: Talks to each client that connects.
    :param refuse: The status that refuses every handshake, or ``None`` to accept them.
    :param location: Where a refusal sends the client instead.
    :param tls: What it proves its name with, or ``None`` to serve in the clear.
    :yield: The server's URL.
    """

    def respond(connection: ServerConnection, _request: Request) -> Response | None:
        if refuse is None:
            return None
        response = connection.respond(refuse, "")
        response.headers["Location"] = location
        return response

    async with serve(
        handler, "127.0.0.1", 0, process_request=respond, max_size=None, ssl=tls
    ) as server:
        (listening,) = server.sockets
        port = listening.getsockname()[1]
        yield f"{'ws' if tls is None else 'wss'}://127.0.0.1:{port}/cmsocket/"


async def echo(connection: ServerConnection) -> None:
    """
    Send every message back.

    :param connection: The client.
    """
    async for message in connection:
        await connection.send(message)


async def connected(url: str) -> Socket:
    """
    Open a socket as the application does, with the transport's own way of reaching a server.

    :param url: The server's URL.
    :return: The socket.
    """
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer(200)))
    return await Transport(client).dial(url)


async def echoed(message: bytes, tls: ssl.SSLContext | None = None) -> bytes:
    """
    Send a message to a server that sends it back, over a socket the transport opens.

    :param message: The message.
    :param tls: What the server proves its name with, or ``None`` to serve in the clear.
    :return: What came back.
    """
    async with serving(echo, tls=tls) as url:
        socket = await connected(url)
        await socket.send(message)
        received = await socket.recv(decode=False)
        await socket.close()
    return received


def test_a_socket_carries_bytes_both_ways() -> None:
    """What goes into a socket arrives, and what the server sends comes out, byte for byte."""
    assert asyncio.run(echoed(b"\x00\xff hello")) == b"\x00\xff hello"


def test_a_large_message_arrives() -> None:
    """A message over a megabyte arrives, as the ones that follow a big account's logon do."""
    message = b"x" * (2 * 1024 * 1024)

    assert asyncio.run(echoed(message)) == message


def test_a_socket_sends_no_pings() -> None:
    """Steam's client servers have a heartbeat of their own, so websockets' own pings are off."""

    async def interval() -> float | None:
        async with serving(echo) as url:
            socket = await connected(url)
            await socket.close()
        assert isinstance(socket, ClientConnection)
        return socket.ping_interval

    assert asyncio.run(interval()) is None


def test_the_handshake_names_no_client() -> None:
    """A handshake says neither which library nor which application opens the socket."""
    seen: list[dict[str, str]] = []

    async def handler(connection: ServerConnection) -> None:
        await asyncio.sleep(0)
        assert connection.request is not None
        seen.append({name.lower(): value for name, value in connection.request.headers.items()})

    async def opened() -> None:
        async with serving(handler) as url:
            socket = await connected(url)
            await socket.close()

    asyncio.run(opened())

    assert seen[0].keys() == {
        "host",
        "upgrade",
        "connection",
        "sec-websocket-key",
        "sec-websocket-version",
    }


def test_a_refused_handshake_fails_naming_the_endpoint() -> None:
    """A server that answers the handshake with an error fails like a request with no answer."""

    async def refused() -> str:
        async with serving(echo, refuse=HTTPStatus.SERVICE_UNAVAILABLE) as url:
            with pytest.raises(RequestFailedError) as caught:
                await connected(url)
        assert caught.value.status is None
        return str(caught.value).replace(url, "<url>")

    assert asyncio.run(refused()) == "CONNECT <url> failed: InvalidStatus after 1 attempt"


def test_a_socket_never_follows_a_redirect() -> None:
    """A handshake answered with a redirect fails: a token goes to the server asked, or nowhere."""
    reached: list[ServerConnection] = []

    async def elsewhere(connection: ServerConnection) -> None:
        await asyncio.sleep(0)
        reached.append(connection)

    async def redirected() -> str:
        async with (
            serving(elsewhere) as other,
            serving(echo, refuse=HTTPStatus.FOUND, location=other) as url,
        ):
            with pytest.raises(RequestFailedError) as caught:
                await connected(url)
        return caught.value.reason

    assert asyncio.run(redirected()) == "InvalidStatus"
    assert not reached


@pytest.mark.parametrize(
    ("variable", "scheme"),
    [("HTTPS_PROXY", "http://"), ("HTTPS_PROXY", ""), ("ALL_PROXY", "http://")],
)
def test_a_socket_takes_the_proxy_https_requests_take(
    monkeypatch: pytest.MonkeyPatch, variable: str, scheme: str
) -> None:
    """A socket goes through the proxy an HTTPS request does, though the system has a SOCKS one."""
    asked: list[bytes] = []

    async def refuse(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        asked.append((await reader.readuntil(b"\r\n\r\n")).partition(b"\r\n")[0])
        writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    async def dialled() -> str:
        async with await asyncio.start_server(refuse, "127.0.0.1", 0) as proxy:
            port = proxy.sockets[0].getsockname()[1]
            monkeypatch.setenv("SOCKS_PROXY", "http://127.0.0.1:1")
            monkeypatch.setenv(variable, f"{scheme}127.0.0.1:{port}")
            with pytest.raises(RequestFailedError) as caught:
                await connected("wss://cm.example:27020/cmsocket/")
        return caught.value.reason

    assert asyncio.run(dialled()) == "InvalidProxyStatus"
    assert asked == [b"CONNECT cm.example:27020 HTTP/1.1"]


def test_a_socket_to_a_host_left_out_of_the_proxy_goes_straight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host the user keeps off the proxy is reached without it."""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")

    assert asyncio.run(echoed(b"hello")) == b"hello"


def self_signed(folder: Path) -> Path:
    """
    Make a certificate for this computer's address that nothing trusts yet.

    :param folder: Where to write it.
    :return: The file, which holds its key too.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "a client server")])
    address = x509.SubjectAlternativeName([x509.IPAddress(IPv4Address("127.0.0.1"))])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder(name, name, key.public_key(), x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(address, critical=False)
        .sign(key, hashes.SHA256())
    )
    written = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    file = folder / "server.pem"
    file.write_bytes(written + certificate.public_bytes(serialization.Encoding.PEM))
    return file


def test_a_socket_trusts_what_https_requests_trust(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A secure socket takes the certificates an HTTPS request takes, and no other."""
    file = self_signed(tmp_path)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(file)

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(echoed(b"hello", server))
    trusting = ssl.create_default_context(cafile=file)
    monkeypatch.setattr(httpx2, "create_ssl_context", lambda: trusting)

    assert caught.value.reason == "SSLCertVerificationError"
    assert asyncio.run(echoed(b"hello", server)) == b"hello"


def test_a_socket_that_cannot_open_never_shows_the_query_string() -> None:
    """Neither the error nor its traceback holds the URL's query string or the network's words."""

    async def dial(url: str) -> Never:
        await asyncio.sleep(0)
        message = f"can't reach {url}"
        raise OSError(message)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer(200)))
    transport = Transport(client, dial=dial)
    query = "?token=secret-1"

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(transport.dial(f"wss://cm.example:27020/cmsocket/{query}"))

    shown = "".join(traceback.format_exception(caught.value))
    assert str(caught.value) == (
        "CONNECT wss://cm.example:27020/cmsocket/ failed: OSError after 1 attempt"
    )
    assert query not in shown
    assert "OSError: can't reach" not in shown


def test_what_a_socket_carries_is_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    """With every logger wide open, no line holds what went through a socket."""
    caplog.set_level(logging.DEBUG)

    asyncio.run(echoed(b"secret-frame"))

    assert "secret-frame" not in caplog.text


def test_paced_blocks_leave_the_interval_between_them() -> None:
    """A paced block starts once its interval has passed since the last one by its name ended."""
    clock = FakeClock()
    transport = transport_for(answer(200), clock)
    begun: list[float] = []

    async def blocks() -> None:
        for name, interval in (("servers", 5.0), ("servers", 5.0), ("other", 5.0)):
            async with transport.paced(name, interval):
                begun.append(clock.now)
                clock.now += 2.0
        with contextlib.suppress(ValueError):
            async with transport.paced("servers", 1.0):
                raise ValueError
        async with transport.paced("servers", 1.0):
            begun.append(clock.now)

    asyncio.run(blocks())

    assert begun == pytest.approx([0.0, 7.0, 9.0, 12.0])
