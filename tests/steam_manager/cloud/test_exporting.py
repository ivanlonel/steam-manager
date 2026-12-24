"""Tests for planning an export to a cloud copy, and applying the plan."""

# pylint: disable=too-many-lines  # one test module per source module; the export has many cases

import asyncio
import threading
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Final, override

import httpx2
import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from steam_manager.actions.cloud import remove_copy, rename_copy
from steam_manager.cloud.exporting import apply_export, apps_named, plan_export
from steam_manager.cloud.model import (
    LISTS,
    STATUS,
    CellKind,
    CloudCopy,
    CloudError,
    Column,
    Held,
    HeldRow,
    Names,
    Platform,
    Row,
)
from steam_manager.cloud.notion import MOST_ROWS, Notion
from steam_manager.cloud.record import (
    Record,
    Sent,
    exported,
    read_record,
    recording,
    start_record,
)
from steam_manager.cloud.wanted import ALWAYS, STORE_PAGE, Wanted, read_wanted
from steam_manager.db.engine import BUSY
from steam_manager.db.reports import reports
from steam_manager.organize import custom_lists, statuses
from steam_manager.presets import GridPreset
from steam_manager.profiles import DATABASE_FILE, keep_copy, open_profile, read_settings
from steam_manager.sync import QUIET
from tests._fakes import MemoryStore
from tests.steam_manager import _progress
from tests.steam_manager._accounts import GABEN, fake_context
from tests.steam_manager._database import portal_profile
from tests.steam_manager._locks import impatient, write_locked
from tests.steam_manager.cloud._notion import PAGE, FakeNotion, refusal
from tests.steam_manager.cloud._recorder import Recorder

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence
    from contextlib import AbstractContextManager
    from pathlib import Path

    from steam_manager.cloud.exporting import ExportPlan, ExportReport
    from steam_manager.cloud.model import Value
    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import Progress

COLUMNS: Final = (*ALWAYS, Column("price", CellKind.NUMBER))
"""The columns of the copies the planning tests hold."""
MANAGED: Final = tuple(column.name for column in COLUMNS)
"""Those columns' names, which the last export wrote."""
KINDS: Final = {column.name: column.kind for column in COLUMNS}
"""What each of them holds."""
NAMES: Final = Names(("playing", "backlog", "played"), ("Co-op", "Couch"))
"""The statuses and lists the copies offer."""
KNOWN: Final = frozenset({10, 70, 400, 620})
"""The apps steam-manager knows."""
STORE: Final = "https://store.steampowered.com/app"
"""Where the store pages are."""


def row(appid: int = 620, name: str | None = "Portal 2", **values: Value) -> Row:
    r"""
    Make a row as an export wants it.

    :param appid: Its app.
    :param name: The app's name.
    :param \*\*values: Values other than the defaults: playing, in Co-op, at 9.99.
    :return: The row, without a cover.
    """
    cells: dict[str, Value] = {
        "name": name,
        "appid": appid,
        STATUS: "playing",
        "tracking_status_changed": "2026-12-19",
        LISTS: ("Co-op",),
        STORE_PAGE: f"{STORE}/{appid}/",
        "price": 9.99,
    }
    return Row(appid, cells | values, None)


def wanted(*rows: Row, columns: tuple[Column, ...] = COLUMNS, names: Names = NAMES) -> Wanted:
    r"""
    Make what a copy should hold.

    :param \*rows: Its rows.
    :param columns: Its columns.
    :param names: Its statuses and lists.
    :return: What it should hold.
    """
    return Wanted(columns, names, {each.appid: each for each in rows}, [])


def holding(each: Row, key: str = "", **values: Value) -> HeldRow:
    r"""
    Make a row as Notion holds what an export sent.

    :param each: What was sent.
    :param key: The row's id; ``row-<appid>`` by default.
    :param \*\*values: Values edited since.
    :return: The row.
    """
    cells = {
        column.name: Notion.settle(column.kind, each.values[column.name]) for column in COLUMNS
    }
    return HeldRow(key or f"row-{each.appid}", cells | values, each.cover)


def held(*rows: HeldRow, columns: tuple[Column, ...] = COLUMNS, names: Names = NAMES) -> Held:
    r"""
    Make what a copy holds.

    :param \*rows: Its rows.
    :param columns: Its columns.
    :param names: The statuses and lists it offers.
    :return: What it holds.
    """
    return Held({column.name: column.kind for column in columns}, names, list(rows))


def recorded(apps: Mapping[int, Sent]) -> Record:
    """
    Make the record of an export that sent the copies' names.

    :param apps: What it sent of each app.
    :return: The record.
    """
    return Record("2026-12-18 10:00:00", dict(apps), NAMES)


def planned(
    want: Wanted,
    have: Held | None,
    *,
    record: Record | None = None,
    managed: tuple[str, ...] = MANAGED,
    known: Collection[int] = KNOWN,
) -> ExportPlan:
    """
    Plan an export.

    :param want: What the copy should hold.
    :param have: What it holds, or ``None`` before the first export.
    :param record: What the last export sent.
    :param managed: The columns it wrote.
    :param known: The apps steam-manager knows.
    :return: The plan.
    """
    return plan_export(Notion, want, have, managed=managed, record=record, known=known)


@pytest.mark.parametrize(
    ("values", "apps"),
    [
        ({"appid": 620, STORE_PAGE: f"{STORE}/620/"}, (620,)),
        ({"appid": 620.0, STORE_PAGE: f"{STORE}/400/Portal/"}, (620, 400)),
        ({"appid": None, STORE_PAGE: f"{STORE}/400/"}, (400,)),
        ({"appid": 620.5, STORE_PAGE: "https://example.com/"}, ()),
        ({"appid": -1, STORE_PAGE: None}, ()),
        ({}, ()),
    ],
    ids=["both", "apart", "by its link", "neither", "a negative appid", "blank"],
)
def test_apps_named_reads_the_appid_then_the_link(
    values: dict[str, Value], apps: tuple[int, ...]
) -> None:
    """A row names its app by its appid or its store page, as a user's row in the cloud can."""
    assert apps_named(HeldRow("key", values, None)) == apps


