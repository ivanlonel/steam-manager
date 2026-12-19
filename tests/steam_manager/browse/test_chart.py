"""Tests for working out a grid's charts: bars, bins, periods and points of the rows kept."""

import json
import time
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

import pytest

from steam_manager.browse.chart import (
    MOST_BARS,
    MOST_POINTS,
    Chart,
    ChartAsk,
    ChartKind,
    Measure,
    Period,
    Point,
    chart_ask,
    nice_step,
    read_chart,
)
from steam_manager.browse.grid import LIST_COLUMNS, ColumnKind, grid_columns
from steam_manager.browse.sql import FragmentError, QueryError
from tests.steam_manager.browse.test_grid import made_reader

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from sqlalchemy import Engine

TABLE = (
    "CREATE TABLE t (appid INTEGER, name TEXT, kind TEXT, custom_lists TEXT, genres TEXT,"
    " score REAL, n INTEGER, day TEXT, stamp INTEGER, flag BOOLEAN)"
)
"""The test grid: a plain table, loosely typed as views are."""
ROWS = (
    "INSERT INTO t VALUES"
    " (1, 'A', 'game', '[\"x\",\"y\"]', 'Action, Indie', 0.0, 3, '2020-05-01', 1577836800, 1),"
    " (2, 'B', 'game', '[\"x\"]', 'Indie', 4.9, 1, '2022-01-15', NULL, 0),"
    " (3, 'C', 'dlc', '[]', NULL, 5.0, 2, 'soon', NULL, NULL),"
    " (4, 'D', NULL, NULL, 'Indie', 100.0, NULL, NULL, NULL, 1)"
)
"""Its four rows."""


@pytest.fixture(name="reader")
def reader_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Make the test grid, read-only.

    :param tmp_path: The folder.
    :yield: Its reader; disposed of afterwards.
    """
    engine = made_reader(tmp_path, TABLE, ROWS)
    yield engine
    engine.dispose()


def chart(reader: Engine, ask: ChartAsk, *, where: str = "", order: str = "") -> Chart:
    """
    Chart the test grid as a report's, whose list columns hold lists.

    :param reader: Its reader.
    :param ask: The chart.
    :param where: The filter.
    :param order: The order.
    :return: The chart.
    """
    columns = [
        replace(column, kind=ColumnKind.LIST) if column.name in LIST_COLUMNS else column
        for column in grid_columns(reader, "t", report=None)
    ]
    return read_chart(reader, "t", columns, ask, where=where, order=order)


def test_bar_counts_each_value_largest_first(reader: Engine) -> None:
    """Each value is a bar, the largest first, ties by label; a blank counts as one."""
    drawn = chart(reader, ChartAsk(ChartKind.BAR, "kind"))

    assert (drawn.labels, drawn.values, drawn.rows) == (["game", "(blank)", "dlc"], [2, 1, 1], 4)
    assert (drawn.left_out, drawn.more) == (0, 0)


def test_bar_counts_each_name_of_a_list(reader: Engine) -> None:
    """A JSON list counts each of its names; an empty list and a missing one count as blank."""
    drawn = chart(reader, ChartAsk(ChartKind.BAR, "custom_lists"))

    assert (drawn.labels, drawn.values) == (["(blank)", "x", "y"], [2, 2, 1])


def test_bar_splits_genres_on_their_separator(reader: Engine) -> None:
    """Genres, joined by a comma and a space, count each one."""
    drawn = chart(reader, ChartAsk(ChartKind.BAR, "genres"))

    assert (drawn.labels, drawn.values) == (["Indie", "(blank)", "Action"], [3, 1, 1])


def test_bar_sums_a_number(reader: Engine) -> None:
    """A sum of a number column measures each bar; one with nothing to sum is blank, last."""
    drawn = chart(reader, ChartAsk(ChartKind.BAR, "kind", "n", Measure.SUM))

    assert (drawn.labels, drawn.values) == (["game", "dlc", "(blank)"], [4, 2, None])


def test_bar_of_a_flag_reads_blank_as_no(reader: Engine) -> None:
    """A flag shows yes and no, a blank counting as no, as the header filter reads it."""
    drawn = chart(reader, ChartAsk(ChartKind.BAR, "flag"))

    assert (drawn.labels, drawn.values) == (["no", "yes"], [2, 2])


def test_bar_of_a_number_keeps_its_order(reader: Engine) -> None:
    """A number column's bars follow its values, ascending, blank last."""
    drawn = chart(reader, ChartAsk(ChartKind.BAR, "n"))

    assert (drawn.labels, drawn.values) == (["1", "2", "3", "(blank)"], [1, 1, 1, 1])


