"""Tests for what the server's routes share: the profiles it serves, and its refusals."""

import json
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import QueuePool

from steam_manager.profiles import SettingsError, read_settings
from steam_manager.web.common import WebProfile, refused, served_profile
from tests.steam_manager._database import portal_profile
from tests.steam_manager.web.conftest import STEAMID

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy import Engine


def idle(engine: Engine) -> int:
    """
    Count the connections an engine keeps open while nothing uses them.

    :param engine: The engine, over a SQLite file.
    :return: The count.
    """
    assert isinstance(engine.pool, QueuePool)
    return engine.pool.checkedin()


def test_a_profile_opens_a_reader_and_a_writer(tmp_path: Path) -> None:
    """The reader can't change the database, the writer can, and closing releases both."""
    folder = portal_profile(tmp_path, STEAMID)
    profile = WebProfile.open(folder, read_settings(folder))
    try:
        with pytest.raises(OperationalError), profile.reader.begin() as connection:
            connection.execute(text("CREATE TABLE scratch (x)"))
        with profile.writer.begin() as connection:
            connection.execute(text("CREATE TABLE scratch (x)"))
        assert (idle(profile.reader), idle(profile.writer)) == (1, 1)
    finally:
        profile.close()

    assert (idle(profile.reader), idle(profile.writer)) == (0, 0)


def test_served_profile_finds_a_profile_and_its_grids(profile: WebProfile) -> None:
    """A served profile is found, with or without one of its tables or reports."""
    served = {STEAMID: profile}

    assert served_profile(served, STEAMID) is profile
    assert served_profile(served, STEAMID, "v_games") is profile


@pytest.mark.parametrize(("steamid", "name"), [(STEAMID + 1, None), (STEAMID, "nope")])
def test_served_profile_answers_404_otherwise(
    profile: WebProfile, steamid: int, name: str | None
) -> None:
    """A profile the server doesn't serve, or a grid it doesn't have, is not found."""
    with pytest.raises(HTTPException) as caught:
        served_profile({STEAMID: profile}, steamid, name)

    assert caught.value.status_code == 404


def test_refused_says_why_in_a_400() -> None:
    """A refusal answers 400, holding the reason as ``error``."""
    answer = refused(SettingsError("home_country: not a country"))

    assert answer.status_code == 400
    assert json.loads(bytes(answer.body)) == {"error": "home_country: not a country"}
