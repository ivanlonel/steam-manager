"""Tests for reading a page of a table or a report, filtered and ordered by the user."""

import time
from contextlib import closing
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    MetaData,
    Table,
    Text,
    create_engine,
    insert,
    text,
)
from sqlalchemy.exc import DatabaseError, OperationalError

from steam_manager.browse.grid import (
    BUILT_IN,
    DEFAULT_COLUMNS,
    EVERY_ROW,
    LIST_COLUMNS,
    PAGE_SIZES,
    QUERY_SECONDS,
    ColumnKind,
    GridColumn,
    Page,
    column_filter,
    filtered_appids,
    grid_columns,
    grid_presets,
    guarded,
    list_values,
    open_reader,
    read_page,
    select_text,
    shown_columns,
    sorted_appids,
)
from steam_manager.browse.sql import FragmentError, QueryError
from steam_manager.db.reports import create_views, reports
from steam_manager.db.schema import SteamBase
from steam_manager.presets import GridPreset
from steam_manager.profiles import Settings
from steam_manager.steam.community import INDIVIDUAL_BASE
from tests.steam_manager._database import first_opened
from tests.steam_manager.db.reports._parity import notebook_view, report_database
from tests.steam_manager.db.reports._samples import OWNED as OWNED_APPS
from tests.steam_manager.db.reports._samples import TRACKED

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from sqlalchemy import Engine

    from tests.steam_manager.db.reports._parity import Sample

ROWS = 7
"""The rows of the test table: n from 1 to 7."""


@pytest.fixture(name="path")
def path_fixture(tmp_path: Path) -> Path:
    """
    Write a small database: a table of each column kind, and a view over it.

    :param tmp_path: The folder.
    :return: The database file.
    """
    path = tmp_path / "small.sqlite"
    metadata = MetaData()
    table = Table(
        "t",
        metadata,
        Column("n", Integer, primary_key=True),
        Column("r", Float),
        Column("b", Boolean),
        Column("s", Text),
        Column("vr_support.vrhmd", Integer),
    )
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            insert(table),
            [
                {"n": n, "r": n / 2, "b": n % 2 == 0, "s": f"name {n}", "vr_support.vrhmd": n % 3}
                for n in range(1, ROWS + 1)
            ],
        )
        connection.exec_driver_sql("CREATE VIEW v AS SELECT * FROM t")
        connection.exec_driver_sql(
            "CREATE VIEW many AS WITH RECURSIVE c(x) AS"
            " (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 60) SELECT x FROM c"
        )
    engine.dispose()
    return path


@pytest.fixture(name="reader")
def reader_fixture(path: Path) -> Generator[Engine]:
    """
    Open the small database read-only.

    :param path: The database file.
    :yield: Its reader.
    """
    engine = open_reader(path)
    yield engine
    engine.dispose()


@pytest.fixture(name="lists")
def lists_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Open, read-only, a database whose table ``l`` holds a list column of each shape.

    :param tmp_path: The folder.
    :yield: Its reader.
    """
    path = tmp_path / "lists.sqlite"
    made = create_engine(f"sqlite:///{path.as_posix()}")
    with made.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE l (n INTEGER PRIMARY KEY, custom_lists TEXT, genres TEXT)"
        )
        connection.exec_driver_sql(
            'INSERT INTO l VALUES (1, \'["Co-op", "Later"]\', \'["Action", "Indie"]\'),'
            " (2, '[\"Later\"]', '[\"Action\"]'), (3, NULL, NULL),"
            " (4, '[]', '[\"Casual\", \"Action RPG\"]')"
        )
    made.dispose()
    engine = open_reader(path)
    yield engine
    engine.dispose()


@pytest.fixture(name="apps")
def apps_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Open, read-only, a database whose table ``a`` names apps, some twice, some by no appid.

    :param tmp_path: The folder.
    :yield: Its reader.
    """
    path = tmp_path / "apps.sqlite"
    made = create_engine(f"sqlite:///{path.as_posix()}")
    with made.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE a (appid, k INTEGER)")
        connection.exec_driver_sql(
            "INSERT INTO a VALUES (620, 1), (440, 2), (620, 3), (NULL, 4), (0, 5), (-5, 6),"
            " ('x', 7), (730, 8)"
        )
        connection.exec_driver_sql("CREATE TABLE s (name TEXT)")
    made.dispose()
    engine = open_reader(path)
    yield engine
    engine.dispose()


