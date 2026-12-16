"""Give the write log the rank a ranking of the wishlist gives each app."""

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: Final = "0003"
"""This revision."""
down_revision: Final = "0002"
"""The revision before it."""


def upgrade() -> None:
    """Add the column, empty for every change logged before."""
    # Adding a column renames no table, so it needs no batch, nor PRAGMA legacy_alter_table.
    op.add_column("steam_write", sa.Column("rank", sa.Integer))
