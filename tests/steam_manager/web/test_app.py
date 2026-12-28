"""Tests for the web interface's pages and JSON."""

# pylint: disable=too-many-lines  # one test module per source module, and the server is one

import asyncio
import io
import re
import sqlite3
import sys
import threading
from dataclasses import replace
from datetime import timedelta
from functools import partial
from html import unescape
from tempfile import SpooledTemporaryFile
from typing import TYPE_CHECKING, Any, Final, NoReturn, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from steam_manager.actions.sync import run_sync
from steam_manager.browse.app_page import STEAM_IMAGES
from steam_manager.browse.grid import DEFAULT_COLUMNS
from steam_manager.cli.output import PlainProgress
from steam_manager.credentials import SignIn, remember
from steam_manager.db.engine import BUSY
from steam_manager.db.reports import reports
from steam_manager.export import Format, export_rows
from steam_manager.organize import custom_lists, statuses
from steam_manager.presets import Ranking
from steam_manager.profiles import (
    DATABASE_FILE,
    SETTINGS_FILE,
    open_profile,
    read_settings,
    save_settings,
)
from steam_manager.sync import Step
from steam_manager.web import app as web_app
from steam_manager.web.app import CONTENT_SECURITY_POLICY, make_web_app
from steam_manager.web.syncs import STOPPED, Runs
from tests._fakes import MemoryStore
from tests.steam_manager._accounts import Auth, fake_context
from tests.steam_manager._locks import write_locked
from tests.steam_manager._steam import FakeCategory, FakeSteam
from tests.steam_manager._tokens import fake_token
from tests.steam_manager.web.conftest import (
    LOCAL,
    NOON,
    STEAMID,
    TODAY,
    gated_context,
    grid_config,
    sent,
    serving,
    settled,
    syncing,
    waiting_writer,
    web_context,
    web_profile,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

    import httpx2

    from steam_manager.db.reports.scores import Report
    from steam_manager.web.common import WebProfile
    from tests.steam_manager._cm import Received

STATUSES: Final = ["backlog", "playing", "played", "dropped", "on-hold"]
"""The tracking statuses a profile starts with, in order."""


def test_index_redirects_to_the_only_profile(client: TestClient) -> None:
    """With one profile, the index opens its games."""
    answer = client.get("/", follow_redirects=False)

    assert answer.is_redirect
    assert answer.headers["location"] == f"/p/{STEAMID}/grid/v_games"


def test_index_lists_profiles(tmp_path: Path) -> None:
    """With several profiles, the index links each one."""
    profiles = [web_profile(tmp_path), web_profile(tmp_path, STEAMID + 1)]
    with TestClient(make_web_app(profiles, web_context(tmp_path)), base_url=LOCAL) as client:
        answer = client.get("/")
    for profile in profiles:
        profile.close()

    assert answer.status_code == 200
    assert f"/p/{STEAMID}/grid/v_games" in answer.text
    assert f"/p/{STEAMID + 1}/grid/v_games" in answer.text


def test_grid_page_lists_reports_and_tables(client: TestClient) -> None:
    """A grid page links every report and table, and passes its columns, filter and order."""
    answer = client.get(
        f"/p/{STEAMID}/grid/v_games", params={"where": "appid > 0", "order": "name"}
    )

    assert answer.status_code == 200
    assert f'href="/p/{STEAMID}/grid/v_wishlist"' in answer.text
    assert f'href="/p/{STEAMID}/grid/app"' in answer.text
    config = grid_config(answer.text)
    assert config["where"] == "appid > 0"
    assert config["order"] == "name"
    assert config["rows"] == f"/p/{STEAMID}/rows/v_games"
    columns = config["columns"]
    assert isinstance(columns, list)
    assert [column["name"] for column in columns if column["shown"]] == list(
        DEFAULT_COLUMNS["v_games"]
    )
    assert {"name": "owned", "kind": "flag", "shown": True} in columns


def test_a_grid_page_builds_the_reports_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A grid page builds the reports' queries once, for its columns and its list of reports."""
    built: list[str] = []

    def building(*, home_country: str) -> dict[str, Report]:
        built.append(home_country)
        return reports(home_country=home_country)

    monkeypatch.setattr("steam_manager.web.app.reports", building)
    monkeypatch.setattr("steam_manager.browse.grid.reports", building, raising=False)

    assert client.get(f"/p/{STEAMID}/grid/v_games").status_code == 200

    assert len(built) == 1


def test_rows_pages_filters_and_orders(client: TestClient) -> None:
    """The rows come a page at a time, filtered and ordered, with the count Tabulator reads."""
    answer = client.get(
        f"/p/{STEAMID}/rows/v_games",
        params={"where": "appid = 620", "order": "appid DESC", "page": 1, "size": 25},
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["last_page"] == 1
    assert body["last_row"] == 1
    assert body["data"][0]["appid"] == 620
    assert body["data"][0]["name"] == "Portal 2"


def test_rows_are_never_read_from_the_browsers_cache(client: TestClient) -> None:
    """Back from the Sync page asks for them again: Firefox showed those from before the run."""
    answer = client.get(f"/p/{STEAMID}/rows/v_games")

    assert answer.headers["cache-control"] == "no-store"


def test_rows_reads_every_row_at_size_0(client: TestClient, profile: WebProfile) -> None:
    """Size 0, the grid's All, sends every row the filter keeps on one page."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE "many" (x INTEGER)')
        connection.exec_driver_sql(
            "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 300) "
            'INSERT INTO "many" SELECT x FROM n'
        )

    answer = client.get(f"/p/{STEAMID}/rows/many", params={"where": "x > 10", "size": 0})

    assert answer.status_code == 200
    body = answer.json()
    assert body["last_page"] == 1
    assert body["last_row"] == 290
    assert [row["x"] for row in body["data"]] == list(range(11, 301))


def test_rows_sends_only_the_columns_asked(client: TestClient, profile: WebProfile) -> None:
    """Each column asked comes in its own parameter, a name holding a comma or quote included."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE t (appid INTEGER, "a,b" TEXT, "a""b" TEXT, c)')
        connection.exec_driver_sql("INSERT INTO t VALUES (620, 'x', 'q', 'y')")

    answer = client.get(f"/p/{STEAMID}/rows/t", params={"columns": ["appid", "a,b", 'a"b']})

    assert answer.status_code == 200
    assert answer.json()["data"] == [{"appid": 620, "a,b": "x", 'a"b': "q"}]


def test_rows_reports_sqlite_errors(client: TestClient) -> None:
    """A query SQLite refuses answers 400 with SQLite's message."""
    answer = client.get(f"/p/{STEAMID}/rows/v_games", params={"where": "nope = 1"})

    assert answer.status_code == 400
    assert "no such column: nope" in answer.json()["error"]


def test_unknown_profile_or_name_is_404(client: TestClient) -> None:
    """A profile or a name the server doesn't serve is not found."""
    assert client.get("/p/1/grid/v_games").status_code == 404
    assert client.get(f"/p/{STEAMID}/grid/nope").status_code == 404
    assert client.get(f"/p/{STEAMID}/rows/nope").status_code == 404


def test_order_moves_the_column_to_the_front(client: TestClient) -> None:
    """A header click's column moves to the front of the order."""
    answer = client.get(f"/p/{STEAMID}/order", params={"order": "appid", "column": "name"})

    assert answer.json() == {"order": '"name" ASC, appid'}


def test_order_refuses_a_bad_fragment(client: TestClient) -> None:
    """An order left open answers 400 with the reason."""
    answer = client.get(f"/p/{STEAMID}/order", params={"order": "appid; x", "column": "name"})

    assert answer.status_code == 400
    assert "the order" in answer.json()["error"]


def test_foreign_host_is_refused(client: TestClient) -> None:
    """A request naming another host, as DNS rebinding sends, is refused."""
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_foreign_origin_is_refused(client: TestClient) -> None:
    """A request that could change something is refused unless it comes from our own pages."""
    assert client.post("/", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/").status_code == 403
    assert client.post("/", headers={"Origin": LOCAL}).status_code == 405


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
@pytest.mark.parametrize(
    ("mode", "dest"), [("no-cors", "script"), ("cors", "empty"), ("navigate", "iframe")]
)
def test_another_sites_requests_are_refused(
    client: TestClient, site: str, mode: str, dest: str
) -> None:
    """Another site's page can't have the browser run SQL here, as a script, a fetch or a frame."""
    headers = {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": mode, "Sec-Fetch-Dest": dest}

    answer = client.get(f"/p/{STEAMID}/rows/v_games", headers=headers)

    assert answer.status_code == 403


def test_own_and_direct_requests_are_served(client: TestClient) -> None:
    """The server's own pages, an address typed or followed from elsewhere, and curl are served."""
    rows, grid = f"/p/{STEAMID}/rows/v_games", f"/p/{STEAMID}/grid/v_games"
    own = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
    typed = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
    followed = typed | {"Sec-Fetch-Site": "cross-site"}

    assert client.get(rows, headers=own).status_code == 200
    assert client.get(rows).status_code == 200
    assert client.get(grid, headers=typed).status_code == 200
    assert client.get(grid, headers=followed).status_code == 200


def test_answers_are_for_this_origin_alone(client: TestClient) -> None:
    """A browser hands no answer to another site's page, even one it let through."""
    answer = client.get(f"/p/{STEAMID}/rows/v_games")

    assert answer.headers["cross-origin-resource-policy"] == "same-origin"


def test_pages_send_the_content_security_policy(client: TestClient) -> None:
    """Every answer forbids scripts from anywhere but the server, inline ones included."""
    assert CONTENT_SECURITY_POLICY == (
        "default-src 'self'; img-src 'self' https:; object-src 'none'; frame-ancestors 'none'"
    )
    for path in (f"/p/{STEAMID}/grid/v_games", f"/p/{STEAMID}/rows/v_games", "/static/app.js"):
        assert client.get(path).headers["content-security-policy"] == CONTENT_SECURITY_POLICY


def test_query_text_is_escaped(client: TestClient) -> None:
    """A filter that holds markup reaches the page as data, never as a script."""
    where = "name = '</script><script>alert(1)</script>'"
    answer = client.get(f"/p/{STEAMID}/grid/v_games", params={"where": where})

    assert "<script>alert(1)" not in answer.text
    assert grid_config(answer.text)["where"] == where


def test_store_text_reaches_the_grid_as_data(tmp_path: Path) -> None:
    """An app's name holding markup comes as JSON text, for the grid to show as text."""
    name = "<img src=x onerror=alert(1)>"
    profile = web_profile(tmp_path, name=name)
    with TestClient(make_web_app([profile], web_context(tmp_path)), base_url=LOCAL) as client:
        answer = client.get(f"/p/{STEAMID}/rows/v_games", params={"where": "appid = 620"})
    profile.close()

    assert answer.headers["content-type"] == "application/json"
    assert answer.json()["data"][0]["name"] == name


def test_the_icon_is_no_content(client: TestClient) -> None:
    """The icon a browser asks for answers empty, instead of a 404 in its console."""
    answer = client.get("/favicon.ico")

    assert (answer.status_code, answer.content) == (204, b"")


@pytest.mark.parametrize(
    ("path", "said"),
    [
        ("grid/v_games", ["message"]),
        ("app/620", ["message"]),
        ("statuses-and-lists", ["message"]),
        ("cloud", ["message", "state"]),
        ("sync", ["state"]),
    ],
)
def test_pages_keep_their_live_regions_empty(
    client: TestClient, path: str, said: list[str]
) -> None:
    """A page's error and what it says are there and empty, for a screen reader to follow."""
    page = client.get(f"/p/{STEAMID}/{path}").text

    assert '<p id="error" role="alert"></p>' in page
    assert re.findall(r'<p id="([^"]*)" role="status"></p>', page) == said


def test_static_files_are_served(client: TestClient) -> None:
    """The grid's script and Tabulator come from the package."""
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/vendor/tabulator/tabulator.min.js").status_code == 200


def test_filter_adds_to_the_expression(client: TestClient) -> None:
    """A header filter's SQL joins the filter box's by AND, wrapping an OR."""
    params = {"where": "a = 1 OR b = 2", "column": "price", "value": ">= 1000"}

    answer = client.get(f"/p/{STEAMID}/filter/v_games", params=params)

    assert answer.status_code == 200
    assert answer.json() == {"where": '(a = 1 OR b = 2) AND "price" >= 1000'}


@pytest.mark.parametrize(
    ("column", "value", "reason"),
    [("price", "abc", "takes a number"), ("owned", "maybe", "yes or no"), ("nope", "1", "nope")],
)
def test_filter_refuses_what_its_column_cant_take(
    client: TestClient, column: str, value: str, reason: str
) -> None:
    """A value its column's kind can't take, or a column the grid lacks, is refused with why."""
    params = {"column": column, "value": value}

    answer = client.get(f"/p/{STEAMID}/filter/v_games", params=params)

    assert answer.status_code == 400
    assert reason in answer.json()["error"]


def test_values_lists_a_list_columns_names(client: TestClient, profile: WebProfile) -> None:
    """A list column's header filter is offered the names the column holds, and no other."""
    with open_profile(profile.folder) as opened, opened.engine.begin() as connection:
        connection.execute(text("INSERT INTO custom_list VALUES ('Co-op'), ('Later')"))
        connection.execute(
            text("INSERT INTO custom_list_app VALUES ('Later', 620), ('Co-op', 620)")
        )

    answer = client.get(f"/p/{STEAMID}/values/v_games/custom_lists")

    assert answer.status_code == 200
    assert answer.json() == {"values": ["Co-op", "Later"]}
    assert client.get(f"/p/{STEAMID}/values/v_games/name").status_code == 400
    assert client.get(f"/p/{STEAMID}/values/v_games/publishers").status_code == 400


def test_columns_are_kept(client: TestClient, profile: WebProfile) -> None:
    """The columns chosen show in their order on the next load, kept in the profile's settings."""
    url = f"/p/{STEAMID}/columns/v_games"
    origin = {"Origin": LOCAL}

    answer = client.put(url, json={"columns": ["name", "gone", "appid"]}, headers=origin)

    assert answer.status_code == 204
    config = grid_config(client.get(f"/p/{STEAMID}/grid/v_games").text)
    columns = cast("list[dict[str, object]]", config["columns"])
    assert [column["name"] for column in columns if column["shown"]] == ["name", "appid"]
    assert read_settings(profile.folder).columns == {"v_games": ("name", "appid")}
    assert str(STEAMID) in (profile.folder / SETTINGS_FILE).read_text(encoding="utf-8")

    assert client.put(url, json={"columns": []}, headers=origin).status_code == 204
    config = grid_config(client.get(f"/p/{STEAMID}/grid/v_games").text)
    columns = cast("list[dict[str, object]]", config["columns"])
    assert [column["name"] for column in columns if column["shown"]] == list(
        DEFAULT_COLUMNS["v_games"]
    )
    assert not read_settings(profile.folder).columns


def test_columns_over_broken_settings_are_refused(client: TestClient, profile: WebProfile) -> None:
    """A choice saved over settings edited into something unreadable is refused; the file stays."""
    path = profile.folder / SETTINGS_FILE
    path.write_bytes(b"{not json")

    answer = client.put(
        f"/p/{STEAMID}/columns/v_games", json={"columns": ["name"]}, headers={"Origin": LOCAL}
    )

    assert answer.status_code == 400
    assert str(path) in answer.json()["error"]
    assert path.read_bytes() == b"{not json"


def test_columns_put_needs_our_origin(client: TestClient, profile: WebProfile) -> None:
    """Another site's page can't change the columns a profile keeps."""
    url = f"/p/{STEAMID}/columns/v_games"

    assert client.put(url, json={"columns": ["name"]}).status_code == 403
    assert (
        client.put(
            url, json={"columns": ["name"]}, headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert not read_settings(profile.folder).columns


def test_app_page_shows_what_the_database_holds(client: TestClient) -> None:
    """An app's page shows its name, images, store link and a section per table that holds it."""
    answer = client.get(f"/p/{STEAMID}/app/620")

    assert answer.status_code == 200
    page = answer.text
    assert "<h1>Portal 2</h1>" in page
    assert (
        f'src="{STEAM_IMAGES}steam/apps/620/faffc0f560786e2f05104a8d2fac837c6969bf13/header.jpg'
        in page
    )
    assert (
        f'src="{STEAM_IMAGES}steam/apps/620/ss_f3f6787d74739d3b2ec8a484b5c994b3d31ef325.jpg'
        in page
    )
    assert 'href="https://store.steampowered.com/app/620/"' in page
    assert "app_review_summary" in page
    assert "<h2>offer_price" in page
    assert f'href="/p/{STEAMID}/app/323180"' in page


def test_an_apps_page_folds_a_packages_contents(client: TestClient, profile: WebProfile) -> None:
    """All that Steam tells of a package that holds the app is folded, as it can be long."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql(
            'INSERT INTO package (packageid, contents) VALUES (7877, \'{"appids": {"0": 620}}\')'
        )
        connection.exec_driver_sql("INSERT INTO package_app VALUES (7877, 620)")

    page = client.get(f"/p/{STEAMID}/app/620").text

    assert "<h2>package <small>of the packages that hold it</small></h2>" in page
    assert (
        "<details><summary>JSON</summary>{&#34;appids&#34;: {&#34;0&#34;: 620}}</details>" in page
    )


def test_an_apps_page_takes_its_title_from_app_info(
    client: TestClient, profile: WebProfile
) -> None:
    """An app the store no longer names has the library's name, or else the client's."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql("INSERT INTO app (appid) VALUES (205), (218)")
        connection.exec_driver_sql(
            "INSERT INTO owned_game (appid, library_name) VALUES (218, 'B')"
        )
        connection.exec_driver_sql(
            "INSERT INTO app_info (appid, name, missing_token, contents)"
            " VALUES (205, 'A', 0, '{\"appid\": \"205\"}'), (218, 'C', 0, '{}')"
        )

    page = client.get(f"/p/{STEAMID}/app/205").text

    assert "<h1>A</h1>" in page
    assert "<details><summary>JSON</summary>{&#34;appid&#34;: &#34;205&#34;}</details>" in page
    assert "<h1>B</h1>" in client.get(f"/p/{STEAMID}/app/218").text


def test_app_page_escapes_store_text(tmp_path: Path) -> None:
    """Text a store sent shows as text on an app's page, never as markup."""
    profile = web_profile(tmp_path, name="<img src=x onerror=alert(1)>")
    with TestClient(make_web_app([profile], web_context(tmp_path)), base_url=LOCAL) as client:
        page = client.get(f"/p/{STEAMID}/app/620").text
    profile.close()

    assert "&lt;img src=x onerror=alert(1)&gt;" in page
    assert "<img src=x" not in page


def test_unknown_app_is_404(client: TestClient) -> None:
    """An app the database holds nothing about has no page."""
    assert client.get(f"/p/{STEAMID}/app/1").status_code == 404
    assert client.get(f"/p/{STEAMID + 1}/app/620").status_code == 404


def test_grid_links_its_apps(client: TestClient) -> None:
    """The grid is told where an app's page is, for its appid cells to link."""
    config = grid_config(client.get(f"/p/{STEAMID}/grid/v_games").text)

    assert config["app"] == f"/p/{STEAMID}/app"


def test_download_writes_what_the_grid_shows(client: TestClient) -> None:
    """A download holds the rows the filter keeps, in its order, with the columns shown."""
    url = f"/p/{STEAMID}/download/v_games"
    params = {
        "format": "csv",
        "where": "appid = 620",
        "order": "name",
        "columns": ["name", "appid"],
    }

    answer = client.get(url, params=params)

    assert answer.status_code == 200
    assert answer.headers["content-disposition"] == "attachment; filename*=UTF-8''v_games.csv"
    assert answer.content.decode("utf-8").splitlines() == ["name,appid", "Portal 2,620"]
    config = grid_config(client.get(f"/p/{STEAMID}/grid/v_games").text)
    assert config["download"] == url


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"where": "1; DELETE FROM app"}, "second statement"),
        ({"where": "nope = 1"}, "no such column"),
        ({"columns": ["name", "nope"]}, "nope"),
    ],
)
def test_download_refuses_what_a_page_refuses(
    client: TestClient, params: Mapping[str, str | list[str]], reason: str
) -> None:
    """A filter a page would refuse, or a column the grid lacks, is refused with why."""
    answer = client.get(f"/p/{STEAMID}/download/v_games", params={"format": "csv", **params})

    assert answer.status_code == 400
    assert reason in answer.text


def test_download_refuses_excel_overflow(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """More rows than an Excel sheet holds are refused, with what to choose instead."""
    monkeypatch.setattr(web_app, "export_rows", partial(export_rows, excel_rows=0))

    answer = client.get(f"/p/{STEAMID}/download/v_games", params={"format": "xlsx"})

    assert answer.status_code == 400
    assert "export CSV or Parquet" in answer.text


def test_download_names_a_missing_extra(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A format whose extra isn't installed is refused, naming the extra."""
    monkeypatch.setitem(sys.modules, "xlsxwriter", None)

    answer = client.get(f"/p/{STEAMID}/download/v_games", params={"format": "xlsx"})

    assert answer.status_code == 400
    assert "steam-manager[excel]" in answer.text


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_download_refuses_another_sites_navigation(client: TestClient, site: str) -> None:
    """Another site's page can't start a download, even by navigating to it."""
    headers = {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}

    answer = client.get(
        f"/p/{STEAMID}/download/v_games", params={"format": "csv"}, headers=headers
    )

    assert answer.status_code == 403


def test_download_checks_its_extra_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A download looks for its format's extra once."""
    checked: list[str] = []

    def check(fmt: Format) -> None:
        checked.append(fmt)

    monkeypatch.setattr("steam_manager.export.check_extra", check)
    monkeypatch.setattr("steam_manager.web.app.check_extra", check, raising=False)

    answer = client.get(f"/p/{STEAMID}/download/v_games", params={"format": "csv"})

    assert (answer.status_code, checked) == (200, ["csv"])


def test_a_failed_download_closes_its_file(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A download that fails for a reason nobody expected closes the file it was writing."""
    opened: list[SpooledTemporaryFile[bytes]] = []

    def spooled(*, max_size: int) -> SpooledTemporaryFile[bytes]:
        # pylint: disable-next=consider-using-with  # the route closes it
        made: SpooledTemporaryFile[bytes] = SpooledTemporaryFile(max_size=max_size)  # noqa: SIM115  # as above
        opened.append(made)
        return made

    def broken(*_args: object, **_kwargs: object) -> NoReturn:
        message = "the writer broke"
        raise RuntimeError(message)

    monkeypatch.setattr(web_app, "SpooledTemporaryFile", spooled)
    monkeypatch.setattr(web_app, "export_rows", broken)

    with pytest.raises(RuntimeError, match="the writer broke"):
        client.get(f"/p/{STEAMID}/download/v_games", params={"format": "csv"})

    assert [made.closed for made in opened] == [True]


def test_download_stops_at_its_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A download whose query runs on is stopped at its time limit, and says so."""
    monkeypatch.setattr(web_app, "DOWNLOAD_SECONDS", 0.2)
    forever = (
        "appid IN (WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)"
        " SELECT x FROM c WHERE x < 0)"
    )

    answer = client.get(
        f"/p/{STEAMID}/download/v_games", params={"format": "csv", "where": forever}
    )

    assert answer.status_code == 400
    assert "longer than 0.2 s" in answer.text


@pytest.mark.parametrize(
    ("url", "linked"),
    [
        ("https://isthereanydeal.com/game/portal-2/", True),
        ("javascript:alert(1)", False),
        ("http://isthereanydeal.com/game/portal-2/", False),
    ],
)
def test_app_page_links_a_deal_only_on_the_web(tmp_path: Path, url: str, *, linked: bool) -> None:
    """IsThereAnyDeal's best price is linked only when its address is an https:// page."""
    profile = web_profile(tmp_path)
    with open_profile(profile.folder) as opened, opened.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO itad_app (appid, country, itad_game_id, itad_best_url)"
                " VALUES (620, 'BR', 'portal-2', :url)"
            ),
            {"url": url},
        )
    with TestClient(make_web_app([profile], web_context(tmp_path)), base_url=LOCAL) as client:
        page = client.get(f"/p/{STEAMID}/app/620").text
    profile.close()

    assert (f'href="{url}"' in page) is linked
    assert ("IsThereAnyDeal" in page) is linked


@pytest.mark.parametrize(
    ("asked", "kept"),
    [
        ([("Steam", 500, 50, 500)], True),
        ([("Steam", 900, 0, 500), ("Nuuvem", 499, 50, 500)], True),
        ([("Steam", 900, 10, 500), ("Nuuvem", 600, 40, 600)], False),
        ([("GOG", 100, 90, 100)], False),
        ([("Steam", 999, 0, 999)], False),
    ],
    ids=["at Steam", "under it at Nuuvem", "lower once at Steam", "elsewhere", "never cut"],
)
def test_a_filter_keeps_what_is_at_its_lowest_at_chosen_shops(
    tmp_path: Path, asked: list[tuple[str, int, int, int]], *, kept: bool
) -> None:
    """The docs' filter runs in the wishlist's grid, over each app's own prices at each shop."""
    profile = web_profile(tmp_path)
    with open_profile(profile.folder) as opened, opened.engine.begin() as connection:
        connection.execute(
            text("INSERT INTO wishlist_item (appid, position) VALUES (620, 1), (70, 2)")
        )
        connection.execute(
            text(
                "INSERT INTO itad_shop_price (appid, position, shop, price_amount_int,"
                " regular_amount_int, cut, low_amount_int, url)"
                " VALUES (:appid, :position, :shop, :price, 999, :cut, :low, 'https://itad.link')"
            ),
            [
                {
                    "appid": appid,
                    "position": position,
                    "shop": shop,
                    "price": price,
                    "cut": cut,
                    "low": low,
                }
                for appid, prices in ((620, asked), (70, [("Steam", 1, 90, 1)]))
                for position, (shop, price, cut, low) in enumerate(prices)
            ],
        )
    where = (
        "(SELECT max(cut) > 0 AND min(price_amount_int) <= min(low_amount_int)\n"
        " FROM itad_shop_price AS sold\n"
        " WHERE sold.appid = v_wishlist.appid AND shop IN ('Steam', 'Nuuvem'))"
    )
    with TestClient(make_web_app([profile], web_context(tmp_path)), base_url=LOCAL) as client:
        answer = client.get(
            f"/p/{STEAMID}/rows/v_wishlist",
            params={"where": where, "order": "appid", "columns": ["appid"]},
        )
    profile.close()

    assert answer.status_code == 200
    assert [row["appid"] for row in answer.json()["data"]] == ([70, 620] if kept else [70])


def organize(client: TestClient, **body: object) -> tuple[int, dict[str, object]]:
    r"""
    Ask the server to organize apps, as its own pages do.

    :param client: The client.
    :param \*\*body: The request's JSON.
    :return: The answer's status and JSON.
    """
    answer = client.post(f"/p/{STEAMID}/organize", json=body, headers={"Origin": LOCAL})
    return answer.status_code, answer.json()


def tracked(profile: WebProfile) -> list[tuple[int, str, str]]:
    """
    Read every tracked app.

    :param profile: The profile.
    :return: Each app, its status and the day it changed, by appid.
    """
    query = "SELECT appid, tracking_status, tracking_status_changed FROM tracked_app ORDER BY 1"
    with profile.reader.connect() as connection:
        return [(row[0], row[1], row[2]) for row in connection.exec_driver_sql(query)]


def test_organize_gives_ticked_apps_a_status(client: TestClient, profile: WebProfile) -> None:
    """Ticked apps take the status at once, dated today, and the answer says what changed."""
    assert organize(client, action="set-status", target="playing", appids=[620]) == (
        200,
        {"apps": 1, "message": "Gave playing to 1 app.", "statuses": STATUSES, "lists": []},
    )
    assert tracked(profile) == [(620, "playing", "2026-12-13")]

    _, body = organize(client, action="set-status", target="playing", appids=[620])
    assert body["message"] == "Gave playing to 0 apps; 1 app had it already."


def test_organize_creates_a_status_on_the_way(client: TestClient, profile: WebProfile) -> None:
    """A status nobody has yet is created, without its spaces, and the answer says so."""
    status, body = organize(client, action="set-status", target=" wishlisted ", appids=[620])

    assert status == 200
    assert body["message"] == "Gave wishlisted to 1 app. Created the status wishlisted."
    assert body["statuses"] == [*STATUSES, "wishlisted"]
    assert tracked(profile) == [(620, "wishlisted", "2026-12-13")]


def test_organize_clears_a_status(client: TestClient, profile: WebProfile) -> None:
    """Clearing counts only the apps that had a status."""
    organize(client, action="set-status", target="playing", appids=[620])

    status, body = organize(client, action="clear-status", appids=[620, 440])

    assert (status, body["message"]) == (200, "Cleared the status of 1 app.")
    assert tracked(profile) == []


def test_organize_adds_to_and_removes_from_a_list(client: TestClient, profile: WebProfile) -> None:
    """Apps go in a list, created on the way, and come out of it, each change counted."""
    _, body = organize(client, action="add-to-list", target="Co-op", appids=[620])
    assert body["message"] == "Added 1 app to Co-op. Created the list Co-op."
    assert body["lists"] == ["Co-op"]

    _, body = organize(client, action="add-to-list", target="Co-op", appids=[620])
    assert body["message"] == "Added 0 apps to Co-op; 1 app was in it already."

    _, body = organize(client, action="remove-from-list", target="Co-op", appids=[620])
    assert body["message"] == "Took 1 app out of Co-op."
    assert custom_lists.listed(profile.reader) == [("Co-op", 0)]


def test_organize_names_apps_no_sync_has_fetched(client: TestClient) -> None:
    """Apps the database doesn't hold yet are counted, as the next sync fetches them."""
    _, body = organize(client, action="set-status", target="backlog", appids=[999999])
    assert body["message"] == (
        "Gave backlog to 1 app. 1 app isn't in the database yet: the next sync fetches it."
    )

    _, body = organize(client, action="add-to-list", target="Later", appids=[620, 9998, 9999])
    assert body["message"] == (
        "Added 3 apps to Later. Created the list Later."
        " 2 apps aren't in the database yet: the next sync fetches them."
    )


def test_organize_a_search_asks_first(client: TestClient, profile: WebProfile) -> None:
    """The rows a filter keeps change only once asked again, after the question names them."""
    asked = {
        "action": "set-status",
        "target": "playing",
        "grid": "v_games",
        "where": "appid = 620",
    }

    assert organize(client, **asked) == (
        200,
        {"apps": 1, "question": "Give the status playing to 1 app, every one the filter keeps?"},
    )
    assert tracked(profile) == []

    status, body = organize(client, **asked, apply=True)
    assert (status, body["message"]) == (200, "Gave playing to 1 app.")
    assert tracked(profile) == [(620, "playing", "2026-12-13")]


@pytest.mark.parametrize(
    ("action", "target", "question"),
    [
        (
            "set-status",
            " new ",
            "Give the status new to 1 app, every one the filter keeps? It creates the status new.",
        ),
        ("clear-status", "", "Clear the status of 1 app, every one the filter keeps?"),
        (
            "add-to-list",
            "Later",
            "Add 1 app, every one the filter keeps, to Later? It creates the list Later.",
        ),
        ("add-to-list", "Co-op", "Add 1 app, every one the filter keeps, to Co-op?"),
        ("remove-from-list", "Co-op", "Take 1 app, every one the filter keeps, out of Co-op?"),
    ],
)
def test_organize_a_search_says_what_it_does(
    client: TestClient, profile: WebProfile, action: str, target: str, question: str
) -> None:
    """Each action's question names the apps, the status or list, and what it creates."""
    custom_lists.create(profile.writer, "Co-op")

    body = {"action": action, "target": target, "grid": "v_games", "where": "appid = 620"}

    assert organize(client, **body) == (200, {"apps": 1, "question": question})


def test_organize_a_search_that_keeps_no_app(client: TestClient) -> None:
    """A filter that keeps no app asks nothing and says so."""
    assert organize(client, action="clear-status", grid="v_games", where="appid = 1") == (
        200,
        {"apps": 0, "message": "The filter keeps no app."},
    )


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"action": "clear-status"}, 400),
        ({"action": "clear-status", "appids": [620], "grid": "v_games"}, 400),
        ({"action": "clear-status", "grid": "nope"}, 404),
        ({"action": "clear-status", "grid": "tracking_status"}, 400),
        ({"action": "clear-status", "grid": "v_games", "where": "1; DROP TABLE app"}, 400),
        ({"action": "set-status", "target": "a\x1bb", "appids": [620]}, 400),
        ({"action": "set-status", "target": "  ", "appids": [620]}, 400),
        ({"action": "remove-from-list", "target": "x", "appids": [620]}, 400),
        ({"action": "clear-status", "appids": ["x"]}, 400),
        ({"action": "rename", "appids": [620]}, 400),
    ],
)
def test_organize_refuses_a_bad_request(
    client: TestClient, profile: WebProfile, body: dict[str, object], status: int
) -> None:
    """A request naming no apps or both ways, or a bad grid, filter or name changes nothing."""
    answer = client.post(f"/p/{STEAMID}/organize", json=body, headers={"Origin": LOCAL})

    assert answer.status_code == status
    if status == 400:
        assert answer.json()["error"]
    assert tracked(profile) == []
    assert custom_lists.listed(profile.reader) == []


