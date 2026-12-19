"""Tests for the tables holding the user's own data: apart from Steam's, and pointing at none."""

from steam_manager.db.schema import SteamBase
from steam_manager.db.user_tables import UserBase


def test_user_tables_reference_no_steam_table() -> None:
    """The user's tables are not Steam's, and every reference among them stays among them."""
    tables = UserBase.metadata.tables
    targets = {key.column.table.name for table in tables.values() for key in table.foreign_keys}

    assert set(tables) == {
        "tracking_status",
        "tracked_app",
        "custom_list",
        "custom_list_app",
        "steam_write",
        "cloud_export",
        "cloud_export_app",
        "cloud_export_name",
    }
    assert set(tables).isdisjoint(SteamBase.metadata.tables)
    assert targets <= set(tables)
