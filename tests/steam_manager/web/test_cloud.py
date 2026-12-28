"""Tests for the Cloud copies page: a profile's copies, and what its forms change."""

import html
import re
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from typing import TYPE_CHECKING, Any, Final

import pytest
from fastapi.testclient import TestClient

from steam_manager.actions.sync import SyncOutcome
from steam_manager.cloud.model import CloudCopy, Names, Platform
from steam_manager.cloud.record import drop_record, exported, start_record
from steam_manager.credentials import remember_notion_token
from steam_manager.db.engine import BUSY
from steam_manager.organize import statuses
from steam_manager.organize.common import writing
from steam_manager.presets import GridPreset
from steam_manager.profiles import DATABASE_FILE, keep_copy, read_settings, save_settings
from steam_manager.web import cloud
from steam_manager.web.app import make_web_app
from tests._fakes import MemoryStore
from tests.steam_manager._locks import impatient, write_locked
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.cloud._notion import PAGE, PLAYED, FakeNotion, edited
from tests.steam_manager.cloud._sheets import SPREADSHEET
from tests.steam_manager.web.conftest import (
    LOCAL,
    NOON,
    STEAMID,
    TODAY,
    gated_context,
    sent,
    serving,
    settled,
    syncing,
    waiting_writer,
    web_profile,
)