def test_bar_labels_keep_every_digit(tmp_path: Path) -> None:
    """Two numbers that differ in their seventh digit are two bars, each labelled as it is."""
    engine = made_reader(
        tmp_path, TABLE, "INSERT INTO t (score) VALUES (0.8234561), (0.8234562), (1234567.5)"
    )
    drawn = chart(engine, ChartAsk(ChartKind.BAR, "score"))
    engine.dispose()

    assert drawn.labels == ["0.8234561", "0.8234562", "1234567.5"]


def test_histogram_bins_of_a_round_width(reader: Engine) -> None:
    """A number's bins are a round width wide, from its minimum rounded down; empty ones are 0."""
    drawn = chart(reader, ChartAsk(ChartKind.HISTOGRAM, "score", bins=20))

    assert len(drawn.labels) == 21
    assert (drawn.labels[0], drawn.labels[20]) == ("0\N{EN DASH}5", "100\N{EN DASH}105")
    assert (drawn.values[0], drawn.values[1], drawn.values[20]) == (2, 1, 1)
    assert drawn.values[2:20] == [0] * 18


def test_histogram_of_integers_bins_at_least_one_wide(reader: Engine) -> None:
    """Integers bin at least 1 wide, each such bin labelled by its value; blanks are left out."""
    drawn = chart(reader, ChartAsk(ChartKind.HISTOGRAM, "n", bins=20))

    assert (drawn.labels, drawn.values, drawn.left_out) == (["1", "2", "3"], [1, 1, 1], 1)


@pytest.mark.parametrize(
    ("value", "bins"), [(76561197960287930, 20), (4716557433114954149, 10), (2**63 - 1, 50)]
)
def test_histogram_bins_integers_past_a_floats_precision(
    tmp_path: Path, value: int, bins: int
) -> None:
    """Integers too large for a float, as a SteamID64 is, bin and label exactly."""
    twice = f"INSERT INTO t (n) VALUES ({value}), ({value})"  # noqa: S608  # the test's own integer
    engine = made_reader(tmp_path, TABLE, twice)
    drawn = chart(engine, ChartAsk(ChartKind.HISTOGRAM, "n", bins=bins))
    engine.dispose()

    assert (drawn.labels, drawn.values) == ([str(value)], [2])


def test_histogram_leaves_out_text_in_a_number_column(tmp_path: Path) -> None:
    """Text stored in a number column is left out and counted."""
    engine = made_reader(tmp_path, TABLE, ROWS, "INSERT INTO t (score) VALUES ('n/a')")
    drawn = read_chart(
        engine,
        "t",
        grid_columns(engine, "t", report=None),
        ChartAsk(ChartKind.HISTOGRAM, "score"),
        where="",
        order="",
    )
    engine.dispose()

    assert (drawn.rows, drawn.left_out, sum(value or 0 for value in drawn.values)) == (5, 1, 4)