def page(reader: Engine, where: str = "", order: str = "", seconds: float = QUERY_SECONDS) -> Page:
    """
    Read the first page of the table, 25 rows at most.

    :param reader: The reader.
    :param where: The filter.
    :param order: The order.
    :param seconds: How long it may run.
    :return: The page.
    """
    return read_page(reader, "t", where=where, order=order, page=1, size=25, seconds=seconds)


def test_read_page_pages_and_counts(reader: Engine) -> None:
    """A page holds its share of the matching rows, in order, and counts them all."""
    found = read_page(reader, "v", where="n >= 3", order='"n" DESC', page=2, size=25)

    assert found.total == 5
    assert not found.rows
    first = page(reader, where="n >= 3", order='"n" DESC')
    assert [row[0] for row in first.rows] == [7, 6, 5, 4, 3]
    assert first.columns == ["n", "r", "b", "s", "vr_support.vrhmd"]


def test_read_page_limits_the_page(reader: Engine) -> None:
    """A page holds at most its size of rows, from its offset; the count holds them all."""
    found = read_page(reader, "many", where="", order="x", page=3, size=PAGE_SIZES[0])

    assert [row[0] for row in found.rows] == list(range(51, 61))
    assert found.total == 60


def test_read_page_reads_every_row_at_size_0(reader: Engine) -> None:
    """The size the grid offers as All reads every row the filter keeps, in order."""
    found = read_page(reader, "many", where="", order="x", page=1, size=EVERY_ROW)

    assert [row[0] for row in found.rows] == list(range(1, 61))
    assert found.total == 60


def test_read_page_refuses_every_row_past_the_cell_budget(reader: Engine) -> None:
    """All is refused, with what to do, when its rows times its columns pass the budget."""
    with pytest.raises(QueryError, match="60 rows of 1 column"):
        read_page(
            reader, "many", where="", order="", page=1, size=EVERY_ROW, columns=["x"], cells=59
        )

    found = read_page(
        reader, "many", where="", order="", page=1, size=EVERY_ROW, columns=["x"], cells=60
    )
    assert len(found.rows) == 60


def test_read_page_counts_every_column_against_the_budget(reader: Engine) -> None:
    """With no columns asked, the budget counts every column the page would hold."""
    whole = read_page(reader, "t", where="", order="", page=1, size=EVERY_ROW)
    cells = whole.total * len(whole.columns)

    with pytest.raises(QueryError, match=f"{whole.total} rows of {len(whole.columns)} columns"):
        read_page(reader, "t", where="", order="", page=1, size=EVERY_ROW, cells=cells - 1)


def test_read_page_reads_only_the_columns_asked(reader: Engine) -> None:
    """Asked for some columns, a page holds those alone, and counts every matching row."""
    found = read_page(reader, "v", where="n >= 3", order="", page=1, size=25, columns=["n"])

    assert found.columns == ["n"]
    assert found.total == 5


def test_read_page_counts_without_working_out_the_columns(tmp_path: Path) -> None:
    """A wide report's column neither shown nor filtered costs nothing: here, it would fail."""
    padding = ", ".join(f"0 AS c{number}" for number in range(64))
    reader = made_reader(
        tmp_path,
        "CREATE TABLE t (n INTEGER PRIMARY KEY, x INTEGER)",
        "INSERT INTO t VALUES (1, -9223372036854775808), (2, 5), (3, 6)",
        f"CREATE VIEW wide AS SELECT {padding}, n, abs(x) AS distance FROM t ORDER BY n",  # noqa: S608  # the test's own
    )

    found = read_page(reader, "wide", columns=["n"], where="n < 3", order="", page=1, size=100)

    reader.dispose()
    assert (found.total, found.rows) == (2, [(1,), (2,)])


def test_read_page_refuses_an_unknown_column(reader: Engine) -> None:
    """A column the table doesn't have is refused, not read as a string, as SQLite would."""
    with pytest.raises(QueryError, match="t has no column 'nope'"):
        read_page(reader, "t", where="", order="", page=1, size=25, columns=["nope"])


def test_read_page_refuses_other_sizes(reader: Engine) -> None:
    """Only the sizes the grid offers are read."""
    with pytest.raises(QueryError, match="page size"):
        read_page(reader, "t", where="", order="", page=1, size=1_000_000)
    with pytest.raises(QueryError, match="page"):
        read_page(reader, "t", where="", order="", page=0, size=25)


def test_read_page_keeps_colons_and_question_marks_in_strings(reader: Engine) -> None:
    """Text the user quotes reaches SQLite as typed, never as a parameter."""
    found = page(reader, where="s != ':x ?' AND s != '%s'")

    assert found.total == ROWS


