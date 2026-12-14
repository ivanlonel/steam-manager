"""Fixtures the commands' and the actions' tests share: a data folder and a credential store."""

from typing import TYPE_CHECKING

import pytest

from tests._fakes import MemoryStore

if TYPE_CHECKING:
    from pathlib import Path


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


@pytest.fixture(name="store")
def store_fixture() -> MemoryStore:
    """
    Make the credential store the commands use, empty.

    :return: The store.
    """
    return MemoryStore()
