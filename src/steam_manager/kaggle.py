"""Import the catalog that the steam-games Kaggle notebook publishes."""

import csv
import gzip
import itertools
import json
import re
import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from sqlalchemy import select

from steam_manager.answers import Answer, Kind
from steam_manager.db.schema.apps import App
from steam_manager.loader import LoadReport, load
from steam_manager.loader.reviews import EXACT_UP_TO
from steam_manager.steam.models.base import SteamModel, StoredInt
from steam_manager.sync import QUIET, showing

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Mapping, MutableSequence
    from pathlib import Path

    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import Part, Progress

__all__ = [
    "GAMES_FILE",
    "IMPORT_BATCH",
    "KAGGLE",
    "RAW_FILE",
    "ImportInputError",
    "ImportReport",
    "ReviewTotalsAnswer",
    "import_catalog",
]

KAGGLE: Final = "kaggle"
"""The source of the answers an import archives."""
RAW_FILE: Final = "steam_games_raw.jsonl.gz"
"""The notebook's file of store items, one line per app."""
GAMES_FILE: Final = "steam_games.csv"
"""The notebook's table of games, which holds exact review totals."""
IMPORT_BATCH: Final = 1000
"""How many answers an import puts in the archive at a time."""
_FIELDS: Final = frozenset({"appid", "store_item", "is_listed", "store_country"})
"""The fields of a raw file's line; ``is_listed`` is read by nothing (the owner's call)."""
_COLUMNS: Final = ("appid", "review_count", "positive", "negative", "counts_exact")
"""The table's columns an import reads."""
_COUNTRY: Final = re.compile(r"[A-Z]{2}")
"""A store country's code."""


class ImportInputError(ValueError):
    """The notebook's files are missing, cut short, or not the notebook's."""


class ReviewTotalsAnswer(SteamModel):
    """An app's exact review totals, as an import archives them from the notebook's table."""

    positive: StoredInt
    """Its positive reviews."""
    negative: StoredInt
    """Its negative reviews."""


@dataclass
class ImportReport:
    """What an import archived, what it skipped, and what its load found."""

    imported: Counter[str] = field(default_factory=Counter)
    """Answers read and handed to the archive, by kind and country: ``store_item BR``, …"""
    archived: int = 0
    """The answers the archive took: one no newer than the answer it holds is left out."""
    nameless: int = 0
    """Review totals for apps that no store item names, once loaded: they show without a name."""
    skipped: list[str] = field(default_factory=list)
    """Lines that aren't the notebook's, each named by its file and line, with the reason."""
    csv: bool = False
    """Whether the folder held the notebook's table, and with it the exact review totals."""
    load: LoadReport = field(default_factory=LoadReport)
    """What the load after the import did and found."""


def _now() -> datetime:
    """
    Tell the time.

    :return: The current time, in UTC.
    """
    return datetime.now(UTC)


def import_catalog(
    profile: OpenProfile,
    folder: Path,
    *,
    progress: Progress = QUIET,
    now: Callable[[], datetime] = _now,
) -> ImportReport:
    """
    Archive the notebook's store items and exact review totals, then load them.

    Every answer is dated by the time the raw file's gzip header records, since a download sets
    the files' own times to the download. The notebook writes that header when it begins the
    file, before its fetches, so the dating errs old: a fetch made since always outranks it.

    :param profile: The profile.
    :param folder: The folder that holds the notebook's files.
    :param progress: What the import tells of its progress.
    :param now: Tells the time, in UTC: a raw file dated after it is refused.
    :return: What it read, archived, skipped and loaded.
    :raise ImportInputError: When either file can't be opened, the raw file is missing,
        undated, dated in the future, not gzip, damaged or cut short, or the table can't be
        read or lacks a column; the table is read before anything is archived, and the raw
        file's batches put before damage stay.
    """
    raw, games = folder / RAW_FILE, folder / GAMES_FILE
    if not raw.is_file():
        message = f"{folder} holds no {RAW_FILE}"
        raise ImportInputError(message)
    written = _written(raw, now())
    report = ImportReport(csv=games.is_file())
    totals = _totals(games, written, report.skipped) if report.csv else []
    unknown: Counter[str] = Counter()
    with showing(progress, "Kaggle store items", None) as part:
        try:
            _put(profile, _items(raw, written, report.skipped, unknown), report, part)
        except (EOFError, OSError, zlib.error) as error:
            message = f"{RAW_FILE} is damaged or cut short: {error}"
            raise ImportInputError(message) from error
    if report.csv:
        with showing(progress, "Kaggle review totals", len(totals)) as part:
            _put(profile, totals, report, part)
    with showing(progress, "loading", None):
        report.load = load(profile.archive, profile.engine, countries=profile.settings.countries)
    if report.csv:
        report.nameless = _nameless(profile, totals)
    prefix = RAW_FILE.removesuffix(".jsonl.gz")
    report.load.unknown.update({f"{prefix}.{name}": n for name, n in unknown.items()})
    return report


def _put(
    profile: OpenProfile, answers: Iterable[Answer], report: ImportReport,
    part: Part,
) -> None:  # fmt: skip
    """
    Put answers in the archive, a batch at a time.

    :param profile: The profile.
    :param answers: The answers.
    :param report: Where they are counted.
    :param part: Where each batch is shown.
    """
    for batch in itertools.batched(answers, IMPORT_BATCH, strict=False):
        report.archived += profile.archive.put(batch)
        report.imported.update(f"{answer.kind} {answer.country}".rstrip() for answer in batch)
        part.advance(len(batch))