def test_histogram_bins_negative_numbers(tmp_path: Path) -> None:
    """Negative numbers bin from their minimum, as any others do."""
    engine = made_reader(tmp_path, "CREATE TABLE t (n INTEGER)", "INSERT INTO t VALUES (-7), (3)")
    drawn = read_chart(
        engine,
        "t",
        grid_columns(engine, "t", report=None),
        ChartAsk(ChartKind.HISTOGRAM, "n", bins=10),
        where="",
        order="",
    )
    engine.dispose()

    assert (len(drawn.labels), drawn.labels[0], drawn.labels[-1]) == (11, "-7", "3")
    assert (drawn.values[0], drawn.values[-1], sum(value or 0 for value in drawn.values)) == (
        1,
        1,
        2,
    )


def test_histogram_of_one_value_has_one_bin(tmp_path: Path) -> None:
    """One value, however often it repeats, makes one bin."""
    engine = made_reader(
        tmp_path, TABLE, "INSERT INTO t (score) VALUES (5.0), (5.0), (5.0), (5.0), (5.0)"
    )
    drawn = chart(engine, ChartAsk(ChartKind.HISTOGRAM, "score"))
    engine.dispose()

    assert (drawn.labels, drawn.values) == (["5\N{EN DASH}6"], [5])


@pytest.mark.parametrize(
    "ask",
    [
        ChartAsk(ChartKind.HISTOGRAM, "n"),
        ChartAsk(ChartKind.SCATTER, "n", "n"),
        ChartAsk(ChartKind.BAR, "kind", "n", Measure.SUM),
        ChartAsk(ChartKind.BAR, "kind", "n", Measure.AVERAGE),
        ChartAsk(ChartKind.LINE, "day", "n", Measure.SUM),
    ],
)
def test_every_kind_leaves_out_infinite_values(tmp_path: Path, ask: ChartAsk) -> None:
    """Infinities, and numbers whose span or sum would be one, are left out as text is."""
    engine = made_reader(
        tmp_path,
        TABLE,
        "INSERT INTO t (kind, day, n) SELECT 'game', '2020-01-01', column1 FROM (VALUES"
        " (-9223372036854775808), (2), (1e999), (-1e999), (1.7e308), (-1.7e308))",
    )
    drawn = chart(engine, ask)
    engine.dispose()

    assert (drawn.rows, drawn.left_out) == (6, 4)
    assert json.dumps(asdict(drawn), allow_nan=False)


def test_histogram_bins_the_largest_numbers(tmp_path: Path) -> None:
    """Numbers past SQLite's integers bin as any others do, each bin labelled shortly."""
    engine = made_reader(tmp_path, TABLE, "INSERT INTO t (score) VALUES (-1e300), (1e300)")
    drawn = chart(engine, ChartAsk(ChartKind.HISTOGRAM, "score", bins=10))
    engine.dispose()

    assert (drawn.values[0], drawn.values[-1], sum(value or 0 for value in drawn.values)) == (
        1,
        1,
        2,
    )
    assert drawn.labels[0].startswith("-1e+300")


def test_line_counts_every_year_between(reader: Engine) -> None:
    """Every year from the first date to the last shows, an empty one as 0; no date is left out."""
    drawn = chart(reader, ChartAsk(ChartKind.LINE, "day"))

    assert (drawn.labels, drawn.values, drawn.left_out) == (["2020", "2021", "2022"], [1, 0, 1], 2)


def test_line_by_month(reader: Engine) -> None:
    """By month, every month between the first date and the last shows."""
    drawn = chart(reader, ChartAsk(ChartKind.LINE, "day", by=Period.MONTH))

    assert len(drawn.labels) == 21
    assert (drawn.labels[0], drawn.labels[-1]) == ("2020-05", "2022-01")
    assert sum(value or 0 for value in drawn.values) == 2


def test_line_reads_an_integer_as_unix_time(reader: Engine) -> None:
    """An integer is read as Unix time, as the reports' epoch columns hold dates."""
    drawn = chart(reader, ChartAsk(ChartKind.LINE, "stamp"))

    assert (drawn.labels, drawn.values, drawn.left_out) == (["2020"], [1], 3)


