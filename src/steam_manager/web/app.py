"""
Serve the profiles' tables and reports, pages and the JSON the grid asks for, and organize apps.

The server answers this computer alone. A request naming another host is refused, which stops DNS
rebinding; one that could change something is refused unless it comes from the server's own pages;
and every answer forbids scripts but the server's own, so text from a store can't run as one.
"""

# pylint: disable=too-many-lines  # every route shares the guards and the profiles' engines

import logging
import math
import threading
from contextlib import asynccontextmanager
from enum import StrEnum
from functools import partial
from tempfile import SpooledTemporaryFile
from typing import IO, TYPE_CHECKING, Annotated, Final, Self, override
from urllib.parse import quote, urlencode

from fastapi import Body, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, PackageLoader, StrictUndefined
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.exc import DBAPIError, OperationalError

from steam_manager.actions.context import reported
from steam_manager.actions.sync import SyncOutcome, run_full_catalog, run_sync
from steam_manager.actions.writes import (
    MATCH,
    asked_ranking,
    keep_ranking,
    match_category,
    ranking_plan,
    run_category_change,
    run_write,
)
from steam_manager.applied_tags import known_tags, tags_of
from steam_manager.browse.app_page import STEAM_LISTS, app_images, app_sections, steam_lists
from steam_manager.browse.grid import (
    DEFAULT_PAGE_SIZE,
    EVERY_ROW,
    PAGE_SIZES,
    GridColumn,
    column_filter,
    filtered_appids,
    grid_columns,
    guarded,
    list_values,
    query_error,
    read_page,
    select_text,
)
from steam_manager.browse.sql import QueryError, and_condition, order_to_front
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.db.reports import reports
from steam_manager.export import (
    Format,
    MissingExtraError,
    TooManyRowsError,
    declared_types,
    export_rows,
    exportable,
)
from steam_manager.organize import custom_lists, statuses
from steam_manager.organize.common import UserDataError, app_count, clean_name, unknown_apps
from steam_manager.presets import PresetKind, Ranking
from steam_manager.profiles import SettingsError, read_settings, save_settings
from steam_manager.ranking import last_ranking, order_before, plan_ranking
from steam_manager.steam.store import API_LANGUAGES
from steam_manager.steam.writes import IgnoreReason
from steam_manager.sync import Step
from steam_manager.web.charts import chart_routes
from steam_manager.web.common import WebProfile, refused, served_profile
from steam_manager.web.presets import asked_preset, grid_state, preset_menu, preset_routes
from steam_manager.web.profile import profile_routes
from steam_manager.web.signin import signin_routes
from steam_manager.web.syncs import ChangingError, Runs
from steam_manager.wishlist_categories import categories, change_of
from steam_manager.writes import Write, WriteAction, plan_write

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        Awaitable,
        Callable,
        Iterable,
        Iterator,
        Mapping,
        Sequence,
    )
    from datetime import date
    from os import PathLike, stat_result

    from sqlalchemy import Engine
    from starlette.types import Scope

    from steam_manager.actions.context import Context
    from steam_manager.ranking import RankPlan
    from steam_manager.sync import Progress
    from steam_manager.web.syncs import What, Work
    from steam_manager.wishlist_categories import Category

__all__ = [
    "CONTENT_SECURITY_POLICY",
    "DOWNLOAD_SECONDS",
    "HOSTS",
    "OrganizeAction",
    "make_web_app",
]

_LOGGER: Final = logging.getLogger(__name__)

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'self'; img-src 'self' https:; object-src 'none'; frame-ancestors 'none'"
)
"""What every answer allows a browser: scripts and styles from the server alone; any image."""
HOSTS: Final = ("127.0.0.1", "localhost")
"""The hosts a request may name: this computer's."""
_FOREIGN: Final = frozenset({"cross-site", "same-site"})
"""The browser's ``Sec-Fetch-Site`` values for a request another site's page sent."""
_SAFE: Final = frozenset({"GET", "HEAD"})
"""The methods that change nothing, which any page may send."""
_FIRST_PAGE: Final = "v_games"
"""The grid a profile opens on."""
_WISHLIST: Final = "v_wishlist"
"""The report whose apps a ranking orders, which keeps the ranking presets."""
DOWNLOAD_SECONDS: Final = 300.0
"""How long a download's query may run: longer than a page's, as it writes every row."""
_SPOOLED_BYTES: Final = 16 * 1024 * 1024
"""How much of a download stays in memory before it moves to a temporary file."""
_CHUNK_BYTES: Final = 64 * 1024
"""How much of a download goes out at a time."""
_STATUS: Final = "tracking status"
"""What a status is called in its errors."""
_LIST: Final = "custom list"
"""What a list is called in its errors."""
_TAGGING: Final = (
    WriteAction.TAG_ADD,
    WriteAction.TAG_REMOVE,
    WriteAction.TAG_REPORT,
    WriteAction.TAG_UNREPORT,
)
"""The changes a grid's menu offers to a tag, which it names."""
_LARGEST: Final = 2**63 - 1
"""The largest integer SQLite holds, and so the largest appid."""


class OrganizeAction(StrEnum):
    """What organizing does to the apps chosen."""

    SET_STATUS = "set-status"
    """Give them a tracking status, created first when nobody has it yet."""
    CLEAR_STATUS = "clear-status"
    """Take their tracking status away."""
    ADD_TO_LIST = "add-to-list"
    """Put them in a custom list, created first when it doesn't exist yet."""
    REMOVE_FROM_LIST = "remove-from-list"
    """Take them out of a custom list."""


class _Named(BaseModel):
    """A tracking status or custom list to add, create or delete."""

    name: str
    """Its name, as typed or as the page lists it."""


class _Renaming(BaseModel):
    """A tracking status or custom list to rename."""

    name: str
    """Its name."""
    new: str
    """Its new name, as typed."""


class _CategoryRenaming(_Renaming):
    """A wishlist category to rename on Steam."""

    apply: bool = False
    """Go ahead, instead of asking first."""


class _Notifying(_Named):
    """A wishlist category whose notifications to turn on or off on Steam."""

    on: bool
    """Whether they are to be on."""
    apply: bool = False
    """Go ahead, instead of asking first."""


class _Moving(BaseModel):
    """A tracking status to move one place."""

    name: str
    """Its name."""
    up: bool
    """Up, towards the first, or down, towards the last."""


