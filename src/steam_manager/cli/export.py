"""The ``export`` command: a table or a report, to a file or standard output."""

import errno
import glob
import os
import sys
import tempfile
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
lazy from pathlib import Path  # cyclopts reads the annotations of a command

from steam_manager.actions.summaries import load_summary
from steam_manager.browse.grid import grid_presets
from steam_manager.browse.sql import QueryError
from steam_manager.cli.common import fail, shown_opening
from steam_manager.export import (
    Format,
    MissingExtraError,
    NoColumnsError,
    TooManyRowsError,
    UnknownNameError,
    check_extra,
    declared_types,
    export,
    exportable,
    preset_columns,
)
from steam_manager.loader import LoadReport
from steam_manager.organize.common import UserDataError
from steam_manager.presets import find_preset
from steam_manager.profiles import open_profile

if TYPE_CHECKING:
    from cyclopts import App
    from sqlalchemy import Engine

    from steam_manager.actions.context import Context
    from steam_manager.presets import GridPreset
    from steam_manager.profiles import OpenProfile

__all__ = ["register"]

_BINARY: Final = frozenset({Format.PARQUET, Format.XLSX})
"""The formats that aren't text, which standard output doesn't take."""
_PART_AGE: Final = timedelta(days=1)


def _format(output: Path | None) -> Format | None:
    """
    Pick the format a file's extension names, or CSV for standard output.

    :param output: The file, or ``None`` for standard output.
    :return: The format, or ``None`` when the file's extension names none.
    """
    if output is None:
        return Format.CSV
    extension = output.suffix.removeprefix(".").lower()
    return Format(extension) if extension in Format else None


def _chosen(output: Path | None, named: Format | None) -> Format | str:
    """
    Pick the export's format, or say why it is refused before the profile opens.

    :param output: The file, or ``None`` for standard output.
    :param named: The format ``--format`` named, or ``None``.
    :return: The format, or the refusal's message.
    """
    if output is not None and (output.is_dir() or not output.name):
        return f"{output} is a folder: name the file to write"
    fmt = named or _format(output)
    if fmt is None:
        return f"{output} names no format: name one with --format ({', '.join(Format)})"
    if output is None and fmt in _BINARY:
        return f"{fmt} isn't text: name a file to write with --output"
    try:
        check_extra(fmt)
    except MissingExtraError as error:
        return str(error)
    return fmt


def _clear_parts(output: Path, now: datetime) -> None:
    """
    Delete the part files that killed exports to a file left beside it.

    One a day old is no running export's: a text export renews its time with each write, and
    Parquet and Excel write theirs at the end, of rows read in well under a day. One that can't
    be deleted is left for a later export.

    :param output: The file.
    :param now: The time, in UTC.
    """
    # What tempfile.mkstemp puts between the prefix and the suffix is 8 characters.
    for part in output.parent.glob(f".{glob.escape(output.name)}.????????.part"):
        with suppress(OSError):
            if now - datetime.fromtimestamp(part.stat().st_mtime, UTC) > _PART_AGE:
                part.unlink()


def _preset(opened: OpenProfile, name: str, asked: str | None) -> GridPreset | None:
    """
    Find the preset asked for, and warn of each column it names that the table lacks.

    :param opened: The profile.
    :param name: The table or report.
    :param asked: The preset's name, or ``None`` for none.
    :return: The preset, or ``None``.
    :raise UnknownNameError: When the name is neither a table nor a report, checked first.
    :raise UserDataError: When the table's grid has no preset of that name.
    :raise NoColumnsError: When the table has none of the columns the preset names.
    """
    if asked is None:
        return None
    names = exportable(opened.engine)
    if name not in names:
        raise UnknownNameError(name, names)
    _, preset = find_preset(grid_presets(opened.settings, name), asked, report=name)
    with opened.engine.connect() as connection:
        types = declared_types(connection, name)
    for column in preset_columns(types, preset, name=name)[1]:
        print(f"warning: {name} has no column {column!r}, which the preset names", file=sys.stderr)
    return preset


def _to_stdout(engine: Engine, name: str, fmt: Format, preset: GridPreset | None) -> int:
    """
    Export to standard output, ending quietly when its reader stops early.

    :param engine: The profile database.
    :param name: The table or report.
    :param fmt: The format.
    :param preset: The preset that filters, orders and picks the columns, or ``None``.
    :return: The exit code: 1 when standard output didn't take it all.
    :raise UnknownNameError: When the name is neither a table nor a report.
    :raise MissingExtraError: When the format needs an extra that isn't installed.
    :raise QueryError: When the preset's filter or order is refused.
    :raise NoColumnsError: When the table has none of the columns the preset names.
    """
    try:
        export(engine, name, fmt, sys.stdout.buffer, preset=preset)
        sys.stdout.buffer.flush()
    except OSError as error:
        # Python flushes standard output again on exit: pointed at nothing, that can't fail.
        nothing = os.open(os.devnull, os.O_WRONLY)
        os.dup2(nothing, sys.stdout.fileno())
        os.close(nothing)
        # A reader that stopped early, as `| head` does: a closed pipe, which Windows calls an
        # invalid argument. Nothing went wrong that it would want to read about.
        if isinstance(error, BrokenPipeError) or error.errno == errno.EINVAL:
            return 1
        return fail(f"can't write standard output: {error.strerror or error}")
    return 0


def register(app: App, context: Context) -> None:
    """
    Add ``export`` to the command line.

    :param app: The command line.
    :param context: What it runs with.
    """

    @app.command(name="export")
    def export_table(
        name: str,
        *,
        format: Format | None = None,  # noqa: A002  # the option is --format
        output: Path | None = None,
        preset: str | None = None,
        profile: str | None = None,
    ) -> int:
        """
        Export a table or a report, by its name in the database.

        :param name: The table or report, such as ``v_games`` or ``app``.
        :param format: The format; by default the output's extension names it, and standard
            output gets CSV.
        :param output: The file to write, replaced only once the export is whole; standard
            output when left out.
        :param preset: A preset of the table's grid, whatever the case: only the rows its
            filter keeps, in its order and its columns.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        fmt = _chosen(output, format)
        if not isinstance(fmt, Format):
            return fail(fmt)
        folder = context.profile(profile)
        with open_profile(folder, opening=shown_opening(context)) as opened:
            # Opening loads what the archive holds that's new; say what, apart from the rows.
            if opened.report != LoadReport():
                print("\n".join(load_summary(opened.report)), file=sys.stderr)
            try:
                chosen = _preset(opened, name, preset)
                if output is None:
                    return _to_stdout(opened.engine, name, fmt, chosen)
                _clear_parts(output, context.now())
                # Written beside the file, then moved over it: a failed export keeps the old one.
                # Each export has its own part file, so two to one file never share one.
                handle, part_name = tempfile.mkstemp(
                    dir=output.parent, prefix=f".{output.name}.", suffix=".part"
                )
                part = Path(part_name)
                try:
                    with os.fdopen(handle, "wb") as stream:
                        written = export(opened.engine, name, fmt, stream, preset=chosen)
                    part.replace(output)
                finally:
                    part.unlink(missing_ok=True)
            except (
                UnknownNameError,
                TooManyRowsError,
                MissingExtraError,
                NoColumnsError,
                UserDataError,
                QueryError,
            ) as error:
                return fail(str(error))
            except OSError as error:
                return fail(f"can't write {output}: {error.strerror or error}")
        print(f"{written} row{'' if written == 1 else 's'} written to {output}")
        return 0
