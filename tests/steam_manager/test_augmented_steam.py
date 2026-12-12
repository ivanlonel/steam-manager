"""Tests for Augmented Steam's answers, against answers recorded from its server."""

import asyncio
import json
from pathlib import Path
from typing import Final

import httpx2
import pytest
from pydantic import ValidationError

from steam_manager.answers import Kind
from steam_manager.augmented_steam import (
    AUGMENTED_ALL_INTERVAL,
    AUGMENTED_STEAM,
    AugmentedAppAnswer,
    augmented_app,
)
from steam_manager.steam.models.base import unknown_fields
from steam_manager.transport import MAX_RETRIES, RequestFailedError, ThrottledError
from tests._fakes import FakeClock, recorder, transport_for

FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "augmented_steam"
"""The answers recorded from Augmented Steam's server."""


def test_augmented_app_asks_the_apps_page() -> None:
    """One request per app, to its page on the server; the answer keeps the text as it came."""
    body = (FIXTURES / "augmented_app-620.json").read_text(encoding="utf-8")
    handler, requests = recorder(text=body)

    answer = asyncio.run(augmented_app(transport_for(handler, FakeClock()), 620))

    assert [str(request.url) for request in requests] == [
        "https://api.augmentedsteam.com/app/620/v2"
    ]
    assert (answer.source, answer.kind, answer.key, answer.country) == (
        AUGMENTED_STEAM,
        Kind.AUGMENTED_APP,
        "620",
        "",
    )
    assert answer.body == body


def test_augmented_app_waits_out_the_servers_limit() -> None:
    """The server's hourly limit reaches the caller, who waits it out; the host isn't stopped."""

    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, headers={"Retry-After": "3338"})

    with pytest.raises(ThrottledError) as raised:
        asyncio.run(augmented_app(transport_for(handler, FakeClock()), 620))

    assert raised.value.refused_wait == 3338


def test_augmented_app_paces_as_asked() -> None:
    """A caller that asks every app leaves the interval it names between two requests."""
    handler, _requests = recorder(
        json=json.loads((FIXTURES / "augmented_app-620.json").read_bytes())
    )
    clock = FakeClock()
    transport = transport_for(handler, clock)

    async def ask_twice() -> None:
        for appid in (620, 400):
            await augmented_app(transport, appid, interval=AUGMENTED_ALL_INTERVAL)

    asyncio.run(ask_twice())

    assert clock.sleeps == [18.0]


def test_an_answer_that_isnt_json_is_refused() -> None:
    """An error page sent as a 200 is retried, then reported by its endpoint, never returned."""
    handler, requests = recorder(text="<html>")

    with pytest.raises(RequestFailedError) as raised:
        asyncio.run(augmented_app(transport_for(handler, FakeClock()), 620))

    assert "not JSON" in raised.value.reason
    assert len(requests) == MAX_RETRIES + 1


@pytest.mark.parametrize("name", ["620", "1091500", "unknown"])
def test_the_model_reads_every_field(name: str) -> None:
    """Every field the server sends, at any depth, is declared."""
    answer = AugmentedAppAnswer.model_validate_json(
        (FIXTURES / f"augmented_app-{name}.json").read_bytes()
    )

    assert unknown_fields(answer) == []


def test_the_model_reads_the_4k_grade() -> None:
    """The grade the server names ``4k``, which no Python name can be, is read."""
    answer = AugmentedAppAnswer.model_validate_json(
        (FIXTURES / "augmented_app-620.json").read_bytes()
    )

    assert answer.hltb is not None
    assert answer.hltb.story == 514
    assert answer.wsgf is not None
    assert answer.wsgf.four_k == "Incomplete"


@pytest.mark.parametrize("section", ["family_sharing", "players", "wsgf", "hltb", "reviews"])
def test_an_answer_missing_a_section_is_malformed(section: str) -> None:
    """The server sends its five sections even for an app it doesn't know: one missing is wrong."""
    answer = json.loads((FIXTURES / "augmented_app-unknown.json").read_bytes())
    del answer[section]

    with pytest.raises(ValidationError, match=section):
        AugmentedAppAnswer.model_validate(answer)


def test_an_answer_missing_a_section_is_refused() -> None:
    """A 200 without one of the five sections is retried, then reported, and never archived."""
    handler, requests = recorder(json={})

    with pytest.raises(RequestFailedError) as raised:
        asyncio.run(augmented_app(transport_for(handler, FakeClock()), 620))

    assert "no family_sharing" in raised.value.reason
    assert len(requests) == MAX_RETRIES + 1


def test_an_empty_answer_is_malformed() -> None:
    """An answer of ``{}`` archived before such answers were refused is malformed."""
    with pytest.raises(ValidationError):
        AugmentedAppAnswer.model_validate({})
