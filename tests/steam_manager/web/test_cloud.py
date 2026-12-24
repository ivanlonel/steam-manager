"""Tests for the Cloud copies page: a profile's copies, and what its forms change."""

import html
import re
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.cloud.model import CloudCopy, Names, Platform
from steam_manager.cloud.record import exported, start_record
from steam_manager.credentials import remember_notion_token
from steam_manager.db.engine import BUSY
from steam_manager.organize.common import writing
from steam_manager.presets import GridPreset
from steam_manager.profiles import DATABASE_FILE, keep_copy, read_settings, save_settings
from tests._fakes import MemoryStore
from tests.steam_manager._locks import write_locked
from tests.steam_manager.cloud._notion import PAGE, FakeNotion
from tests.steam_manager.cloud._sheets import SPREADSHEET
from tests.steam_manager.web.conftest import (
    LOCAL,
    STEAMID,
    sent,
    serving,
    waiting_writer,
    web_profile,
)

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from httpx2 import Response

    from steam_manager.web.common import WebProfile

NEW: Final = CloudCopy(platform=Platform.NOTION, target=PAGE, preset="Couch")
"""A copy in Notion that was never exported."""
MADE: Final = NEW.model_copy(update={"table": uuid.UUID(int=2).hex})
"""One whose database an export made."""


@pytest.fixture(name="notion")
def notion_fixture(profile: WebProfile, store: MemoryStore) -> FakeNotion:
    """
    Give the profile a preset of Portal 2 called Couch, and a token for a Notion of its own.

    :param profile: The profile.
    :param store: The credential store, which gets the token.
    :return: The Notion.
    """
    couch = GridPreset(where="appid = 620", columns=("name", "price"))
    presets = frozendict({"v_games": frozendict({"Couch": couch})})
    settings = read_settings(profile.folder)
    save_settings(profile.folder, settings.model_copy(update={"grid_presets": presets}))
    remember_notion_token(store, STEAMID, "secret-notion-5d1f")
    return FakeNotion()


def record_an_export(profile: WebProfile, name: str) -> None:
    """
    Record that an export of a copy began on 2026-12-21, at 14:03.

    :param profile: The profile.
    :param name: The copy's name.
    """
    with writing(profile.engine) as connection:
        start_record(connection, name, Names((), ()), datetime(2026, 12, 21, 14, 3, tzinfo=UTC))


def shown(page: str) -> list[tuple[str, str]]:
    """
    Read each copy's name on the page, and what is said of it.

    :param page: The page.
    :return: The names and what follows each, in the page's order.
    """
    pattern = r'<span class="name">(.*?)</span>\s*<span class="count">(.*?)</span>'
    return [(html.unescape(name), html.unescape(said)) for name, said in re.findall(pattern, page)]


def chosen(page: str, copy: str) -> list[str]:
    """
    Read what a copy's menu of presets starts on.

    :param page: The page.
    :param copy: The copy's name.
    :return: The options selected.
    """
    menu = page.split(f'aria-label="Preset of {copy}"', 1)[1].split("</select>", 1)[0]
    return re.findall(r"<option[^>]* selected>([^<]*)</option>", menu)


@pytest.mark.usefixtures("notion")
def test_the_page_lists_the_copies(client: TestClient, profile: WebProfile) -> None:
    """Each copy shows where it is, when it was last exported, and the preset it takes."""
    keep_copy(profile.folder, "Games", MADE)
    sheet = CloudCopy(
        platform=Platform.SHEETS, target=SPREADSHEET, preset="tracked", table=f"{SPREADSHEET}/1/2"
    )
    keep_copy(profile.folder, "Phone", sheet)  # made on another computer: no export recorded
    keep_copy(profile.folder, "Later", NEW)
    record_an_export(profile, "Games")

    answer = client.get(f"/p/{STEAMID}/cloud")

    assert answer.headers["Cache-Control"] == "no-store"
    assert shown(answer.text) == [
        ("Games", "in Notion, last exported 2026-12-21 14:03:00 UTC"),
        ("Phone", "in Google Sheets, never exported"),
        ("Later", "in Notion, never exported"),
    ]
    assert (chosen(answer.text, "Games"), chosen(answer.text, "Phone")) == (["Couch"], ["Tracked"])
    questions = [html.unescape(each) for each in re.findall(r'data-confirm="(.*?)"', answer.text)]
    stays = "Its database stays in Notion; what steam-manager recorded of its exports goes."
    assert questions == [
        f"Remove the cloud copy Games? {stays}",
        "Remove the cloud copy Phone? Its sheet stays in Google Sheets.",
        "Remove the cloud copy Later?",
    ]


