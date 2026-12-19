"""
Exporting a table or a report: CSV, TSV, JSON and JSON Lines, and Parquet or Excel with an extra.

A name is exported only when the database holds a table or a view of that name, so no other
text reaches the query. The text formats stream their rows; Parquet holds them in memory.
"""

import codecs
import csv
import json
import logging
from enum import StrEnum
from functools import partial
from importlib import import_module
from typing import IO, TYPE_CHECKING, Any, Final

from sqlalchemy import select, table, text
from sqlalchemy.exc import DBAPIError

lazy from steam_manager.browse.grid import guarded, names_alone, query_error, select_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from sqlalchemy import Connection, Engine

    from steam_manager.presets import GridPreset

__all__ = [
    "EXCEL_ROWS",
    "Format",
    "MissingExtraError",
    "NoColumnsError",
    "TooManyRowsError",
    "UnknownNameError",
    "check_extra",
    "declared_types",
    "export",
    "export_rows",
    "exportable",
    "preset_columns",
]

EXCEL_ROWS: Final = 1_048_575
"""The rows an Excel sheet holds below its header row."""

_LOGGER: Final = logging.getLogger(__name__)
_CUT: Final = -2
"""What xlsxwriter returns for text it cut to a cell's 32,767 characters."""

_NAMES: Final = text(
    "SELECT name FROM sqlite_schema"
    " WHERE type IN ('table', 'view') AND substr(name, 1, 7) != 'sqlite_'"
)


class Format(StrEnum):
    """A format a table or a report exports in, named as its file extension is."""

    CSV = "csv"
    """Comma-separated values, after a header row."""
    TSV = "tsv"
    """Tab-separated values, after a header row."""
    JSON = "json"
    """One JSON array, an object per row."""
    JSONL = "jsonl"
    """JSON Lines: an object per line."""
    PARQUET = "parquet"
    """Apache Parquet; needs the ``parquet`` extra."""
    XLSX = "xlsx"
    """An Excel workbook of one sheet; needs the ``excel`` extra."""


class UnknownNameError(ValueError):
    """The name to export is neither a table nor a report."""

    def __init__(self, name: str, names: Iterable[str]) -> None:
        """
        Name the tables and reports there are.

        :param name: The name asked for.
        :param names: The names that can be exported.
        """
        super().__init__(f"no table or report {name!r}; they are: {', '.join(names)}")


class NoColumnsError(ValueError):
    """A preset names columns, and the table or report has none of them."""

    def __init__(self, name: str, missing: Iterable[str]) -> None:
        """
        Name the columns the preset names.

        :param name: The table or report.
        :param missing: The columns the preset names.
        """
        super().__init__(f"{name} has none of the columns the preset names: {', '.join(missing)}")


class MissingExtraError(RuntimeError):
    """A format needs an extra that isn't installed."""

    def __init__(self, extra: str) -> None:
        """
        Name what to install.

        :param extra: The extra the format needs.
        """
        super().__init__(f"this format needs the {extra} extra: install steam-manager[{extra}]")


_EXTRAS: Final = {Format.PARQUET: ("pyarrow", "parquet"), Format.XLSX: ("xlsxwriter", "excel")}
"""The module each format that needs an extra imports, and the extra that installs it."""


def check_extra(fmt: Format) -> None:
    """
    Check that a format's extra is installed, so a command can refuse before it does anything.

    The extra's module is imported: one installed but broken, as a DLL that won't load, is
    refused as missing.

    :param fmt: The format.
    :raise MissingExtraError: When the format needs an extra that isn't installed, or can't be
        imported.
    """
    if fmt in _EXTRAS:
        module, extra = _EXTRAS[fmt]
        try:
            import_module(module)
        except ImportError as error:
            raise MissingExtraError(extra) from error


