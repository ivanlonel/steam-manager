"""
The web interface: the profiles' tables and reports in the browser, on this computer alone.

It needs the ``web`` extra: FastAPI, Jinja2 and uvicorn.
"""

from steam_manager.web import app, bundles, charts, cloud, common, presets, profile, signin, syncs

# The submodules are listed so the docs give each a page.
__all__ = ["app", "bundles", "charts", "cloud", "common", "presets", "profile", "signin", "syncs"]