def test_organize_names_the_lists_there_are(client: TestClient, profile: WebProfile) -> None:
    """Taking apps out of a list that doesn't exist names the lists there are."""
    custom_lists.create(profile.writer, "Co-op")

    assert organize(client, action="remove-from-list", target="x", appids=[620]) == (
        400,
        {"error": 'no list "x"; the lists are: Co-op'},
    )


def test_organize_names_a_busy_database(tmp_path: Path) -> None:
    """While another program holds the write lock, a change waits, says so and changes nothing."""
    profile = web_profile(tmp_path)
    path = profile.folder / DATABASE_FILE
    busy = waiting_writer(profile)
    app = make_web_app([busy], web_context(tmp_path))
    try:
        with TestClient(app, base_url=LOCAL) as client, write_locked(path):
            answer = organize(client, action="set-status", target="playing", appids=[620])

        assert answer == (409, {"error": BUSY})
        assert tracked(profile) == []
    finally:
        busy.close()
        profile.writer.dispose()


NEW_ROUTES: Final = [
    (f"/p/{STEAMID}/organize", {"action": "set-status", "target": "playing", "appids": [620]}),
    (f"/p/{STEAMID}/statuses/add", {"name": "finished"}),
    (f"/p/{STEAMID}/statuses/rename", {"name": "on-hold", "new": "paused"}),
    (f"/p/{STEAMID}/statuses/move", {"name": "played", "up": True}),
    (f"/p/{STEAMID}/statuses/remove", {"name": "backlog", "to": ""}),
    (f"/p/{STEAMID}/lists/create", {"name": "Later"}),
    (f"/p/{STEAMID}/lists/rename", {"name": "Co-op", "new": "Later"}),
    (f"/p/{STEAMID}/lists/delete", {"name": "Co-op"}),
]
"""Each route that changes what the user organized, with a request it would carry out."""