def test_line_average_leaves_empty_periods_blank(reader: Engine) -> None:
    """An average over a period with no rows is blank, not 0."""
    drawn = chart(reader, ChartAsk(ChartKind.LINE, "day", "n", Measure.AVERAGE))

    assert drawn.values == [3.0, None, 1.0]


def test_bar_reads_genres_holding_quotes_and_backslashes(tmp_path: Path) -> None:
    """A genre holding a quote or a backslash is a name of its own, not malformed JSON."""
    engine = made_reader(
        tmp_path, TABLE, ROWS, r"""INSERT INTO t (genres) VALUES ('Say "Hi", C:\Games')"""
    )
    drawn = chart(engine, ChartAsk(ChartKind.BAR, "genres"))
    engine.dispose()

    assert (drawn.labels, drawn.values) == (
        ["Indie", "(blank)", "Action", "C:\\Games", 'Say "Hi"'],
        [3, 1, 1, 1, 1],
    )


def test_bar_measures_leave_out_text_in_a_number_column(tmp_path: Path) -> None:
    """Text in the measured column is no number: left out of an average, and counted."""
    engine = made_reader(
        tmp_path, TABLE, ROWS, "INSERT INTO t (kind, n) VALUES ('game', 'n/a'), ('game', '')"
    )
    drawn = chart(engine, ChartAsk(ChartKind.BAR, "kind", "n", Measure.AVERAGE))
    engine.dispose()

    assert dict(zip(drawn.labels, drawn.values, strict=True))["game"] == 2.0
    assert (drawn.rows, drawn.left_out) == (6, 3)


def test_line_measures_leave_out_text_in_a_number_column(tmp_path: Path) -> None:
    """A dated row whose measured column holds text is left out of the average, and counted."""
    engine = made_reader(
        tmp_path, TABLE, ROWS, "INSERT INTO t (day, n) VALUES ('2020-06-01', 'n/a')"
    )
    drawn = chart(engine, ChartAsk(ChartKind.LINE, "day", "n", Measure.AVERAGE))
    engine.dispose()

    assert (drawn.labels, drawn.values) == (["2020", "2021", "2022"], [3.0, None, 1.0])
    assert drawn.left_out == 3


def test_line_leaves_out_what_is_no_date(tmp_path: Path) -> None:
    """Digits alone, a time alone, and a Unix time before the year 1 are no dates: left out."""
    engine = made_reader(
        tmp_path,
        TABLE,
        ROWS,
        "INSERT INTO t (day, stamp) VALUES ('2020', NULL), ('12:00', NULL), (NULL, -62167219201)",
    )
    by_day = chart(engine, ChartAsk(ChartKind.LINE, "day"))
    by_stamp = chart(engine, ChartAsk(ChartKind.LINE, "stamp", by=Period.MONTH))
    engine.dispose()

    assert (by_day.labels, by_day.values, by_day.left_out) == (
        ["2020", "2021", "2022"],
        [1, 0, 1],
        5,
    )
    assert (by_stamp.labels, by_stamp.values, by_stamp.left_out) == (["2020-01"], [1], 6)


def test_line_refuses_too_many_periods(tmp_path: Path) -> None:
    """A span of more months than a line shows is refused, saying what to do instead."""
    engine = made_reader(tmp_path, TABLE, ROWS, "INSERT INTO t (day) VALUES ('1000-01-01')")
    columns = grid_columns(engine, "t", report=None)
    message = (
        "the dates span 12,265 months, from 1000-01 to 2022-01; a line chart shows at most 1,200:"
        " chart them by year, or filter them"
    )

    with pytest.raises(QueryError, match=message):
        read_chart(
            engine,
            "t",
            columns,
            ChartAsk(ChartKind.LINE, "day", by=Period.MONTH),
            where="",
            order="",
        )
    by_year = read_chart(engine, "t", columns, ChartAsk(ChartKind.LINE, "day"), where="", order="")
    engine.dispose()

    assert len(by_year.labels) == 1023


