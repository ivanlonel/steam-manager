"""Tests for planning and applying an import: what a cloud copy brings back."""

import asyncio
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.cloud.exporting import apply_export, plan_export
from steam_manager.cloud.importing import ImportPlan, Mine, apply_import, plan_import, read_mine
from steam_manager.cloud.model import (
    LISTS,
    STATUS,
    CellKind,
    CloudCopy,
    CloudError,
    Held,
    HeldRow,
    Names,
    Platform,
    Row,
)
from steam_manager.cloud.notion import MOST_ROWS, Notion
from steam_manager.cloud.record import Record, Sent, read_record, record_apps, start_record
from steam_manager.cloud.wanted import ALWAYS, GAMES, STORE_PAGE, Wanted, read_wanted
from steam_manager.db.reports import reports
from steam_manager.organize import custom_lists, statuses
from steam_manager.presets import GridPreset
from steam_manager.profiles import keep_copy, open_profile, read_settings
from steam_manager.sync import QUIET
from tests.steam_manager._accounts import GABEN, NOW
from tests.steam_manager._database import portal_profile
from tests.steam_manager.cloud._notion import PAGE, FakeNotion

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from steam_manager.cloud.model import Value
    from steam_manager.profiles import OpenProfile

NAMES: Final = Names(("backlog", "playing", "played"), ("Co-op", "Couch"))
"""The statuses and lists both sides hold, unless a test says otherwise."""
WHEN: Final = "2026-12-19 18:30:00"
"""When the export the record keeps began."""
TODAY: Final = date(2026, 12, 20)
"""The day of the import."""
KNOWN: Final = frozenset({10, 400, 620})
"""The apps a sync fetched."""
FREE: Final = "https://store.steampowered.com/app/400/Portal/"
"""Portal's store page."""


def row(  # a row's key, app and cells, as a copy holds them
    key: str,
    appid: int | None,
    status: str | None = None,
    lists: Iterable[str] = (),
    *,
    name: str = "Portal 2",
    link: str | None = None,
) -> HeldRow:
    """
    Build a row as a cloud copy holds it.

    :param key: Its id in the copy.
    :param appid: Its appid cell.
    :param status: Its status.
    :param lists: Its lists.
    :param name: Its name.
    :param link: Its store page.
    :return: The row.
    """
    values: dict[str, Value] = {
        "name": name,
        "appid": appid,
        STATUS: status,
        LISTS: tuple(lists),
        STORE_PAGE: link,
    }
    return HeldRow(key, values, None)


def holding(*rows: HeldRow, names: Names = NAMES) -> Held:
    """
    Build what a cloud copy holds.

    :param rows: Its rows.
    :param names: The statuses and lists it offers.
    :return: What it holds.
    """
    return Held({column.name: column.kind for column in ALWAYS}, names, list(rows))


def mine(
    tracked: Mapping[int, str] | None = None,
    lists: Mapping[int, Iterable[str]] | None = None,
    *,
    names: Names = NAMES,
) -> Mine:
    """
    Build what the profile holds.

    :param tracked: Each app's status.
    :param lists: Each app's lists.
    :param names: Its statuses and lists.
    :return: What it holds.
    """
    held = {appid: frozenset(named) for appid, named in (lists or {}).items()}
    return Mine(dict(tracked or {}), held, names, KNOWN)


def recorded(apps: Mapping[int, tuple[str | None, Iterable[str]]], names: Names = NAMES) -> Record:
    """
    Build the record of an export.

    :param apps: The status and lists it sent of each app.
    :param names: The statuses and lists it sent.
    :return: The record.
    """
    sent = {appid: Sent(status, frozenset(named)) for appid, (status, named) in apps.items()}
    return Record(WHEN, sent, names)


def test_a_status_changed_in_the_cloud_comes_in() -> None:
    """A status the cloud changed since the export replaces one steam-manager left as sent."""
    plan = plan_import(
        holding(row("a", 620, "played")), mine({620: "playing"}), recorded({620: ("playing", ())})
    )

    assert plan.statuses == {620: "played"}
    assert (plan.added, plan.removed, plan.kept, plan.skipped) == ([], [], [], [])


