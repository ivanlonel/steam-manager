"""Tests for the cloud commands: adding, listing and removing copies, exporting and importing."""

import asyncio
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.cloud.model import CellKind, CloudCopy, Column, Names, Platform
from steam_manager.cloud.record import read_record
from steam_manager.cloud.sheets import Sheets
from steam_manager.cloud.wanted import ALWAYS
from steam_manager.credentials import remember_google_key, remember_notion_token
from steam_manager.organize import statuses
from steam_manager.presets import GridPreset
from steam_manager.profiles import keep_copy, open_profile, read_settings, save_settings
from tests._fakes import FakeClock, transport_for
from tests.steam_manager._accounts import GABEN, add_profile
from tests.steam_manager.cli.conftest import Terminal
from tests.steam_manager.cloud._google import KEY
from tests.steam_manager.cloud._notion import PAGE, FakeNotion, refusal
from tests.steam_manager.cloud._sheets import SPREADSHEET, FakeSheets, Tab

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run

UNSEEN: Final = "secret-notion-5d1f"
"""The profile's Notion token."""
TODAY: Final = date(2026, 11, 28)
"""The day the tests track apps on."""
LINK: Final = f"https://www.notion.so/games/Cloud-copies-{PAGE}?pvs=4"
"""The link Notion copies for the page shared with the connection."""
TRACKED: Final = GridPreset(where="tracking_status IS NOT NULL", columns=("owned",))
"""The user's preset of the tracked games."""