class TooManyRowsError(ValueError):
    """A table or a report has more rows than an Excel sheet holds."""

    def __init__(self, rows: int, limit: int) -> None:
        """
        Name the rows and the limit.

        :param rows: The rows to export.
        :param limit: The rows a sheet holds.
        """
        super().__init__(f"{rows} rows don't fit an Excel sheet's {limit}: export CSV or Parquet")


def exportable(engine: Engine) -> list[str]:
    """
    List what can be exported: every table and view the database holds but SQLite's own.

    :param engine: The profile database.
    :return: The names, sorted: the Steam tables and the reports' views.
    """
    with engine.connect() as connection:
        return sorted(connection.scalars(_NAMES))


def _text(output: IO[bytes]) -> codecs.StreamWriter:
    """
    Write text on a binary output, in UTF-8.

    Unlike a text wrapper, the writer neither buffers nor owns the output: a write that fails,
    to a pipe its reader closed, leaves nothing behind that writes or closes it later.

    :param output: The binary output.
    :return: A text stream over it.
    """
    return codecs.getwriter("utf-8")(output)


def _delimited(
    columns: Sequence[str], rows: Iterable[Sequence[Any]], output: IO[bytes], *, delimiter: str
) -> int:
    """
    Write a header row, then the rows, as delimited values.

    :param columns: The column names.
    :param rows: The rows.
    :param output: Where they go.
    :param delimiter: What separates the values.
    :return: The rows written.
    """
    writer = csv.writer(_text(output), delimiter=delimiter)
    writer.writerow(columns)
    written = 0
    for written, row in enumerate(rows, 1):  # noqa: B007  # written counts the rows
        writer.writerow(row)
    return written


def _json(
    columns: Sequence[str], rows: Iterable[Sequence[Any]], output: IO[bytes], *, lines: bool
) -> int:
    """
    Write the rows as JSON objects: one array of them, or one per line.

    :param columns: The column names, the objects' keys.
    :param rows: The rows.
    :param output: Where they go.
    :param lines: Whether to write JSON Lines instead of one array.
    :return: The rows written.
    """
    stream = _text(output)
    written = 0
    for written, row in enumerate(rows, 1):
        # ASCII, as json writes by default: a raw U+2028, which some store names hold, is a
        # line break to str.splitlines and to some JSON Lines readers.
        line = json.dumps(dict(zip(columns, row, strict=True)))
        if lines:
            stream.write(f"{line}\n")
        else:
            stream.write(f"{',' if written > 1 else '['}\n{line}")
    if not lines:
        stream.write("\n]\n" if written else "[]\n")
    return written


def _arrow_type(declared: str) -> str:
    """
    Name the Arrow type of a column's values from its declared type.

    A type holding ``INT`` gives ``int64``, and one holding ``REAL``, ``FLOAT`` or ``DOUBLE``
    gives ``float64``; anything else gives text. Unlike SQLite's affinity, ``NUMERIC`` and
    ``BLOB`` are text, and the shortened float spellings SQLite also reads aren't matched: the
    tables and reports declare only ``INTEGER``, ``REAL`` and ``TEXT``.

    :param declared: The declared type, such as ``INTEGER``.
    :return: ``int64``, ``float64`` or ``string``.
    """
    kind = declared.upper()
    if "INT" in kind:
        return "int64"
    if any(real in kind for real in ("REAL", "FLOAT", "DOUBLE")):
        return "float64"
    return "string"


def _parquet(
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    output: IO[bytes],
    *,
    declared: Sequence[str],
) -> int:
    """
    Write the rows as Parquet, from memory.

    A column no row fills takes its declared type, so the file's schema doesn't change once a
    row does.

    :param columns: The column names.
    :param rows: The rows.
    :param output: Where they go.
    :param declared: Each column's declared type.
    :return: The rows written.
    """
    import pyarrow as pa  # noqa: PLC0415  # the core runs without the extra
    import pyarrow.parquet as pq  # noqa: PLC0415  # the core runs without the extra

    # ponytail: the rows are held in memory; the full catalog, about 200,000 rows, fits. Write
    # in batches with pyarrow.parquet.ParquetWriter if a table ever doesn't.
    held = list(rows)
    data = {}
    for place, (column, kind) in enumerate(zip(columns, declared, strict=True)):
        array = pa.array([row[place] for row in held])
        if pa.types.is_null(array.type):
            array = array.cast(pa.type_for_alias(_arrow_type(kind)))
        data[column] = array
    pq.write_table(pa.table(data), output)
    return len(held)


