"""The Kaggle notebook's files, written as a download leaves them, for the import's tests."""

import gzip
import json
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from steam_manager.kaggle import GAMES_FILE, RAW_FILE
from tests.steam_manager.loader._archive import recorded

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

__all__ = [
    "DOWNLOADED",
    "HEADER",
    "LINES",
    "PORTAL",
    "WRITTEN",
    "notebook_line",
    "write_games",
    "write_notebook",
    "write_raw",
]

WRITTEN: Final = datetime(2026, 11, 6, 22, 19, tzinfo=UTC)
"""When the notebook wrote the test files, as the raw file's header records it."""
DOWNLOADED: Final = WRITTEN + timedelta(days=20)
"""When the test files were downloaded: their modification time, which the import ignores."""
HEADER: Final = "appid,name,review_count,percent_positive,positive,negative,counts_exact"
"""The notebook's table's header, down to the columns the import reads and a few others."""
PORTAL: Final = "620,Portal 2,304000,98,300000,4000,True"
"""Portal 2's row, its totals exact."""


def notebook_line(name: str, country: str = "BR") -> dict[str, object]:
    """
    Build a raw file's line as the notebook builds it, from a recorded store item.

    :param name: The recorded item's file stem, such as ``620-BR``.
    :param country: The store country the line names.
    :return: The line's JSON.
    """
    item: dict[str, object] = json.loads(recorded(f"store_item/{name}.json"))
    return {
        "appid": item["id"],
        "store_item": {**item, "appid": item["id"]},
        "is_listed": True,
        "store_country": country,
    }


LINES: Final = (
    notebook_line("620-BR"),
    notebook_line("570-BR"),
    notebook_line("1172470-BR", "US"),
)
"""The lines of the test raw file."""


def write_raw(folder: Path, lines: Iterable[str], *, at: datetime = WRITTEN) -> None:
    """
    Write a raw file as the notebook does, its header dated, then download it.

    :param folder: Where it goes.
    :param lines: Its lines.
    :param at: When its header says it was written.
    """
    path = folder / RAW_FILE
    with (
        path.open("wb") as file,
        gzip.GzipFile(fileobj=file, mode="wb", mtime=int(at.timestamp())) as packed,
    ):
        packed.write("".join(f"{line}\n" for line in lines).encode())
    os.utime(path, (DOWNLOADED.timestamp(), DOWNLOADED.timestamp()))


def write_games(folder: Path, rows: Iterable[str] = (PORTAL,), *, header: str = HEADER) -> None:
    """
    Write the notebook's table.

    :param folder: Where it goes.
    :param rows: Its rows.
    :param header: Its header.
    """
    path = folder / GAMES_FILE
    path.write_text("".join(f"{line}\n" for line in (header, *rows)), encoding="utf-8")
    os.utime(path, (DOWNLOADED.timestamp(), DOWNLOADED.timestamp()))


def write_notebook(folder: Path) -> Path:
    """
    Write the notebook's files, as downloaded: :data:`LINES` and Portal 2's row.

    :param folder: Where they go, created.
    :return: The folder.
    """
    folder.mkdir()
    write_raw(folder, map(json.dumps, LINES))
    write_games(folder)
    return folder
