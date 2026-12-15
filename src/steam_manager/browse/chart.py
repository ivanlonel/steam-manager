"""
Work out a grid's charts: the bars, bins, periods or points of the rows its filter keeps.

SQLite works the figures out, under the grid's guard and time limit, so the browser gets only what
it draws: at most :data:`MOST_BARS` bars, :data:`MOST_PERIODS` periods or :data:`MOST_POINTS`
points.
"""

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from sqlalchemy.exc import DBAPIError

from steam_manager.browse.grid import (
    LIST_COLUMNS,
    QUERY_SECONDS,
    ColumnKind,
    check_name,
    guarded,
    query_error,
    select_text,
)
from steam_manager.browse.sql import QueryError, and_condition, check_fragment, quote_name

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy import Connection, Engine

    from steam_manager.browse.grid import GridColumn

__all__ = [
    "BIN_COUNTS",
    "BLANK",
    "MOST_BARS",
    "MOST_PERIODS",
    "MOST_POINTS",
    "Chart",
    "ChartAsk",
    "ChartKind",
    "Measure",
    "Period",
    "Point",
    "chart_ask",
    "nice_step",
    "number_text",
    "read_chart",
]

MOST_BARS: Final = 50
"""The bars a bar chart shows at most: the largest, or a number column's first values."""
MOST_POINTS: Final = 5000
"""The points a scatter chart shows at most: the first rows in the grid's order."""
MOST_PERIODS: Final = 1200
"""The periods a line chart shows at most: a hundred years by month."""
BIN_COUNTS: Final = (10, 20, 50)
"""How many bins a histogram may be asked for, about."""
BLANK: Final = "(blank)"
"""The label of a bar counting the rows with no value, or an empty list."""
_DASH: Final = "\N{EN DASH}"
"""What joins a bin's bounds in its label."""
_ISO_DATE: Final = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*"
"""How text a line chart reads as a date begins, as a GLOB pattern."""
_LARGEST: Final = "1e300"
"""The largest number a chart places: past it, a span or a sum could be infinite."""


class ChartKind(StrEnum):
    """What a chart draws."""

    BAR = "bar"
    """The rows grouped by a column's values, one bar each."""
    HISTOGRAM = "histogram"
    """A number column's values counted in bins of a round width."""
    LINE = "line"
    """A date column's values by year or month."""
    SCATTER = "scatter"
    """One point per row, by two number columns."""


class Measure(StrEnum):
    """What a bar or a period measures."""

    COUNT = "count"
    """The rows."""
    SUM = "sum"
    """The sum of a number column."""
    AVERAGE = "avg"
    """The average of a number column."""


class Period(StrEnum):
    """How a line chart groups its dates."""

    YEAR = "year"
    """By year."""
    MONTH = "month"
    """By month."""


@dataclass(frozen=True, slots=True)
class ChartAsk:
    """A chart as its address asks for it."""

    kind: ChartKind
    """What it draws."""
    x: str
    """The column charted: the bars', the bins', the dates' or the points' across."""
    y: str = ""
    """The number column measured, or the points' up; empty for none."""
    measure: Measure = Measure.COUNT
    """What a bar or a period measures."""
    bins: int = 20
    """How many bins a histogram has, about: one of :data:`BIN_COUNTS`."""
    by: Period = Period.YEAR
    """How a line chart groups its dates."""


@dataclass(frozen=True, slots=True)
class Point:
    """One row of a scatter chart."""

    x: float
    """Its value across."""
    y: float
    """Its value up."""
    appid: int | None
    """The app it names, when the grid has an appid column."""
    name: str | None
    """Its name, when the grid has a name column."""


@dataclass(frozen=True, slots=True)
class Chart:
    """What a chart draws, and what it leaves out."""

    labels: list[str]
    """Each bar's, bin's or period's label, in order; empty for a scatter chart."""
    values: list[float | None]
    """What each label measures; ``None`` for nothing to measure."""
    points: list[Point]
    """A scatter chart's points; empty for the other kinds."""
    rows: int
    """The rows the filter keeps."""
    left_out: int
    """The rows with no value to place: no number, or no date."""
    more: int
    """The bars or points not shown."""


def _offered(values: Sequence[str]) -> str:
    """
    Name the values a field takes, as a sentence does.

    :param values: The values.
    :return: Them, the last after "or".
    """
    return f"{', '.join(values[:-1])} or {values[-1]}"