def test_the_page_shows_a_copy_a_command_added(client: TestClient, profile: WebProfile) -> None:
    """The page reads the settings file, which a command can change while the server runs."""
    assert "<p>No cloud copy yet.</p>" in client.get(f"/p/{STEAMID}/cloud").text

    keep_copy(profile.folder, "Games", NEW)

    page = client.get(f"/p/{STEAMID}/cloud").text
    assert shown(page) == [("Games", "in Notion, never exported")]
    assert "No cloud copy yet" not in page


def test_a_copy_whose_preset_is_gone_says_so(client: TestClient, profile: WebProfile) -> None:
    """Its menu starts on what it lost, which can't be sent, so that one is chosen."""
    keep_copy(profile.folder, "Games", NEW)

    page = client.get(f"/p/{STEAMID}/cloud").text

    assert chosen(page, "Games") == ["Couch (gone)"]
    assert '<option value="" selected>Couch (gone)</option>' in page
    assert re.search(r'<select name="preset" aria-label="Preset of Games" required>', page)


def test_a_name_reads_as_text(client: TestClient, profile: WebProfile) -> None:
    """A copy named with markup and quotes is text in the page, its fields and its question."""
    name = """<b>"x"'"""
    keep_copy(profile.folder, name, NEW)

    page = client.get(f"/p/{STEAMID}/cloud").text

    assert name not in page
    assert shown(page) == [(name, "in Notion, never exported")]
    [question] = re.findall(r'data-confirm="([^"]*)"', page)
    assert html.unescape(question) == f"Remove the cloud copy {name}?"
    labels = {html.unescape(each) for each in re.findall(r'aria-label="([^"]*)"', page)}
    assert labels >= {f"Rename {name}", f"Change preset of {name}", f"Remove {name}"}
    fields = re.findall(r'<input type="hidden" name="name" value="([^"]*)">', page)
    assert {html.unescape(each) for each in fields} == {name}