def _written(path: Path, now: datetime) -> datetime:
    """
    Read when the notebook began writing a gzip file, from the time its header records.

    :param path: The file.
    :param now: The current time, in UTC.
    :return: The time, in UTC.
    :raise ImportInputError: When the file can't be opened or isn't gzip, or its header
        records no time, as ``gzip -n`` writes it, or a time after *now*, which would outrank
        every fetch to come.
    """
    try:
        with path.open("rb") as file:
            header = file.read(8)
    except OSError as error:
        message = f"can't read {path.name}: {error.strerror or error}"
        raise ImportInputError(message) from error
    if header[:2] != b"\x1f\x8b":  # RFC 1952: ID1 and ID2
        message = f"{path.name} isn't gzip"
        raise ImportInputError(message)
    seconds = int.from_bytes(header[4:8], "little")  # RFC 1952: MTIME, after ID1 ID2 CM FLG
    if not seconds:
        message = f"{path.name} doesn't record when it was written"
        raise ImportInputError(message)
    when = datetime.fromtimestamp(seconds, tz=UTC)
    if when > now:
        message = f"{path.name} records a time in the future ({when:%Y-%m-%d %H:%M} UTC)"
        raise ImportInputError(message)
    return when


def _items(
    path: Path,
    written: datetime,
    skipped: MutableSequence[str],
    unknown: Counter[str],
) -> Generator[Answer]:
    """
    Read the raw file's lines as store item answers, skipping those the notebook doesn't write.

    :param path: The raw file.
    :param written: When the notebook wrote it.
    :param skipped: Where each skipped line is named.
    :param unknown: Where the fields of a line nothing reads are counted.
    :yield: Each line's store item, as Steam sent it.
    """
    with gzip.open(path) as lines:
        for number, line in enumerate(lines, start=1):
            try:
                data = json.loads(line)
            except ValueError:
                skipped.append(f"{path.name} line {number}: not JSON")
                continue
            reason = _unlike_the_notebooks(data)
            if reason:
                skipped.append(f"{path.name} line {number}: {reason}")
                continue
            unknown.update(set(data) - _FIELDS)
            body = json.dumps(data["store_item"], ensure_ascii=False)
            country = data["store_country"]
            yield Answer(KAGGLE, Kind.STORE_ITEM, str(data["appid"]), country, body, written)


def _nameless(profile: OpenProfile, totals: Iterable[Answer]) -> int:
    """
    Count the review totals for apps that no store item names, once the archive is loaded.

    A sync, or an earlier import, may have named an app this raw file lacks.

    :param profile: The open profile, loaded.
    :param totals: The review totals' answers.
    :return: How many name no app.
    """
    with profile.engine.connect() as connection:
        named = set(connection.scalars(select(App.appid).where(App.name.is_not(None))))
    return sum(int(answer.key) not in named for answer in totals)


def _unlike_the_notebooks(data: object) -> str | None:
    """
    Say how a raw file's line isn't one the notebook writes.

    :param data: The line's JSON.
    :return: The reason, or ``None`` for a line of the notebook's.
    """
    if not isinstance(data, dict) or not isinstance(data.get("store_item"), dict):
        return "no store_item"
    appid = data.get("appid")
    if not isinstance(appid, int) or appid != data["store_item"].get("id"):
        return "appid isn't its store item's id"
    country = data.get("store_country")
    if not isinstance(country, str) or not _COUNTRY.fullmatch(country):
        return "store_country isn't a country code"
    return None


def _totals(path: Path, written: datetime, skipped: MutableSequence[str]) -> list[Answer]:
    """
    Read the table's exact review totals that a store item can't give: over 100 reviews.

    :param path: The table.
    :param written: When the notebook wrote the raw file, in the same run.
    :param skipped: Where each skipped row is named.
    :return: Each total's answer, as the table's text.
    :raise ImportInputError: When the table can't be read, or lacks a column.
    """
    answers: list[Answer] = []
    try:
        file = path.open(encoding="utf-8", newline="")
    except OSError as error:
        message = f"can't read {path.name}: {error.strerror or error}"
        raise ImportInputError(message) from error
    try:
        with file:
            rows = csv.DictReader(file)
            missing = [name for name in _COLUMNS if name not in (rows.fieldnames or ())]
            if missing:
                message = f"{path.name} lacks the columns: {', '.join(missing)}"
                raise ImportInputError(message)
            for row in rows:
                if row["counts_exact"] not in {"True", "False"}:
                    skipped.append(
                        f"{path.name} line {rows.line_num}: counts_exact isn't True or False"
                    )
                    continue
                if row["counts_exact"] == "False":
                    continue
                try:
                    appid, count = int(row["appid"]), int(row["review_count"])
                except TypeError, ValueError:
                    skipped.append(
                        f"{path.name} line {rows.line_num}: appid or review_count isn't a number"
                    )
                    continue
                if count > EXACT_UP_TO:
                    answers.append(_total(appid, row, written))
    except (csv.Error, UnicodeDecodeError) as error:
        message = f"{path.name} can't be read: {error}"
        raise ImportInputError(message) from error
    return answers


def _total(appid: int, row: Mapping[str, str], written: datetime) -> Answer:
    """
    Turn a table's row into its app's review totals answer.

    :param appid: The app.
    :param row: Its row.
    :param written: When the notebook wrote it.
    :return: The answer, its counts the row's own text.
    """
    body = json.dumps({"positive": row["positive"], "negative": row["negative"]})
    return Answer(KAGGLE, Kind.REVIEW_TOTALS, str(appid), "", body, written)
