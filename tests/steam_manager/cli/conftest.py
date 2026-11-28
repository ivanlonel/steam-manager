"""Fixtures for the command line: a data folder of its own, and a fake Steam to talk to."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from io import StringIO
from typing import TYPE_CHECKING, Final, Protocol, override

import pytest

from steam_manager.cli import make_app
from steam_manager.profiles import Settings, create_profile
from tests.steam_manager._steam import FakeSteam, fake_transport

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping
    from pathlib import Path

    from steam_manager.transport import Transport

NOW: Final = datetime(2026, 11, 28, 12, tzinfo=UTC)
"""The time the commands run at."""
GABEN: Final = 76561197960287930
"""A public profile's SteamID64."""
OTHER: Final = 76561197960287931
"""Another account's SteamID64."""


class Run(Protocol):
    """Run the command line in the test's data folder."""

    def __call__(
        self,
        *tokens: str,
        steam: FakeSteam | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> int:
        r"""
        Run one command.

        :param \*tokens: The command line, without the program's name.
        :param steam: What Steam answers; its defaults when ``None``.
        :param environ: Variables to add to the environment.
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
@pytest.fixture(name="home")
def home_fixture(tmp_path: Path) -> Path:
    """
    Name the data folder, not yet created, as on a first run.

    :param tmp_path: pytest's temporary folder for the test.
    :return: The data folder.
    """
    return tmp_path / "home"


@pytest.fixture(name="run")
def run_fixture(home: Path) -> Run:
    """
    Build a runner of the command line in *home*.

    :param home: The data folder.
    :return: The runner.
    """

    def run(
        *tokens: str, steam: FakeSteam | None = None, environ: Mapping[str, str] | None = None
    ) -> int:
        @asynccontextmanager
        async def connect() -> AsyncGenerator[Transport]:
            yield fake_transport(steam or FakeSteam())

        app = make_app(
            environ={"STEAM_MANAGER_HOME": str(home), **(environ or {})},
            connect=connect,
            now=lambda: NOW,
        )
        code = app(tokens, result_action="return_value")
        assert isinstance(code, int)
        return code

    return run


def add_profile(home: Path, steamid: int = GABEN) -> Path:
    """
    Create a profile in Brazil, as ``profile add`` does.

    :param home: The data folder.
    :param steamid: The account.
    :return: The profile's folder.
    """
    return create_profile(home, Settings(steamid=steamid, home_country="BR"))