def test_add_says_what_the_command_says(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """Notion shows the page the link names, and the copy is kept as the command keeps it."""
    link = f"https://www.notion.so/Games-{PAGE}"
    asked = {"name": "Games", "platform": "notion", "target": link, "preset": "couch"}
    with serving(profile, tmp_path, store, notion) as client:
        answer = sent(client, "cloud/add", asked)

    said = "Added the cloud copy Games: its first export creates its database under the page."
    assert (answer.status_code, answer.json()) == (200, {"message": said})
    assert read_settings(profile.folder).cloud_copies == {"Games": NEW}
    assert not notion.writes


@pytest.mark.usefixtures("notion")
def test_add_without_a_token_says_how_to_keep_one(profile: WebProfile, tmp_path: Path) -> None:
    """Without a Notion token nothing is asked or kept, and the refusal carries its advice."""
    asked = {"name": "Games", "platform": "notion", "target": PAGE, "preset": "Couch"}
    with serving(profile, tmp_path, MemoryStore()) as client:
        answer = sent(client, "cloud/add", asked)

    said = f"no Notion token is kept for {STEAMID}: run steam-manager notion keep"
    assert (answer.status_code, answer.json()) == (400, {"error": said})
    assert read_settings(profile.folder).cloud_copies == {}


def test_add_doesnt_wait_out_a_platform_that_is_down(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """Somebody waits at the page, so a request that fails is sent once more, not for minutes."""
    notion.fail = lambda *_: 503
    asked = {"name": "Games", "platform": "notion", "target": PAGE, "preset": "Couch"}
    with serving(profile, tmp_path, store, notion) as client:
        answer = sent(client, "cloud/add", asked)

    assert answer.status_code == 400
    assert answer.json()["error"].startswith("Notion didn't answer (")
    assert len(notion.asked) == 2


@pytest.mark.usefixtures("notion")
def test_a_copy_is_renamed_given_a_preset_and_removed(
    client: TestClient, profile: WebProfile
) -> None:
    """Each change says what its command says, and the settings and the record follow it."""
    keep_copy(profile.folder, "Games", MADE)
    record_an_export(profile, "Games")

    said = [
        sent(client, "cloud/rename", {"name": "Games", "new": "Library"}).json(),
        sent(client, "cloud/preset", {"name": "Library", "preset": "tracked"}).json(),
    ]
    kept = read_settings(profile.folder).cloud_copies
    with profile.engine.connect() as connection:
        recorded = exported(connection)
    said.append(sent(client, "cloud/remove", {"name": "Library"}).json())
    with profile.engine.connect() as connection:
        left = exported(connection)

    assert said == [
        {
            "message": "Renamed the cloud copy Games to Library. Its database in Notion keeps its"
            " title."
        },
        {
            "message": "The cloud copy Library takes its apps and columns from the preset Tracked"
            " now: the next export changes it."
        },
        {"message": "Removed the cloud copy Library; its database stays in Notion."},
    ]
    assert kept == {"Library": MADE.model_copy(update={"preset": "Tracked"})}
    assert recorded == {"Library": "2026-12-21 14:03:00"}
    assert not read_settings(profile.folder).cloud_copies
    assert not left


@pytest.mark.parametrize(
    ("path", "body", "said"),
    [
        (
            "rename",
            {"name": "Games", "new": "phone"},
            "the profile has a cloud copy called 'Phone' already",
        ),
        (
            "preset",
            {"name": "Games", "preset": "Nope"},
            "v_games has no preset 'Nope'; it has: Followed, Ignored, Owned, Tracked",
        ),
        (
            "remove",
            {"name": "Nope"},
            "the profile has no cloud copy 'Nope'; it has: Games, Phone",
        ),
    ],
)
def test_a_change_its_command_refuses_is_refused(
    client: TestClient, profile: WebProfile, path: str, body: dict[str, object], said: str
) -> None:
    """A change of a copy that can't be made says why, and changes nothing."""
    keep_copy(profile.folder, "Games", NEW)
    keep_copy(profile.folder, "Phone", NEW)

    answer = sent(client, f"cloud/{path}", body)

    assert (answer.status_code, answer.json()) == (400, {"error": said})
    assert read_settings(profile.folder).cloud_copies == {"Games": NEW, "Phone": NEW}


@pytest.mark.parametrize(
    ("path", "body"),
    [("rename", {"name": "Games", "new": "Library"}), ("remove", {"name": "Games"})],
)
def test_a_busy_database_changes_no_copy(
    tmp_path: Path, path: str, body: dict[str, object]
) -> None:
    """While another program writes the profile, a copy keeps its name, and stays."""
    profile = web_profile(tmp_path)
    keep_copy(profile.folder, "Games", MADE)
    try:
        with (
            serving(waiting_writer(profile), tmp_path, MemoryStore()) as client,
            write_locked(profile.folder / DATABASE_FILE),
        ):
            answer = sent(client, f"cloud/{path}", body)
    finally:
        profile.close()

    assert (answer.status_code, answer.json()) == (409, {"error": BUSY})
    assert read_settings(profile.folder).cloud_copies == {"Games": MADE}


def test_a_second_change_waits_for_the_first(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """While Notion answers for a copy being added, no other change of the copies goes on."""
    keep_copy(profile.folder, "Phone", NEW)
    clients: list[TestClient] = []
    answers: list[Response] = []

    def removing(*_: object) -> None:
        if clients:  # once: what the first request to Notion finds
            answers.append(sent(clients.pop(), "cloud/remove", {"name": "Phone"}))

    notion.fail = removing
    asked = {"name": "Games", "platform": "notion", "target": PAGE, "preset": "Couch"}
    with serving(profile, tmp_path, store, notion) as client:
        clients.append(client)
        assert sent(client, "cloud/add", asked).status_code == 200

    said = f"the list of cloud copies of {STEAMID} is changing: try again in a moment"
    assert [(each.status_code, each.json()) for each in answers] == [(409, {"error": said})]
    assert list(read_settings(profile.folder).cloud_copies) == ["Phone", "Games"]


def test_a_rename_beside_a_save_of_the_settings_keeps_both(
    profile: WebProfile, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A change of the copies waits for the page that saves the same file, and the other way."""
    keep_copy(profile.folder, "Games", NEW)
    renames: list[Future[Response]] = []
    with (
        serving(profile, tmp_path, MemoryStore()) as client,
        ThreadPoolExecutor(1) as pool,
    ):

        def renaming(*_: object, **_named: object) -> None:
            body = {"name": "Games", "new": "Library"}
            renames.append(pool.submit(sent, client, "cloud/rename", body))
            wait(renames, timeout=0.3)  # one that didn't wait for this save would end within it

        # Between the save's reading of the settings and its writing them.
        monkeypatch.setattr("steam_manager.web.profile.create_views", renaming)
        saved = sent(client, "settings", {"home_country": "GB", "language": "english"})
        renamed = renames[0].result()

    assert (saved.status_code, renamed.status_code) == (200, 200)
    settings = read_settings(profile.folder)
    assert (settings.home_country, list(settings.cloud_copies)) == ("GB", ["Library"])


def test_a_profile_not_served_has_no_copies(client: TestClient) -> None:
    """The page and its changes answer 404 for a profile the server doesn't serve."""
    page = f"/p/{STEAMID + 1}/cloud"
    removal = client.post(f"{page}/remove", json={"name": "Games"}, headers={"Origin": LOCAL})

    assert (client.get(page).status_code, removal.status_code) == (404, 404)
