"""Tests for Notion's adapter: its requests, its answers and its refusals."""

import asyncio
from typing import Final

import httpx2
import pytest

from steam_manager.cloud.model import CloudError
from steam_manager.cloud.notion import Notion
from tests._fakes import FakeClock, recorder, transport_for

UNSEEN: Final = "secret-notion-5d1f"
"""The token the tests' requests carry."""


@pytest.mark.parametrize(
    ("workspace", "named"),
    [("Games", "Games"), (None, ""), ("Ga\x1b[31mmes", "Ga [31mmes")],
    ids=["named", "unnamed", "with a terminal's escape"],
)
def test_owner_names_the_workspace(workspace: str | None, named: str) -> None:
    """The token travels in its header alone, with the API's version; a name is printable."""
    user = {"object": "user", "type": "bot", "bot": {"workspace_name": workspace}}
    handler, requests = recorder(json=user)
    notion = Notion(transport_for(handler, FakeClock()), UNSEEN)

    assert asyncio.run(notion.owner()) == named

    assert len(requests) == 1
    request = requests[0]
    assert (request.method, str(request.url)) == ("GET", "https://api.notion.com/v1/users/me")
    assert request.headers["Authorization"] == f"Bearer {UNSEEN}"
    assert request.headers["Notion-Version"] == "2026-03-11"


def test_a_refused_token_says_so() -> None:
    """A token Notion refuses is an answer, so it isn't retried, and the error doesn't hold it."""
    refused = {"object": "error", "code": "unauthorized", "message": "API token is invalid."}
    handler, requests = recorder(status=httpx2.codes.UNAUTHORIZED, json=refused)
    notion = Notion(transport_for(handler, FakeClock()), UNSEEN)

    with pytest.raises(CloudError) as caught:
        asyncio.run(notion.owner())

    assert str(caught.value) == "Notion refused the token: it is wrong, revoked or expired"
    assert caught.value.advice == "run steam-manager notion keep"
    assert len(requests) == 1
