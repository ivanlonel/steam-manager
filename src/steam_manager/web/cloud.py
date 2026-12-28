"""The Cloud copies page: a profile's cloud copies, their previews, exports and imports."""

import asyncio
import threading
from dataclasses import dataclass, replace
from http import HTTPStatus
from itertools import count
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
lazy from fastapi import Request, Response  # read when the route is added, from its annotations
lazy from fastapi.responses import JSONResponse

from steam_manager.actions.cloud import (
    ADAPTERS,
    add_copy,
    change_preset,
    list_copies,
    preview_export,
    preview_import,
    remove_copy,
    rename_copy,
    run_export,
    run_import,
)
from steam_manager.actions.sync import SyncOutcome
from steam_manager.browse.grid import grid_presets
from steam_manager.cloud.model import Platform
from steam_manager.cloud.wanted import GAMES
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.organize.common import UserDataError, seen_name
from steam_manager.profiles import read_settings
from steam_manager.sync import showing
from steam_manager.web.common import changing_profile, hurried, served_profile, started

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates

    from steam_manager.actions.context import Context
    from steam_manager.cloud.exporting import ExportPlan
    from steam_manager.cloud.importing import ImportPlan
    from steam_manager.sync import Progress
    from steam_manager.web.common import WebProfile
    from steam_manager.web.syncs import Runs, What, Work

__all__ = ["cloud_routes"]

type _Way = Literal["export", "import"]
"""Which way a cloud copy's rows go."""


class _Named(BaseModel):
    """A cloud copy to remove, or to preview an export or an import of."""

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


class _Numbered(BaseModel):
    """A preview to go ahead with, or to cancel."""

    number: int
    """Its number, as the page that shows it was told."""


@dataclass(frozen=True, slots=True)
class _Waiting:
    """A preview that waits for the user to go ahead with it or to cancel it."""

    number: int
    """Its number."""
    way: _Way
    """What it previews."""
    work: Work
    """What going ahead with it runs."""


async def _planned(
    context: Context, profile: WebProfile, way: _Way, name: str
) -> tuple[str, ExportPlan | ImportPlan, Work]:
    """
    Work out what an export or an import of a cloud copy changes.

    :param context: What the server runs with.
    :param profile: The profile.
    :param way: Which of the two it is.
    :param name: The copy's name, in any case.
    :return: The line that names it, its plan, and what going ahead with it runs.
    """
    if way == "export":
        exporting = await preview_export(context, profile, name)
        return (
            f"Export to {exporting.name}:",
            exporting.plan,
            lambda progress: run_export(context, profile, exporting, progress=progress),
        )
    importing = await preview_import(context, profile, name)

    async def run(_progress: Progress) -> SyncOutcome:
        return run_import(context, profile, importing)

    return f"Import from {importing.name}:", importing.plan, run


class _Previews:
    """The previews, one a profile, each kept from the end of its run to the user's answer."""

    def __init__(self, context: Context, runs: Runs) -> None:
        """
        Start with none.

        :param context: What the server runs with.
        :param runs: The previews' runs, and the exports' and imports'.
        """
        self._context = context
        self._runs = runs
        self._waiting: dict[int, _Waiting] = {}
        # From the time in milliseconds, as the QR codes' numbers: a restart gives none twice.
        self._numbers = count(int(context.now().timestamp() * 1000))
        # Taken before the runs' own lock. Held while a run starts, so that of two answers to
        # one preview only the first finds it, and none finds a preview another has replaced.
        self._lock = threading.Lock()

    def _start(self, steamid: int, what: What, work: Work) -> Response:
        """
        Start a run, dropping the preview that waited once it goes on; the lock is held.

        :param steamid: The profile's SteamID64.
        :param what: What the run does.
        :param work: The run.
        :return: Its state, or why it didn't start: the preview then waits on.
        """
        answer = started(self._runs, steamid, what, work)
        if answer.status_code == HTTPStatus.ACCEPTED:
            self._waiting.pop(steamid, None)
        return answer

    def preview(self, profile: WebProfile, way: _Way, name: str) -> Response:
        """
        Start working out what an export or an import changes, for the user to agree to.

        :param profile: The profile.
        :param way: Which of the two it is.
        :param name: The copy's name.
        :return: The run's state, or why it didn't start.
        """
        steamid = profile.settings.steamid

        async def work(progress: Progress) -> SyncOutcome:
            with showing(progress, "reading the copy", None):
                title, plan, run = await _planned(self._context, profile, way, name)
            lines = [title, *plan.lines()]
            if plan.nothing:  # recorded at once, as the command does: there is nothing to ask
                return replace(await run(progress), summary=lines)

            async def agreed(progress: Progress) -> SyncOutcome:
                outcome = await run(progress)
                return replace(outcome, summary=[title, *outcome.summary])

            with self._lock:
                self._waiting[steamid] = _Waiting(next(self._numbers), way, agreed)
            return SyncOutcome(0, lines, [])

        with self._lock:
            return self._start(steamid, "preview", work)

    def answer(self, steamid: int, number: int, *, go: bool) -> Response:
        """
        Go ahead with the preview that waits, or cancel it, unless another has replaced it.

        :param steamid: The profile's SteamID64.
        :param number: The number of the preview the page shows.
        :param go: Whether to go ahead.
        :return: The state of the run it starts, or why it didn't start; what cancelling did; or
            a 409 when that preview no longer waits.
        """
        with self._lock:
            preview = self._waiting.get(steamid)
            if preview is None or preview.number != number:
                message = "that preview is gone: export or import again"
                return JSONResponse({"error": message}, status_code=409)
            if go:
                return self._start(steamid, preview.way, preview.work)
            self._drop(steamid)
        return JSONResponse({"message": "Nothing was sent or changed."})

    def _drop(self, steamid: int) -> None:
        """
        Drop the preview that waits, with the run that shows it; the lock is held.

        :param steamid: The profile's SteamID64.
        """
        if self._waiting.pop(steamid, None) is not None:
            self._runs.forget(steamid)

    def changed(self, steamid: int) -> None:
        """
        Drop the preview that waits, as the copies it read just changed; a result stays shown.

        :param steamid: The profile's SteamID64.
        """
        with self._lock:
            self._drop(steamid)

    def forget(self, steamid: int) -> None:
        """
        Forget a removed profile's preview and its last run.

        :param steamid: The profile's SteamID64.
        """
        with self._lock:
            self._waiting.pop(steamid, None)
            self._runs.forget(steamid)

    def state(self, steamid: int) -> dict[str, object]:
        """
        Tell how the profile's run goes, and which preview waits.

        :param steamid: The profile's SteamID64.
        :return: The run's state, and in ``asks`` the number of the preview it left waiting.
        """
        with self._lock:
            state, preview = self._runs.state(steamid), self._waiting.get(steamid)
        # Not a moment before its run has ended: going ahead would find it running.
        asks = preview.number if preview is not None and state["state"] == "ended" else None
        return {**state, "asks": asks}