@pytest.mark.parametrize(
    "where",
    [
        "1) UNION SELECT sql FROM sqlite_schema --",
        "1; DELETE FROM t",
        "(SELECT writefile('x', 1))",
        "n = load_extension('x')",
        "n IN (SELECT 1) OR (SELECT 1 FROM t WHERE (n = 1)) -- )",
        "1) UNION SELECT n, r, b, s, 0 FROM t WHERE (1",
        "1) UNION SELECT cid, 0, 0, name, 0 FROM pragma_table_info('t') WHERE (1",
    ],
)
def test_read_page_refuses_writes_and_escapes(path: Path, reader: Engine, where: str) -> None:
    """A filter that escapes its place is refused, or reads; it never writes or drops the limit."""
    try:
        found = read_page(reader, "t", where=where, order="", page=1, size=25)
    except QueryError:
        pass
    else:
        assert len(found.rows) <= 25

    writer = create_engine(f"sqlite:///{path.as_posix()}")
    with writer.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM t")).scalar_one() == ROWS
    writer.dispose()
    assert not (path.parent / "x").exists()


def test_guarded_allows_only_reads(reader: Engine) -> None:
    """Under the guard, SQLite refuses anything but reading, a temporary table included."""
    with reader.connect() as connection:
        with (
            guarded(connection, seconds=None),
            pytest.raises(DatabaseError, match="not authorized"),
        ):
            connection.exec_driver_sql("CREATE TEMP TABLE x (a)")
        # Once the guard is gone, the connection is as it was.
        assert connection.exec_driver_sql("SELECT count(*) FROM t").scalar_one() == ROWS


def test_read_page_stops_at_the_limit(reader: Engine) -> None:
    """A query that runs on is interrupted at its time limit, and says so."""
    forever = (
        "n IN (WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)"
        " SELECT x FROM c WHERE x < 0)"
    )
    started = time.monotonic()

    with pytest.raises(QueryError, match=r"longer than 0\.2 s"):
        page(reader, where=forever, seconds=0.2)

    assert time.monotonic() - started < 5


def test_read_page_caps_one_value_at_16_mib(reader: Engine) -> None:
    """One value can't outgrow 16 MiB: built in one step, it would overshoot the time limit."""
    big = "length(randomblob(30000000)) > 0"

    with pytest.raises(QueryError, match="too big"):
        page(reader, where=big)

    with reader.connect() as connection:  # the cap goes with the guard
        assert connection.exec_driver_sql(f"SELECT {big}").scalar_one() == 1


def test_read_page_reports_sqlite_errors(reader: Engine) -> None:
    """SQLite's own message reaches the user."""
    with pytest.raises(QueryError, match="no such column: nope"):
        page(reader, where="nope = 1")


def test_read_page_refuses_a_bad_fragment(reader: Engine) -> None:
    """A fragment left open is refused before anything runs."""
    with pytest.raises(FragmentError, match="the order"):
        page(reader, order="n DESC; DROP TABLE t")


def test_read_page_refuses_unknown_names(reader: Engine) -> None:
    """A name that is neither a table nor a view never reaches SQL."""
    with pytest.raises(QueryError, match="no table or report"):
        read_page(reader, 'nope" --', where="", order="", page=1, size=25)


def test_open_reader_is_read_only(reader: Engine) -> None:
    """Nothing can be written through the reader."""
    with reader.connect() as connection, pytest.raises(OperationalError):
        connection.exec_driver_sql("INSERT INTO t (n) VALUES (100)")


