"""
The user's own organisation of apps: tracking statuses and custom lists.

The command line calls these, and the web interface will. Each change is one transaction that
takes the write lock before it reads anything, so two programs changing the same profile take
turns instead of one acting on what the other is about to change.
"""

from steam_manager.organize import common, custom_lists, statuses

# The submodules are listed so the docs give each a page.
__all__ = ["common", "custom_lists", "statuses"]
