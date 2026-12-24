"""Tests for the service account: its key, the assertion it signs, and the token it gets."""

import asyncio
import base64
import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qsl

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from hypothesis import given, settings
from hypothesis import strategies as st

from steam_manager.cloud.google import GRANT, SCOPE, TOKEN_URL, access_token, assertion, read_key
from steam_manager.cloud.model import CloudError
from steam_manager.transport import FetchError
from tests._fakes import FakeClock, transport_for
from tests.steam_manager.cloud._google import (
    ACCESS,
    EMAIL,
    KEY,
    KEY_ID,
    PRIVATE,
    granted,
    key_file,
)

if TYPE_CHECKING:
    from pathlib import Path

NOW: Final = datetime(2026, 12, 20, 12, tzinfo=UTC)
"""The time the tests run at."""
REFUSAL: Final = {"error": "invalid_grant", "error_description": "Invalid JWT Signature."}
"""What Google answers a key it refuses."""


def decoded(part: str) -> bytes:
    """
    Decode a part of a JWT.

    :param part: The part, base64url without padding.
    :return: Its bytes.
    """
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def test_read_key_takes_what_signs(tmp_path: Path) -> None:
    """A key file gives its email, private key and key id; its other fields are left out."""
    content = key_file(tmp_path).read_bytes()

    assert [read_key(content, "it"), read_key(content.decode(), "it")] == [KEY, KEY]


def test_assertion_is_signed_by_the_key() -> None:
    """The assertion is a JWT naming the key and the scope, good for an hour, the key signs."""
    header, claims, signature = assertion(KEY, NOW).split(".")

    assert json.loads(decoded(header)) == {"alg": "RS256", "typ": "JWT", "kid": KEY_ID}
    iat = int(NOW.timestamp())
    assert json.loads(decoded(claims)) == {
        "iss": EMAIL,
        "scope": SCOPE,
        "aud": TOKEN_URL,
        "iat": iat,
        "exp": iat + 3600,
    }
    PRIVATE.public_key().verify(
        decoded(signature), f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )


def test_access_token_posts_the_assertion() -> None:
    """The token is asked of Google's endpoint, the assertion in a form, and lasts as it says."""
    asked: list[httpx2.Request] = []

    def grant(request: httpx2.Request) -> httpx2.Response:
        asked.append(request)
        return granted()

    got = asyncio.run(access_token(transport_for(grant, FakeClock()), KEY, NOW))

    assert got == (ACCESS, NOW + timedelta(seconds=3599))
    assert [(request.method, str(request.url)) for request in asked] == [("POST", TOKEN_URL)]
    sent = dict(parse_qsl(asked[0].content.decode()))
    assert sent == {"grant_type": GRANT, "assertion": assertion(KEY, NOW)}


@settings(deadline=None)  # each example signs with RSA, slower than the deadline under load
@given(st.text().map(lambda text: f"secret-{text}"))
def test_a_refused_key_is_a_cloud_error(key_id: str) -> None:
    """A key Google refuses is a cloud error saying what to do, and quoting no part of it."""
    key = KEY.model_copy(update={"private_key_id": key_id})

    def refuse(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(400, json=REFUSAL)

    with pytest.raises(CloudError) as caught:
        asyncio.run(access_token(transport_for(refuse, FakeClock()), key, NOW))

    assert str(caught.value) == (
        "Google refused the service account's key (invalid_grant: Invalid JWT Signature.)"
    )
    assert caught.value.advice == "run steam-manager google keep <key file>"
    said = f"{caught.value} {caught.value.advice}"
    assert key_id not in said
    assert not any(part in said for part in assertion(key, NOW).split("."))


def test_a_refusal_that_isnt_json_names_its_status() -> None:
    """A refusal Google words in no JSON is named by its status."""

    def refuse(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, text="<html><title>Unauthorized</title></html>")

    refused = re.escape("Google refused the service account's key (HTTP 401)")
    with pytest.raises(CloudError, match=f"^{refused}$"):
        asyncio.run(access_token(transport_for(refuse, FakeClock()), KEY, NOW))


@pytest.mark.parametrize(
    "answer",
    [
        httpx2.Response(200, text="<html></html>"),
        httpx2.Response(200, json={"token_type": "Bearer"}),
        httpx2.Response(200, json={"access_token": ACCESS}),
    ],
    ids=["a page", "no token", "no lifetime"],
)
def test_an_answer_without_a_token_fails(answer: httpx2.Response) -> None:
    """An answer that holds no token and its lifetime is a failed request."""
    transport = transport_for(lambda _request: answer, FakeClock())

    with pytest.raises(FetchError, match=re.escape(TOKEN_URL)):
        asyncio.run(access_token(transport, KEY, NOW))