def test_a_status_cleared_in_the_cloud_clears_it_here() -> None:
    """A status taken away in the cloud since the export is taken away here."""
    plan = plan_import(
        holding(row("a", 620)), mine({620: "playing"}), recorded({620: ("playing", ())})
    )

    assert plan.statuses == {620: None}


def test_a_status_changed_on_both_sides_keeps_ours() -> None:
    """Two changes since the export can't be ordered, so steam-manager's stays, and is named."""
    plan = plan_import(
        holding(row("a", 620, "played")), mine({620: "backlog"}), recorded({620: ("playing", ())})
    )

    assert not plan.statuses
    assert plan.kept == ["620 Portal 2: backlog here, played in the cloud"]


def test_lists_changed_in_the_cloud_since_the_export_come_in() -> None:
    """A list put in or taken out in the cloud is so here; one only steam-manager changed stays."""
    plan = plan_import(
        holding(row("a", 620, lists=("Couch",))),
        mine(
            lists={620: ("Co-op", "Mine")}, names=NAMES._replace(lists=("Co-op", "Couch", "Mine"))
        ),
        recorded({620: (None, ("Co-op",))}),
    )

    assert plan.added == [(620, "Couch")]
    assert plan.removed == [(620, "Co-op")]


def test_a_row_added_in_the_cloud_only_adds() -> None:
    """A row the export didn't send brings its status and lists in, and takes nothing away."""
    plan = plan_import(
        holding(
            row("a", 620, "playing"),
            row("b", 400, None, ("Couch",), name="Portal"),
            row("c", 10, "played", name="Counter-Strike"),
        ),
        mine({620: "playing", 400: "backlog", 10: "backlog"}, {400: ("Co-op",)}),
        recorded({620: ("playing", ())}),
    )

    assert plan.statuses == {10: "played"}
    assert plan.added == [(400, "Couch")]
    assert not plan.removed


def test_without_a_record_the_cloud_replaces_ours() -> None:
    """With no export to compare with, the cloud's statuses and lists replace those of its apps."""
    plan = plan_import(
        holding(row("a", 620), row("b", 400, "played", ("Couch",), name="Portal")),
        mine({620: "playing", 400: "backlog"}, {620: ("Co-op",), 400: ("Co-op",)}),
        None,
    )

    assert plan.statuses == {400: "played", 620: None}
    assert plan.added == [(400, "Couch")]
    assert plan.removed == [(400, "Co-op"), (620, "Co-op")]
    assert plan.lines()[0] == (
        "Nothing was exported to the copy from this profile: its statuses and lists replace "
        "those of the apps it holds."
    )


def test_a_row_naming_no_app_or_two_is_skipped() -> None:
    """A row whose appid and store page name no app, or two, brings nothing, and is named."""
    plan = plan_import(
        holding(
            row("a", None, "played", name="Mystery"),
            row("b", 620, "played", link=FREE),
        ),
        mine(),
        None,
    )

    assert not plan.statuses
    assert plan.skipped == ["Mystery: names no app", "620 Portal 2: names two apps, 620 and 400"]


def test_two_rows_of_an_app_that_disagree_are_skipped() -> None:
    """Rows of one app that agree count once; rows that disagree bring nothing, and are named."""
    plan = plan_import(
        holding(
            row("a", 620, "played"),
            row("b", 620, "playing"),
            row("c", 400, "played", name="Portal"),
            row("d", None, "played", name="Portal", link=FREE),
        ),
        mine(),
        None,
    )

    assert plan.statuses == {400: "played"}
    assert plan.skipped == ["620 Portal 2: its rows disagree"]


def test_a_row_added_with_neither_is_named() -> None:
    """A row added in the cloud with no status and no list has nothing to bring in."""
    plan = plan_import(
        holding(row("a", 620, "playing"), row("b", 400, name="Portal")),
        mine({620: "playing"}),
        recorded({620: ("playing", ())}),
    )

    assert plan.skipped == ["400 Portal: neither a status nor a list"]


