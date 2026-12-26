"""Tests for the tables of the licenses and of what their packages hold, which no notebook has."""

import pytest

from steam_manager.db.schema import SteamBase

COLUMNS = {
    "license": [
        ("position", "INTEGER", False),
        ("packageid", "INTEGER", False),
        ("time_created", "TEXT", True),
        ("time_next_process", "TEXT", True),
        ("minute_limit", "INTEGER", True),
        ("minutes_used", "INTEGER", True),
        ("payment_method", "TEXT", True),
        ("flags", "INTEGER", True),
        ("in_force", "INTEGER", False),
        ("purchase_country_code", "TEXT", True),
        ("license_type", "INTEGER", True),
        ("territory_code", "INTEGER", True),
        ("change_number", "INTEGER", True),
        ("owner_id", "INTEGER", True),
        ("initial_period", "INTEGER", True),
        ("initial_time_unit", "INTEGER", True),
        ("renewal_period", "INTEGER", True),
        ("renewal_time_unit", "INTEGER", True),
        ("master_package_id", "INTEGER", True),
    ],
    "package": [
        ("packageid", "INTEGER", False),
        ("change_number", "INTEGER", True),
        ("billing_type", "INTEGER", True),
        ("license_type", "INTEGER", True),
        ("status", "INTEGER", True),
        ("contents", "TEXT", True),
    ],
    "package_app": [("packageid", "INTEGER", False), ("appid", "INTEGER", False)],
}
"""Each table's columns: the name, the type, and whether it can be blank."""


@pytest.mark.parametrize("name", COLUMNS)
def test_the_columns_of_a_table(name: str) -> None:
    """No column has a package's access token, and Steam's numbers stay numbers."""
    table = SteamBase.metadata.tables[name]

    assert [
        (column.name, str(column.type.compile()), bool(column.nullable))
        for column in table.columns
    ] == COLUMNS[name]
    assert table.dialect_options["sqlite"]["strict"] is True


@pytest.mark.parametrize(
    ("name", "key", "references", "indexed"),
    [
        ("license", ["position"], {("packageid", "package.packageid")}, ["packageid"]),
        ("package", ["packageid"], set(), []),
        (
            "package_app",
            ["packageid", "appid"],
            {("packageid", "package.packageid"), ("appid", "app.appid")},
            ["appid"],
        ),
    ],
)
def test_a_tables_key_references_and_index(
    name: str, key: list[str], references: set[tuple[str, str]], indexed: list[str]
) -> None:
    """A package can be licensed twice, and an app is found among the packages without a scan."""
    table = SteamBase.metadata.tables[name]

    assert [column.name for column in table.primary_key.columns] == key
    assert {(key.parent.name, key.target_fullname) for key in table.foreign_keys} == references
    assert [column.name for index in table.indexes for column in index.columns] == indexed