def test_each_app_is_added_changed_removed_or_left() -> None:
    """A change sends only the cells that differ; a row of an app no longer wanted goes."""
    plan = planned(
        wanted(row(620), row(400, "Portal", price=4.99), row(70, "Half-Life")),
        held(
            holding(row(400, "Portal")),
            holding(row(70, "Half-Life")),
            holding(row(10, "Counter-Strike")),
        ),
    )

    assert [each.appid for each in plan.adding] == [620]
    assert [(each.key, each.values) for each in plan.changing] == [("row-400", {"price": 4.99})]
    assert [each.key for each in plan.removing] == ["row-10"]
    assert plan.unchanged == 1
    assert not plan.nothing
    assert plan.lines()[:6] == [
        "It adds 1 row:",
        "  620 Portal 2",
        "It changes 1 row:",
        "  400 Portal: price",
        "It removes 1 row:",
        "  10 Counter-Strike",
    ]


def test_a_first_export_creates_the_database() -> None:
    """Before the first export nothing is held: every row is added to a database it creates."""
    plan = planned(wanted(row(620), row(400, "Portal")), None, managed=())

    assert plan.creating
    assert [each.appid for each in plan.adding] == [620, 400]
    assert plan.lines()[0] == "It creates the database, with 7 columns, under the page."


def test_an_edit_no_import_brought_in_is_named() -> None:
    """A status changed in the cloud since the export, which this one overwrites, is told."""
    here = row(620, tracking_status="playing")
    sent = recorded({620: Sent("backlog", frozenset({"Co-op"}))})
    edited = holding(here, tracking_status="played")
    as_sent = holding(here, tracking_status="backlog")

    assert (
        "  620 Portal 2: status played becomes playing"
        in planned(wanted(here), held(edited), record=sent).lines()
    )
    assert not any(
        "becomes" in line for line in planned(wanted(here), held(as_sent), record=sent).lines()
    )
    assert (
        "  620 Portal 2: status backlog becomes playing"
        in planned(wanted(here), held(as_sent)).lines()
    )


def test_an_edit_in_a_row_to_remove_is_named() -> None:
    """A row that goes takes its edited status with it, which the preview tells."""
    gone = holding(row(400, "Portal"), tracking_status="played")
    sent = recorded({400: Sent("backlog", frozenset({"Co-op"}))})

    lines = planned(wanted(), held(gone), record=sent).lines()

    assert "It overwrites 1 edit made in the cloud copy that no import brought in:" in lines
    assert "  400 Portal: status played goes with the row" in lines


def test_lists_edited_in_the_cloud_are_named() -> None:
    """An app put in a list in the cloud, and not imported, is told before it leaves it."""
    here = row(620, custom_lists=("Co-op",))
    sent = recorded({620: Sent("playing", frozenset({"Co-op"}))})

    lines = planned(
        wanted(here), held(holding(here, custom_lists=("Co-op", "Couch"))), record=sent
    )

    assert "  620 Portal 2: lists Co-op, Couch become Co-op" in lines.lines()


def test_a_status_renamed_here_is_no_edit() -> None:
    """The copy holds the old name as it was sent: the new one replaces it, and the old goes."""
    names = Names(("playing", "later", "played"), NAMES.lists)
    here = row(620, tracking_status="later")
    sent = recorded({620: Sent("backlog", frozenset({"Co-op"}))})

    plan = planned(
        wanted(here, names=names), held(holding(here, tracking_status="backlog")), record=sent
    )

    assert [each.values for each in plan.changing] == [{STATUS: "later"}]
    assert plan.offered == Names(("playing", "later", "played", "backlog"), NAMES.lists)
    assert not any("becomes" in line or "made in the cloud copy" in line for line in plan.lines())


def test_a_status_made_in_the_cloud_is_named_before_it_is_dropped() -> None:
    """Names the cloud offers that no export sent go last while the rows are written, then go."""
    offered = Names((*NAMES.statuses, "wish"), (*NAMES.lists, "Friends"))
    sent = recorded({620: Sent("playing", frozenset({"Co-op"}))})

    plan = planned(wanted(row(620)), held(holding(row(620)), names=offered), record=sent)

    assert plan.offered == offered
    assert not plan.nothing
    assert (
        "It drops what was made in the cloud copy and never imported: the status wish, the list "
        "Friends." in plan.lines()
    )


def test_a_row_naming_no_known_app_is_named_before_it_goes() -> None:
    """A row added in the cloud and not imported yet goes, and the preview says so, printably."""
    added = HeldRow("new", {"name": "Silk\x1b[31msong", "appid": 1030300.0}, None)
    blank = HeldRow("blank", {"name": None, "appid": None, STORE_PAGE: None}, None)

    plan = planned(wanted(), held(added, blank))

    assert [each.key for each in plan.removing] == ["new", "blank"]
    assert plan.lines()[-4:-1] == [
        (
            "2 of the rows it removes name no app steam-manager knows, such as rows added in "
            "the cloud copy and never imported:"
        ),
        "  1030300 Silk [31msong",
        "  (no name)",
    ]


def test_a_row_named_by_its_link_is_matched() -> None:
    """A row whose appid is blank is the app its store page names, and gets its appid."""
    there = holding(row(620), appid=None, store_page=f"{STORE}/620/Portal_2/")

    plan = planned(wanted(row(620)), held(there))

    assert not plan.adding
    assert not plan.removing
    assert [each.values for each in plan.changing] == [{"appid": 620, STORE_PAGE: f"{STORE}/620/"}]


def test_the_later_of_two_rows_of_an_app_goes() -> None:
    """The oldest row of an app is its row; the others go."""
    plan = planned(wanted(row(620)), held(holding(row(620), "first"), holding(row(620), "second")))

    assert [each.key for each in plan.removing] == ["second"]
    assert plan.unchanged == 1


def test_a_name_kept_in_other_capitals_is_no_change() -> None:
    """Notion takes a name in other capitals for the option it has, so nothing is sent."""
    offered = Names(("Playing", "backlog", "played"), ("co-op", "Couch"))
    there = holding(row(620), tracking_status="Playing", custom_lists=("co-op",))

    plan = planned(wanted(row(620)), held(there, names=offered))

    assert plan.nothing
    assert plan.lines() == ["Nothing changes: 1 row is as it should be."]