def test_without_a_record_an_unknown_app_with_neither_is_named() -> None:
    """With no record, a known app with neither is cleared, and an unknown one is named."""
    plan = plan_import(
        holding(row("a", 620), row("b", 999_990, name="New game")),
        mine({620: "playing"}),
        None,
    )

    assert plan.statuses == {620: None}
    assert plan.skipped == ["999990 New game: neither a status nor a list"]


def test_a_name_deleted_here_since_the_export_isnt_brought_back() -> None:
    """A status or list the export sent, since deleted here, comes back to no app."""
    sent = Names(("backlog", "playing", "played", "Gone"), ("Co-op", "Couch", "Old"))
    plan = plan_import(
        holding(row("a", 620, "Gone", ("Old", "Couch")), names=sent),
        mine({620: "playing"}),
        recorded({620: ("playing", ())}, sent),
    )

    assert not plan.statuses
    assert plan.added == [(620, "Couch")]
    assert plan.creating == Names((), ())
    assert plan.deleted == ["620 Portal 2: the status Gone", "620 Portal 2: the list Old"]


def test_a_name_deleted_here_that_the_cloud_left_alone_isnt_named() -> None:
    """An app the export sent in a name since deleted here, and left so, is no edit to name."""
    sent = Names(("backlog", "playing", "played", "Gone"), ("Co-op", "Couch", "Old"))
    plan = plan_import(
        holding(row("a", 620, "Gone", ("Old",)), names=sent),
        mine(),
        recorded({620: ("Gone", ("Old",))}, sent),
    )

    assert plan.nothing
    assert not plan.deleted


def test_an_app_missing_from_the_cloud_keeps_its_status() -> None:
    """A row deleted in the cloud clears nothing: the next export puts it back."""
    plan = plan_import(
        holding(row("a", 620, "playing")),
        mine({620: "playing", 400: "played"}, {400: ("Co-op",)}),
        recorded({620: ("playing", ()), 400: ("played", ("Co-op",))}),
    )

    assert (plan.statuses, plan.removed) == ({}, [])
    assert plan.nothing


def test_names_match_in_any_case_and_spacing() -> None:
    """A name in other capitals or spacing is the one steam-manager has, spelled its way."""
    cloud = Names(("BACKLOG", " Playing ", "played"), ("co-op", "Couch"))
    plan = plan_import(holding(row("a", 620, " Playing ", ("CO-OP",)), names=cloud), mine(), None)

    assert plan.statuses == {620: "playing"}
    assert plan.added == [(620, "Co-op")]
    assert plan.creating == Names((), ())


def test_names_the_profile_lacks_are_created() -> None:
    """Every status and list the cloud offers that steam-manager lacks is created, unused too."""
    cloud = Names(
        ("backlog", "Replaying", "playing", "played"), ("Co-op", "Couch", "Fresh", "Spare")
    )
    plan = plan_import(holding(row("a", 620, "Replaying", ("Fresh",)), names=cloud), mine(), None)

    assert plan.creating == Names(("Replaying",), ("Fresh", "Spare"))
    assert plan.statuses == {620: "Replaying"}
    assert plan.added == [(620, "Fresh")]


def test_a_status_renamed_in_the_cloud_comes_in_as_a_new_one() -> None:
    """An import renames nothing: the new name is created, and the apps move to it."""
    cloud = Names(("backlog", "Playing now", "played"), NAMES.lists)
    plan = plan_import(
        holding(row("a", 620, "Playing now"), names=cloud),
        mine({620: "playing"}),
        recorded({620: ("playing", ())}),
    )

    assert plan.creating == Names(("Playing now",), ())
    assert plan.statuses == {620: "Playing now"}


