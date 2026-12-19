"""Create the export record, which keeps what each cloud copy was last sent."""

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: Final = "0006"
"""This revision."""
down_revision: Final = "0005"
"""The revision before it."""

_TABLE: Final = {"sqlite_strict": True, "sqlite_with_rowid": False}


def _copy() -> sa.Column[str]:
    """
    Make the column that ties a row to its cloud copy's export.

    :return: The column, part of the key.
    """
    export = sa.ForeignKey("cloud_export.cloud_copy", onupdate="CASCADE", ondelete="CASCADE")
    return sa.Column("cloud_copy", sa.Text, export, primary_key=True)


def upgrade() -> None:
    """Create the exports, with the apps and the names each sent."""
    op.create_table(
        "cloud_export",
        sa.Column("cloud_copy", sa.Text, primary_key=True),
        sa.Column("exported_at", sa.Text, nullable=False),
        **_TABLE,
    )
    op.create_table(
        "cloud_export_app",
        _copy(),
        sa.Column("appid", sa.Integer, primary_key=True),
        sa.Column("tracking_status", sa.Text),
        sa.Column("custom_lists", sa.Text, nullable=False),
        **_TABLE,
    )
    op.create_table(
        "cloud_export_name",
        _copy(),
        sa.Column("kind", sa.Text, primary_key=True),
        sa.Column("name", sa.Text, primary_key=True),
        **_TABLE,
    )
