"""Give the write log the tag a change names."""

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: Final = "0005"
"""This revision."""
down_revision: Final = "0004"
"""The revision before it."""


def upgrade() -> None:
    """Add the column, empty for every change logged before."""
    # Adding a column renames no table, so it needs no batch, nor PRAGMA legacy_alter_table.
    op.add_column("steam_write", sa.Column("tag", sa.Text))