def test_open_reader_takes_a_relative_path(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A database path relative to the working folder, as a relative data folder gives, opens."""
    monkeypatch.chdir(path.parent)

    engine = open_reader(path.relative_to(path.parent))
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT count(*) FROM t").scalar_one() == ROWS
    finally:
        engine.dispose()


def test_select_text_quotes_and_places_the_fragments() -> None:
    """The names are quoted, and each fragment sits on lines of its own."""
    assert select_text(
        "t", columns=["vr_support.vrhmd", "n"], where="n > 1 -- big", order="n"
    ) == ('SELECT "vr_support.vrhmd", "n" FROM "t"\nWHERE (\nn > 1 -- big\n)\nORDER BY n')
    assert select_text("t", columns=[], where=" ", order="") == 'SELECT * FROM "t"'


def test_grid_columns_of_a_table(reader: Engine) -> None:
    """A table's columns take their kind from their declared type."""
    assert grid_columns(reader, "t", report=None) == [
        GridColumn("n", ColumnKind.NUMBER),
        GridColumn("r", ColumnKind.NUMBER),
        GridColumn("b", ColumnKind.FLAG),
        GridColumn("s", ColumnKind.TEXT),
        GridColumn("vr_support.vrhmd", ColumnKind.NUMBER),
    ]


def test_grid_columns_reads_a_tables_list_names_as_text(tmp_path: Path) -> None:
    """Only a report's columns hold lists: a user's own table may hold plain text in ``tags``."""
    engine = made_reader(tmp_path, "CREATE TABLE mine (appid INTEGER, tags TEXT)")
    columns = grid_columns(engine, "mine", report=None)
    engine.dispose()

    assert columns == [
        GridColumn("appid", ColumnKind.NUMBER),
        GridColumn("tags", ColumnKind.TEXT),
    ]


def test_grid_columns_of_the_reports(tmp_path: Path) -> None:
    """A report's columns take their kind from the report, and its lists are lists."""
    path = tmp_path / "steam.sqlite"
    with first_opened(path) as engine:
        create_views(engine, home_country="BR")
    reader = open_reader(path)
    built = reports(home_country="BR")

    games = {
        column.name: column.kind
        for column in grid_columns(reader, "v_games", report=built["v_games"])
    }
    wishlist = {
        column.name: column.kind
        for column in grid_columns(reader, "v_wishlist", report=built["v_wishlist"])
    }
    app = {column.name: column.kind for column in grid_columns(reader, "app", report=None)}
    reader.dispose()

    assert games["owned"] is ColumnKind.FLAG
    assert games["price"] is ColumnKind.NUMBER
    assert games["name"] is ColumnKind.TEXT
    assert games["custom_lists"] is ColumnKind.LIST
    assert wishlist["genres"] is ColumnKind.LIST
    assert wishlist["store_categories"] is ColumnKind.LIST
    assert app["is_free"] is ColumnKind.FLAG
    assert list(games) == [
        column.name for column in reports(home_country="BR")["v_games"].selected_columns
    ]


def test_v_games_lists_are_list_columns(tmp_path: Path) -> None:
    """The tags, the user's own and the three language lists of v_games filter as lists."""
    path = tmp_path / "steam.sqlite"
    with first_opened(path) as engine:
        create_views(engine, home_country="BR")
    reader = open_reader(path)
    built = reports(home_country="BR")
    games = {
        column.name: column.kind
        for column in grid_columns(reader, "v_games", report=built["v_games"])
    }
    reader.dispose()

    lists = (
        "tags",
        "applied_tags",
        "interface_languages",
        "full_audio_languages",
        "subtitle_languages",
    )
    assert {name: games[name] for name in lists} == dict.fromkeys(lists, ColumnKind.LIST)


def test_list_values_of_v_games_tags(tmp_path: Path) -> None:
    """The tags filter offers each tag v_games lists, once, sorted."""
    path = tmp_path / "steam.sqlite"
    with first_opened(path) as engine:
        create_views(engine, home_country="BR")
        with engine.begin() as connection:
            for statement in (
                "INSERT INTO app (appid) VALUES (70), (620)",
                "INSERT INTO app_review_total VALUES (70, 1, 0, 1), (620, 1, 0, 1)",
                "INSERT INTO tag VALUES (1, 'Puzzle'), (2, 'Co-op')",
                "INSERT INTO app_tag VALUES (620, 1, 10), (620, 2, 20), (70, 1, 5)",
            ):
                connection.exec_driver_sql(statement)
    reader = open_reader(path)

    found = list_values(reader, "v_games", "tags")

    reader.dispose()
    assert found == ["Co-op", "Puzzle"]


def test_list_columns_are_report_columns() -> None:
    """Every list column is a column of some report."""
    names = {
        column.name
        for report in reports(home_country="BR").values()
        for column in report.selected_columns
    }
    assert set(LIST_COLUMNS) <= names


def test_default_columns_exist() -> None:
    """Every default column is a column of its report or its table, named once."""
    every = {name: table.columns for name, table in SteamBase.metadata.tables.items()} | {
        name: report.selected_columns for name, report in reports(home_country="BR").items()
    }
    for name, defaults in DEFAULT_COLUMNS.items():
        assert set(defaults) <= {column.name for column in every[name]}, name
        assert len(set(defaults)) == len(defaults), name


def test_the_wishlist_alone_shows_what_missing_dlc_costs_at_first() -> None:
    """It helps to judge what to buy next; a preset of the games shows it once the user asks."""
    amount = "missing_dlc_price_in_cents"
    wishlist = DEFAULT_COLUMNS["v_wishlist"]
    presets = [preset.columns or () for preset in BUILT_IN["v_games"].values()]

    assert wishlist[wishlist.index("date_added") + 1] == amount
    assert not any(amount in shown for shown in (DEFAULT_COLUMNS["v_games"], *presets))


def test_owned_alone_shows_the_library_collections() -> None:
    """They group the games of the library; another grid shows them once the user asks."""
    presets = {name: preset.columns or () for name, preset in BUILT_IN["v_games"].items()}
    owned = presets.pop("Owned")

    assert owned[owned.index("last_playtime") + 1] == "library_collections"
    others = (*DEFAULT_COLUMNS.values(), *presets.values())
    assert not any("library_collections" in shown for shown in others)


@pytest.mark.parametrize("table", ["package", "app_info"])
def test_a_grid_hides_the_contents_at_first(tmp_path: Path, table: str) -> None:
    """All that Steam tells of a package or an app is long: it shows once the user asks for it."""
    path = tmp_path / "steam.sqlite"
    with first_opened(path):
        reader = open_reader(path)
        columns = grid_columns(reader, table, report=None)
        reader.dispose()

    names = [column.name for column in columns]
    assert shown_columns(table, columns, ["contents"]) == ["contents"]
    assert [*shown_columns(table, columns, None), "contents"] == names


def test_shown_columns() -> None:
    """Kept columns win in their order, in any case; then the defaults; then every column."""
    columns = [GridColumn(name, ColumnKind.TEXT) for name in ("appid", "name", "type", "x")]
    games = [
        GridColumn(column.name, ColumnKind.TEXT)
        for column in reports(home_country="BR")["v_games"].selected_columns
    ]

    assert shown_columns("t", columns, ["x", "gone", "appid"]) == ["x", "appid"]
    assert shown_columns("t", columns, ["APPID", "X", "appid"]) == ["appid", "x"]
    assert shown_columns("t", columns, ["gone"]) == ["appid", "name", "type", "x"]
    assert shown_columns("t", columns, None) == ["appid", "name", "type", "x"]
    assert shown_columns("v_games", games, None) == list(DEFAULT_COLUMNS["v_games"])


NAME = GridColumn("name", ColumnKind.TEXT)
"""A text column."""
COUNT = GridColumn("n", ColumnKind.NUMBER)
"""A number column."""
OWNED = GridColumn("owned", ColumnKind.FLAG)
"""A flag column."""


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        (NAME, "50%_off", "\"name\" LIKE '%50\\%\\_off%' ESCAPE '\\'"),
        (NAME, "it's", "\"name\" LIKE '%it''s%' ESCAPE '\\'"),
        (NAME, ">= 2020-01-01", "\"name\" >= '2020-01-01'"),
        (COUNT, ">= 1000", '"n" >= 1000'),
        (COUNT, "5", '"n" = 5'),
        (COUNT, "<> 2.5", '"n" <> 2.5'),
        (OWNED, "yes", '"owned" = 1'),
        (OWNED, "no", 'coalesce("owned", 0) = 0'),
        (
            GridColumn("custom_lists", ColumnKind.LIST),
            "Co-op",
            "EXISTS (SELECT 1 FROM json_each(\"custom_lists\") WHERE value = 'Co-op')",
        ),
        (
            GridColumn("genres", ColumnKind.LIST),
            "Action",
            "EXISTS (SELECT 1 FROM json_each(\"genres\") WHERE value = 'Action')",
        ),
    ],
)
def test_column_filter(column: GridColumn, value: str, expected: str) -> None:
    """Each kind's header filter writes its SQL, with the name quoted and the text escaped."""
    assert column_filter(column, value) == expected


