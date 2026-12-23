"""Fake Steam tokens, and the test key a password sign-in is given in place of Steam's."""

import base64
import json
from typing import Final
lazy from collections.abc import Sequence
lazy from datetime import datetime

P: Final = 2**521 - 1
"""A Mersenne prime, one factor of the test key."""
Q: Final = 2**607 - 1
"""Another Mersenne prime, the test key's other factor."""
MODULUS: Final = P * Q
"""The test key's modulus, standing in for Steam's: two known primes need no RSA library."""
CLIENT: Final = ("client", "web", "renew", "derive")
"""The audience of a Steam client's refresh token."""
MOBILE: Final = ("web", "renew", "derive", "mobile")
"""The audience of the refresh token an earlier version's sign-in gave, as the mobile app."""


def _part(value: object) -> str:
    """
    Encode one part of a JWT.

    :param value: The part's JSON value.
    :return: It as unpadded base64url.
    """
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


def fake_token(
    steamid: int,
    expires: datetime,
    *,
    audience: Sequence[str] = ("web",),
) -> str:
    """
    Make an unsigned JWT shaped like Steam's.

    Its signature part starts with ``secret-``, so a property that no token shows can't be
    fooled by a source text that happens to match it.

    :param steamid: The account the token belongs to, its ``sub``.
    :param expires: When it expires, its ``exp``.
    :param audience: Its ``aud``.
    :return: The token.
    """
    claims = {
        "iss": "steam",
        "sub": str(steamid),
        "aud": list(audience),
        "exp": int(expires.timestamp()),
    }
    return f"{_part({'typ': 'JWT', 'alg': 'EdDSA'})}.{_part(claims)}.secret-signature"