@pytest.mark.parametrize(("url", "body"), NEW_ROUTES)
def test_new_routes_need_our_origin(
    client: TestClient, profile: WebProfile, url: str, body: dict[str, object]
) -> None:
    """Another site's page can't change what the user organized, whatever Origin it sends."""
    custom_lists.create(profile.writer, "Co-op")

    assert client.post(url, json=body).status_code == 403
    evil = {"Origin": "https://evil.example"}
    assert client.post(url, json=body, headers=evil).status_code == 403
    assert tracked(profile) == []
    assert [name for name, _ in statuses.listed(profile.reader)] == STATUSES
    assert custom_lists.listed(profile.reader) == [("Co-op", 0)]


def test_grid_offers_organizing_only_with_appids(client: TestClient) -> None:
    """A grid whose rows name apps offers to organize them; one without appids doesn't."""
    page = client.get(f"/p/{STEAMID}/grid/v_games").text
    assert grid_config(page)["organize"] == f"/p/{STEAMID}/organize"
    assert 'id="organize"' in page

    page = client.get(f"/p/{STEAMID}/grid/tracking_status").text
    assert grid_config(page)["organize"] is None
    assert 'id="organize"' not in page


def test_grid_offers_syncing_only_with_appids(client: TestClient) -> None:
    """A grid whose rows name apps offers to sync them, then the Sync page; one without doesn't."""
    page = client.get(f"/p/{STEAMID}/grid/v_games").text
    assert grid_config(page)["sync"] == f"/p/{STEAMID}/sync"
    assert 'id="sync-apps"' in page

    page = client.get(f"/p/{STEAMID}/grid/tracking_status").text
    assert grid_config(page)["sync"] is None
    assert 'id="sync-apps"' not in page


def test_grid_lists_the_statuses_and_lists(client: TestClient, profile: WebProfile) -> None:
    """The grid offers every tracking status, in order, and every custom list to choose from."""
    custom_lists.create(profile.writer, "Co-op")

    page = client.get(f"/p/{STEAMID}/grid/v_games").text

    found = re.findall(r'<datalist id="(\w+)">(.*?)</datalist>', page, re.DOTALL)
    options = {key: re.findall(r'<option value="([^"]*)">', body) for key, body in found}
    assert options == {"statuses": STATUSES, "lists": ["Co-op"], "categories": [], "tags": []}


@pytest.mark.parametrize(
    ("asked", "size"),
    [
        ("1000", 1000),
        ("2500", 2500),
        ("5000", 5000),
        ("10000", 10000),
        ("0", 0),
        ("50", 50),
        ("7", 100),
        ("", 100),
    ],
)
def test_grid_keeps_the_page_size(client: TestClient, asked: str, size: int) -> None:
    """The page size the address carries is kept, 0 for All; any other reads as 100."""
    query = f"?size={asked}" if asked else ""

    config = grid_config(client.get(f"/p/{STEAMID}/grid/v_games{query}").text)

    assert config["size"] == size


def test_grid_addresses_are_encoded(client: TestClient, profile: WebProfile) -> None:
    """A table the user named with a question mark is addressed whole, not cut at it."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE "app?x" (appid INTEGER)')

    config = grid_config(client.get(f"/p/{STEAMID}/grid/app%3Fx").text)

    assert config["name"] == "app?x"
    assert config["rows"] == f"/p/{STEAMID}/rows/app%3Fx"
    assert config["download"] == f"/p/{STEAMID}/download/app%3Fx"
    assert config["keep"] == f"/p/{STEAMID}/columns/app%3Fx"
    assert client.get(str(config["rows"])).json()["last_row"] == 0


def test_grid_loads_its_script_as_a_module(client: TestClient) -> None:
    """The grid's script is a module, and the module it imports is served."""
    page = client.get(f"/p/{STEAMID}/grid/v_games").text

    assert '<script type="module" src="/static/app.js"></script>' in page
    assert client.get("/static/request.js").status_code == 200


