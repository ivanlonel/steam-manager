"""Tests for the Kaggle import."""

import errno
import gzip
import json
import os
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Final

import pytest
from sqlalchemy import select

from steam_manager import kaggle
from steam_manager.answers import Kind
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.reviews import AppReviewTotal
from steam_manager.kaggle import (
    GAMES_FILE,
    KAGGLE,
    RAW_FILE,
    ImportInputError,
    ReviewTotalsAnswer,
    import_catalog,
)
from steam_manager.profiles import Settings, create_profile, open_profile
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.models.base import unknown_fields
from steam_manager.sync import stale
from tests.steam_manager._progress import Recorder
from tests.steam_manager.loader._archive import recorded

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable

    from steam_manager.profiles import OpenProfile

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


@pytest.fixture(name="profile")
def profile_fixture(tmp_path: Path) -> Generator[OpenProfile]:
    """
    Open a new profile in Brazil, with the US as its fallback.

    :param tmp_path: The test's folder.
    :yield: The open profile.
    """
    settings = Settings(steamid=INDIVIDUAL_BASE + 1234, home_country="BR")
    with open_profile(create_profile(tmp_path / "data", settings)) as profile:
        yield profile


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


@pytest.fixture(name="folder")
def folder_fixture(tmp_path: Path) -> Path:
    """
    Write the notebook's files, as downloaded.

    :param tmp_path: The test's folder.
    :return: The folder that holds them.
    """
    return write_notebook(tmp_path / "kaggle")


def name_of(profile: OpenProfile, appid: int) -> str | None:
    """
    Read an app's name.

    :param profile: The profile.
    :param appid: The app.
    :return: Its name.
    """
    with profile.engine.connect() as connection:
        return connection.execute(select(App.name).where(App.appid == appid)).scalar_one()


def test_each_line_becomes_a_store_item_answer(profile: OpenProfile, folder: Path) -> None:
    """A line's store item is archived as it was sent, dated when the notebook wrote it."""
    report = import_catalog(profile, folder)

    answer = profile.archive.get(KAGGLE, Kind.STORE_ITEM, "620", "BR")
    assert answer is not None
    assert answer.fetched_at == WRITTEN
    assert json.loads(answer.body) == LINES[0]["store_item"]
    assert report.imported == Counter({"store_item BR": 2, "store_item US": 1, "review_totals": 1})
    assert report.csv is True
    assert not report.skipped


def test_only_exact_rows_above_100_reviews_import(profile: OpenProfile, folder: Path) -> None:
    """Only exact totals the store item can't give import, as the table's text."""
    rows = ("10,A,50,90,45,5,True", "20,B,5000,90,4500,500,False", "30,C,5000,90,4600,400,True")
    write_games(folder, rows)

    import_catalog(profile, folder)

    found = {
        key: profile.archive.get(KAGGLE, Kind.REVIEW_TOTALS, key) for key in ("10", "20", "30")
    }
    assert found["10"] is None
    assert found["20"] is None
    assert found["30"] is not None
    assert json.loads(found["30"].body) == {"positive": "4600", "negative": "400"}
    assert found["30"].fetched_at == WRITTEN


def test_the_import_loads_the_profile(profile: OpenProfile, folder: Path) -> None:
    """After an import, the apps and their exact totals are in the database."""
    report = import_catalog(profile, folder)

    assert name_of(profile, 620) == "Portal 2"
    with profile.engine.connect() as connection:
        totals = connection.execute(
            select(AppReviewTotal.positive, AppReviewTotal.negative, AppReviewTotal.counts_exact)
            .where(AppReviewTotal.appid == 620)
        ).one()  # fmt: skip
    assert tuple(totals) == (300000, 4000, True)
    assert report.load.loaded


def test_importing_again_archives_nothing(profile: OpenProfile, folder: Path) -> None:
    """An import counts what the archive took: everything once, nothing the second time."""
    first = import_catalog(profile, folder)

    again = import_catalog(profile, folder)

    assert (first.archived, again.archived) == (4, 0)
    assert again.imported == first.imported


def test_a_header_time_in_the_future_is_refused(profile: OpenProfile, folder: Path) -> None:
    """A raw file dated after now would outrank every fetch to come: it is refused."""
    write_raw(folder, map(json.dumps, LINES), at=WRITTEN + timedelta(days=1))

    with pytest.raises(ImportInputError, match=r"in the future \(2026-11-07 22:19 UTC\)"):
        import_catalog(profile, folder, now=lambda: WRITTEN)

    assert profile.archive.get(KAGGLE, Kind.STORE_ITEM, "620", "BR") is None