@pytest.mark.parametrize(
    ("columns", "said"),
    [
        (
            {**{name: kind for name, kind in KINDS.items() if name != "price"}, "Price": "number"},
            "price is missing",
        ),
        (KINDS | {"price": CellKind.TEXT}, "price isn't a number column any more"),
        (KINDS | {"price": None}, "price isn't a number column any more"),
        (
            {name: kind for name, kind in KINDS.items() if name != "price"}
            | {"tracking_status_changed": CellKind.TEXT},
            "tracking_status_changed isn't a date column any more; price is missing",
        ),
    ],
    ids=["renamed", "retyped", "of a type no copy has", "two"],
)
def test_a_changed_managed_column_stops(columns: dict[str, CellKind | None], said: str) -> None:
    """A column steam-manager writes that was renamed, retyped or deleted stops it, named."""
    there = Held(columns, NAMES, [holding(row(620))])

    with pytest.raises(CloudError) as caught:
        planned(wanted(row(620)), there)

    assert str(caught.value) == (
        f"the columns steam-manager writes changed in the cloud copy: {said}"
    )


def test_a_column_of_the_users_own_stops_the_export() -> None:
    """A column the preset adds that the user already has a column of that name for is theirs."""
    columns = (*COLUMNS, Column("owned", CellKind.FLAG))

    with pytest.raises(CloudError) as caught:
        planned(
            wanted(row(620, owned=True), columns=columns),
            held(holding(row(620)), columns=(*COLUMNS, Column("owned", CellKind.TEXT))),
        )

    assert str(caught.value) == (
        "the cloud copy already has columns of its own named like those the export adds: owned"
    )
    assert "rename" in caught.value.advice


def test_a_column_added_to_the_preset_changes_only_the_rows_it_fills() -> None:
    """A new column's blank cells are what the rows hold already, so they aren't sent."""
    columns = (*COLUMNS, Column("owned", CellKind.FLAG))

    plan = planned(
        wanted(row(620, owned=True), row(400, "Portal", owned=False), columns=columns),
        held(holding(row(620)), holding(row(400, "Portal"))),
    )

    assert plan.add_columns == (Column("owned", CellKind.FLAG),)
    assert [(each.appid, each.values) for each in plan.changing] == [(620, {"owned": True})]
    assert "It adds the column owned." in plan.lines()


def test_a_column_taken_out_of_the_preset_is_dropped_when_there() -> None:
    """A column steam-manager wrote goes once the preset leaves it out, unless it is gone."""
    plan = planned(wanted(row(620), columns=ALWAYS), held(holding(row(620))))

    assert plan.drop_columns == ("price",)
    assert not plan.nothing
    removes = "It removes the column price. Notion keeps removed columns under Deleted properties."
    assert removes in plan.lines()
    assert planned(
        wanted(row(620), columns=ALWAYS), held(holding(row(620)), columns=ALWAYS)
    ).nothing


def test_a_column_the_report_lacks_is_told() -> None:
    """A column a later release dropped from the report is left out, and the preview says so."""
    want = Wanted(COLUMNS, NAMES, {620: row(620)}, ["gone"])

    lines = planned(want, held(holding(row(620)))).lines()

    assert lines[-1] == (
        "The games' report has no column gone, which the preset names: it is left out."
    )


def test_a_filter_that_keeps_no_app_says_it_empties_the_copy() -> None:
    """A filter that keeps nothing would remove every row, which the preview warns of."""
    plan = planned(wanted(), held(holding(row(620))))

    assert "The preset's filter keeps no app: this empties the copy." in plan.lines()


def test_the_preview_warns_of_the_block_limit() -> None:
    """Rows added count against a Free workspace's blocks; a long run says how long it takes."""
    blocks = (
        "Each row added is a block, and a Free Notion workspace holds a limited number of them "
        "unless the token is a personal access token; deleting a row gives none back."
    )
    many = planned(wanted(*(row(appid) for appid in range(1, 182))), held()).lines()
    changing = planned(wanted(row(620, price=1.0)), held(holding(row(620)))).lines()

    assert blocks in many
    assert "It takes about 2 minutes, at about 180 writes a minute." in many
    assert not any("block" in line or "minutes" in line for line in changing)


@pytest.mark.parametrize(
    ("names", "said"),
    [
        (Names(("a, b",), ()), "a name can't hold a comma, which the status 'a, b' holds"),
        (
            Names(("x,y",), ("Co-op", "Couch, sofa")),
            ("a name can't hold a comma, which the status 'x,y' and the list 'Couch, sofa' hold"),
        ),
        (
            Names(("Backlog", "playing", "backlog"), ()),
            (
                "the statuses 'Backlog' and 'backlog' differ only in case, which an import can't "
                "tell apart"
            ),
        ),
        (
            Names((), tuple(f"List {number}" for number in range(1001))),
            "Notion offers at most 1,000 names in a column, and there are 1,001 lists",
        ),
    ],
    ids=["a comma", "two commas", "in other capitals", "too many"],
)
def test_a_name_notion_refuses_stops_the_export(names: Names, said: str) -> None:
    """A status or list Notion would refuse or merge is named before anything is written."""
    with pytest.raises(CloudError) as caught:
        planned(wanted(row(620), names=names), None, managed=())

    assert str(caught.value) == said


NOW: Final = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)
"""When the applying tests export."""
TODAY: Final = date(2026, 12, 19)
"""The day they track apps on."""
UNFETCHED: Final = 999_990
"""An app no sync has fetched."""
GAMES: Final = reports(home_country="BR")["v_games"]
"""The report of the games."""
TRACKED: Final = GridPreset(
    where="tracking_status IS NOT NULL",
    order="appid",
    columns=("owned", "steam_release_date", "genres", "website", "price"),
)
"""The tracked apps, with a flag, a date, names, a link and a price."""
COPY: Final = "Games"
"""The cloud copy the applying tests export to."""
BLOCK_LIMIT: Final = refusal(403, "restricted_resource", block_limit="block_creation")
"""What Notion answers a row once a Free workspace has all its blocks."""


@pytest.fixture(name="opened")
def opened_fixture(tmp_path: Path) -> Iterator[OpenProfile]:
    """
    Open a profile tracking Portal 2, in Co-op, with an empty list, and a copy to export it to.

    :param tmp_path: Where the profile goes.
    :yield: The profile.
    """
    with open_profile(portal_profile(tmp_path, GABEN)) as opened:
        statuses.give(opened.engine, "playing", [620], TODAY)
        custom_lists.create(opened.engine, "Empty")
        custom_lists.add(opened.engine, "Co-op", [620], create=True)
        copy = CloudCopy(platform=Platform.NOTION, target=PAGE, preset="Tracked")
        keep_copy(opened.folder, COPY, copy)
        yield opened