@pytest.mark.parametrize(
    ("column", "value"),
    [
        (COUNT, "abc"),
        (COUNT, "1 OR 1"),
        (COUNT, "nan"),
        (COUNT, ">= inf"),
        (COUNT, "\u0663"),  # ARABIC-INDIC DIGIT THREE, which SQLite would read as a name
        (COUNT, "\uff15"),  # FULLWIDTH DIGIT FIVE
        (OWNED, "maybe"),
    ],
)
def test_column_filter_refuses(column: GridColumn, value: str) -> None:
    """A value its column's kind can't take is refused, never passed on as SQL."""
    with pytest.raises(FragmentError, match=column.name):
        column_filter(column, value)


def test_column_filter_runs(reader: Engine, lists: Engine) -> None:
    """Each kind's SQL selects the rows it promises when it runs."""

    def matching(engine: Engine, name: str, column: GridColumn, value: str) -> list[object]:
        where = column_filter(column, value)
        found = read_page(engine, name, where=where, order='"n"', page=1, size=25)
        return [row[0] for row in found.rows]

    assert matching(reader, "t", GridColumn("s", ColumnKind.TEXT), "e 7") == [7]
    assert matching(reader, "t", GridColumn("s", ColumnKind.TEXT), ">= name 5") == [5, 6, 7]
    assert matching(reader, "t", COUNT, ">= 6") == [6, 7]
    assert matching(reader, "t", GridColumn("r", ColumnKind.NUMBER), "3.5") == [7]
    assert matching(reader, "t", GridColumn("b", ColumnKind.FLAG), "yes") == [2, 4, 6]
    assert matching(reader, "t", GridColumn("b", ColumnKind.FLAG), "no") == [1, 3, 5, 7]
    assert matching(reader, "t", GridColumn("vr_support.vrhmd", ColumnKind.NUMBER), "0") == [3, 6]
    assert matching(lists, "l", GridColumn("custom_lists", ColumnKind.LIST), "Co-op") == [1]
    assert matching(lists, "l", GridColumn("custom_lists", ColumnKind.LIST), "Later") == [1, 2]
    assert matching(lists, "l", GridColumn("genres", ColumnKind.LIST), "Action") == [1, 2]


