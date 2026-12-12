"""Tests for the table of IsThereAnyDeal's prices, which the notebooks lack."""

from sqlalchemy import Table, inspect

from steam_manager.db.schema.itad import ItadApp


def test_itad_app_columns() -> None:
    """One row per app: its game, the best deal now, the historical low and two recent lows."""
    table = ItadApp.__table__
    assert isinstance(table, Table)

    assert [(column.name, str(column.type), column.nullable) for column in table.columns] == [
        ("appid", "INTEGER", False),
        ("country", "TEXT", False),
        ("itad_game_id", "TEXT", False),
        ("itad_currency", "TEXT", True),
        ("itad_best_price_amount_int", "INTEGER", True),
        ("itad_best_regular_amount_int", "INTEGER", True),
        ("itad_best_cut", "INTEGER", True),
        ("itad_best_shop", "TEXT", True),
        ("itad_best_url", "TEXT", True),
        ("itad_low_price_amount_int", "INTEGER", True),
        ("itad_low_regular_amount_int", "INTEGER", True),
        ("itad_low_cut", "INTEGER", True),
        ("itad_low_shop", "TEXT", True),
        ("itad_low_at", "TEXT", True),
        ("itad_low_1y_amount_int", "INTEGER", True),
        ("itad_low_3m_amount_int", "INTEGER", True),
    ]
    assert table.dialect_options["sqlite"]["strict"] is True


def test_itad_app_keys_and_references() -> None:
    """An app has one row, and it belongs to the app."""
    mapper = inspect(ItadApp)

    assert [column.name for column in mapper.primary_key] == ["appid"]
    assert {(key.parent.name, key.target_fullname) for key in mapper.local_table.foreign_keys} == {
        ("appid", "app.appid"),
    }
