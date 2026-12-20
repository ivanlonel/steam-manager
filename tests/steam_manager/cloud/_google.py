"""A service account for the tests: its key, made here, and the file Google gives for it."""

import json
from typing import TYPE_CHECKING, Final

import httpx2
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from pydantic import SecretStr

from steam_manager.cloud.google import ServiceKey

if TYPE_CHECKING:
    from pathlib import Path

PRIVATE: Final = rsa.generate_private_key(public_exponent=65537, key_size=2048)
"""The service account's private key, made for the tests: no key file is committed."""
PEM: Final = PRIVATE.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
"""The private key as a key file holds it."""
EMAIL: Final = "steam-manager@tests-0000.iam.gserviceaccount.com"
"""The service account's email address."""
KEY_ID: Final = "secret-key-id-3c9e"
"""The key's id."""
KEY: Final = ServiceKey(client_email=EMAIL, private_key=SecretStr(PEM), private_key_id=KEY_ID)
"""The key, as steam-manager keeps it."""
ACCESS: Final = "secret-access-8a1b"
"""The access token Google gives for the key."""


def key_file(folder: Path, **changed: object) -> Path:
    r"""
    Write the key file the Google Cloud console downloads for the service account.

    Its token endpoint is another's, which no request may go to.

    :param folder: The folder to write it in.
    :param \*\*changed: Fields to give other values, or to add.
    :return: The file.
    """
    fields = {
        "type": "service_account",
        "project_id": "tests-0000",
        "private_key_id": KEY_ID,
        "private_key": PEM,
        "client_email": EMAIL,
        "client_id": "100000000000000000000",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://tokens.example.invalid/elsewhere",
        "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
        "universe_domain": "googleapis.com",
    }
    path = folder / "key.json"
    path.write_bytes(json.dumps(fields | changed, indent=2).encode())
    return path


def granted(expires_in: int = 3599) -> httpx2.Response:
    """
    Answer a token request as Google grants one.

    :param expires_in: The seconds the token lasts.
    :return: The answer.
    """
    answer = {"access_token": ACCESS, "expires_in": expires_in, "token_type": "Bearer"}
    return httpx2.Response(200, json=answer)