def test_list_values(lists: Engine) -> None:
    """A list column offers each name it holds once, sorted."""
    assert list_values(lists, "l", "custom_lists") == ["Co-op", "Later"]
    assert list_values(lists, "l", "genres") == ["Action", "Action RPG", "Casual", "Indie"]


@pytest.mark.parametrize(
    "name", ["Co-op, later", 'The "best"', "it's <b>x</b>", "já zerei", " spaces at its ends "]
)
def test_a_collections_name_filters_as_it_was_typed(tmp_path: Path, name: str) -> None:
    """Steam takes any name, and the same one twice: the header offers it once, for both."""
    sample: Sample = {
        "app": [{"appid": 70}, {"appid": 400}, {"appid": 620}],
        "library_collection_app": [
            {"appid": 620, "collectionid": "uc-AAAAAAAAAAAA", "collection": name},
            {"appid": 620, "collectionid": "uc-BBBBBBBBBBBB", "collection": name},
            {"appid": 400, "collectionid": "uc-BBBBBBBBBBBB", "collection": name},
        ],
    }
    report_database(tmp_path, sample, home_country="BR").close()
    engine = open_reader(tmp_path / "steam.sqlite")
    where = column_filter(GridColumn("library_collections", ColumnKind.LIST), name)

    offered = list_values(engine, "v_games", "library_collections")
    kept = filtered_appids(engine, "v_games", where=where)
    engine.dispose()

    assert offered == [name]
    assert kept == [400, 620]


def made_reader(tmp_path: Path, *statements: str) -> Engine:
    """
    Make a database with some SQL, then open it read-only.

    :param tmp_path: The folder.
    :param statements: The SQL that makes it.
    :return: Its reader, for the test to dispose of.
    """
    path = tmp_path / "made.sqlite"
    made = create_engine(f"sqlite:///{path.as_posix()}")
    with made.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
    made.dispose()
    return open_reader(path)


def test_list_values_reports_sqlite_errors(tmp_path: Path) -> None:
    """A list column holding something other than JSON fails with SQLite's own message."""
    engine = made_reader(
        tmp_path, "CREATE TABLE l (custom_lists TEXT)", "INSERT INTO l VALUES ('not json')"
    )

    with pytest.raises(QueryError, match="malformed JSON"):
        list_values(engine, "l", "custom_lists")
    engine.dispose()


def test_list_values_stops_at_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Listing the names of a report that runs on is interrupted at its time limit."""
    monkeypatch.setattr("steam_manager.browse.grid.QUERY_SECONDS", 0.2)
    engine = made_reader(
        tmp_path,
        "CREATE VIEW endless AS WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)"
        " SELECT '[\"Action\"]' AS genres FROM c",
    )

    with pytest.raises(QueryError, match=r"longer than 0\.2 s"):
        list_values(engine, "endless", "genres")
    engine.dispose()


def test_list_values_refuses_a_column_the_grid_lacks(reader: Engine) -> None:
    """A list column's name on a grid without that column offers nothing, not the name as text."""
    with pytest.raises(QueryError, match="genres"):
        list_values(reader, "t", "genres")


@pytest.mark.parametrize(("name", "column"), [("l", "n"), ("nope", "genres")])
def test_list_values_refuses(lists: Engine, name: str, column: str) -> None:
    """Only a list column, of a table or report the database holds, offers values."""
    with pytest.raises(QueryError):
        list_values(lists, name, column)


