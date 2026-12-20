"""
Reach Google as a service account: read its key, and get the tokens its signed requests buy.

The token is always asked of Google's own endpoint, whatever the key file names, so that a crafted
file can't send a signed request elsewhere.
"""

import base64
import json
from datetime import timedelta
from typing import TYPE_CHECKING, Final, cast

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator

from steam_manager.cloud.model import CloudError, printable

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    import httpx2

    from steam_manager.transport import Transport

__all__ = [
    "GRANT",
    "INTERVAL",
    "LIFETIME",
    "SCOPE",
    "TOKEN_URL",
    "ServiceKey",
    "access_token",
    "assertion",
    "read_key",
]

TOKEN_URL: Final = "https://oauth2.googleapis.com/token"  # noqa: S105  # a URL, not a secret
"""Where every token is asked, and the audience of each assertion."""
SCOPE: Final = "https://www.googleapis.com/auth/spreadsheets"
"""What a token reaches: the spreadsheets shared with the service account."""
GRANT: Final = "urn:ietf:params:oauth:grant-type:jwt-bearer"
"""The grant a token request names: an assertion the service account signed."""
LIFETIME: Final = 3600
"""The seconds an assertion is good for, the most Google takes."""
INTERVAL: Final = 1.0
"""The seconds to leave between token requests; a run asks for one an hour."""
_REFUSED: Final = frozenset({400, 401})
"""The statuses Google refuses a key with: a key it doesn't know, deleted, or disabled."""
_DOWNLOAD: Final = (
    "in the Google Cloud console, open the service account, then Keys, Add key, JSON"
)
"""Where the user gets a service account's key."""


def _rsa(pem: str) -> rsa.RSAPrivateKey:
    """
    Load an RSA private key without a password.

    :param pem: The key, as PEM text.
    :return: The key.
    :raise ValueError: When the text isn't such a key.
    """
    try:
        key = load_pem_private_key(pem.encode(), password=None)
    except ValueError, TypeError, UnsupportedAlgorithm:
        key = None
    if not isinstance(key, rsa.RSAPrivateKey):
        message = "not an RSA private key without a password"
        raise ValueError(message)  # noqa: TRY004  # Pydantic reads a ValueError as invalid input
    return key


class ServiceKey(BaseModel):
    """What steam-manager keeps of a service account's key file: who it is, and what signs."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    client_email: str
    """The service account's email address, which each spreadsheet is shared with."""
    private_key: SecretStr
    """Its RSA private key, as PEM text, which signs each token request."""
    private_key_id: str
    """The key's id, which names it to Google."""

    @field_validator("private_key")
    @classmethod
    def _signs(cls, value: SecretStr) -> SecretStr:
        """
        Refuse a private key that can't sign a token request.

        :param value: The private key.
        :return: It.
        """
        _rsa(value.get_secret_value())
        return value


def read_key(path: Path) -> ServiceKey:
    """
    Read a service account's key from the JSON file the Google Cloud console downloads.

    :param path: The file.
    :return: The key.
    :raise CloudError: When the file can't be read, or isn't such a key; the message never quotes
        it.
    """
    try:
        content = path.read_bytes()
    except OSError as error:
        message = f"can't read {path} ({error.strerror})"
        raise CloudError(message) from None
    try:
        return ServiceKey.model_validate_json(content)
    except ValidationError:
        message = f"{path} isn't a service account's key: {_DOWNLOAD}"
        raise CloudError(message) from None


def _encoded(data: bytes) -> str:
    """
    Encode bytes as a part of a JWT.

    :param data: The bytes.
    :return: Their base64url text, without padding.
    """
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def assertion(key: ServiceKey, now: datetime) -> str:
    """
    Sign the assertion a token request sends: a JWT, good for an hour.

    :param key: The service account's key.
    :param now: The current time.
    :return: The assertion.
    """
    header = {"alg": "RS256", "typ": "JWT", "kid": key.private_key_id}
    issued = int(now.timestamp())
    claims = {
        "iss": key.client_email,
        "scope": SCOPE,
        "aud": TOKEN_URL,
        "iat": issued,
        "exp": issued + LIFETIME,
    }
    signed = ".".join(
        _encoded(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims)
    )
    signer = _rsa(key.private_key.get_secret_value())
    signature = signer.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signed}.{_encoded(signature)}"


def _said(response: httpx2.Response) -> object:
    """
    Read an answer's JSON.

    :param response: The answer.
    :return: What it holds, or ``None`` when it isn't JSON.
    """
    try:
        return response.json()
    except ValueError:
        return None


def _has_token(response: httpx2.Response) -> str | None:
    """
    Check that an answer grants a token, unless it refuses the key.

    :param response: The answer.
    :return: What is wrong with it, or ``None``.
    """
    if response.status_code in _REFUSED:
        return None
    said = _said(response)
    if not isinstance(said, dict):
        return "not JSON"
    token, lifetime = said.get("access_token"), said.get("expires_in")
    return None if isinstance(token, str) and token and isinstance(lifetime, int) else "no token"


def _reason(response: httpx2.Response) -> str:
    """
    Say why Google refused a key, in its words.

    :param response: The refusal.
    :return: Its error and description, or its status when it gives neither.
    """
    said = _said(response)
    fields = ("error", "error_description")
    parts = [str(said[name]) for name in fields if name in said] if isinstance(said, dict) else []
    return printable(": ".join(parts)) or f"HTTP {response.status_code}"


async def access_token(
    transport: Transport, key: ServiceKey, now: datetime
) -> tuple[str, datetime]:
    """
    Get an access token for a service account, which reaches the spreadsheets shared with it.

    :param transport: Sends the request.
    :param key: The service account's key.
    :param now: The current time.
    :return: The token, and when it expires.
    :raise CloudError: When Google refuses the key.
    :raise RequestFailedError: When no token came.
    """
    response = await transport.post(
        TOKEN_URL,
        interval=INTERVAL,
        data={"grant_type": GRANT, "assertion": assertion(key, now)},
        allow=_REFUSED,
        check=_has_token,
    )
    if response.status_code in _REFUSED:
        message = f"Google refused the service account's key ({_reason(response)})"
        raise CloudError(message, advice="run steam-manager google keep <key file>")
    said = cast("dict[str, object]", response.json())
    lifetime = timedelta(seconds=cast("int", said["expires_in"]))
    return cast("str", said["access_token"]), now + lifetime