if TYPE_CHECKING:
    from pathlib import Path

    from httpx2 import Request, Response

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
    assert " data-fresh>" in answer.text  # so forms.js loads it again when Back brings it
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
    assert labels >= {
        f"Export to {name}",
        f"Import from {name}",
        f"Rename {name}",
        f"Change preset of {name}",
        f"Remove {name}",
    }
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
    [
        ("add", {"name": "Phone", "platform": "notion", "target": PAGE, "preset": "Owned"}),
        ("rename", {"name": "Games", "new": "Library"}),
        ("remove", {"name": "Games"}),
    ],
)
def test_a_busy_database_changes_no_copy(
    tmp_path: Path, path: str, body: dict[str, object]
) -> None:
    """While another program writes the profile, no copy is added, renamed or removed."""
    profile = web_profile(tmp_path)
    keep_copy(profile.folder, "Games", MADE)
    store = MemoryStore()
    remember_notion_token(store, STEAMID, "secret-notion-5d1f")
    try:
        with (
            serving(waiting_writer(profile), tmp_path, store, FakeNotion()) as client,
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


@pytest.mark.parametrize(
    ("page", "named", "idle", "asks"),
    [
        ("sync", "A sync or a Steam write", "No sync has run since the server started.", 0),
        ("cloud", "An export or an import", "Nothing is running.", 1),
    ],
)
def test_each_page_says_where_its_run_is(
    client: TestClient, page: str, named: str, idle: str, asks: int
) -> None:
    """One script shows both pages' runs, and learns from each page what it shows."""
    shows = client.get(f"/p/{STEAMID}/{page}").text

    [main] = re.findall(r"<main [^>]*>", shows)
    told = dict(re.findall(r'data-(\w+)="([^"]*)"', main))
    assert told == {"run": f"/p/{STEAMID}/{page}", "named": named, "idle": idle}
    assert [shows.count(f'id="{each}"') for each in ("run", "stop", "parts", "asks")] == [
        1,
        1,
        1,
        asks,
    ]
    script = (files("steam_manager.web") / "static" / "sync.js").read_text(encoding="utf-8")
    assert (script if page == "sync" else shows).count("/run.js") == 1


@pytest.mark.usefixtures("notion")
def test_the_page_marks_what_a_run_changes(client: TestClient, profile: WebProfile) -> None:
    """The script finds in a copy's line when it was last exported, and what Remove asks."""
    for name in ("Games", '<b>"x"'):
        keep_copy(profile.folder, name, NEW)

    page = client.get(f"/p/{STEAMID}/cloud").text

    lines = re.findall(r'<li data-copy="(.*?)">(.*?)</li>', page, re.DOTALL)
    assert [
        (html.unescape(name), line.count('class="count"'), line.count("data-confirm="))
        for name, line in lines
    ] == [("Games", 1, 1), ('<b>"x"', 1, 1)]


@pytest.mark.usefixtures("notion")
def test_the_page_says_where_the_focus_goes(client: TestClient, profile: WebProfile) -> None:
    """What starts a run gives the focus to it, and Cancel, which hides it, to the copies."""
    keep_copy(profile.folder, "Games", NEW)

    page = client.get(f"/p/{STEAMID}/cloud").text

    takes = re.findall(r'<section id="(\w+)"[^>]* data-key="(\w+)" tabindex="-1"', page)
    assert takes == [("run", "run"), ("copies", "copies")]
    button = r'data-key="(\w+)"[^>]*>(Go ahead|Cancel|Export|Import)</button>'
    gives = [f"{label}: {key}" for key, label in re.findall(button, page)]
    assert gives == ["Go ahead: run", "Cancel: copies", "Export: run", "Import: run"]


def test_go_ahead_is_described_by_the_preview(client: TestClient) -> None:
    """A screen reader says what the button goes ahead with, though the preview comes after it."""
    page = client.get(f"/p/{STEAMID}/cloud").text

    assert 'aria-describedby="summary">Go ahead</button>' in page
    assert page.count('id="summary"') == 1


def test_the_page_hides_its_run_until_there_is_one(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A profile whose copies nothing ran for since the server started shows no empty run."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        before = client.get(f"/p/{STEAMID}/cloud").text
        previewed(client)
        after = client.get(f"/p/{STEAMID}/cloud").text

    runs = [re.findall(r'<section id="run"[^>]*>', page) for page in (before, after)]
    assert [each.endswith(" hidden>") for [each] in runs] == [True, False]


GONE: Final = (409, {"error": "that preview is gone: export or import again"})
"""What Go ahead and Cancel answer of a preview that no longer waits."""
RUNNING: Final = f"an export or an import is running for {STEAMID}: wait for it to end, or stop it"
"""What a change answers while one runs."""


def answered(answer: Response) -> tuple[int, object]:
    """
    Read an answer.

    :param answer: The answer.
    :return: Its status and JSON.
    """
    return answer.status_code, answer.json()


def progress(client: TestClient) -> dict[str, Any]:
    """
    Ask how the profile's export, import or preview goes, as the page does.

    :param client: The client.
    :return: The run's state.
    """
    state: dict[str, Any] = client.get(f"/p/{STEAMID}/cloud/progress").json()
    return state


def previewed(client: TestClient, what: str = "export", name: str = "Games") -> dict[str, Any]:
    """
    Ask for a preview and wait for it.

    :param client: The client.
    :param what: ``export`` or ``import``.
    :param name: The copy.
    :return: The state it ended with, whose ``asks`` numbers the preview that waits.
    """
    assert sent(client, f"cloud/{what}", {"name": name}).status_code == 202
    return settled(client, page="cloud")


def agreed(client: TestClient, preview: dict[str, Any]) -> dict[str, Any]:
    """
    Go ahead with a preview and wait for the run.

    :param client: The client.
    :param preview: The state the preview ended with.
    :return: The state the run ended with.
    """
    asks = str(preview["asks"])  # as text, which is what the page's form sends
    assert sent(client, "cloud/go", {"number": asks}).status_code == 202
    return settled(client, page="cloud")


def test_an_export_is_previewed_then_run(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """The preview says what the command's says and writes nothing; Go ahead then sends it."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        preview = previewed(client, name="games")
        before = list(notion.writes)
        export = agreed(client, preview)

    assert (preview["state"], preview["what"], preview["code"]) == ("ended", "preview", 0)
    assert preview["summary"][:4] == [
        "Export to Games:",
        "It creates the database, with 7 columns, under the page.",
        "It adds 1 row:",
        "  620 Portal 2",
    ]
    assert not before
    assert (export["state"], export["what"], export["code"]) == ("ended", "export", 0)
    assert (export["summary"], export["asks"]) == (["Export to Games:", "Added 1 row."], None)
    assert [part["name"] for part in export["parts"]] == ["export"]
    [source] = notion.sources
    assert [row["properties"]["appid"] for row in notion.rows(source)] == [620]


def test_an_import_is_previewed_then_run(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A status changed in Notion comes in once the user agrees to the preview that shows it."""
    statuses.give(profile.writer, "playing", [620], TODAY)
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        agreed(client, previewed(client))
        edited(notion, PLAYED)
        preview = previewed(client, "import")
        before = statuses.status_of(profile.reader, 620)
        done = agreed(client, preview)
        after = statuses.status_of(profile.reader, 620)

    assert (preview["what"], preview["summary"]) == (
        "preview",
        [
            "Import from Games:",
            "It changes the status of 1 app:",
            "  620 Portal 2: playing becomes played",
        ],
    )
    assert (before, after) == ("playing", "played")
    assert (done["what"], done["summary"], done["asks"]) == (
        "import",
        ["Import from Games:", "Changed the status of 1 app."],
        None,
    )


def test_a_preview_with_nothing_to_do_asks_nothing(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """An export with nothing to send is recorded at once, or as soon as a sync's load ends."""
    keep_copy(profile.folder, "Games", NEW)
    impatient(profile.engine)
    with serving(profile, tmp_path, store, notion) as client:
        agreed(client, previewed(client))
        with writing(profile.engine) as connection:
            drop_record(connection, "Games")
        with write_locked(profile.folder / DATABASE_FILE):
            assert sent(client, "cloud/export", {"name": "Games"}).status_code == 202
            deadline = time.monotonic() + 10
            while len(progress(client)["parts"]) < 2:
                assert time.monotonic() < deadline, "the run never waited"
                time.sleep(0.01)
        again = settled(client, page="cloud")
        with profile.engine.connect() as connection:
            recorded = exported(connection)

    assert (again["what"], again["code"], again["asks"]) == ("preview", 0, None)
    assert again["summary"] == ["Export to Games:", "Nothing changes: 1 row is as it should be."]
    assert [part["name"] for part in again["parts"]] == [
        "reading the copy",
        "waiting for the database",
    ]
    assert list(recorded) == ["Games"]


def test_a_preview_shows_that_it_reads(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A large copy takes a while to read, so the page shows that the preview is at it."""
    keep_copy(profile.folder, "Games", NEW)
    gate = threading.Event()
    with serving(profile, tmp_path, store, notion, gate=gate) as client:
        sent(client, "cloud/export", {"name": "Games"})
        deadline = time.monotonic() + 10
        while not (parts := progress(client)["parts"]):
            assert time.monotonic() < deadline, "the preview shows nothing"
            time.sleep(0.01)
        gate.set()
        settled(client, page="cloud")

    assert [part["name"] for part in parts] == ["reading the copy"]


def test_a_preview_is_offered_only_once_its_run_ended(
    profile: WebProfile,
    tmp_path: Path,
    store: MemoryStore,
    notion: FakeNotion,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Going ahead a moment before that would find the preview still running."""
    keep_copy(profile.folder, "Games", NEW)
    planned, gate = threading.Event(), threading.Event()

    def ending(*told: Any) -> SyncOutcome:  # noqa: ANN401  # as it takes them
        planned.set()
        gate.wait(10)
        return SyncOutcome(*told)

    monkeypatch.setattr(cloud, "SyncOutcome", ending)
    with serving(profile, tmp_path, store, notion) as client:
        sent(client, "cloud/export", {"name": "Games"})
        assert planned.wait(10)
        before = progress(client)
        gate.set()
        after = settled(client, page="cloud")

    assert (before["state"], before["asks"]) == ("running", None)
    assert after["asks"] is not None


def test_go_ahead_runs_only_the_preview_it_names(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A tab whose preview another replaced sends nothing, and the one that waits still does."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        first, second = previewed(client), previewed(client)
        stale = [
            sent(client, "cloud/go", {"number": number})
            for number in (first["asks"], second["asks"] + 1)
        ]
        before, waits = list(notion.writes), progress(client)["asks"]
        done = agreed(client, second)

    assert [answered(each) for each in stale] == [GONE, GONE]
    assert not before
    assert waits == second["asks"]
    assert done["summary"] == ["Export to Games:", "Added 1 row."]


def test_preview_numbers_go_on_past_a_restart(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A tab left open across a restart never goes ahead with a preview it didn't show."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        first = previewed(client)["asks"]
    with serving(profile, tmp_path, store, notion, now=NOON + timedelta(seconds=1)) as client:
        later = previewed(client)["asks"]

    assert later > first


def test_two_go_aheads_at_once_start_one_run(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A double click, or two tabs on one preview, send each row once."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client, ThreadPoolExecutor(2) as pool:
        body = {"number": previewed(client)["asks"]}
        going = [pool.submit(sent, client, "cloud/go", body) for _ in range(2)]
        answers = [each.result().status_code for each in going]
        settled(client, page="cloud")

    assert sorted(answers) == [202, 409]
    [source] = notion.sources
    assert len(notion.rows(source)) == 1


def test_go_ahead_waits_for_another_profiles_run(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A run that can't start yet leaves its preview waiting, to go ahead with later."""
    other = web_profile(tmp_path, STEAMID + 1)
    keep_copy(profile.folder, "Games", NEW)
    keep_copy(other.folder, "Games", NEW.model_copy(update={"preset": "Owned"}))
    remember_notion_token(store, STEAMID + 1, "secret-notion-5d1f")
    gate = threading.Event()
    gate.set()
    app = make_web_app([profile, other], gated_context(tmp_path, gate, store, notion))
    try:
        with TestClient(app, base_url=LOCAL) as client:
            preview = previewed(client)
            gate.clear()
            started = client.post(
                f"/p/{STEAMID + 1}/cloud/export", json={"name": "Games"}, headers={"Origin": LOCAL}
            )
            refusal = sent(client, "cloud/go", {"number": preview["asks"]})
            waits = progress(client)
            gate.set()
            settled(client, STEAMID + 1, page="cloud")
            done = agreed(client, preview)
    finally:
        gate.set()
        app.state.close()

    busy = f"an export or an import is already running for {STEAMID + 1}"
    assert started.status_code == 202
    assert answered(refusal) == (409, {"error": f"{busy}: wait for it to end, or stop it"})
    assert (waits["asks"], waits["running"]) == (preview["asks"], str(STEAMID + 1))
    assert done["summary"] == ["Export to Games:", "Added 1 row."]


def test_cancel_drops_the_preview(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A cancelled preview leaves nothing to show, to go ahead with or to cancel again."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        body = {"number": previewed(client)["asks"]}
        answer = sent(client, "cloud/cancel", body)
        state = progress(client)
        after = [sent(client, f"cloud/{path}", body) for path in ("go", "cancel")]

    assert answered(answer) == (200, {"message": "Nothing was sent or changed."})
    assert (state["state"], state["summary"], state["asks"]) == ("idle", [], None)
    assert [answered(each) for each in after] == [GONE, GONE]
    assert not notion.writes


def test_a_copy_doesnt_change_while_a_run_goes_on(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """While an export, an import or a preview runs, the page's changes of the copies wait."""
    keep_copy(profile.folder, "Games", NEW)
    gate = threading.Event()
    adding = {"name": "More", "platform": "notion", "target": PAGE, "preset": "Couch"}
    with serving(profile, tmp_path, store, notion, gate=gate) as client:
        assert sent(client, "cloud/export", {"name": "Games"}).status_code == 202
        answers = [
            sent(client, "cloud/add", adding),
            sent(client, "cloud/rename", {"name": "Games", "new": "Library"}),
            sent(client, "cloud/preset", {"name": "Games", "preset": "Owned"}),
            sent(client, "cloud/remove", {"name": "Games"}),
        ]
        gate.set()
        settled(client, page="cloud")

    assert [answered(each) for each in answers] == [(409, {"error": RUNNING})] * 4
    assert read_settings(profile.folder).cloud_copies == {"Games": NEW}


def test_a_change_of_the_copies_drops_the_preview(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A preview of copies that changed since isn't offered; what an export did stays shown."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion) as client:
        previewed(client)
        refused = sent(client, "cloud/rename", {"name": "Nope", "new": "Library"})
        kept = progress(client)["asks"]
        sent(client, "cloud/rename", {"name": "Games", "new": "Library"})
        dropped = progress(client)
        done = agreed(client, previewed(client, name="Library"))
        sent(client, "cloud/rename", {"name": "Library", "new": "Games"})
        left = progress(client)

    assert refused.status_code == 400
    assert kept is not None
    assert (dropped["state"], dropped["asks"]) == ("idle", None)
    assert left == done


@pytest.mark.usefixtures("notion")
def test_a_preview_that_fails_says_what_to_do(profile: WebProfile, tmp_path: Path) -> None:
    """Without a token the preview ends as the command does, and nothing waits."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, MemoryStore()) as client:
        state = previewed(client)

    advice = "run steam-manager notion keep"
    assert (state["state"], state["what"], state["code"]) == ("ended", "preview", 1)
    assert state["notes"] == [f"error: no Notion token is kept for {STEAMID}: {advice}"]
    assert (state["summary"], state["asks"]) == ([], None)


def test_an_export_starts_while_a_sync_runs(tmp_path: Path) -> None:
    """The copies' platforms aren't Steam's hosts, so neither run waits for the other."""
    profile = web_profile(tmp_path)
    keep_copy(profile.folder, "Games", NEW)
    with syncing(profile, tmp_path) as client:
        state = previewed(client)  # it ends, for want of a token, while the sync goes on
        syncs = client.get(f"/p/{STEAMID}/sync/progress").json()

    assert state["state"] == "ended"
    assert syncs["state"] == "running"


def test_a_stopped_preview_changes_nothing(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """Stop ends a preview at once, saying so; with nothing running it says that."""
    keep_copy(profile.folder, "Games", NEW)
    with serving(profile, tmp_path, store, notion, gate=threading.Event()) as client:
        sent(client, "cloud/export", {"name": "Games"})
        stopped = sent(client, "cloud/stop")
        state = settled(client, page="cloud")
        again = sent(client, "cloud/stop")

    assert stopped.status_code == 204
    assert (state["state"], state["asks"]) == ("stopped", None)
    assert state["summary"] == ["Stopped. Nothing was sent or changed."]
    assert answered(again) == (409, {"error": f"nothing is running for {STEAMID}"})
    assert not notion.asked


@pytest.mark.parametrize("shutdown", [True, False])
def test_closing_the_server_stops_an_export(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion, *, shutdown: bool
) -> None:
    """The server's shutdown stops a running export and waits for it; so does closing it alone."""
    keep_copy(profile.folder, "Games", NEW)
    gate = threading.Event()
    gate.set()
    app = make_web_app([profile], gated_context(tmp_path, gate, store, notion))
    client = TestClient(app, base_url=LOCAL)
    try:
        body = {"number": previewed(client)["asks"]}
        gate.clear()
        assert sent(client, "cloud/go", body).status_code == 202
        if shutdown:
            with client:
                pass
        else:
            app.state.close()
        left = [each for each in threading.enumerate() if each.name.startswith("export ")]
        state = progress(client)
    finally:
        gate.set()
        app.state.close()

    assert not left
    assert state["state"] == "stopped"
    assert not notion.writes


def test_a_removal_waits_for_an_export_and_leaves_no_preview(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, notion: FakeNotion
) -> None:
    """A profile isn't removed while its export runs, and one added again has no run of it."""
    keep_copy(profile.folder, "Games", NEW)
    gate, steam = threading.Event(), FakeSteam()

    def service(request: Request) -> Response:
        return notion(request) if request.url.host == "api.notion.com" else steam(request)

    form = {
        "account": f"https://steamcommunity.com/profiles/{STEAMID}/",
        "home_country": "US",
        "fallback_countries": "",
        "language": "english",
    }
    with serving(profile, tmp_path, store, service, gate=gate) as client:
        sent(client, "cloud/export", {"name": "Games"})
        refused = sent(client, "remove")
        gate.set()
        waits = settled(client, page="cloud")["asks"]
        removed = sent(client, "remove")
        added = client.post("/profiles/add", json=form, headers={"Origin": LOCAL})
        state = progress(client)
        stale = sent(client, "cloud/go", {"number": waits})

    assert answered(refused) == (409, {"error": RUNNING})
    assert waits is not None
    assert (removed.status_code, added.status_code) == (200, 200)
    assert (state["state"], state["asks"]) == ("idle", None)
    assert answered(stale) == GONE
