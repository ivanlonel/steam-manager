"""Tests for the cloud copies' actions, as the commands and the browser call them."""

import asyncio
import threading
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager import profiles
from steam_manager.actions import cloud
from steam_manager.actions.cloud import (
    ADAPTERS,
    add_copy,
    change_preset,
    list_copies,
    preview_export,
    preview_import,
    remove_copy,
    rename_copy,
    run_export,
    run_import,
)
from steam_manager.actions.sync import SyncOutcome
from steam_manager.cloud.model import LISTS, STATUS, CloudCopy, CloudError, Names, Platform, Row
from steam_manager.cloud.record import Record, Sent, read_record, record_apps, start_record
from steam_manager.cloud.wanted import ALWAYS, STORE_PAGE
from steam_manager.credentials import (
    GOOGLE_SERVICE,
    NOTION_SERVICE,
    remember_google_key,
    remember_notion_token,
)
from steam_manager.organize import statuses
from steam_manager.organize.common import UserDataError
from steam_manager.presets import GridPreset
from steam_manager.profiles import (
    DATABASE_FILE,
    SettingsError,
    keep_copy,
    open_profile,
    read_settings,
    save_settings,
)
from steam_manager.sync import QUIET
from tests._fakes import FakeClock, LockedServiceStore, transport_for
from tests.steam_manager._accounts import GABEN, NOW, fake_context
from tests.steam_manager._database import portal_profile
from tests.steam_manager._locks import impatient, write_locked
from tests.steam_manager.cloud._google import KEY
from tests.steam_manager.cloud._notion import PAGE, FakeNotion
from tests.steam_manager.cloud._sheets import SPREADSHEET, FakeSheets

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from httpx2 import Request, Response
    from sqlalchemy import Engine

    from steam_manager.cloud.model import Value
    from steam_manager.profiles import OpenProfile, Settings
    from steam_manager.transport import Transport
    from tests._fakes import MemoryStore

NOBODY: Final = GridPreset(where="appid < 0")
"""A preset that keeps no app."""
PORTAL: Final = GridPreset(where="appid = 620")
"""A preset that keeps Portal 2."""
OUTRUN: Final = "the cloud copy Games was changed, exported or imported since the preview"
"""Why an export whose copy is no longer what the preview read sends nothing."""


def test_every_platform_has_an_adapter() -> None:
    """A platform the settings can name is one the actions can reach."""
    assert set(ADAPTERS) == set(Platform)


