"""
Create the tables holding the user's own data, with the tracking statuses a profile starts with.

The release that brings them in, milestone 2's part 3, is their baseline. steam-manager never
downgrades, so there is no ``downgrade``.
"""

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: Final = "0001"
"""This revision."""
down_revision: Final = None
"""The revision before it: none, it is the first."""

_STATUSES: Final = ("backlog", "playing", "played", "dropped", "on-hold")
_TABLE: Final = {"sqlite_strict": True, "sqlite_with_rowid": False}


def upgrade() -> None:
    """Create the tracking statuses, the tracked apps, and the custom lists with their apps."""
    statuses = op.create_table(
        "tracking_status",
        sa.Column("name", sa.Text, primary_key=True),
        sa.Column("position", sa.Integer, nullable=False, unique=True),
        **_TABLE,
    )
    op.bulk_insert(
        statuses,
        [{"name": name, "position": position} for position, name in enumerate(_STATUSES, 1)],
    )
    op.create_table(
        "tracked_app",
        sa.Column("appid", sa.Integer, primary_key=True),
        sa.Column(
            "tracking_status",
            sa.Text,
            sa.ForeignKey("tracking_status.name", onupdate="CASCADE"),
            nullable=False,
        ),
        sa.Column("tracking_status_changed", sa.Text, nullable=False),
        **_TABLE,
    )
    op.create_table("custom_list", sa.Column("name", sa.Text, primary_key=True), **_TABLE)
    op.create_table(
        "custom_list_app",
        sa.Column(
            "custom_list",
            sa.Text,
            sa.ForeignKey("custom_list.name", onupdate="CASCADE", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("appid", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("appid", "custom_list"),
        **_TABLE,
    )
