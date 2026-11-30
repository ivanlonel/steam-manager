"""Tests for the table of Augmented Steam's figures, which the notebooks lack."""

from sqlalchemy import Table, inspect

from steam_manager.db.schema.augmented import AugmentedApp


def test_augmented_app_columns() -> None:
    """One row per app: HowLongToBeat's times, peaks, scores and widescreen grades."""
    table = AugmentedApp.__table__
    assert isinstance(table, Table)

    assert [(column.name, str(column.type), column.nullable) for column in table.columns] == [
        ("appid", "INTEGER", False),
        ("hltb_story_minutes", "INTEGER", True),
        ("hltb_extras_minutes", "INTEGER", True),
        ("hltb_complete_minutes", "INTEGER", True),
        ("hltb_url", "TEXT", True),
        ("peak_players_today", "INTEGER", True),
        ("peak_players_all_time", "INTEGER", True),
        ("wsgf_url", "TEXT", True),
        ("wsgf_widescreen", "TEXT", True),
        ("wsgf_ultrawide", "TEXT", True),
        ("wsgf_multi_monitor", "TEXT", True),
        ("wsgf_4k", "TEXT", True),
        ("metacritic_user_score", "INTEGER", True),
        ("metacritic_user_verdict", "TEXT", True),
        ("metacritic_user_url", "TEXT", True),
        ("opencritic_score", "INTEGER", True),
        ("opencritic_verdict", "TEXT", True),
        ("opencritic_url", "TEXT", True),
    ]
    assert table.dialect_options["sqlite"]["strict"] is True


def test_augmented_app_keys_and_references() -> None:
    """An app has one row, and it belongs to the app."""
    mapper = inspect(AugmentedApp)

    assert [column.name for column in mapper.primary_key] == ["appid"]
    assert {(key.parent.name, key.target_fullname) for key in mapper.local_table.foreign_keys} == {
        ("appid", "app.appid"),
    }
