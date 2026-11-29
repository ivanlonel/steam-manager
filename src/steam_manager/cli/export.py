"""The ``export`` command: a table or a report, to a file or standard output."""

import errno
import os
import sys
from typing import TYPE_CHECKING, Final
lazy from pathlib import Path  # cyclopts reads the annotations of a command

from cyclopts import App

from steam_manager.cli.common import fail
from steam_manager.cli.output import load_summary
from steam_manager.export import (
    Format,
    MissingExtraError,
    TooManyRowsError,
    UnknownNameError,
    export,
)
from steam_manager.loader import LoadReport
from steam_manager.profiles import open_profile

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from steam_manager.cli.common import Context

__all__ = ["commands"]

_BINARY: Final = frozenset({Format.PARQUET, Format.XLSX})
"""The formats that aren't text, which standard output doesn't take."""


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


def _to_stdout(engine: Engine, name: str, fmt: Format) -> int:
    """
    Export to standard output, ending quietly when its reader stops early.

    :param engine: The profile database.
    :param name: The table or report.
    :param fmt: The format.
    :return: The exit code: 1 when standard output didn't take it all.
    :raise UnknownNameError: When the name is neither a table nor a report.
    """
    try:
        export(engine, name, fmt, sys.stdout.buffer)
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
        return fail(f"can't write standard output: {error.strerror}")
    return 0


def commands(context: Context) -> App:
    """
    Build ``export``.

    :param context: What it runs with.
    :return: An app holding it, to flatten into the command line.
    """
    app = App(name="exports")

    @app.command(name="export")
    def export_table(
        name: str,
        *,
        format: Format | None = None,  # noqa: A002  # the option is --format
        output: Path | None = None,
        profile: str | None = None,
    ) -> int:
        """
        Export a table or a report, by its name in the database.

        :param name: The table or report, such as ``v_games`` or ``app``.
        :param format: The format; by default the output's extension names it, and standard
            output gets CSV.
        :param output: The file to write, replaced only once the export is whole; standard
            output when left out.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        fmt = format or _format(output)
        if fmt is None:
            formats = ", ".join(Format)
            return fail(f"{output} names no format: name one with --format ({formats})")
        if output is None and fmt in _BINARY:
            return fail(f"{fmt} isn't text: name a file to write with --output")
        folder = context.profile(profile)
        with open_profile(folder) as opened:
            # Opening loads what the archive holds that's new; say what, apart from the rows.
            if opened.report != LoadReport():
                print("\n".join(load_summary(opened.report)), file=sys.stderr)
            try:
                if output is None:
                    return _to_stdout(opened.engine, name, fmt)
                # Written beside the file, then moved over it: a failed export keeps the old one.
                part = output.with_name(f".{output.name}.part")
                try:
                    with part.open("wb") as stream:
                        written = export(opened.engine, name, fmt, stream)
                    part.replace(output)
                finally:
                    part.unlink(missing_ok=True)
            except (UnknownNameError, TooManyRowsError, MissingExtraError) as error:
                return fail(str(error))
            except OSError as error:
                return fail(f"can't write {output}: {error.strerror}")
        print(f"{written} rows written to {output}")
        return 0

    return app
