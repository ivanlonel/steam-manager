"""The Cloud copies page: a profile's cloud copies, and the routes its forms send to."""

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
lazy from fastapi import Request, Response  # read when the route is added, from its annotations
lazy from fastapi.responses import JSONResponse

from steam_manager.actions.cloud import (
    ADAPTERS,
    add_copy,
    change_preset,
    list_copies,
    remove_copy,
    rename_copy,
)
from steam_manager.browse.grid import grid_presets
from steam_manager.cloud.model import Platform
from steam_manager.cloud.wanted import GAMES
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.organize.common import UserDataError, seen_name
from steam_manager.profiles import read_settings
from steam_manager.web.common import changing_profile, hurried, served_profile

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates

    from steam_manager.actions.context import Context
    from steam_manager.web.common import WebProfile
    from steam_manager.web.syncs import Runs

__all__ = ["cloud_routes"]


class _Named(BaseModel):
    """A cloud copy to remove."""

    name: str
    """Its name, as the page lists it."""


class _Renaming(_Named):
    """A cloud copy to rename."""

    new: str
    """Its new name, as typed."""


class _Choosing(_Named):
    """A cloud copy to give another preset."""

    preset: str
    """The preset of the games it takes its apps and columns from."""


class _Adding(_Choosing):
    """A cloud copy to add, by the name typed."""

    platform: Platform
    """Where it is, or is to be."""
    target: str
    """The link of where it goes, or of the copy, or its id."""


def cloud_routes(
    app: FastAPI,
    *,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    context: Context,
    runs: Runs,
) -> None:
    """
    Add the Cloud copies page, and the routes that add, rename and remove a profile's copies.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    :param context: What the server runs with: the credential store, the connection, and the lock
        its pages save the settings under.
    :param runs: The exports and imports: while a profile's goes on, its copies don't change.
    """
    quick = replace(context, connect=hurried(context.connect))

    @app.get("/p/{steamid}/cloud")
    def cloud_page(request: Request, steamid: int) -> Response:
        profile = served_profile(served, steamid)
        # From the file: a command can change the copies and the presets while the server runs.
        settings = read_settings(profile.folder)
        presets = {seen_name(preset): preset for preset in grid_presets(settings, GAMES)}
        page = {
            "settings": settings,
            "copies": [
                {
                    "name": name,
                    "cloud": ADAPTERS[copy.platform],
                    "exported": when,
                    "made": bool(copy.table),
                    "preset": copy.preset,
                    "chosen": presets.get(seen_name(copy.preset)),
                }
                for name, copy, when in list_copies(profile)
            ],
            "presets": list(presets.values()),
            "platforms": [(platform, ADAPTERS[platform].title) for platform in Platform],
        }
        return templates.TemplateResponse(
            request, "cloud.html", page, headers={"Cache-Control": "no-store"}
        )

    def changed(steamid: int, change: Callable[[WebProfile], str]) -> Response:
        with changing_profile(runs, steamid) as refusal:
            if refusal is not None:
                return refusal
            profile = served_profile(served, steamid)  # once held: a removal may have just ended
            try:
                return JSONResponse({"message": change(profile)})
            except UserDataError as error:
                return JSONResponse({"error": error.told}, status_code=400)
            except OperationalError as error:
                if not is_busy(error):
                    raise
                return JSONResponse({"error": BUSY}, status_code=409)

    @app.post("/p/{steamid}/cloud/add")
    def add(steamid: int, asked: _Adding) -> Response:
        return changed(
            steamid,
            lambda profile: asyncio.run(
                add_copy(
                    quick,
                    profile,
                    asked.name,
                    platform=asked.platform,
                    target=asked.target,
                    preset=asked.preset,
                )
            ),
        )

    @app.post("/p/{steamid}/cloud/rename")
    def rename(steamid: int, asked: _Renaming) -> Response:
        return changed(
            steamid, lambda profile: rename_copy(context, profile, asked.name, asked.new)
        )

    @app.post("/p/{steamid}/cloud/preset")
    def preset(steamid: int, asked: _Choosing) -> Response:
        return changed(
            steamid,
            lambda profile: change_preset(context, profile.folder, asked.name, asked.preset),
        )

    @app.post("/p/{steamid}/cloud/remove")
    def remove(steamid: int, asked: _Named) -> Response:
        return changed(steamid, lambda profile: remove_copy(context, profile, asked.name))