@pytest.mark.parametrize("name", [RAW_FILE, GAMES_FILE])
def test_a_file_that_cant_be_opened_is_an_input_error(
    profile: OpenProfile, folder: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A file the import can't open, as one another program locks, names the file and why."""
    opened = Path.open

    def locked(
        path: Path, mode: str = "r", encoding: str | None = None, newline: str | None = None
    ) -> IO[Any]:
        if path.name == name:
            raise PermissionError(errno.EACCES, "Permission denied")
        return opened(path, mode, encoding=encoding, newline=newline)

    monkeypatch.setattr(Path, "open", locked)

    with pytest.raises(
        ImportInputError, match=f"^can't read {re.escape(name)}: Permission denied$"
    ):
        import_catalog(profile, folder)


def test_a_raw_file_that_isnt_gzip_is_an_input_error(profile: OpenProfile, folder: Path) -> None:
    """A raw file that isn't gzip, as one saved unpacked, is refused by name."""
    (folder / RAW_FILE).write_bytes(b"not gzip at all, just text\n")

    with pytest.raises(ImportInputError, match=f"^{re.escape(RAW_FILE)} isn't gzip"):
        import_catalog(profile, folder)


def test_totals_for_apps_the_raw_file_lacks_are_counted(
    profile: OpenProfile, folder: Path
) -> None:
    """Exact totals for an app with no store item make a nameless app: the report counts them."""
    write_games(folder, (PORTAL, "30,C,5000,90,4600,400,True"))

    report = import_catalog(profile, folder)

    assert report.nameless == 1


def test_importing_again_changes_nothing(profile: OpenProfile, folder: Path) -> None:
    """Importing the same files again replaces no answer, and loads nothing."""
    import_catalog(profile, folder)
    before = sorted(profile.archive.stamps())

    again = import_catalog(profile, folder)

    assert sorted(profile.archive.stamps()) == before
    assert set(again.load.loaded) <= {"language"}  # every load names the built-in languages


def test_a_newer_file_replaces_the_answers(profile: OpenProfile, folder: Path) -> None:
    """A raw file the notebook wrote later replaces the answers of an earlier one."""
    import_catalog(profile, folder)
    renamed = notebook_line("620-BR")
    renamed["store_item"] = {**renamed["store_item"], "name": "Portal 3"}  # type: ignore[dict-item]  # ty: ignore[invalid-argument-type]  # the line's item is a mapping
    write_raw(folder, [json.dumps(renamed)], at=WRITTEN + timedelta(days=1))

    import_catalog(profile, folder)

    assert name_of(profile, 620) == "Portal 3"


def test_lines_that_arent_the_notebooks_are_skipped(profile: OpenProfile, folder: Path) -> None:
    """A line that isn't one the notebook writes is named and skipped, and the rest import."""
    lines = [
        "{",
        json.dumps({"appid": 1, "store_country": "BR"}),
        json.dumps({**notebook_line("570-BR"), "appid": 1}),
        json.dumps({**notebook_line("570-BR"), "store_country": "usa"}),
        json.dumps(LINES[0]),
    ]
    write_raw(folder, lines)

    report = import_catalog(profile, folder)

    assert report.skipped == [
        f"{RAW_FILE} line 1: not JSON",
        f"{RAW_FILE} line 2: no store_item",
        f"{RAW_FILE} line 3: appid isn't its store item's id",
        f"{RAW_FILE} line 4: store_country isn't a country code",
    ]
    assert report.imported["store_item BR"] == 1
    assert name_of(profile, 620) == "Portal 2"


def test_a_lines_field_nothing_reads_is_reported(profile: OpenProfile, folder: Path) -> None:
    """A field a line holds besides the notebook's four is counted, never dropped silently."""
    write_raw(folder, [json.dumps({**LINES[0], "x": 1})])

    report = import_catalog(profile, folder)

    assert report.load.unknown == Counter({"steam_games_raw.x": 1})


def test_a_cut_short_file_is_an_error(
    profile: OpenProfile, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A raw file a stopped download cut short ends the import, and what was put stays."""
    monkeypatch.setattr(kaggle, "IMPORT_BATCH", 1)
    raw = folder / RAW_FILE
    raw.write_bytes(raw.read_bytes()[:-100])

    with pytest.raises(ImportInputError, match=re.escape(RAW_FILE)):
        import_catalog(profile, folder)

    assert profile.archive.get(KAGGLE, Kind.STORE_ITEM, "620", "BR") is not None


def test_a_cut_short_file_fails_its_part(profile: OpenProfile, folder: Path) -> None:
    """The part reading a cut-short raw file is marked failed before it ends."""
    raw = folder / RAW_FILE
    raw.write_bytes(raw.read_bytes()[:-100])
    progress = Recorder()

    with pytest.raises(ImportInputError):
        import_catalog(profile, folder, progress=progress)

    assert progress.events[-2:] == ["fail", "end"]


def test_a_raw_file_without_its_time_is_refused(profile: OpenProfile, folder: Path) -> None:
    """A raw file whose header holds no time can't be dated, so nothing is archived."""
    write_raw(folder, map(json.dumps, LINES), at=datetime(1970, 1, 1, tzinfo=UTC))

    with pytest.raises(ImportInputError, match=re.escape(RAW_FILE)):
        import_catalog(profile, folder)

    assert not list(profile.archive.stamps())


def test_a_csv_without_the_columns_is_refused_first(profile: OpenProfile, folder: Path) -> None:
    """A table without the notebook's columns is refused before anything is archived."""
    write_games(folder, ["620,Portal 2,304000,98,300000,4000"], header=HEADER.rsplit(",", 1)[0])

    with pytest.raises(ImportInputError, match="counts_exact"):
        import_catalog(profile, folder)

    assert not list(profile.archive.stamps())


@pytest.mark.parametrize(
    "content",
    [
        f"{HEADER}\n620,{'x' * 200_000},304000,98,300000,4000,True\n".encode(),
        HEADER.encode() + b"\n620,\xff\n",
    ],
    ids=["a field over the limit", "not UTF-8"],
)  # fmt: skip
def test_an_unreadable_csv_is_refused_first(
    profile: OpenProfile, folder: Path, content: bytes
) -> None:
    """A table that can't be read is refused before anything is archived."""
    (folder / GAMES_FILE).write_bytes(content)

    with pytest.raises(ImportInputError, match=re.escape(GAMES_FILE)):
        import_catalog(profile, folder)

    assert not list(profile.archive.stamps())


@pytest.mark.parametrize("exact", ["true", "1", ""])
def test_a_row_whose_exactness_isnt_the_notebooks_is_skipped(
    profile: OpenProfile, folder: Path, exact: str
) -> None:
    """A ``counts_exact`` the notebook doesn't write is named, never read as an estimate."""
    write_games(folder, [f"30,C,5000,90,4600,400,{exact}", PORTAL])

    report = import_catalog(profile, folder)

    assert report.skipped == [f"{GAMES_FILE} line 2: counts_exact isn't True or False"]
    assert report.imported["review_totals"] == 1


def test_a_row_without_numbers_is_skipped(profile: OpenProfile, folder: Path) -> None:
    """A row whose appid or review count isn't a number is named and skipped."""
    write_games(folder, ["x,A,5000,90,4600,400,True", PORTAL])

    report = import_catalog(profile, folder)

    assert report.skipped == [f"{GAMES_FILE} line 2: appid or review_count isn't a number"]
    assert report.imported["review_totals"] == 1


@pytest.mark.parametrize("make", [True, False], ids=["an empty folder", "no folder"])
def test_a_missing_raw_file_is_refused(
    profile: OpenProfile, tmp_path: Path, *, make: bool
) -> None:
    """Without the raw file there is nothing to import."""
    folder = tmp_path / "empty"
    if make:
        folder.mkdir()

    with pytest.raises(ImportInputError, match=re.escape(RAW_FILE)):
        import_catalog(profile, folder)


def test_the_csv_is_optional(profile: OpenProfile, folder: Path) -> None:
    """The raw file alone imports, without exact totals."""
    (folder / GAMES_FILE).unlink()

    report = import_catalog(profile, folder)

    assert report.csv is False
    assert "review_totals" not in report.imported
    assert name_of(profile, 620) == "Portal 2"


def test_an_import_leaves_the_sync_its_fetches(profile: OpenProfile, folder: Path) -> None:
    """An imported answer is no fetch of the sync's: the sync still fetches the app."""
    import_catalog(profile, folder)

    stale_keys = stale(
        profile.archive,
        Kind.STORE_ITEM,
        ["620"],
        country="BR",
        max_age=timedelta(days=30),
        now=WRITTEN,
    )

    assert stale_keys == ["620"]


def test_the_import_reports_its_parts(profile: OpenProfile, folder: Path) -> None:
    """An import shows its two parts, then the load, one after another."""
    progress = Recorder()

    import_catalog(profile, folder, progress=progress)

    assert progress.events == [
        "begin Kaggle store items: None",
        "advance 3",
        "end",
        "begin Kaggle review totals: 1",
        "advance 1",
        "end",
        "begin loading: None",
        "end",
    ]


def test_review_totals_model_reads_text_counts() -> None:
    """The counts an import archives as the CSV's text are read as numbers."""
    answer = ReviewTotalsAnswer.model_validate_json('{"positive": "305472", "negative": "4100"}')

    assert (answer.positive, answer.negative) == (305472, 4100)
    assert unknown_fields(answer) == []
