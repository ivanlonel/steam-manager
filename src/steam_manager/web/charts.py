"""
Serve the Chart page: a grid's rows drawn as a bar chart, a histogram, a line or points.

The page's form is a GET, so its address keeps the chart: a bookmark draws it again. SQLite works
out the figures (:mod:`steam_manager.browse.chart`); Chart.js draws them, and a Data table under
the chart holds the same figures.
"""

from dataclasses import asdict
from typing import TYPE_CHECKING, Final
from urllib.parse import quote, urlencode

lazy from fastapi import Request, Response  # read when the route is added, from its annotations

from steam_manager.browse.chart import (
    BIN_COUNTS,
    MOST_BARS,
    MOST_POINTS,
    Chart,
    ChartAsk,
    ChartKind,
    Measure,
    Period,
    chart_ask,
    number_text,
    read_chart,
)
from steam_manager.browse.grid import ColumnKind, grid_columns
from steam_manager.browse.sql import QueryError
from steam_manager.db.reports import reports
from steam_manager.presets import PresetKind
from steam_manager.profiles import read_settings
from steam_manager.web.common import served_profile
from steam_manager.web.presets import open_fields, preset_menu

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates

    from steam_manager.web.common import WebProfile

__all__ = ["chart_routes"]

_KIND_NAMES: Final = {
    ChartKind.BAR: "Bar chart",
    ChartKind.HISTOGRAM: "Histogram",
    ChartKind.LINE: "Line chart",
    ChartKind.SCATTER: "Scatter chart",
}
"""What the page calls each kind."""
_MEASURE_NAMES: Final = {
    Measure.COUNT: "Count of rows",
    Measure.SUM: "Sum of Y",
    Measure.AVERAGE: "Average of Y",
}
"""What the form calls each measure."""
_FIELDS: Final = ("where", "order", "kind", "x", "y", "measure", "bins", "by")
"""The fields of a chart, as its address and its preset name them."""


def _measured(ask: ChartAsk) -> str:
    """
    Say what a chart measures up its axis.

    :param ask: The chart.
    :return: Such as ``count of rows`` or ``sum of price``; a scatter chart's y column.
    """
    if ask.kind is ChartKind.SCATTER:
        return ask.y
    if ask.kind is ChartKind.HISTOGRAM or ask.measure is Measure.COUNT:
        return "count of rows"
    return f"{'sum' if ask.measure is Measure.SUM else 'average'} of {ask.y}"


def _across(ask: ChartAsk) -> str:
    """
    Say what a chart places across its axis.

    :param ask: The chart.
    :return: The column, or for a line chart its period, such as ``year of steam_release_date``.
    """
    return f"{ask.by} of {ask.x}" if ask.kind is ChartKind.LINE else ask.x


def _described(ask: ChartAsk) -> str:
    """
    Describe a chart for a screen reader, as the canvas's label.

    :param ask: The chart.
    :return: Such as ``Bar chart: count of rows by genres``.
    """
    return f"{_KIND_NAMES[ask.kind]}: {_measured(ask)} by {_across(ask)}"


def _missing(ask: ChartAsk) -> str:
    """
    Say what a row a chart leaves out lacks.

    :param ask: The chart.
    :return: Such as ``no date in steam_release_date``.
    """
    measured = f"no number in {ask.y}"
    match ask.kind:
        case ChartKind.SCATTER:
            return f"no number in {ask.x} or {ask.y}"
        case ChartKind.HISTOGRAM:
            return f"no number in {ask.x}"
        case ChartKind.LINE if ask.measure is not Measure.COUNT:
            return f"no date in {ask.x} or {measured}"
        case ChartKind.LINE:
            return f"no date in {ask.x}"
        case _:  # a bar leaves out only the rows with no number to measure
            return measured


def _caption(drawn: Chart, ask: ChartAsk, kinds: Mapping[str, ColumnKind]) -> str:
    """
    Say what a chart counts, and what it leaves out or doesn't show.

    :param drawn: The chart.
    :param ask: What was asked for.
    :param kinds: The grid's columns, by name.
    :return: The parts that apply, joined by semicolons.
    """
    parts = [f"{drawn.rows:,} row{'' if drawn.rows == 1 else 's'}"]
    if drawn.left_out:
        parts.append(f"{drawn.left_out:,} left out: {_missing(ask)}")
    if drawn.more:
        if ask.kind is ChartKind.SCATTER:
            shown = f"the first {MOST_POINTS:,} points in the grid's order"
        elif kinds[ask.x] is ColumnKind.NUMBER:
            shown = f"the first {MOST_BARS} values"
        else:
            shown = f"the {MOST_BARS} largest bars"
        parts.append(f"{shown}; {drawn.more:,} more not shown")
    return "; ".join(parts)