def export(
    opened: OpenProfile,
    fake: FakeNotion,
    preset: GridPreset = TRACKED,
    *,
    progress: Progress = QUIET,
    saving: AbstractContextManager[object] = nullcontext(),  # noqa: B008  # it holds nothing
) -> tuple[ExportPlan, ExportReport]:
    """
    Export to the copy, as the command does once the user agreed.

    :param opened: The profile.
    :param fake: The Notion it exports to.
    :param preset: The copy's preset.
    :param progress: What the run tells of its progress goes there.
    :param saving: What the run holds as it saves the settings.
    :return: The plan, and what applying it did.
    """

    async def run() -> tuple[ExportPlan, ExportReport]:
        copy = read_settings(opened.folder).cloud_copies[COPY]
        notion = fake.notion()
        have = await notion.read(copy.table, copy.columns) if copy.table else None
        with opened.engine.connect() as connection:
            record = read_record(connection, COPY)
        want = read_wanted(opened.engine, GAMES, preset, most=MOST_ROWS)
        plan = plan_export(
            Notion, want, have, managed=copy.columns, record=record, known=want.rows
        )
        report = await apply_export(
            opened,
            notion,
            COPY,
            plan,
            copy=copy,
            now=lambda: NOW,
            progress=progress,
            saving=saving,
        )
        return plan, report

    return asyncio.run(run())


def failing(
    answer: httpx2.Response, method: str, prefix: str
) -> Callable[[str, str, object], httpx2.Response | None]:
    """
    Make Notion answer some writes with an error.

    :param answer: The error.
    :param method: The writes' method.
    :param prefix: How their path starts.
    :return: What :attr:`FakeNotion.fail` takes.
    """
    return lambda asked, path, _: answer if asked == method and path.startswith(prefix) else None


def test_a_second_export_changes_nothing(opened: OpenProfile) -> None:
    """What Notion gives back is what was sent: dates, decimals, flags, names and links."""
    fake = FakeNotion()
    first, report = export(opened, fake)
    assert first.creating
    assert report.complete
    fake.asked.clear()

    second, again = export(opened, fake)

    assert second.nothing, second.lines()
    assert not fake.writes
    assert again.lines() == ["1 row was as it should be."]
    copy = read_settings(opened.folder).cloud_copies[COPY]
    assert copy.columns == tuple(column.name for column in second.columns)
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert record.exported_at == "2026-12-19 18:30:00"
    assert record.apps == {620: Sent("playing", frozenset({"Co-op"}))}


def test_an_app_in_more_than_100_lists_is_cut_and_counted(opened: OpenProfile) -> None:
    """Notion takes 100 names a cell: the rest are counted, and the record holds what was sent."""
    for number in range(100):
        custom_lists.add(opened.engine, f"List {number:03}", [620], create=True)

    plan, report = export(opened, FakeNotion())

    assert plan.cut == report.cut == 1
    assert "1 name past the 100 a cell takes is left out." in plan.lines()
    assert "1 name past the 100 a cell takes was left out." in report.lines()
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert len(record.apps[620].lists) == 100


def test_a_refused_row_drops_no_option(opened: OpenProfile) -> None:
    """Until every row is written, no option or column goes; the next export finishes."""
    fake = FakeNotion()
    export(opened, fake)
    custom_lists.delete_list(opened.engine, "Empty")
    statuses.give(opened.engine, "played", [620], TODAY)
    fewer = TRACKED.model_copy(update={"columns": ("owned",)})
    fake.fail = failing(refusal(400, "validation_error", "No."), "PATCH", "pages/")

    _, report = export(opened, fake, fewer)

    assert len(fake.sources) == 1
    source = next(iter(fake.sources.values()))
    assert not report.complete
    assert "1 row failed: 620 Portal 2 (Notion refused it: No.)." in report.lines()
    assert {"genres", "price"} <= set(source["properties"])
    options = source["properties"][LISTS]["multi_select"]["options"]
    assert [option["name"] for option in options] == ["Co-op", "Empty"]

    fake.fail = lambda *_: None
    _, done = export(opened, fake, fewer)

    assert done.complete
    assert not {"genres", "price"} & set(source["properties"])
    options = source["properties"][LISTS]["multi_select"]["options"]
    assert [option["name"] for option in options] == ["Co-op"]


def test_a_column_added_is_kept_though_a_row_is_refused(opened: OpenProfile) -> None:
    """A column the export added is steam-manager's, so the next export doesn't refuse it."""
    fake = FakeNotion()
    export(opened, fake, TRACKED.model_copy(update={"columns": ("owned",)}))
    statuses.give(opened.engine, "played", [620], TODAY)
    fake.fail = failing(refusal(400, "validation_error", "No."), "PATCH", "pages/")

    _, report = export(opened, fake)

    assert not report.complete
    assert "price" in read_settings(opened.folder).cloud_copies[COPY].columns

    fake.fail = lambda *_: None
    plan, done = export(opened, fake)

    assert not plan.add_columns
    assert done.complete


def test_a_first_export_cut_off_goes_on_in_the_same_database(opened: OpenProfile) -> None:
    """The database's id is kept as soon as it is made, so the next export adds to it."""
    statuses.give(opened.engine, "backlog", [UNFETCHED], TODAY)
    fake = FakeNotion()
    added: list[object] = []

    def limit(method: str, path: str, body: object) -> httpx2.Response | None:
        if (method, path) == ("POST", "pages"):
            added.append(body)
            return BLOCK_LIMIT if len(added) > 1 else None
        return None

    fake.fail = limit
    _, report = export(opened, fake)

    assert not report.complete
    assert (
        "The export stopped: the Notion workspace has reached its Free plan's block limit."
        in report.lines()
    )
    assert "personal access token" in report.advice

    fake.fail = lambda *_: None
    plan, done = export(opened, fake)

    assert not plan.creating
    assert done.complete
    assert len(fake.sources) == 1
    source = next(iter(fake.sources))
    assert len(fake.databases) == 1
    assert len(fake.rows(source)) == 2


def test_a_refused_schema_writes_no_row(opened: OpenProfile) -> None:
    """Columns and names go first: when Notion refuses them, no row is sent, and none is kept."""
    fake = FakeNotion()
    first, _ = export(opened, fake, TRACKED.model_copy(update={"columns": ("owned",)}))
    statuses.give(opened.engine, "played", [620], TODAY)
    fake.fail = failing(refusal(400, "validation_error", "No."), "PATCH", "data_sources/")
    fake.asked.clear()

    _, report = export(opened, fake)

    assert report.lines() == [
        "The export stopped: Notion refused it: No.",
        "Export again to send the rest.",
    ]
    assert [path.partition("/")[0] for _, path in fake.writes] == ["data_sources"]
    copy = read_settings(opened.folder).cloud_copies[COPY]
    assert copy.columns == tuple(column.name for column in first.columns)


