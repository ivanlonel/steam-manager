"""Fake Steam tokens: JWTs whose claims a test chooses, and which no source text can match."""

import base64
import json
lazy from collections.abc import Sequence
lazy from datetime import datetime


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
    jti: str = "token-1",
) -> str:
    """
    Make an unsigned JWT shaped like Steam's.

    Its signature part starts with ``secret-``, so a property that no token shows can't be
    fooled by a source text that happens to match it.

    :param steamid: The account the token belongs to, its ``sub``.
    :param expires: When it expires, its ``exp``.
    :param audience: Its ``aud``.
    :param jti: Its id, ``jti``.
    :return: The token.
    """
    claims = {
        "iss": "steam",
        "sub": str(steamid),
        "aud": list(audience),
        "exp": int(expires.timestamp()),
        "jti": jti,
    }
    return f"{_part({'typ': 'JWT', 'alg': 'EdDSA'})}.{_part(claims)}.secret-signature"