def test_filtered_appids_keeps_what_the_filter_keeps(apps: Engine) -> None:
    """Each app the filter keeps comes once, in order, and only those."""
    assert filtered_appids(apps, "a", where="k <= 3 OR k = 8") == [440, 620, 730]
    assert filtered_appids(apps, "a", where="k = 2") == [440]


def test_filtered_appids_skips_what_names_no_app(apps: Engine) -> None:
    """NULL, zero, a negative number and text name no app, and are left out."""
    assert filtered_appids(apps, "a", where="") == [440, 620, 730]
    assert filtered_appids(apps, "a", where="k BETWEEN 4 AND 7") == []


def test_filtered_appids_refuses_a_grid_without_appid(apps: Engine) -> None:
    """A table or report with no appid column names no app to organize."""
    with pytest.raises(QueryError, match=r"^s has no appid column$"):
        filtered_appids(apps, "s", where="")


def test_filtered_appids_refuses_unknown_names(apps: Engine) -> None:
    """A name that is neither a table nor a view never reaches SQL."""
    with pytest.raises(QueryError, match="no table or report"):
        filtered_appids(apps, 'nope" --', where="")


def test_filtered_appids_refuses_a_bad_filter(apps: Engine) -> None:
    """A filter holding a second statement is refused before anything runs."""
    with pytest.raises(FragmentError, match="the filter"):
        filtered_appids(apps, "a", where="1; DROP TABLE a")


def test_filtered_appids_can_refuse_a_quoted_name_no_column_has(apps: Engine) -> None:
    """SQLite reads one as a string, which a grid shows as no rows; a match would act on them."""
    assert filtered_appids(apps, "a", where='"kk" = 2') == []

    with pytest.raises(QueryError) as caught:
        filtered_appids(apps, "a", where='"kk" = 2', strict=True)

    assert str(caught.value) == 'no such column: "kk"'
    assert filtered_appids(apps, "a", where='"k" = 2', strict=True) == [440]
    assert filtered_appids(apps, "a", where='"kk" = 2') == []  # the connection is as it was


def test_filtered_appids_stops_at_the_limit(apps: Engine) -> None:
    """A filter that runs on is interrupted at its time limit, and says so."""
    forever = (
        "k IN (WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)"
        " SELECT x FROM c WHERE x < 0)"
    )
    started = time.monotonic()

    with pytest.raises(QueryError, match=r"longer than 0\.2 s"):
        filtered_appids(apps, "a", where=forever, seconds=0.2)

    assert time.monotonic() - started < 5


@pytest.fixture(name="listed")
def listed_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Open, read-only, a database whose table ``w`` holds four apps, each with its place.

    :param tmp_path: The folder.
    :yield: Its reader.
    """
    path = tmp_path / "listed.sqlite"
    made = create_engine(f"sqlite:///{path.as_posix()}")
    with made.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE w (appid INTEGER, place INTEGER, score REAL)")
        connection.exec_driver_sql(
            "INSERT INTO w VALUES (620, 1, 0.9), (440, 3, 0.5), (570, 2, 0.5), (730, 4, NULL)"
        )
    made.dispose()
    engine = open_reader(path)
    yield engine
    engine.dispose()


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("score DESC", [620, 570, 440, 730]),
        ("score", [730, 570, 440, 620]),  # SQLite puts blanks first when ascending
        ("score NULLS LAST", [570, 440, 620, 730]),
        ('"score" DESC, appid DESC', [620, 570, 440, 730]),
        ("score DESC -- the best first", [620, 570, 440, 730]),
    ],
)
def test_sorted_appids_orders_every_app(listed: Engine, order: str, expected: list[int]) -> None:
    """Every app comes in the user's order, the tied ones by the column that breaks ties."""
    assert sorted_appids(listed, "w", order=order, ties="place") == expected


@pytest.mark.parametrize(
    ("order", "message"),
    [
        ('"scor" DESC', "no such column"),  # elsewhere SQLite reads it as text, sorting nothing
        ("scor DESC", "no such column"),
        ("score LIMIT 2", "no such column"),  # the column breaking ties is no number of rows
        ("score; DROP TABLE w", "the order holds a ';'"),
        ("  ", "the order is empty"),
        ("(SELECT appid", "the order leaves a parenthesis open"),
    ],
)
def test_sorted_appids_refuses_a_bad_order(listed: Engine, order: str, message: str) -> None:
    """An order that would sort nothing, or leave apps out, is an error rather than a surprise."""
    with pytest.raises(QueryError, match=message):
        sorted_appids(listed, "w", order=order, ties="place")