def test_scripts_are_served_as_javascript(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scripts are typed as JavaScript even where the system maps .js to plain text."""
    monkeypatch.setattr("starlette.responses.guess_type", lambda *_: ("text/plain", None))

    for script in ("app.js", "request.js"):
        answer = client.get(f"/static/{script}")
        assert answer.headers["content-type"] == "text/javascript; charset=utf-8"
    assert client.get("/static/app.css").headers["content-type"].startswith("text/plain")


def luminance(colour: str) -> float:
    """
    Work out a colour's relative luminance, as WCAG 2.1 defines it.

    :param colour: The colour, as six hexadecimal digits.
    :return: The luminance, 0 for black and 1 for white.
    """
    red, green, blue = (
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in (byte / 255 for byte in bytes.fromhex(colour))
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def test_error_text_has_enough_contrast(client: TestClient) -> None:
    """Errors and refusals have WCAG AA's 4.5:1 contrast on the browser's light and dark pages."""
    css = client.get("/static/app.css").text

    colours = re.findall(r"--error: #([0-9a-f]{6});", css)
    ratios = []
    for colour, page in zip(colours, ("ffffff", "121212"), strict=True):
        dark, light = sorted((luminance(colour), luminance(page)))
        ratios.append((light + 0.05) / (dark + 0.05))

    assert min(ratios) >= 4.5
    assert "#error,\n.refusal {\n  color: var(--error);" in css.replace("\r\n", "\n")


@pytest.mark.parametrize("appids", [[620, 0, -1, 2**63], [620, 620]])
def test_organize_skips_ticked_rows_that_name_no_app(
    client: TestClient, profile: WebProfile, appids: list[int]
) -> None:
    """Ticked values no app can have, as a non-Steam game's 0, are skipped, as a search's are."""
    status, body = organize(client, action="set-status", target="playing", appids=appids)

    assert (status, body["apps"], body["message"]) == (200, 1, "Gave playing to 1 app.")
    assert tracked(profile) == [(620, "playing", "2026-12-13")]


@pytest.mark.parametrize("appids", [[], [0]])
def test_organize_ticked_rows_that_name_no_app(
    client: TestClient, profile: WebProfile, appids: list[int]
) -> None:
    """Ticked rows that name no app change nothing, and create nothing on the way."""
    assert organize(client, action="set-status", target="fresh", appids=appids) == (
        200,
        {"apps": 0, "message": "The ticked rows name no app."},
    )
    assert [name for name, _ in statuses.listed(profile.reader)] == STATUSES


def test_organize_names_why_a_name_is_refused(client: TestClient) -> None:
    """A name holding a control character is refused with the reason."""
    assert organize(client, action="set-status", target="a\x1bb", appids=[620]) == (
        400,
        {"error": "a tracking status's name can't hold a control character, as 'a\\x1bb' does"},
    )


def test_organize_takes_any_other_name(client: TestClient, profile: WebProfile) -> None:
    """A name holding a slash, a question mark, a percent sign or markup is kept as typed."""
    name = "a/b?c%d<script>alert(1)</script>"

    status, body = organize(client, action="add-to-list", target=name, appids=[620])

    assert (status, body["lists"]) == (200, [name])
    assert custom_lists.listed(profile.reader) == [(name, 1)]
    page = client.get(f"/p/{STEAMID}/grid/v_games").text
    assert "<script>alert(1)</script>" not in page
    assert '<option value="a/b?c%d&lt;script&gt;alert(1)&lt;/script&gt;">' in page


def changed(client: TestClient, path: str, **body: object) -> tuple[int, object]:
    r"""
    Change the statuses or lists, as the Statuses and lists page does.

    :param client: The client.
    :param path: The route, after the profile's address.
    :param \*\*body: The request's JSON.
    :return: The answer's status, and its JSON or ``None`` when it has none.
    """
    answer = client.post(f"/p/{STEAMID}/{path}", json=body, headers={"Origin": LOCAL})
    return answer.status_code, answer.json() if answer.content else None


def counted(page: str, section: str) -> list[tuple[str, str]]:
    """
    Read the names and counts a section of the Statuses and lists page shows.

    :param page: The page.
    :param section: The section's id.
    :return: Each name and its count, in the page's order.
    """
    part = page.split(f'<section id="{section}">', 1)[1].split("</section>", 1)[0]
    pattern = r'<span class="name">([^<]*)</span>\s*<span class="count">([^<]*)</span>'
    return re.findall(pattern, part)


def test_statuses_and_lists_page_lists_them(client: TestClient, profile: WebProfile) -> None:
    """The page shows the statuses in order and the lists by name, each with its count of apps."""
    statuses.give(profile.writer, "playing", [620, 400], TODAY)
    custom_lists.add(profile.writer, "Co-op", [620], create=True)
    custom_lists.create(profile.writer, "Later")

    page = client.get(f"/p/{STEAMID}/statuses-and-lists").text

    none = "0 apps"
    assert counted(page, "statuses") == [
        ("backlog", none),
        ("playing", "2 apps"),
        ("played", none),
        ("dropped", none),
        ("on-hold", none),
    ]
    assert counted(page, "lists") == [("Co-op", "1 app"), ("Later", none)]
    assert 'data-key="up:backlog" disabled' in page
    assert 'data-key="down:on-hold" disabled' in page
    assert 'data-key="up:playing" disabled' not in page
    assert 'aria-label="Move the apps of playing to" required' in page
    assert "Move the apps of backlog to" not in page
    assert 'data-confirm="Delete the list Co-op and its 1 app?"' in page
    assert page.count("data-confirm=") == 1
    assert '<script type="module" src="/static/forms.js"></script>' in page
    grid = client.get(f"/p/{STEAMID}/grid/v_games").text
    assert f'<a href="/p/{STEAMID}/statuses-and-lists">Statuses and lists</a>' in grid
    assert f'<a href="/p/{STEAMID}/cloud">Cloud copies</a>' in grid
    assert f'<a href="/p/{STEAMID}/sync">Sync</a>' in grid
    assert client.get("/static/forms.js").status_code == 200


def test_status_routes_change_the_statuses(client: TestClient, profile: WebProfile) -> None:
    """Statuses are added, renamed, moved and removed, a removed one's apps moved, dated today."""
    statuses.give(profile.writer, "played", [620], TODAY)

    assert changed(client, "statuses/add", name=" finished ") == (204, None)
    assert changed(client, "statuses/rename", name="on-hold", new="paused") == (204, None)
    assert changed(client, "statuses/move", name="finished", up="true") == (204, None)
    assert changed(client, "statuses/remove", name="played", to="dropped") == (204, None)
    assert changed(client, "statuses/remove", name="backlog", to="") == (204, None)

    assert statuses.listed(profile.reader) == [
        ("playing", 0),
        ("dropped", 1),
        ("finished", 0),
        ("paused", 0),
    ]
    assert tracked(profile) == [(620, "dropped", "2026-12-13")]


def test_list_routes_change_the_lists(client: TestClient, profile: WebProfile) -> None:
    """Lists are created, renamed with their apps, and deleted."""
    custom_lists.add(profile.writer, "Co-op", [620], create=True)

    assert changed(client, "lists/create", name=" Later ") == (204, None)
    assert changed(client, "lists/rename", name="Co-op", new="Couch co-op") == (204, None)
    assert custom_lists.listed(profile.reader) == [("Couch co-op", 1), ("Later", 0)]

    assert changed(client, "lists/delete", name="Couch co-op") == (204, None)
    assert custom_lists.listed(profile.reader) == [("Later", 0)]


@pytest.mark.parametrize(
    ("path", "body", "error"),
    [
        ("statuses/add", {"name": "playing"}, 'there is already a status "playing"'),
        (
            "statuses/rename",
            {"name": "nope", "new": "x"},
            'no status "nope"; the statuses are: backlog, playing, played, dropped, on-hold',
        ),
        (
            "statuses/add",
            {"name": "a\x1bb"},
            "a tracking status's name can't hold a control character, as 'a\\x1bb' does",
        ),
        ("statuses/move", {"name": "backlog", "up": True}, '"backlog" is already first'),
        (
            "statuses/remove",
            {"name": "backlog", "to": "nope"},
            'no status "nope"; the statuses are: backlog, playing, played, dropped, on-hold',
        ),
        ("lists/create", {"name": "Co-op"}, 'there is already a list "Co-op"'),
        ("lists/delete", {"name": "nope"}, 'no list "nope"; the lists are: Co-op'),
        ("lists/rename", {"name": "Co-op", "new": " "}, "a custom list needs a name"),
    ],
)
def test_set_routes_refuse_with_the_reason(
    client: TestClient, profile: WebProfile, path: str, body: dict[str, object], error: str
) -> None:
    """A name taken, unknown, empty or holding a control character is refused with the reason."""
    custom_lists.create(profile.writer, "Co-op")

    assert changed(client, path, **body) == (400, {"error": error})
    assert [name for name, _ in statuses.listed(profile.reader)] == STATUSES
    assert custom_lists.listed(profile.reader) == [("Co-op", 0)]


def test_removing_a_held_status_needs_another(client: TestClient, profile: WebProfile) -> None:
    """A status apps have is removed only by moving them to another, and the refusal says so."""
    statuses.give(profile.writer, "playing", [620], TODAY)

    status, body = changed(client, "statuses/remove", name="playing", to="")

    assert status == 400
    assert isinstance(body, dict)
    assert 'the status "playing"' in body["error"]
    assert tracked(profile) == [(620, "playing", "2026-12-13")]


def test_refusals_leave_the_commands_advice_out(client: TestClient, profile: WebProfile) -> None:
    """A refusal on a page names no command or option: the page has controls of its own."""
    statuses.give(profile.writer, "playing", [620], TODAY)

    held = changed(client, "statuses/remove", name="playing", to="")
    none = organize(client, action="remove-from-list", target="Co-op", appids=[620])

    assert held == (400, {"error": '1 app has the status "playing"'})
    assert none == (400, {"error": "there are no lists yet"})


def test_set_routes_take_any_name(client: TestClient, profile: WebProfile) -> None:
    """A name holding a slash, a question mark, a percent sign or markup works, shown as text."""
    odd = "a/b?c%"
    marked = "<script>x</script>"

    assert changed(client, "lists/create", name=odd) == (204, None)
    assert changed(client, "statuses/add", name=marked) == (204, None)
    page = client.get(f"/p/{STEAMID}/statuses-and-lists").text
    assert counted(page, "lists") == [(odd, "0 apps")]
    assert counted(page, "statuses")[-1] == ("&lt;script&gt;x&lt;/script&gt;", "0 apps")
    assert marked not in page

    assert changed(client, "lists/rename", name=odd, new=f"{odd}d") == (204, None)
    assert changed(client, "lists/delete", name=f"{odd}d") == (204, None)
    assert custom_lists.listed(profile.reader) == []


def test_set_routes_name_a_busy_database(tmp_path: Path) -> None:
    """While another program holds the write lock, a change to the statuses says so."""
    profile = web_profile(tmp_path)
    path = profile.folder / DATABASE_FILE
    busy = waiting_writer(profile)
    try:
        with (
            TestClient(make_web_app([busy], web_context(tmp_path)), base_url=LOCAL) as client,
            write_locked(path),
        ):
            assert changed(client, "statuses/add", name="finished") == (409, {"error": BUSY})
        assert [name for name, _ in statuses.listed(profile.reader)] == STATUSES
    finally:
        busy.close()
        profile.writer.dispose()


def app_forms(page: str) -> list[dict[str, str]]:
    """
    Read the hidden fields of an app page's organize forms.

    :param page: The page.
    :return: Each form's hidden fields, in the page's order.
    """
    forms = re.findall(
        r'<form data-post="([^"]*)" data-arrays="appids">(.*?)</form>', page, re.DOTALL
    )
    assert {url for url, _ in forms} == {f"/p/{STEAMID}/organize"}
    pattern = r'<input type="hidden" name="(\w+)" value="([^"]*)">'
    return [dict(re.findall(pattern, body)) for _, body in forms]


def test_app_page_organizes_its_app(client: TestClient, profile: WebProfile) -> None:
    """An app's page shows its status and lists, with forms to change either, which work."""
    statuses.give(profile.writer, "playing", [620], TODAY)
    custom_lists.add(profile.writer, "Co-op", [620], create=True)

    page = client.get(f"/p/{STEAMID}/app/620").text

    assert "Tracking status: <strong>playing</strong>" in page
    forms = app_forms(page)
    assert forms == [
        {"action": "set-status", "appids": "620"},
        {"action": "clear-status", "appids": "620"},
        {"action": "remove-from-list", "target": "Co-op", "appids": "620"},
        {"action": "add-to-list", "appids": "620"},
    ]
    found = re.findall(r'<datalist id="(\w+)">(.*?)</datalist>', page, re.DOTALL)
    options = {key: re.findall(r'<option value="([^"]*)">', body) for key, body in found}
    assert (options["statuses"], options["lists"]) == (STATUSES, ["Co-op"])
    assert '<script type="module" src="/static/forms.js"></script>' in page

    asked = {**forms[0], "target": "played", "appids": [620]}
    assert organize(client, **asked)[0] == 200
    assert tracked(profile) == [(620, "played", "2026-12-13")]


def test_app_page_syncs_its_app(client: TestClient) -> None:
    """An app's page offers to sync the app alone, then to go to the Sync page."""
    page = client.get(f"/p/{STEAMID}/app/620").text

    form = re.search(
        r'<form data-post="([^"]*)" data-go="([^"]*)" data-arrays="appids">(.*?)</form>',
        page,
        re.DOTALL,
    )
    assert form is not None
    assert (form[1], form[2]) == (f"/p/{STEAMID}/sync/apps", f"/p/{STEAMID}/sync")
    assert '<input type="hidden" name="appids" value="620">' in form[3]
    assert "Sync this app</button>" in form[3]


def test_app_page_says_a_refusal_above_both_its_forms(client: TestClient) -> None:
    """The error and message lines come before Sync this app and Organize, under neither."""
    page = client.get(f"/p/{STEAMID}/app/620").text

    lines = page.index('<p id="error"'), page.index('<p id="message"')
    assert max(lines) < page.index("/sync/apps") < page.index('id="organize-app"')


def test_app_page_of_an_app_not_organized(client: TestClient) -> None:
    """An app with no status and in no list offers to give it one and to add it to one."""
    page = client.get(f"/p/{STEAMID}/app/620").text

    assert "Tracking status: <strong>none</strong>" in page
    assert [form["action"] for form in app_forms(page)] == ["set-status", "add-to-list"]


@pytest.mark.parametrize(
    "path", ["app/620", "profile", "statuses-and-lists", "bundles", "cloud", "sync"]
)
def test_page_nav_links_the_profile_and_its_pages(client: TestClient, path: str) -> None:
    """A page links the profile, as the grid does, then its pages."""
    page = client.get(f"/p/{STEAMID}/{path}").text

    nav = re.search(r'<nav aria-label="Profile">(.*?)</nav>', page, re.DOTALL)
    assert nav is not None
    assert re.findall(r'<a href="([^"]*)"[^>]*>([^<]*)</a>', nav.group(1)) == [
        ("/profiles", str(STEAMID)),
        (f"/p/{STEAMID}/profile", "Profile"),
        (f"/p/{STEAMID}/statuses-and-lists", "Statuses and lists"),
        (f"/p/{STEAMID}/bundles", "Bundles"),
        (f"/p/{STEAMID}/cloud", "Cloud copies"),
        (f"/p/{STEAMID}/sync", "Sync"),
    ]
    assert re.findall(r'<a href="[^"]*/([^"/]*)" aria-current="page">', nav.group(1)) == (
        [] if path == "app/620" else [path]
    )


def test_grid_nav_links_the_profiles_pages(client: TestClient) -> None:
    """The grid's nav links the profile's pages after the profile, as the other pages' does."""
    page = client.get(f"/p/{STEAMID}/grid/v_games").text

    links = page.partition("<span>(BR)</span>")[2]
    assert re.findall(r'<a href="([^"]*)">([^<]*)</a>', links)[:5] == [
        (f"/p/{STEAMID}/profile", "Profile"),
        (f"/p/{STEAMID}/statuses-and-lists", "Statuses and lists"),
        (f"/p/{STEAMID}/bundles", "Bundles"),
        (f"/p/{STEAMID}/cloud", "Cloud copies"),
        (f"/p/{STEAMID}/sync", "Sync"),
    ]


def test_the_sync_page_holds_a_hidden_link_to_the_profile_page(client: TestClient) -> None:
    """The Sync page shows where sign-in, keys and settings are once a run ends in errors."""
    page = client.get(f"/p/{STEAMID}/sync").text

    assert (
        f'<p id="profile-link" hidden><a href="/p/{STEAMID}/profile">'
        "Sign-in, keys and settings are on the Profile page.</a></p>"
    ) in page


def test_set_buttons_name_what_they_act_on(client: TestClient, profile: WebProfile) -> None:
    """Each row's buttons name the status or list they act on, for a screen reader's list."""
    custom_lists.add(profile.writer, "Co-op", [620], create=True)

    page = client.get(f"/p/{STEAMID}/statuses-and-lists").text
    app = client.get(f"/p/{STEAMID}/app/620").text

    for label in ("Rename backlog", "Remove backlog", "Rename Co-op", "Delete Co-op"):
        assert f'aria-label="{label}"' in page
    assert 'aria-label="Take it out of Co-op"' in app


def test_app_page_escapes_its_organize_section(client: TestClient, profile: WebProfile) -> None:
    """A status or a list named with markup shows on an app's page as text, in every place."""
    status, listed = "<i>x</i>", '"><b>y</b>'
    statuses.give(profile.writer, status, [620], TODAY, create=True)
    custom_lists.add(profile.writer, listed, [620], create=True)

    page = client.get(f"/p/{STEAMID}/app/620").text

    assert status not in page
    assert listed not in page
    assert "Tracking status: <strong>&lt;i&gt;x&lt;/i&gt;</strong>" in page
    assert 'aria-label="Take it out of &#34;&gt;&lt;b&gt;y&lt;/b&gt;"' in page
    assert {
        "action": "remove-from-list",
        "target": "&#34;&gt;&lt;b&gt;y&lt;/b&gt;",
        "appids": "620",
    } in app_forms(page)


def test_organize_raises_a_database_failure_other_than_busy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database failure other than another program's lock isn't refused: it is raised."""

    def failing(*_args: object) -> str:
        statement = "UPDATE tracked_app SET tracking_status = ?"
        raise OperationalError(statement, {}, sqlite3.OperationalError("disk I/O error"))

    monkeypatch.setattr("steam_manager.web.app._change", failing)

    with pytest.raises(OperationalError, match="disk I/O error"):
        organize(client, action="set-status", target="playing", appids=[620])


def test_moving_a_status_down(client: TestClient, profile: WebProfile) -> None:
    """The Down button's up=false moves a status one place towards the last."""
    assert changed(client, "statuses/move", name="backlog", up="false") == (204, None)

    assert [name for name, _ in statuses.listed(profile.reader)] == [
        "playing",
        "backlog",
        "played",
        "dropped",
        "on-hold",
    ]


def test_app_page_ids_leave_the_grids_menu_alone(client: TestClient) -> None:
    """The app page's Organize section takes no id that styles the grid's Organize menu."""
    page = client.get(f"/p/{STEAMID}/app/620").text

    assert 'id="organizing"' not in page
    assert 'id="organize"' not in page


def test_a_sync_started_in_the_browser_ends_as_the_command_would(
    client: TestClient, tmp_path: Path
) -> None:
    """A started sync answers 202, then shows its parts, and its outcome is the command's."""
    answer = client.post(
        f"/p/{STEAMID}/sync/run", json={"steps": ["lookups"]}, headers={"Origin": LOCAL}
    )

    assert answer.status_code == 202
    state = settled(client)
    other = web_profile(tmp_path, STEAMID + 1)
    other.close()
    expected = asyncio.run(
        run_sync(
            web_context(tmp_path),
            other.folder,
            steps=[Step.LOOKUPS],
            progress=PlainProgress(io.StringIO()),
        )
    )
    assert (state["state"], state["what"], state["code"]) == ("ended", "sync", 0)
    assert [part["name"] for part in state["parts"]] == ["opening", "lookups", "loading"]
    assert all(part["ended"] for part in state["parts"])
    assert (state["summary"], state["notes"]) == (expected.summary, expected.notes)


def test_one_sync_at_a_time_whatever_the_profile(tmp_path: Path) -> None:
    """While a sync runs, any start answers 409, naming the profile it runs on."""
    first, second = web_profile(tmp_path), web_profile(tmp_path, STEAMID + 1)
    gate = threading.Event()
    app = make_web_app([first, second], gated_context(tmp_path, gate))
    running = (
        f"a sync or a Steam write is already running for {STEAMID}: wait for it to end, or stop it"
    )
    try:
        with TestClient(app, base_url=LOCAL) as client:
            sync = client.post(f"/p/{STEAMID}/sync/run", json={}, headers={"Origin": LOCAL})
            assert (sync.status_code, sync.json()["state"]) == (202, "running")
            for steamid in (STEAMID, STEAMID + 1):
                for what, body in (
                    ("run", {}),
                    ("catalog", {}),
                    # Refused before the filter is read, which would ask first or count none.
                    ("apps", {"grid": "app"}),
                    ("write", {"grid": "app", "action": "follow"}),
                ):
                    path = "steam" if what == "write" else f"sync/{what}"
                    answer = client.post(
                        f"/p/{steamid}/{path}", json=body, headers={"Origin": LOCAL}
                    )
                    assert (answer.status_code, answer.json()) == (409, {"error": running})
            gate.set()
            assert settled(client)["state"] == "ended"
            assert settled(client, STEAMID + 1)["state"] == "idle"
    finally:
        first.close()
        second.close()


def test_stop_ends_the_sync_stopped(tmp_path: Path) -> None:
    """A stop answers 204 and the run ends stopped; a stop with nothing running answers 409."""
    profile, gate = web_profile(tmp_path), threading.Event()
    app = make_web_app([profile], gated_context(tmp_path, gate))
    try:
        with TestClient(app, base_url=LOCAL) as client:
            client.post(f"/p/{STEAMID}/sync/run", json={}, headers={"Origin": LOCAL})

            assert (
                client.post(f"/p/{STEAMID}/sync/stop", headers={"Origin": LOCAL}).status_code
                == 204
            )

            state = settled(client)
            assert (state["state"], state["summary"]) == ("stopped", [STOPPED])
            answer = client.post(f"/p/{STEAMID}/sync/stop", headers={"Origin": LOCAL})
            assert (answer.status_code, answer.json()) == (
                409,
                {"error": f"nothing is running for {STEAMID}"},
            )
    finally:
        profile.close()


def test_stopping_the_server_stops_its_sync(tmp_path: Path) -> None:
    """The server's shutdown stops a running sync and waits for its thread."""
    profile, gate = web_profile(tmp_path), threading.Event()
    app = make_web_app([profile], gated_context(tmp_path, gate))
    try:
        with TestClient(app, base_url=LOCAL) as client:
            client.post(f"/p/{STEAMID}/sync/run", json={}, headers={"Origin": LOCAL})

        assert not [each for each in threading.enumerate() if each.name.startswith("sync ")]
        with TestClient(app, base_url=LOCAL) as client:
            assert settled(client)["state"] == "stopped"
    finally:
        profile.close()


def test_closing_the_server_stops_its_exports_first(
    profile: WebProfile, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An export that waits for a sync's load would go on sending once the sync has stopped."""
    stopped: list[str] = []
    stop_all = Runs.stop_all

    def noted(runs: Runs) -> None:
        stopped.append(runs.named)
        stop_all(runs)

    monkeypatch.setattr(Runs, "stop_all", noted)
    make_web_app([profile], web_context(tmp_path)).state.close()

    assert stopped == ["an export or an import", "a sync or a Steam write"]


def test_the_whole_catalog_needs_its_listing(client: TestClient) -> None:
    """A full catalog fetch on a profile never listed ends with the command's error."""
    answer = client.post(f"/p/{STEAMID}/sync/catalog", json={}, headers={"Origin": LOCAL})

    assert answer.status_code == 202
    state = settled(client)
    assert (state["state"], state["what"], state["code"]) == ("ended", "catalog", 1)
    assert state["notes"] == [
        "error: the catalog isn't listed yet: run steam-manager sync catalog first"
    ]


def test_a_sync_the_profile_refuses_ends_with_the_commands_error(
    client: TestClient, profile: WebProfile
) -> None:
    """Augmented Steam for every app, on a profile not opted in, fails as the command does."""
    client.post(f"/p/{STEAMID}/sync/run", json={"augmented_all": True}, headers={"Origin": LOCAL})

    state = settled(client)
    assert (state["state"], state["code"], state["summary"]) == ("ended", 1, [])
    asked = '"augmented_steam": true'
    assert state["notes"] == [
        f"error: the profile doesn't ask Augmented Steam: set {asked} in "
        + str(profile.folder / SETTINGS_FILE)
    ]


@pytest.mark.parametrize(
    ("path", "body"),
    [("sync/run", {}), ("steam", {"action": "follow", "appids": [620], "apply": True})],
)
def test_another_sites_page_cant_start_a_run(
    client: TestClient, path: str, body: dict[str, object]
) -> None:
    """A start sent by another site's page is refused, and nothing runs."""
    answer = client.post(
        f"/p/{STEAMID}/{path}", json=body, headers={"Origin": "https://evil.example"}
    )

    assert answer.status_code == 403
    assert settled(client)["state"] == "idle"


def test_the_sync_page_offers_every_step(client: TestClient) -> None:
    """The Sync page offers each step in the sync's order, and runs the page's script."""
    page = client.get(f"/p/{STEAMID}/sync").text

    assert re.findall(r'name="steps" value="([^"]*)"', page) == [str(step) for step in Step]
    assert '<script type="module" src="/static/sync.js"></script>' in page


def test_the_sync_page_of_an_unknown_profile_is_404(client: TestClient) -> None:
    """A profile the server doesn't serve has no Sync page and no run to show or start."""
    assert client.get(f"/p/{STEAMID + 1}/sync").status_code == 404
    assert client.get(f"/p/{STEAMID + 1}/sync/progress").status_code == 404
    answer = client.post(f"/p/{STEAMID + 1}/sync/run", json={}, headers={"Origin": LOCAL})
    assert answer.status_code == 404


def test_a_busy_profile_ends_the_sync_as_the_command_does(
    client: TestClient, profile: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database another program holds ends the run with the command's error, not as a bug."""
    monkeypatch.setattr("steam_manager.db.engine.WAL_WAIT", 0.1)
    with write_locked(profile.folder / DATABASE_FILE):
        client.post(
            f"/p/{STEAMID}/sync/run", json={"steps": ["lookups"]}, headers={"Origin": LOCAL}
        )
        state = settled(client)

    assert (state["state"], state["code"], state["summary"]) == ("ended", 1, [])
    assert state["notes"] == [f"error: {BUSY}"]


def test_a_bug_in_a_sync_ends_it_failed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error no command reports as one line is a bug: the run ends failed, with its reason."""

    async def broken(*_args: object, **_kwargs: object) -> NoReturn:
        raise ValueError("boom")  # noqa: EM101  # the test's own failure

    monkeypatch.setattr(web_app, "run_sync", broken)
    client.post(f"/p/{STEAMID}/sync/run", json={}, headers={"Origin": LOCAL})

    state = settled(client)
    assert (state["state"], state["code"]) == ("failed", None)
    assert state["summary"] == ["The sync failed: ValueError: boom"]


def sync_apps(client: TestClient, **body: object) -> tuple[int, dict[str, object]]:
    r"""
    Ask the server to sync chosen apps, as its own pages do.

    :param client: The client.
    :param \*\*body: The request's JSON.
    :return: The answer's status and JSON.
    """
    answer = client.post(f"/p/{STEAMID}/sync/apps", json=body, headers={"Origin": LOCAL})
    return answer.status_code, answer.json()


def test_ticked_apps_sync_alone(profile: WebProfile, tmp_path: Path) -> None:
    """Ticked apps start a run that asks Steam about them alone, skipping what names no app."""
    steam = FakeSteam()
    context = replace(fake_context(tmp_path, steam, MemoryStore()), now=lambda: NOON)
    with TestClient(make_web_app([profile], context), base_url=LOCAL) as client:
        status, _ = sync_apps(client, appids=[620, 0])
        state = settled(client)

    assert status == 202
    assert (state["state"], state["what"], state["code"]) == ("ended", "apps", 0)
    assert steam.items_asked(profile.settings.home_country) == [620]


def test_syncing_a_search_asks_first(client: TestClient) -> None:
    """The apps a filter keeps sync only once asked again, after the question counts them."""
    asked = {"grid": "v_games", "where": "appid = 620"}

    first = sync_apps(client, **asked)
    before = client.get(f"/p/{STEAMID}/sync/progress").json()["state"]
    status, _ = sync_apps(client, **asked, apply=True)

    question = (
        "Sync 1 app, every one the filter keeps? It asks every source the profile uses about"
        " each again."
    )
    assert first == (200, {"apps": 1, "question": question})
    assert before == "idle"
    assert status == 202
    assert settled(client)["what"] == "apps"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"grid": "v_games", "where": "appid = 1"}, "The filter keeps no app."),
        ({"appids": [0]}, "The ticked rows name no app."),
    ],
)
def test_syncing_no_app_starts_nothing(
    client: TestClient, body: dict[str, object], message: str
) -> None:
    """A search or ticked rows that name no app start no run, and say so."""
    assert sync_apps(client, **body) == (200, {"apps": 0, "message": message})
    assert client.get(f"/p/{STEAMID}/sync/progress").json()["state"] == "idle"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({}, 400),
        ({"appids": [620], "grid": "v_games"}, 400),
        ({"grid": "nope"}, 404),
        ({"grid": "v_games", "where": "1; DROP TABLE app"}, 400),
    ],
)
def test_syncing_apps_refuses_a_bad_request(
    client: TestClient, body: dict[str, object], status: int
) -> None:
    """A request naming both or neither, or a grid or filter that can't run, starts nothing."""
    assert sync_apps(client, **body)[0] == status
    assert client.get(f"/p/{STEAMID}/sync/progress").json()["state"] == "idle"


WEB_TOKEN: Final = fake_token(STEAMID, NOON + timedelta(days=1), audience=("web", "mobile"))
"""The signed-in profile's access token."""
LISTS: Final = ["wishlist", "followed", "ignored"]
"""The steps of a sync that fetch the lists a Steam write changes."""


@pytest.fixture(name="steam")
def steam_fixture() -> FakeSteam:
    """
    Fake Steam for an account that wishlisted Portal 2 (620) and follows nothing.

    :return: The fake Steam.
    """
    return FakeSteam(token=WEB_TOKEN, wishlist=[620], followed=[], ignored=[])


@pytest.fixture(name="signed_in")
def signed_in_fixture(
    profile: WebProfile, tmp_path: Path, steam: FakeSteam
) -> Generator[TestClient]:
    """
    Serve a profile that is signed in and has its three lists synced.

    :param profile: The profile.
    :param tmp_path: The data folder.
    :param steam: The fake Steam.
    :yield: A client of the server; what Steam was asked so far is forgotten.
    """
    store = MemoryStore()
    remember(store, STEAMID, SignIn(WEB_TOKEN, renewable=False))
    with serving(profile, tmp_path, store, steam) as client:
        assert sent(client, "sync/run", {"steps": LISTS}).status_code == 202
        state = settled(client)
        assert state["code"] == 0, state
        steam.asked.clear()
        yield client


def test_a_steam_write_asks_first_then_runs(
    signed_in: TestClient, profile: WebProfile, steam: FakeSteam
) -> None:
    """Ticked rows too are previewed before anything is sent; agreed to, a run sends them."""
    asked = {"action": "wishlist remove", "appids": [620, 0]}

    preview = sent(signed_in, "steam", asked)
    untouched = (list(steam.asked), steam.wishlist)
    answer = sent(signed_in, "steam", {**asked, "apply": True})
    state = settled(signed_in)

    assert preview.status_code == 200
    assert preview.json() == {
        "apps": 1,
        "question": (
            "Remove 1 app from the wishlist:\n"
            "  620 Portal 2, rank 1, added 2023-11-14, in Category 1, Category 2\n"
            "Steam forgets each one's rank, date and categories: added back, it comes unranked, "
            "dated that day.\n\nGo ahead?"
        ),
        "appids": [620],
        "out": [],
        "create": False,
        "tag": "",
        "tagid": None,
    }
    assert untouched == ([], [620])
    assert answer.status_code == 202
    assert (state["state"], state["what"], state["code"]) == ("ended", "write", 0)
    assert state["summary"][0] == "Removed 1 app from the wishlist."
    assert "wishlist remove" in [part["name"] for part in state["parts"]]
    assert steam.wishlist == []
    with profile.reader.connect() as connection:
        log = connection.execute(text("SELECT appid, outcome FROM steam_write")).all()
    assert [tuple(row) for row in log] == [(620, "done")]


def test_a_steam_write_ranks_nothing(signed_in: TestClient, steam: FakeSteam) -> None:
    """A ranking is the whole wishlist's order, which no choice of rows or filter gives."""
    asked = {"action": "wishlist rank", "appids": [620], "apply": True}

    answer = sent(signed_in, "steam", asked)

    assert answer.status_code == 400
    assert "a ranking takes the whole wishlist, not chosen apps" in answer.json()["error"]
    assert not steam.asked


def test_a_steam_write_sends_only_what_its_preview_changes(
    signed_in: TestClient, steam: FakeSteam
) -> None:
    """An app the preview called off the wishlist stays on it, if it joined it since the sync."""
    steam.wishlist = [620, 70]

    preview = sent(signed_in, "steam", {"action": "wishlist remove", "appids": [620, 70]}).json()
    agreed = {"action": "wishlist remove", "appids": preview["appids"], "apply": True}
    sent(signed_in, "steam", agreed)
    settled(signed_in)

    assert "At the last sync, 1 app was already off the wishlist." in preview["question"]
    assert preview["appids"] == [620]
    assert steam.wishlist == [70]


def test_app_page_is_read_again_on_the_way_back(client: TestClient) -> None:
    """Back from the Sync page asks for the page again: a kept copy would show the old lists."""
    answer = client.get(f"/p/{STEAMID}/app/620")

    assert answer.headers["cache-control"] == "no-store"


def test_a_steam_write_of_a_search_previews_what_it_would_send(
    signed_in: TestClient, steam: FakeSteam
) -> None:
    """A filter's preview names the apps it kept, for the page to send those and no others."""
    asked = {"action": "ignore", "reason": 2, "grid": "v_games", "where": "appid = 620"}

    preview = sent(signed_in, "steam", asked).json()
    agreed = {"action": "ignore", "reason": 2, "appids": preview["appids"], "apply": True}
    status = sent(signed_in, "steam", agreed).status_code
    state = settled(signed_in)

    assert preview == {
        "apps": 1,
        "question": "Ignore 1 app as owned elsewhere:\n  620 Portal 2\n\nGo ahead?",
        "appids": [620],
        "out": [],
        "create": False,
        "tag": "",
        "tagid": None,
    }
    assert status == 202
    assert state["summary"][0] == "Ignored 1 app as owned elsewhere."
    assert steam.ignored == {620: 2}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"action": "wishlist add", "appids": [620]},
            "Nothing to change: at the last sync, 1 app was already on the wishlist.",
        ),
        ({"action": "follow", "appids": [0]}, "The ticked rows name no app."),
        (
            {"action": "follow", "grid": "v_games", "where": "appid = 1"},
            "The filter keeps no app.",
        ),
    ],
)
def test_a_steam_write_that_changes_nothing_starts_nothing(
    signed_in: TestClient, steam: FakeSteam, body: dict[str, object], message: str
) -> None:
    """With every app in place already, or none chosen, the page says so and asks nothing."""
    answer = sent(signed_in, "steam", body)

    assert (answer.status_code, answer.json()) == (200, {"apps": 0, "message": message})
    assert signed_in.get(f"/p/{STEAMID}/sync/progress").json()["what"] == "sync"
    assert not steam.asked


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"action": "follow"}, 400),
        ({"action": "follow", "appids": [620], "grid": "v_games"}, 400),
        ({"action": "follow", "grid": "nope"}, 404),
        ({"action": "follow", "grid": "v_games", "where": "1; DROP TABLE app"}, 400),
        ({"action": "buy", "appids": [620]}, 400),
        ({"action": "ignore", "reason": 1, "appids": [620]}, 400),
    ],
)
def test_a_steam_write_refuses_a_bad_request(
    client: TestClient, body: dict[str, object], status: int
) -> None:
    """A request that names no apps, no known change or a broken filter starts nothing."""
    assert sent(client, "steam", body).status_code == status
    assert settled(client)["state"] == "idle"


