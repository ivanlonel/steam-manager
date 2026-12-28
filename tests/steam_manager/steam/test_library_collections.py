"""Tests for the library collections that the Steam client keeps in a file."""

import json
import os
import sys
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Final, Never

import pytest

from steam_manager.answers import Kind
from steam_manager.steam.library_collections import (
    CollectionsFileError,
    library_collections,
    steam_folders,
)
from tests.steam_manager._steam_folder import COLLECTIONS, keep_file

GABEN: Final = 76561197960287930
"""A public SteamID64."""
KEY: Final = "user-collections.uc-AAAAAAAAAAAA"
"""The key of an invented collection."""


def file_of(**entry: object) -> str:
    r"""
    Write what a file with one collection says.

    :param \*\*entry: The fields of its entry, but for the key.
    :return: The file's text.
    """
    return json.dumps([[KEY, {"key": KEY, **entry}]])


def packed(**collection: object) -> str:
    r"""
    Pack a collection as an entry holds it.

    :param \*\*collection: The collection's fields, but for the id.
    :return: Its JSON text.
    """
    return json.dumps({"id": "uc-AAAAAAAAAAAA", **collection})


def test_the_accounts_collections_are_read(tmp_path: Path) -> None:
    """The account's own file gives an answer of its collections alone, dated as it is read."""
    steam = tmp_path / "steam"
    keep_file(steam, GABEN)
    keep_file(steam, GABEN + 1, file_of(value=packed(name="Theirs", added=[70])))
    before = datetime.now(UTC)

    answer = library_collections([tmp_path / "nowhere", steam], GABEN)

    assert answer is not None
    assert (answer.source, answer.kind) == ("steam", Kind.LIBRARY_COLLECTIONS)
    assert (answer.key, answer.country) == (str(GABEN), "")
    assert before <= answer.fetched_at <= datetime.now(UTC)
    assert json.loads(answer.body) == json.loads(COLLECTIONS.read_bytes())


@pytest.mark.parametrize("names", [("New", "Old"), ("Old", "New")])
def test_of_several_files_the_last_written_is_read(tmp_path: Path, names: tuple[str, str]) -> None:
    """Of two Steam folders with the account's file, the one in use counts, whichever is first."""
    folders = [tmp_path / name for name in names]
    for folder in folders:
        path = keep_file(folder, GABEN, file_of(value=packed(name=folder.name, added=[620])))
        written = 1790000000 + (folder.name == "New")
        os.utime(path, (written, written))

    answer = library_collections(folders, GABEN)

    assert answer is not None
    assert "New" in answer.body


def test_nothing_to_read_gives_no_answer(tmp_path: Path) -> None:
    """Without a file of the account's, or a collection in it, there is nothing to archive."""
    steam = tmp_path / "steam"
    assert library_collections([], GABEN) is None
    assert library_collections([steam], GABEN) is None
    keep_file(steam, GABEN + 1)
    assert library_collections([steam], GABEN) is None

    for content in ("[]", '[["news-seen", {"key": "news-seen", "value": "5"}]]'):
        keep_file(steam, GABEN, content)

        assert library_collections([steam], GABEN) is None


def test_the_last_collection_deleted_is_an_answer_too(tmp_path: Path) -> None:
    """The mark of a deleted collection tells something: without it, a load would keep its rows."""
    keep_file(tmp_path, GABEN, file_of(is_deleted=True))

    answer = library_collections([tmp_path], GABEN)

    assert answer is not None
    assert json.loads(answer.body) == {"entries": [{"key": KEY, "is_deleted": True}]}


@pytest.mark.parametrize(
    ("content", "why"),
    [
        pytest.param('[["user-collections.uc-A", {"key"', "answer: json_invalid", id="cut short"),
        pytest.param("{}", "answer: list_type", id="no list"),
        pytest.param(file_of(value="{"), "entries.0.value: json_invalid", id="no JSON"),
        pytest.param(
            file_of(value=packed(added=[620])), "entries.0.value.name: missing", id="no name"
        ),
        pytest.param(
            file_of(value=packed(name="Co-op", added=["Portal 2"])),
            "entries.0.value.added.0: int_parsing",
            id="no appid",
        ),
        pytest.param(file_of(), "entries.0: value_error", id="neither there nor deleted"),
    ],
)
def test_a_file_of_another_shape_is_refused(tmp_path: Path, content: str, why: str) -> None:
    """What is wrong is told by its place and kind: never what the file says, nor its folder."""
    keep_file(tmp_path, GABEN, content)

    with pytest.raises(CollectionsFileError) as caught:
        library_collections([tmp_path], GABEN)

    assert str(caught.value) == f"cloud-storage-namespace-1.json: {why}"


def test_a_file_that_cant_be_opened_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The system's reason is told, without the folder that its own message names."""

    def refuse(path: Path) -> Never:
        raise PermissionError(13, "Permission denied", str(path))

    keep_file(tmp_path, GABEN)
    monkeypatch.setattr(Path, "read_bytes", refuse)

    with pytest.raises(CollectionsFileError) as caught:
        library_collections([tmp_path], GABEN)

    assert str(caught.value) == "cloud-storage-namespace-1.json: Permission denied"


@pytest.mark.parametrize("steam", ["c:/games/steam", None])
def test_the_registry_tells_where_steam_is_on_windows(
    monkeypatch: pytest.MonkeyPatch, steam: str | None
) -> None:
    """On Windows, Steam is where it wrote that it is, and nowhere when it wrote nothing."""
    user = object()

    def open_key(key: object, name: str) -> AbstractContextManager[str]:
        if steam is None:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        assert (key, name) == (user, r"Software\Valve\Steam")
        return nullcontext(steam)

    def query_value(key: str, name: str) -> tuple[str, int]:
        assert name == "SteamPath"
        return key, 1

    registry = SimpleNamespace(HKEY_CURRENT_USER=user, OpenKey=open_key, QueryValueEx=query_value)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("steam_manager.steam.library_collections.winreg", registry, raising=False)

    assert steam_folders() == ([] if steam is None else [Path(steam)])


@pytest.mark.parametrize(
    ("platform", "places"),
    [
        ("darwin", ["Library/Application Support/Steam"]),
        (
            "linux",
            [
                ".steam/steam",
                ".var/app/com.valvesoftware.Steam/.local/share/Steam",
                "snap/steam/common/.local/share/Steam",
            ],
        ),
    ],
)
def test_steam_has_its_usual_places_elsewhere(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str, places: list[str]
) -> None:
    """On macOS and Linux, Steam is in one of its usual places in the user's folder."""
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert steam_folders() == [tmp_path / place for place in places]