def tracking(home: Path, store: MemoryStore) -> Path:
    """
    Create a profile tracking Portal 2, with a preset of the tracked games and a Notion token.

    :param home: The data folder.
    :param store: The credential store.
    :return: The profile's folder.
    """
    folder = add_profile(home)
    presets = frozendict({"v_games": frozendict({"Mine": TRACKED})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    with open_profile(folder) as opened:
        statuses.give(opened.engine, "playing", [620], TODAY)
    remember_notion_token(store, GABEN, UNSEEN)
    return folder


def made(fake: FakeNotion, columns: Sequence[Column] = ALWAYS) -> str:
    """
    Make a database under the page, as an export on another computer, or another tool, does.

    :param fake: The Notion it is made in.
    :param columns: Its columns.
    :return: The database's id.
    """
    asyncio.run(fake.notion().create(PAGE, "Games", columns, Names(("playing",), ())))
    key, _ = fake.database
    return key


def added(run: Run, fake: FakeNotion, target: str = PAGE) -> None:
    """
    Add the cloud copy Games, of the tracked games.

    :param run: Runs the command line.
    :param fake: The Notion it is in.
    :param target: Its page or database.
    """
    assert run("cloud", "add", "Games", "--notion", target, "--preset", "Mine", steam=fake) == 0


def test_cloud_add_keeps_a_page_and_writes_nothing(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A page is only looked at, by the id its link ends in: the first export creates the rest."""
    folder = tracking(home, store)
    fake = FakeNotion()

    assert run("cloud", "add", "Games", "--notion", LINK, "--preset", "mine", steam=fake) == 0

    assert not fake.writes
    copy = read_settings(folder).cloud_copies["Games"]
    assert (copy.target, copy.preset, copy.table, copy.columns) == (PAGE, "Mine", "", ())
    assert capsys.readouterr().out == (
        "Added the cloud copy Games: its first export creates its database under the page.\n"
    )


def test_cloud_add_takes_a_database_steam_manager_made(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy's database is taken on another computer, with the preset's columns it has."""
    folder = tracking(home, store)
    fake = FakeNotion()
    columns = (*ALWAYS, Column("owned", CellKind.FLAG), Column("Notes", CellKind.TEXT))
    database = made(fake, columns)
    fake.asked.clear()

    added(run, fake, database)

    assert not fake.writes
    copy = read_settings(folder).cloud_copies["Games"]
    assert copy.target == database
    assert copy.table == next(iter(fake.sources))
    assert copy.columns == (*(column.name for column in ALWAYS), "owned")
    assert capsys.readouterr().out == (
        "Added the cloud copy Games, whose database in Notion the next export reads first.\n"
    )


def test_cloud_add_refuses_another_tools_database(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A database without the columns every copy has isn't steam-manager's, so it isn't taken."""
    folder = tracking(home, store)
    fake = FakeNotion()
    database = made(fake, (Column("name", CellKind.TITLE), Column("appid", CellKind.TEXT)))

    assert run("cloud", "add", "Games", "--notion", database, "--preset", "Mine", steam=fake) == 1

    assert not read_settings(folder).cloud_copies
    assert capsys.readouterr().err == (
        "error: the database isn't a cloud copy steam-manager made: appid isn't a number column; "
        "tracking_status is missing; tracking_status_changed is missing; custom_lists is "
        "missing; store_page is missing: give the link of a page instead, under which the first "
        "export creates its database\n"
    )


def test_cloud_add_says_to_share_a_page_notion_doesnt_find(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A page that isn't shared with the connection is one Notion doesn't find."""
    tracking(home, store)

    assert (
        run("cloud", "add", "Games", "--notion", "1" * 32, "--preset", "Mine", steam=FakeNotion())
        == 1
    )

    assert capsys.readouterr().err == (
        "error: Notion finds no page or database there that the token reaches: in Notion, open "
        "its \N{BULLET}\N{BULLET}\N{BULLET} menu, then Connections, and add your connection; a "
        "personal access token reaches every page you can open\n"
    )


def test_cloud_add_refuses_a_name_taken_in_another_case(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """One name finds one copy, whatever its case."""
    folder = tracking(home, store)
    added(run, FakeNotion())

    assert run("cloud", "add", "games", "--notion", PAGE, "--preset", "Mine") == 1

    assert list(read_settings(folder).cloud_copies) == ["Games"]
    assert (
        capsys.readouterr().err == "error: the profile has a cloud copy called 'Games' already\n"
    )


def test_cloud_add_refuses_a_missing_preset(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The preset is checked before Notion is asked."""
    tracking(home, store)
    fake = FakeNotion()

    assert run("cloud", "add", "Games", "--notion", PAGE, "--preset", "Gone", steam=fake) == 1

    assert not fake.asked
    assert capsys.readouterr().err.startswith("error: v_games has no preset 'Gone'; it has: ")


def test_cloud_add_refuses_without_a_token(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a Notion token nothing is asked, and the error says how to keep one."""
    folder = add_profile(home)
    presets = frozendict({"v_games": frozendict({"Mine": TRACKED})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    fake = FakeNotion()

    assert run("cloud", "add", "Games", "--notion", PAGE, "--preset", "Mine", steam=fake) == 1

    assert not fake.asked
    assert capsys.readouterr().err.endswith(
        f"error: no Notion token is kept for {GABEN}: run steam-manager notion keep\n"
    )


def test_cloud_add_refuses_a_database_another_copy_uses(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two copies writing one database would undo each other's rows."""
    folder = tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0
    database, _ = fake.database

    assert run("cloud", "add", "Other", "--notion", database, "--preset", "Mine", steam=fake) == 1

    assert list(read_settings(folder).cloud_copies) == ["Games"]
    assert capsys.readouterr().err.endswith(
        "error: the cloud copy Games uses that database already\n"
    )


def test_cloud_remove_drops_the_copy_and_its_record(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The settings and the export record forget the copy; its database stays in Notion."""
    folder = tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0
    capsys.readouterr()

    assert run("cloud", "remove", "games") == 0

    assert not read_settings(folder).cloud_copies
    with open_profile(folder, skip_load=True) as opened, opened.engine.connect() as connection:
        assert read_record(connection, "Games") is None
    assert len(fake.databases) == 1
    assert capsys.readouterr().out == (
        "Removed the cloud copy Games; its database stays in Notion.\n"
    )


def test_cloud_rename_and_preset_say_what_changed(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both change the copy here alone: Notion isn't asked, and the next export does the rest."""
    folder = tracking(home, store)
    presets = frozendict({"v_games": frozendict({"Mine": TRACKED, "Wishlist": TRACKED})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    fake = FakeNotion()
    added(run, fake)
    fake.asked.clear()
    capsys.readouterr()

    assert run("cloud", "rename", "Games", "Library", steam=fake) == 0
    assert run("cloud", "preset", "Library", "Wishlist", steam=fake) == 0

    assert not fake.asked
    assert [(name, copy.preset) for name, copy in read_settings(folder).cloud_copies.items()] == [
        ("Library", "Wishlist")
    ]
    assert capsys.readouterr().out == (
        "Renamed the cloud copy Games to Library.\n"
        "The cloud copy Library takes its apps and columns from the preset Wishlist now: the "
        "next export changes it.\n"
    )


def test_cloud_export_answered_no_sends_nothing(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The preview comes first, and anything but a yes leaves Notion as it is."""
    tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))

    assert run("cloud", "export", "Games", steam=fake) == 0

    assert not fake.writes
    out = capsys.readouterr().out
    assert out.startswith("It creates the database, with 7 columns, under the page.\n")
    assert out.endswith("Go ahead? [y/N] Nothing was sent.\n")


def test_cloud_export_with_yes_doesnt_ask(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """With ``--yes`` the export runs at once, and its summary follows the preview."""
    tracking(home, store)
    fake = FakeNotion()
    added(run, fake)

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0

    assert len(fake.rows(next(iter(fake.sources)))) == 1
    assert capsys.readouterr().out.endswith("Added 1 row.\n")


def test_an_export_with_nothing_to_send_says_so_alone(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second export in a row asks nothing and shows no progress: the preview says it all."""
    tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0
    capsys.readouterr()

    assert run("cloud", "export", "Games", steam=fake) == 0

    captured = capsys.readouterr()
    assert captured.out == "Nothing changes: 1 row is as it should be.\n"
    assert captured.err == ""


def test_cloud_export_without_a_terminal_needs_yes(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A script can't answer, so without ``--yes`` nothing is sent."""
    tracking(home, store)
    fake = FakeNotion()
    added(run, fake)

    assert run("cloud", "export", "Games", steam=fake) == 1

    assert not fake.writes
    assert capsys.readouterr().err == (
        "error: an export changes the cloud copy Games; confirm with --yes\n"
    )


def test_a_failed_export_exits_1_and_says_what_to_do(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run that stops ends with code 1, and the error says what can be done about it."""
    tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    blocks = refusal(403, "restricted_resource", block_limit="block_creation")
    fake.fail = lambda method, path, _: blocks if (method, path) == ("POST", "pages") else None

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 1

    assert capsys.readouterr().err.endswith(
        "error: the Notion workspace has reached its Free plan's block limit: a personal access "
        "token isn't held to it: run steam-manager notion keep\n"
    )


def test_a_preset_that_is_gone_is_named_with_the_copy(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy whose preset was deleted can't be exported, and the error names both."""
    folder = tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": frozendict()}))

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 1

    assert not fake.asked or not fake.writes
    assert capsys.readouterr().err.startswith(
        "error: the cloud copy Games exports a preset that is gone: v_games has no preset "
        "'Mine'; it has: "
    )


def test_cloud_list_tells_when_each_copy_was_exported(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy never exported says so; one exported tells when, in UTC."""
    tracking(home, store)
    fake = FakeNotion()

    assert run("cloud", "list") == 0
    assert capsys.readouterr().out == "No cloud copy yet: add one with steam-manager cloud add.\n"

    added(run, fake)
    capsys.readouterr()
    assert run("cloud", "list") == 0
    assert capsys.readouterr().out == "Games: the preset Mine, in Notion, never exported\n"

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0
    capsys.readouterr()
    assert run("cloud", "list") == 0
    assert capsys.readouterr().out == (
        "Games: the preset Mine, in Notion, last exported 2026-11-28 12:00:00 UTC\n"
    )


def exported(run: Run, fake: FakeNotion) -> str:
    """
    Add the cloud copy Games and export to it.

    :param run: Runs the command line.
    :param fake: The Notion it is in.
    :return: Its data source's id.
    """
    added(run, fake)
    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0
    return next(iter(fake.sources))


def edited(fake: FakeNotion, properties: Mapping[str, object], *, appid: int | None = 620) -> None:
    """
    Edit a row in Notion as its app does, or add one when no row is named.

    :param fake: The Notion.
    :param properties: The values it sends.
    :param appid: The app whose row it edits, or ``None`` to add a row.
    """
    source = next(iter(fake.sources))
    if appid is None:
        body = {"parent": {"data_source_id": source}, "properties": properties}
        request = httpx2.Request("POST", "https://api.notion.com/v1/pages", json=body)
    else:
        key = next(
            key
            for key, page in fake.pages.items()
            if page.get("source") == source and page["properties"].get("appid") == appid
        )
        url = f"https://api.notion.com/v1/pages/{key}"
        request = httpx2.Request("PATCH", url, json={"properties": properties})
    assert fake(request).status_code == 200


PLAYED: Final = {"tracking_status": {"select": {"name": "played"}}}
"""Portal 2's status, changed in Notion."""


def test_cloud_import_answered_no_changes_nothing(
    run: Run,
    home: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The preview comes first, and anything but a yes leaves the profile as it is."""
    folder = tracking(home, store)
    fake = FakeNotion()
    exported(run, fake)
    edited(fake, PLAYED)
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))

    assert run("cloud", "import", "Games", steam=fake) == 0

    with open_profile(folder, skip_load=True) as opened:
        assert statuses.status_of(opened.engine, 620) == "playing"
    assert capsys.readouterr().out == (
        "It changes the status of 1 app:\n"
        "  620 (not fetched yet): playing becomes played\n"
        "Go ahead? [y/N] Nothing was changed.\n"
    )


def test_cloud_import_with_yes_doesnt_ask(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """With ``--yes`` the import runs at once, dated today, and says what it did."""
    folder = tracking(home, store)
    fake = FakeNotion()
    exported(run, fake)
    edited(fake, PLAYED)
    capsys.readouterr()

    assert run("cloud", "import", "Games", "--yes", steam=fake) == 0

    with open_profile(folder, skip_load=True) as opened:
        assert statuses.status_of(opened.engine, 620) == "played"
    assert capsys.readouterr().out.endswith("Changed the status of 1 app.\n")


def test_cloud_import_without_a_terminal_needs_yes(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A script can't answer, so without ``--yes`` nothing changes."""
    folder = tracking(home, store)
    fake = FakeNotion()
    exported(run, fake)
    edited(fake, PLAYED)
    capsys.readouterr()

    assert run("cloud", "import", "Games", steam=fake) == 1

    with open_profile(folder, skip_load=True) as opened:
        assert statuses.status_of(opened.engine, 620) == "playing"
    assert capsys.readouterr().err == (
        "error: an import changes the profile's statuses and lists; confirm with --yes\n"
    )


def test_an_import_with_nothing_to_bring_in_says_so_alone(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """An import right after an export asks nothing: the preview says it all."""
    tracking(home, store)
    fake = FakeNotion()
    exported(run, fake)
    capsys.readouterr()

    assert run("cloud", "import", "Games", steam=fake) == 0

    captured = capsys.readouterr()
    assert captured.out == (
        "Nothing to bring in: nothing changed in the copy since the last export or import.\n"
    )
    assert captured.err == ""


def test_cloud_import_of_a_copy_never_exported_says_so(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy whose first export hasn't run has no database to read, and Notion isn't asked."""
    tracking(home, store)
    fake = FakeNotion()
    added(run, fake)
    fake.asked.clear()
    capsys.readouterr()

    assert run("cloud", "import", "Games", steam=fake) == 1

    assert not fake.asked
    assert capsys.readouterr().err == (
        "error: the cloud copy Games has no database yet: export to it first, with "
        "steam-manager cloud export Games\n"
    )


def test_an_import_without_a_record_says_it_replaces(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A database taken on another computer replaces the statuses and lists of its apps."""
    folder = tracking(home, store)
    fake = FakeNotion()
    database = made(fake)
    added(run, fake, database)
    edited(
        fake,
        {"appid": {"number": 620}, "name": {"title": [{"text": {"content": "P2"}}]}},
        appid=None,
    )
    capsys.readouterr()

    assert run("cloud", "import", "Games", "--yes", steam=fake) == 0

    with open_profile(folder, skip_load=True) as opened:
        assert statuses.status_of(opened.engine, 620) is None
    assert capsys.readouterr().out.startswith(
        "Nothing was exported to the copy from this profile: its statuses and lists replace "
        "those of the apps it holds.\n"
    )


def test_an_import_counts_the_apps_no_sync_has_fetched(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row added in Notion by its store page brings its app in, as ``tracking set`` does."""
    folder = tracking(home, store)
    fake = FakeNotion()
    exported(run, fake)
    link = "https://store.steampowered.com/app/999990/New_game/"
    title = {"title": [{"text": {"content": "New game"}}]}
    edited(fake, {"name": title, "store_page": {"url": link}, **PLAYED}, appid=None)
    capsys.readouterr()

    assert run("cloud", "import", "Games", "--yes", steam=fake) == 0

    with open_profile(folder, skip_load=True) as opened:
        assert statuses.status_of(opened.engine, 999_990) == "played"
    assert "1 app no sync has fetched comes in; the next sync fetches it.\n" in (
        capsys.readouterr().out
    )


def test_cloud_import_stops_when_the_status_column_is_gone(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A status column deleted in Notion stops the import: read as it is, every status would go."""
    folder = tracking(home, store)
    fake = FakeNotion()
    source = exported(run, fake)
    body = {"properties": {"tracking_status": None}}
    url = f"https://api.notion.com/v1/data_sources/{source}"
    assert fake(httpx2.Request("PATCH", url, json=body)).status_code == 200
    capsys.readouterr()

    assert run("cloud", "import", "Games", "--yes", steam=fake) == 1

    with open_profile(folder, skip_load=True) as opened:
        assert statuses.status_of(opened.engine, 620) == "playing"
    assert capsys.readouterr().err == (
        "error: the columns steam-manager writes changed in the cloud copy: tracking_status is "
        "missing: rename or retype them there as they were\n"
    )


def test_an_export_after_an_import_overwrites_nothing(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """What an import brought in is no edit to overwrite: a status set here since goes unnamed."""
    folder = tracking(home, store)
    fake = FakeNotion()
    source = exported(run, fake)
    edited(fake, PLAYED)
    assert run("cloud", "import", "Games", "--yes", steam=fake) == 0
    with open_profile(folder, skip_load=True) as opened:
        statuses.give(opened.engine, "dropped", [620], TODAY)
    capsys.readouterr()

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0

    assert "overwrites" not in capsys.readouterr().out
    assert fake.rows(source)[0]["properties"]["tracking_status"] == "dropped"


SHEET: Final = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET}/edit?gid=0#gid=0"
"""The link Google Sheets shows for the spreadsheet's first sheet, which isn't a copy's."""


def in_sheets(home: Path, store: MemoryStore) -> Path:
    """
    Create a profile as :func:`tracking` does, keeping the service account's key too.

    :param home: The data folder.
    :param store: The credential store.
    :return: The profile's folder.
    """
    folder = tracking(home, store)
    remember_google_key(store, GABEN, KEY)
    return folder


def sheets_made(fake: FakeSheets, columns: Sequence[Column]) -> str:
    """
    Make a copy's sheets in the spreadsheet, as an export on another computer does.

    :param fake: The spreadsheet.
    :param columns: The copy's columns.
    :return: The copy's table.
    """
    sheets = Sheets(transport_for(fake, FakeClock()), KEY, now=lambda: datetime.now(UTC))
    return asyncio.run(sheets.create(SPREADSHEET, "Games", columns, Names(("playing",), ())))


def tab_link(table: str) -> str:
    """
    Give the link Google Sheets shows for a copy's sheet.

    :param table: The copy's table.
    :return: The link.
    """
    return f"https://docs.google.com/spreadsheets/d/{SPREADSHEET}/edit#gid={table.split('/')[1]}"


def test_cloud_add_with_sheets_takes_the_spreadsheet(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A link to a sheet that isn't a copy's adds a copy, which its first export makes there."""
    folder = in_sheets(home, store)
    fake = FakeSheets(Tab(0, "Notes"))

    assert run("cloud", "add", "Games", "--sheets", SHEET, "--preset", "Mine", steam=fake) == 0

    assert capsys.readouterr().out == (
        "Added the cloud copy Games: its first export adds its sheet to the spreadsheet.\n"
    )
    assert read_settings(folder).cloud_copies["Games"] == CloudCopy(
        platform=Platform.SHEETS, target=SPREADSHEET, preset="Mine"
    )
    assert not [path for _, path, _ in fake.asked if path.endswith(":batchUpdate")]


def test_cloud_add_takes_the_tab_of_a_copy_and_checks_it(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy's sheet made on another computer is taken, with the columns it holds by name."""
    folder = in_sheets(home, store)
    fake = FakeSheets(Tab(0, "Notes"))
    table = sheets_made(fake, (*ALWAYS, Column("owned", CellKind.FLAG)))

    assert (
        run("cloud", "add", "Games", "--sheets", tab_link(table), "--preset", "Mine", steam=fake)
        == 0
    )

    assert capsys.readouterr().out == (
        "Added the cloud copy Games, whose sheet in Google Sheets the next export reads first.\n"
    )
    copy = read_settings(folder).cloud_copies["Games"]
    assert (copy.table, copy.columns) == (table, (*(column.name for column in ALWAYS), "owned"))


def test_cloud_add_refuses_a_sheet_steam_manager_didnt_make(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sheet without every column a copy has isn't a copy's, so it isn't taken."""
    folder = in_sheets(home, store)
    fake = FakeSheets()
    table = sheets_made(fake, ALWAYS[:-1])

    assert (
        run("cloud", "add", "Games", "--sheets", tab_link(table), "--preset", "Mine", steam=fake)
        == 1
    )

    assert not read_settings(folder).cloud_copies
    assert capsys.readouterr().err == (
        "error: the sheet isn't a cloud copy steam-manager made: store_page is missing: give the "
        "link of another sheet of the spreadsheet instead, and the first export adds the copy's "
        "own\n"
    )


@pytest.mark.parametrize(
    "given", [(), ("--notion", PAGE, "--sheets", SHEET)], ids=["neither", "both"]
)
def test_cloud_add_needs_one_platform(
    run: Run,
    home: Path,
    store: MemoryStore,
    capsys: pytest.CaptureFixture[str],
    given: Sequence[str],
) -> None:
    """A copy is added to Notion or to Google Sheets, so one of the two is given."""
    folder = in_sheets(home, store)

    assert run("cloud", "add", "Games", *given, "--preset", "Mine") == 1

    assert not read_settings(folder).cloud_copies
    assert capsys.readouterr().err == "error: give --notion or --sheets\n"


def test_cloud_export_without_a_google_key_says_to_keep_one(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copy in Google Sheets needs the service account's key; the error says how to keep it."""
    folder = tracking(home, store)
    copy = CloudCopy(platform=Platform.SHEETS, target=SPREADSHEET, preset="Mine")
    keep_copy(folder, "Games", copy)
    fake = FakeSheets()

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 1

    assert (fake.asked, fake.tokens) == ([], 0)
    assert capsys.readouterr().err == (
        f"error: no Google service account key is kept for {GABEN}: run steam-manager google "
        "keep <key file>\n"
    )


def test_cloud_list_names_the_platform(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each copy names the platform it is on."""
    in_sheets(home, store)
    fake = FakeSheets(Tab(0, "Notes"))
    assert run("cloud", "add", "Games", "--sheets", SHEET, "--preset", "Mine", steam=fake) == 0
    capsys.readouterr()

    assert run("cloud", "list") == 0

    assert capsys.readouterr().out == "Games: the preset Mine, in Google Sheets, never exported\n"


def test_cloud_export_and_import_through_google_sheets(
    run: Run, home: Path, store: MemoryStore
) -> None:
    """A copy in Google Sheets is exported, edited there, and imported, as one in Notion is."""
    folder = in_sheets(home, store)
    fake = FakeSheets(Tab(0, "Notes"))
    assert run("cloud", "add", "Games", "--sheets", SHEET, "--preset", "Mine", steam=fake) == 0

    assert run("cloud", "export", "Games", "--yes", steam=fake) == 0
    sheet = fake.tabs[1]
    sheet.cells[1][sheet.cells[0].index("tracking_status")] = "played"
    assert run("cloud", "import", "Games", "--yes", steam=fake) == 0

    with open_profile(folder) as opened:
        assert statuses.status_of(opened.engine, 620) == "played"
