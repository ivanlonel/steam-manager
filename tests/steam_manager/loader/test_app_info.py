"""Tests for turning what Steam tells its client of an app into a row, with the app's sizes."""

import json
from collections import Counter
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.loader.app_info import app_info
from steam_manager.loader.rows import Findings, MalformedAnswerError, Rows
from steam_manager.steam.models.app_info import AppInfoAnswer
from tests.steam_manager._packages import app_text, archived_app, written

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def turned(sent: str) -> tuple[dict[str, object], Findings]:
    """
    Turn what the archive keeps of an app into its row.

    :param sent: The answer's text.
    :return: The row and the findings.
    """
    rows, findings = Rows(), Findings()
    app_info(AppInfoAnswer.model_validate_json(sent), rows, findings)
    (row,) = rows.tables["app_info"]
    return row, findings


def informed(appid: int = 620, **blocks: object) -> dict[str, object]:
    r"""
    Turn an app into its row, with nothing of it left unknown.

    :param appid: The app.
    :param \**blocks: What its text holds beside its number, such as ``common``.
    :return: The row.
    """
    row, findings = turned(archived_app(appid, app_text(appid, **blocks)))
    assert findings.unknown == Counter()
    assert findings.mismatches.total() == 0
    return row


def test_an_app_gives_its_row_and_its_contents() -> None:
    """Its name and its type have columns, and JSON keeps the whole of it, each text as sent."""
    common = {"name": 'The "Portal"', "type": "Game", "oslist": "windows"}

    row = informed(common=common, config={"installdir": "Portal 2"}, ufs={})

    whole = json.loads(str(row.pop("contents")))
    assert row == {
        "appid": 620,
        "change_number": 7,
        "name": 'The "Portal"',
        "type": 0,
        "install_bytes": None,
        "download_bytes": None,
        "missing_token": False,
    }
    assert whole == {
        "appid": "620",
        "common": common,
        "config": {"installdir": "Portal 2"},
        "ufs": {},
    }


COUNTED: Final[Sequence[Mapping[str, object]]] = (
    {"config": {"oslist": "windows"}},
    {},
    {"config": {"oslist": "macos,windows", "osarch": "64", "language": "english"}},
    {"config": {"oslist": "", "osarch": "", "language": "", "lowviolence": "0"}},
    {"config": {"realm": "steamglobal"}},
    {"depotfromapp": "400"},
    {"sharedinstall": ""},
    {"dlcappid": "620"},
)
"""Depots of the app 620 that Steam would install on Windows, in English."""

LEFT_OUT: Final[Sequence[Mapping[str, object]]] = (
    {"config": {"oslist": "macos,linux"}},
    {"config": {"osarch": "32"}},
    {"config": {"language": "german"}},
    {"config": {"lowviolence": "1"}},
    {"config": {"steamdeck": "1"}},
    {"config": {"highqualityaudio": "1"}},
    {"config": {"realm": "steamchina"}},
    {"dlcappid": "323180"},
    {"depotfromapp": "228980", "sharedinstall": "1"},
    {"depotfromapp": "228980", "sharedinstall": "2"},
)
"""Depots it wouldn't, or that another app brings."""


def public(size: int) -> dict[str, object]:
    """
    Give a depot its public version.

    :param size: How many bytes it downloads; it installs 1,024 times as many.
    :return: The part of the depot that says so.
    """
    return {"manifests": {"public": {"gid": "1", "size": size << 10, "download": size}}}


def test_the_sizes_add_up_what_windows_installs_in_english() -> None:
    """Each depot is another bit, so the sum names the ones that count."""
    depots = [*COUNTED, *LEFT_OUT]
    held: dict[str, object] = {
        str(number): dict(depot) | public(1 << place)
        for place, (number, depot) in enumerate(zip(range(621, 999), depots, strict=False))
    }
    held["998"] = {"manifests": {"beta": {"gid": "1", "size": 5, "download": 5}}}
    held["999"] = {"config": {"oslist": "windows"}}
    held["branches"] = {"public": {"buildid": "1"}}
    held["baselanguages"] = "english"

    row = informed(depots=held)

    assert bin(int(str(row["download_bytes"]))) == bin((1 << len(COUNTED)) - 1)
    assert row["install_bytes"] == ((1 << len(COUNTED)) - 1) << 10