def test_sorted_appids_never_proposes_to_sort_by_a_string(listed: Engine) -> None:
    """SQLite proposes single quotes for an unknown name, which would sort by a constant."""
    with pytest.raises(QueryError) as caught:
        sorted_appids(listed, "w", order='"scor" DESC', ties="place")

    assert str(caught.value) == 'no such column: "scor"'


def test_sorted_appids_leaves_the_grids_reading_of_names(listed: Engine) -> None:
    """Only a sort refuses a quoted name no column has: the connection goes back as it was."""
    with pytest.raises(QueryError):
        sorted_appids(listed, "w", order='"scor"', ties="place")

    assert read_page(listed, "w", where="\"scor\" = 'scor'", order="", page=1, size=25).total == 4


def test_sorted_appids_stops_at_the_limit(listed: Engine) -> None:
    """An order that runs on is interrupted at its time limit, and says so."""
    forever = (
        "(WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c)"
        " SELECT count(*) FROM c WHERE x < 0)"
    )

    with pytest.raises(QueryError, match=r"longer than 0\.2 s"):
        sorted_appids(listed, "w", order=forever, ties="place", seconds=0.2)


def test_sorted_appids_refuses_unknown_names(listed: Engine) -> None:
    """A name that is neither a table nor a view never reaches SQL."""
    with pytest.raises(QueryError, match="no table or report"):
        sorted_appids(listed, "nope", order="appid", ties="place")


ACCOUNT: Final[Sample] = {
    **OWNED_APPS,  # 70 and 620
    "followed_app": [{"appid": 620}],
    "ignored_app": [{"appid": 70, "reason": "owned elsewhere"}],
    "playtime": [*OWNED_APPS["playtime"], {"appid": 625, "playtime_forever": 12}],  # not owned
}
"""Apps on each of the account's lists that Steam keeps."""

LISTS: Final[Sample] = {
    **ACCOUNT,
    **TRACKED,  # 620
    "custom_list_app": [*TRACKED["custom_list_app"], {"custom_list": "Co-op", "appid": 999}],
}
"""Those, Portal 2 tracked, and 999 in a custom list alone, which no sync fetched."""

NOTEBOOK_LISTS: Final = {"Owned": "v_owned", "Ignored": "v_ignored", "Followed": "v_followed"}
"""The built-in presets that stand for one of the notebook's views, and that view."""


def test_built_in_presets_keep_what_their_lists_hold(tmp_path: Path) -> None:
    """Each built-in preset keeps the apps of the notebook's view, or of the user's tables."""
    with closing(report_database(tmp_path, LISTS, home_country="BR")) as connection:
        games = {
            name
            for (name,) in connection.execute("SELECT name FROM pragma_table_xinfo('v_games')")
        }
        found = {
            name: connection.execute(
                select_text("v_games", columns=["appid"], where=preset.where, order=preset.order)
            ).fetchall()
            for name, preset in BUILT_IN["v_games"].items()
        }
        tracked = connection.execute(
            "SELECT appid FROM tracked_app UNION SELECT appid FROM custom_list_app ORDER BY appid"
        ).fetchall()
    listed = {
        name: {row["appid"] for row in notebook_view(view, ACCOUNT).rows}
        for name, view in NOTEBOOK_LISTS.items()
    }

    kept = {name: {appid for (appid,) in rows} for name, rows in found.items()}
    assert kept == {**listed, "Tracked": {appid for (appid,) in tracked}}
    assert found == {
        "Followed": [(620,)],
        "Ignored": [(70,)],
        "Owned": [(70,), (620,)],
        "Tracked": [(620,), (999,)],
    }
    assert all(set(preset.columns) <= games for preset in BUILT_IN["v_games"].values())
    assert set(BUILT_IN) == {"v_games"}


def test_grid_presets_offer_the_built_in_ones_first() -> None:
    """A grid's presets are its built-in ones, then the user's, each set in its names' order."""
    settings = Settings(
        steamid=INDIVIDUAL_BASE + 1,
        home_country="BR",
        grid_presets=frozendict(
            {
                "v_games": frozendict({"short": GridPreset(where="1"), "Long": GridPreset()}),
                "t": frozendict({"Mine": GridPreset(order="n")}),
            }
        ),
    )

    assert list(grid_presets(settings, "v_games")) == [
        "Followed",
        "Ignored",
        "Owned",
        "Tracked",
        "Long",
        "short",
    ]
    assert grid_presets(settings, "t") == {"Mine": GridPreset(order="n")}
    assert grid_presets(settings, "v_wishlist") == {}
