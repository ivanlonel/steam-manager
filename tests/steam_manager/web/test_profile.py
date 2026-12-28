"""Tests for the Profile page: a profile's folder, settings, sign-in and keys."""

# pylint: disable=too-many-lines  # one test module per source module; the page has many forms

import json
import threading
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NoReturn

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.schema import CreateView

from steam_manager.actions.signin import LEFT_BEHIND
from steam_manager.answers import Kind
from steam_manager.cloud.model import CloudCopy, Platform
from steam_manager.credentials import (
    SignIn,
    recall,
    recall_google_key,
    recall_itad_key,
    recall_notion_token,
    recall_twitch_app,
    remember,
    remember_itad_key,
    remember_twitch_app,
)
from steam_manager.db.engine import BUSY
from steam_manager.db.reports import create_views, reports
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from steam_manager.presets import ChartPreset, GridPreset, Ranking
from steam_manager.profiles import (
    DATABASE_FILE,
    SETTINGS_FILE,
    Settings,
    SettingsError,
    keep_copy,
    read_settings,
    save_settings,
)
from steam_manager.web.app import make_web_app
from steam_manager.web.common import WebProfile, changing_profile
from tests._fakes import MemoryStore
from tests.steam_manager._accounts import GABEN, NO_STORE, NOW, Auth
from tests.steam_manager._locks import write_locked
from tests.steam_manager._steam import IGDB_FIXTURES, FakeSteam, refused_by_itad
from tests.steam_manager._tokens import MOBILE, fake_token
from tests.steam_manager.cloud import _google
from tests.steam_manager.cloud._notion import PAGE, FakeNotion, refusal
from tests.steam_manager.web.conftest import (
    LOCAL,
    STEAMID,
    idle,
    sent,
    serving,
    settled,
    syncing,
    waiting_writer,
    web_context,
    web_profile,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from contextlib import AbstractContextManager

    from fastapi.responses import JSONResponse
    from sqlalchemy import Engine

    from steam_manager.web.syncs import Runs
    from tests.steam_manager._cm import Received


SAVED: Final = "Saved the settings."
"""What a settings save says."""
FORM: Final = {"home_country": "BR", "fallback_countries": "US", "language": "english"}
"""The settings form as the page sends the profile's own settings, its boxes unticked."""


def save(client: TestClient, fields: Mapping[str, object]) -> tuple[int, dict[str, Any]]:
    """
    Send the settings form, as the Profile page does.

    :param client: The client.
    :param fields: The form's fields.
    :return: The answer's status and body.
    """
    answer = client.post(f"/p/{STEAMID}/settings", json=fields, headers={"Origin": LOCAL})
    return answer.status_code, answer.json()


def view_sql(profile: WebProfile, name: str) -> str:
    """
    Read the SQL a view of the profile's database was written with.

    :param profile: The profile.
    :param name: The view.
    :return: Its SQL.
    """
    with profile.reader.connect() as connection:
        found = text("SELECT sql FROM sqlite_schema WHERE type = 'view' AND name = :name")
        return str(connection.execute(found, {"name": name}).scalar_one())


def test_profile_page_shows_settings_and_status(client: TestClient, profile: WebProfile) -> None:
    """The page shows the folder, whether it is signed in and asks IGDB and IsThereAnyDeal."""
    page = client.get(f"/p/{STEAMID}/profile").text

    assert str(profile.folder) in page
    for line in ("Signed in: no", "IGDB: off", "IsThereAnyDeal: off"):
        assert f"<p>{line}</p>" in page
    assert 'name="home_country" value="BR"' in page
    assert 'name="fallback_countries" value="US"' in page
    assert '<option value="english" selected>' in page
    assert 'name="max_age:store_item" value="" placeholder="P1D"' in page
    assert 'name="max_age:listing" value="" placeholder="P7D"' in page


def test_profile_page_says_a_qr_sign_in_ends_the_old_one(client: TestClient) -> None:
    """Under the QR button, the page says the old sign-in ends first; Cancel waits hidden."""
    page = client.get(f"/p/{STEAMID}/profile").text

    note = "<p>Beginning ends the sign-in the profile has, before the code is scanned.</p>"
    assert page.index('id="signin-qr"') < page.index(note) < page.index('id="signin-scan"')
    assert '<button type="button" id="signin-cancel" hidden>Cancel</button>' in page


def test_settings_save_normalizes_and_keeps_the_rest(
    client: TestClient, profile: WebProfile
) -> None:
    """The settings are saved as profile add writes them; the columns, ranking and presets stay."""
    columns: frozendict[str, tuple[str, ...]] = frozendict({"v_games": ("appid", "name")})
    ranking = Ranking(by="wilson_score DESC", keep="1-20")
    grids = frozendict({"v_games": frozendict({"Mine": GridPreset(where="owned")})})
    charts = frozendict({"v_games": frozendict({"Bars": ChartPreset(kind="bar")})})
    rankings = frozendict({"v_wishlist": frozendict({"Best": ranking})})
    presets = {"grid_presets": grids, "chart_presets": charts, "ranking_presets": rankings}
    before = read_settings(profile.folder)
    kept = {"columns": columns, "ranking": ranking, "augmented_steam": True, **presets}
    save_settings(profile.folder, before.model_copy(update=kept))
    fields = {
        "home_country": " gb ",
        "fallback_countries": "us, de",
        "language": "german",
        "itad": "on",
        "max_age:store_item": "PT12H",
    }

    assert save(client, fields) == (200, {"message": SAVED})

    assert read_settings(profile.folder) == Settings(
        steamid=STEAMID,
        home_country="GB",
        fallback_countries=("US", "DE"),
        language="german",
        itad=True,
        max_ages=frozendict({Kind.STORE_ITEM: timedelta(hours=12)}),
        columns=columns,
        ranking=ranking,
        grid_presets=grids,
        chart_presets=charts,
        ranking_presets=rankings,
    )
    assert 'name="home_country" value="GB"' in client.get(f"/p/{STEAMID}/profile").text


def test_an_empty_max_age_takes_the_default(client: TestClient, profile: WebProfile) -> None:
    """A maximum age left empty is the default again: the kind leaves the settings."""
    own = frozendict({Kind.STORE_ITEM: timedelta(hours=12)})
    save_settings(
        profile.folder, read_settings(profile.folder).model_copy(update={"max_ages": own})
    )

    assert save(client, FORM | {"max_age:store_item": " "}) == (200, {"message": SAVED})

    assert read_settings(profile.folder).max_ages == {}


@pytest.mark.parametrize(
    ("field", "value", "named"),
    [
        ("home_country", "B", "home_country: "),
        ("language", "klingon", "language: "),
        ("max_age:store_item", "soon", "max_ages.store_item: "),
    ],
)
def test_invalid_settings_name_the_field_and_save_nothing(
    client: TestClient, profile: WebProfile, field: str, value: str, named: str
) -> None:
    """A setting that isn't valid is named, and the file stays as it was."""
    before = (profile.folder / SETTINGS_FILE).read_bytes()

    status, answer = save(client, FORM | {field: value})

    assert status == 400
    assert answer["error"].startswith(named)
    assert (profile.folder / SETTINGS_FILE).read_bytes() == before


def test_a_new_home_country_rewrites_the_views(client: TestClient, profile: WebProfile) -> None:
    """The views and the grids show the new home country's prices once it is saved."""
    assert client.get(f"/p/{STEAMID}/rows/v_games").json()["data"][0]["price"] == 33.99

    assert save(client, FORM | {"home_country": "GB"}) == (200, {"message": SAVED})

    built = CreateView(reports(home_country="GB")["v_games"], "v_games")
    assert view_sql(profile, "v_games") == str(built.compile(dialect=profile.reader.dialect))
    assert client.get(f"/p/{STEAMID}/rows/v_games").json()["data"][0]["price"] is None
    assert "<span>(GB)</span>" in client.get(f"/p/{STEAMID}/grid/v_games").text


def test_a_new_home_country_while_locked_saves_nothing(tmp_path: Path) -> None:
    """While another program holds the write lock, a new home country is refused, unsaved."""
    profile = web_profile(tmp_path)
    path = profile.folder / DATABASE_FILE
    busy = waiting_writer(profile)
    before = ((profile.folder / SETTINGS_FILE).read_bytes(), view_sql(profile, "v_games"))
    app = make_web_app([busy], web_context(tmp_path))
    try:
        with TestClient(app, base_url=LOCAL) as client, write_locked(path):
            assert save(client, FORM | {"home_country": "GB"}) == (409, {"error": BUSY})

        after = ((profile.folder / SETTINGS_FILE).read_bytes(), view_sql(profile, "v_games"))
        assert after == before
    finally:
        busy.close()
        profile.writer.dispose()


def test_a_save_keeps_what_a_command_changed_while_it_waited(
    client: TestClient, profile: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new home country can wait for the database, while a command adds a cloud copy."""
    copy = CloudCopy(platform=Platform.NOTION, target=PAGE, preset="Owned")

    def waited(engine: Engine, *, home_country: str) -> None:
        keep_copy(profile.folder, "Games", copy)
        create_views(engine, home_country=home_country)

    monkeypatch.setattr("steam_manager.web.profile.create_views", waited)

    assert save(client, FORM | {"home_country": "GB"}) == (200, {"message": SAVED})
    kept = read_settings(profile.folder)
    assert (kept.home_country, dict(kept.cloud_copies)) == ("GB", {"Games": copy})


def test_settings_that_cant_be_saved_leave_the_views_as_they_were(
    client: TestClient, profile: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A settings file that can't be replaced is named, and the views keep the old country."""

    def refuse(**_named: object) -> NoReturn:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("steam_manager.profiles.tempfile.mkstemp", refuse)
    path = profile.folder / SETTINGS_FILE
    before = (path.read_bytes(), view_sql(profile, "v_games"))

    answer = save(client, FORM | {"home_country": "GB"})

    assert answer == (500, {"error": f"can't save {path}: Permission denied"})
    assert (path.read_bytes(), view_sql(profile, "v_games")) == before
    assert 'name="home_country" value="BR"' in client.get(f"/p/{STEAMID}/profile").text


def test_a_failed_save_is_named_when_the_views_cant_go_back_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When another program takes the database as the save fails, the save's failure is named."""
    profile = web_profile(tmp_path)
    busy = waiting_writer(profile)
    with ExitStack() as held:

        def refuse(**_named: object) -> NoReturn:
            held.enter_context(write_locked(profile.folder / DATABASE_FILE))
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr("steam_manager.profiles.tempfile.mkstemp", refuse)
        try:
            with TestClient(make_web_app([busy], web_context(tmp_path)), base_url=LOCAL) as client:
                answer = save(client, FORM | {"home_country": "GB"})
        finally:
            busy.close()
            profile.writer.dispose()

    failed = f"can't save {profile.folder / SETTINGS_FILE}: Permission denied"
    assert answer == (500, {"error": failed})


def test_an_unchanged_home_country_saves_while_another_program_writes(tmp_path: Path) -> None:
    """Views already current are only read, so a save that keeps the country waits for no lock."""
    profile = web_profile(tmp_path)
    busy = waiting_writer(profile)
    try:
        with (
            TestClient(make_web_app([busy], web_context(tmp_path)), base_url=LOCAL) as client,
            write_locked(profile.folder / DATABASE_FILE),
        ):
            assert save(client, FORM | {"language": "german"}) == (200, {"message": SAVED})
        assert read_settings(profile.folder).language == "german"
    finally:
        busy.close()
        profile.writer.dispose()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("settings", ["secret-1"]),
        ("settings", {"home_country": ["secret-1"]}),
        ("organize", {"action": "clear-status", "appids": "secret-1"}),
        ("igdb/keep", {"client_id": ["secret-1"], "client_secret": "secret-1"}),
        ("itad/keep", {"key": ["secret-1"]}),
        ("notion/keep", {"token": ["secret-1"]}),
        ("google/keep", {"key": {"private_key": "secret-1"}}),
    ],
)
def test_a_body_the_server_cant_read_answers_400_without_its_input(
    client: TestClient, path: str, body: object
) -> None:
    """A body of the wrong shape is refused with each field's problem, never what was sent."""
    answer = client.post(f"/p/{STEAMID}/{path}", json=body, headers={"Origin": LOCAL})

    assert answer.status_code == 400
    assert answer.json()["error"].startswith("body")
    assert "secret-1" not in answer.text