def test_a_steam_write_of_a_list_never_synced_is_refused(client: TestClient) -> None:
    """Before the list's first sync there is nothing to preview, and the page says so."""
    answer = sent(client, "steam", {"action": "unfollow", "appids": [620]})

    assert (answer.status_code, answer.json()) == (
        400,
        {"error": "no sync has fetched the followed apps yet"},
    )


def test_a_steam_write_without_a_sign_in_ends_as_the_command_does(client: TestClient) -> None:
    """A profile that isn't signed in gets the command's error, and nothing is sent."""
    sent(client, "steam", {"action": "follow", "appids": [620], "apply": True})

    state = settled(client)
    assert (state["what"], state["code"]) == ("write", 1)
    assert state["notes"] == ["error: follow needs a sign-in: run steam-manager signin"]


def test_a_steam_write_waits_for_the_sign_in_to_change(tmp_path: Path) -> None:
    """While a sign-out ends the token at Steam, no write starts with it."""
    store, auth = MemoryStore(), Auth(account=STEAMID)
    remember(store, STEAMID, auth.sign_in)
    clients: list[TestClient] = []
    starts: list[httpx2.Response] = []

    def racing(received: Received) -> list[bytes]:
        if "RevokeToken" in received.header.target_job_name and not starts:
            asked = {"action": "follow", "appids": [620], "apply": True}
            starts.append(sent(clients[0], "steam", asked))
        return auth(received)

    with serving(web_profile(tmp_path), tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signout")

    changing = f"{STEAMID}'s sign-in or profile is changing: try again once that ends"
    assert (starts[0].status_code, starts[0].json()) == (409, {"error": changing})


STEAM_CHANGES: Final = {
    ("wishlist add", "0"): "Add to the wishlist",
    ("wishlist remove", "0"): "Remove from the wishlist",
    ("follow", "0"): "Follow",
    ("unfollow", "0"): "Unfollow",
    ("ignore", "0"): "Ignore: not interested",
    ("ignore", "2"): "Ignore: owned elsewhere",
    ("unignore", "0"): "Stop ignoring",
}
"""What each change to the account's lists is called, by its action and reason."""
CATEGORY_CHANGES: Final = [
    ("category add", "", "Put in a wishlist category"),
    ("category remove", "", "Take out of a wishlist category"),
    ("category add", " data-match", "Match a wishlist category to the filter"),
]
"""Each change to a wishlist category: its action, whether it is a match, and its name."""


def test_grid_offers_steam_writes_only_with_appids(client: TestClient) -> None:
    """A grid whose rows are apps has a Steam menu with every change; another has none."""
    page = client.get(f"/p/{STEAMID}/grid/v_games").text

    menu = re.search(r'<details id="steam">(.*?)</details>', page, re.DOTALL)
    assert menu is not None
    reasons = r'<option data-action="([^"]*)" data-reason="(\d)">([^<]*)</option>'
    options = re.findall(reasons, menu[1])
    assert {(action, reason): label for action, reason, label in options} == STEAM_CHANGES
    sorting = r'<option data-action="(category \w+)"( data-match)?>([^<]*)</option>'
    assert re.findall(sorting, menu[1]) == CATEGORY_CHANGES
    # Firefox restores a choice by its value, the last option's of those that share one: after
    # Back, "Put in" would be "Match". Without a value, an option's is its label, its own.
    assert "<option value=" not in menu[1]
    assert '<output id="ticked-steam">' in menu[1]
    assert grid_config(page)["steam"] == f"/p/{STEAMID}/steam"
    assert 'id="steam"' not in client.get(f"/p/{STEAMID}/grid/genre").text


def steam_section(page: str) -> tuple[list[str], list[str]]:
    """
    Read an app page's Steam section.

    :param page: The page.
    :return: What it says of each list, and the label of each change it offers.
    """
    section = re.search(r'<section class="organize" id="steam-app".*?</section>', page, re.DOTALL)
    assert section is not None
    forms = re.findall(
        r'<form data-post="([^"]*)" data-go="([^"]*)" data-arrays="appids">(.*?)</form>',
        section[0],
        re.DOTALL,
    )
    labels = []
    for post, go, body in forms:
        assert (post, go) == (f"/p/{STEAMID}/steam", f"/p/{STEAMID}/sync")
        sent_fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', body))
        assert sent_fields["appids"] == "620"
        if sent_fields["action"].startswith(("category", "tag")):
            continue  # category_section and tag_section read those
        label = STEAM_CHANGES[sent_fields["action"], sent_fields["reason"]]
        assert f">{label}</button>" in body
        labels.append(label)
    said = re.findall(r"<span>((?!Tags you)[^<]*<strong>[^<]*)</strong></span>", section[0])
    return said, labels


def test_app_page_shows_its_steam_state_and_changes(
    signed_in: TestClient, steam: FakeSteam
) -> None:
    """An app's page says which lists it is on, and offers only what would change that."""
    before = steam_section(signed_in.get(f"/p/{STEAMID}/app/620").text)
    steam.followed, steam.ignored, steam.wishlist = [620], {620: 2}, []
    sent(signed_in, "sync/run", {"steps": LISTS, "force": True})
    settled(signed_in)
    after = steam_section(signed_in.get(f"/p/{STEAMID}/app/620").text)

    assert before == (
        ["On the wishlist: <strong>yes", "Followed: <strong>no", "Ignored: <strong>no"],
        [
            "Remove from the wishlist",
            "Follow",
            "Ignore: not interested",
            "Ignore: owned elsewhere",
        ],
    )
    assert after == (
        [
            "On the wishlist: <strong>no",
            "Followed: <strong>yes",
            "Ignored: <strong>owned elsewhere",
        ],
        ["Add to the wishlist", "Unfollow", "Ignore: not interested", "Stop ignoring"],
    )


def test_app_page_before_the_lists_first_sync(client: TestClient) -> None:
    """A list no sync has fetched is told as such, with nothing to change on it."""
    said, labels = steam_section(client.get(f"/p/{STEAMID}/app/620").text)

    assert said == [
        "On the wishlist: <strong>not fetched yet",
        "Followed: <strong>not fetched yet",
        "Ignored: <strong>not fetched yet",
    ]
    assert not labels


def test_the_form_fields_of_an_app_page_start_a_write(
    signed_in: TestClient, steam: FakeSteam
) -> None:
    """A form sends text, such as reason "2": the route reads it as the number."""
    asked = {"action": "ignore", "reason": "2", "appids": [620], "apply": True}

    assert sent(signed_in, "steam", asked).status_code == 202
    settled(signed_in)
    assert steam.ignored == {620: 2}


SORTED: Final = {7: ("Co-op", {620}), 8: ("Later", set[int]())}
"""A wishlist's two categories, by id: each one's name and apps."""


@pytest.fixture(name="sorting")
def sorting_fixture(signed_in: TestClient, steam: FakeSteam) -> TestClient:
    """
    Serve a signed-in profile whose wishlist of four apps has the categories :data:`SORTED`.

    :param signed_in: A client of the server.
    :param steam: The fake Steam.
    :return: The client; what Steam was asked so far is forgotten.
    """
    steam.wishlist = [620, 400, 70, 10]
    steam.categories = {
        each: FakeCategory(name, set(apps)) for each, (name, apps) in SORTED.items()
    }
    sent(signed_in, "sync/run", {"steps": ["wishlist"], "force": True})
    assert settled(signed_in)["code"] == 0
    steam.asked.clear()
    return signed_in


def carried_out(client: TestClient, asked: Mapping[str, object]) -> tuple[str, dict[str, Any]]:
    """
    Send a Steam write as the pages do: for a preview, then again as it was previewed.

    :param client: The client.
    :param asked: The change.
    :return: The preview's question and the run's state once it ended.
    """
    preview = sent(client, "steam", asked).json()
    return preview["question"], gone_ahead(client, asked, preview)


def gone_ahead(
    client: TestClient, asked: Mapping[str, object], preview: Mapping[str, Any]
) -> dict[str, Any]:
    """
    Send a previewed Steam write, as the pages do once the user agrees.

    :param client: The client.
    :param asked: The change.
    :param preview: What the server answered to it.
    :return: The run's state once it ended.
    """
    named = {key: preview[key] for key in ("appids", "out", "create", "tag", "tagid")}
    answer = sent(client, "steam", {**asked, "grid": None, "where": "", **named, "apply": True})
    assert answer.status_code == 202, answer.text
    return settled(client)


def members(steam: FakeSteam) -> dict[str, set[int]]:
    """
    Read what each category holds on the fake Steam.

    :param steam: The fake Steam.
    :return: The apps, by the category's name.
    """
    assert steam.categories is not None
    return {each.name: each.apps for each in steam.categories.values()}


def test_ticked_apps_go_in_a_category_and_out_of_it(sorting: TestClient, steam: FakeSteam) -> None:
    """Either change is previewed, then sent for the apps it would change alone."""
    asked = {"action": "category add", "category": "co-op", "appids": [620, 400, 999]}

    put, state = carried_out(sorting, asked)
    after = members(steam)["Co-op"].copy()
    taken, _ = carried_out(sorting, {**asked, "action": "category remove", "appids": [620, 70]})

    assert put.startswith("Put 1 app in Co-op:\n  400 ")
    assert "At the last sync, 1 app was already in Co-op." in put
    assert "1 app isn't on the wishlist, so no category can hold it." in put
    assert (state["code"], state["summary"][0]) == (0, "Put 1 app in Co-op.")
    assert after == {620, 400}
    assert taken.startswith("Take 1 app out of Co-op:\n  620 Portal 2")
    assert members(steam)["Co-op"] == {400}


def test_a_match_sends_the_apps_previewed(sorting: TestClient, steam: FakeSteam) -> None:
    """Both halves are previewed, and an app put in the category since then stays in it."""
    asked = {
        "action": "category add",
        "match": True,
        "category": "Co-op",
        "grid": "v_wishlist",
        "where": "appid IN (400, 70)",
    }

    preview = sent(sorting, "steam", asked).json()
    members(steam)["Co-op"].add(10)
    _, state = carried_out(sorting, asked)

    assert (preview["apps"], preview["appids"], preview["out"]) == (3, [70, 400], [620])
    assert "Put 2 apps in Co-op:" in preview["question"]
    assert "\nTake 1 app out of Co-op:\n  620 Portal 2" in preview["question"]
    assert preview["question"].endswith("\n\nGo ahead?")
    assert state["summary"][:2] == ["Put 2 apps in Co-op.", "Took 1 app out of Co-op."]
    assert members(steam)["Co-op"] == {400, 70, 10}


@pytest.mark.parametrize(
    ("where", "appids", "out", "left"),
    [
        ("appid IN (620, 400)", [400], [], {620, 400}),
        ("appid = 1", [], [620], set[int]()),
    ],
)
def test_a_match_can_have_one_half(
    sorting: TestClient,
    steam: FakeSteam,
    where: str,
    *,
    appids: list[int],
    out: list[int],
    left: set[int],
) -> None:
    """A filter may only add to the category, or keep no row, which empties it once agreed to."""
    asked = {"action": "category add", "match": True, "category": "Co-op"}
    asked |= {"grid": "v_wishlist", "where": where}

    preview = sent(sorting, "steam", asked).json()
    _, state = carried_out(sorting, asked)

    assert (preview["apps"], preview["appids"], preview["out"]) == (1, appids, out)
    assert state["code"] == 0
    assert members(steam)["Co-op"] == left


def test_a_match_without_a_sign_in_is_named_as_one(client: TestClient) -> None:
    """Its one half can be a removal, which isn't the change the page asked for."""
    asked = {"action": "category add", "match": True, "category": "Co-op", "out": [620]}

    sent(client, "steam", {**asked, "appids": [], "apply": True})

    told = "error: category match needs a sign-in: run steam-manager signin"
    assert settled(client)["notes"] == [told]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"match": True, "category": "Co-op", "appids": [400]},
            "a match takes every row the filter keeps",
        ),
        (
            {"match": True, "category": "Co-op", "grid": "v_wishlist", "apply": True},
            "a match takes every row the filter keeps, then the apps its preview named",
        ),
        ({"category": " ", "appids": [400]}, "a wishlist category needs a name"),
        (
            {"action": "category remove", "category": "Duo", "appids": [620]},
            "no wishlist category is called Duo",
        ),
        ({"action": "follow", "match": True, "grid": "v_wishlist"}, "only a wishlist category"),
        ({"action": "follow", "out": [620], "appids": [400]}, "only a wishlist category"),
        (
            {"category": "Co-op", "out": [620], "appids": [400], "apply": True},
            "only a match takes apps out beside those it puts in",
        ),
    ],
)
def test_sorting_the_wishlist_refuses_a_bad_request(
    sorting: TestClient, steam: FakeSteam, body: dict[str, object], message: str
) -> None:
    """A match of ticked rows or sent unseen, and a name that is blank or unknown, send nothing."""
    answer = sent(sorting, "steam", {"action": "category add", **body})

    assert answer.status_code == 400
    assert message in answer.json()["error"]
    assert not steam.asked


