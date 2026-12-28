"""What the web interface's tests share: a profile with Portal 2, and a server showing it."""

import asyncio
import json
import re
import threading
import time
from contextlib import asynccontextmanager, contextmanager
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
from tests.steam_manager._accounts import fake_context
from tests.steam_manager._database import portal_profile
from tests.steam_manager._steam import FakeSteam

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator, Mapping
    from pathlib import Path

    from httpx2 import Request, Response

    from steam_manager.actions.context import Context
    from steam_manager.credentials import Credentials
    from steam_manager.transport import Transport

STEAMID: Final = INDIVIDUAL_BASE + 1234
"""The profile's SteamID64."""
LOCAL: Final = "http://127.0.0.1"
"""Where the server answers."""
TODAY: Final = date(2026, 12, 13)
"""The day the server dates changes on."""
NOON: Final = datetime(2026, 12, 13, 12, tzinfo=UTC)
"""The time the server runs at, on :data:`TODAY` in any time zone but the farthest."""
_CONFIG: Final = re.compile(
    r'<script type="application/json" id="grid-config">(.*?)</script>', re.DOTALL
)
"""Where a grid page passes its configuration to its script."""


def grid_config(page: str) -> dict[str, object]:
    """
    Read the configuration a grid page passes to its script.

    :param page: The page's HTML.
    :return: The configuration.
    """
    found = _CONFIG.search(page)
    assert found is not None
    config: dict[str, object] = json.loads(found.group(1))
    return config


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


def web_context(
    home: Path,
    store: Credentials | None = None,
    steam: Callable[[Request], Response] | None = None,
) -> Context:
    """
    Make what the server runs with, at :data:`NOON`.

    :param home: The data folder.
    :param store: The credential store; an empty one when ``None``.
    :param steam: What the services answer; Steam's, and all is well, when ``None``.
    :return: The context.
    """
    kept = MemoryStore() if store is None else store
    return replace(fake_context(home, steam or FakeSteam(), kept), now=lambda: NOON)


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


def gated_context(
    home: Path,
    gate: threading.Event,
    store: Credentials | None = None,
    steam: Callable[[Request], Response] | None = None,
) -> Context:
    """
    Make what the server runs with, its connection to the services held until a gate opens.

    :param home: The data folder.
    :param gate: Opened when a run may talk to them.
    :param store: The credential store; an empty one when ``None``.
    :param steam: What the services answer; Steam's, and all is well, when ``None``.
    :return: The context.
    """
    context = web_context(home, store, steam)

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        deadline = time.monotonic() + 30
        while not gate.is_set():
            assert time.monotonic() < deadline, "the gate never opened"
            await asyncio.sleep(0.01)
        async with context.connect() as transport:
            yield transport

    return replace(context, connect=connect)


def settled(client: TestClient, steamid: int = STEAMID, *, page: str = "sync") -> dict[str, Any]:
    """
    Ask for a profile's run until it isn't running, as the page that shows it does.

    :param client: The client.
    :param steamid: The profile.
    :param page: The page: ``sync``, or ``cloud`` for its exports and imports.
    :return: The run's state once it ended, or ``idle``.
    """
    deadline = time.monotonic() + 30
    while (state := client.get(f"/p/{steamid}/{page}/progress").json())["state"] == "running":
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


@contextmanager
def serving(
    profile: WebProfile,
    home: Path,
    store: Credentials,
    steam: Callable[[Request], Response] | None = None,
    *,
    now: datetime = NOON,
    gate: threading.Event | None = None,
) -> Generator[TestClient]:
    """
    Serve a profile against a fake Steam, Twitch and IsThereAnyDeal, or a fake of another service.

    :param profile: The profile.
    :param home: The data folder.
    :param store: The credential store.
    :param steam: What the services answer; Steam's, and all is well, when ``None``.
    :param now: The time the server runs at.
    :param gate: Opened when a run may talk to the services; none is held when ``None``.
    :yield: A client of the server, at its own address; the server is closed afterwards.
    """
    context = (
        web_context(home, store, steam)
        if gate is None
        else gated_context(home, gate, store, steam)
    )
    app = make_web_app([profile], replace(context, now=lambda: now))
    try:
        with TestClient(app, base_url=LOCAL) as client:
            yield client
    finally:
        app.state.close()


def sent(client: TestClient, path: str, body: Mapping[str, object] | None = None) -> Response:
    """
    Send a Profile page's form, as the page does.

    :param client: The client.
    :param path: The route, after the profile's address.
    :param body: The form's fields; none for a button alone.
    :return: The answer.
    """
    return client.post(f"/p/{STEAMID}/{path}", json=body or {}, headers={"Origin": LOCAL})


@contextmanager
def syncing(profile: WebProfile, home: Path) -> Generator[TestClient]:
    """
    Serve a profile while its sync runs, held before it talks to Steam; then let it end.

    :param profile: The profile.
    :param home: The data folder.
    :yield: A client of the server, while the sync runs; afterwards the sync is checked to have
        ended well.
    """
    gate = threading.Event()
    app = make_web_app([profile], gated_context(home, gate))
    try:
        with TestClient(app, base_url=LOCAL) as client:
            assert sent(client, "sync/run", {"steps": ["lookups"]}).status_code == 202
            yield client
            gate.set()
            state = settled(client)
            assert (state["state"], state["code"]) == ("ended", 0)
    finally:
        gate.set()
        app.state.close()
