"""
The reports: named tables of results the application computes over the database.

Each is a query the application runs with the profile's home country. :func:`create_views`
also writes every report into the database as a view of the same name, so that other SQLite
tools see them.
"""

from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.schema import CreateView, DropView

from steam_manager.db.reports import (
    applied_tags,
    followed,
    games,
    ignored,
    library,
    scores,
    store_columns,
    tracked,
    wishlist,
    writes,
)

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from steam_manager.db.reports.scores import Report

__all__ = [
    "applied_tags",
    "create_views",
    "followed",
    "games",
    "ignored",
    "library",
    "reports",
    "scores",
    "store_columns",
    "tracked",
    "wishlist",
    "writes",
]


def reports(*, home_country: str) -> dict[str, Report]:
    """
    Build every report for one profile.

    :param home_country: The profile's home country, whose prices the reports show.
    :return: Each report's query, by the name of its view.
    """
    return {
        "v_app_scores": scores.app_scores(),
        "v_games": games.games(home_country),
        "v_wishlist": wishlist.wishlist(home_country),
        "v_wishlist_category_size": wishlist.wishlist_category_size(),
        "v_owned": library.owned(home_country),
        "v_achievement_status": library.achievement_status(),
        "v_ignored": ignored.ignored(home_country),
        "v_followed": followed.followed(home_country),
        "v_tracked": tracked.tracked(home_country),
        "v_applied_tags": applied_tags.applied_tags(),
        "v_steam_writes": writes.steam_writes(),
    }


def create_views(engine: Engine, *, home_country: str) -> None:
    """
    Write every report into the database as a view, where the file's view differs from it.

    A view an older release wrote, or one for another home country, is replaced, all at once:
    a rewrite that fails leaves every view as it was. A view that is already current is only
    read, so opening a database while a sync writes to it never waits for the sync's lock.
    Views of other names are left alone.

    :param engine: The profile database.
    :param home_country: The profile's home country.
    :raise sqlalchemy.exc.OperationalError: When a view must change and another program holds
        the database past the wait; no view changes.
    """
    # ponytail: only the current reports' names are looked at, so a report a later release
    # retires leaves its view behind; that release drops it by name. A stale view also stops
    # SQLite renaming the tables it reads, which matters once Alembic migrates user tables.
    with engine.begin() as connection:
        views = text("SELECT name, sql FROM sqlite_schema WHERE type = 'view'")
        stored: dict[str, str] = {row.name: row.sql for row in connection.execute(views)}
        stale: list[CreateView] = []
        for name, query in reports(home_country=home_country).items():
            view = CreateView(query, name)
            if stored.get(name) != str(view.compile(dialect=connection.dialect)):
                stale.append(view)
        if stale:
            # pysqlite runs DDL outside a transaction until one is begun: without it, each view
            # would be committed alone, and a rewrite another program stops halfway would stay.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        for view in stale:
            connection.execute(DropView(view.table, if_exists=True))
            connection.execute(view)