class _Removing(BaseModel):
    """A tracking status to remove."""

    name: str
    """Its name."""
    to: str = ""
    """The status its apps move to; empty when no app has it."""


class _Chosen(BaseModel):
    """Chosen apps: ticked, or kept by a grid's filter."""

    appids: list[int] | None = None
    """
    The apps ticked, or ``None`` for those a grid's filter keeps. Organizing skips one no app
    has; a sync still asks the sources about it.
    """
    grid: str | None = None
    """The table or report whose filter keeps the apps, or ``None`` for ticked apps."""
    where: str = ""
    """That grid's filter, as the grid applied it; empty for none."""
    apply: bool = False
    """
    Go ahead, instead of asking first: a Steam write previews whatever was chosen, the others ask
    about a grid's apps alone.
    """


class _Organizing(_Chosen):
    """What to organize: the apps, ticked or kept by a grid's filter, and what to do to them."""

    action: OrganizeAction
    """What to do."""
    target: str = ""
    """The tracking status or custom list, as typed; unused to clear a status."""


class _Writing(_Chosen):
    """A change to the account's lists on Steam: the apps, ticked or kept by a grid's filter."""

    action: WriteAction
    """The change."""
    reason: IgnoreReason = IgnoreReason.NOT_INTERESTED
    """Why to ignore them, by Steam's number; no other change reads it."""
    category: str = ""
    """The wishlist category to put them in or take them out of, as typed."""
    tag: str = ""
    """The tag to apply to them, report on them or withdraw from them, as typed or previewed."""
    tagid: int | None = None
    """Its id, from the preview or from a button that names it; ``None`` to find it by its name."""
    match: bool = False
    """Make the category hold exactly the apps a grid's filter keeps, instead of only adding."""
    out: list[int] = []
    """The apps a match takes out, as its preview named them."""
    create: bool = False
    """
    Create the category when the wishlist has none of its name, or apply a tag Steam doesn't
    list, as the preview said.
    """

    @field_validator("action")
    @classmethod
    def _of_chosen_apps(cls, action: WriteAction) -> WriteAction:
        """
        Refuse a ranking, which is the whole wishlist's order.

        :param action: The change.
        :return: The change.
        :raise ValueError: When it is a ranking: chosen apps would go first, unlike its preview.
        """
        if action is WriteAction.WISHLIST_RANK:
            message = "a ranking takes the whole wishlist, not chosen apps"
            raise ValueError(message)
        return action

    @model_validator(mode="after")
    def _as_previewed(self) -> Self:
        """
        Refuse a match of anything but a category, of ticked rows, or of a filter nobody previewed.

        :return: The change.
        :raise ValueError: When it is one, or takes apps out without being a match: what the
            category holds besides would go unseen.
        """
        if (self.match or self.out) and self.action is not WriteAction.CATEGORY_ADD:
            message = "only a wishlist category matches a filter"
            raise ValueError(message)
        if self.out and not self.match:
            message = "only a match takes apps out beside those it puts in"
            raise ValueError(message)
        if self.match and (self.grid is None) != self.apply:
            message = "a match takes every row the filter keeps, then the apps its preview named"
            raise ValueError(message)
        return self


class _Ranked(BaseModel):
    """The wishlist's new order, as the Ranking page showed it."""

    appids: Annotated[list[int], Field(min_length=1)]
    """Its apps, in that order."""
    order: str = ""
    """The ORDER BY that gave it, for the profile to keep; empty for an undo, which it doesn't."""
    keep: str = ""
    """The ranks whose apps stayed."""


class _Syncing(BaseModel):
    """A sync to start, as the command line names its steps and options."""

    steps: list[Step] = []
    """The steps to run, in their own order; all of them when none is named."""
    force: bool = False
    """Fetch fresh answers too."""
    catalog_reviews: bool = False
    """Fetch exact review totals for every app with enough reviews."""
    augmented_all: bool = False
    """Ask Augmented Steam about every stale account app, 18 s apart."""


class _Fetching(BaseModel):
    """A full catalog fetch to start."""

    force: bool = False
    """Fetch fresh full entries too."""


class _Scripts(StaticFiles):
    """The static files, scripts typed as JavaScript whatever the system maps ``.js`` to."""

    @override
    def file_response(
        self,
        full_path: str | PathLike[str],
        stat_result: stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        """
        Answer with a file, typing a script as JavaScript.

        Starlette types a file as :mod:`mimetypes` does, which on Windows reads the registry: a
        system mapping ``.js`` to plain text would keep the browser from running a module.

        :param full_path: The file.
        :param stat_result: Its size and times.
        :param scope: The request.
        :param status_code: The answer's status.
        :return: The answer.
        """
        response = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).endswith(".js"):
            response.headers["content-type"] = "text/javascript; charset=utf-8"
        return response


