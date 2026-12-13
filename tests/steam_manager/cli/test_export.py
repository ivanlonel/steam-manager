"""Tests for the export command."""

import csv
import errno
import io
import json
import os
import sys
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, override

from xlsxwriter.exceptions import FileCreateError

from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.profiles import ARCHIVE_FILE, DATABASE_FILE
from tests.steam_manager.cli.conftest import NOW, add_profile
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from collections.abc import Buffer

    import pytest

    from tests.steam_manager.cli.conftest import Run


def archived(home: Path) -> Path:
    """
    Create a profile whose archive holds Portal 2's store item.

    :param home: The data folder.
    :return: The profile's folder.
    """
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    return folder


def test_export_defaults_to_csv_on_stdout(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no format and no file, a CSV goes to standard output, and nothing else does."""
    archived(home)

    assert run("export", "app_tag") == 0

    rows = list(csv.reader(io.StringIO(capsys.readouterr().out)))
    assert rows[0][:2] == ["appid", "tagid"]
    assert len(rows) > 1


def test_what_opening_loaded_goes_to_standard_error(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Opening the profile loads what's new; what it found is said apart from the export."""
    archived(home)

    assert run("export", "app_tag") == 0

    captured = capsys.readouterr()
    assert "Loaded" in captured.err
    assert "Loaded" not in captured.out


def test_export_shows_the_opening_as_a_part(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The open, which can load the whole archive, shows as a part before what it loaded."""
    archived(home)

    assert run("export", "app_tag") == 0

    assert capsys.readouterr().err.splitlines()[0] == "opening: done"


def test_the_format_follows_the_output_extension(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file's extension picks its format, the rows written are counted, and --format wins."""
    archived(home)
    lines, sheet, tabs = tmp_path / "tags.jsonl", tmp_path / "tags.xlsx", tmp_path / "tags.csv"

    assert run("export", "app_tag", "--output", str(lines)) == 0
    assert run("export", "app_tag", "--output", str(sheet)) == 0
    assert run("export", "app_tag", "--output", str(tabs), "--format", "tsv") == 0

    written = lines.read_text(encoding="utf-8").splitlines()
    assert json.loads(written[0])["appid"] == 620
    assert zipfile.is_zipfile(sheet)
    assert tabs.read_text(encoding="utf-8").startswith("appid\ttagid")
    assert f"{len(written)} rows written to {lines}" in capsys.readouterr().out


def test_binary_formats_need_an_output_file(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Parquet and Excel aren't text: they need --output, and nothing is opened without it."""
    folder = add_profile(home)

    assert run("export", "app_tag", "--format", "parquet") == 1

    assert "--output" in capsys.readouterr().err
    assert not (folder / DATABASE_FILE).exists()


def test_an_unknown_name_lists_the_choices(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A name that's neither a table nor a report is refused, naming those there are."""
    archived(home)

    assert run("export", "app_tags") == 1

    assert "app_tag," in capsys.readouterr().err


def test_a_refused_export_leaves_the_file_alone(run: Run, home: Path, tmp_path: Path) -> None:
    """An export refused or failed keeps the file it would have replaced, and leaves no other."""
    archived(home)
    output = tmp_path / "tags.csv"
    output.write_text("an earlier export", encoding="utf-8")

    assert run("export", "app_tags", "--output", str(output)) == 1

    assert output.read_text(encoding="utf-8") == "an earlier export"
    assert [path.name for path in tmp_path.iterdir() if path.is_file()] == ["tags.csv"]


def test_an_output_that_cant_be_written_is_named(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file in a folder that doesn't exist is an error naming the file, not a traceback."""
    archived(home)
    output = tmp_path / "missing" / "tags.csv"

    assert run("export", "app_tag", "--output", str(output)) == 1

    assert f"can't write {output}" in capsys.readouterr().err


def test_a_folder_with_a_format_is_refused(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A folder as the output, even with a format named, is refused before anything opens."""
    folder = add_profile(home)

    assert run("export", "app_tag", "--output", ".", "--format", "csv") == 1

    assert capsys.readouterr().err == "error: . is a folder: name the file to write\n"
    assert not (folder / DATABASE_FILE).exists()


def test_an_export_leaves_another_exports_part_file_alone(
    run: Run, home: Path, tmp_path: Path
) -> None:
    """Two exports to one file each write their own part file: neither deletes the other's."""
    archived(home)
    other = tmp_path / ".tags.csv.part"
    other.write_text("another export, still running", encoding="utf-8")

    assert run("export", "app_tag", "--output", str(tmp_path / "tags.csv")) == 0

    assert other.read_text(encoding="utf-8") == "another export, still running"


def test_an_export_deletes_the_part_files_killed_ones_left(
    run: Run, home: Path, tmp_path: Path
) -> None:
    """An export to the same file deletes its part files over a day old, and no other file."""
    archived(home)
    day = timedelta(days=1).total_seconds()
    ages = {
        ".tags[1].csv.killed_1.part": day + 60,
        ".tags[1].csv.running1.part": day - 60,
        ".tags1.csv.killed_1.part": day + 60,  # another file's, which the brackets would match
        ".tags[1].csv.part": day + 60,
        "tags[1].csv": day + 60,
    }
    for name, age in ages.items():
        (tmp_path / name).touch()
        modified = NOW.timestamp() - age
        os.utime(tmp_path / name, (modified, modified))

    assert run("export", "app_tag", "--output", str(tmp_path / "tags[1].csv")) == 0

    left = {path.name for path in tmp_path.iterdir() if path.is_file()}
    assert left == ages.keys() - {".tags[1].csv.killed_1.part"}


def test_a_part_file_that_cant_be_deleted_stops_no_export(
    run: Run, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A part file another program still holds, as an antivirus does on Windows, is left."""
    archived(home)
    held = tmp_path / ".tags.csv.killed_1.part"
    held.touch()
    os.utime(held, (0, 0))
    unlink = Path.unlink

    def refused(path: Path, *, missing_ok: bool = False) -> None:
        if path == held:
            raise PermissionError(errno.EACCES, "held")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refused)

    assert run("export", "app_tag", "--output", str(tmp_path / "tags.csv")) == 0

    assert held.exists()


def test_a_missing_extra_is_refused_before_the_profile_opens(
    run: Run, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A format whose extra isn't installed is refused first, whatever else is wrong."""

    def missing(name: str) -> NoReturn:
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr("steam_manager.export.import_module", missing)

    assert run("export", "app_tag", "--output", str(tmp_path / "tags.xlsx")) == 1

    assert "steam-manager[excel]" in capsys.readouterr().err


def test_a_failed_write_without_strerror_says_why(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An error that carries no system message, only its text, still says why."""
    archived(home)
    output = tmp_path / "tags.csv"

    def gone(_self: Path, _target: Path) -> Path:
        message = "the share went away"
        raise OSError(message)

    monkeypatch.setattr(Path, "replace", gone)

    assert run("export", "app_tag", "--output", str(output)) == 1

    error = capsys.readouterr().err.splitlines()[-1]
    assert error == f"error: can't write {output}: the share went away"


def test_a_broken_extra_is_the_missing_extra_line(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An extra installed but broken, as a DLL that won't load, is refused as a missing one."""
    archived(home)
    broken = tmp_path / "site" / "xlsxwriter"
    broken.mkdir(parents=True)
    (broken / "__init__.py").write_bytes(b'raise ImportError("DLL load failed")\n')
    for name in [name for name in sys.modules if name.partition(".")[0] == "xlsxwriter"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(broken.parent)

    assert run("export", "app_tag", "--output", str(tmp_path / "tags.xlsx")) == 1

    assert "steam-manager[excel]" in capsys.readouterr().err


def test_a_failed_workbook_write_is_cant_write(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A workbook that can't be written, as on a full disk, names the file and the reason."""
    archived(home)
    output = tmp_path / "tags.xlsx"

    def full(_workbook: object) -> NoReturn:
        raise FileCreateError(OSError(errno.ENOSPC, "No space left on device"))

    monkeypatch.setattr("xlsxwriter.Workbook.close", full)

    assert run("export", "app_tag", "--output", str(output)) == 1

    error = capsys.readouterr().err.splitlines()[-1]
    assert error == f"error: can't write {output}: No space left on device"


def test_one_row_is_one_row(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A table of one row says so in the singular."""
    archived(home)
    output = tmp_path / "apps.csv"

    assert run("export", "v_games", "--output", str(output)) == 0

    assert capsys.readouterr().out.splitlines()[-1] == f"1 row written to {output}"


def test_an_extension_that_names_no_format_is_refused(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file whose extension names no format, such as .xls, needs --format; nothing is opened."""
    folder = add_profile(home)
    output = tmp_path / "tags.xls"

    assert run("export", "app_tag", "--output", str(output)) == 1

    assert "--format" in capsys.readouterr().err
    assert not output.exists()
    assert not (folder / DATABASE_FILE).exists()


def test_a_reader_that_stops_early_ends_the_export_quietly(
    run: Run, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pipe its reader closed, as `| head` does, ends the export with 1 and no error to read."""
    archived(home)
    reader, writer = os.pipe()
    os.close(reader)
    with io.TextIOWrapper(io.FileIO(writer, "w"), encoding="utf-8") as stdout:
        monkeypatch.setattr(sys, "stdout", stdout)

        assert run("export", "app_tag") == 1

        assert "error" not in capsys.readouterr().err
        # Python flushes standard output again on exit: that mustn't fail.
        stdout.write("more")
        stdout.flush()


def test_a_standard_output_error_without_strerror_says_why(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An error that carries no system message, only its text, still says why."""
    archived(home)

    class Refusing(io.FileIO):
        """A file whose writes fail with a message of their own."""

        @override
        def write(self, _data: Buffer, /) -> int:
            message = "the console went away"
            raise OSError(message)

    with io.TextIOWrapper(Refusing(tmp_path / "out", "w"), encoding="utf-8") as stdout:
        monkeypatch.setattr(sys, "stdout", stdout)

        assert run("export", "app_tag") == 1

    error = capsys.readouterr().err.splitlines()[-1]
    assert error == "error: can't write standard output: the console went away"


def test_a_standard_output_that_cant_be_written_is_named(
    run: Run,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Standard output refusing the export, as a full disk would, is an error that names it."""
    archived(home)
    unwritable = tmp_path / "read-only"
    unwritable.touch()
    descriptor = os.open(unwritable, os.O_RDONLY)
    with io.TextIOWrapper(io.FileIO(descriptor, "w"), encoding="utf-8") as stdout:
        monkeypatch.setattr(sys, "stdout", stdout)

        assert run("export", "app_tag") == 1

        assert "can't write standard output" in capsys.readouterr().err
        stdout.write("more")
        stdout.flush()