def test_a_match_that_changes_nothing_says_so(sorting: TestClient, steam: FakeSteam) -> None:
    """A category that holds the rows already, or a new one for no row, asks nothing."""
    asked = {"action": "category add", "match": True, "grid": "v_wishlist"}

    same = sent(sorting, "steam", {**asked, "category": "Co-op", "where": "appid = 620"})
    none = sent(sorting, "steam", {**asked, "category": "Duo", "where": "appid = 1"})

    told = "Nothing to change: at the last sync, 1 app was already in Co-op."
    assert (same.status_code, same.json()) == (200, {"apps": 0, "message": told})
    assert (none.status_code, none.json()) == (
        200,
        {"apps": 0, "message": "The filter keeps no app."},
    )
    assert not steam.asked


@pytest.mark.parametrize("match", [False, True])
def test_a_new_name_creates_a_category_once_agreed_to(
    sorting: TestClient, steam: FakeSteam, *, match: bool
) -> None:
    """The preview warns that Steam can't delete it; a write that didn't say so creates none."""
    chosen = {"grid": "v_wishlist", "where": "appid = 400"} if match else {"appids": [400]}
    asked = {"action": "category add", "category": " Duo ", "match": match, **chosen}
    unsaid = {"action": "category add", "category": "Duo", "appids": [400], "apply": True}

    sent(sorting, "steam", unsaid)
    refused, before = settled(sorting), set(members(steam))
    question, state = carried_out(sorting, asked)

    assert refused["code"] == 1
    assert "no wishlist category is called Duo" in " ".join(refused["summary"])
    assert before == {"Co-op", "Later"}
    assert "It creates the category Duo, which Steam can rename but not delete." in question
    assert state["code"] == 0
    assert members(steam)["Duo"] == {400}


def test_a_category_renamed_since_the_preview_isnt_created(
    sorting: TestClient, steam: FakeSteam
) -> None:
    """The preview put the app in a category there was: nobody agreed to a new one, for good."""
    asked = {"action": "category add", "category": "Co-op", "appids": [400]}

    preview = sent(sorting, "steam", asked).json()
    assert steam.categories is not None
    steam.categories[7].name = "Duo"
    _, state = carried_out(sorting, asked)

    assert preview["create"] is False
    assert state["code"] == 1
    assert members(steam) == {"Duo": {620}, "Later": set()}


def test_grid_offers_the_wishlists_categories(sorting: TestClient) -> None:
    """The Steam menu's Name box takes a category, the known ones offered."""
    page = sorting.get(f"/p/{STEAMID}/grid/v_games").text

    assert re.findall(r'<datalist id="categories">(.*?)</datalist>', page) == [
        '<option value="Co-op"></option><option value="Later"></option>'
    ]
    assert '<input name="name" list="categories"' in page


def category_section(page: str) -> tuple[str, list[dict[str, str]]]:
    """
    Read the wishlist's categories in an app page's Steam section.

    :param page: The page.
    :return: What it says of them, and the fields each form sends by itself.
    """
    section = re.search(r'<section class="organize" id="steam-app".*?</section>', page, re.DOTALL)
    assert section is not None
    said = re.search(r"<span>Wishlist categories:(.*?)</span>", section[0])
    forms = re.findall(r'<form data-post="[^"]*/steam".*?</form>', section[0], re.DOTALL)
    fields = [dict(re.findall(r'name="(\w+)" value="([^"]*)"', form)) for form in forms]
    sorts = [each for each in fields if each["action"].startswith("category")]
    return said[1].strip() if said else "", sorts


def test_app_page_shows_the_wishlist_categories_it_is_in(
    sorting: TestClient, steam: FakeSteam
) -> None:
    """Each has a button to take the app out; a box puts it in another, the known ones offered."""
    page = sorting.get(f"/p/{STEAMID}/app/620").text
    none, only_add = category_section(sorting.get(f"/p/{STEAMID}/app/400").text)
    steam.wishlist = [400]
    sent(sorting, "sync/run", {"steps": ["wishlist"], "force": True})
    settled(sorting)
    off = sorting.get(f"/p/{STEAMID}/app/620").text

    taking = {"action": "category remove", "category": "Co-op", "appids": "620"}
    putting = {"action": "category add", "appids": "620"}
    assert category_section(page) == ("", [taking, putting])
    assert 'aria-label="Take it out of Co-op"' in page
    assert '<option value="Later"></option>' in page
    assert (none, only_add) == ("<strong>none</strong>", [{**putting, "appids": "400"}])
    assert "Wishlist categories" not in off


def test_app_page_before_the_categories_first_sync(profile: WebProfile, tmp_path: Path) -> None:
    """A sync without a sign-in brings the wishlist alone: its categories aren't known."""
    steam = FakeSteam(wishlist=[620])
    with serving(profile, tmp_path, MemoryStore(), steam) as client:
        sent(client, "sync/run", {"steps": ["wishlist"]})
        assert settled(client)["code"] == 0
        page = client.get(f"/p/{STEAMID}/app/620").text

    assert category_section(page) == ("<strong>not fetched yet</strong>", [])


def renamed(client: TestClient, steam: FakeSteam, name: str) -> None:
    """
    Give the category Co-op another name on Steam, and sync it.

    :param client: The client.
    :param steam: The fake Steam.
    :param name: The name.
    """
    assert steam.categories is not None
    steam.categories[7].name = name
    sent(client, "sync/run", {"steps": ["wishlist"], "force": True})
    assert settled(client)["code"] == 0
    steam.asked.clear()


UNNAMED: Final = [
    ("", "a category without a name"),
    ("  ", "a category without a name"),
    ("Co\x1b-op", "Co\x1b-op"),
]
"""A name no request can send, as it is blank or holds a control character, and what is shown."""


@pytest.mark.parametrize(("name", "shown"), UNNAMED)
def test_app_page_shows_a_category_no_request_can_name(
    sorting: TestClient, steam: FakeSteam, name: str, shown: str
) -> None:
    """It is told, with no button, and neither the page's box nor a grid's offers it."""
    renamed(sorting, steam, name)

    page = sorting.get(f"/p/{STEAMID}/app/620").text
    grid = sorting.get(f"/p/{STEAMID}/grid/v_wishlist").text

    assert f"<strong>{shown}</strong>" in page
    assert [form["action"] for form in category_section(page)[1]] == ["category add"]
    for each in (page, grid):
        offered = re.findall(r'<datalist id="categories">(.*?)</datalist>', each, re.DOTALL)
        assert offered == ['<option value="Later"></option>']


def test_pages_show_a_category_name_as_text(sorting: TestClient, steam: FakeSteam) -> None:
    """Markup and quotes in a name stay text, and the buttons send the name as it is."""
    name = """<b>"Co" & 'op'</b>"""
    renamed(sorting, steam, name)

    pages = [
        sorting.get(f"/p/{STEAMID}/{path}").text
        for path in ("app/620", "statuses-and-lists", "grid/v_wishlist")
    ]
    named = {
        field["category"] for field in category_section(pages[0])[1] if "category" in field
    } | {form[2]["name"] for form in category_forms(pages[1])}
    _, state = carried_out(
        sorting, {"action": "category remove", "category": name, "appids": [620]}
    )

    assert not [page for page in pages if name in page or "<b>" in page]
    assert {unescape(each) for each in named} == {name, "Later"}
    assert state["summary"][0] == f"Took 1 app out of {name}."


def test_two_categories_of_one_name_are_told_apart_on_the_store(
    sorting: TestClient, steam: FakeSteam
) -> None:
    """Each is listed, but no request can say which it means, so the page says what to do."""
    renamed(sorting, steam, "Later")

    page = sorting.get(f"/p/{STEAMID}/statuses-and-lists").text
    asked = {"action": "category remove", "category": "Later", "appids": [620]}
    answer = sent(sorting, "steam", asked)

    assert counted(page, "categories") == [("Later", "1 app"), ("Later", "0 apps")]
    assert answer.status_code == 400
    assert "2 wishlist categories are called Later" in answer.json()["error"]


@pytest.fixture(name="tagging")
def tagging_fixture(signed_in: TestClient, steam: FakeSteam) -> TestClient:
    """
    Serve a signed-in profile whose page for 620 was read: Puzzle is applied there, Co-op reported.

    :param signed_in: A client of the server.
    :param steam: The fake Steam.
    :return: The client; what Steam was asked so far is forgotten.
    """
    steam.votes = {620: {"Puzzle": "applied", "Co-op": "reported"}}
    sent(signed_in, "sync/run", {"steps": ["lookups"]})
    assert settled(signed_in)["code"] == 0
    sent(signed_in, "sync/apps", {"appids": [620]})
    assert settled(signed_in)["code"] == 0
    steam.asked.clear()
    return signed_in