def _xlsx(columns: Sequence[str], rows: Iterable[Sequence[Any]], output: IO[bytes]) -> int:
    """
    Write a header row, then the rows, as an Excel sheet, a row at a time.

    Text longer than a cell holds is cut to 32,767 characters, and the cells cut are logged.

    :param columns: The column names.
    :param rows: The rows.
    :param output: Where they go.
    :return: The rows written.
    :raise OSError: When the workbook can't be written, as xlsxwriter's error wraps it.
    """
    import xlsxwriter  # noqa: PLC0415  # the core runs without the extra
    import xlsxwriter.exceptions  # noqa: PLC0415  # the core runs without the extra

    # Text stays text: a store name starting with "=" is no formula, and a URL is no link.
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    workbook = xlsxwriter.Workbook(output, options)
    sheet = workbook.add_worksheet()
    sheet.write_row(0, 0, columns)
    written = cut = 0
    for written, row in enumerate(rows, 1):
        # A cell at a time: write_row stops at a cell it cuts, dropping the rest of the row.
        for place, value in enumerate(row):
            cut += sheet.write(written, place, value) == _CUT
    try:
        workbook.close()
    except xlsxwriter.exceptions.FileCreateError as error:
        raise error.args[0] from None  # the OSError it wraps, which callers already handle
    if cut:
        _LOGGER.warning(
            "%d cell%s cut to Excel's 32,767 characters; CSV keeps them whole",
            cut,
            "" if cut == 1 else "s",
        )
    return written


type _Writer = Callable[[Sequence[str], Iterable[Sequence[Any]], IO[bytes]], int]

_DECLARED: Final = text(
    "SELECT name, type FROM pragma_table_xinfo(:name) WHERE hidden != 1 ORDER BY cid"
)
"""Each column's declared type, in order: table_xinfo, as table_info leaves out generated ones."""
_WRITERS: Final[dict[Format, _Writer]] = {
    Format.CSV: partial(_delimited, delimiter=","),
    Format.TSV: partial(_delimited, delimiter="\t"),
    Format.JSON: partial(_json, lines=False),
    Format.JSONL: partial(_json, lines=True),
    Format.XLSX: _xlsx,
}


def declared_types(connection: Connection, name: str) -> dict[str, str]:
    """
    Read the declared type of each column of a table or a view.

    :param connection: A connection to the profile database.
    :param name: The table or view.
    :return: Each column's declared type by its name, in order; generated columns included.
    """
    return dict(connection.execute(_DECLARED, {"name": name}).all())


def export_rows(  # the query, its format and output, and how Parquet and Excel take it
    connection: Connection,
    statement: str,
    fmt: Format,
    output: IO[bytes],
    *,
    declared: Sequence[str],
    excel_rows: int = EXCEL_ROWS,
) -> int:
    """
    Export the rows a query selects.

    :param connection: A connection to the profile database.
    :param statement: The query: one ``SELECT``, run as written.
    :param fmt: The format.
    :param output: Where it goes, opened for binary writing; it stays open.
    :param declared: Each selected column's declared type, in order: Parquet types a column no
        row fills by it.
    :param excel_rows: The rows an Excel sheet holds below its header.
    :return: The rows written.
    :raise TooManyRowsError: When Excel is asked for more rows than a sheet holds; nothing is
        written.
    :raise MissingExtraError: When the format needs an extra that isn't installed.
    """
    check_extra(fmt)
    if fmt is Format.XLSX:
        counting = f"SELECT count(*) FROM (\n{statement}\n)"  # noqa: S608  # the caller's query
        rows = connection.exec_driver_sql(counting).scalar_one()
        if rows > excel_rows:
            raise TooManyRowsError(rows, excel_rows)
    # Parquet is the one format that types its columns.
    writer = partial(_parquet, declared=declared) if fmt is Format.PARQUET else _WRITERS[fmt]
    result = connection.exec_driver_sql(statement)
    return writer(list(result.keys()), result, output)