CLIENT_ID: Final = "secret-id-7f3a"
"""A Twitch app's client ID."""
UNSEEN: Final = "secret-client-9b1c"
"""Its client secret."""
KEY: Final = "secret-itad-4e2d"
"""An IsThereAnyDeal key."""
NOTION: Final = "secret-notion-7c0b"
"""A Notion token."""
KEY_TEXT: Final = json.dumps(
    {
        "client_email": _google.EMAIL,
        "private_key": _google.PEM,
        "private_key_id": _google.KEY_ID,
    }
)
"""What matters of a service account's key file, as the page sends its text."""
NO_KEY: Final = (
    "the file isn't a service account's key: in the Google Cloud console, open the service "
    "account, then Keys, Add key, JSON"
)
"""What a chosen file that isn't a service account's key is refused with."""
KEPT_TWITCH: Final = "Kept the Twitch app: each sync asks IGDB about every app in the catalog."
"""What keeping a Twitch app says."""
TURN_ON: Final = " Turn IsThereAnyDeal on in the settings to have each sync ask for prices."
"""What keeping a key adds while the profile doesn't ask IsThereAnyDeal."""
TURN_OFF: Final = " Turn IsThereAnyDeal off too, or each sync ends with an error asking for one."
"""What forgetting the key adds while the profile asks IsThereAnyDeal."""