def _chosen[E: StrEnum](kind: type[E], text: str, what: str) -> E:
    """
    Read a field's value, one the page offers.

    :param kind: Its values.
    :param text: What the address holds.
    :param what: The field, as the refusal names it.
    :return: The value.
    :raise QueryError: When the page doesn't offer it.
    """
    try:
        return kind(text)
    except ValueError:
        message = f"{what} takes {_offered([member.value for member in kind])}, not {text!r}"
        raise QueryError(message) from None


def chart_ask(params: Mapping[str, str]) -> ChartAsk | None:
    """
    Read the chart an address asks for, filling in the defaults of the fields left empty.

    :param params: The address's query, as text.
    :return: The chart; ``None`` without a kind, which asks for the form alone.
    :raise QueryError: When a kind, a measure, a period or a count of bins isn't one the page
        offers; the message names those it takes.
    """
    if not (kind := params.get("kind", "")):
        return None
    chart = _chosen(ChartKind, kind, "the kind")
    measure = _chosen(Measure, params.get("measure") or Measure.COUNT, "the measure")
    by = _chosen(Period, params.get("by") or Period.YEAR, "by")
    bins = params.get("bins") or "20"
    if bins not in {str(count) for count in BIN_COUNTS}:
        message = f"bins takes {_offered([str(count) for count in BIN_COUNTS])}, not {bins!r}"
        raise QueryError(message)
    return ChartAsk(chart, params.get("x", ""), params.get("y", ""), measure, int(bins), by)


def nice_step(span: float, bins: int, *, whole: bool) -> float:
    """
    Choose a histogram's bin width: the span over the bins, rounded up to 1, 2 or 5 times 10ⁿ.

    :param span: The largest value less the smallest.
    :param bins: How many bins, about.
    :param whole: Whether every value is an integer, which keeps the width at least 1.
    :return: The width; 1 for a span of 0.
    """
    raw = span / bins
    if raw <= 0:
        return 1
    power = math.floor(math.log10(raw))
    steps = (m * 10**power if power >= 0 else m / 10**-power for m in (1, 2, 5, 10))
    step: float = next(each for each in steps if each >= raw)  # 10 x 10**power always is
    return max(step, 1) if whole else step


def number_text(value: float) -> str:
    """
    Write a number, every digit kept: an integral one without a point.

    :param value: The number.
    :return: Its text.
    """
    if isinstance(value, int) or (value.is_integer() and abs(value) < 1e16):  # noqa: PLR2004  # past it, a float's last digits are noise
        return str(int(value))
    return repr(value)


def _label(value: object) -> str:
    """
    Write a bar's value as its label.

    :param value: The value, as SQLite gives it.
    :return: Its text; :data:`BLANK` for none.
    """
    if value is None:
        return BLANK
    if isinstance(value, (int, float)):
        return number_text(value)
    return str(value)


def _numeric(column: str, kinds: Mapping[str, ColumnKind], why: str) -> None:
    """
    Check that a column is a number column.

    :param column: The column, in the grid.
    :param kinds: The grid's columns, by name.
    :param why: What needs one, ending the refusal.
    :raise QueryError: When it isn't.
    """
    if kinds[column] is not ColumnKind.NUMBER:
        message = f"{column} isn't a number column: {why}"
        raise QueryError(message)


def _present(column: str, kinds: Mapping[str, ColumnKind], name: str, choose: str) -> None:
    """
    Check that a column was chosen, and that the grid has it.

    :param column: The column; empty when none was chosen.
    :param kinds: The grid's columns, by name.
    :param name: The grid.
    :param choose: What the refusal asks for when none was chosen.
    :raise QueryError: When none was chosen, or the grid has no such column.
    """
    if not column:
        raise QueryError(choose)
    if column not in kinds:
        message = f"{name} has no column {column!r}"
        raise QueryError(message)


def _check(ask: ChartAsk, kinds: Mapping[str, ColumnKind], name: str) -> None:
    """
    Check that the grid's columns can draw the chart.

    :param ask: The chart.
    :param kinds: The grid's columns, by name.
    :param name: The grid.
    :raise QueryError: When they can't; the message says why.
    """
    _present(ask.x, kinds, name, "choose the column to chart")
    match ask.kind:
        case ChartKind.HISTOGRAM:
            _numeric(ask.x, kinds, "a histogram needs one")
        case ChartKind.SCATTER:
            _numeric(ask.x, kinds, "a scatter chart needs two")
            _present(ask.y, kinds, name, "choose the number column for the y axis")
            _numeric(ask.y, kinds, "a scatter chart needs two")
        case _:
            if ask.kind is ChartKind.LINE and kinds[ask.x] in {ColumnKind.LIST, ColumnKind.FLAG}:
                message = f"{ask.x} is a {kinds[ask.x]} column: a line chart needs dates"
                raise QueryError(message)
            if ask.measure is not Measure.COUNT:
                verb, noun = (
                    ("sum", "a sum") if ask.measure is Measure.SUM else ("average", "an average")
                )
                _present(ask.y, kinds, name, f"choose the number column to {verb}")
                _numeric(ask.y, kinds, f"{noun} needs one")