def test_the_record_keeps_the_clouds_state_but_for_apps_kept_or_skipped() -> None:
    """After an import the record holds what the cloud does, so a later one sees only new edits."""
    plan = plan_import(
        holding(
            row("a", 620, "played"),
            row("b", 400, "playing", ("Co-op",), name="Portal"),
            row("c", 10, name="Counter-Strike"),
        ),
        mine({620: "backlog", 400: "played"}),
        recorded({620: ("playing", ()), 400: ("played", ())}),
    )

    assert plan.sent == {
        620: Sent("playing", frozenset()),
        400: Sent("playing", frozenset({"Co-op"})),
    }
    assert plan.names == NAMES


def test_the_preview_names_what_comes_in() -> None:
    """Each change is named, as are the apps kept and the rows skipped."""
    cloud = Names(("backlog", "playing", "played", "Replaying"), ("Co-op", "Couch"))
    plan = plan_import(
        holding(
            row("a", 620, "Replaying", ("Couch",)),
            row("b", 400, "played", name="Portal"),
            row("c", 999_990, "backlog", ("Co-op",), name="New game"),
            row("d", None, name="Mystery"),
            names=cloud,
        ),
        mine({620: "playing", 400: "backlog"}, {620: ("Co-op",)}),
        recorded({620: ("playing", ("Co-op",)), 400: ("playing", ())}),
    )

    assert plan.lines() == [
        "It creates the status Replaying.",
        "It changes the status of 2 apps:",
        "  620 Portal 2: playing becomes Replaying",
        "  999990 New game: none becomes backlog",
        "It puts 2 apps in lists:",
        "  620 Portal 2: Couch",
        "  999990 New game: Co-op",
        "It takes 1 app out of lists:",
        "  620 Portal 2: Co-op",
        "It keeps the status of 1 app changed here too:",
        "  400 Portal: backlog here, played in the cloud",
        "It skips 1 row:",
        "  Mystery: names no app",
        "1 app no sync has fetched comes in; the next sync fetches it.",
    ]


def test_the_summary_counts_what_changed() -> None:
    """After the run, each kind of change is counted in one sentence."""
    plan = plan_import(
        holding(row("a", 620, "played", ("Couch",)), row("b", 400, name="Portal")),
        mine({620: "playing", 400: "backlog"}, {400: ("Co-op",)}),
        None,
    )

    assert plan.summary() == [
        "Changed the status of 2 apps, put 1 app in lists, took 1 app out of lists."
    ]


def test_an_import_with_nothing_to_bring_in_says_so() -> None:
    """A copy that holds what steam-manager has brings nothing in."""
    plan = plan_import(
        holding(row("a", 620, "playing")), mine({620: "playing"}), recorded({620: ("playing", ())})
    )

    assert plan.nothing
    assert plan.lines() == [
        "Nothing to bring in: nothing changed in the copy since the last export or import."
    ]
    assert plan.summary() == ["Nothing changed."]


def test_without_a_record_nothing_to_bring_in_means_the_copy_holds_ours() -> None:
    """With no record, a copy that brings nothing holds what steam-manager has."""
    plan = plan_import(holding(row("a", 620, "playing")), mine({620: "playing"}), None)

    assert plan.lines() == ["Nothing to bring in: the copy holds what steam-manager has."]


def test_a_managed_column_changed_in_the_cloud_stops_the_import() -> None:
    """A status or list column renamed or retyped would read as every status cleared: it stops."""
    columns = {column.name: column.kind for column in ALWAYS if column.name != STATUS}
    held = Held({**columns, LISTS: CellKind.TEXT}, NAMES, [row("a", 620, "playing")])

    with pytest.raises(CloudError) as raised:
        plan_import(held, mine({620: "playing"}), recorded({620: ("playing", ())}))

    assert str(raised.value) == (
        "the columns steam-manager writes changed in the cloud copy: tracking_status is missing; "
        "custom_lists isn't a names column any more"
    )
    assert raised.value.advice == "rename or retype them there as they were"


def test_an_untyped_copy_is_checked_by_its_columns_names() -> None:
    """A copy whose columns have no type, as a sheet's, is imported when it has every name."""
    columns = dict.fromkeys(column.name for column in ALWAYS)
    rows = [row("a", 620, "played")]

    plan = plan_import(Held(columns, NAMES, rows, typed=False), mine(), None)

    assert plan.statuses == {620: "played"}
    del columns[STATUS]
    with pytest.raises(CloudError, match=r"cloud copy: tracking_status is missing$"):
        plan_import(Held(columns, NAMES, rows, typed=False), mine(), None)


