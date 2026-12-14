"""Tests for what the commands and the server say about a profile."""

from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from steam_manager.actions.profiles import NO_ITAD_KEY, invalid, itad_line
from steam_manager.profiles import Settings
from tests.steam_manager.cli.conftest import GABEN

if TYPE_CHECKING:
    from tests._fakes import MemoryStore


def test_itad_line_gives_no_command_advice(store: MemoryStore) -> None:
    """On with no key kept, the line says so and names no command: the server has none."""
    settings = Settings(steamid=GABEN, home_country="BR", itad=True)

    assert itad_line(store, settings) == NO_ITAD_KEY == "IsThereAnyDeal: on, but no key is kept"


def test_invalid_names_each_setting() -> None:
    """Each failure names its setting, then why, one after the other."""
    with pytest.raises(ValidationError) as caught:
        Settings(steamid=GABEN, home_country="B", language="klingon")

    assert invalid(caught.value) == (
        "home_country: Value error, a country is two letters, such as BR, not 'B'; "
        "language: Value error, 'klingon' isn't a Steam language code, such as english or "
        "brazilian"
    )