def test_ten_refusals_in_a_row_stop(opened: OpenProfile) -> None:
    """A row refused doesn't stop the others, but ten in a row do, as they would all fail."""
    statuses.give(opened.engine, "backlog", range(UNFETCHED, UNFETCHED + 11), TODAY)
    fake = FakeNotion()
    fake.fail = failing(refusal(400, "validation_error", "No."), "POST", "pages")

    _, report = export(opened, fake)

    assert fake.writes.count(("POST", "pages")) == 10
    assert len(report.failed) == 10
    assert (
        "The export stopped: 10 requests failed in a row, the last with: Notion refused it: No."
        in report.lines()
    )


def test_the_block_limit_stops_at_once(opened: OpenProfile) -> None:
    """Removals and changes go first, so the block limit stops the run only at the additions."""
    statuses.give(opened.engine, "backlog", [UNFETCHED], TODAY)
    fake = FakeNotion()
    export(opened, fake)
    statuses.clear(opened.engine, [UNFETCHED])
    statuses.give(opened.engine, "played", [620], TODAY)
    statuses.give(opened.engine, "backlog", [UNFETCHED + 1, UNFETCHED + 2], TODAY)
    fake.fail = failing(BLOCK_LIMIT, "POST", "pages")
    fake.asked.clear()

    _, report = export(opened, fake)

    assert [method for method, _ in fake.writes] == ["PATCH", "PATCH", "POST"]
    assert (report.done["removed"], report.done["changed"], report.done["added"]) == (1, 1, 0)
    assert not report.failed
    assert not report.complete


def test_a_row_whose_answer_was_lost_isnt_added_twice(opened: OpenProfile) -> None:
    """A row Notion saved before failing is found by the next export, not added again."""
    fake = FakeNotion()
    fake.lose = lambda method, path, _: (method, path) == ("POST", "pages")

    _, report = export(opened, fake)

    assert not report.complete
    assert report.failed[0].startswith("620 Portal 2 (POST https://api.notion.com/v1/pages")

    fake.lose = lambda *_: False
    plan, again = export(opened, fake)

    assert len(fake.sources) == 1
    source = next(iter(fake.sources))
    assert not plan.adding
    assert again.complete
    assert len(fake.rows(source)) == 1


def test_a_failed_drop_stops_after_the_rows(opened: OpenProfile) -> None:
    """Every row is written and recorded; the columns to drop stay for the next export to drop."""
    fake = FakeNotion()
    export(opened, fake)
    statuses.give(opened.engine, "played", [620], TODAY)
    custom_lists.delete_list(opened.engine, "Empty")

    def dropping(method: str, path: str, body: Any) -> httpx2.Response | None:  # noqa: ANN401  # JSON
        drops = method == "PATCH" and path.startswith("data_sources/")
        return (
            refusal(400, "validation_error", "No.")
            if drops and None in body["properties"].values()
            else None
        )

    fake.fail = dropping
    _, report = export(opened, fake, TRACKED.model_copy(update={"columns": ("owned",)}))

    assert report.stopped == ["Notion refused it: No."]
    assert report.done["changed"] == 1
    assert "price" in read_settings(opened.folder).cloud_copies[COPY].columns
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert record.apps[620].status == "played"
    assert "Empty" in record.names.lists


ENDED: Final = "the cloud copy Games was removed or exported again while the export ran"
"""Why an export stops once its copy, or the copy's record, is no longer its own."""
MEANWHILE: Final = pytest.mark.parametrize(
    ("method", "prefix"),
    [("POST", "databases"), ("POST", "pages"), ("PATCH", "data_sources/")],
    ids=["as the database is made", "as the rows are written", "as the columns are dropped"],
)
"""When something else changes the copy: as Notion is asked that of its export."""


def meanwhile(
    opened: OpenProfile, fake: FakeNotion, method: str, prefix: str, change: Callable[[], object]
) -> ExportReport:
    """
    Export to the copy while another terminal changes it, once, as Notion is asked something.

    :param opened: The profile.
    :param fake: The Notion, which gets a whole export first when it is a change of the columns.
    :param method: The method of the request during which it changes.
    :param prefix: How its path starts.
    :param change: Changes the copy.
    :return: What the export did.
    """
    if method == "PATCH":
        export(opened, fake)
    changed: list[object] = []

    def changing(asked: str, path: str, _: object) -> None:
        if asked == method and path.startswith(prefix) and not changed:
            changed.append(change())

    fake.fail = changing
    _, report = export(opened, fake, OWNED if method == "PATCH" else TRACKED)
    assert changed
    return report


@MEANWHILE
def test_an_export_whose_copy_was_removed_meanwhile_stops(
    opened: OpenProfile, method: str, prefix: str
) -> None:
    """A copy removed in another terminal ends the run, which leaves no record behind."""
    fake = FakeNotion()
    context = fake_context(opened.folder.parent, fake, MemoryStore())

    report = meanwhile(opened, fake, method, prefix, lambda: remove_copy(context, opened, COPY))

    assert report.lines()[-1] == f"The export stopped: {ENDED}."
    with opened.engine.connect() as connection:
        assert not exported(connection)


@MEANWHILE
def test_an_export_follows_a_copy_renamed_meanwhile(
    opened: OpenProfile, method: str, prefix: str
) -> None:
    """A copy renamed in another terminal is still the run's: all it sends is recorded."""
    fake = FakeNotion()
    context = fake_context(opened.folder.parent, fake, MemoryStore())

    report = meanwhile(
        opened, fake, method, prefix, lambda: rename_copy(context, opened, COPY, "Library")
    )

    assert report.complete
    [(name, copy)] = read_settings(opened.folder).cloud_copies.items()
    assert name == "Library"
    assert list(fake.sources) == [copy.table]
    assert ("price" in copy.columns) == (method != "PATCH")
    with opened.engine.connect() as connection:
        assert exported(connection) == {"Library": "2026-12-19 18:30:00"}
        record = read_record(connection, "Library")
    assert record is not None
    assert record.apps == {620: Sent("playing", frozenset({"Co-op"}))}