@pytest.mark.parametrize(
    ("action", "tag", "asks", "does", "left"),
    [
        (
            "tag add",
            "action",
            "Apply the tag Action to 1 app:\n  620 Portal 2\nA tag is a public vote: ",
            "Applied the tag Action to 1 app.",
            {"Puzzle": "applied", "Co-op": "reported", "Action": "applied"},
        ),
        (
            "tag remove",
            "Puzzle",
            "Withdraw the tag Puzzle from 1 app:\n  620 Portal 2\n\nGo ahead?",
            "Withdrew the tag Puzzle from 1 app.",
            {"Co-op": "reported"},
        ),
        (
            "tag report",
            "Puzzle",
            "Report the tag Puzzle as wrong on 1 app:\n  620 Portal 2, which you applied it to\n",
            "Reported the tag Puzzle as wrong on 1 app.",
            {"Puzzle": "reported", "Co-op": "reported"},
        ),
        (
            "tag unreport",
            "Co-op",
            "Take back the report of the tag Co-op on 1 app:\n  620 Portal 2\n\nGo ahead?",
            "Took back the report of the tag Co-op on 1 app.",
            {"Puzzle": "applied"},
        ),
    ],
)
def test_a_tag_is_changed_once_agreed_to(  # each case names all it expects
    tagging: TestClient,
    steam: FakeSteam,
    *,
    action: str,
    tag: str,
    asks: str,
    does: str,
    left: dict[str, str],
) -> None:
    """Each change is previewed, then sent for the apps the preview named."""
    question, state = carried_out(tagging, {"action": action, "tag": tag, "appids": [620]})

    assert question.startswith(asks)
    assert (state["code"], state["summary"][0]) == (0, does)
    assert steam.votes[620] == left


def test_a_filter_of_the_applied_tags_cleans_one_up(
    tagging: TestClient, steam: FakeSteam, profile: WebProfile
) -> None:
    """An app the filter keeps since the preview isn't touched: only those it named are sent."""
    asked = {
        "action": "tag remove",
        "tag": "Puzzle",
        "grid": "v_applied_tags",
        "where": "tag = 'Puzzle'",
    }

    preview = sent(tagging, "steam", asked).json()
    steam.votes[400] = {"Puzzle": "applied"}
    with profile.writer.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO applied_tag VALUES (400, 1664, 'Puzzle', 'applied')"
        )
    state = gone_ahead(tagging, asked, preview)

    assert (preview["apps"], preview["appids"], preview["create"]) == (1, [620], False)
    assert state["code"] == 0
    assert steam.votes == {620: {"Co-op": "reported"}, 400: {"Puzzle": "applied"}}


@pytest.mark.parametrize(
    ("action", "left"),
    [
        ("tag add", {"puzzle": "reported", "Puzzle": "applied"}),
        ("tag report", {"puzzle": "reported", "Puzzle": "reported"}),
        ("tag unreport", {"puzzle": "reported"}),
    ],
)
def test_a_run_goes_by_the_tag_its_preview_named(
    tagging: TestClient, steam: FakeSteam, action: str, left: dict[str, str]
) -> None:
    """A namesake of the user's own, found while the run reads the pages, gets no vote."""
    steam.tags["puzzle"] = 900_001
    steam.votes[400] = {"puzzle": "reported"}

    question, state = carried_out(tagging, {"action": action, "tag": "puzzle", "appids": [400]})

    assert "the tag Puzzle" in question
    assert (state["code"], steam.votes[400]) == (0, left)


def test_a_tag_that_shares_its_name_is_withdrawn_from_the_apps_page(
    tagging: TestClient, steam: FakeSteam, profile: WebProfile
) -> None:
    """In some languages two tags share a name: the button says which by its number."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql("UPDATE tag SET name = 'Puzzle' WHERE name = 'Action'")
    page = tagging.get(f"/p/{STEAMID}/app/620").text
    (withdrawing,) = (form for form in tag_section(page)[1] if form["action"] == "tag remove")

    typed = sent(tagging, "steam", {"action": "tag remove", "tag": "Puzzle", "appids": [620]})
    _, state = carried_out(tagging, {**withdrawing, "appids": [620]})

    assert "2 tags are called Puzzle" in typed.json()["error"]
    assert state["code"] == 0
    assert steam.votes[620] == {"Co-op": "reported"}


def test_a_tag_steam_doesnt_list_is_applied_once_agreed_to(
    tagging: TestClient, steam: FakeSteam
) -> None:
    """The preview warns that everyone may see it; a write that didn't say so sends nothing."""
    asked = {"action": "tag add", "tag": " Puzle ", "appids": [620]}

    sent(tagging, "steam", {**asked, "apply": True})
    refused, before = settled(tagging), dict(steam.votes[620])
    question, state = carried_out(tagging, asked)

    assert refused["code"] == 1
    assert "Steam lists no tag called Puzle" in " ".join(refused["summary"])
    assert "Puzle" not in before
    assert "Steam lists no tag called Puzle: this may add it for everyone to see." in question
    assert state["code"] == 0
    assert steam.votes[620]["Puzle"] == "applied"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"tag": " "}, "a tag needs a name"),
        ({}, "a tag needs a name"),
        ({"action": "tag remove", "tag": "Puzle"}, "Steam lists no tag called Puzle"),
        ({"action": "tag report", "tag": "Puzle"}, "Steam lists no tag called Puzle"),
        ({"action": "tag unreport", "tag": "Puzle"}, "Steam lists no tag called Puzle"),
        ({"tag": "Puzzle", "match": True}, "only a wishlist category matches a filter"),
    ],
)
def test_tagging_refuses_a_bad_request(
    tagging: TestClient, steam: FakeSteam, body: dict[str, object], message: str
) -> None:
    """A name that is blank or unknown, and a match, send nothing."""
    answer = sent(tagging, "steam", {"action": "tag add", "appids": [620], **body})

    assert answer.status_code == 400
    assert message in answer.json()["error"]
    assert not steam.asked


def test_tagging_before_the_lookups_says_what_is_missing(
    signed_in: TestClient, steam: FakeSteam
) -> None:
    """No name can be told from a mistyped one before Steam's tags are known."""
    answer = sent(signed_in, "steam", {"action": "tag add", "tag": "Puzzle", "appids": [620]})

    assert answer.status_code == 400
    assert "no sync has fetched Steam's tags yet" in answer.json()["error"]
    assert not steam.asked


def test_grid_offers_the_tags(tagging: TestClient) -> None:
    """The Steam menu's four changes to tags take a name, the known ones offered."""
    page = tagging.get(f"/p/{STEAMID}/grid/v_applied_tags").text

    changes = re.findall(r'<option data-action="(tag \w+)">([^<]*)</option>', page)
    assert changes == [
        ("tag add", "Apply a tag"),
        ("tag remove", "Withdraw a tag"),
        ("tag report", "Report a tag as wrong"),
        ("tag unreport", "Take back the report of a tag"),
    ]
    offered = re.findall(r'<datalist id="tags">(.*?)</datalist>', page)
    assert len(offered) == 1
    assert '<option value="Puzzle"></option>' in offered[0]


def tag_section(page: str) -> tuple[list[str], list[dict[str, str]]]:
    """
    Read the user's tags in an app page's Steam section.

    :param page: The page.
    :return: What it says of those applied and those reported, and the fields each form sends by
        itself.
    """
    section = re.search(r'<section class="organize" id="steam-app".*?</section>', page, re.DOTALL)
    assert section is not None
    said = re.findall(r"<span>(Tags you [^<]*)(?:<strong>([^<]*)</strong>)?</span>", section[0])
    forms = re.findall(r'<form data-post="[^"]*/steam".*?</form>', section[0], re.DOTALL)
    fields = [dict(re.findall(r'name="(\w+)" value="([^"]*)"', form)) for form in forms]
    return ["".join(each) for each in said], [
        each for each in fields if each["action"].startswith("tag")
    ]


def test_app_page_shows_the_tags_the_user_applied_and_reported(tagging: TestClient) -> None:
    """Each has a button to take it back, and two boxes apply another and report one."""
    page = tagging.get(f"/p/{STEAMID}/app/620").text

    assert tag_section(page) == (
        ["Tags you applied:", "Tags you reported:"],
        [
            {"action": "tag remove", "tag": "Puzzle", "tagid": "1664", "appids": "620"},
            {"action": "tag add", "appids": "620"},
            {"action": "tag unreport", "tag": "Co-op", "tagid": "1685", "appids": "620"},
            {"action": "tag report", "appids": "620"},
        ],
    )
    assert 'aria-label="Withdraw Puzzle"' in page
    assert 'aria-label="Take back the report of Co-op"' in page
    shown = re.findall(r'<datalist id="app-tags">(.*?)</datalist>', page)
    assert len(shown) == 1
    assert '<option value="Puzzle"></option>' in shown[0]
    assert "Co-op" not in shown[0]  # reported already


def test_app_page_of_an_app_never_read_for_tags(signed_in: TestClient) -> None:
    """It doesn't say that there are none, and both boxes work all the same."""
    page = signed_in.get(f"/p/{STEAMID}/app/620").text

    assert tag_section(page) == (
        ["Tags you applied: not read yet", "Tags you reported: not read yet"],
        [{"action": "tag add", "appids": "620"}, {"action": "tag report", "appids": "620"}],
    )


def test_app_page_of_an_app_without_tags_of_the_users(
    tagging: TestClient, steam: FakeSteam
) -> None:
    """Once its page was read, the app is said to have none."""
    steam.votes.clear()
    sent(tagging, "sync/apps", {"appids": [620]})
    settled(tagging)

    said, _ = tag_section(tagging.get(f"/p/{STEAMID}/app/620").text)

    assert said == ["Tags you applied: none", "Tags you reported: none"]


def test_pages_show_a_tags_name_as_text(tagging: TestClient, steam: FakeSteam) -> None:
    """Markup and quotes in a name stay text, and the buttons send the name as it is."""
    name = """<b>"Puz" & 'zle'</b>"""
    steam.tags[name] = 900_001
    steam.votes = {620: {name: "applied"}}
    sent(tagging, "sync/apps", {"appids": [620]})
    assert settled(tagging)["code"] == 0

    app, grid = (
        tagging.get(f"/p/{STEAMID}/{path}").text for path in ("app/620", "grid/v_applied_tags")
    )
    sends = [unescape(form["tag"]) for form in tag_section(app)[1] if "tag" in form]
    _, state = carried_out(tagging, {"action": "tag remove", "tag": name, "appids": [620]})

    assert not [page for page in (app, grid) if name in page or "<b>" in page]
    assert sends == [name]
    assert state["summary"][0] == f"Withdrew the tag {name} from 1 app."


def category_forms(page: str) -> list[tuple[str, str, dict[str, str], str]]:
    """
    Read the forms that change the wishlist's categories on the Statuses and lists page.

    :param page: The page.
    :return: Each form's route, the page it opens, the fields it sends and its button's name.
    """
    section = re.search(r'<section id="categories">.*?</section>', page, re.DOTALL)
    assert section is not None
    forms = re.findall(
        r'<form data-post="([^"]*)" data-go="([^"]*)">(.*?)</form>', section[0], re.DOTALL
    )
    return [
        (
            post.removeprefix(f"/p/{STEAMID}/"),
            go.removeprefix(f"/p/{STEAMID}/"),
            dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', body)),
            button[1] if (button := re.search(r'<button[^>]*aria-label="([^"]*)"', body)) else "",
        )
        for post, go, body in forms
    ]


def test_statuses_and_lists_page_lists_the_wishlist_categories(
    sorting: TestClient, steam: FakeSteam
) -> None:
    """Each shows its count of apps, with forms to rename it and to switch its notifications."""
    assert steam.categories is not None
    steam.categories[8].notifies = True
    sent(sorting, "sync/run", {"steps": ["wishlist"], "force": True})
    settled(sorting)

    answer = sorting.get(f"/p/{STEAMID}/statuses-and-lists")

    assert answer.headers["cache-control"] == "no-store"
    assert counted(answer.text, "categories") == [("Co-op", "1 app"), ("Later", "0 apps")]
    assert category_forms(answer.text) == [
        ("categories/rename", "sync", {"name": "Co-op"}, "Rename Co-op"),
        (
            "categories/notify",
            "sync",
            {"name": "Co-op", "on": "true"},
            "Turn notifications on for Co-op",
        ),
        ("categories/rename", "sync", {"name": "Later"}, "Rename Later"),
        (
            "categories/notify",
            "sync",
            {"name": "Later", "on": "false"},
            "Turn notifications off for Later",
        ),
    ]


def test_statuses_and_lists_page_before_the_categories_first_sync(client: TestClient) -> None:
    """Until a signed-in sync brings them, the page says so instead of listing none."""
    page = client.get(f"/p/{STEAMID}/statuses-and-lists").text

    assert "Not fetched yet: a signed-in sync brings them." in page
    assert not category_forms(page)


def test_statuses_and_lists_page_of_a_wishlist_without_categories(
    sorting: TestClient, steam: FakeSteam
) -> None:
    """Fetched and found to be none isn't the same as not fetched."""
    steam.categories = {}
    sent(sorting, "sync/run", {"steps": ["wishlist"], "force": True})
    settled(sorting)

    page = sorting.get(f"/p/{STEAMID}/statuses-and-lists").text

    assert re.search(r'<section id="categories">.*?<li>none</li>', page, re.DOTALL)


@pytest.mark.parametrize(("name", "shown"), UNNAMED)
def test_statuses_and_lists_page_shows_a_category_no_request_can_name(
    sorting: TestClient, steam: FakeSteam, name: str, shown: str
) -> None:
    """It has its count alone, with no button."""
    renamed(sorting, steam, name)

    page = sorting.get(f"/p/{STEAMID}/statuses-and-lists").text

    assert counted(page, "categories") == [(shown, "1 app"), ("Later", "0 apps")]
    assert {form[2]["name"] for form in category_forms(page)} == {"Later"}


@pytest.mark.parametrize(
    ("route", "asked", "question", "done", "left"),
    [
        (
            "rename",
            {"new": " Duo "},
            "Rename the wishlist category Co-op to Duo.\n\nGo ahead?",
            "Renamed the wishlist category Co-op to Duo.",
            ("Duo", False),
        ),
        (
            "notify",
            {"on": "true"},
            "Turn the notifications of the wishlist category Co-op on.\n\nGo ahead?",
            "Turned the notifications of the wishlist category Co-op on.",
            ("Co-op", True),
        ),
    ],
)
def test_a_category_changes_once_agreed_to(
    sorting: TestClient,
    steam: FakeSteam,
    *,
    route: str,
    asked: dict[str, object],
    question: str,
    done: str,
    left: tuple[str, bool],
) -> None:
    """Either change is asked about first, then a run sends it and fetches the wishlist."""
    body = {"name": "co-op", **asked}

    preview = sent(sorting, f"categories/{route}", body)
    untouched = list(steam.asked)
    answer = sent(sorting, f"categories/{route}", {**body, "apply": True})
    state = settled(sorting)

    assert (preview.status_code, preview.json()) == (200, {"question": question})
    assert not untouched
    assert answer.status_code == 202
    assert (state["what"], state["code"], state["summary"][0]) == ("category", 0, done)
    assert steam.categories is not None
    assert (steam.categories[7].name, steam.categories[7].notifies) == left


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize(
    ("route", "body", "message"),
    [
        ("rename", {"name": "Co-op", "new": "Co-op"}, "it was already called Co-op."),
        ("notify", {"name": "Co-op", "on": "false"}, "its notifications were already off."),
    ],
)
def test_a_category_so_already_starts_nothing(
    sorting: TestClient,
    steam: FakeSteam,
    route: str,
    body: dict[str, object],
    message: str,
    *,
    apply: bool,
) -> None:
    """A change that changes nothing says so."""
    answer = sent(sorting, f"categories/{route}", {**body, "apply": apply})

    told = f"Nothing to change: at the last sync, {message}"
    assert (answer.status_code, answer.json()) == (200, {"apps": 0, "message": told})
    assert not steam.asked