@pytest.mark.parametrize(
    ("systems", "listed", "size"),
    [
        (["windows", "linux", "macos"], "", 1),
        (["linux", "macos"], "", 2),
        (["macos"], "", 4),
        ([], "", None),
        (["", "linux", "macos"], "linux", 2 + 8),
        (["", "linux", "macos"], "macos,linux", 2 + 8),
        (["", "macos"], "windows,macos", 8),
    ],
    ids=[
        "for all",
        "not for Windows",
        "for macOS alone",
        "without files",
        "a Linux app with files for any system",
        "a macOS and Linux app with files for any system",
        "a Windows app with files for any system",
    ],
)
def test_an_app_that_isnt_for_windows_has_another_systems_size(
    systems: Sequence[str], listed: str, size: int | None
) -> None:
    """It is Linux's, or else macOS's, by the systems the app lists, and by its files without."""
    bits = {"windows": 1, "linux": 2, "macos": 4, "": 8}
    held = {
        str(621 + place): {"config": {"oslist": system}} | public(bits[system])
        for place, system in enumerate(systems)
    }

    row = informed(common={"name": "Portal 2", "oslist": listed}, depots=held)

    assert row["download_bytes"] == size
    assert row["install_bytes"] == (None if size is None else size << 10)


def test_an_app_with_files_for_another_language_alone_has_no_size() -> None:
    """It is blank, not 0: Steam lists files, and none of them for English."""
    row = informed(depots={"621": {"config": {"language": "german"}} | public(1)})

    assert (row["install_bytes"], row["download_bytes"]) == (None, None)


@pytest.mark.parametrize(
    ("depots", "download"),
    [
        ([(5_000_000_000, 5_200_000_000), (40, 700)], 5_200_000_700),
        ([(0, 0), (1000, 400)], 400),
        ([(5_000_000_000, 0)], None),
        ([(5_000_000_000, 3_000_000_000), (1000, 0)], None),
        ([(5_000_000_000, 6_000_000_000)], None),
        ([(1000, 400), (433, 65_038_552)], None),
    ],
    ids=[
        "files that don't compress",
        "a depot without files",
        "none",
        "none of one depot",
        "far more than it installs",
        "far more than it installs, of one depot",
    ],
)
def test_a_download_that_cant_be_true_is_blank(
    depots: Sequence[tuple[int, int]], download: int | None
) -> None:
    """For a game's older files Steam says 0, or up to terabytes, and no sum with it is right."""
    held = {
        str(621 + place): {"manifests": {"public": {"size": size, "download": told}}}
        for place, (size, told) in enumerate(depots)
    }

    row = informed(depots=held)

    assert row["download_bytes"] == download
    assert row["install_bytes"] == sum(size for size, _ in depots)


@pytest.mark.parametrize(
    ("word", "number"),
    [("Game", 0), ("game", 0), ("DLC", 4), ("Application", 6), ("Tool", 13), ("Config", None)],
)
def test_a_type_is_the_stores_number(word: str, number: int | None) -> None:
    """Steam's client is told a word, which the store has a number for, or none, as for Config."""
    assert informed(common={"name": "Portal 2", "type": word})["type"] == number


def test_an_app_can_come_with_little_more_than_its_number() -> None:
    """One in a hundred has no name and no type: Steam tells the rest to its owners alone."""
    sent = json.loads(archived_app(620, app_text(620, public_only="1")))

    row, findings = turned(json.dumps(sent | {"missing_token": True, "only_public": True}))

    assert (row["name"], row["type"], row["missing_token"]) == (None, None, True)
    assert findings.mismatches.total() == 0


def test_only_public_says_what_missing_token_does() -> None:
    """Not stored, as both say that Steam held something back; one without the other is counted."""
    sent = json.loads(archived_app(620, app_text(620))) | {"only_public": True}

    row, findings = turned(json.dumps(sent))

    assert row["missing_token"] is False
    assert +findings.mismatches == Counter(["app_info.only_public"])


def test_a_field_steam_adds_is_reported() -> None:
    """The archive holds one under its number, and a load counts it where it was."""
    sent = json.loads(archived_app(620, app_text(620))) | {"19": [5, 6]}

    _, findings = turned(json.dumps(sent))

    assert findings.unknown == Counter(["app_info.19"])


@pytest.mark.parametrize(
    "held",
    [app_text(400), written("userinfo", {"appid": 620}).encode() + b"\0"],
    ids=["another's", "another kind of text"],
)
def test_another_apps_contents_are_malformed(held: bytes) -> None:
    """What isn't the app's own text isn't taken for what Steam tells of it."""
    with pytest.raises(MalformedAnswerError, match=r"^its contents aren't the app's$"):
        turned(archived_app(620, held))
