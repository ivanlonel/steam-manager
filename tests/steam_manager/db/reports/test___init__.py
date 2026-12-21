"""Tests for writing the reports into the database as views."""

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import URL, Engine, create_engine, event, inspect, text

from steam_manager.db.engine import open_database
from steam_manager.db.reports import create_views, reports
from steam_manager.db.schema import SteamBase
from steam_manager.db.user_schema import upgrade_user_tables

if TYPE_CHECKING:
    from pathlib import Path

RETIRED_VIEWS: Final = ("v_owned", "v_ignored", "v_followed", "v_tracked", "v_app_scores")
"""Every report a release retired, written out so that the test doesn't read the list it checks."""


def test_every_report_becomes_a_view(tmp_path: Path) -> None:
    """Each report is written into the file under its own name."""
    engine = open_database(tmp_path / "steam.sqlite")
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)

    create_views(engine, home_country="BR")

    with engine.connect() as connection:
        views = set(inspect(connection).get_view_names())
    engine.dispose()
    assert views == set(reports(home_country="BR"))


def test_views_are_replaced_and_others_kept(tmp_path: Path) -> None:
    """An older release's view under a report's name is replaced; the user's own view stays."""
    engine = open_database(tmp_path / "steam.sqlite")
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE VIEW v_games AS SELECT 1 AS appid")
        connection.exec_driver_sql("CREATE VIEW v_mine AS SELECT appid FROM app")

    create_views(engine, home_country="BR")

    with engine.connect() as connection:
        found = inspect(connection)
        scores = [column["name"] for column in found.get_columns("v_games")]
        views = set(found.get_view_names())
    engine.dispose()
    assert "bayes_avg" in scores
    assert "v_mine" in views


def test_the_retired_reports_views_go_and_the_users_stay(tmp_path: Path) -> None:
    """The views of the retired reports go; the user's own view stays."""
    engine = open_database(tmp_path / "steam.sqlite")
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    create_views(engine, home_country="BR")
    with engine.begin() as connection:
        for name in (*RETIRED_VIEWS, "v_mine"):
            connection.exec_driver_sql(f"CREATE VIEW IF NOT EXISTS {name} AS SELECT 1 AS appid")

    create_views(engine, home_country="BR")

    with engine.connect() as connection:
        views = set(inspect(connection).get_view_names())
    engine.dispose()
    assert not views & set(RETIRED_VIEWS)
    assert views == {*reports(home_country="BR"), "v_mine"}


def test_a_retired_view_another_process_dropped_is_no_error(tmp_path: Path) -> None:
    """Two processes that open an old database at once both end: the second finds no view left."""
    path = tmp_path / "steam.sqlite"
    engine = open_database(path)
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE VIEW v_owned AS SELECT 1 AS appid")

    def other(_connection: object, _cursor: object, statement: str, *_: object) -> None:
        if statement == "BEGIN IMMEDIATE":
            with closing(sqlite3.connect(path)) as process:
                process.execute("DROP VIEW v_owned")

    event.listen(engine, "before_cursor_execute", other)
    create_views(engine, home_country="BR")
    event.remove(engine, "before_cursor_execute", other)

    views = _views(engine)
    engine.dispose()
    assert set(views) == set(reports(home_country="BR"))


def _declared(path: Path, view: str) -> dict[str, str]:
    """
    Read the type SQLite declares for each column of a view.

    :param path: The database.
    :param view: The view.
    :return: Each column's declared type, empty when SQLite declares none.
    """
    with closing(sqlite3.connect(path)) as connection:
        return {
            name: kind for _, name, kind, *_ in connection.execute(f"PRAGMA table_info({view})")
        }


def test_every_view_column_declares_a_type(tmp_path: Path) -> None:
    """Every report column declares a type, so other SQLite tools don't read a number as text."""
    path = tmp_path / "steam.sqlite"
    engine = open_database(path)
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    create_views(engine, home_country="BR")
    engine.dispose()

    untyped = {
        view: [name for name, kind in _declared(path, view).items() if not kind]
        for view in reports(home_country="BR")
    }

    assert {view: names for view, names in untyped.items() if names} == {}


def test_games_figures_declare_numbers(tmp_path: Path) -> None:
    """The games report's counts and flags are integers, its scores and price reals."""
    path = tmp_path / "steam.sqlite"
    engine = open_database(path)
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    create_views(engine, home_country="BR")
    engine.dispose()

    declared = _declared(path, "v_games")

    integers = ["review_count", "percent_positive", "total_ratings", "wishlist", "owned"]
    reals = ["avg_rating", "bayes_avg", "wilson_score", "price"]
    assert {name: declared[name] for name in integers} == dict.fromkeys(integers, "INT")
    assert {name: declared[name] for name in reals} == dict.fromkeys(reals, "REAL")
    assert declared["steam_release_date"] == "TEXT"


def test_current_views_are_left_without_writing(tmp_path: Path) -> None:
    """Opening a database during a sync's write doesn't wait for it: current views stay as is."""
    path = tmp_path / "steam.sqlite"
    engine = open_database(path)
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    create_views(engine, home_country="BR")
    engine.dispose()
    impatient = create_engine(
        URL.create("sqlite", database=str(path)), connect_args={"timeout": 0}
    )

    with closing(sqlite3.connect(path)) as sync:
        sync.execute("BEGIN IMMEDIATE")
        create_views(impatient, home_country="BR")
        sync.rollback()
    impatient.dispose()


def _views(engine: Engine) -> dict[str, str]:
    """
    Read every view's SQL.

    :param engine: The database.
    :return: Each view's SQL, by name.
    """
    with engine.connect() as connection:
        found = connection.execute(text("SELECT name, sql FROM sqlite_schema WHERE type = 'view'"))
        return dict(found.all())


def test_a_rewrite_stopped_partway_changes_no_view(tmp_path: Path) -> None:
    """A rewrite for a new home country that fails after its first view leaves every view as is."""
    engine = open_database(tmp_path / "steam.sqlite")
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    create_views(engine, home_country="BR")
    before = _views(engine)
    stopped = "another program took the database"

    def stop(_connection: object, _cursor: object, statement: str, *_: object) -> None:
        if statement.lstrip().startswith("CREATE VIEW"):
            raise RuntimeError(stopped)

    event.listen(engine, "after_cursor_execute", stop)
    with pytest.raises(RuntimeError, match=stopped):
        create_views(engine, home_country="GB")
    event.remove(engine, "after_cursor_execute", stop)

    after = _views(engine)
    engine.dispose()
    assert after == before