def test_scatter_keeps_the_grids_order(reader: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """The grid's order chooses the points shown; each names its row's app."""
    monkeypatch.setattr("steam_manager.browse.chart.MOST_POINTS", 2)
    drawn = chart(reader, ChartAsk(ChartKind.SCATTER, "score", "n"), order="n DESC")

    assert drawn.points == [Point(0.0, 3, 1, "A"), Point(5.0, 2, 3, "C")]
    assert (drawn.more, drawn.left_out, drawn.labels) == (1, 1, [])


def test_scatter_counts_without_working_out_the_columns(tmp_path: Path) -> None:
    """A wide report's column neither charted nor filtered costs nothing: here, it would fail."""
    padding = ", ".join(f"0 AS c{number}" for number in range(64))
    engine = made_reader(
        tmp_path,
        "CREATE TABLE t (n INTEGER PRIMARY KEY, m INTEGER, x INTEGER)",
        "INSERT INTO t VALUES (1, 2, -9223372036854775808), (2, 4, 5), (3, 6, 6)",
        f"CREATE VIEW wide AS SELECT {padding}, n, m, abs(x) AS distance FROM t ORDER BY n",  # noqa: S608  # the test's own
    )
    columns = grid_columns(engine, "wide", report=None)

    ask = ChartAsk(ChartKind.SCATTER, "n", "m")
    drawn = read_chart(engine, "wide", columns, ask, where="n < 3", order="")

    engine.dispose()
    assert (drawn.rows, drawn.points) == (2, [Point(1, 2, None, None), Point(2, 4, None, None)])


@pytest.mark.parametrize(
    ("span", "bins", "whole", "step"),
    [
        (100, 20, False, 5),
        (2, 20, True, 1),
        (0.37, 10, False, 0.05),
        (130, 20, False, 10),
        (0, 20, False, 1),
    ],
)
def test_nice_step(span: float, bins: int, whole: bool, step: float) -> None:  # noqa: FBT001  # pytest passes it
    """A bin's width is the span over the bins, rounded up to 1, 2 or 5 times a power of 10."""
    assert nice_step(span, bins, whole=whole) == step


@pytest.mark.parametrize(
    "ask",
    [
        ChartAsk(ChartKind.BAR, "kind"),
        ChartAsk(ChartKind.HISTOGRAM, "score"),
        ChartAsk(ChartKind.LINE, "day"),
        ChartAsk(ChartKind.SCATTER, "score", "n"),
    ],
)
def test_every_kind_of_no_rows_is_empty(reader: Engine, ask: ChartAsk) -> None:
    """A filter that keeps no rows draws nothing, and raises nothing."""
    drawn = chart(reader, ask, where="0")

    assert (drawn.labels, drawn.values, drawn.points, drawn.rows) == ([], [], [], 0)


def test_a_large_grid_sends_at_most_its_limits(tmp_path: Path) -> None:
    """A grid of 20,000 rows gives 5,000 points and 50 bars, and says how many more it has."""
    engine = made_reader(
        tmp_path,
        "CREATE TABLE big (appid INTEGER, name TEXT, score REAL, n INTEGER)",
        "INSERT INTO big WITH RECURSIVE c(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM c"
        " WHERE i < 20000) SELECT i, 'app ' || i, i * 1.5, i % 7 FROM c",
    )
    columns = grid_columns(engine, "big", report=None)
    points = read_chart(
        engine, "big", columns, ChartAsk(ChartKind.SCATTER, "score", "n"), where="", order=""
    )
    bars = read_chart(engine, "big", columns, ChartAsk(ChartKind.BAR, "name"), where="", order="")
    engine.dispose()

    assert (len(points.points), points.more) == (MOST_POINTS, 20000 - MOST_POINTS)
    assert (len(bars.labels), bars.more) == (MOST_BARS, 20000 - MOST_BARS)


@pytest.mark.parametrize(
    ("ask", "message"),
    [
        (ChartAsk(ChartKind.BAR, ""), "choose the column to chart"),
        (ChartAsk(ChartKind.BAR, "nope"), "t has no column 'nope'"),
        (
            ChartAsk(ChartKind.HISTOGRAM, "name"),
            "name isn't a number column: a histogram needs one",
        ),
        (
            ChartAsk(ChartKind.SCATTER, "score", "name"),
            "name isn't a number column: a scatter chart needs two",
        ),
        (ChartAsk(ChartKind.SCATTER, "score"), "choose the number column for the y axis"),
        (ChartAsk(ChartKind.BAR, "kind", measure=Measure.SUM), "choose the number column to sum"),
        (
            ChartAsk(ChartKind.BAR, "kind", "name", Measure.AVERAGE),
            "name isn't a number column: an average needs one",
        ),
        (
            ChartAsk(ChartKind.LINE, "custom_lists"),
            "custom_lists is a list column: a line chart needs dates",
        ),
        (ChartAsk(ChartKind.LINE, "flag"), "flag is a flag column: a line chart needs dates"),
    ],
)
def test_read_chart_refuses(reader: Engine, ask: ChartAsk, message: str) -> None:
    """A chart the grid's columns can't draw is refused, saying why."""
    with pytest.raises(QueryError) as refused:
        chart(reader, ask)

    assert str(refused.value) == message


def test_read_chart_refuses_an_unknown_grid(reader: Engine) -> None:
    """A name that is no table or report is refused before it reaches any SQL, as a page's is."""
    columns = grid_columns(reader, "t", report=None)

    with pytest.raises(QueryError, match="no table or report 'nope'"):
        read_chart(reader, "nope", columns, ChartAsk(ChartKind.BAR, "kind"), where="", order="")


def test_chart_ask() -> None:
    """The address's text becomes a chart, with its defaults; no kind means no chart yet."""
    assert chart_ask({}) is None
    assert chart_ask({"kind": "", "x": "kind"}) is None
    assert chart_ask(
        {"kind": "bar", "x": "kind", "measure": "", "bins": "", "by": ""}
    ) == ChartAsk(ChartKind.BAR, "kind")
    assert chart_ask(
        {"kind": "line", "x": "day", "y": "n", "measure": "avg", "bins": "50", "by": "month"}
    ) == ChartAsk(ChartKind.LINE, "day", "n", Measure.AVERAGE, 50, Period.MONTH)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"kind": "pie"}, "the kind takes bar, histogram, line or scatter, not 'pie'"),
        ({"kind": "bar", "measure": "max"}, "the measure takes count, sum or avg, not 'max'"),
        ({"kind": "line", "by": "day"}, "by takes year or month, not 'day'"),
        ({"kind": "histogram", "bins": "7"}, "bins takes 10, 20 or 50, not '7'"),
    ],
)
def test_chart_ask_refuses_what_it_doesnt_offer(params: dict[str, str], message: str) -> None:
    """A value the page doesn't offer is refused, naming those it takes."""
    with pytest.raises(QueryError) as refused:
        chart_ask(params)

    assert str(refused.value) == message


def test_read_chart_refuses_a_bad_fragment(reader: Engine) -> None:
    """A filter holding a second statement is refused before anything runs."""
    with pytest.raises(FragmentError, match="the filter"):
        chart(reader, ChartAsk(ChartKind.BAR, "kind"), where="1; DELETE FROM t")


def test_read_chart_stops_at_the_limit(reader: Engine) -> None:
    """A chart whose filter runs on is interrupted at its time limit, and says so."""
    forever = (
        "n IN (WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)"
        " SELECT x FROM c WHERE x < 0)"
    )
    columns = grid_columns(reader, "t", report=None)
    started = time.monotonic()

    with pytest.raises(QueryError, match=r"longer than 0\.2 s"):
        read_chart(
            reader,
            "t",
            columns,
            ChartAsk(ChartKind.BAR, "kind"),
            where=forever,
            order="",
            seconds=0.2,
        )

    assert time.monotonic() - started < 5