def _is_number(column: str) -> str:
    """
    Write the test of a value a chart can place: a number, not text, and not an infinite one.

    SQLite stores ``1e999`` as infinity, which no bin holds and JSON can't carry. Its ``abs``
    fails on the smallest integer, so the bounds are two.

    :param column: The column, quoted.
    :return: The condition.
    """
    return (
        f"typeof({column}) IN ('integer', 'real') AND {column} BETWEEN -{_LARGEST} AND {_LARGEST}"
    )


def _measured_y(ask: ChartAsk) -> str:
    """
    Write the measured column of the grid's rows, as ``g``, a value that is no number as NULL.

    SQLite's ``sum`` and ``avg`` would read text as 0.

    :param ask: The chart.
    :return: The expression.
    """
    y = f"g.{quote_name(ask.y)}"
    return f"CASE WHEN {_is_number(y)} THEN {y} END"


def _measured(ask: ChartAsk) -> str:
    """
    Write what a bar or a period measures, over the grid's rows as ``g``.

    :param ask: The chart.
    :return: The aggregate.
    """
    if ask.measure is Measure.COUNT:
        return "count(*)"
    return f"{ask.measure}({_measured_y(ask)})"


def _json_array(column: str, separator: str) -> str:
    """
    Write a column of names joined by a separator as a JSON array, for ``json_each``.

    ``json_quote`` escapes the names first; no escape it writes holds the separator.

    :param column: The column, quoted.
    :param separator: What joins its names.
    :return: The expression; ``[null]`` for a NULL column, which counts as blank.
    """
    return f"""'[' || replace(json_quote({column}), '{separator}', '","') || ']'"""


def _bars(
    connection: Connection, base: str, ask: ChartAsk, kind: ColumnKind
) -> tuple[list[str], list[float | None], int, int]:
    """
    Group the rows by a column's values, one bar each, as many as a chart shows.

    :param connection: The guarded connection.
    :param base: The grid's rows the filter keeps.
    :param ask: The chart.
    :param kind: What the column holds.
    :return: The labels, what each measures, the bars not shown, and the rows with no number to
        measure.
    """
    x = f"g.{quote_name(ask.x)}"
    joined = ""
    if kind is ColumnKind.LIST:
        separator = LIST_COLUMNS[ask.x]
        array = x if separator is None else _json_array(x, separator)
        joined = f" LEFT JOIN json_each({array}) AS j"  # an empty list keeps its row, blank
        label = "NULLIF(j.value, '')"
    elif kind is ColumnKind.FLAG:
        label = f"CASE WHEN {x} THEN 'yes' ELSE 'no' END"  # blank reads as no
    elif kind is ColumnKind.NUMBER:
        label = x
    else:
        label = f"NULLIF({x}, '')"
    order = (
        "label IS NULL, label" if kind is ColumnKind.NUMBER else "value IS NULL, value DESC, label"
    )
    query = (
        f"SELECT label, value, count(*) OVER () FROM (\n"  # noqa: S608  # checked, run read-only
        f"SELECT {label} AS label, {_measured(ask)} AS value FROM (\n{base}\n) AS g{joined}\n"
        f"GROUP BY 1\n) ORDER BY {order} LIMIT ?"
    )
    found = connection.exec_driver_sql(query, (MOST_BARS,)).all()
    total = found[0][2] if found else 0
    left_out = 0
    if ask.measure is not Measure.COUNT:
        left_out = connection.exec_driver_sql(
            f"SELECT count(*) FROM (\n{base}\n) AS g WHERE {_measured_y(ask)} IS NULL"  # noqa: S608  # checked, run read-only
        ).scalar_one()
    labels = [_label(row[0]) for row in found]
    return labels, [row[1] for row in found], total - len(found), left_out


