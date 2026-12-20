"""
What the commands and the web server both do, without prompts or printing.

Each action takes the commands' :class:`~steam_manager.actions.context.Context` and says how it
ended, so a command prints it and the server answers with it.
:mod:`~steam_manager.actions.summaries` is no action: it words what a load, a sync or an import
did, for both.
"""

from steam_manager.actions import cloud, context, keys, profiles, signin, summaries, sync, writes

# The submodules are listed so the docs give each a page.
__all__ = ["cloud", "context", "keys", "profiles", "signin", "summaries", "sync", "writes"]