def test_an_import_records_the_clouds_spelling() -> None:
    """The record keeps names as the cloud spells them, so the next export sees no edit there."""
    cloud = Names(("Backlog", "playing", "played"), ("co-op  list",))
    ours = Names(("backlog", "playing", "played"), ("Co-op list",))
    held = holding(row("a", 620, "Backlog", ("co-op  list",)), names=cloud)

    plan = plan_import(held, mine(names=ours), recorded({620: (None, ())}, ours))

    assert plan.added == [(620, "Co-op list")]
    assert plan.statuses == {620: "backlog"}
    cells: dict[str, Value] = {
        "name": "Portal 2",
        "appid": 620,
        STATUS: "backlog",
        "tracking_status_changed": TODAY.isoformat(),
        LISTS: ("Co-op list",),
        STORE_PAGE: None,
    }
    export = plan_export(
        Notion,
        Wanted(ALWAYS, ours, {620: Row(620, cells, None)}, []),
        held,
        managed=[column.name for column in ALWAYS],
        record=Record(WHEN, plan.sent, plan.names),
        known=KNOWN,
    )
    assert LISTS in export.changing[0].values
    assert export.edits == []
    assert plan.sent == {620: Sent("Backlog", frozenset({"co-op  list"}))}
    assert plan.names == cloud


def test_an_app_no_sync_fetched_reads_not_fetched_yet() -> None:
    """A row added in the cloud by its appid alone names its app as the export would."""
    plan = plan_import(holding(row("a", 999_990, "backlog", name="")), mine(), None)

    assert plan.shown[999_990] == "999990 (not fetched yet)"


def test_a_skipped_row_says_when_no_sync_fetched_its_app() -> None:
    """A row without a name says why: no sync fetched its app, or its name was cleared there."""
    plan = plan_import(
        holding(
            row("a", 999_990, "played", name=""),
            row("b", 999_990, "playing", name=""),
            row("c", 620, "played", name=""),
            row("d", 620, "playing", name=""),
        ),
        mine(),
        None,
    )

    assert plan.skipped == [
        "620 (no name): its rows disagree",
        "999990 (not fetched yet): its rows disagree",
    ]


def test_the_unfetched_count_leaves_out_apps_tracked_here() -> None:
    """An app the profile already tracks comes in as no stranger, fetched or not."""
    plan = plan_import(
        holding(row("a", 999_990, "played")),
        mine({999_990: "backlog"}),
        recorded({999_990: ("backlog", ())}),
    )

    assert plan.statuses == {999_990: "played"}
    assert plan.unfetched == 0
    assert not any("no sync has fetched" in line for line in plan.lines())


def test_the_deleted_heading_says_renamed_too() -> None:
    """A name renamed here is gone by its old name, as a deleted one is; the heading says so."""
    sent = Names(("backlog", "playing", "played", "Gone"), NAMES.lists)
    plan = plan_import(
        holding(row("a", 620, "Gone"), names=sent), mine(), recorded({620: (None, ())}, sent)
    )

    assert "It brings back nothing deleted or renamed here since the export:" in plan.lines()


@pytest.fixture(name="opened")
def opened_fixture(tmp_path: Path) -> Iterator[OpenProfile]:
    """
    Open a profile tracking Portal 2, playing, with an empty list.

    :param tmp_path: Where the profile goes.
    :yield: The profile.
    """
    with open_profile(portal_profile(tmp_path, GABEN)) as opened:
        statuses.give(opened.engine, "playing", [620], date(2026, 11, 1))
        custom_lists.create(opened.engine, "Co-op")
        yield opened


DEFAULTS: Final = Names(("backlog", "playing", "played", "dropped", "on-hold"), ("Co-op",))
"""The names the profile of the applying tests has."""


