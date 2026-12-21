"""Tests for the Chart page: a grid's rows drawn as a bar chart, a histogram, a line or points."""

import html
import json
import re
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.profiles import SETTINGS_FILE
from tests.steam_manager.web.conftest import STEAMID, sent

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

    from steam_manager.web.common import WebProfile

_CONFIG: Final = re.compile(
    r'<script type="application/json" id="chart-config">(.*?)</script>', re.DOTALL
)
"""Where a Chart page passes its figures to its script."""
_REFUSAL: Final = re.compile(r'<p class="refusal">(.*?)</p>', re.DOTALL)
"""Where a Chart page says why it draws nothing."""
_CAPTION: Final = re.compile(r"<figcaption>(.*?)</figcaption>", re.DOTALL)
"""What a Chart page says under its chart."""
CHART: Final = f"/p/{STEAMID}/chart/v_games"
"""The Chart page of the games report."""


def chart_config(page: str) -> dict[str, object]:
    """
    Read the figures a Chart page passes to its script.

    :param page: The page's HTML.
    :return: The figures.
    """
    found = _CONFIG.search(page)
    assert found is not None
    config: dict[str, object] = json.loads(found.group(1))
    return config


def found_text(pattern: re.Pattern[str], page: str) -> str:
    """
    Read an element's text from a page, its markup decoded.

    :param pattern: The element, its text as the first group.
    :param page: The page's HTML.
    :return: The text.
    """
    found = pattern.search(page)
    assert found is not None
    return html.unescape(found.group(1).strip())


def test_chart_page_without_a_kind_shows_the_form(client: TestClient) -> None:
    """Without a kind, the page offers every column and keeps the filter, and draws nothing."""
    answer = client.get(CHART, params={"where": "appid > 0"})

    assert answer.status_code == 200
    assert '<option value="wilson_score">wilson_score</option>' in answer.text
    assert ">appid &gt; 0</textarea>" in answer.text
    assert chart_config(answer.text)["labels"] == []
    assert "<summary>Data</summary>" not in answer.text


def test_chart_page_loads_chartjs(client: TestClient) -> None:
    """The page loads Chart.js, then its own script as a module; both are served."""
    page = client.get(CHART).text

    assert page.index("/static/vendor/chartjs/chart.umd.min.js") < page.index("/static/charts.js")
    assert '<script type="module" src="/static/charts.js"></script>' in page
    assert client.get("/static/vendor/chartjs/chart.umd.min.js").status_code == 200
    assert client.get("/static/charts.js").status_code == 200


def test_chart_page_draws_a_bar_chart(client: TestClient) -> None:
    """A bar chart's figures reach the script and the Data table, and the canvas names them."""
    answer = client.get(CHART, params={"kind": "bar", "x": "name", "where": "appid = 620"})

    config = chart_config(answer.text)
    assert answer.status_code == 200
    assert (config["kind"], config["labels"], config["values"]) == ("bar", ["Portal 2"], [1])
    assert "<td>Portal 2</td><td>1</td>" in answer.text
    assert 'aria-label="Bar chart: count of rows by name"' in answer.text
    assert found_text(_CAPTION, answer.text) == "1 row"


def test_chart_caption_says_what_was_left_out(client: TestClient) -> None:
    """A row with no number to place is counted under the chart."""
    asked = {"kind": "histogram", "x": "itad_best_cut", "where": "appid = 620"}
    page = client.get(CHART, params=asked).text

    assert found_text(_CAPTION, page) == "1 row; 1 left out: no number in itad_best_cut"


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"kind": "histogram", "x": "name"}, "name isn't a number column: a histogram needs one"),
        (
            {"kind": "pie", "x": "name"},
            "the kind takes bar, histogram, line or scatter, not 'pie'",
        ),
        ({"kind": "bar", "x": "name", "where": "nope = 1"}, "no such column: nope"),
    ],
)
def test_chart_page_shows_a_refusal(
    client: TestClient, params: dict[str, str], message: str
) -> None:
    """A chart the grid can't draw is refused on the page, which then draws nothing."""
    answer = client.get(CHART, params=params)

    assert answer.status_code == 400
    assert message in found_text(_REFUSAL, answer.text)
    assert chart_config(answer.text)["labels"] == []
    assert "<summary>Data</summary>" not in answer.text


