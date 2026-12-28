"""A stand-in for the Steam client's folder, with the file that holds the library collections."""

import json
from pathlib import Path
from typing import Final

from steam_manager.steam.community import INDIVIDUAL_BASE

COLLECTIONS: Final = (
    Path(__file__).parents[1] / "fixtures" / "steam" / "account" / "library_collections.json"
)
"""The answer that the file's collections make; the ids and names are invented, or Steam's own."""


def one_collection(name: str, *appids: int) -> str:
    r"""
    Write what a file says that holds a single collection.

    :param name: The collection's name.
    :param \*appids: Its apps.
    :return: The file's text.
    """
    key = "user-collections.uc-AAAAAAAAAAAA"
    collection = {"id": "uc-AAAAAAAAAAAA", "name": name, "added": appids}
    return json.dumps([[key, {"key": key, "value": json.dumps(collection)}]])


def keep_file(folder: Path, steamid: int, content: str | None = None) -> Path:
    """
    Write an account's file where the Steam client keeps it.

    :param folder: Steam's folder, which is made when it isn't there.
    :param steamid: The account's SteamID64.
    :param content: What the file says: by default the fixture's collections, after an entry of
        the client's own that is none.
    :return: The file.
    """
    if content is None:
        own = {"key": "news-seen", "timestamp": 1790000000, "value": "5", "version": "2100"}
        entries = [own, *json.loads(COLLECTIONS.read_bytes())["entries"]]
        content = json.dumps([[entry["key"], entry] for entry in entries])
    account = folder / "userdata" / str(steamid - INDIVIDUAL_BASE)
    path = account / "config" / "cloudstorage" / "cloud-storage-namespace-1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path
