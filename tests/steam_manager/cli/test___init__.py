"""Tests for building the command line and the transport it talks to Steam through."""

import asyncio

from steam_manager.cli import connect_to_steam
from steam_manager.transport import Transport


def test_connect_opens_the_applications_transport() -> None:
    """The real connection is a transport around the application's client, closed after."""

    async def opened() -> bool:
        async with connect_to_steam() as transport:
            return isinstance(transport, Transport)

    assert asyncio.run(opened())
