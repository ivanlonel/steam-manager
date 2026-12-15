"""Create the write log, which keeps each change Steam answered about the account's lists."""

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: Final = "0002"
"""This revision."""
down_revision: Final = "0001"
"""The revision before it."""


def upgrade() -> None:
    """Create the empty log."""
    op.create_table(
        "steam_write",
        sa.Column("writeid", sa.Integer, primary_key=True),
        sa.Column("written_at", sa.Text, nullable=False),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("appid", sa.Integer, nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("before", sa.Text),
        sqlite_strict=True,
    )