def _figure(value: float | None) -> str:
    """
    Write a figure for the Data table.

    :param value: The figure; ``None`` for nothing measured.
    :return: Its text, grouped by thousands; empty for nothing.
    """
    return "" if value is None else f"{round(value, 4):,}"


def _drawn(
    drawn: Chart, ask: ChartAsk, kinds: Mapping[str, ColumnKind]
) -> tuple[dict[str, object], dict[str, object]]:
    """
    Lay out a chart for the page: its figures for the script, and its words for the reader.

    :param drawn: The chart.
    :param ask: What was asked for.
    :param kinds: The grid's columns, by name.
    :return: The figures, and the page's words: its label, caption and Data table, and what
        writes a point's numbers there.
    """
    figures: dict[str, object] = {
        "kind": ask.kind,
        "x": _across(ask),
        "y": _measured(ask),
        "labels": drawn.labels,
        "values": drawn.values,
        "points": [asdict(point) for point in drawn.points],
    }
    words: dict[str, object] = {
        "chart": drawn,
        "ask": ask,
        "described": _described(ask),
        "caption": _caption(drawn, ask, kinds),
        "number": number_text,
        "rows": [
            (label, _figure(value))
            for label, value in zip(drawn.labels, drawn.values, strict=True)
        ],
    }
    return figures, words


def chart_routes(
    app: FastAPI, *, served: Mapping[int, WebProfile], templates: Jinja2Templates
) -> None:
    """
    Add the Chart page of every table and report.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    """

    @app.get("/p/{steamid}/chart/{name}")
    def chart_page(  # pylint: disable=too-many-locals  # the page's query, then what it shows
        request: Request, steamid: int, name: str
    ) -> Response:
        profile = served_profile(served, steamid, name)
        settings = read_settings(profile.folder)
        # Read as text: a value the form doesn't offer is refused on the page, not with a 422.
        presets = settings.chart_presets.get(name) or frozendict()
        opened = open_fields(presets, name, request.query_params, _FIELDS)
        params = opened.fields
        where, order = params["where"], params["order"]
        report = reports(home_country=profile.settings.home_country).get(name)
        columns = grid_columns(profile.reader, name, report=report)
        kinds = {column.name: column.kind for column in columns}
        figures: dict[str, object] = {"kind": None, "labels": [], "values": [], "points": []}
        words: dict[str, object] = {"chart": None}
        refusal = ""
        try:
            if (ask := chart_ask(params)) is not None:
                drawn = read_chart(profile.reader, name, columns, ask, where=where, order=order)
                figures, words = _drawn(drawn, ask, kinds)
        except QueryError as error:
            refusal = str(error)
        grid = f"/p/{steamid}/grid/{quote(name, safe='')}"
        context = {
            "settings": profile.settings,
            "name": name,
            "chosen": params,
            "menu": preset_menu(
                steamid,
                settings,
                PresetKind.CHART,
                name,
                opened=opened.preset,
                changed=opened.changed,
                savable=words["chart"] is not None,
            ),
            "where": where,
            "order": order,
            "grid": f"{grid}?{urlencode({'where': where, 'order': order})}",
            "kinds": _KIND_NAMES,
            "measures": _MEASURE_NAMES,
            "periods": list(Period),
            "bin_counts": BIN_COUNTS,
            "columns": list(kinds),
            "numbers": [column for column, kind in kinds.items() if kind is ColumnKind.NUMBER],
            "refusal": refusal,
            "notice": opened.notice,
            **words,
            "config": {
                **figures,
                "app": f"/p/{steamid}/app" if "appid" in kinds else None,
                "fields": params,
            },
        }
        status = 404 if opened.notice else 400 if refusal else 200
        # Back asks for it again: its menu and its rows may have changed since.
        headers = {"Cache-Control": "no-store"}
        return templates.TemplateResponse(
            request, "chart.html", context, status_code=status, headers=headers
        )