def test_a_copy_that_took_the_name_gets_none_of_the_rows(opened: OpenProfile) -> None:
    """A run's rows go in its own copy's record, though another copy has the name it began with."""
    statuses.give(opened.engine, "backlog", [UNFETCHED], TODAY)
    fake = FakeNotion()
    context = fake_context(opened.folder.parent, fake, MemoryStore())
    other = CloudCopy(platform=Platform.NOTION, target=PAGE, preset="Tracked", table="2" * 32)

    def swap() -> None:
        rename_copy(context, opened, COPY, "Library")
        keep_copy(opened.folder, COPY, other)
        with opened.engine.begin() as connection:
            start_record(connection, COPY, NAMES, NOW)

    report = meanwhile(opened, fake, "POST", "pages", swap)

    assert report.complete
    assert read_settings(opened.folder).cloud_copies[COPY] == other
    with opened.engine.connect() as connection:
        ours, theirs = (read_record(connection, name) for name in ("Library", COPY))
    assert ours is not None
    assert theirs is not None
    assert (set(ours.apps), set(theirs.apps)) == ({620, UNFETCHED}, set())


def test_an_export_another_took_over_stops(opened: OpenProfile) -> None:
    """Two runs that write one copy at once would send rows twice, so the earlier one gives way."""
    fake = FakeNotion()

    def exporting() -> None:
        with opened.engine.begin() as connection:
            start_record(connection, COPY, NAMES, NOW + timedelta(minutes=1))

    report = meanwhile(opened, fake, "POST", "pages", exporting)

    assert report.stopped == [ENDED]
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert (record.exported_at, record.apps) == ("2026-12-19 18:31:00", {})


def test_a_copy_removed_as_its_export_ends_is_no_crash(opened: OpenProfile) -> None:
    """Removed between the run's last two writes here, the copy is told gone all the same."""
    fake = FakeNotion()
    context = fake_context(opened.folder.parent, fake, MemoryStore())
    export(opened, fake)
    statuses.give(opened.engine, "played", [620], TODAY)

    @contextmanager
    def saving() -> Generator[None]:
        yield
        remove_copy(context, opened, COPY)

    _, report = export(opened, fake, saving=saving())

    assert report.lines() == ["Changed 1 row.", f"The export stopped: {ENDED}."]


@pytest.mark.parametrize("stopped", [False, True], ids=["refused", "stopped"])
def test_a_first_export_that_sent_nothing_isnt_recorded(
    opened: OpenProfile, *, stopped: bool
) -> None:
    """A copy whose database never came is still one never exported, however its export ended."""
    fake = FakeNotion()

    def ending(*_: object) -> httpx2.Response:
        if stopped:
            raise asyncio.CancelledError
        return refusal(400, "validation_error", "No.")

    fake.fail = ending
    if stopped:
        with pytest.raises(asyncio.CancelledError):
            export(opened, fake)
    else:
        assert export(opened, fake)[1].stopped == ["Notion refused it: No."]

    with opened.engine.connect() as connection:
        assert not exported(connection)


def test_a_later_export_that_sent_nothing_keeps_the_record(opened: OpenProfile) -> None:
    """Without the record, the next import would take all that the copy holds over what is here."""
    fake = FakeNotion()
    export(opened, fake, OWNED)
    no = refusal(400, "validation_error", "No.")
    fake.fail = lambda *asked: no if reshapes(*asked) else None

    _, report = export(opened, fake)

    assert report.stopped == ["Notion refused it: No."]
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert set(record.apps) == {620}


def test_an_export_of_a_copy_already_gone_sends_nothing(opened: OpenProfile) -> None:
    """A copy removed just as its run begins has nowhere to be written."""
    recorder = Recorder()
    copy = read_settings(opened.folder).cloud_copies[COPY]
    plan = plan_export(Recorder, wanted(row()), None, managed=(), record=None, known=KNOWN)
    keep_copy(opened.folder, COPY, None)

    with pytest.raises(CloudError, match="was changed, exported or imported since the preview"):
        asyncio.run(
            apply_export(opened, recorder, COPY, plan, copy=copy, now=lambda: NOW, progress=QUIET)
        )

    assert not recorder.calls


def test_only_a_busy_database_ends_an_export_with_its_summary(opened: OpenProfile) -> None:
    """Any other error of the database is a bug to tell, never taken for a load that lasts."""
    fake = FakeNotion()

    def breaking(method: str, path: str, _: object) -> None:
        if (method, path) == ("POST", "pages"):
            with opened.engine.begin() as connection:
                connection.exec_driver_sql("DROP TABLE cloud_export_app")

    fake.fail = breaking

    with pytest.raises(OperationalError, match="no such table"):
        export(opened, fake)


OWNED: Final = TRACKED.model_copy(update={"columns": ("owned",)})
"""The tracked apps, with a flag alone: exporting :data:`TRACKED` next adds columns."""


WAITING: Final = "waiting for the database"
"""The part an export shows while a sync's load holds it up."""


def freeing(loads: ExitStack) -> _progress.Recorder:
    """
    Record what an export shows, ending the load that holds it up once it says that it waits.

    :param loads: Holds the database while the load goes on.
    :return: The progress.
    """
    return _progress.Recorder(lambda part: loads.close() if part == WAITING else None)


def test_an_export_waits_for_a_load_to_end(opened: OpenProfile) -> None:
    """A sync that loads as the platform answers holds each record up, and loses none."""
    impatient(opened.engine)
    fake = FakeNotion()
    with ExitStack() as loads:

        def loading(method: str, path: str, _: object) -> None:
            if method == "PATCH" or path in {"databases", "pages"}:
                loads.close()
                loads.enter_context(write_locked(opened.folder / DATABASE_FILE, seconds=10))

        fake.fail = loading
        progress = freeing(loads)
        done = [export(opened, fake, preset, progress=progress)[1] for preset in (TRACKED, OWNED)]

    assert [report.complete for report in done] == [True, True]
    # The first export's only row, then the end of the second, which drops a column alone.
    assert progress.events.count(f"begin {WAITING}: None") == 2
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert set(record.apps) == {620}


