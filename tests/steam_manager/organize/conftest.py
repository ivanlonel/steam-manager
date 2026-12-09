"""Fixtures for the user's own organization: a profile database as an open leaves it."""

from typing import TYPE_CHECKING

import pytest

from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy import Engine


@pytest.fixture(name="engine")
def engine_fixture(tmp_path: Path) -> Iterator[Engine]:
    """
    Open a profile database with the user's tables and the five default statuses.

    :param tmp_path: Where the file goes.
    :yield: Its engine, disposed of afterwards.
    """
    with first_opened(tmp_path / "steam.sqlite") as engine:
        yield engine
