"""Tests for exporting a table or a report, in each format."""

import csv
import io
import json
import sys
import zipfile
from typing import TYPE_CHECKING, Final

import pyarrow.parquet
import pytest
from sqlalchemy import func, select, table, text

from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.export import (
    Format,
    MissingExtraError,
    NoColumnsError,
    TooManyRowsError,
    UnknownNameError,
    check_extra,
    declared_types,
    export,
    export_rows,
    exportable,
)
from steam_manager.presets import GridPreset
from steam_manager.profiles import ARCHIVE_FILE, Settings, create_profile, open_profile
from steam_manager.steam.community import INDIVIDUAL_BASE
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from sqlalchemy import Engine

STEAMID: Final = INDIVIDUAL_BASE + 1234
"""The profile's SteamID64."""


@pytest.fixture(name="engine")
def engine_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Open a profile database with Portal 2 loaded.

    :param tmp_path: The data folder.
    :yield: Its engine.
    """
    folder = create_profile(tmp_path, Settings(steamid=STEAMID, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with open_profile(folder) as profile:
        yield profile.engine


def count(engine: Engine, name: str) -> int:
    """
    Count a table's or a view's rows.

    :param engine: The database.
    :param name: The table or view.
    :return: How many rows it has.
    """
    with engine.connect() as connection:
        return connection.execute(select(func.count()).select_from(table(name))).scalar_one()


def exported(engine: Engine, name: str, fmt: Format) -> bytes:
    """
    Export a table or a view into memory.

    :param engine: The database.
    :param name: The table or view.
    :param fmt: The format.
    :return: What was written.
    """
    output = io.BytesIO()
    export(engine, name, fmt, output)
    return output.getvalue()


def test_exportable_lists_the_tables_and_the_reports(engine: Engine) -> None:
    """Every table and every report can be exported, and SQLite's own tables can't."""
    names = exportable(engine)

    assert {"app", "app_tag", "v_games", "v_wishlist"} <= set(names)
    assert names == sorted(names)
    assert not [name for name in names if name.startswith("sqlite_")]


def test_csv_has_a_header_and_every_row(engine: Engine) -> None:
    """CSV starts with the column names, then one line per row; the rows written are returned."""
    output = io.BytesIO()

    written = export(engine, "app_tag", Format.CSV, output)

    rows = list(csv.reader(io.StringIO(output.getvalue().decode("utf-8"))))
    assert rows[0][:2] == ["appid", "tagid"]
    assert len(rows) - 1 == written == count(engine, "app_tag") > 1


def test_tsv_uses_tabs(engine: Engine) -> None:
    """TSV separates the columns with tabs."""
    lines = exported(engine, "app_tag", Format.TSV).decode("utf-8").splitlines()

    assert lines[0].split("\t")[:2] == ["appid", "tagid"]
    assert len(lines) - 1 == count(engine, "app_tag")


def test_json_is_one_array_of_objects(engine: Engine) -> None:
    """JSON is one array, an object per row keyed by column."""
    rows = json.loads(exported(engine, "app_tag", Format.JSON))

    assert len(rows) == count(engine, "app_tag")
    assert rows[0]["appid"] == 620


def test_jsonl_is_one_object_per_line(engine: Engine) -> None:
    """JSON Lines is one object per line."""
    lines = exported(engine, "app_tag", Format.JSONL).decode("utf-8").splitlines()

    assert len(lines) == count(engine, "app_tag")
    assert json.loads(lines[0])["appid"] == 620


def test_a_report_exports_like_a_table(engine: Engine) -> None:
    """A report's view exports as a table does."""
    rows = list(csv.reader(io.StringIO(exported(engine, "v_games", Format.CSV).decode("utf-8"))))

    assert len(rows) - 1 == count(engine, "v_games")


def test_parquet_reads_back(engine: Engine) -> None:
    """Parquet reads back with every row and column."""
    read = pyarrow.parquet.read_table(io.BytesIO(exported(engine, "app_tag", Format.PARQUET)))

    assert read.num_rows == count(engine, "app_tag")
    assert read.column_names[:2] == ["appid", "tagid"]


