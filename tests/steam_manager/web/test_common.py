"""Tests for what the server's routes share: its profiles, its refusals, and starting runs."""

import asyncio
import json
import threading
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from steam_manager.actions.sync import SyncOutcome
from steam_manager.browse.sql import QueryError
from steam_manager.cloud.model import CloudError
from steam_manager.profiles import SettingsError, read_settings
from steam_manager.web.common import (
    WebProfile,
    changing_profile,
    ending,
    refused,
    running_refusal,
    served_profile,
    started,
)
from steam_manager.web.syncs import RecordedProgress, Runs
from tests.steam_manager._database import portal_profile
from tests.steam_manager.web.conftest import STEAMID, idle

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import Response

    from steam_manager.profiles import ProfileFiles
    from steam_manager.sync import Progress


def test_a_profile_opens_a_reader_and_a_writer(tmp_path: Path) -> None:
    """The reader can't change the database; the writer, the actions' own, can; both close."""
    folder = portal_profile(tmp_path, STEAMID)
    profile = WebProfile.open(folder, read_settings(folder))
    try:
        with pytest.raises(OperationalError), profile.reader.begin() as connection:
            connection.execute(text("CREATE TABLE scratch (x)"))
        with profile.writer.begin() as connection:
            connection.execute(text("CREATE TABLE scratch (x)"))
        assert (idle(profile.reader), idle(profile.writer)) == (1, 1)
        files: ProfileFiles = profile
        assert files.engine is profile.writer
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


def told(answer: Response | None) -> object:
    """
    Read a refusal's reason.

    :param answer: The refusal.
    :return: Its ``error``.
    """
    assert answer is not None
    assert answer.status_code == 409
    body: dict[str, object] = json.loads(bytes(answer.body))
    return body["error"]


@pytest.mark.parametrize(
    ("runs", "reasons"),
    [
        (
            Runs(),
            [
                "a sync or a Steam write is already running for 7: wait for it to end, or stop it",
                "a sync or a Steam write is running for 7: wait for it to end, or stop it",
                "7's sign-in or profile is changing: try again once that ends",
                "the sign-in of 7 is changing: try again in a moment",
            ],
        ),
        (
            Runs("an export or an import", "list of cloud copies"),
            [
                "an export or an import is already running for 7: wait for it to end, or stop it",
                "an export or an import is running for 7: wait for it to end, or stop it",
                "7's list of cloud copies or profile is changing: try again once that ends",
                "the list of cloud copies of 7 is changing: try again in a moment",
            ],
        ),
    ],
)
def test_runs_are_refused_in_their_own_words(runs: Runs, reasons: list[str]) -> None:
    """A refused start or change names what runs, or what changes, as its kind of runs calls it."""
    gate = threading.Event()

    async def work(_progress: Progress) -> SyncOutcome:
        while not gate.is_set():  # noqa: ASYNC110  # the gate is set from the test's thread
            await asyncio.sleep(0.01)
        return SyncOutcome(0, [], [])

    assert running_refusal(runs) is None
    assert started(runs, 7, "sync", work).status_code == 202
    already = [told(started(runs, 8, "sync", work)), told(running_refusal(runs))]
    with changing_profile(runs, 7) as refusal:
        running = told(refusal)
    gate.set()
    runs.stop_all()
    with changing_profile(runs, 7) as held, changing_profile(runs, 7) as refusal:
        assert held is None
        said = [running, told(started(runs, 7, "sync", work)), told(refusal)]

    assert already == [reasons[0], reasons[0]]
    assert said == reasons[1:]


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (CloudError("no", advice="do that"), "error: no: do that"),
        (QueryError("no such column: x"), "error: no such column: x"),
        (SettingsError("home_country: not a country"), "error: home_country: not a country"),
    ],
)
def test_a_users_error_ends_a_run_as_its_command_does(error: Exception, said: str) -> None:
    """An error the user can mend ends the run with code 1 and the command's line, advice too."""

    async def work(_progress: Progress) -> SyncOutcome:
        raise error

    assert asyncio.run(ending(work, RecordedProgress())) == SyncOutcome(1, [], [said])


def test_a_bug_is_no_error_of_the_users() -> None:
    """Any other error is raised, for the run to end failed and the log to show it whole."""

    async def work(_progress: Progress) -> SyncOutcome:
        raise ValueError("boom")  # noqa: EM101  # the test's own failure

    with pytest.raises(ValueError, match="boom"):
        asyncio.run(ending(work, RecordedProgress()))
