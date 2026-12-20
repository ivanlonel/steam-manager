"""Tests for the cloud copies' actions, as the commands and the browser call them."""

import asyncio
from typing import TYPE_CHECKING, Final

from steam_manager.actions.cloud import list_copies, preview_export
from steam_manager.cloud.model import LISTS, STATUS, CloudCopy, Names, Platform, Row
from steam_manager.cloud.wanted import ALWAYS, STORE_PAGE
from steam_manager.credentials import remember_notion_token
from steam_manager.presets import GridPreset
from steam_manager.profiles import keep_copy, open_profile, read_settings, save_settings
from tests.steam_manager._accounts import GABEN, fake_context
from tests.steam_manager._database import portal_profile
from tests.steam_manager.cloud._notion import PAGE, FakeNotion

if TYPE_CHECKING:
    from pathlib import Path

    from steam_manager.cloud.model import Value
    from tests._fakes import MemoryStore

NOBODY: Final = GridPreset(where="appid < 0")
"""A preset that keeps no app."""
PORTAL: Final = GridPreset(where="appid = 620")
"""A preset that keeps Portal 2."""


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
        asyncio.run(fake.notion().add_row(table, Row(appid, values, None), ALWAYS))
    columns = tuple(column.name for column in ALWAYS)
    copy = CloudCopy(
        platform=Platform.NOTION, target=PAGE, preset="Nobody", table=table, columns=columns
    )
    keep_copy(folder, "Games", copy)

    with open_profile(folder, skip_load=True) as opened:
        plan = asyncio.run(preview_export(fake_context(tmp_path, fake, store), opened, "games"))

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
        asyncio.run(fake.notion().add_row(table, Row(620, values, None), ALWAYS))
    columns = tuple(column.name for column in ALWAYS)
    copy = CloudCopy(
        platform=Platform.NOTION, target=PAGE, preset="Portal", table=table, columns=columns
    )
    keep_copy(folder, "Games", copy)

    with open_profile(folder, skip_load=True) as opened:
        plan = asyncio.run(preview_export(fake_context(tmp_path, fake, store), opened, "Games"))

    assert plan.unknown == []
    assert "620 Portal 2: status played goes with the row" in plan.edits


def test_list_copies_tells_when_each_was_exported(tmp_path: Path) -> None:
    """A copy never exported has no time."""
    folder = portal_profile(tmp_path, GABEN)
    keep_copy(folder, "Games", CloudCopy(platform=Platform.NOTION, target=PAGE, preset="Nobody"))

    with open_profile(folder, skip_load=True) as opened:
        assert [(name, when) for name, _, when in list_copies(opened)] == [("Games", None)]
