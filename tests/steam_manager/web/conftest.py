"""What the web interface's tests share: a profile with Portal 2, and a server showing it."""

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Final, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.pool import QueuePool

from steam_manager.profiles import DATABASE_FILE, open_profile, read_settings
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.web.app import make_web_app
from steam_manager.web.common import WebProfile
from tests._fakes import MemoryStore
from tests.steam_manager._database import portal_profile
from tests.steam_manager._steam import FakeSteam, fake_transport
from tests.steam_manager.cli.conftest import fake_context

if TYPE_CHECKING:
    import threading
    from collections.abc import AsyncGenerator, Generator
    from pathlib import Path

    from steam_manager.actions.context import Context
    from steam_manager.transport import Transport

STEAMID: Final = INDIVIDUAL_BASE + 1234
"""The profile's SteamID64."""
LOCAL: Final = "http://127.0.0.1"
"""Where the server answers."""
TODAY: Final = date(2026, 12, 13)
"""The day the server dates changes on."""
NOON: Final = datetime(2026, 12, 13, 12, tzinfo=UTC)
"""The time the server runs at, on :data:`TODAY` in any time zone but the farthest."""


def web_profile(home: Path, steamid: int = STEAMID, *, name: str | None = None) -> WebProfile:
    """
    Create a profile with Portal 2 loaded, and open it as the web interface does.

    :param home: The data folder.
    :param steamid: The profile's SteamID64.
    :param name: A name to give Portal 2 instead of its own, or ``None``.
    :return: The profile, read through its reader and written through its writer.
    """
    folder = portal_profile(home, steamid)
    if name is not None:
        with open_profile(folder) as profile, profile.engine.begin() as connection:
            connection.execute(
                text("UPDATE app SET name = :name WHERE appid = 620"), {"name": name}
            )
    return WebProfile.open(folder, read_settings(folder))


def waiting_writer(profile: WebProfile) -> WebProfile:
    """
    Give a profile a writer that waits a tenth of a second for the write lock, then fails.

    :param profile: The profile.
    :return: The profile, written through the new writer; its own writer stays open.
    """
    path = profile.folder / DATABASE_FILE
    waiting = create_engine(
        URL.create("sqlite", database=str(path)), connect_args={"timeout": 0.1}
    )
    return replace(profile, writer=waiting)


def web_context(home: Path) -> Context:
    """
    Make what the server runs with: a fake Steam, an empty credential store, at :data:`NOON`.

    :param home: The data folder.
    :return: The context.
    """
    return replace(fake_context(home, FakeSteam(), MemoryStore()), now=lambda: NOON)


@pytest.fixture(name="profile")
def profile_fixture(tmp_path: Path) -> Generator[WebProfile]:
    """
    Create one profile.

    :param tmp_path: The data folder.
    :yield: The profile; its engines are disposed of afterwards.
    """
    profile = web_profile(tmp_path)
    yield profile
    profile.close()


@pytest.fixture(name="client")
def client_fixture(profile: WebProfile, tmp_path: Path) -> Generator[TestClient]:
    """
    Serve the one profile.

    :param profile: The profile.
    :param tmp_path: The data folder.
    :yield: A client of the server, at its own address.
    """
    with TestClient(make_web_app([profile], web_context(tmp_path)), base_url=LOCAL) as client:
        yield client


def gated_context(home: Path, gate: threading.Event) -> Context:
    """
    Make what the server runs with, its connection to Steam held until a gate opens.

    :param home: The data folder.
    :param gate: Opened when a sync may talk to Steam.
    :return: The context.
    """

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        while not gate.is_set():  # noqa: ASYNC110  # the gate is set from the test's thread
            await asyncio.sleep(0.01)
        yield fake_transport(FakeSteam())

    return replace(web_context(home), connect=connect)


def settled(client: TestClient, steamid: int = STEAMID) -> dict[str, Any]:
    """
    Ask for a profile's run until it isn't running, as the Sync page does.

    :param client: The client.
    :param steamid: The profile.
    :return: The run's state once it ended, or ``idle``.
    """
    deadline = time.monotonic() + 30
    while (state := client.get(f"/p/{steamid}/sync/progress").json())["state"] == "running":
        assert time.monotonic() < deadline, "the run never ended"
        time.sleep(0.02)
    return cast("dict[str, Any]", state)


def idle(engine: Engine) -> int:
    """
    Count the connections an engine keeps open while nothing uses them.

    :param engine: The engine, over a SQLite file.
    :return: The count.
    """
    assert isinstance(engine.pool, QueuePool)
    return engine.pool.checkedin()