def cloud_routes(
    app: FastAPI,
    *,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    context: Context,
    runs: Runs,
) -> Callable[[int], None]:
    """
    Add the Cloud copies page, and the routes that change, export and import a profile's copies.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    :param context: What the server runs with: the credential store, the connection, and the lock
        its pages save the settings under.
    :param runs: The previews, exports and imports.
    :return: Forgets a removed profile's last run and the preview that waits, by its SteamID64.
    """
    previews = _Previews(context, runs)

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
            "ran": runs.state(steamid)["state"] != "idle",
        }
        return templates.TemplateResponse(
            request, "cloud.html", page, headers={"Cache-Control": "no-store"}
        )

    _changing(app, served, context, runs, previews)
    _running(app, served, runs, previews)
    return previews.forget


def _changing(
    app: FastAPI,
    served: Mapping[int, WebProfile],
    context: Context,
    runs: Runs,
    previews: _Previews,
) -> None:
    """
    Add, rename and remove a profile's cloud copies, and give them another preset.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the server runs with.
    :param runs: The previews, exports and imports: while a profile's goes on, its copies don't
        change.
    :param previews: The previews: a change drops the profile's.
    """
    quick = replace(context, connect=hurried(context.connect))

    def changed(steamid: int, change: Callable[[WebProfile], str]) -> Response:
        with changing_profile(runs, steamid) as refusal:
            if refusal is not None:
                return refusal
            profile = served_profile(served, steamid)  # once held: a removal may have just ended
            try:
                message = change(profile)
            except UserDataError as error:
                return JSONResponse({"error": error.told}, status_code=400)
            except OperationalError as error:
                if not is_busy(error):
                    raise
                return JSONResponse({"error": BUSY}, status_code=409)
            previews.changed(steamid)
        return JSONResponse({"message": message})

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


def _running(
    app: FastAPI, served: Mapping[int, WebProfile], runs: Runs, previews: _Previews
) -> None:
    """
    Preview a profile's exports and imports, and run each once the user agrees to it.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param runs: The previews, exports and imports.
    :param previews: The previews that wait.
    """

    @app.post("/p/{steamid}/cloud/export")
    def export(steamid: int, asked: _Named) -> Response:
        return previews.preview(served_profile(served, steamid), "export", asked.name)

    @app.post("/p/{steamid}/cloud/import")
    def import_(steamid: int, asked: _Named) -> Response:
        return previews.preview(served_profile(served, steamid), "import", asked.name)

    @app.post("/p/{steamid}/cloud/go")
    def go(steamid: int, asked: _Numbered) -> Response:
        served_profile(served, steamid)
        return previews.answer(steamid, asked.number, go=True)

    @app.post("/p/{steamid}/cloud/cancel")
    def cancel(steamid: int, asked: _Numbered) -> Response:
        served_profile(served, steamid)
        return previews.answer(steamid, asked.number, go=False)

    @app.post("/p/{steamid}/cloud/stop")
    def stop(steamid: int) -> Response:
        served_profile(served, steamid)
        if not runs.stop(steamid):
            return JSONResponse({"error": f"nothing is running for {steamid}"}, status_code=409)
        return Response(status_code=204)

    @app.get("/p/{steamid}/cloud/progress")
    def progress(steamid: int) -> Response:
        served_profile(served, steamid)
        return JSONResponse(previews.state(steamid))