@pytest.mark.parametrize(
    ("name", "column", "declared"),
    [
        ("v_games", "hltb_story_minutes", pyarrow.int64()),
        ("v_achievement_status", "percentage", pyarrow.float64()),  # empty without a sign-in
        ("v_achievement_status", "name", pyarrow.string()),
    ],
)
def test_parquet_types_a_column_no_row_fills(
    engine: Engine, name: str, column: str, declared: pyarrow.DataType
) -> None:
    """A column no row fills takes its declared type, the one it has once a row fills it."""
    read = pyarrow.parquet.read_table(io.BytesIO(exported(engine, name, Format.PARQUET)))

    assert read.schema.field(column).type == declared
    assert not [field.name for field in read.schema if pyarrow.types.is_null(field.type)]


def test_every_table_and_report_exports_as_parquet(engine: Engine) -> None:
    """Each name exports as Parquet, a generated column, such as discount_pct, included."""
    for name in exportable(engine):
        read = pyarrow.parquet.read_table(io.BytesIO(exported(engine, name, Format.PARQUET)))

        assert read.num_rows == count(engine, name), name


def test_xlsx_reads_back(engine: Engine) -> None:
    """Excel's sheet holds a header row, then a row per row."""
    with zipfile.ZipFile(io.BytesIO(exported(engine, "app_tag", Format.XLSX))) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")

    assert sheet.count(b"<row ") == count(engine, "app_tag") + 1


def test_a_presets_columns_go_once_each_in_the_tables_spelling(engine: Engine) -> None:
    """A column a preset names in another case, or twice, goes once, as the table spells it."""
    preset = GridPreset(columns=("name", "APPID", "name"))
    as_csv, as_json = io.BytesIO(), io.BytesIO()

    export(engine, "app", Format.CSV, as_csv, preset=preset)
    export(engine, "app", Format.JSON, as_json, preset=preset)

    assert next(csv.reader(io.StringIO(as_csv.getvalue().decode("utf-8")))) == ["name", "appid"]
    assert list(json.loads(as_json.getvalue())[0]) == ["name", "appid"]


def test_a_preset_whose_columns_are_all_gone_is_refused(engine: Engine) -> None:
    """A preset none of whose columns the table has exports nothing, naming them."""
    output = io.BytesIO()

    with pytest.raises(NoColumnsError) as caught:
        export(engine, "app", Format.CSV, output, preset=GridPreset(columns=("nope", "gone")))

    assert str(caught.value) == "app has none of the columns the preset names: nope, gone"
    assert output.getvalue() == b""


def test_export_runs_a_preset_to_parquet(engine: Engine) -> None:
    """A preset's rows and columns go to Parquet, typed as the table declares when none is kept."""
    kept, none = io.BytesIO(), io.BytesIO()
    columns = ("appid", "name")

    export(
        engine,
        "app",
        Format.PARQUET,
        kept,
        preset=GridPreset(where="appid = 620", columns=columns),
    )
    export(
        engine, "app", Format.PARQUET, none, preset=GridPreset(where="appid = 0", columns=columns)
    )

    read = pyarrow.parquet.read_table(io.BytesIO(kept.getvalue()))
    assert read.to_pylist() == [{"appid": 620, "name": "Portal 2"}]
    empty = pyarrow.parquet.read_table(io.BytesIO(none.getvalue()))
    assert (empty.column_names, empty.schema.types) == (
        ["appid", "name"],
        [pyarrow.int64(), pyarrow.string()],
    )


def test_an_unknown_name_is_refused(engine: Engine) -> None:
    """A name that isn't a table or a report is refused with the names, and no SQL runs."""
    with pytest.raises(UnknownNameError, match="app_tag") as caught:
        exported(engine, "app; DROP TABLE app", Format.CSV)

    assert "app; DROP TABLE app" in str(caught.value)
    assert count(engine, "app") > 0


def test_excel_past_its_rows_is_refused(engine: Engine) -> None:
    """A table past Excel's rows is refused before anything is written, never cut short."""
    output = io.BytesIO()

    with pytest.raises(TooManyRowsError, match=str(count(engine, "app_tag"))):
        export(engine, "app_tag", Format.XLSX, output, excel_rows=1)

    assert output.getvalue() == b""


@pytest.mark.parametrize(
    ("fmt", "module", "extra"),
    [(Format.PARQUET, "pyarrow", "parquet"), (Format.XLSX, "xlsxwriter", "excel")],
)
def test_a_missing_extra_is_named(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, fmt: Format, module: str, extra: str
) -> None:
    """Parquet and Excel need an extra; without it, the error names the extra to install."""
    monkeypatch.setitem(sys.modules, module, None)

    with pytest.raises(MissingExtraError, match=rf"steam-manager\[{extra}\]"):
        exported(engine, "app_tag", fmt)


