"""
The library collections of the Steam client, read from the file it keeps them in on this computer.

Nobody documents that file. What this module knows of it comes from the code of the client's own
interface and from a real file, both read on 2026-12-28. It is only read, never written.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from pydantic import JsonValue, TypeAdapter, ValidationError

from steam_manager.answers import Kind
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.models.account import LibraryCollectionsAnswer
from steam_manager.steam.models.base import invalid_fields
from steam_manager.steam.webapi import item_answer

if sys.platform == "win32":
    import winreg

if TYPE_CHECKING:
    from collections.abc import Iterable

    from steam_manager.answers import Answer

__all__ = ["CollectionsFileError", "library_collections", "steam_folders"]

_FILE: Final = "cloud-storage-namespace-1.json"
"""The file's name, in a folder of each account that signed in to Steam on this computer."""
_PAIRS: Final = TypeAdapter(list[tuple[str, JsonValue]])
"""What it holds: a key and its entry, for each thing that the client's interface keeps."""


class CollectionsFileError(Exception):
    """The file is there, but can't be read, or isn't of the shape that the client writes."""

    def __init__(self, why: str) -> None:
        """
        Name the file, without its folder, and say what is wrong.

        :param why: What is wrong, never with what the file says.
        """
        super().__init__(f"{_FILE}: {why}")


def steam_folders() -> list[Path]:
    """
    List the folders where Steam can be on this computer, whether it is there or not.

    :return: On Windows, the one that Steam wrote in the registry, if any; elsewhere, its usual
        places.
    """
    if sys.platform == "win32":
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                found = [Path(winreg.QueryValueEx(key, "SteamPath")[0])]
        except OSError:  # Steam was never here
            found = []
    elif sys.platform == "darwin":
        found = [Path.home() / "Library/Application Support/Steam"]
    else:
        found = [
            Path.home() / place
            for place in (
                ".steam/steam",  # a link that Steam's launcher keeps
                ".var/app/com.valvesoftware.Steam/.local/share/Steam",  # its Flatpak
                "snap/steam/common/.local/share/Steam",
            )
        ]
    return found


def library_collections(folders: Iterable[Path], steamid: int) -> Answer | None:
    """
    Read an account's library collections from the file that the Steam client keeps.

    :param folders: Where Steam's folder can be. Of several with a file of the account's, the one
        written last is read.
    :param steamid: The account's SteamID64.
    :return: The entries of its collections as one answer, the deleted ones' too, or ``None``
        when there is no such file, or it has none.
    :raise CollectionsFileError: When the file can't be read, or isn't of the shape that the client
        writes.
    """
    inside = Path("userdata", str(steamid - INDIVIDUAL_BASE), "config", "cloudstorage", _FILE)
    try:
        files = [path for folder in folders if (path := folder / inside).is_file()]
        if not files:
            return None
        text = max(files, key=lambda path: path.stat().st_mtime).read_bytes()
    except OSError as error:
        raise CollectionsFileError(error.strerror or type(error).__name__) from None
    try:
        entries = [
            entry
            for key, entry in _PAIRS.validate_json(text)
            if key.startswith("user-collections.")
        ]
        if not entries:
            return None
        answer = item_answer(
            Kind.LIBRARY_COLLECTIONS,
            {"entries": entries},
            key=str(steamid),
            country="",
            fetched_at=datetime.now(UTC),
        )
        # As the loader will read it: a rebuild couldn't load an answer of another shape.
        LibraryCollectionsAnswer.model_validate_json(answer.body)
    except ValidationError as error:  # whose text quotes the file
        raise CollectionsFileError(invalid_fields(error)) from None
    return answer