def imported(opened: OpenProfile, held: Held) -> ImportPlan:
    """
    Import a copy called Games into the profile.

    :param opened: The profile.
    :param held: What the copy holds.
    :return: What the import did.
    """
    with opened.engine.connect() as connection:
        record = read_record(connection, "Games")
    return apply_import(opened.engine, "Games", held, previewed=record, now=NOW, today=TODAY)


def test_read_mine_reads_what_the_profile_holds(opened: OpenProfile) -> None:
    """Statuses come in their order, and only the apps asked about are looked for."""
    custom_lists.add(opened.engine, "Co-op", [620])

    with opened.engine.connect() as connection:
        found = read_mine(connection, [620, 999_990])

    assert found == Mine({620: "playing"}, {620: frozenset({"Co-op"})}, DEFAULTS, frozenset({620}))


def test_a_change_is_dated_the_day_of_the_import(opened: OpenProfile) -> None:
    """A status an import changes is dated the day of the import, as one set here would be."""
    imported(opened, holding(row("a", 620, "played"), names=DEFAULTS))

    assert statuses.tracked(opened.engine)[0][2:] == ("played", TODAY.isoformat())


def test_an_import_writes_the_lists_and_the_record(opened: OpenProfile) -> None:
    """The lists and the record are written with the statuses; with no record, one begins."""
    held = holding(row("a", 620, "played", ("Co-op",)), names=DEFAULTS)

    imported(opened, held)

    assert custom_lists.lists_of(opened.engine, 620) == ["Co-op"]
    with opened.engine.connect() as connection:
        record = read_record(connection, "Games")
    assert record is not None
    assert record.exported_at == f"{NOW:%Y-%m-%d %H:%M:%S}"
    assert record.apps == {620: Sent("played", frozenset({"Co-op"}))}
    assert set(record.names.statuses) == set(DEFAULTS.statuses)


def test_an_import_takes_away_what_the_cloud_took_away(opened: OpenProfile) -> None:
    """A status cleared and a list left in the cloud since the last import are so here."""
    imported(opened, holding(row("a", 620, "playing", ("Co-op",)), names=DEFAULTS))

    imported(opened, holding(row("a", 620), names=DEFAULTS))

    assert statuses.status_of(opened.engine, 620) is None
    assert not custom_lists.lists_of(opened.engine, 620)


def test_a_list_removed_here_after_an_import_stays_removed(opened: OpenProfile) -> None:
    """The record keeps what the import brought in, so the next one doesn't bring it again."""
    held = holding(row("a", 620, "playing", ("Co-op",)), names=DEFAULTS)
    imported(opened, held)
    custom_lists.remove(opened.engine, "Co-op", [620])

    imported(opened, held)

    assert not custom_lists.lists_of(opened.engine, 620)


def test_a_status_set_after_the_preview_is_kept(opened: OpenProfile) -> None:
    """The import plans again under the write lock, so a status set meanwhile is a change here."""
    imported(opened, holding(row("a", 620, "playing"), names=DEFAULTS))
    changed = holding(row("a", 620, "dropped"), names=DEFAULTS)
    with opened.engine.connect() as connection:
        found = read_mine(connection, [620])
        preview = plan_import(changed, found, read_record(connection, "Games"))
    assert preview.statuses == {620: "dropped"}
    statuses.give(opened.engine, "on-hold", [620], TODAY)

    plan = imported(opened, changed)

    assert statuses.status_of(opened.engine, 620) == "on-hold"
    assert plan.kept == ["620 Portal 2: on-hold here, dropped in the cloud"]


