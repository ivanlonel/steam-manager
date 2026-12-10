"""Tests for the table of IGDB's time to beat, which the notebooks lack."""

from sqlalchemy import Table, inspect

from steam_manager.db.schema.igdb import IgdbApp


def test_igdb_app_columns() -> None:
    """One row per app: the IGDB game it is, and that game's three times and their count."""
    table = IgdbApp.__table__
    assert isinstance(table, Table)

    assert [(column.name, str(column.type), column.nullable) for column in table.columns] == [
        ("appid", "INTEGER", False),
        ("igdb_game_id", "INTEGER", False),
        ("igdb_game_name", "TEXT", True),
        ("igdb_hastily_minutes", "INTEGER", True),
        ("igdb_normally_minutes", "INTEGER", True),
        ("igdb_completely_minutes", "INTEGER", True),
        ("igdb_time_to_beat_count", "INTEGER", True),
    ]
    assert table.dialect_options["sqlite"]["strict"] is True


def test_igdb_app_keys_and_references() -> None:
    """An app has one row, and it belongs to the app."""
    mapper = inspect(IgdbApp)

    assert [column.name for column in mapper.primary_key] == ["appid"]
    assert {(key.parent.name, key.target_fullname) for key in mapper.local_table.foreign_keys} == {
        ("appid", "app.appid"),
    }