def test_a_removed_row_is_unknown_only_when_the_database_lacks_its_app(
    tmp_path: Path, store: MemoryStore
) -> None:
    """Of the rows an export removes, those naming an app no sync fetched are told apart."""
    folder = portal_profile(tmp_path, GABEN)
    presets = frozendict({"v_games": frozendict({"Nobody": NOBODY})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    remember_notion_token(store, GABEN, "secret-notion-5d1f")
    fake = FakeNotion()
    table = asyncio.run(fake.notion().create(PAGE, "Games", ALWAYS, Names((), ())))
    for appid, name in ((620, "Portal 2"), (999_990, "Not fetched")):
        values: dict[str, Value] = {
            "name": name,
            "appid": appid,
            STATUS: None,
            LISTS: (),
            STORE_PAGE: None,
        }
        asyncio.run(fake.notion().add_rows(table, [Row(appid, values, None)], ALWAYS))
    columns = tuple(column.name for column in ALWAYS)
    copy = CloudCopy(
        platform=Platform.NOTION, target=PAGE, preset="Nobody", table=table, columns=columns
    )
    keep_copy(folder, "Games", copy)

    with open_profile(folder, skip_load=True) as opened:
        context = fake_context(tmp_path, fake, store)
        plan = asyncio.run(preview_export(context, opened, "games")).plan

    assert len(plan.removing) == 2
    assert plan.unknown == ["999990 Not fetched"]


def test_a_second_row_of_a_wanted_app_names_its_edit(tmp_path: Path, store: MemoryStore) -> None:
    """A row the user copied in Notion is no unknown app, and the status it goes with is named."""
    folder = portal_profile(tmp_path, GABEN)
    presets = frozendict({"v_games": frozendict({"Portal": PORTAL})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    remember_notion_token(store, GABEN, "secret-notion-5d1f")
    fake = FakeNotion()
    names = Names(("playing", "played"), ())
    table = asyncio.run(fake.notion().create(PAGE, "Games", ALWAYS, names))
    for status in ("playing", "played"):
        values: dict[str, Value] = {
            "name": "Portal 2",
            "appid": 620,
            STATUS: status,
            LISTS: (),
            STORE_PAGE: None,
        }
        asyncio.run(fake.notion().add_rows(table, [Row(620, values, None)], ALWAYS))
    columns = tuple(column.name for column in ALWAYS)
    copy = CloudCopy(
        platform=Platform.NOTION, target=PAGE, preset="Portal", table=table, columns=columns
    )
    keep_copy(folder, "Games", copy)

    with open_profile(folder, skip_load=True) as opened:
        context = fake_context(tmp_path, fake, store)
        plan = asyncio.run(preview_export(context, opened, "Games")).plan

    assert plan.unknown == []
    assert "620 Portal 2: status played goes with the row" in plan.edits


def test_list_copies_tells_when_each_was_exported(tmp_path: Path) -> None:
    """A copy never exported has no time."""
    folder = portal_profile(tmp_path, GABEN)
    keep_copy(folder, "Games", CloudCopy(platform=Platform.NOTION, target=PAGE, preset="Nobody"))

    with open_profile(folder, skip_load=True) as opened:
        assert [(name, when) for name, _, when in list_copies(opened)] == [("Games", None)]


def portal_copy(folder: Path, store: MemoryStore, target: str = PAGE) -> None:
    """
    Give a profile the preset of Portal 2, a Notion token, and a copy of it never exported.

    :param folder: The profile's folder.
    :param store: The credential store, which gets the token.
    :param target: The page the copy goes under.
    """
    presets = frozendict({"v_games": frozendict({"Portal": PORTAL})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    remember_notion_token(store, GABEN, "secret-notion-5d1f")
    keep_copy(folder, "Games", CloudCopy(platform=Platform.NOTION, target=target, preset="Portal"))


def test_the_settings_are_saved_under_the_lock_alone(
    tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server's pages save the same file: each save holds its lock, and no request does."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    lock = threading.Lock()
    saves: list[bool] = []
    requests: list[bool] = []
    save = profiles.save_settings

    def saving(folder: Path, settings: Settings) -> None:
        saves.append(lock.locked())
        save(folder, settings)

    def asking(*_: object) -> None:
        requests.append(lock.locked())

    for module in (profiles, cloud):
        monkeypatch.setattr(module, "save_settings", saving)
    fake = FakeNotion()
    fake.fail = asking
    context = replace(fake_context(tmp_path, fake, store), saving=lock)

    with open_profile(folder, skip_load=True) as opened:
        asyncio.run(
            add_copy(
                context, opened, "Other", platform=Platform.NOTION, target=PAGE, preset="Portal"
            )
        )
        preview = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, preview, progress=QUIET))
        rename_copy(context, opened, "Games", "Library")
        change_preset(context, folder, "Library", "Owned")
        remove_copy(context, opened, "Library")

    assert saves == [True] * 5
    assert requests
    assert not any(requests)


def test_an_export_refuses_a_copy_added_again_elsewhere(
    tmp_path: Path, store: MemoryStore
) -> None:
    """A plan worked out from one copy never writes to another added since under its name."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    remember_google_key(store, GABEN, KEY)
    fake = FakeNotion()
    context = fake_context(tmp_path, fake, store)
    elsewhere = CloudCopy(platform=Platform.SHEETS, target=SPREADSHEET, preset="Portal")

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))
        keep_copy(folder, "Games", elsewhere)
        fake.asked.clear()
        with pytest.raises(CloudError, match=f"^{OUTRUN}$") as caught:
            asyncio.run(run_export(context, opened, preview, progress=QUIET))

    assert caught.value.advice == "export again"
    assert not fake.asked


def test_an_export_refuses_a_preview_used_already(tmp_path: Path, store: MemoryStore) -> None:
    """A plan that adds rows, run twice, would add them twice."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    context = fake_context(tmp_path, fake, store)

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))
        assert asyncio.run(run_export(context, opened, preview, progress=QUIET)).code == 0
        fake.asked.clear()
        with pytest.raises(CloudError, match=f"^{OUTRUN}$"):
            asyncio.run(run_export(context, opened, preview, progress=QUIET))

    assert not fake.asked


@pytest.mark.parametrize("first", [True, False], ids=["the first export", "a later one"])
def test_two_exports_at_once_send_each_row_once(
    tmp_path: Path, store: MemoryStore, *, first: bool
) -> None:
    """Two terminals can agree to one change, even while a sync loads: one of them goes on."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    presets = frozendict({"v_games": frozendict({"Portal": PORTAL, "Nobody": NOBODY})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    fake = FakeNotion()
    wait = 0.0

    async def answering(request: Request) -> Response:
        await asyncio.sleep(wait)
        return fake(request)

    @asynccontextmanager
    async def connect() -> AsyncGenerator[Transport]:
        yield transport_for(answering, FakeClock())

    context = replace(fake_context(tmp_path, fake, store), connect=connect)

    async def both(opened: OpenProfile) -> list[SyncOutcome | BaseException]:
        nonlocal wait
        previews = [await preview_export(context, opened, "Games") for _ in range(2)]
        wait = 0.5  # the other run finds the database free before this one's first answer
        with write_locked(folder / DATABASE_FILE, seconds=0.3):
            return await asyncio.gather(
                *(run_export(context, opened, each, progress=QUIET) for each in previews),
                return_exceptions=True,
            )

    with open_profile(folder, skip_load=True) as opened:
        impatient(opened.engine)
        if not first:
            change_preset(context, folder, "Games", "Nobody")
            empty = asyncio.run(preview_export(context, opened, "Games"))
            asyncio.run(run_export(context, opened, empty, progress=QUIET))
            change_preset(context, folder, "Games", "Portal")
        # A record is told from the last one's by when its export began, in whole seconds.
        context = replace(context, now=lambda: NOW + timedelta(minutes=1))
        ended = asyncio.run(both(opened))

    assert [each.summary for each in ended if isinstance(each, SyncOutcome)] == [["Added 1 row."]]
    assert [each.told for each in ended if isinstance(each, CloudError)] == [
        f"{OUTRUN}: export again"
    ]
    appids = [[row["properties"]["appid"] for row in fake.rows(source)] for source in fake.sources]
    assert appids == [[620]]


def test_a_preview_is_dated_before_it_reads_the_copy(tmp_path: Path, store: MemoryStore) -> None:
    """An edit made while a long copy is read counts as made since the preview."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    now = NOW

    def reading(*_: object) -> None:
        nonlocal now
        now = NOW + timedelta(minutes=5)

    fake.fail = reading
    context = replace(fake_context(tmp_path, fake, store), now=lambda: now)

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))

    assert now > NOW
    assert preview.read_at == NOW


def test_an_old_preview_isnt_exported(tmp_path: Path, store: MemoryStore) -> None:
    """The export would write over an edit made in the copy since, so a preview has its time."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    context = fake_context(tmp_path, fake, store)
    in_time = replace(context, now=lambda: NOW + timedelta(minutes=15))
    late = replace(context, now=lambda: NOW + timedelta(minutes=15, seconds=1))

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))
        fake.asked.clear()
        with pytest.raises(CloudError) as caught:
            asyncio.run(run_export(late, opened, preview, progress=QUIET))
        assert caught.value.told == (
            "the preview of the cloud copy Games is more than 15 minutes old, and the copy may "
            "have been edited since: export again"
        )
        assert not fake.asked
        assert asyncio.run(run_export(in_time, opened, preview, progress=QUIET)).code == 0


def test_an_import_refuses_a_copy_changed_since_the_preview(
    tmp_path: Path, store: MemoryStore
) -> None:
    """What one database held never comes in as what another one holds."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, preview, progress=QUIET))
        held = asyncio.run(preview_import(context, opened, "Games"))
        copy = read_settings(folder).cloud_copies["Games"]
        keep_copy(folder, "Games", copy.model_copy(update={"table": "2" * 32}))
        with pytest.raises(CloudError) as caught:
            run_import(context, opened, held)

    assert caught.value.told == (
        "the cloud copy Games was changed since the preview: import again"
    )


def test_a_preview_reads_the_record_before_the_copy(tmp_path: Path, store: MemoryStore) -> None:
    """An export that ends while a preview reads the copy leaves that reading out of date."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    context = fake_context(tmp_path, fake, store)

    with open_profile(folder, skip_load=True) as opened:
        first = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, first, progress=QUIET))

        def exporting(*_: object) -> None:
            fake.fail = lambda *_: None
            with opened.engine.begin() as connection:
                start_record(connection, "Games", Names((), ()), NOW + timedelta(minutes=1))

        fake.fail = exporting
        export = asyncio.run(preview_export(context, opened, "Games"))
        with pytest.raises(CloudError, match=f"^{OUTRUN}$"):
            asyncio.run(run_export(context, opened, export, progress=QUIET))
        with opened.engine.begin() as connection:
            start_record(connection, "Games", Names((), ()), NOW)
        fake.fail = exporting
        held = asyncio.run(preview_import(context, opened, "Games"))
        with pytest.raises(CloudError, match="ran since the preview"):
            run_import(context, opened, held)


def test_add_refuses_a_name_taken_while_the_platform_answered(
    tmp_path: Path, store: MemoryStore
) -> None:
    """Another terminal can take it meanwhile: a name finds one copy, or no setting is read."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    taken = read_settings(folder).cloud_copies["Games"]
    keep_copy(folder, "Games", None)
    fake = FakeNotion()
    fake.fail = lambda *_: keep_copy(folder, "games", taken)

    with (
        open_profile(folder, skip_load=True) as opened,
        pytest.raises(UserDataError, match="the profile has a cloud copy called 'games' already"),
    ):
        asyncio.run(
            add_copy(
                fake_context(tmp_path, fake, store),
                opened,
                "Games",
                platform=Platform.NOTION,
                target=PAGE,
                preset="Portal",
            )
        )

    assert list(read_settings(folder).cloud_copies) == ["games"]


def test_add_refuses_a_database_taken_while_the_platform_answered(
    tmp_path: Path, store: MemoryStore
) -> None:
    """Another terminal can add the same database meanwhile: two copies would write over it."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    table = asyncio.run(fake.notion().create(PAGE, "Games", ALWAYS, Names(("playing",), ())))
    database, _ = fake.database
    taken = read_settings(folder).cloud_copies["Games"].model_copy(update={"table": table})
    fake.fail = lambda *_: keep_copy(folder, "Games", taken)

    with (
        open_profile(folder, skip_load=True) as opened,
        pytest.raises(UserDataError, match="the cloud copy Games uses that database already"),
    ):
        asyncio.run(
            add_copy(
                fake_context(tmp_path, fake, store),
                opened,
                "Phone",
                platform=Platform.NOTION,
                target=database,
                preset="Portal",
            )
        )

    assert list(read_settings(folder).cloud_copies) == ["Games"]


def test_a_new_copy_takes_no_record_left_behind(tmp_path: Path, store: MemoryStore) -> None:
    """A copy taken out of the settings by hand leaves its record, which is no new copy's."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "Games")
    save_settings(folder, read_settings(folder).model_copy(update={"cloud_copies": frozendict()}))
    remember_notion_token(store, GABEN, "secret-notion-5d1f")
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        adding = add_copy(
            context, opened, "Games", platform=Platform.NOTION, target=PAGE, preset="Owned"
        )
        asyncio.run(adding)

        assert [(name, when) for name, _, when in list_copies(opened)] == [("Games", None)]
        assert record_of(opened.engine, "Games") is None


def test_a_copy_never_exported_leaves_nothing_behind(tmp_path: Path, store: MemoryStore) -> None:
    """Its first export would create its database, so its removal names none that stays."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        assert remove_copy(context, opened, "games") == "Removed the cloud copy Games."


def test_a_removal_the_settings_refuse_keeps_the_record(
    tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy left in the settings without its record would lose what tells its edits apart."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    context = fake_context(tmp_path, FakeNotion(), store)

    def refusing(*_: object) -> None:
        message = "the settings can't be saved"
        raise SettingsError(message)

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, preview, progress=QUIET))
        monkeypatch.setattr(profiles, "save_settings", refusing)
        with pytest.raises(SettingsError):
            remove_copy(context, opened, "Games")
        with opened.engine.connect() as connection:
            assert read_record(connection, "Games") is not None

    assert "Games" in read_settings(folder).cloud_copies


def test_a_first_export_checks_the_page_before_asking(tmp_path: Path, store: MemoryStore) -> None:
    """A page no longer shared is told by the preview, before the user is asked anything."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store, target="1" * 32)
    fake = FakeNotion()

    with (
        open_profile(folder, skip_load=True) as opened,
        pytest.raises(CloudError, match="Notion finds no page or database") as caught,
    ):
        asyncio.run(preview_export(fake_context(tmp_path, fake, store), opened, "Games"))

    assert "Connections" in caught.value.advice
    assert not fake.writes


def test_a_store_that_cant_be_read_is_a_cloud_error(tmp_path: Path) -> None:
    """A locked credential store stops the preview with its own words, not a traceback."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, LockedServiceStore(NOTION_SERVICE))
    context = fake_context(tmp_path, FakeNotion(), LockedServiceStore(NOTION_SERVICE))

    with (
        open_profile(folder, skip_load=True) as opened,
        pytest.raises(CloudError, match=r"credential store failed \(KeyringLocked\)"),
    ):
        asyncio.run(preview_export(context, opened, "Games"))


def test_a_google_store_that_cant_be_read_is_a_cloud_error(tmp_path: Path) -> None:
    """A locked store stops the preview of a copy in Google Sheets with its own words too."""
    folder = portal_profile(tmp_path, GABEN)
    store = LockedServiceStore(GOOGLE_SERVICE)
    portal_copy(folder, store)
    keep_copy(
        folder, "Games", CloudCopy(platform=Platform.SHEETS, target=SPREADSHEET, preset="Portal")
    )
    fake = FakeSheets()

    with (
        open_profile(folder, skip_load=True) as opened,
        pytest.raises(CloudError, match=r"credential store failed \(KeyringLocked\)"),
    ):
        asyncio.run(preview_export(fake_context(tmp_path, fake, store), opened, "Games"))

    assert not fake.asked


def test_notion_not_answering_is_a_cloud_error(tmp_path: Path, store: MemoryStore) -> None:
    """A request to Notion that fails stops the preview with its own words, not a traceback."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    fake.fail = lambda *_: 410

    with (
        open_profile(folder, skip_load=True) as opened,
        pytest.raises(CloudError, match=r"Notion didn't answer \(GET .* failed: HTTP 410"),
    ):
        asyncio.run(preview_export(fake_context(tmp_path, fake, store), opened, "Games"))


def test_a_token_forgotten_before_the_run_is_a_cloud_error(
    tmp_path: Path, store: MemoryStore
) -> None:
    """A token forgotten between the preview and the run stops the run before it sends."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    fake = FakeNotion()
    context = fake_context(tmp_path, fake, store)

    with open_profile(folder, skip_load=True) as opened:
        preview = asyncio.run(preview_export(context, opened, "Games"))
        store.entries.clear()
        with pytest.raises(CloudError, match="no Notion token is kept"):
            asyncio.run(run_export(context, opened, preview, progress=QUIET))

    assert not fake.writes


def test_a_tracked_app_no_sync_fetched_is_known(tmp_path: Path, store: MemoryStore) -> None:
    """A row of an app tracked here, though no sync fetched it, isn't told as unknown."""
    folder = portal_profile(tmp_path, GABEN)
    presets = frozendict({"v_games": frozendict({"Nobody": NOBODY})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    remember_notion_token(store, GABEN, "secret-notion-5d1f")
    fake = FakeNotion()
    table = asyncio.run(fake.notion().create(PAGE, "Games", ALWAYS, Names(("backlog",), ())))
    values: dict[str, Value] = {
        "name": None,
        "appid": 999_990,
        STATUS: "backlog",
        LISTS: (),
        STORE_PAGE: None,
    }
    asyncio.run(fake.notion().add_rows(table, [Row(999_990, values, None)], ALWAYS))
    columns = tuple(column.name for column in ALWAYS)
    copy = CloudCopy(
        platform=Platform.NOTION, target=PAGE, preset="Nobody", table=table, columns=columns
    )
    keep_copy(folder, "Games", copy)

    with open_profile(folder, skip_load=True) as opened:
        statuses.give(opened.engine, "backlog", [999_990], NOW.date())
        context = fake_context(tmp_path, fake, store)
        plan = asyncio.run(preview_export(context, opened, "Games")).plan

    assert len(plan.removing) == 1
    assert plan.unknown == []


SENT: Final = Sent("playing", frozenset({"Co-op"}))
"""What the last export to a copy sent of Portal 2."""


def exported_to(folder: Path, *names: str) -> None:
    r"""
    Give a profile cloud copies, each in a database of its own that an export wrote Portal 2 to.

    :param folder: The profile's folder.
    :param \*names: The copies' names.
    """
    with open_profile(folder, skip_load=True) as opened, opened.engine.begin() as connection:
        for name in names:
            copy = CloudCopy(
                platform=Platform.NOTION, target=PAGE, preset="Portal", table=f"table of {name}"
            )
            keep_copy(folder, name, copy)
            start_record(connection, name, Names(("playing",), ("Co-op",)), NOW)
            record_apps(connection, name, {620: SENT})


def record_of(engine: Engine, name: str) -> Record | None:
    """
    Read what the last export to a copy sent.

    :param engine: The profile database.
    :param name: The copy's name.
    :return: Its record, or ``None`` for none.
    """
    with engine.connect() as connection:
        return read_record(connection, name)


def test_rename_copy_keeps_its_record_and_its_place(tmp_path: Path, store: MemoryStore) -> None:
    """A new name changes nothing else: where the copy is, what was exported, or its place."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "First", "Games", "Last")
    copy = read_settings(folder).cloud_copies["Games"]
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        said = rename_copy(context, opened, "games", " Library ")
        records = [record_of(opened.engine, name) for name in ("Games", "Library")]

    assert said == (
        "Renamed the cloud copy Games to Library. Its database in Notion keeps its title."
    )
    copies = read_settings(folder).cloud_copies
    assert list(copies) == ["First", "Library", "Last"]
    assert copies["Library"] == copy
    sent = Record("2026-11-28 12:00:00", {620: SENT}, Names(("playing",), ("Co-op",)))
    assert records == [None, sent]


def test_renaming_a_copy_never_exported_names_no_database(
    tmp_path: Path, store: MemoryStore
) -> None:
    """Its first export titles its database with the new name, so no title is left behind."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        said = rename_copy(context, opened, "Games", "Library")

    assert said == "Renamed the cloud copy Games to Library."


def test_rename_copy_can_change_the_case_alone(tmp_path: Path, store: MemoryStore) -> None:
    """A copy's own name isn't taken: a rename can only spell it otherwise, record and all."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "games")
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        rename_copy(context, opened, "games", "Games")
        rename_copy(context, opened, "Games", "Games")
        record = record_of(opened.engine, "Games")

    assert list(read_settings(folder).cloud_copies) == ["Games"]
    assert record is not None
    assert record.apps == {620: SENT}


@pytest.mark.parametrize(
    ("new", "said"),
    [
        ("PHONE", "the profile has a cloud copy called 'Phone' already"),
        ("  ", "a cloud copy needs a name"),
        ("a\x1bb", r"a cloud copy's name can't hold a control character, as 'a\\x1bb' does"),
    ],
    ids=["another copy's", "none", "a control character"],
)
def test_rename_copy_refuses_what_add_refuses(
    tmp_path: Path, store: MemoryStore, new: str, said: str
) -> None:
    """A new name is one a new copy could have, and a refused one changes nothing."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "Games", "Phone")
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        with pytest.raises(UserDataError, match=f"^{said}$"):
            rename_copy(context, opened, "Games", new)
        assert record_of(opened.engine, "Games") is not None

    assert list(read_settings(folder).cloud_copies) == ["Games", "Phone"]


def test_rename_copy_replaces_a_record_left_under_the_new_name(
    tmp_path: Path, store: MemoryStore
) -> None:
    """A copy taken out of the settings by hand leaves its record, which is no other copy's."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "Games")
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        with opened.engine.begin() as connection:
            start_record(connection, "Library", Names(("dropped",), ()), NOW)
            record_apps(connection, "Library", {400: Sent("dropped", frozenset())})
        rename_copy(context, opened, "Games", "Library")
        record = record_of(opened.engine, "Library")

    assert record is not None
    assert (record.apps, record.names) == ({620: SENT}, Names(("playing",), ("Co-op",)))


def test_a_rename_the_settings_refuse_changes_nothing(
    tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record keeps the name the settings keep, or the next export would find none."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "Games")
    context = fake_context(tmp_path, FakeNotion(), store)

    def refusing(*_: object) -> None:
        message = "the settings can't be saved"
        raise SettingsError(message)

    monkeypatch.setattr(cloud, "save_settings", refusing)
    with open_profile(folder, skip_load=True) as opened:
        with pytest.raises(SettingsError):
            rename_copy(context, opened, "Games", "Library")
        records = [record_of(opened.engine, name) is None for name in ("Games", "Library")]

    assert records == [False, True]
    assert list(read_settings(folder).cloud_copies) == ["Games"]


def test_change_preset_sends_nothing(tmp_path: Path, store: MemoryStore) -> None:
    """The copy takes another preset, spelled as it is, and nothing else of it changes."""
    folder = portal_profile(tmp_path, GABEN)
    exported_to(folder, "Library")
    presets = frozendict({"v_games": frozendict({"Portal": PORTAL, "Wishlist": NOBODY})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    copy = read_settings(folder).cloud_copies["Library"]
    fake = FakeNotion()
    context = fake_context(tmp_path, fake, store)

    said = change_preset(context, folder, "library", "wishlist")

    assert said == (
        "The cloud copy Library takes its apps and columns from the preset Wishlist now: the "
        "next export changes it."
    )
    changed = copy.model_copy(update={"preset": "Wishlist"})
    assert read_settings(folder).cloud_copies == {"Library": changed}
    assert not fake.asked
    with pytest.raises(UserDataError, match=r"no preset 'Gone'; it has: .*Portal, Wishlist"):
        change_preset(context, folder, "Library", "Gone")


def test_an_export_after_a_new_preset_adds_and_removes_columns(
    tmp_path: Path, store: MemoryStore
) -> None:
    """The next export brings the new preset's columns, and takes the old one's away."""
    folder = portal_profile(tmp_path, GABEN)
    portal_copy(folder, store)
    owned, priced = (PORTAL.model_copy(update={"columns": (name,)}) for name in ("owned", "price"))
    presets = frozendict({"v_games": frozendict({"Portal": owned, "Prices": priced})})
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": presets}))
    context = fake_context(tmp_path, FakeNotion(), store)

    with open_profile(folder, skip_load=True) as opened:
        first = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, first, progress=QUIET))
        change_preset(context, folder, "Games", "Prices")
        after = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, after, progress=QUIET))

    assert [column.name for column in after.plan.add_columns] == ["price"]
    assert after.plan.drop_columns == ("owned",)
    assert read_settings(folder).cloud_copies["Games"].columns == (
        *(column.name for column in ALWAYS),
        "price",
    )