async def _guard(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """
    Refuse another site's request, and one that could change something from anywhere but here.

    A browser names the site behind each request in ``Sec-Fetch-Site``. Another site's page may
    open one of ours, as a link does, but not have the browser fetch, frame or run one: a GET
    runs the user's SQL, and the page could time it. A request that could change something
    (any method but GET and HEAD) needs the server's own ``Origin`` besides.

    :param request: The request.
    :param call_next: What answers it.
    :return: The answer, which forbids scripts but the server's own and is for this origin
        alone; 403 for a refused request.
    """
    headers = request.headers
    opened = (headers.get("sec-fetch-mode"), headers.get("sec-fetch-dest")) == (
        "navigate",
        "document",
    )
    foreign = headers.get("sec-fetch-site") in _FOREIGN and not opened
    own = f"http://{headers.get('host', '')}"
    if foreign or (request.method not in _SAFE and headers.get("origin") != own):
        response: Response = PlainTextResponse(
            "refused: only steam-manager's own pages may send this", status_code=403
        )
    else:
        response = await call_next(request)
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


def _unreadable(_request: Request, error: RequestValidationError) -> JSONResponse:
    """
    Answer a request the server can't read with each field's problem, never what was sent.

    FastAPI's own answer, a 422, echoes the input, and a body can hold a password or a key.

    :param _request: The request.
    :param error: What FastAPI found wrong with it.
    :return: A 400 holding the problems as ``error``, such as ``body.appids: Input should be…``.
    """
    problems = "; ".join(
        f"{'.'.join(map(str, failure['loc']))}: {failure['msg']}" for failure in error.errors()
    )
    return JSONResponse({"error": problems}, status_code=400)


def _columns(profile: WebProfile, name: str) -> list[GridColumn]:
    """
    List a grid's columns, each with its kind.

    :param profile: The profile.
    :param name: Its table or report, already checked.
    :return: The columns, in order.
    """
    built = reports(home_country=profile.settings.home_country)
    return grid_columns(profile.reader, name, report=built.get(name))


def make_web_app(profiles: Sequence[WebProfile], context: Context) -> FastAPI:
    """
    Build the web interface over some profiles.

    :param profiles: The profiles to show, each already opened.
    :param context: What the commands run with: the syncs the server starts run with it too,
        and its date dates a change to the user's own data.
    :return: The application, for uvicorn to serve. Its shutdown stops a running sync and waits
        for it, as Ctrl-C stops the command's; so does ``app.state.close()``, for a server
        that ended without its shutdown, which then closes every profile it serves, those it
        added included.
    """
    served = {profile.settings.steamid: profile for profile in profiles}
    runs = Runs()
    saving = threading.Lock()  # two saves of a settings file at once would each drop the other's

    def close() -> None:
        _stop_syncs(runs)
        for profile in list(served.values()):
            profile.close()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        _stop_syncs(runs)

    environment = Environment(
        loader=PackageLoader("steam_manager.web"), autoescape=True, undefined=StrictUndefined
    )
    environment.filters["apps"] = app_count
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.close = close
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(HOSTS))
    app.middleware("http")(_guard)
    app.exception_handler(RequestValidationError)(_unreadable)
    app.exception_handler(SettingsError)(lambda _request, error: refused(error))
    app.mount("/static", _Scripts(packages=[("steam_manager.web", "static")]), name="static")
    templates = Jinja2Templates(env=environment)
    _browsing(app, served, templates)
    _showing_apps(app, served, templates)
    _filtering(app, served)
    _downloading(app, served)
    _choosing(app, served, saving)
    preset_routes(app, served=served, saving=saving)
    _organizing(app, served, context.today)
    _setting(app, served, templates, context.today)
    _syncing(app, served, templates, context, runs)
    _syncing_apps(app, served, context, runs)
    _writing_to_steam(app, served, context, runs)
    _changing_categories(app, served, context, runs)
    _ranking(app, served, templates, context, saving=saving, runs=runs)
    forget_sign_in = signin_routes(app, served=served, context=context, runs=runs)
    profile_routes(
        app,
        served=served,
        templates=templates,
        context=context,
        saving=saving,
        runs=runs,
        forget_sign_in=forget_sign_in,
    )
    chart_routes(app, served=served, templates=templates)
    return app