def test_an_import_that_fails_changes_nothing(
    opened: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The statuses, lists and record go in one transaction: a failure leaves each as it was."""

    def failing(*_: object, **__: object) -> None:
        message = "the disk is full"
        raise OSError(message)

    monkeypatch.setattr(custom_lists, "write", failing)
    names = Names((*DEFAULTS.statuses, "Replaying"), DEFAULTS.lists)

    with pytest.raises(OSError, match="the disk is full"):
        imported(opened, holding(row("a", 620, "Replaying", ("Co-op",)), names=names))

    assert statuses.status_of(opened.engine, 620) == "playing"
    assert [name for name, _ in statuses.listed(opened.engine)] == list(DEFAULTS.statuses)
    with opened.engine.connect() as connection:
        assert read_record(connection, "Games") is None


def test_an_import_into_a_new_profile_restores_everything(tmp_path: Path) -> None:
    """Exported, then imported into an empty profile, every status, list and app is back."""
    everything = GridPreset(where="tracking_status IS NOT NULL OR custom_lists IS NOT NULL")
    with open_profile(portal_profile(tmp_path / "old", GABEN)) as old:
        statuses.add(old.engine, "Replaying")
        statuses.give(old.engine, "Replaying", [620], TODAY)
        statuses.give(old.engine, "backlog", [999_990], TODAY)
        custom_lists.add(old.engine, "Co-op", [620, 999_990], create=True)
        custom_lists.create(old.engine, "Empty")
        copy = CloudCopy(platform=Platform.NOTION, target=PAGE, preset="All")
        keep_copy(old.folder, "Games", copy)
        report = reports(home_country=read_settings(old.folder).home_country)[GAMES]
        wanted = read_wanted(old.engine, report, everything, most=MOST_ROWS)
        plan = plan_export(Notion, wanted, None, managed=(), record=None, known=set())
        fake = FakeNotion()
        asyncio.run(
            apply_export(
                old, fake.notion(), "Games", plan, copy=copy, now=lambda: NOW, progress=QUIET
            )
        )
        copy = read_settings(old.folder).cloud_copies["Games"]
        held = asyncio.run(fake.notion().read(copy.table, copy.columns))
        before = (
            statuses.listed(old.engine),
            custom_lists.listed(old.engine),
            [(each.appid, each.status) for each in statuses.tracked(old.engine)],
            custom_lists.members(old.engine, "Co-op"),
        )

    with open_profile(portal_profile(tmp_path / "new", GABEN)) as new:
        imported(new, held)
        after = (
            statuses.listed(new.engine),
            custom_lists.listed(new.engine),
            [(each.appid, each.status) for each in statuses.tracked(new.engine)],
            custom_lists.members(new.engine, "Co-op"),
        )

    assert after == before


def test_an_export_since_the_preview_stops_the_import(opened: OpenProfile) -> None:
    """An export in another terminal while the prompt waits would be undone: the import stops."""
    imported(opened, holding(row("a", 620, "playing"), names=DEFAULTS))
    changed = holding(row("a", 620, "dropped"), names=DEFAULTS)
    with opened.engine.connect() as connection:
        preview = plan_import(
            changed, read_mine(connection, [620]), read_record(connection, "Games")
        )
    with opened.engine.begin() as connection:
        start_record(connection, "Games", DEFAULTS, datetime(2026, 12, 21, tzinfo=UTC))

    with pytest.raises(
        CloudError, match="an export or import of the cloud copy Games ran since the preview"
    ) as caught:
        apply_import(
            opened.engine, "Games", changed, previewed=preview.record, now=NOW, today=TODAY
        )

    assert caught.value.advice == "import again"
    assert statuses.status_of(opened.engine, 620) == "playing"


def test_an_export_running_during_the_preview_stops_the_import(opened: OpenProfile) -> None:
    """An export begun before the preview and writing rows after it would be undone too."""
    imported(opened, holding(row("a", 620, "playing"), names=DEFAULTS))
    changed = holding(row("a", 620, "dropped"), names=DEFAULTS)
    with opened.engine.connect() as connection:
        preview = plan_import(
            changed, read_mine(connection, [620]), read_record(connection, "Games")
        )
    statuses.give(opened.engine, "played", [620], TODAY)
    with opened.engine.begin() as connection:
        record_apps(connection, "Games", {620: Sent("played", frozenset())})

    with pytest.raises(CloudError, match="ran since the preview"):
        apply_import(
            opened.engine, "Games", changed, previewed=preview.record, now=NOW, today=TODAY
        )

    assert statuses.status_of(opened.engine, 620) == "played"
