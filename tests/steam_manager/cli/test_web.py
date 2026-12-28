"""Tests for the web command."""

import asyncio
import io
import logging
import socket
import sqlite3
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager, closing
from typing import TYPE_CHECKING, override

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.cli import make_app
from steam_manager.profiles import ARCHIVE_FILE, DATABASE_FILE, SETTINGS_FILE
from tests._fakes import MemoryStore
from tests.steam_manager._accounts import GABEN, NOW, OTHER, add_profile
from tests.steam_manager._steam import FakeSteam, fake_transport
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from steam_manager.transport import Transport
    from tests.steam_manager.cli.conftest import Run


type Served = list[tuple[uvicorn.Server, list[tuple[str, int]]]]
"""Each server the command ran, with the addresses of the sockets it was given."""


@pytest.fixture(name="served")
def served_fixture(monkeypatch: pytest.MonkeyPatch) -> Served:
    """
    Run no server: record each one, as started and then stopped at once.

    :param monkeypatch: Replaces :meth:`uvicorn.Server.run`.
    :return: The servers run, with their sockets' addresses read before the command closes them.
    """
    served: Served = []

    def run(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        self.started = True
        served.append((self, [sock.getsockname() for sock in sockets or []]))

    monkeypatch.setattr(uvicorn.Server, "run", run)
    return served


@pytest.fixture(name="opened")
def opened_fixture(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """
    Open no browser: record each address it would have opened.

    :param monkeypatch: Replaces :func:`webbrowser.open`.
    :return: The addresses.
    """
    opened: list[str] = []

    def record(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", record)
    return opened


@pytest.mark.parametrize("module", ["steam_manager.web.app", "uvicorn"])
def test_web_needs_the_extra(
    run: Run,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    module: str,
) -> None:
    """Without the web extra, the command says how to install it, and serves nothing."""
    add_profile(home)
    monkeypatch.setitem(sys.modules, module, None)

    assert run("web") == 1

    assert "install steam-manager[web]" in capsys.readouterr().err


def test_web_without_profiles_serves_the_add_form(run: Run, served: Served) -> None:
    """With no profile the server still starts, its first page offering to add one."""
    assert run("web", "--port", "0", "--no-browser") == 0

    [(server, _)] = served
    assert isinstance(server.config.app, FastAPI)
    page = TestClient(server.config.app, base_url="http://127.0.0.1").get("/")
    assert '<form data-post="/profiles/add">' in page.text


def test_web_serves_on_localhost(
    run: Run,
    home: Path,
    served: Served,
    opened: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The profiles are loaded first, then served on this computer alone, and the browser opens."""
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    assert run("web", "--port", "0") == 0

    [(server, [(host, port)])] = served
    assert host == "127.0.0.1"
    assert server.config.host == "127.0.0.1"
    url = f"http://127.0.0.1:{port}/"
    assert opened == [url]
    out = capsys.readouterr().out
    assert "Loaded" in out
    assert f"Serving on {url}" in out
    assert isinstance(server.config.app, FastAPI)
    client = TestClient(server.config.app, base_url="http://127.0.0.1")
    assert (
        client.get("/", follow_redirects=False).headers["location"] == f"/p/{GABEN}/grid/v_games"
    )


def test_web_shows_each_opening_as_a_part(
    run: Run, home: Path, served: Served, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each profile's open, which can load the whole archive, shows as a part before serving."""
    add_profile(home)
    add_profile(home, OTHER)

    assert run("web", "--port", "0", "--no-browser") == 0

    assert served
    assert capsys.readouterr().err.splitlines() == ["opening: done", "opening: done"]


class Piped(io.StringIO):
    """Standard output as a pipe holds it: only what was flushed has reached its reader."""

    def __init__(self) -> None:
        """Start empty, with nothing flushed."""
        super().__init__()
        self.flushed = ""
        """What had been written at the last flush."""

    @override
    def flush(self) -> None:
        """Pass on what was written so far."""
        self.flushed = self.getvalue()


def test_web_says_where_it_serves_before_serving(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address reaches standard output before the server runs, even through a pipe."""
    add_profile(home)
    piped = Piped()
    monkeypatch.setattr(sys, "stdout", piped)
    seen: list[str] = []

    def run_server(_self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        del sockets
        seen.append(piped.flushed)

    monkeypatch.setattr(uvicorn.Server, "run", run_server)

    assert run("web", "--port", "0", "--no-browser") == 0

    assert "Serving on http://127.0.0.1:" in seen[0]


def test_web_no_browser(run: Run, home: Path, served: Served, opened: list[str]) -> None:
    """With --no-browser, the server runs and no browser opens."""
    add_profile(home)

    assert run("web", "--port", "0", "--no-browser") == 0

    assert len(served) == 1
    assert not opened


def test_web_opens_no_browser_for_a_server_that_never_started(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    """A server that stops before it answers, as one whose startup failed, opens no browser."""
    add_profile(home)

    def run_and_fail(_self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        del sockets

    monkeypatch.setattr(uvicorn.Server, "run", run_and_fail)

    assert run("web", "--port", "0") == 0

    assert not opened


def test_web_reports_a_taken_port(
    run: Run, home: Path, served: Served, capsys: pytest.CaptureFixture[str]
) -> None:
    """A port another program listens on is refused before any profile opens."""
    add_profile(home)
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]

        assert run("web", "--port", str(port)) == 1

    assert f"port {port} is taken: choose another with --port" in capsys.readouterr().err
    assert not served


@pytest.mark.parametrize(("port", "limit"), [("70000", "<= 65535"), ("-1", ">= 0")])
def test_web_refuses_a_port_out_of_range(  # pylint: disable=too-many-positional-arguments  # pytest passes them by name
    run: Run,
    home: Path,
    served: Served,
    capsys: pytest.CaptureFixture[str],
    port: str,
    limit: str,
) -> None:
    """A port no socket can take is refused with the range, before any profile opens."""
    add_profile(home)

    with pytest.raises(SystemExit):  # main ends a refused command line with 1
        run("web", "--port", port)

    captured = capsys.readouterr()
    assert f"Must be {limit}." in captured.err
    assert "Loaded" not in captured.out
    assert not served


def test_web_names_a_refused_port(
    run: Run,
    home: Path,
    served: Served,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A port the system refuses this program, as a privileged one, isn't called taken."""
    add_profile(home)

    def refuse(*_args: object, **_kwargs: object) -> socket.socket:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(socket, "create_server", refuse)

    assert run("web", "--port", "80") == 1

    expected = "port 80 is refused to this program: choose another with --port"
    assert expected in capsys.readouterr().err
    assert not served


def test_web_skips_a_broken_profile(
    run: Run, home: Path, served: Served, opened: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile whose settings can't be read is reported, and the others are served."""
    add_profile(home)
    broken = add_profile(home, OTHER)
    (broken / SETTINGS_FILE).write_bytes(b"{")

    assert run("web", "--port", "0") == 0

    assert str(OTHER) in capsys.readouterr().err
    [(server, _addresses)] = served
    assert isinstance(server.config.app, FastAPI)
    client = TestClient(server.config.app, base_url="http://127.0.0.1")
    assert (
        client.get("/", follow_redirects=False).headers["location"] == f"/p/{GABEN}/grid/v_games"
    )
    assert len(opened) == 1


def test_web_dates_changes_by_the_local_date(run: Run, home: Path, served: Served) -> None:
    """A tracking status given in the browser is dated by this computer's local date."""
    folder = add_profile(home)

    assert run("web", "--port", "0", "--no-browser") == 0

    [(server, _)] = served
    assert isinstance(server.config.app, FastAPI)
    client = TestClient(server.config.app, base_url="http://127.0.0.1")
    answer = client.post(
        f"/p/{GABEN}/organize",
        json={"action": "set-status", "target": "playing", "appids": [620]},
        headers={"Origin": "http://127.0.0.1"},
    )
    assert answer.status_code == 200
    with closing(sqlite3.connect(folder / DATABASE_FILE)) as connection:
        found = connection.execute("SELECT tracking_status_changed FROM tracked_app").fetchall()
    assert found == [(NOW.astimezone().date().isoformat(),)]


def test_a_forced_exit_still_stops_the_sync(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A second Ctrl-C skips the server's shutdown: the command still stops its sync, saying so."""
    add_profile(home)
    gate = threading.Event()

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        while not gate.is_set():  # noqa: ASYNC110  # the gate is set from the test's thread
            await asyncio.sleep(0.01)
        yield fake_transport(FakeSteam())

    def run_server(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        del sockets
        served = self.config.app
        assert isinstance(served, FastAPI)
        # No `with`: the lifespan's shutdown never runs, as after a forced exit.
        client = TestClient(served, base_url="http://127.0.0.1")
        answer = client.post(
            f"/p/{GABEN}/sync/run", json={}, headers={"Origin": "http://127.0.0.1"}
        )
        assert answer.status_code == 202

    monkeypatch.setattr(uvicorn.Server, "run", run_server)
    app = make_app(
        environ={"STEAM_MANAGER_HOME": str(home)},
        connect=connect,
        now=lambda: NOW,
        credentials=MemoryStore,
        read_secret=lambda _prompt: "",
        steam_folders=tuple,
    )
    try:
        with caplog.at_level(logging.WARNING, logger="steam_manager.web.app"):
            assert app(("web", "--port", "0", "--no-browser"), result_action="return_value") == 0

        assert not [each for each in threading.enumerate() if each.name.startswith("sync ")]
        assert f"Stopping what runs for {GABEN}: a load under way ends first" in caplog.text
    finally:
        gate.set()