def test_chart_page_of_an_unknown_grid_is_404(client: TestClient) -> None:
    """A Chart page of no table or report, or of no profile, is not found."""
    assert client.get(f"/p/{STEAMID}/chart/nope").status_code == 404
    assert client.get("/p/1/chart/v_games").status_code == 404


@pytest.mark.parametrize(
    ("params", "caption"),
    [
        ({"kind": "bar", "x": "label"}, "60 rows; the 50 largest bars; 10 more not shown"),
        ({"kind": "bar", "x": "n"}, "60 rows; the first 50 values; 10 more not shown"),
        ({"kind": "line", "x": "day"}, "60 rows; 10 left out: no date in day"),
        (
            {"kind": "bar", "x": "label", "measure": "avg", "y": "m"},
            "60 rows; 5 left out: no number in m; the 50 largest bars; 10 more not shown",
        ),
        (
            {"kind": "line", "x": "day", "measure": "sum", "y": "m"},
            "60 rows; 10 left out: no date in day or no number in m",
        ),
        (
            {"kind": "scatter", "x": "n", "y": "m"},
            (
                "60 rows; 5 left out: no number in n or m;"
                " the first 2 points in the grid's order; 53 more not shown"
            ),
        ),
    ],
)
def test_chart_caption_says_what_is_not_shown(
    client: TestClient,
    profile: WebProfile,
    monkeypatch: pytest.MonkeyPatch,
    params: dict[str, str],
    caption: str,
) -> None:
    """The caption counts the rows with nothing to place, and the bars or points not shown."""
    monkeypatch.setattr("steam_manager.browse.chart.MOST_POINTS", 2)
    monkeypatch.setattr("steam_manager.web.charts.MOST_POINTS", 2)
    with profile.writer.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE many (label TEXT, n INTEGER, m REAL, day TEXT)")
        connection.exec_driver_sql(
            "WITH RECURSIVE i(v) AS (SELECT 0 UNION ALL SELECT v + 1 FROM i WHERE v < 59)"
            " INSERT INTO many SELECT 'L' || v, v, IIF(v < 5, NULL, v / 2.0),"
            " IIF(v < 10, NULL, '2020-01-01') FROM i"
        )

    page = client.get(f"/p/{STEAMID}/chart/many", params=params).text

    assert found_text(_CAPTION, page) == caption


def test_chart_page_names_what_a_line_measures(client: TestClient) -> None:
    """A line chart's label names its measure, its column and its period."""
    params = {"kind": "line", "x": "steam_release_date", "measure": "avg", "y": "price"}
    page = client.get(CHART, params=params).text

    assert 'aria-label="Line chart: average of price by year of steam_release_date"' in page


def test_chart_page_escapes_its_labels(client: TestClient, profile: WebProfile) -> None:
    """A value holding markup reaches the script as data and the table as text, never as markup."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE odd (label TEXT)")
        connection.exec_driver_sql("INSERT INTO odd VALUES ('</script><b>x')")

    page = client.get(f"/p/{STEAMID}/chart/odd", params={"kind": "bar", "x": "label"}).text

    assert "</script><b>x" not in page
    assert "\\u003c/script\\u003e" in page
    assert "<td>&lt;/script&gt;&lt;b&gt;x</td>" in page
    assert chart_config(page)["labels"] == ["</script><b>x"]


def test_grid_links_to_its_chart(client: TestClient) -> None:
    """A grid links its Chart page with its filter and order, and the Chart page links back."""
    params = {"where": "price>1", "order": "name"}
    grid = client.get(f"/p/{STEAMID}/grid/v_games", params=params).text
    chart = client.get(CHART, params=params).text

    assert f'href="{CHART}?where=price%3E1&amp;order=name"' in grid
    assert f'href="/p/{STEAMID}/grid/v_games?where=price%3E1&amp;order=name"' in chart


def test_another_sites_fetch_of_a_chart_is_refused(client: TestClient) -> None:
    """Another site's page can link a chart, but not have the browser fetch it and time it."""
    headers = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}

    assert (
        client.get(CHART, params={"kind": "bar", "x": "name"}, headers=headers).status_code == 403
    )


def test_scatter_data_table_writes_numbers_as_bars_do(client: TestClient) -> None:
    """A scatter chart's Data table writes an integral number without a point, as labels are."""
    page = client.get(CHART, params={"kind": "scatter", "x": "price", "y": "review_count"}).text

    assert "<td>33.99</td><td>393082</td>" in page