def preset_columns(
    types: Mapping[str, str], preset: GridPreset, *, name: str
) -> tuple[list[str], list[str]]:
    """
    Match the columns a preset names to a table's, whatever their case, each once.

    :param types: The table's columns, by name, as :func:`declared_types` gives them.
    :param preset: The preset.
    :param name: The table or report, which the error names.
    :return: The columns to export, in the preset's order and as the table spells them, or every
        one when the preset names none; and the names the table lacks, each once.
    :raise NoColumnsError: When the preset names columns and the table has none of them.
    """
    # SQLite takes a column's name in any case, so the grid's ``APPID`` is ``appid``.
    spelled = {column.lower(): column for column in types}
    found = [spelled.get(column.lower()) for column in preset.columns]
    columns = list(dict.fromkeys(match for match in found if match is not None))
    missing = list(
        dict.fromkeys(
            asked for asked, match in zip(preset.columns, found, strict=True) if match is None
        )
    )
    if preset.columns and not columns:
        raise NoColumnsError(name, missing)
    return columns or list(types), missing


def export(  # the table, its format and output, the preset, and how Excel takes it
    engine: Engine,
    name: str,
    fmt: Format,
    output: IO[bytes],
    *,
    preset: GridPreset | None = None,
    excel_rows: int = EXCEL_ROWS,
) -> int:
    """
    Export a table or a report, whole or as a preset of its grid keeps it.

    :param engine: The profile database.
    :param name: The table's or the report's name, as :func:`exportable` lists it.
    :param fmt: The format.
    :param output: Where it goes, opened for binary writing; it stays open.
    :param preset: The filter, order and columns, run as the grid runs them, allowed only to
        read; its columns as :func:`preset_columns` matches them.
    :param excel_rows: The rows an Excel sheet holds below its header.
    :return: The rows written.
    :raise UnknownNameError: When the name is neither a table nor a report; nothing runs.
    :raise TooManyRowsError: When Excel is asked for more rows than a sheet holds; nothing is
        written.
    :raise MissingExtraError: When the format needs an extra that isn't installed.
    :raise steam_manager.browse.sql.QueryError: When the preset's filter or order is refused, by
        the grid's checks or by SQLite; the message says why.
    :raise NoColumnsError: When the table has none of the columns the preset names.
    """
    check_extra(fmt)
    names = exportable(engine)
    if name not in names:
        raise UnknownNameError(name, names)
    with engine.connect() as connection:
        types = declared_types(connection, name)
        if preset is None:
            every_row = str(select(text("*")).select_from(table(name)).compile(engine))
            return export_rows(
                connection,
                every_row,
                fmt,
                output,
                declared=list(types.values()),
                excel_rows=excel_rows,
            )
        columns, _ = preset_columns(types, preset, name=name)
        kept = select_text(name, columns=columns, where=preset.where, order=preset.order)
        declared = [types[column] for column in columns]
        try:
            # A quoted name no column has, as a header filter writes, would be text in each row.
            with guarded(connection, seconds=None), names_alone(connection):
                return export_rows(
                    connection, kept, fmt, output, declared=declared, excel_rows=excel_rows
                )
        except DBAPIError as error:
            # Without a time limit nothing interrupts it, so the limit named is never read.
            raise query_error(error, 0) from error