@pytest.mark.parametrize(
    ("fmt", "module", "extra"),
    [(Format.PARQUET, "pyarrow", "parquet"), (Format.XLSX, "xlsxwriter", "excel")],
)
def test_check_extra(
    monkeypatch: pytest.MonkeyPatch, fmt: Format, module: str, extra: str
) -> None:
    """A format's extra is checked before anything runs; a text format needs none."""
    check_extra(fmt)
    check_extra(Format.CSV)
    monkeypatch.setitem(sys.modules, module, None)

    with pytest.raises(MissingExtraError, match=rf"steam-manager\[{extra}\]"):
        check_extra(fmt)


def test_excel_cuts_a_long_text_and_says_so(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Text past Excel's limit for a cell is cut and counted; the row's other cells stay."""
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE long (first TEXT, second TEXT)"))
        connection.execute(
            text("INSERT INTO long VALUES (:first, 'kept')"), {"first": "x" * 40_000}
        )

    with zipfile.ZipFile(io.BytesIO(exported(engine, "long", Format.XLSX))) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")

    assert b"kept" in sheet
    assert "1 cell cut to Excel's 32,767 characters" in caplog.text


def test_excel_keeps_text_that_looks_like_a_formula_as_text(engine: Engine) -> None:
    """A name a spreadsheet would read as a formula, such as one starting with "=", stays text."""
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE named (name TEXT)"))
        connection.execute(text("INSERT INTO named VALUES ('=1+1'), ('@SUM(A1)')"))

    with zipfile.ZipFile(io.BytesIO(exported(engine, "named", Format.XLSX))) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")

    assert b"<f>" not in sheet
    assert b"=1+1" in sheet
    assert b"@SUM(A1)" in sheet


def test_jsonl_keeps_a_row_on_its_line(engine: Engine) -> None:
    """A store name holding U+2028, as four in the catalog do, splits no line, for any reader."""
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE named (name TEXT)"))
        connection.execute(text("INSERT INTO named VALUES (:name)"), {"name": "Part\u2028Two"})

    lines = exported(engine, "named", Format.JSONL).decode("utf-8").splitlines()

    assert [json.loads(line)["name"] for line in lines] == ["Part\u2028Two"]


def test_export_rows_takes_a_statement(engine: Engine) -> None:
    """A statement's rows export with its columns, in its order, as text and as Parquet."""
    statement = 'SELECT "tagid", "appid" FROM "app_tag" WHERE "tagid" > 0 ORDER BY "tagid" DESC'
    with engine.connect() as connection:
        expected = [tuple(row) for row in connection.exec_driver_sql(statement)]
        types = declared_types(connection, "app_tag")
        declared = [types["tagid"], types["appid"]]
        text_output, parquet_output = io.BytesIO(), io.BytesIO()
        written = export_rows(connection, statement, Format.CSV, text_output, declared=declared)
        export_rows(connection, statement, Format.PARQUET, parquet_output, declared=declared)

    rows = list(csv.reader(io.StringIO(text_output.getvalue().decode("utf-8"))))
    assert rows[0] == ["tagid", "appid"]
    assert [(int(tagid), int(appid)) for tagid, appid in rows[1:]] == expected
    assert written == len(expected) > 1
    read = pyarrow.parquet.read_table(parquet_output)
    assert read.column_names == ["tagid", "appid"]
    assert read.column("tagid").to_pylist() == [tagid for tagid, _ in expected]


def test_export_rows_counts_a_statement_for_excel(engine: Engine) -> None:
    """Excel is refused a statement whose rows outnumber a sheet's, before anything is written."""
    output = io.BytesIO()

    with engine.connect() as connection, pytest.raises(TooManyRowsError):
        export_rows(
            connection, 'SELECT * FROM "app_tag"', Format.XLSX, output, declared=(), excel_rows=1
        )
    assert not output.getvalue()


def test_declared_types_name_each_column(engine: Engine) -> None:
    """Each column's declared type is read by its name, in order, generated columns included."""
    with engine.connect() as connection:
        tags = declared_types(connection, "app_tag")
        prices = declared_types(connection, "offer_price")

    assert list(tags)[:2] == ["appid", "tagid"]
    assert tags["appid"] == "INTEGER"
    assert "discount_pct" in prices