def _histogram(  # pylint: disable=too-many-locals  # the bounds, the step and the labels
    connection: Connection, base: str, ask: ChartAsk
) -> tuple[list[str], list[float | None], int]:
    """
    Count a number column's values in bins of a round width, from its minimum rounded down.

    :param connection: The guarded connection.
    :param base: The grid's rows the filter keeps.
    :param ask: The chart.
    :return: The bins' labels, their counts, and the values counted.
    """
    x = f"g.{quote_name(ask.x)}"
    numeric = _is_number(x)
    stats = (
        f"SELECT min({x}), max({x}), count(*), total(typeof({x}) = 'real')"  # noqa: S608  # checked, run read-only
        f" FROM (\n{base}\n) AS g WHERE {numeric}"
    )
    low, high, counted, reals = connection.exec_driver_sql(stats).one()
    if not counted:
        return [], [], 0
    whole = not reals
    step = nice_step(high - low, ask.bins, whole=whole)
    if whole:
        step = int(step)  # integers all through: past 2^53, a float holds only some of them
        start = low // step * step
        bins = (high - start) // step + 1
    else:
        step = float(step)  # past SQLite's integers, an int can't be bound, nor labelled shortly
        # Rounded first, so that 0.3 / 0.1 lands in bin 3, not 2.9999999999999996's.
        start = math.floor(round(low / step, 9)) * step
        bins = math.floor(round((high - start) / step, 9)) + 1
    binned = (
        f"SELECT CAST(round(({x} - ?) / ?, 9) AS INTEGER), count(*)"  # noqa: S608  # checked, run read-only
        f" FROM (\n{base}\n) AS g WHERE {numeric} GROUP BY 1"
    )
    counts = [0] * bins
    origin = start if start >= -(2**63) else float(start)  # rounded down past SQLite's integers
    for place, count in connection.exec_driver_sql(binned, (origin, step)):
        counts[min(max(place, 0), bins - 1)] += count  # clamped: a rounding at either end
    decimals = max(0, -math.floor(math.log10(step)))
    labels = []
    for place in range(bins):
        lower = round(start + place * step, decimals)
        upper = round(lower + step, decimals)
        one = whole and step == 1
        labels.append(
            number_text(lower) if one else f"{number_text(lower)}{_DASH}{number_text(upper)}"
        )
    return labels, list(counts), counted


def _periods(first: str, last: str, by: Period) -> list[str]:
    """
    List every period from the first to the last, as SQLite's strftime writes them.

    :param first: The first period.
    :param last: The last period.
    :param by: Years or months.
    :return: The periods, in order.
    :raise QueryError: When they are more than a line chart shows.
    """
    if by is Period.YEAR:
        start, end = int(first), int(last)
    else:
        start, end = (
            int(first[:4]) * 12 + int(first[5:]) - 1,
            int(last[:4]) * 12 + int(last[5:]) - 1,
        )
    if (count := end - start + 1) > MOST_PERIODS:
        what = "chart them by year, or filter them" if by is Period.MONTH else "filter them"
        message = (
            f"the dates span {count:,} {by}s, from {first} to {last};"
            f" a line chart shows at most {MOST_PERIODS:,}: {what}"
        )
        raise QueryError(message)
    if by is Period.YEAR:
        return [f"{year:04d}" for year in range(start, end + 1)]
    return [f"{month // 12:04d}-{month % 12 + 1:02d}" for month in range(start, end + 1)]


def _line(
    connection: Connection, base: str, ask: ChartAsk
) -> tuple[list[str], list[float | None], int]:
    """
    Measure a date column's rows by year or month, every period from the first to the last.

    Text is a date when it begins as one, ``YYYY-MM-DD``, and an integer is Unix time: SQLite
    reads digits alone as a Julian day and a time alone as 2000-01-01. Anything else, or a date
    before the year 1, is no date.

    :param connection: The guarded connection.
    :param base: The grid's rows the filter keeps.
    :param ask: The chart.
    :return: The periods, what each measures, and the rows placed: dated, and with a number when
        the measure takes one.
    """
    x = f"g.{quote_name(ask.x)}"
    dated = (
        f"CASE WHEN typeof({x}) = 'text' AND {x} GLOB '{_ISO_DATE}' THEN date({x})"
        f" WHEN typeof({x}) = 'integer' THEN date({x}, 'unixepoch') END"
    )
    form = "%Y" if ask.by is Period.YEAR else "%Y-%m"
    placed = "count(*)" if ask.measure is Measure.COUNT else f"count({_measured_y(ask)})"
    query = (
        f"SELECT strftime('{form}', {dated}), {_measured(ask)}, {placed}"  # noqa: S608  # checked, run read-only
        f" FROM (\n{base}\n) AS g GROUP BY 1 ORDER BY 1"
    )
    found = {
        period: (value, count)
        for period, value, count in connection.exec_driver_sql(query)
        if period is not None and not period.startswith("-")  # before the year 1
    }
    if not found:
        return [], [], 0
    periods = _periods(min(found), max(found), ask.by)
    empty = None if ask.measure is Measure.AVERAGE else 0
    values: list[float | None] = [
        found[period][0] if period in found else empty for period in periods
    ]
    return periods, values, sum(count for _, count in found.values())