def _browsing(app: FastAPI, served: Mapping[int, WebProfile], templates: Jinja2Templates) -> None:
    """
    Serve the pages, and the rows and orders a grid asks for.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    """

    @app.get("/favicon.ico")
    def icon() -> Response:
        # A browser asks for one on its first load: answered empty, not with a 404 it logs.
        return Response(status_code=204)

    @app.get("/")
    def index(request: Request) -> Response:
        if len(served) == 1:
            return RedirectResponse(f"/p/{next(iter(served))}/grid/{_FIRST_PAGE}")
        return listing(request)

    @app.get("/profiles")
    def listing(request: Request) -> Response:
        # Copied first: a profile added or removed meanwhile changes the mapping's size.
        settings = [profile.settings for profile in list(served.values())]
        page = {"profiles": settings, "languages": sorted(API_LANGUAGES)}
        return templates.TemplateResponse(request, "profiles.html", page)

    @app.get("/p/{steamid}/grid/{name}")
    def grid(  # pylint: disable=too-many-locals  # the page's query, then what the page shows
        request: Request,
        steamid: int,
        name: str,
        *,
        where: str | None = None,
        order: str | None = None,
        size: int = DEFAULT_PAGE_SIZE,
        columns: Annotated[list[str] | None, Query()] = None,
        preset: str | None = None,
    ) -> Response:
        profile = served_profile(served, steamid, name)
        names = exportable(profile.reader)
        built = reports(home_country=profile.settings.home_country)
        every = grid_columns(profile.reader, name, report=built.get(name))
        settings = read_settings(profile.folder)
        state = grid_state(
            profile.reader,
            settings,
            name,
            every,
            preset=preset,
            where=where,
            order=order,
            asked=columns,
        )
        where, order, shown = state.where, state.order, state.shown
        showing = set(shown)
        hidden = [column for column in every if column.name not in showing]
        kinds = {column.name: column.kind for column in every}
        # Whole, even holding "?" or "/": a table the user made may be named anything.
        quoted = quote(name, safe="")
        config = {
            "name": name,
            "rows": f"/p/{steamid}/rows/{quoted}",
            "reorder": f"/p/{steamid}/order",
            "filter": f"/p/{steamid}/filter/{quoted}",
            "values": f"/p/{steamid}/values/{quoted}",
            "keep": f"/p/{steamid}/columns/{quoted}",
            "app": f"/p/{steamid}/app",
            "download": f"/p/{steamid}/download/{quoted}",
            "organize": f"/p/{steamid}/organize" if "appid" in kinds else None,
            "sync": f"/p/{steamid}/sync" if "appid" in kinds else None,
            "steam": f"/p/{steamid}/steam" if "appid" in kinds else None,
            "where": where,
            "order": order,
            "preset": state.preset,
            "size": size if size in (*PAGE_SIZES, EVERY_ROW) else DEFAULT_PAGE_SIZE,
            "page_sizes": PAGE_SIZES,
            "columns": [
                *({"name": column, "kind": kinds[column], "shown": True} for column in shown),
                *({"name": column.name, "kind": column.kind, "shown": False} for column in hidden),
            ],
        }
        report_names = [report for report in built if report in names]
        context = {
            "settings": profile.settings,
            "name": name,
            "writes": [write for writes in STEAM_LISTS.values() for write in writes],
            "sorts": [Write(WriteAction.CATEGORY_ADD), Write(WriteAction.CATEGORY_REMOVE)],
            "categories": _known_categories(profile.reader) or [],
            "taggings": [Write(action) for action in _TAGGING],
            "tags": known_tags(profile.reader),
            "where": where,
            "order": order,
            "report_names": report_names,
            "table_names": [table for table in names if table not in report_names],
            "formats": list(Format),
            "statuses": [each for each, _ in statuses.listed(profile.reader)],
            "lists": [each for each, _ in custom_lists.listed(profile.reader)],
            "chart": f"/p/{steamid}/chart/{quoted}?{urlencode({'where': where, 'order': order})}",
            # The whole wishlist is ranked, whatever the filter keeps.
            "ranking": f"/p/{steamid}/ranking{f'?{urlencode({"order": order})}' if order else ''}"
            if name == "v_wishlist"
            else None,
            "config": config,
            "menu": preset_menu(
                steamid,
                settings,
                PresetKind.GRID,
                name,
                opened=state.preset,
                changed=state.changed,
            ),
            "asked_columns": state.carried,
            "notice": state.notice,
        }
        # Back asks for it again: its menu and its rows may have changed since.
        headers = {"Cache-Control": "no-store"}
        return templates.TemplateResponse(
            request, "grid.html", context, status_code=state.status, headers=headers
        )

    @app.get("/p/{steamid}/rows/{name}")
    def rows(
        steamid: int,
        name: str,
        *,
        where: str = "",
        order: str = "",
        page: int = 1,
        size: int = DEFAULT_PAGE_SIZE,
        columns: Annotated[list[str] | None, Query()] = None,
    ) -> Response:
        profile = served_profile(served, steamid, name)
        try:
            found = read_page(
                profile.reader,
                name,
                where=where,
                order=order,
                page=page,
                size=size,
                columns=columns or (),
            )
        except QueryError as error:
            return refused(error)
        data = [dict(zip(found.columns, row, strict=True)) for row in found.rows]
        last_page = 1 if size == EVERY_ROW else max(1, math.ceil(found.total / size))
        # Back to a grid asks for its rows again: a run may have just changed them.
        return JSONResponse(
            {"last_page": last_page, "last_row": found.total, "data": data},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/p/{steamid}/order")
    def reorder(steamid: int, column: str, order: str = "") -> Response:
        served_profile(served, steamid)
        try:
            return JSONResponse({"order": order_to_front(order, column)})
        except QueryError as error:
            return refused(error)


def _showing_apps(
    app: FastAPI, served: Mapping[int, WebProfile], templates: Jinja2Templates
) -> None:
    """
    Serve each app's page: everything the database holds about it.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    """

    @app.get("/p/{steamid}/app/{appid}")
    def app_page(request: Request, steamid: int, appid: int) -> Response:
        profile = served_profile(served, steamid)
        sections = app_sections(profile.reader, appid)
        if not sections:
            raise HTTPException(404, f"the database holds nothing about app {appid}")
        records = {
            section.table: dict(zip(section.columns, section.rows[0], strict=True))
            for section in sections
            if section.column == "appid"
        }
        name = records.get("app", {}).get("name") or f"App {appid}"
        deal = records.get("itad_app", {}).get("itad_best_url")
        known = _known_categories(profile.reader)
        context = {
            "settings": profile.settings,
            "appid": appid,
            "name": name,
            # A link the user follows goes only to a web page, whatever IsThereAnyDeal sent.
            "deal": deal if isinstance(deal, str) and deal.startswith("https://") else None,
            "images": app_images(sections),
            "sections": sections,
            "app_url": f"/p/{steamid}/app",
            "status": statuses.status_of(profile.reader, appid),
            "lists": custom_lists.lists_of(profile.reader, appid),
            "statuses": [each for each, _ in statuses.listed(profile.reader)],
            "list_names": [each for each, _ in custom_lists.listed(profile.reader)],
            "steam_lists": steam_lists(profile.reader, appid),
            "wishlisted": "wishlist_item" in records,
            "categories": known,
            "inside": [each for each in known or [] if appid in each.apps],
            "app_tags": tags_of(profile.reader, appid),
            "tags": known_tags(profile.reader),
        }
        # Back from the Sync page asks for it again: the run just changed what it shows.
        headers = {"Cache-Control": "no-store"}
        return templates.TemplateResponse(request, "app.html", context, headers=headers)


def _downloading(app: FastAPI, served: Mapping[int, WebProfile]) -> None:
    """
    Serve what a grid shows as a file: the rows its filter keeps, in its order, in its columns.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    """

    @app.get("/p/{steamid}/download/{name}")
    def download(  # the grid, then its format, filter, order and columns
        request: Request,
        steamid: int,
        name: str,
        *,
        fmt: Annotated[Format, Query(alias="format")],
        where: str = "",
        order: str = "",
        columns: Annotated[list[str] | None, Query()] = None,
    ) -> Response:
        # Not even by navigating, as a link may open a page: a download runs for minutes.
        if request.headers.get("sec-fetch-site") in _FOREIGN:
            raise HTTPException(403, "refused: only steam-manager's own pages may download")
        profile = served_profile(served, steamid, name)
        known = [column.name for column in _columns(profile, name)]
        chosen = columns or known
        if unknown := [column for column in chosen if column not in known]:
            return refused(QueryError(f"{name} has no column {unknown[0]!r}"))
        # pylint: disable-next=consider-using-with  # _chunks closes it once it is sent
        output = SpooledTemporaryFile(max_size=_SPOOLED_BYTES)  # noqa: SIM115  # as above
        try:
            _write_rows(
                profile.reader, name, fmt, output, columns=chosen, where=where, order=order
            )
        except (QueryError, MissingExtraError, TooManyRowsError) as error:
            output.close()
            return refused(error)
        except BaseException:
            output.close()
            raise
        disposition = f"attachment; filename*=UTF-8''{quote(f'{name}.{fmt}')}"
        return StreamingResponse(
            _chunks(output),
            media_type="application/octet-stream",
            headers={"Content-Disposition": disposition},
        )


def _write_rows(  # the grid, its format and output, then what it shows
    engine: Engine,
    name: str,
    fmt: Format,
    output: IO[bytes],
    *,
    columns: Sequence[str],
    where: str,
    order: str,
) -> None:
    """
    Write the rows a grid shows, with SQLite allowing the user's SQL nothing but reading.

    Its time limit is :data:`DOWNLOAD_SECONDS`, as a whole export outlasts the one a page has.

    :param engine: The profile database, opened with
        :func:`~steam_manager.browse.grid.open_reader`.
    :param name: The table or report, already checked.
    :param fmt: The format.
    :param output: Where the rows go.
    :param columns: The columns to write, already checked, in order.
    :param where: The user's filter; empty for none.
    :param order: The user's ORDER BY, without the keywords; empty for none.
    :raise steam_manager.browse.sql.QueryError: When a fragment is refused, SQLite refuses or
        fails the query, or it runs past its time limit.
    :raise steam_manager.export.MissingExtraError: When the format needs an extra that isn't
        installed.
    :raise steam_manager.export.TooManyRowsError: When Excel is asked for more rows than a sheet
        holds.
    """
    statement = select_text(name, columns=columns, where=where, order=order)
    with engine.connect() as connection:
        types = declared_types(connection, name)
        declared = [types[column] for column in columns]
        with guarded(connection, seconds=DOWNLOAD_SECONDS):
            try:
                export_rows(connection, statement, fmt, output, declared=declared)
            except DBAPIError as error:
                raise query_error(error, DOWNLOAD_SECONDS) from error


def _chunks(output: IO[bytes]) -> Iterator[bytes]:
    """
    Read a written file from its start, and close it once read.

    :param output: The file.
    :yield: Its bytes, a chunk at a time.
    """
    with output:
        output.seek(0)
        yield from iter(partial(output.read, _CHUNK_BYTES), b"")


def _filtering(app: FastAPI, served: Mapping[int, WebProfile]) -> None:
    """
    Serve a header filter's SQL, and the names a list column's filter offers.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    """

    @app.get("/p/{steamid}/filter/{name}")
    def add_filter(
        steamid: int, name: str, *, column: str, value: str, where: str = ""
    ) -> Response:
        profile = served_profile(served, steamid, name)
        found = {each.name: each for each in _columns(profile, name)}
        if column not in found:
            return refused(QueryError(f"{name} has no column {column!r}"))
        try:
            return JSONResponse(
                {"where": and_condition(where, column_filter(found[column], value))}
            )
        except QueryError as error:
            return refused(error)

    @app.get("/p/{steamid}/values/{name}/{column}")
    def values(steamid: int, name: str, column: str) -> Response:
        profile = served_profile(served, steamid, name)
        try:
            return JSONResponse({"values": list_values(profile.reader, name, column)})
        except QueryError as error:
            return refused(error)


def _choosing(app: FastAPI, served: Mapping[int, WebProfile], saving: threading.Lock) -> None:
    """
    Keep the columns the user chose for a grid in the profile's settings.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param saving: Held while the profile's settings file is rewritten.
    """

    @app.put("/p/{steamid}/columns/{name}")
    def keep_columns(
        steamid: int, name: str, columns: Annotated[list[str], Body(embed=True)]
    ) -> Response:
        with saving:
            # Found under the lock a removal takes it out under, as a settings save finds it.
            profile = served_profile(served, steamid, name)
            existing = {column.name for column in _columns(profile, name)}
            chosen = tuple(dict.fromkeys(column for column in columns if column in existing))
            settings = read_settings(profile.folder)
            kept = {grid: shown for grid, shown in settings.columns.items() if grid != name}
            if chosen:
                kept[name] = chosen
            save_settings(
                profile.folder, settings.model_copy(update={"columns": frozendict(kept)})
            )
        return Response(status_code=204)


def _organizing(app: FastAPI, served: Mapping[int, WebProfile], today: Callable[[], date]) -> None:
    """
    Give apps a tracking status or put them in a custom list, or take either away.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param today: Tells the local date, which a status given is dated by.
    """

    @app.post("/p/{steamid}/organize")
    def organize(steamid: int, asked: _Organizing) -> Response:
        profile = served_profile(served, steamid, asked.grid)
        try:
            appids, none = _chosen_appids(profile, asked)
            name = _named(asked)
            if not appids:
                return JSONResponse({"apps": 0, "message": none})
            if asked.grid is not None and not asked.apply:
                question = _question(profile, asked.action, name, len(appids))
                return JSONResponse({"apps": len(appids), "question": question})
            message = _change(profile, asked.action, name, appids, today())
        except (UserDataError, QueryError) as error:
            return refused(error)
        except OperationalError as error:
            if not is_busy(error):
                raise
            return JSONResponse({"error": BUSY}, status_code=409)
        return JSONResponse(
            {
                "apps": len(appids),
                "message": message,
                "statuses": [each for each, _ in statuses.listed(profile.reader)],
                "lists": [each for each, _ in custom_lists.listed(profile.reader)],
            }
        )


def _chosen_appids(profile: WebProfile, asked: _Chosen) -> tuple[list[int], str]:
    """
    Read the apps a request chose: those ticked, or those a grid's filter keeps.

    :param profile: The profile.
    :param asked: The request.
    :return: The appids, in order, and what to say when there are none.
    :raise UserDataError: When the request names both, or neither.
    :raise QueryError: When the grid's filter can't run.
    """
    if (asked.appids is None) == (asked.grid is None):
        message = "name the apps, or the grid whose filter keeps them"
        raise UserDataError(message)
    if asked.grid is not None:
        appids = filtered_appids(profile.reader, asked.grid, where=asked.where)
        return appids, "The filter keeps no app."
    return _apps(asked.appids or []), "The ticked rows name no app."


def _apps(values: Iterable[int]) -> list[int]:
    """
    Keep the numbers that can be apps.

    :param values: What a request sent.
    :return: The appids, each once, in order.
    """
    return sorted({each for each in values if 0 < each <= _LARGEST})


def _known_categories(engine: Engine) -> list[Category] | None:
    """
    Read the wishlist's categories, if a sync brought them.

    :param engine: The profile database.
    :return: The categories, or ``None`` when no signed-in sync has fetched them.
    """
    try:
        return categories(engine)
    except UserDataError:
        return None


def _named(asked: _Organizing) -> str:
    """
    Read the tracking status or custom list a request names.

    :param asked: The request.
    :return: The name without the spaces around it.
    :raise steam_manager.organize.common.UserDataError: When a status to give or a list to add to
        is left empty or holds a control character.
    """
    match asked.action:
        case OrganizeAction.SET_STATUS:
            return clean_name(asked.target, _STATUS)
        case OrganizeAction.ADD_TO_LIST:
            return clean_name(asked.target, _LIST)
        case _:
            return asked.target.strip()


def _question(profile: WebProfile, action: OrganizeAction, name: str, count: int) -> str:
    """
    Ask before changing the apps a grid's filter keeps, saying what it creates.

    :param profile: The profile.
    :param action: What to do.
    :param name: The tracking status or custom list.
    :param count: How many apps the filter keeps.
    :return: The question.
    :raise steam_manager.organize.custom_lists.ListError: When the list to take them out of
        doesn't exist.
    """
    apps = app_count(count)
    match action:
        case OrganizeAction.SET_STATUS:
            there = [each for each, _ in statuses.listed(profile.reader)]
            creates = "" if name in there else f" It creates the status {name}."
            return f"Give the status {name} to {apps}, every one the filter keeps?{creates}"
        case OrganizeAction.CLEAR_STATUS:
            return f"Clear the status of {apps}, every one the filter keeps?"
        case OrganizeAction.ADD_TO_LIST:
            there = [each for each, _ in custom_lists.listed(profile.reader)]
            creates = "" if name in there else f" It creates the list {name}."
            return f"Add {apps}, every one the filter keeps, to {name}?{creates}"
        case OrganizeAction.REMOVE_FROM_LIST:
            custom_lists.known(profile.reader, name)
            return f"Take {apps}, every one the filter keeps, out of {name}?"


def _change(  # the profile, then what to do, to which apps and when
    profile: WebProfile, action: OrganizeAction, name: str, appids: Sequence[int], day: date
) -> str:
    """
    Change the apps' tracking status or custom list, and say what changed.

    :param profile: The profile.
    :param action: What to do.
    :param name: The tracking status or custom list.
    :param appids: The apps.
    :param day: The local date, which a status given is dated by.
    :return: What changed, in a sentence or two.
    :raise steam_manager.organize.common.UserDataError: When the list to take them out of doesn't
        exist.
    :raise sqlalchemy.exc.OperationalError: When another program holds the write lock for too
        long.
    """
    writer = profile.writer
    match action:
        case OrganizeAction.SET_STATUS:
            given = statuses.give(writer, name, appids, day, create=True)
            had = f"; {app_count(given.had)} had it already" if given.had else ""
            created = f" Created the status {name}." if given.created else ""
            done = f"Gave {name} to {app_count(given.changed)}{had}.{created}"
            return done + _not_fetched(profile, appids)
        case OrganizeAction.CLEAR_STATUS:
            return f"Cleared the status of {app_count(statuses.clear(writer, appids))}."
        case OrganizeAction.ADD_TO_LIST:
            added = custom_lists.add(writer, name, appids, create=True)
            were = "was" if added.had == 1 else "were"
            had = f"; {app_count(added.had)} {were} in it already" if added.had else ""
            created = f" Created the list {name}." if added.created else ""
            done = f"Added {app_count(added.added)} to {name}{had}.{created}"
            return done + _not_fetched(profile, appids)
        case OrganizeAction.REMOVE_FROM_LIST:
            return f"Took {app_count(custom_lists.remove(writer, name, appids))} out of {name}."


def _not_fetched(profile: WebProfile, appids: Iterable[int]) -> str:
    """
    Count the apps no sync has fetched yet, which the next sync fetches.

    :param profile: The profile.
    :param appids: The apps.
    :return: A sentence saying so, with a space before it, or nothing when there are none.
    """
    unknown = unknown_apps(profile.reader, appids)
    if not unknown:
        return ""
    are, them = ("isn't", "it") if len(unknown) == 1 else ("aren't", "them")
    return f" {app_count(len(unknown))} {are} in the database yet: the next sync fetches {them}."


def _changed(change: Callable[[], object]) -> Response:
    """
    Change the statuses or lists, answering what the page needs to know.

    :param change: The change, which raises when it is refused.
    :return: A 204, a 400 with the reason, or a 409 when another program holds the database.
    :raise sqlalchemy.exc.OperationalError: When the database fails otherwise than being busy.
    """
    try:
        change()
    except UserDataError as error:
        return refused(error)
    except OperationalError as error:
        if not is_busy(error):
            raise
        return JSONResponse({"error": BUSY}, status_code=409)
    return Response(status_code=204)


def _setting(
    app: FastAPI,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    today: Callable[[], date],
) -> None:
    """
    Serve the Statuses and lists page, and the changes it asks for.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    :param today: Tells the local date, which apps moved to another status are dated by.
    """

    @app.get("/p/{steamid}/statuses-and-lists")
    def statuses_and_lists(request: Request, steamid: int) -> Response:
        profile = served_profile(served, steamid)
        context = {
            "settings": profile.settings,
            "statuses": statuses.listed(profile.reader),
            "lists": custom_lists.listed(profile.reader),
            "categories": _known_categories(profile.reader),
        }
        # Back from the Sync page asks for it again: the run just changed what it shows.
        headers = {"Cache-Control": "no-store"}
        return templates.TemplateResponse(
            request, "statuses_and_lists.html", context, headers=headers
        )

    @app.post("/p/{steamid}/statuses/add")
    def add_status(steamid: int, asked: _Named) -> Response:
        return _changed(partial(statuses.add, served_profile(served, steamid).writer, asked.name))

    @app.post("/p/{steamid}/statuses/rename")
    def rename_status(steamid: int, asked: _Renaming) -> Response:
        writer = served_profile(served, steamid).writer
        return _changed(partial(statuses.rename, writer, asked.name, asked.new))

    @app.post("/p/{steamid}/statuses/move")
    def move_status(steamid: int, asked: _Moving) -> Response:
        writer = served_profile(served, steamid).writer
        return _changed(partial(statuses.move, writer, asked.name, up=asked.up))

    @app.post("/p/{steamid}/statuses/remove")
    def remove_status(steamid: int, asked: _Removing) -> Response:
        writer = served_profile(served, steamid).writer
        to = asked.to or None
        return _changed(partial(statuses.remove, writer, asked.name, to=to, today=today()))

    @app.post("/p/{steamid}/lists/create")
    def create_list(steamid: int, asked: _Named) -> Response:
        return _changed(
            partial(custom_lists.create, served_profile(served, steamid).writer, asked.name)
        )

    @app.post("/p/{steamid}/lists/rename")
    def rename_list(steamid: int, asked: _Renaming) -> Response:
        writer = served_profile(served, steamid).writer
        return _changed(partial(custom_lists.rename, writer, asked.name, asked.new))

    @app.post("/p/{steamid}/lists/delete")
    def delete_list(steamid: int, asked: _Named) -> Response:
        writer = served_profile(served, steamid).writer
        return _changed(partial(custom_lists.delete_list, writer, asked.name))


def _stop_syncs(runs: Runs) -> None:
    """
    Stop the sync going on, if any, saying so first, and wait for it: a load under way ends first.

    :param runs: The syncs.
    """
    running = runs.running()
    if running is not None:
        # Logged as a warning, which the console shows: the wait can take minutes.
        _LOGGER.warning("Stopping what runs for %s: a load under way ends first", running)
    runs.stop_all()


async def _ending(work: Work, progress: Progress) -> SyncOutcome:
    """
    Run a sync's work, ending as its command does on an error any command can meet.

    :param work: The work.
    :param progress: Shows its parts.
    :return: What the work returned; or, for an error any command can meet, such as a database
        another program holds, code 1 and the command's ``error:`` line.
    :raise Exception: The work's error, when it is a bug.
    """
    try:
        return await work(progress)
    except Exception as error:
        message = reported(error)
        if message is None:
            raise
        return SyncOutcome(1, [], [f"error: {message}"])


def _syncing(
    app: FastAPI,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    context: Context,
    runs: Runs,
) -> None:
    """
    Serve the Sync page, and start, show and stop the syncs it asks for, one at a time.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    :param context: What the syncs run with.
    :param runs: The syncs.
    """

    @app.get("/p/{steamid}/sync")
    def sync_page(request: Request, steamid: int) -> Response:
        profile = served_profile(served, steamid)
        page = {"settings": profile.settings, "steps": [str(step) for step in Step]}
        return templates.TemplateResponse(request, "sync.html", page)

    @app.get("/p/{steamid}/sync/progress")
    def progress(steamid: int) -> Response:
        served_profile(served, steamid)
        return JSONResponse(runs.state(steamid))

    @app.post("/p/{steamid}/sync/run")
    def sync(steamid: int, asked: _Syncing) -> Response:
        folder = served_profile(served, steamid).folder
        return _started(
            runs,
            steamid,
            "sync",
            lambda progress: run_sync(
                context,
                folder,
                steps=asked.steps,
                force=asked.force,
                catalog_reviews=asked.catalog_reviews,
                augmented_all=asked.augmented_all,
                progress=progress,
            ),
        )

    @app.post("/p/{steamid}/sync/catalog")
    def catalog(steamid: int, asked: _Fetching) -> Response:
        folder = served_profile(served, steamid).folder
        return _started(
            runs,
            steamid,
            "catalog",
            lambda progress: run_full_catalog(
                context, folder, force=asked.force, progress=progress
            ),
        )

    @app.post("/p/{steamid}/sync/stop")
    def stop(steamid: int) -> Response:
        served_profile(served, steamid)
        if not runs.stop(steamid):
            return JSONResponse({"error": f"nothing is running for {steamid}"}, status_code=409)
        return Response(status_code=204)


def _started(runs: Runs, steamid: int, what: What, work: Work) -> Response:
    """
    Start a run, unless one is running, ending it as its command would on a user's error.

    :param runs: The syncs.
    :param steamid: The profile's SteamID64.
    :param what: What the run does.
    :param work: The run.
    :return: The run's state, or why it didn't start: a 409 while a run goes on, or while the
        profile's sign-in or the profile changes.
    """
    try:
        running = runs.start(steamid, what, partial(_ending, work))
    except ChangingError as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    if running is not None:
        return _already_running(running)
    return JSONResponse(runs.state(steamid), status_code=202)


def _running_refusal(runs: Runs) -> JSONResponse | None:
    """
    Refuse a start while a run goes on, before any work to prepare it.

    :param runs: The syncs.
    :return: The 409 naming the profile whose run goes on, or ``None`` when none does.
    """
    running = runs.running()
    return None if running is None else _already_running(running)


def _already_running(steamid: int) -> JSONResponse:
    """
    Say a start waits for the run going on.

    :param steamid: The SteamID64 of the profile whose run goes on.
    :return: The 409.
    """
    message = (
        f"a sync or a Steam write is already running for {steamid}: wait for it to end, or stop it"
    )
    return JSONResponse({"error": message}, status_code=409)


def _syncing_apps(
    app: FastAPI, served: Mapping[int, WebProfile], context: Context, runs: Runs
) -> None:
    """
    Sync chosen apps: ticked, or kept by a grid's filter once the user agrees.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the syncs run with.
    :param runs: The syncs.
    """

    @app.post("/p/{steamid}/sync/apps")
    def sync_apps(steamid: int, asked: _Chosen) -> Response:
        profile = served_profile(served, steamid, asked.grid)
        if (refusal := _running_refusal(runs)) is not None:
            return refusal  # before the filter's question, which a start couldn't follow
        try:
            appids, none = _chosen_appids(profile, asked)
        except (UserDataError, QueryError) as error:
            return refused(error)
        if not appids:
            return JSONResponse({"apps": 0, "message": none})
        if asked.grid is not None and not asked.apply:
            question = (
                f"Sync {app_count(len(appids))}, every one the filter keeps? It asks every"
                " source the profile uses about each again."
            )
            return JSONResponse({"apps": len(appids), "question": question})
        return _started(
            runs,
            steamid,
            "apps",
            lambda progress: run_sync(context, profile.folder, appids=appids, progress=progress),
        )


def _writing_to_steam(
    app: FastAPI, served: Mapping[int, WebProfile], context: Context, runs: Runs
) -> None:
    """
    Change chosen apps on the account's lists on Steam, once the user agreed to the preview.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the writes run with.
    :param runs: The syncs and writes.
    """

    @app.post("/p/{steamid}/steam")
    def steam(steamid: int, asked: _Writing) -> Response:
        profile = served_profile(served, steamid, asked.grid)
        if (refusal := _running_refusal(runs)) is not None:
            return refusal  # before the preview, which a start couldn't follow
        try:
            appids, none = _chosen_appids(profile, asked)
            if not asked.apply:
                return _previewed(profile.reader, asked, appids, none)
        except (UserDataError, QueryError) as error:
            return refused(error)
        write = _wanted(asked, create=asked.create)
        taking = Write(WriteAction.CATEGORY_REMOVE, category=asked.category)
        sending = ((write, appids), (taking, _apps(asked.out)))
        writes = [(each, apps) for each, apps in sending if apps]
        if not writes:
            return JSONResponse({"apps": 0, "message": none})
        return _started(
            runs,
            steamid,
            "write",
            lambda progress: run_write(
                context,
                profile.folder,
                writes,
                progress=progress,
                what=MATCH if asked.match else "",
            ),
        )


def _changing_categories(
    app: FastAPI, served: Mapping[int, WebProfile], context: Context, runs: Runs
) -> None:
    """
    Rename a wishlist category on Steam, or switch its notifications, once the user agreed.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the writes run with.
    :param runs: The syncs and writes.
    """

    def change(steamid: int, name: str, *, to: str | bool, apply: bool) -> Response:
        profile = served_profile(served, steamid)
        if (refusal := _running_refusal(runs)) is not None:
            return refusal  # before the question, which a start couldn't follow
        try:
            wanted = change_of(profile.reader, name, to=to)
        except UserDataError as error:
            return refused(error)
        told = "\n".join(wanted.lines())
        if not wanted.needed:
            return JSONResponse({"apps": 0, "message": told})
        if not apply:
            return JSONResponse({"question": f"{told}\n\nGo ahead?"})
        return _started(
            runs,
            steamid,
            "category",
            lambda progress: run_category_change(
                context, profile.folder, wanted, progress=progress
            ),
        )

    @app.post("/p/{steamid}/categories/rename")
    def rename_category(steamid: int, asked: _CategoryRenaming) -> Response:
        return change(steamid, asked.name, to=asked.new, apply=asked.apply)

    @app.post("/p/{steamid}/categories/notify")
    def notify_category(steamid: int, asked: _Notifying) -> Response:
        return change(steamid, asked.name, to=asked.on, apply=asked.apply)


def _wanted(asked: _Writing, *, create: bool) -> Write:
    """
    Read the change a page asks for.

    :param asked: What it sent.
    :param create: Whether the change may create a category or a tag.
    :return: The change.
    """
    return Write(
        asked.action,
        asked.reason,
        asked.category,
        create=create,
        tag=asked.tag,
        tagid=asked.tagid,
    )


def _previewed(engine: Engine, asked: _Writing, appids: Sequence[int], none: str) -> Response:
    """
    Preview a change to the account's lists, for the page to ask about and send back.

    :param engine: The profile database, which is only read.
    :param asked: The change.
    :param appids: The apps chosen.
    :param none: What to say when there are none.
    :return: The question, with the apps it would change, whether it creates a category or a tag,
        and which tag it means; or, when nothing would change, why.
    :raise UserDataError: When no sync has fetched the list, or the category or tag can't be told.
    """
    if not (appids or asked.match):
        return JSONResponse({"apps": 0, "message": none})
    if asked.match:  # a filter that keeps no app empties the category, as the command's does
        plans = match_category(engine, asked.category, appids, create=True)
    else:
        create = asked.action in {WriteAction.CATEGORY_ADD, WriteAction.TAG_ADD}
        plans = [plan_write(engine, _wanted(asked, create=create), appids)]
    told = "\n".join(line for plan in plans for line in plan.lines())
    changing = {plan.write.action: [each.appid for each in plan.changing] for plan in plans}
    count = sum(len(each) for each in changing.values())
    if not count:
        return JSONResponse({"apps": 0, "message": told if appids else none})
    # The page sends these back, not the filter, which could keep others by then, nor the apps in
    # place already, which may have changed on Steam since the sync. Nor the tag as typed: a
    # namesake of the user's own, found while the run reads the pages, would get the vote.
    return JSONResponse(
        {
            "apps": count,
            "question": f"{told}\n\nGo ahead?",
            "appids": changing.get(asked.action, []),
            "out": changing.get(WriteAction.CATEGORY_REMOVE, []) if asked.match else [],
            "create": plans[0].write.create,
            "tag": plans[0].write.tag,
            "tagid": plans[0].write.tagid,
        }
    )


def _ranking(
    app: FastAPI,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    context: Context,
    *,
    saving: threading.Lock,
    runs: Runs,
) -> None:
    """
    Serve the Ranking page, which previews a new order for the wishlist, and send that order.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    :param context: What the writes run with.
    :param saving: Held while the profile's settings file is rewritten.
    :param runs: The syncs and writes.
    """

    @app.get("/p/{steamid}/ranking")
    def ranking_page(  # pylint: disable=too-many-locals  # the page's query, then what it shows
        request: Request,
        steamid: int,
        *,
        order: str | None = None,
        keep: str | None = None,
        undo: bool = False,
        preset: str | None = None,
    ) -> Response:
        profile = served_profile(served, steamid)
        settings = read_settings(profile.folder)
        kept = settings.ranking_presets.get(_WISHLIST) or frozendict()
        opened, chosen, notice = asked_preset(kept, preset, _WISHLIST)
        base = settings.ranking if chosen is None else chosen
        ranking = asked_ranking(base, order, keep)
        plan: RankPlan | None = None
        refusal, to_sync = "", False
        try:
            if undo:
                plan = plan_ranking(profile.reader, order_before(profile.reader))
            elif ranking is not None:
                plan = ranking_plan(profile.reader, ranking)
        except (UserDataError, QueryError) as error:
            refusal = str(error)
            to_sync = isinstance(error, UserDataError) and bool(error.advice)  # names that sync
        page = {
            "settings": profile.settings,
            "order": ranking.by if ranking else "",
            "keep": ranking.keep if ranking else "",
            "undo": undo,
            "before": last_ranking(profile.reader),
            "plan": plan,
            "refusal": refusal,
            "to_sync": to_sync,
            "menu": preset_menu(
                steamid,
                settings,
                PresetKind.RANKING,
                _WISHLIST,
                opened=opened,
                changed=opened is not None and ranking != base,
                savable=plan is not None and not undo,
            ),
            "notice": notice,
        }
        # Back from the Sync page asks for it again: the run just changed what it shows.
        return templates.TemplateResponse(
            request,
            "ranking.html",
            page,
            status_code=404 if notice else 400 if refusal else 200,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/p/{steamid}/ranking")
    def rank(steamid: int, asked: _Ranked) -> Response:
        folder = served_profile(served, steamid).folder

        async def work(progress: Progress) -> SyncOutcome:
            # Kept once the run starts, which no removal then races: a refused start keeps nothing.
            if asked.order:
                with saving:
                    keep_ranking(folder, Ranking(by=asked.order, keep=asked.keep))
            # The order shown, not its ORDER BY: a sync in between could make that give another.
            writes = [(Write(WriteAction.WISHLIST_RANK), asked.appids)]
            return await run_write(context, folder, writes, progress=progress)

        return _started(runs, steamid, "write", work)
