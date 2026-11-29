"""Tests for the credit tables, compared with the notebook's."""

from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import exc, insert, inspect

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.creators import AppCredit, AppFeaturedCreator, Creator, Credit
from tests.steam_manager.db.schema._notebook import differences

if TYPE_CHECKING:
    from sqlalchemy import Engine


CREDIT_TABLES: Final = ("creator", "credit", "app_credit")
"""The tables that say who made an app."""
CHANGED_FROM_THE_NOTEBOOK: Final = {
    "creator": ["only declared: creator.fetched_at #5: TEXT notnull=0 pk=0 default=None hidden=0"]
}
"""What the spec changes: the time that keeps a shared row's newest values."""


@pytest.mark.parametrize("table", CREDIT_TABLES)
def test_a_credit_table_matches_the_notebook(table: str) -> None:
    """Each has the notebook's columns, keys and unique indexes, the partial one included."""
    assert differences(table) == CHANGED_FROM_THE_NOTEBOOK.get(table, [])


def test_a_credit_name_may_repeat_only_with_a_creator(steam_tables: Engine) -> None:
    """Valve with its creator page and Valve without one are two credits; two without are one."""
    with steam_tables.begin() as connection:
        connection.execute(insert(Creator), [{"creator_id": 1, "name": "Valve"}])
        connection.execute(
            insert(Credit),
            [{"name": "Valve", "creator_id": 1}, {"name": "Valve", "creator_id": None}],
        )

    with (
        pytest.raises(exc.IntegrityError, match=r"UNIQUE constraint failed: credit\.name"),
        steam_tables.begin() as connection,
    ):
        connection.execute(insert(Credit), [{"name": "Valve"}])


def test_an_unknown_role_is_refused(steam_tables: Engine) -> None:
    """A credit is a developer, a publisher or a franchise, as the notebook's views expect."""
    with steam_tables.begin() as connection:
        connection.execute(insert(App), [{"appid": 620}])
        connection.execute(insert(Credit), [{"credit_id": 1, "name": "Valve"}])

    with (
        pytest.raises(exc.IntegrityError, match="CHECK constraint failed"),
        steam_tables.begin() as connection,
    ):
        connection.execute(
            insert(AppCredit),
            [{"appid": 620, "role": "composer", "position": 0, "credit_id": 1}],
        )


def test_a_featured_creator_keys_and_references() -> None:
    """The store page features creator homes in order, each a creator."""
    mapper = inspect(AppFeaturedCreator)

    assert [column.name for column in mapper.primary_key] == ["appid", "position"]
    assert {(key.parent.name, key.target_fullname) for key in mapper.local_table.foreign_keys} == {
        ("appid", "app.appid"),
        ("creator_id", "creator.creator_id"),
    }