def test_a_scatter_point_names_its_app(client: TestClient) -> None:
    """A scatter chart's point carries its app and name, and the page the app's address."""
    page = client.get(CHART, params={"kind": "scatter", "x": "price", "y": "review_count"}).text

    config = chart_config(page)
    assert config["points"] == [{"x": 33.99, "y": 393082.0, "appid": 620, "name": "Portal 2"}]
    assert config["app"] == f"/p/{STEAMID}/app"
    assert 'aria-label="Scatter chart: review_count by price"' in page
    assert f'<td><a href="/p/{STEAMID}/app/620">Portal 2</a></td>' in page


BARS: Final = {"kind": "chart", "report": "v_games", "name": "Bars"}
"""A chart preset of the games report, without what it draws."""


def test_a_chart_preset_draws_what_was_saved(client: TestClient) -> None:
    """A chart saved opens drawn as it was, its preset named and not changed."""
    preset = {"kind": "bar", "x": "name", "where": "appid > 0"}

    answer = sent(client, "presets/save", {**BARS, "preset": preset})

    assert answer.json() == {"go": f"{CHART}?preset=Bars"}
    page = client.get(CHART, params={"preset": "bars"}).text
    assert 'aria-label="Bar chart: count of rows by name"' in page
    assert ">appid &gt; 0</textarea>" in page
    assert "Preset: Bars</summary>" in page
    assert '<input type="hidden" name="preset" value="Bars">' in page


def test_a_chart_filter_is_the_same_whatever_ends_its_lines(
    client: TestClient,
) -> None:
    """A filter the form sends with CR LF isn't a change of the preset, saved with LF."""
    preset = {"kind": "bar", "x": "type", "where": "appid > 0\nAND appid < 1000"}
    asked = {"kind": "chart", "report": "v_games", "name": "Types", "preset": preset}
    sent(client, "presets/save", asked)

    where = "appid > 0\r\nAND appid < 1000"
    page = client.get(CHART, params={"preset": "Types", "where": where}).text

    assert "Preset: Types</summary>" in page


@pytest.mark.parametrize("page", ["grid/v_games", "chart/v_games"])
def test_the_grid_and_chart_pages_are_not_stored(client: TestClient, page: str) -> None:
    """Back asks for the page again: a preset renamed or deleted since would be in its menu."""
    answer = client.get(f"/p/{STEAMID}/{page}")

    assert answer.headers["cache-control"] == "no-store"


def test_a_chart_whose_preset_is_gone_draws_the_rest_of_its_address(client: TestClient) -> None:
    """A chart preset gone answers 404, draws what the rest of its address asks, and says so."""
    answer = client.get(CHART, params={"preset": "Gone", "kind": "bar", "x": "name"})

    assert answer.status_code == 404
    assert 'aria-label="Bar chart: count of rows by name"' in answer.text
    assert "v_games has no preset &#39;Gone&#39;" in answer.text
    assert "<summary>Preset</summary>" in answer.text


def test_a_field_in_the_address_wins_over_the_chart_preset(
    client: TestClient, profile: WebProfile
) -> None:
    """A field the form sends wins over the preset's, which is then changed; the file stays."""
    sent(client, "presets/save", {**BARS, "preset": {"kind": "bar", "x": "name"}})
    before = (profile.folder / SETTINGS_FILE).read_bytes()

    page = client.get(CHART, params={"preset": "Bars", "kind": "histogram", "x": "appid"}).text

    assert 'aria-label="Histogram: count of rows by appid"' in page
    assert "Preset: Bars (changed)</summary>" in page
    assert (profile.folder / SETTINGS_FILE).read_bytes() == before


def test_a_chart_is_saved_only_once_drawn(client: TestClient) -> None:
    """The menu offers Save as once a chart is drawn; its presets open from it before then."""
    sent(client, "presets/save", {**BARS, "preset": {"kind": "bar", "x": "name"}})

    empty = client.get(CHART).text
    drawn = client.get(CHART, params={"kind": "bar", "x": "name"}).text

    assert 'value="save-as"' not in empty
    assert f'href="{CHART}?preset=Bars"' in empty
    assert 'value="save-as"' in drawn
    assert '<p id="error" role="alert"></p>' in drawn
