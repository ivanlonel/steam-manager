"""Tests for the table of what Steam tells its own client of an app, which no notebook has."""

from steam_manager.db.schema import SteamBase


def test_the_columns_of_app_info() -> None:
    """A row per app, with its sizes in bytes, and never without the whole of what Steam told."""
    table = SteamBase.metadata.tables["app_info"]

    assert [
        (column.name, str(column.type.compile()), bool(column.nullable))
        for column in table.columns
    ] == [
        ("appid", "INTEGER", False),
        ("change_number", "INTEGER", True),
        ("name", "TEXT", True),
        ("type", "INTEGER", True),
        ("install_bytes", "INTEGER", True),
        ("download_bytes", "INTEGER", True),
        ("missing_token", "INTEGER", False),
        ("contents", "TEXT", False),
    ]
    assert [column.name for column in table.primary_key.columns] == ["appid"]
    assert [key.target_fullname for key in table.foreign_keys] == ["app.appid"]
    assert table.dialect_options["sqlite"]["strict"] is True
