"""
Browsing the database: its tables and reports, a page at a time, filtered and ordered by the user.

The web interface calls these; nothing here needs a web library.
"""

from steam_manager.browse import app_page, bundles, chart, grid, sql

# The submodules are listed so the docs give each a page.
__all__ = ["app_page", "bundles", "chart", "grid", "sql"]