def test_keeping_a_twitch_app_checks_then_keeps(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """Twitch checks the client ID and secret, which are then kept, and the token ended."""
    steam = FakeSteam()
    with serving(profile, tmp_path, store, steam) as client:
        answer = sent(client, "igdb/keep", {"client_id": CLIENT_ID, "secret": UNSEEN})

    assert (answer.status_code, answer.json()) == (200, {"message": KEPT_TWITCH})
    assert steam.methods() == ["token", "revoke"]
    assert recall_twitch_app(store, STEAMID) == TwitchApp(CLIENT_ID, UNSEEN)


def test_forgetting_the_twitch_app(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """Forgetting says whether a Twitch app was kept."""
    remember_twitch_app(store, STEAMID, TwitchApp(CLIENT_ID, UNSEEN))
    with serving(profile, tmp_path, store) as client:
        answers = [sent(client, "igdb/forget").json() for _ in range(2)]

    assert answers == [
        {"message": "Forgot the Twitch app."},
        {"message": "No Twitch app was kept."},
    ]
    assert recall_twitch_app(store, STEAMID) is None


@pytest.mark.parametrize(("itad", "hint"), [(False, TURN_ON), (True, "")])
def test_keeping_an_itad_key_checks_then_keeps(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, *, itad: bool, hint: str
) -> None:
    """IsThereAnyDeal checks the key, which is then kept; off, the profile is told to ask."""
    steam = FakeSteam()
    with serving(profile, tmp_path, store, steam) as client:
        if itad:
            assert save(client, FORM | {"itad": "on"}) == (200, {"message": SAVED})
        answer = sent(client, "itad/keep", {"key": KEY})

    assert answer.json() == {"message": f"Kept the IsThereAnyDeal key.{hint}"}
    assert steam.methods() == ["lookup", "prices"]
    assert recall_itad_key(store, STEAMID) == ItadKey(KEY)


@pytest.mark.parametrize(("itad", "hint"), [(False, ""), (True, TURN_OFF)])
def test_forgetting_the_itad_key(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, *, itad: bool, hint: str
) -> None:
    """Forgetting says whether a key was kept; on, the profile is told to stop asking."""
    remember_itad_key(store, STEAMID, ItadKey(KEY))
    with serving(profile, tmp_path, store) as client:
        if itad:
            assert save(client, FORM | {"itad": "on"}) == (200, {"message": SAVED})
        answers = [sent(client, "itad/forget").json() for _ in range(2)]

    assert answers == [
        {"message": f"Forgot the IsThereAnyDeal key.{hint}"},
        {"message": "No IsThereAnyDeal key was kept."},
    ]


def services(
    first: Callable[[httpx2.Request], int | httpx2.Response | None] = lambda _request: None,
) -> FakeSteam:
    """
    Make every service a key is checked by: Notion and Google too, which take any.

    :param first: Asked before them, for a status or a whole answer to give instead.
    :return: The fake, which keeps what it was asked.
    """
    notion = FakeNotion()

    def answer(request: httpx2.Request) -> int | httpx2.Response | None:
        said = first(request)
        if said is None and request.url.host == "api.notion.com":
            return notion(request)
        if said is None and request.url.host == "oauth2.googleapis.com":
            return _google.granted()
        return said

    return FakeSteam(fail=answer)


@pytest.mark.parametrize(
    ("answer", "reaches"),
    [(None, ", which reaches the workspace Games"), (httpx2.Response(200, json={}), "")],
    ids=["a workspace", "none named"],
)
def test_a_notion_token_is_kept_and_forgotten(
    profile: WebProfile,
    tmp_path: Path,
    store: MemoryStore,
    answer: httpx2.Response | None,
    reaches: str,
) -> None:
    """Notion checks the token, which is then kept; the page says whether one is, never which."""
    steam = services(lambda _request: answer)
    with serving(profile, tmp_path, store, steam) as client:
        kept = sent(client, "notion/keep", {"token": f" {NOTION}\n"}).json()
        page = client.get(f"/p/{STEAMID}/profile").text
        token = recall_notion_token(store, STEAMID)
        forgotten = [sent(client, "notion/forget").json() for _ in range(2)]

    assert kept == {"message": f"Kept the Notion token{reaches}."}
    assert [path for path, _ in steam.asked] == ["/v1/users/me"]
    assert "<p>Notion: a token is kept</p>" in page
    assert token == NOTION
    assert forgotten == [
        {"message": "Forgot the Notion token. Notion still accepts it until you revoke it."},
        {"message": "No Notion token was kept."},
    ]
    assert recall_notion_token(store, STEAMID) is None


def test_a_google_key_is_kept_and_forgotten(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """Google checks the file's key, which is then kept; the page says whose, to share with."""
    steam = services()
    content = _google.key_file(tmp_path).read_text(encoding="utf-8")
    with serving(profile, tmp_path, store, steam) as client:
        kept = sent(client, "google/keep", {"key": content}).json()
        page = client.get(f"/p/{STEAMID}/profile").text
        key = recall_google_key(store, STEAMID)
        forgotten = [sent(client, "google/forget").json() for _ in range(2)]

    assert kept["message"] == (
        f"Kept the service account's key. Share each spreadsheet with {_google.EMAIL}, as an "
        "editor."
    )
    assert [path for path, _ in steam.asked] == ["/token"]
    assert f"<p>Google Sheets: the key of {_google.EMAIL} is kept</p>" in page
    assert key == _google.KEY
    assert [answer["message"] for answer in forgotten] == [
        (
            "Forgot the service account's key. Google accepts it until you delete it in the "
            "Google Cloud console."
        ),
        "No service account's key was kept.",
    ]
    assert recall_google_key(store, STEAMID) is None


@pytest.mark.parametrize(
    "content",
    ['{"installed": {"client_secret": "secret-oauth-6d2a"}}', _google.PEM[:900], "", "\0secret-"],
    ids=["an OAuth client", "a cut key", "an empty file", "not text"],
)
def test_a_file_that_isnt_a_key_is_refused_unquoted(
    profile: WebProfile,
    tmp_path: Path,
    store: MemoryStore,
    caplog: pytest.LogCaptureFixture,
    content: str,
) -> None:
    """Whatever file is chosen, it is refused by what to download, and shown nowhere."""
    caplog.set_level("DEBUG")
    steam = services()
    with serving(profile, tmp_path, store, steam) as client:
        answer = sent(client, "google/keep", {"key": content})

    assert (answer.status_code, answer.json()) == (400, {"error": NO_KEY})
    assert not steam.asked
    assert recall_google_key(store, STEAMID) is None
    assert "secret-" not in caplog.text
    assert "PRIVATE KEY" not in caplog.text


def refusing_twitch(request: httpx2.Request) -> httpx2.Response | None:
    """
    Answer a request for an app token as Twitch refuses a wrong secret.

    :param request: The request.
    :return: The refusal, or ``None`` for any other request.
    """
    body = json.loads((IGDB_FIXTURES / "refused_token.json").read_bytes())
    return httpx2.Response(403, json=body) if request.url.path == "/oauth2/token" else None


@pytest.mark.parametrize(
    ("path", "body", "refusing", "message"),
    [
        (
            "igdb/keep",
            {"client_id": CLIENT_ID, "secret": UNSEEN},
            refusing_twitch,
            "Twitch refused the client ID and secret (HTTP 403): nothing was kept",
        ),
        (
            "itad/keep",
            {"key": KEY},
            refused_by_itad,
            "IsThereAnyDeal refused the API key (HTTP 403): nothing was kept",
        ),
        ("itad/keep", {"key": " "}, None, "no key was given"),
        (
            "notion/keep",
            {"token": NOTION},
            lambda _request: refusal(401, "unauthorized"),
            "Notion refused the token: it is wrong, revoked or expired: nothing was kept",
        ),
        (
            "google/keep",
            {"key": KEY_TEXT},
            lambda _request: httpx2.Response(400, json={"error": "invalid_grant"}),
            "Google refused the service account's key (invalid_grant): nothing was kept",
        ),
    ],
)
def test_a_refused_key_keeps_nothing(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # pytest passes them by name
    profile: WebProfile,
    tmp_path: Path,
    store: MemoryStore,
    path: str,
    body: Mapping[str, str],
    refusing: Callable[[httpx2.Request], httpx2.Response | None] | None,
    message: str,
) -> None:
    """A key its service refuses, or none, is never kept, and the page is told why."""
    with serving(profile, tmp_path, store, FakeSteam(fail=refusing)) as client:
        answer = sent(client, path, body)

    assert (answer.status_code, answer.json()) == (400, {"error": message})
    assert not kept_keys(store)


KEEPS: Final = [
    ("igdb/keep", {"client_id": CLIENT_ID, "secret": UNSEEN}),
    ("itad/keep", {"key": KEY}),
    ("notion/keep", {"token": NOTION}),
    ("google/keep", {"key": KEY_TEXT}),
]
"""The requests that keep a key."""


def kept_keys(store: MemoryStore) -> list[object]:
    """
    Read the profile's keys.

    :param store: The credential store.
    :return: Those it keeps.
    """
    recalling = (recall_twitch_app, recall_itad_key, recall_notion_token, recall_google_key)
    return [key for recalled in recalling if (key := recalled(store, STEAMID)) is not None]


@pytest.mark.parametrize(("path", "body"), KEEPS)
def test_a_removal_waits_for_a_key_being_kept(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, path: str, body: Mapping[str, str]
) -> None:
    """While its service checks the key, a removal is refused: else the key would outlive it."""
    clients: list[TestClient] = []
    removals: list[int] = []

    def racing(_request: httpx2.Request) -> None:
        if not removals:
            removals.append(0)  # marked first: a removal let through asks Steam too
            removals[0] = sent(clients[0], "remove").status_code

    with serving(profile, tmp_path, store, services(racing)) as client:
        clients.append(client)
        answer = sent(client, path, body)

    assert removals == [409]
    assert answer.status_code == 200
    assert len(kept_keys(store)) == 1


@pytest.mark.parametrize(("path", "body"), KEEPS)
def test_a_key_for_a_profile_just_removed_isnt_kept(  # each fixture is used
    profile: WebProfile,
    tmp_path: Path,
    store: MemoryStore,
    *,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    body: Mapping[str, str],
) -> None:
    """Removed whole between the request's arrival and its hold, a profile gets no key back."""
    clients: list[TestClient] = []
    removals: list[int] = []

    def paused(runs: Runs, steamid: int) -> AbstractContextManager[JSONResponse | None]:
        if not removals:
            removals.append(0)  # marked first: the removal holds the profile too
            removals[0] = sent(clients[0], "remove").status_code
        return changing_profile(runs, steamid)

    monkeypatch.setattr("steam_manager.web.profile.changing_profile", paused)
    with serving(profile, tmp_path, store) as client:
        clients.append(client)
        answer = sent(client, path, body)

    assert removals == [200]
    assert answer.status_code == 404
    assert not kept_keys(store)


@pytest.mark.parametrize(("path", "body"), KEEPS)
def test_a_key_is_kept_while_the_profiles_sync_runs(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, path: str, body: Mapping[str, str]
) -> None:
    """A sync can run for hours, and nothing removes its profile meanwhile."""
    clients: list[TestClient] = []
    answers: list[int] = []

    def racing(_request: httpx2.Request) -> None:
        if not answers:
            answers.append(0)  # marked first: the key's check comes here too
            answers[0] = sent(clients[0], path, body).status_code

    with serving(profile, tmp_path, store, services(racing)) as client:
        clients.append(client)
        sent(client, "sync/run", {"steps": ["lookups"]})
        settled(client)

    assert answers == [200]
    assert len(kept_keys(store)) == 1


@pytest.mark.parametrize(("path", "body"), KEEPS)
def test_a_key_waits_for_a_sign_in_beginning(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, path: str, body: Mapping[str, str]
) -> None:
    """One change of a profile goes on at a time: a key sent during another is refused."""
    auth = Auth(account=STEAMID)
    clients: list[TestClient] = []
    answers: list[int] = []

    def racing(received: Received) -> list[bytes]:
        if not answers:
            answers.append(sent(clients[0], path, body).status_code)
        return auth(received)

    with serving(profile, tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        begun = sent(client, "signin/qr")

    assert answers == [409]
    assert begun.status_code == 200
    assert not kept_keys(store)


@pytest.mark.parametrize(("path", "body"), KEEPS)
def test_a_key_gives_up_on_a_silent_service_after_one_retry(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, path: str, body: Mapping[str, str]
) -> None:
    """Its check keeps every other change of the profile out, so it can't last minutes."""
    with serving(profile, tmp_path, store, FakeSteam(fail=lambda _request: 503)) as client:
        answer = sent(client, path, body)

    assert answer.status_code == 400
    assert "HTTP 503 after 2 attempts" in answer.json()["error"]
    assert not kept_keys(store)


@pytest.mark.parametrize("way", ["keep", "forget"])
@pytest.mark.parametrize(("path", "body"), KEEPS)
def test_without_a_credential_store_keys_say_why(
    profile: WebProfile, tmp_path: Path, path: str, body: Mapping[str, str], way: str
) -> None:
    """With no credential store, keeping or forgetting a key says there is none to use."""
    with serving(profile, tmp_path, NO_STORE) as client:
        answer = sent(client, path.replace("keep", way), body)

    assert answer.status_code == 400
    assert answer.json()["error"].startswith("this system has no credential store")


def test_no_secret_in_any_answer_or_page(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """Neither a kept key nor a refused one comes back, in an answer or the page after."""
    with serving(profile, tmp_path, store, services()) as client:
        kept = [sent(client, path, body) for path, body in KEEPS]
        page = client.get(f"/p/{STEAMID}/profile")
    with serving(profile, tmp_path, MemoryStore(), services(lambda _request: 403)) as client:
        refused = [sent(client, path, body) for path, body in KEEPS]

    assert [answer.status_code for answer in kept + refused] == [200] * 4 + [400] * 4
    assert "IGDB: on" in page.text
    for answer in [*kept, *refused, page]:
        assert "secret-" not in answer.text
        assert "PRIVATE KEY" not in answer.text


def test_profile_page_keeps_and_forgets_keys(client: TestClient) -> None:
    """The page holds a keep form and a Forget that asks first, for each key."""
    page = client.get(f"/p/{STEAMID}/profile").text
    base = f"/p/{STEAMID}"

    assert f'<form data-post="{base}/igdb/keep">' in page
    assert (
        f'<form data-post="{base}/igdb/forget"'
        ' data-confirm="Forget the Twitch app? Each sync then stops asking IGDB.">'
    ) in page
    assert f'<form data-post="{base}/itad/keep">' in page
    assert (
        f'<form data-post="{base}/itad/forget" data-confirm="Forget the IsThereAnyDeal key?'
        ' Each sync then stops asking IsThereAnyDeal.">'
    ) in page
    assert f'<form data-post="{base}/notion/keep">' in page
    assert (
        f'<form data-post="{base}/notion/forget" data-confirm="Forget the Notion token? The cloud'
        ' copies in Notion are out of reach until another is kept.">'
    ) in page
    assert f'<form data-post="{base}/google/keep">' in page
    assert (
        f'<form data-post="{base}/google/forget" data-confirm="Forget the service account\'s'
        ' key? The cloud copies in Google Sheets are out of reach until another is kept.">'
    ) in page
    for box in ('"password" name="secret"', '"password" name="key"', '"password" name="token"'):
        assert f'<input type={box} autocomplete="off" required>' in page
    assert (  # without autocomplete, Firefox chooses the file again after a reload or a Back
        '<input type="file" name="key" accept=".json,application/json"'
        ' autocomplete="off" required>'
    ) in page


def test_the_page_says_what_a_removal_leaves(client: TestClient) -> None:
    """A removal deletes the folder and forgets the keys; the cloud copies stay where they are."""
    page = client.get(f"/p/{STEAMID}/profile").text

    assert "Its cloud copies stay in Notion and Google Sheets." in page


ADD: Final = {"home_country": "US", "fallback_countries": "", "language": "english"}
"""The Profiles page's form, but for the account."""
RUNNING: Final = (
    f"a sync or a Steam write is running for {STEAMID}: wait for it to end, or stop it"
)
"""What a removal says while the profile's sync runs."""


def added(client: TestClient, account: str, **fields: str) -> tuple[int, dict[str, Any]]:
    """
    Add a profile, as the Profiles page does.

    :param client: The client.
    :param account: The account, as typed.
    :param fields: The settings fields to change from :data:`ADD`'s.
    :return: The answer's status and JSON.
    """
    body = {"account": account} | ADD | fields
    answer = client.post("/profiles/add", json=body, headers={"Origin": LOCAL})
    return answer.status_code, answer.json()


def removed(client: TestClient) -> tuple[int, dict[str, Any]]:
    """
    Remove the profile, as its Profile page does once the user agrees.

    :param client: The client.
    :return: The answer's status and JSON.
    """
    answer = client.post(f"/p/{STEAMID}/remove", json={}, headers={"Origin": LOCAL})
    return answer.status_code, answer.json()


def test_index_with_no_profile_offers_add(tmp_path: Path) -> None:
    """With no profile, the first page says so and offers to add one."""
    app = make_web_app([], web_context(tmp_path))
    with TestClient(app, base_url=LOCAL) as client:
        page = client.get("/")

    assert page.status_code == 200
    assert "No profile yet" in page.text
    assert '<form data-post="/profiles/add">' in page.text


def test_profiles_page_lists_and_offers_add(client: TestClient) -> None:
    """Each profile links its grid and its Profile page, beside its home country; then Add."""
    page = client.get("/profiles").text

    assert f'<a href="/p/{STEAMID}/grid/v_games">{STEAMID}</a> (BR)' in page
    assert f'<a href="/p/{STEAMID}/profile">Profile</a>' in page
    assert '<form data-post="/profiles/add">' in page
    assert '<input name="account" required>' in page
    assert '<input name="fallback_countries" value="US">' in page
    assert '<option value="english" selected>english</option>' in page


def test_the_grids_profile_links_the_profiles_page(client: TestClient) -> None:
    """The grid's SteamID leads to the Profiles page, where another profile is added."""
    page = client.get(f"/p/{STEAMID}/grid/v_games").text

    assert f'<a href="/profiles">{STEAMID}</a>' in page


def test_add_serves_the_new_profile_at_once(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """An added profile is served at once, beside the others, and its Profile page opens."""
    with serving(profile, tmp_path, store) as client:
        answer = added(client, f"https://steamcommunity.com/profiles/{GABEN}/")
        grid = client.get(f"/p/{GABEN}/grid/v_games")
        index = client.get("/").text

    assert answer == (200, {"go": f"/p/{GABEN}/profile"})
    assert grid.status_code == 200
    assert f'<a href="/p/{STEAMID}/grid/v_games">' in index
    assert f'<a href="/p/{GABEN}/grid/v_games">' in index
    assert read_settings(tmp_path / str(GABEN)).home_country == "US"


def test_add_refuses_invalid_settings_before_any_request(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """Settings that can't be kept are refused before Steam is asked about the account."""
    steam = FakeSteam()
    with serving(profile, tmp_path, store, steam) as client:
        status, answer = added(client, str(GABEN), home_country="B")

    assert status == 400
    assert answer["error"].startswith("home_country: Value error")
    assert steam.methods() == []
    assert not (tmp_path / str(GABEN)).exists()


def test_add_refuses_an_unknown_account(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """Text that names no Steam profile is refused, saying so."""
    with serving(profile, tmp_path, store) as client:
        answer = added(client, "not a profile")

    assert answer == (400, {"error": "no Steam profile matches 'not a profile'"})


def test_adding_twice_says_it_exists(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """An account that has a profile keeps it, and the answer says where it is."""
    with serving(profile, tmp_path, store) as client:
        answer = added(client, str(STEAMID))

    assert answer == (400, {"error": f"the account has a profile already: {profile.folder}"})


def test_remove_stops_serving_and_deletes(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """A removed profile is signed out, its keys forgotten, its folder deleted, and not served."""
    auth = Auth(account=STEAMID)
    remember(store, STEAMID, auth.sign_in)
    remember_twitch_app(store, STEAMID, TwitchApp(CLIENT_ID, UNSEEN))
    remember_itad_key(store, STEAMID, ItadKey(KEY))
    with serving(profile, tmp_path, store, FakeSteam(auth=auth)) as client:
        answer = removed(client)
        grid = client.get(f"/p/{STEAMID}/grid/v_games")
        index = client.get("/").text

    assert answer == (200, {"go": "/profiles", "message": f"Removed {profile.folder}."})
    assert grid.status_code == 404
    assert "No profile yet" in index
    assert not profile.folder.exists()
    assert auth.revoked == [auth.refresh]
    assert recall(store, STEAMID) is None
    assert recall_twitch_app(store, STEAMID) is None
    assert recall_itad_key(store, STEAMID) is None


def test_remove_says_what_an_old_sign_in_leaves(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """An earlier version's sign-in goes with its profile, and the page says where to end it."""
    old = fake_token(STEAMID, NOW + timedelta(days=200), audience=MOBILE)
    remember(store, STEAMID, SignIn(old, renewable=True))
    with serving(profile, tmp_path, store) as client:
        answer = removed(client)

    said = f"Removed {profile.folder}. {LEFT_BEHIND}"
    assert answer == (200, {"go": "/profiles", "message": said})


def test_remove_while_its_sync_runs_answers_409(tmp_path: Path) -> None:
    """While the profile's sync runs, a removal is refused, and the run goes on."""
    profile = web_profile(tmp_path)
    with syncing(profile, tmp_path) as client:
        answer = removed(client)

    assert answer == (409, {"error": RUNNING})
    assert (profile.folder / SETTINGS_FILE).exists()


def test_a_removal_that_fails_keeps_serving(
    client: TestClient, profile: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder another program holds is kept and served; the server let go of its own first."""
    assert client.get(f"/p/{STEAMID}/grid/v_games").status_code == 200
    held: list[int] = []

    def in_use(self: Path, _target: Path) -> Path:
        held.extend(idle(engine) for engine in (profile.reader, profile.writer))
        raise PermissionError(13, "The process cannot access the file", str(self))

    monkeypatch.setattr(Path, "rename", in_use)

    answer = removed(client)

    reason = "The process cannot access the file; close what has its files open"
    assert answer == (400, {"error": f"can't remove {profile.folder}: {reason}"})
    assert held == [0, 0]
    assert client.get(f"/p/{STEAMID}/grid/v_games").status_code == 200


def test_a_readded_profile_shows_no_run_of_the_removed_one(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """The Sync page of an account removed and added again shows no run of the removed profile."""
    with serving(profile, tmp_path, store) as client:
        assert sent(client, "sync/run", {"steps": ["lookups"]}).status_code == 202
        assert settled(client)["state"] == "ended"
        assert removed(client)[0] == 200
        assert added(client, f"https://steamcommunity.com/profiles/{STEAMID}/")[0] == 200
        state = client.get(f"/p/{STEAMID}/sync/progress").json()

    assert state["state"] == "idle"


def test_a_removed_profile_forgets_its_sign_in(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> None:
    """A tab left open on an account removed and added again isn't told its sign-in was kept."""
    with serving(profile, tmp_path, store, FakeSteam(auth=Auth(account=STEAMID))) as client:
        sent(client, "signin/qr")
        polls = [sent(client, "signin/poll").json()["state"] for _ in range(2)]
        assert removed(client)[0] == 200
        assert added(client, f"https://steamcommunity.com/profiles/{STEAMID}/")[0] == 200
        cancelled = sent(client, "signin/cancel")
        polled = sent(client, "signin/poll")

    assert polls == ["waiting", "signed-in"]
    assert cancelled.status_code == 204
    assert (polled.status_code, polled.json()) == (
        409,
        {"error": f"no sign-in is going on for {STEAMID}"},
    )


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("the database needs SQLite 3.44 or newer"),
        SettingsError("can't read the settings: the file is in use"),
    ],
)
def test_an_addition_whose_open_fails_leaves_no_folder(
    profile: WebProfile,
    tmp_path: Path,
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    """A new profile that can't be opened is deleted, so the same addition can be tried again."""

    def failing(_folder: Path) -> NoReturn:
        raise error

    account = f"https://steamcommunity.com/profiles/{GABEN}/"
    with serving(profile, tmp_path, store) as client:
        monkeypatch.setattr("steam_manager.web.profile.open_profile", failing)
        failed = added(client, account)
        left = (tmp_path / str(GABEN)).exists()
        monkeypatch.undo()
        again = added(client, account)

    assert failed == (500, {"error": f"can't open the new profile: {error}"})
    assert not left
    assert again == (200, {"go": f"/p/{GABEN}/profile"})


def test_a_save_racing_a_removal_serves_nothing(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A removal during a settings save waits for it, and the profile isn't served again after."""
    real = save_settings
    removals: list[tuple[int, dict[str, Any]]] = []
    clients: list[TestClient] = []

    def racing(folder: Path, settings: Settings) -> None:
        real(folder, settings)
        remover = threading.Thread(target=lambda: removals.append(removed(clients[0])))
        remover.start()
        remover.join(0.5)  # done by then, unless it waits for the save, as it must
        threads.append(remover)

    threads: list[threading.Thread] = []
    monkeypatch.setattr("steam_manager.web.profile.save_settings", racing)
    with serving(profile, tmp_path, store) as client:
        clients.append(client)
        saved = save(client, FORM)
        threads[0].join()
        page = client.get(f"/p/{STEAMID}/profile")

    assert saved == (200, {"message": SAVED})
    assert removals[0][0] == 200
    assert page.status_code == 404


@pytest.fixture(name="during_revoke")
def during_revoke_fixture(
    profile: WebProfile, tmp_path: Path, store: MemoryStore
) -> Callable[[Callable[[TestClient], None]], tuple[int, int]]:
    """
    Remove the signed-in profile, doing something else while Steam ends its sign-in.

    :param profile: The profile.
    :param tmp_path: The data folder.
    :param store: The credential store.
    :return: What takes that something, and gives the removal's status and the status of the
        profile's page after it.
    """

    def remove(act: Callable[[TestClient], None]) -> tuple[int, int]:
        auth = Auth(account=STEAMID)
        remember(store, STEAMID, auth.sign_in)
        clients: list[TestClient] = []

        def racing(received: Received) -> list[bytes]:
            if "RevokeToken" in received.header.target_job_name:
                actor = threading.Thread(target=act, args=(clients[0],))
                actor.start()
                actor.join(2)  # done by then, unless it waits for the removal
                waited.append(actor)
            return auth(received)

        waited: list[threading.Thread] = []
        with serving(profile, tmp_path, store, FakeSteam(auth=racing)) as client:
            clients.append(client)
            assert added(client, str(GABEN))[0] == 200
            answer = removed(client)
            late = waited[0].is_alive()
            waited[0].join()
            page = client.get(f"/p/{STEAMID}/profile")
        assert not late, "it waited for the removal"
        return answer[0], page.status_code

    return remove


def test_a_save_during_a_removal_serves_nothing(
    during_revoke: Callable[[Callable[[TestClient], None]], tuple[int, int]],
) -> None:
    """Settings or columns sent while a removal signs out find no profile, and bring none back."""
    saves: list[int] = []

    def act(client: TestClient) -> None:
        answers = [
            client.post(f"/p/{STEAMID}/settings", json=FORM, headers={"Origin": LOCAL}),
            client.put(
                f"/p/{STEAMID}/columns/v_games",
                json={"columns": ["appid"]},
                headers={"Origin": LOCAL},
            ),
        ]
        saves.extend(answer.status_code for answer in answers)

    assert during_revoke(act) == (200, 404)
    assert saves == [404, 404]


def test_a_removal_lets_other_profiles_save_during_its_revoke(
    during_revoke: Callable[[Callable[[TestClient], None]], tuple[int, int]],
) -> None:
    """Another profile's settings save doesn't wait for Steam to end the removed one's sign-in."""
    saves: list[tuple[int, object]] = []

    def act(client: TestClient) -> None:
        answer = client.post(f"/p/{GABEN}/settings", json=FORM, headers={"Origin": LOCAL})
        saves.append((answer.status_code, answer.json()))

    assert during_revoke(act) == (200, 404)
    assert saves == [(200, {"message": SAVED})]


def test_close_releases_added_profiles(
    profile: WebProfile, tmp_path: Path, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing the server closes the profiles it added, as well as those it began with."""
    closed: list[Path] = []
    close = WebProfile.close

    def recording(self: WebProfile) -> None:
        closed.append(self.folder)
        close(self)

    monkeypatch.setattr(WebProfile, "close", recording)
    with serving(profile, tmp_path, store) as client:
        assert added(client, str(GABEN))[0] == 200

    assert sorted(closed) == sorted([profile.folder, tmp_path / str(GABEN)])


def test_profile_page_removes_after_asking(client: TestClient, profile: WebProfile) -> None:
    """Remove asks first, with the command's question."""
    page = client.get(f"/p/{STEAMID}/profile").text

    question = (
        f"Remove {profile.folder}, its archive, its database and its tracking statuses, custom"
        " lists and write log?"
    )
    assert f'<form data-post="/p/{STEAMID}/remove" data-confirm="{question}">' in page