def _scatter(  # pylint: disable=too-many-locals  # each point's four parts
    connection: Connection,
    name: str,
    ask: ChartAsk,
    kinds: Mapping[str, ColumnKind],
    *,
    where: str,
    order: str,
) -> tuple[list[Point], int]:
    """
    Place the first rows whose two columns are numbers, in the grid's order.

    :param connection: The guarded connection.
    :param name: The grid.
    :param ask: The chart.
    :param kinds: The grid's columns, by name.
    :param where: The user's filter.
    :param order: The user's ORDER BY.
    :return: The points, and the rows that have both numbers.
    """
    both = " AND ".join(_is_number(quote_name(column)) for column in (ask.x, ask.y))
    kept = and_condition(where, both)
    named = [column for column in ("appid", "name") if column in kinds]
    rows = select_text(name, columns=[ask.x, ask.y, *named], where=kept, order=order)
    counted = select_text(name, columns=(), where=kept, order="")
    total = connection.exec_driver_sql(f"SELECT count(*) FROM (\n{counted}\n)").scalar_one()  # noqa: S608  # checked, run read-only
    points = []
    for x, y, *rest in connection.exec_driver_sql(f"{rows}\nLIMIT ?", (MOST_POINTS,)):
        found = dict(zip(named, rest, strict=True))
        appid, label = found.get("appid"), found.get("name")
        points.append(
            Point(
                float(x),
                float(y),
                appid if isinstance(appid, int) else None,
                label if isinstance(label, str) else None,
            )
        )
    return points, total


def read_chart(  # pylint: disable=too-many-locals  # each kind's figures, kept apart
    engine: Engine,
    name: str,
    columns: Sequence[GridColumn],
    ask: ChartAsk,
    *,
    where: str,
    order: str,
    seconds: float = QUERY_SECONDS,
) -> Chart:
    """
    Work out a chart of the rows a grid's filter keeps.

    :param engine: The profile database, opened with
        :func:`~steam_manager.browse.grid.open_reader`.
    :param name: The table or report.
    :param columns: Its columns, as :func:`~steam_manager.browse.grid.grid_columns` lists them.
    :param ask: The chart.
    :param where: The user's filter; empty for none.
    :param order: The user's ORDER BY, without the keywords; it chooses a scatter chart's points.
    :param seconds: How long the chart's queries may run together.
    :return: The chart.
    :raise steam_manager.browse.sql.QueryError: When the database holds no such grid, its columns
        can't draw the chart, a fragment is refused, a line's dates span too many periods, SQLite
        refuses or fails a query, or they run past the time limit; the message says which.
    """
    check_name(engine, name)
    kinds = {column.name: column.kind for column in columns}
    _check(ask, kinds, name)
    check_fragment(order, what="the order")
    base = select_text(name, columns=(), where=where, order="")
    with engine.connect() as connection, guarded(connection, seconds=seconds):
        try:
            rows = connection.exec_driver_sql(f"SELECT count(*) FROM (\n{base}\n)").scalar_one()  # noqa: S608  # checked, run read-only
            if ask.kind is ChartKind.SCATTER:
                points, placed = _scatter(connection, name, ask, kinds, where=where, order=order)
                return Chart([], [], points, rows, rows - placed, placed - len(points))
            if ask.kind is ChartKind.BAR:
                labels, values, more, left_out = _bars(connection, base, ask, kinds[ask.x])
                return Chart(labels, values, [], rows, left_out, more)
            draw = _histogram if ask.kind is ChartKind.HISTOGRAM else _line
            labels, values, placed = draw(connection, base, ask)
            return Chart(labels, values, [], rows, rows - placed, 0)
        except DBAPIError as error:
            raise query_error(error, seconds) from error
