"""Tests for what the tracking statuses and the custom lists share."""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import insert

from steam_manager.db.schema.apps import App
from steam_manager.organize.common import (
    ImportFileError,
    UserDataError,
    app_count,
    clean_name,
    read_csv,
    unknown_apps,
)

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy import Engine


def test_an_error_is_told_with_its_advice() -> None:
    """The line that tells an error ends with what to do about it, when that is known."""
    assert UserDataError("no", advice="do that").told == "no: do that"
    assert UserDataError("no").told == "no"


def test_apps_counts_in_words() -> None:
    """A count of apps reads as English does."""
    assert [app_count(count) for count in (0, 1, 2)] == ["0 apps", "1 app", "2 apps"]


def test_a_name_loses_its_surrounding_spaces() -> None:
    """A name is kept as typed, but for the spaces around it."""
    assert clean_name("  Co-op games ", "custom list") == "Co-op games"


def test_a_name_must_not_be_empty() -> None:
    """A name of spaces alone is no name, and the error says what needs one."""
    with pytest.raises(ValueError, match=r"^a custom list needs a name$"):
        clean_name("   ", "custom list")


# Bidi controls too, though Unicode files them as formatting: they reorder what a terminal shows.
@pytest.mark.parametrize("control", ["\x1b", "\t", "\x7f", "\x85", "\u202e", "\u2066", "\u200f"])
def test_a_name_holding_a_control_character_is_refused(control: str) -> None:
    """A control character, such as a terminal's escape, has no place in a name."""
    name = f"Co{control}op"

    with pytest.raises(UserDataError) as error:
        clean_name(name, "custom list")

    assert str(error.value) == (
        f"a custom list's name can't hold a control character, as {name!r} does"
    )


def test_unknown_apps_are_those_no_sync_fetched(engine: Engine) -> None:
    """An app without a row in the database is unknown, each named once and in order."""
    with engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])

    assert unknown_apps(engine, [999, 620, 440, 999]) == [440, 999]


def test_a_csv_is_read_by_column_with_its_line_numbers(tmp_path: Path) -> None:
    """Rows come with the line each starts on and their cells by column; blank rows are skipped."""
    path = tmp_path / "apps.csv"
    path.write_bytes(b'appid,note\n620,"two\nlines"\n\n440\n')

    table = read_csv(path)

    assert table.header == ("appid", "note")
    assert table.rows == [
        (2, {"appid": "620", "note": "two\nlines"}),
        (5, {"appid": "440", "note": ""}),
    ]


@pytest.mark.parametrize(
    "content",
    [b"\xef\xbb\xbfappid;note\r\n620;a,b\r\n", b"appid\tnote\n620\ta,b\n"],
    ids=["excel", "tsv"],
)
def test_the_separator_and_a_bom_are_found(tmp_path: Path, content: bytes) -> None:
    """Excel's byte order mark and semicolons, or tabs, are read as such: a comma is a cell's."""
    path = tmp_path / "apps.csv"
    path.write_bytes(content)

    table = read_csv(path)

    assert (table.header, table.rows) == (
        ("appid", "note"),
        [(2, {"appid": "620", "note": "a,b"})],
    )


def test_a_single_column_is_read_with_commas(tmp_path: Path) -> None:
    """A header of one column has no separator to find: the comma is taken."""
    path = tmp_path / "apps.csv"
    path.write_bytes(b"appid\n620\n")

    table = read_csv(path)

    assert (table.header, table.rows) == (("appid",), [(2, {"appid": "620"})])


def test_a_file_that_isnt_utf8_is_refused(tmp_path: Path) -> None:
    """A file in another encoding, as Excel's plain CSV is, says how to save it."""
    path = tmp_path / "apps.csv"
    path.write_bytes("appid,note\n620,jogando é\n".encode("cp1252"))

    with pytest.raises(
        ImportFileError, match=r"apps\.csv isn't UTF-8 text: save it as CSV UTF-8$"
    ):
        read_csv(path)


def test_an_empty_file_or_a_folder_is_refused(tmp_path: Path) -> None:
    """A file with no header, or a path that can't be read as a file, is named."""
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")

    with pytest.raises(ImportFileError, match=r"empty\.csv is empty: it needs a header line"):
        read_csv(empty)
    with pytest.raises(ImportFileError, match=r"^can't read "):
        read_csv(tmp_path)


def test_a_missing_column_is_named(tmp_path: Path) -> None:
    """A file without a column the import needs names it, and every column needed."""
    path = tmp_path / "apps.csv"
    path.write_text("appid,status\n620,playing\n", encoding="utf-8")

    with pytest.raises(
        ImportFileError,
        match=r"has no column tracking_status; it needs appid and tracking_status$",
    ):
        read_csv(path).require("appid", "tracking_status")


def test_old_mac_line_endings_are_read(tmp_path: Path) -> None:
    """A file whose lines end in a carriage return alone, as Excel for Mac can save, reads."""
    path = tmp_path / "apps.csv"
    path.write_bytes(b"appid,note\r620,a\r440,b\r")

    table = read_csv(path)

    assert table.rows == [(2, {"appid": "620", "note": "a"}), (3, {"appid": "440", "note": "b"})]


def test_a_row_the_csv_reader_refuses_is_named(tmp_path: Path) -> None:
    """A row Python's CSV reader can't read, such as an oversized cell, is one error naming it."""
    path = tmp_path / "apps.csv"
    path.write_bytes(b"appid,note\n620," + b"x" * 140_000 + b"\n")

    with pytest.raises(ImportFileError, match=r"apps\.csv: line 2: field larger than field limit"):
        read_csv(path)


def test_a_column_named_twice_is_refused(tmp_path: Path) -> None:
    """A file naming a column twice is refused, since either could be the one meant."""
    path = tmp_path / "apps.csv"
    path.write_bytes(b"appid,tracking_status,appid\n620,playing,440\n")

    with pytest.raises(ImportFileError, match=r"apps\.csv names the column appid twice$"):
        read_csv(path)


def test_columns_without_a_name_are_ignored(tmp_path: Path) -> None:
    """Empty header cells, as a spreadsheet can leave at a row's end, are no columns."""
    path = tmp_path / "apps.csv"
    path.write_bytes(b"appid,note,,\n620,a,,\n")

    assert read_csv(path).rows == [(2, {"appid": "620", "note": "a", "": ""})]