def test_an_export_shows_its_wait_for_a_load(opened: OpenProfile) -> None:
    """A run a load holds up says so, though it has nothing to send and shows nothing else."""
    impatient(opened.engine)
    fake = FakeNotion()
    export(opened, fake)
    free = _progress.Recorder()

    export(opened, fake, progress=free)
    with ExitStack() as loads:
        loads.enter_context(write_locked(opened.folder / DATABASE_FILE, seconds=10))
        held_up = freeing(loads)
        export(opened, fake, progress=held_up)

    assert not free.events
    assert held_up.events == [f"begin {WAITING}: None", "end"]


def test_an_export_that_waited_too_long_tells_what_it_sent(
    opened: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load that outlasts the wait ends the run, whose summary still counts the rows it sent."""
    impatient(opened.engine)
    monkeypatch.setattr("steam_manager.cloud.exporting.recording", partial(recording, seconds=0))
    fake = FakeNotion()
    with ExitStack() as loads:

        def loading(method: str, path: str, _: object) -> None:
            if (method, path) == ("POST", "pages"):
                loads.enter_context(write_locked(opened.folder / DATABASE_FILE))

        fake.fail = loading
        _, report = export(opened, fake)

    assert report.lines() == [
        "Added 1 row.",
        f"The export stopped: {BUSY}.",
        "Export again to send the rest.",
    ]


def test_a_wait_for_a_load_keeps_no_page_from_the_settings(opened: OpenProfile) -> None:
    """An export asks the database nothing, which can wait, while it holds the settings' lock."""
    saving = threading.Lock()
    under_it: list[bool] = []
    event.listen(
        opened.engine, "before_cursor_execute", lambda *_: under_it.append(saving.locked())
    )

    _, report = export(opened, FakeNotion(), saving=saving)

    assert report.complete
    assert under_it
    assert not any(under_it)


def reshapes(method: str, path: str, _: object) -> bool:
    """
    Tell whether a request changes the columns of a database.

    :param method: Its method.
    :param path: Its path.
    :return: Whether it does.
    """
    return method == "PATCH" and path.startswith("data_sources/")


def test_a_reshape_whose_answer_is_lost_keeps_the_columns_it_added(opened: OpenProfile) -> None:
    """Columns Notion added before its answer was lost aren't taken for the user's own."""
    fake = FakeNotion()
    export(opened, fake, OWNED)
    fake.lose = reshapes

    _, report = export(opened, fake)

    assert len(report.stopped) == 1
    assert "price" in read_settings(opened.folder).cloud_copies[COPY].columns

    fake.lose = lambda *_: False
    plan, done = export(opened, fake)

    assert not plan.add_columns
    assert done.complete


def test_a_reshape_that_adds_no_column_isnt_looked_into(opened: OpenProfile) -> None:
    """When only a name was offered there is no column to look for, and the platform is down."""
    fake = FakeNotion()
    export(opened, fake)
    custom_lists.create(opened.engine, "Couch")
    fake.lose = reshapes
    _, report = export(opened, fake)

    assert len(report.stopped) == 1
    assert fake.asked[-1][0] == "PATCH"


def test_a_reshape_that_never_arrived_keeps_no_column(opened: OpenProfile) -> None:
    """Columns that weren't added are for the next export to add, not ones the user deleted."""
    fake = FakeNotion()
    export(opened, fake, OWNED)
    before = read_settings(opened.folder).cloud_copies[COPY].columns
    fake.fail = failing(httpx2.Response(503), "PATCH", "data_sources/")

    _, report = export(opened, fake)

    assert len(report.stopped) == 1
    assert read_settings(opened.folder).cloud_copies[COPY].columns == before

    fake.fail = lambda *_: None
    plan, done = export(opened, fake)

    assert "price" in [column.name for column in plan.add_columns]
    assert done.complete


@pytest.mark.parametrize(
    "after",
    [503, refusal(404, "object_not_found", "No.")],
    ids=["down", "no longer shared"],
)
def test_a_reshape_cut_off_with_the_network_tells_its_own_error(
    opened: OpenProfile, after: int | httpx2.Response
) -> None:
    """When the columns can't be read either, the run stops with the first of the two errors."""
    fake = FakeNotion()
    export(opened, fake, OWNED)
    cut: list[bool] = []

    def cutting(method: str, path: str, body: object) -> int | httpx2.Response | None:
        if reshapes(method, path, body):
            cut.append(True)
            return 503
        return after if cut else None

    fake.fail = cutting
    _, report = export(opened, fake)

    (why,) = report.stopped
    assert why.startswith("PATCH ")


def recorded_export(
    opened: OpenProfile,
    recorder: Recorder,
    want: Wanted,
    have: Held | None,
    progress: Progress = QUIET,
) -> tuple[ExportPlan, ExportReport]:
    """
    Export to the copy through the recorder, as the command does once the user agreed.

    :param opened: The profile.
    :param recorder: The platform.
    :param want: What the copy should hold.
    :param have: What it holds, or ``None`` before the first export.
    :param progress: What the run tells of its progress goes there.
    :return: The plan, and what the run did.
    """
    copy = read_settings(opened.folder).cloud_copies[COPY]
    if have is not None:
        copy = copy.model_copy(update={"table": "table", "columns": MANAGED})
        keep_copy(opened.folder, COPY, copy)
    plan = plan_export(Recorder, want, have, managed=MANAGED, record=None, known=KNOWN)
    report = asyncio.run(
        apply_export(opened, recorder, COPY, plan, copy=copy, now=lambda: NOW, progress=progress)
    )
    return plan, report


def test_rows_go_in_batches_of_the_adapters_size(opened: OpenProfile) -> None:
    """Rows go as many to a call as the platform takes, and the plan counts the calls."""
    recorder = Recorder()

    plan, report = recorded_export(opened, recorder, wanted(*map(row, range(1, 6))), None)

    assert plan.writes == 4
    assert recorder.calls == [("add", [1, 2]), ("add", [3, 4]), ("add", [5])]
    assert report.done["added"] == 5


def test_rows_as_they_should_be_are_recorded_too(opened: OpenProfile) -> None:
    """A row a stopped export sent and left out of the record is in it once the next one ran."""
    recorded_export(opened, Recorder(), wanted(row(1), row(2)), held(holding(row(1))))

    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert set(record.apps) == {1, 2}


def test_a_refused_batch_fails_each_of_its_rows(opened: OpenProfile) -> None:
    """A call refused fails each of its rows; the others are written and recorded."""
    _, report = recorded_export(
        opened, Recorder(refusing={2}), wanted(*map(row, range(1, 6))), None
    )

    assert report.failed == [
        "3 Portal 2 (Elsewhere refused it: no)",
        "4 Portal 2 (Elsewhere refused it: no)",
    ]
    assert report.done["added"] == 3
    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert set(record.apps) == {1, 2, 5}


def test_ten_requests_refused_in_a_row_stop_a_run_in_batches(opened: OpenProfile) -> None:
    """What stops a run is ten requests refused, however many rows each of them holds."""
    recorder = Recorder(refusing=range(1, 11))

    _, report = recorded_export(opened, recorder, wanted(*map(row, range(1, 25))), None)

    assert len(recorder.calls) == 10
    assert len(report.failed) == 20
    assert report.stopped == [
        "10 requests failed in a row, the last with: Elsewhere refused it: no"
    ]


def test_the_progress_counts_requests(opened: OpenProfile) -> None:
    """A run's part goes from none to all of its requests, not of its rows."""
    progress = _progress.Recorder()

    recorded_export(opened, Recorder(), wanted(*map(row, range(1, 6))), None, progress)

    assert progress.totals == {"export": 4}
    assert progress.done == {"export": 4}


class Holding(Recorder):  # pylint: disable=abstract-method  # it reads nothing, as Recorder
    """A platform that never answers the second request that adds rows."""

    def __init__(self) -> None:
        """Start with no call."""
        super().__init__()
        self.reached = asyncio.Event()
        """Set once it is asked the request it doesn't answer."""

    @override
    async def add_rows(self, table: str, rows: Sequence[Row], columns: Sequence[Column]) -> None:
        """
        Record rows added, and answer the first request alone.

        :param table: The table.
        :param rows: The rows.
        :param columns: Their columns.
        """
        await super().add_rows(table, rows, columns)
        if len(self.calls) == 2:
            self.reached.set()
            await asyncio.Event().wait()


def test_a_stopped_export_keeps_what_was_sent(opened: OpenProfile) -> None:
    """A run stopped halfway recorded each request answered, so the next sends only the rest."""
    want = wanted(*map(row, range(1, 6)))
    copy = read_settings(opened.folder).cloud_copies[COPY]
    plan = plan_export(Recorder, want, None, managed=(), record=None, known=KNOWN)

    async def stop_halfway() -> None:
        platform = Holding()
        async with asyncio.timeout(10):
            run = asyncio.create_task(
                apply_export(
                    opened, platform, COPY, plan, copy=copy, now=lambda: NOW, progress=QUIET
                )
            )
            await platform.reached.wait()
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run

    asyncio.run(stop_halfway())

    with opened.engine.connect() as connection:
        record = read_record(connection, COPY)
    assert record is not None
    assert set(record.apps) == {1, 2}
    there = held(holding(row(1)), holding(row(2)))
    again = plan_export(Recorder, want, there, managed=MANAGED, record=record, known=KNOWN)
    assert [each.appid for each in again.adding] == [3, 4, 5]
    assert (again.unchanged, again.edits) == (2, [])


def test_changes_go_before_removals_and_removals_last_row_first(opened: OpenProfile) -> None:
    """Changes go first, then removals from the copy's last row up, then additions."""
    recorder = Recorder()
    have = held(
        holding(row(620)),
        holding(row(10, "Counter-Strike")),
        holding(row(70, "Half-Life")),
        holding(row(400, "Portal")),
    )

    recorded_export(opened, recorder, wanted(row(620, price=1.0), row(5)), have)

    assert recorder.calls == [
        ("change", ["row-620"]),
        ("remove", ["row-400", "row-70"]),
        ("remove", ["row-10"]),
        ("add", [5]),
    ]


def test_a_platform_without_covers_never_changes_one() -> None:
    """A header image is no change on a platform that shows none."""
    cover = Row(620, row(620).values, "https://shared.steamstatic.com/header.jpg")

    plan = plan_export(
        Recorder, wanted(cover), held(holding(row(620))), managed=MANAGED, record=None, known=KNOWN
    )

    assert (plan.unchanged, plan.changing) == (1, [])


def test_an_untyped_copy_checks_columns_by_name() -> None:
    """A copy whose columns have no type is checked by their names alone."""
    untyped = Held(dict.fromkeys(MANAGED), NAMES, [], typed=False)
    lacking = Held(dict.fromkeys(MANAGED[:-1]), NAMES, [], typed=False)

    plan_export(Recorder, wanted(row(620)), untyped, managed=MANAGED, record=None, known=KNOWN)
    with pytest.raises(CloudError, match="price is missing"):
        plan_export(Recorder, wanted(row(620)), lacking, managed=MANAGED, record=None, known=KNOWN)


def test_the_preview_speaks_of_the_platform() -> None:
    """No line of a preview names Notion when the copy is elsewhere."""
    have = held(
        holding(row(620), **{STATUS: "backlog"}),
        holding(row(999_990, "Nobody")),
        columns=(*COLUMNS, Column("old", CellKind.TEXT)),
        names=Names((*NAMES.statuses, "wish"), NAMES.lists),
    )
    record = recorded({620: Sent("playing", frozenset({"Co-op"}))})
    changing = plan_export(
        Recorder,
        wanted(row(620, **{STATUS: "played"}), row(5)),
        have,
        managed=(*MANAGED, "old"),
        record=record,
        known=KNOWN,
    )
    creating = plan_export(Recorder, wanted(row(5)), None, managed=(), record=None, known=KNOWN)

    lines = [*changing.lines(), *creating.lines()]
    assert "It creates the table, with 7 columns." in lines
    assert not [line for line in lines if "Notion" in line]


class CaseKeeping(Recorder):  # pylint: disable=abstract-method  # it reads nothing, as Recorder
    """A platform that tells names apart by their case, as Sheets does."""

    folds: ClassVar[bool] = False


def test_a_platform_that_keeps_case_offers_a_name_recased_here() -> None:
    """A status renamed here only in case reshapes a copy whose platform keeps case."""
    renamed = Names(("Backlog",), ())
    before = Names(("backlog",), ())
    record = Record("2026-12-18 10:00:00", {}, before)

    plan = plan_export(
        CaseKeeping,
        wanted(columns=COLUMNS, names=renamed),
        held(names=before),
        managed=MANAGED,
        record=record,
        known=KNOWN,
    )

    assert plan.reshaping
    assert plan.offered == Names(("Backlog", "backlog"), ())
    assert plan.names == renamed
    assert plan.dropping
    assert not plan.made
