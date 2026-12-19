"""Read and write the Notion databases that hold cloud copies."""

from typing import TYPE_CHECKING, Any, Final

import httpx2

from steam_manager.cloud.model import CloudError
from steam_manager.steam.webapi import is_json

if TYPE_CHECKING:
    from steam_manager.transport import Transport

__all__ = ["API", "INTERVAL", "VERSION", "Notion"]

API: Final = "https://api.notion.com/v1"
"""Notion's API."""
VERSION: Final = "2026-03-11"
"""The version of the API the requests ask for, which the spike of 2026-12-18 checked."""
INTERVAL: Final = 0.1
"""
Seconds between an answer and the next request. Notion takes 180 requests a minute: its answers'
own time keeps near that, and it answers 429 past it, which the transport waits out.
"""
_SHOWN: Final = 200


def _shown(text: str) -> str:
    """
    Make text Notion sent safe to print: no control character, and short.

    :param text: The text, such as a workspace's name.
    :return: It, each character that isn't printable as a space, cut to 200 characters.
    """
    return "".join(char if char.isprintable() else " " for char in text)[:_SHOWN]


class Notion:
    """Notion, asked with one user's token."""

    def __init__(self, transport: Transport, token: str) -> None:
        """
        Hold the token, which travels in a header alone.

        :param transport: Sends the requests.
        :param token: The token of an integration, or a personal access token.
        """
        self._transport = transport
        self._headers = {"Authorization": f"Bearer {token}", "Notion-Version": VERSION}

    async def owner(self) -> str:
        """
        Ask which workspace the token reaches, which checks the token too.

        :return: The workspace's name, or nothing when Notion doesn't name it.
        :raise CloudError: When Notion refuses the token.
        :raise RequestFailedError: When the request failed.
        """
        user = await self._get("users/me")
        return _shown(user.get("bot", {}).get("workspace_name") or "")

    async def _get(self, path: str) -> dict[str, Any]:
        """
        Ask Notion for an object.

        :param path: The endpoint, after the API's address.
        :return: The object.
        :raise CloudError: When Notion refuses the token.
        :raise RequestFailedError: When the request failed.
        """
        response = await self._transport.get(
            f"{API}/{path}",
            interval=INTERVAL,
            headers=self._headers,
            allow=(httpx2.codes.UNAUTHORIZED,),
            check=is_json,
        )
        if response.status_code == httpx2.codes.UNAUTHORIZED:
            message = "Notion refused the token: it is wrong, revoked or expired"
            raise CloudError(message, advice="run steam-manager notion keep")
        answer: dict[str, Any] = response.json()
        return answer
