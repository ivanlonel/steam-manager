"""Fixtures for the command line: a data folder of its own, and a fake Steam to talk to."""

from contextlib import asynccontextmanager
from io import StringIO
from typing import TYPE_CHECKING, Protocol, override

import pytest

from steam_manager.cli import ask_secret, make_app
from steam_manager.profiles import SETTINGS_FILE, read_settings
from tests.steam_manager._accounts import NOW
from tests.steam_manager._steam import FakeSteam, fake_transport

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
    from pathlib import Path

    import httpx2
    from cyclopts import App

    from steam_manager.credentials import Credentials
    from steam_manager.transport import Transport
    from tests._fakes import MemoryStore


class Run(Protocol):
    """Run the command line in the test's data folder."""

    def __call__(
        self,
        *tokens: str,
        steam: Callable[[httpx2.Request], httpx2.Response] | None = None,
        environ: Mapping[str, str] | None = None,
        credentials: Credentials | None = None,
        typed: str = "",
        steam_folders: Iterable[Path] = (),
    ) -> int:
        r"""
        Run one command.

        :param \*tokens: The command line, without the program's name.
        :param steam: What Steam, or another service, answers; Steam's defaults when ``None``.
        :param environ: Variables to add to the environment.
        :param credentials: The credential store; the test's own when ``None``.
        :param typed: What the user types when asked for a secret.
        :param steam_folders: Where the Steam client's folder can be; nowhere by default.
        :return: The command's exit code.
        """
        ...


class Terminal(StringIO):
    """Standard input typed at a terminal: the text a person answers with."""

    @override
    def isatty(self) -> bool:
        """
        Say it is a terminal.

        :return: ``True``.
        """
        return True


# Fixtures are named apart from their functions, so tests can take them as arguments without
# shadowing a module-level name (pylint's redefined-outer-name).
@pytest.fixture(name="run")
def run_fixture(home: Path, store: MemoryStore) -> Run:
    """
    Build a runner of the command line in *home*.

    :param home: The data folder.
    :param store: The credential store the commands use.
    :return: The runner.
    """

    def run(
        *tokens: str,
        steam: Callable[[httpx2.Request], httpx2.Response] | None = None,
        environ: Mapping[str, str] | None = None,
        credentials: Credentials | None = None,
        typed: str = "",
        steam_folders: Iterable[Path] = (),
    ) -> int:
        @asynccontextmanager
        async def connect() -> AsyncGenerator[Transport]:
            yield fake_transport(steam or FakeSteam())

        app = make_app(
            environ={"STEAM_MANAGER_HOME": str(home), **(environ or {})},
            connect=connect,
            now=lambda: NOW,
            credentials=lambda: credentials or store,
            read_secret=lambda _prompt: typed,
            steam_folders=lambda: steam_folders,
        )
        code = app(tokens, result_action="return_value")
        assert isinstance(code, int)
        return code

    return run


def itad_on(folder: Path) -> None:
    """
    Turn IsThereAnyDeal on in a profile's settings, as an edit of the file does.

    :param folder: The profile's folder.
    """
    settings = read_settings(folder).model_copy(update={"itad": True})
    (folder / SETTINGS_FILE).write_bytes(settings.model_dump_json().encode())


def piped_app(home: Path, store: Credentials) -> App:
    """
    Build the command line as ``main`` does, reading secrets as piped in, against a fake Steam.

    :param home: The data folder.
    :param store: The credential store.
    :return: The command line.
    """

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        yield fake_transport(FakeSteam())

    return make_app(
        environ={"STEAM_MANAGER_HOME": str(home)},
        connect=connect,
        now=lambda: NOW,
        credentials=lambda: store,
        read_secret=ask_secret,
        steam_folders=tuple,
    )
