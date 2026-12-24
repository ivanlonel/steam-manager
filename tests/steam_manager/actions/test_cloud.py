"""Tests for the cloud copies' actions, as the commands and the browser call them."""

import asyncio
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager import profiles
from steam_manager.actions.cloud import (
    ADAPTERS,
    add_copy,
    list_copies,
    preview_export,
    remove_copy,
    run_export,
)
from steam_manager.cloud.model import LISTS, STATUS, CloudCopy, CloudError, Names, Platform, Row
from steam_manager.cloud.wanted import ALWAYS, STORE_PAGE
from steam_manager.credentials import GOOGLE_SERVICE, NOTION_SERVICE, remember_notion_token
from steam_manager.organize import statuses
from steam_manager.presets import GridPreset
from steam_manager.profiles import keep_copy, open_profile, read_settings, save_settings
from steam_manager.sync import QUIET
from tests._fakes import LockedServiceStore
from tests.steam_manager._accounts import GABEN, NOW, fake_context
from tests.steam_manager._database import portal_profile
from tests.steam_manager.cloud._notion import PAGE, FakeNotion
from tests.steam_manager.cloud._sheets import SPREADSHEET, FakeSheets

if TYPE_CHECKING:
    from pathlib import Path

    from steam_manager.cloud.model import Value
    from steam_manager.profiles import Settings
    from tests._fakes import MemoryStore

NOBODY: Final = GridPreset(where="appid < 0")
"""A preset that keeps no app."""
PORTAL: Final = GridPreset(where="appid = 620")
"""A preset that keeps Portal 2."""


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

    monkeypatch.setattr(profiles, "save_settings", saving)
    fake = FakeNotion()
    fake.fail = asking
    context = replace(fake_context(tmp_path, fake, store), saving=lock)

    with open_profile(folder, skip_load=True) as opened:
        other = add_copy(
            context, opened, "Other", platform=Platform.NOTION, target=PAGE, preset="Portal"
        )
        asyncio.run(other)
        preview = asyncio.run(preview_export(context, opened, "Games"))
        asyncio.run(run_export(context, opened, preview, progress=QUIET))
        remove_copy(context, opened, "Games")

    assert saves == [True, True, True]
    assert requests
    assert not any(requests)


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
