"""
The cloud copies: the apps a preset picks, in a Notion database the user edits anywhere.

A copy isn't a source: what a platform answers is never archived, and only the user's own data,
the tracking statuses and the custom lists, comes back from it.
"""

from steam_manager.cloud import (
    exporting,
    google,
    importing,
    model,
    notion,
    record,
    sheets,
    wanted,
)

# The submodules are listed so the docs give each a page.
__all__ = ["exporting", "google", "importing", "model", "notion", "record", "sheets", "wanted"]
