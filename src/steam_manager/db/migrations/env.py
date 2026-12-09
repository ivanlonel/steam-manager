"""Run the migrations of the user's own tables on the connection steam-manager hands Alembic."""

from alembic import context

from steam_manager.db.user_tables import UserBase

context.configure(
    connection=context.config.attributes["connection"], target_metadata=UserBase.metadata
)
with context.begin_transaction():
    context.run_migrations()