@pytest.mark.parametrize(
    ("route", "body", "message"),
    [
        ("rename", {"name": "Duo", "new": "Trio"}, "no wishlist category is called Duo"),
        ("rename", {"name": "Co-op", "new": "later"}, "a category called Later already"),
        ("rename", {"name": "Co-op", "new": " "}, "a wishlist category needs a name"),
        ("notify", {"name": "Duo", "on": "true"}, "no wishlist category is called Duo"),
    ],
)
def test_a_category_change_refuses_a_bad_request(
    sorting: TestClient, steam: FakeSteam, route: str, body: dict[str, object], message: str
) -> None:
    """An unknown category, and a name that is blank or another's, start nothing."""
    answer = sent(sorting, f"categories/{route}", body)

    assert answer.status_code == 400
    assert message in answer.json()["error"]
    assert not steam.asked


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("categories/rename", {"name": "Co-op", "new": "Duo"}),
        ("categories/notify", {"name": "Co-op", "on": "true"}),
        ("steam", {"action": "category add", "category": "Co-op", "appids": [620]}),
    ],
)
def test_a_category_change_waits_for_the_run_going_on(
    profile: WebProfile, tmp_path: Path, route: str, body: dict[str, object]
) -> None:
    """While a sync runs, a change is refused before its preview, which a start couldn't follow."""
    with syncing(profile, tmp_path) as client:
        answer = sent(client, route, body)

    assert answer.status_code == 409
    assert "already running" in answer.json()["error"]


def test_sorting_before_the_categories_first_sync_says_what_is_missing(
    profile: WebProfile, tmp_path: Path
) -> None:
    """A sync without a sign-in brings the wishlist alone, so a grid can't tell what is in one."""
    steam = FakeSteam(wishlist=[620])
    with serving(profile, tmp_path, MemoryStore(), steam) as client:
        sent(client, "sync/run", {"steps": ["wishlist"]})
        assert settled(client)["code"] == 0
        answer = sent(
            client,
            "steam",
            {"action": "category add", "category": "Co-op", "match": True, "grid": "v_wishlist"},
        )

    told = "no signed-in sync has fetched the wishlist's categories yet"
    assert (answer.status_code, answer.json()) == (400, {"error": told})


CHANGES: Final = [("rename", {"new": "Duo"}), ("notify", {"on": "true"})]
"""What each route that changes a category takes, besides its name."""


@pytest.mark.parametrize(("route", "body"), CHANGES)
def test_a_category_change_of_an_unknown_profile_is_404(
    client: TestClient, route: str, body: dict[str, object]
) -> None:
    """As every other route of a profile the server doesn't have."""
    answer = client.post(
        f"/p/{STEAMID + 1}/categories/{route}",
        json={"name": "Co-op", **body},
        headers={"Origin": LOCAL},
    )

    assert answer.status_code == 404


@pytest.mark.parametrize(("route", "body"), CHANGES)
def test_a_category_change_before_the_first_sync_says_what_is_missing(
    client: TestClient, route: str, body: dict[str, object]
) -> None:
    """The categories aren't known, which isn't the same as there being none of that name."""
    answer = sent(client, f"categories/{route}", {"name": "Co-op", **body})

    told = "no signed-in sync has fetched the wishlist's categories yet"
    assert (answer.status_code, answer.json()) == (400, {"error": told})


RANKED: Final = {620: 1, 400: 2, 70: 4}
"""A wishlist to rank: Steam's numbers skip 3, so app 70 is third."""


@pytest.fixture(name="ranking")
def ranking_fixture(signed_in: TestClient, steam: FakeSteam) -> TestClient:
    """
    Serve a signed-in profile whose wishlist is :data:`RANKED`.

    :param signed_in: A client of the server.
    :param steam: The fake Steam.
    :return: The client; what Steam was asked so far is forgotten.
    """
    steam.wishlist = RANKED
    sent(signed_in, "sync/run", {"steps": ["wishlist"], "force": True})
    assert settled(signed_in)["code"] == 0
    steam.asked.clear()
    return signed_in


def ranks_shown(page: str) -> list[tuple[str, str, str]]:
    """
    Read the Ranking page's table.

    :param page: The page.
    :return: Each app's new rank, its rank now and its appid, in order.
    """
    link = rf'<a href="/p/{STEAMID}/app/\d+">(\d+)</a>'
    return re.findall(rf"<tr><td>(\d+)</td><td>(\d+)</td><td>{link}</td>", page)


def ranking_form(page: str) -> dict[str, object] | None:
    """
    Read what the Ranking page's *Send to Steam* sends, as its script does.

    :param page: The page.
    :return: The fields, the apps as a list of numbers, or ``None`` without the button.
    """
    opening = (
        rf'<form data-post="/p/{STEAMID}/ranking" data-go="/p/{STEAMID}/sync"'
        r' data-arrays="appids" data-preview="query">(.*?)</form>'
    )
    if (form := re.search(opening, page, re.DOTALL)) is None:
        return None
    fields = re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', form[1])
    body: dict[str, object] = {name: unescape(value) for name, value in fields}
    body["appids"] = [int(value) for name, value in fields if name == "appids"]
    return body


def test_ranking_page_shows_every_new_rank_then_sends_them(
    ranking: TestClient, profile: WebProfile, steam: FakeSteam
) -> None:
    """The page is the preview: every app with both ranks, and a button that sends that order."""
    address = f"/p/{STEAMID}/ranking"

    page = ranking.get(address, params={"order": "appid, '<'", "keep": "2"}).text
    form = ranking_form(page)

    assert ranks_shown(page) == [("1", "3", "70"), ("2", "2", "400"), ("3", "1", "620")]
    assert "2 of 3 apps change rank." in page
    assert form == {"order": "appid, '<'", "keep": "2", "appids": [70, 400, 620]}
    assert not steam.asked

    answer = sent(ranking, "ranking", form)
    state = settled(ranking)

    assert answer.status_code == 202
    assert (state["what"], state["code"], state["summary"][0]) == ("write", 0, "Ranked 2 apps.")
    assert steam.wishlist == {70: 1, 400: 2, 620: 3}
    kept = Ranking(by="appid, '<'", keep="2")
    assert read_settings(profile.folder).ranking == kept
    again = ranking.get(address)
    assert 'name="order" value="appid, &#39;&lt;&#39;"' in again.text
    assert 'name="keep" value="2"' in again.text
    assert "Nothing to change: at the last sync, the wishlist was in this order" in again.text
    assert ranking_form(again.text) is None
    assert again.headers["cache-control"] == "no-store"


def test_a_ranking_preset_opens_previewed(ranking: TestClient, profile: WebProfile) -> None:
    """A saved ranking opens previewed; without one, the page opens with the last one sent."""
    last = Ranking(by="name DESC")
    save_settings(
        profile.folder, read_settings(profile.folder).model_copy(update={"ranking": last})
    )
    preset = {"by": "appid", "keep": "2"}
    asked = {"kind": "ranking", "report": "v_wishlist", "name": "By id", "preset": preset}

    answer = sent(ranking, "presets/save", asked)

    assert answer.json() == {"go": f"/p/{STEAMID}/ranking?preset=By+id"}
    page = ranking.get(f"/p/{STEAMID}/ranking", params={"preset": "by id"}).text
    assert ranks_shown(page) == [("1", "3", "70"), ("2", "2", "400"), ("3", "1", "620")]
    assert "Preset: By id</summary>" in page
    edited = ranking.get(f"/p/{STEAMID}/ranking", params={"preset": "By id", "keep": ""}).text
    assert "Preset: By id (changed)</summary>" in edited
    plain = ranking.get(f"/p/{STEAMID}/ranking").text
    assert 'name="order" value="name DESC"' in plain
    assert "<summary>Preset</summary>" in plain
    assert read_settings(profile.folder).ranking == last


def test_a_ranking_whose_preset_is_gone_previews_the_rest_of_its_address(
    ranking: TestClient,
) -> None:
    """A ranking preset gone answers 404, previews the order its address gives, and says so."""
    answer = ranking.get(f"/p/{STEAMID}/ranking", params={"preset": "Gone", "order": "appid"})

    assert answer.status_code == 404
    assert ranks_shown(answer.text) == [("1", "3", "70"), ("2", "2", "400"), ("3", "1", "620")]
    assert "v_wishlist has no preset &#39;Gone&#39;" in answer.text
    assert "<summary>Preset</summary>" in answer.text


def test_a_ranking_sent_from_a_preset_is_the_last(
    ranking: TestClient, profile: WebProfile
) -> None:
    """Sent to Steam, a preset's ranking becomes the last one sent; the preset stays."""
    kept = Ranking(by="appid", keep="2")
    asked = {"kind": "ranking", "report": "v_wishlist", "name": "By id", "preset": dict(kept)}
    sent(ranking, "presets/save", asked)

    form = ranking_form(ranking.get(f"/p/{STEAMID}/ranking", params={"preset": "By id"}).text)
    assert form is not None
    sent(ranking, "ranking", form)
    assert settled(ranking)["code"] == 0

    settings = read_settings(profile.folder)
    assert settings.ranking == kept
    assert settings.ranking_presets == {"v_wishlist": {"By id": kept}}


def test_a_ranking_sent_is_the_one_shown(ranking: TestClient, steam: FakeSteam) -> None:
    """A sync that ends after the page was drawn can't change what is sent."""
    form = ranking_form(ranking.get(f"/p/{STEAMID}/ranking?order=appid").text)
    steam.wishlist = {620: 1, 70: 2, 10: 3}

    sent(ranking, "sync/run", {"steps": ["wishlist"], "force": True})
    settled(ranking)
    sent(ranking, "ranking", form)
    settled(ranking)

    assert steam.wishlist == {70: 1, 620: 2, 10: 3}


def test_ranking_page_undoes_the_last_ranking(
    ranking: TestClient, profile: WebProfile, steam: FakeSteam
) -> None:
    """Once the log holds a ranking, the page offers the order before it, previewed like any."""
    address = f"/p/{STEAMID}/ranking"
    assert "undo=1" not in ranking.get(address).text
    sent(ranking, "ranking", ranking_form(ranking.get(f"{address}?order=appid").text))
    settled(ranking)
    kept = read_settings(profile.folder).ranking

    assert (
        f'<a href="{address}?undo=1">Put back the order from before ' in ranking.get(address).text
    )
    page = ranking.get(f"{address}?undo=1").text
    form = ranking_form(page)

    assert ranks_shown(page) == [("1", "3", "620"), ("2", "2", "400"), ("3", "1", "70")]
    assert form == {"appids": [620, 400, 70]}
    assert 'value="save-as"' not in page
    assert 'value="save-as"' in ranking.get(f"{address}?order=appid").text
    sent(ranking, "ranking", form)
    settled(ranking)
    assert steam.wishlist == {620: 1, 400: 2, 70: 3}
    assert read_settings(profile.folder).ranking == kept


def test_a_ranking_the_profile_cant_keep_isnt_sent(
    ranking: TestClient, profile: WebProfile, steam: FakeSteam
) -> None:
    """Settings broken by hand since the preview end the run with why, before Steam is asked."""
    form = ranking_form(ranking.get(f"/p/{STEAMID}/ranking?order=appid").text)
    (profile.folder / "settings.json").write_bytes(b"{")

    assert sent(ranking, "ranking", form).status_code == 202
    state = settled(ranking)

    assert (state["what"], state["code"]) == ("write", 1)
    assert "settings.json" in cast("list[str]", state["notes"])[0]
    assert not steam.asked


def test_a_ranking_refused_while_the_sign_in_changes_isnt_kept(tmp_path: Path) -> None:
    """The profile keeps a ranking only once its run starts, not one a 409 turned away."""
    store, auth = MemoryStore(), Auth(account=STEAMID)
    remember(store, STEAMID, auth.sign_in)
    clients: list[TestClient] = []
    starts: list[int] = []

    def racing(received: Received) -> list[bytes]:
        if "RevokeToken" in received.header.target_job_name and not starts:
            asked = {"order": "appid", "keep": "", "appids": [620]}
            starts.append(sent(clients[0], "ranking", asked).status_code)
        return auth(received)

    profile = web_profile(tmp_path)
    with serving(profile, tmp_path, store, FakeSteam(auth=racing)) as client:
        clients.append(client)
        sent(client, "signout")

    assert starts == [409]
    assert read_settings(profile.folder).ranking is None


@pytest.mark.parametrize("page", ["ranking", "grid/v_games"])
def test_a_page_over_broken_settings_says_why(
    client: TestClient, profile: WebProfile, page: str
) -> None:
    """A settings file broken by hand is named with its problem, not answered with a bare 500."""
    path = profile.folder / SETTINGS_FILE
    path.write_bytes(b"{not json")

    answer = client.get(f"/p/{STEAMID}/{page}")

    assert answer.status_code == 400
    assert str(path) in answer.json()["error"]


def test_columns_that_cant_be_saved_say_why(
    client: TestClient, profile: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A settings file another program holds is named, as the settings form names it."""

    def refuse(**_named: object) -> NoReturn:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("steam_manager.profiles.tempfile.mkstemp", refuse)
    url = f"/p/{STEAMID}/columns/v_games"

    answer = client.put(url, json={"columns": ["name"]}, headers={"Origin": LOCAL})

    failed = f"can't save {profile.folder / SETTINGS_FILE}: Permission denied"
    assert (answer.status_code, answer.json()) == (400, {"error": failed})


@pytest.mark.parametrize(
    ("query", "why"),
    [
        ("order=%22nope%22", "no such column"),
        ("order=", "the order is empty"),
        ("order=appid&keep=9-1", "isn&#39;t a range of ranks"),
        ("undo=1", "the write log holds no ranking to undo"),
    ],
)
def test_ranking_page_says_what_it_cant_work_out(
    ranking: TestClient, query: str, why: str
) -> None:
    """What gives no order is refused on the page, whose form keeps what was typed."""
    answer = ranking.get(f"/p/{STEAMID}/ranking?{query}")

    assert answer.status_code == 400
    assert '<p class="refusal">' in answer.text
    assert why in answer.text
    assert ranking_form(answer.text) is None
    assert ranks_shown(answer.text) == []
    assert 'value="save-as"' not in answer.text


def test_ranking_page_without_a_ranking_asks_for_one(ranking: TestClient) -> None:
    """Before the first ranking the form is empty, and nothing is previewed or refused."""
    answer = ranking.get(f"/p/{STEAMID}/ranking")

    assert answer.status_code == 200
    assert 'name="order" value=""' in answer.text
    assert 'class="refusal"' not in answer.text
    assert ranks_shown(answer.text) == []


def test_ranking_page_links_to_the_sync_it_needs(signed_in: TestClient, steam: FakeSteam) -> None:
    """With no app on the wishlist there is nothing to rank until a sync brings one."""
    steam.wishlist = []
    sent(signed_in, "sync/run", {"steps": ["wishlist"], "force": True})
    settled(signed_in)

    answer = signed_in.get(f"/p/{STEAMID}/ranking?order=name")

    assert answer.status_code == 400
    assert "there is no wishlist to rank yet" in answer.text
    assert f'<a href="/p/{STEAMID}/sync">Sync the wishlist</a>' in answer.text


def test_a_ranking_waits_for_the_run_going_on(profile: WebProfile, tmp_path: Path) -> None:
    """While a sync runs, a ranking is refused before anything is kept."""
    with syncing(profile, tmp_path) as client:
        answer = sent(client, "ranking", {"order": "appid", "keep": "", "appids": [620]})

    assert answer.status_code == 409
    assert "already running" in answer.json()["error"]
    assert read_settings(profile.folder).ranking is None


def test_only_the_wishlists_grid_links_to_its_ranking(client: TestClient) -> None:
    """The link carries the order the grid applied; without one, the page has the profile's."""
    ordered = client.get(f"/p/{STEAMID}/grid/v_wishlist?order=name+DESC").text

    assert f'<a href="/p/{STEAMID}/ranking?order=name+DESC">Rank</a>' in ordered
    plain = client.get(f"/p/{STEAMID}/grid/v_wishlist").text
    assert f'<a href="/p/{STEAMID}/ranking">Rank</a>' in plain
    assert "/ranking" not in client.get(f"/p/{STEAMID}/grid/v_games?order=name").text
