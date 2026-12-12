"""
Serve the profiles' tables and reports: pages, and the JSON the grid asks for.

The server answers this computer alone. A request naming another host is refused, which stops DNS
rebinding; one that could change something is refused unless it comes from the server's own pages;
and every answer forbids scripts but the server's own, so text from a store can't run as one.
"""

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, PackageLoader, StrictUndefined

from steam_manager.browse.grid import PAGE_SIZES, grid_columns, read_page, shown_columns
from steam_manager.browse.sql import QueryError, order_to_front
from steam_manager.db.reports import reports
from steam_manager.export import exportable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence
    from pathlib import Path

    from sqlalchemy import Engine

    from steam_manager.profiles import Settings

__all__ = ["CONTENT_SECURITY_POLICY", "WebProfile", "make_web_app"]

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


@dataclass(frozen=True, slots=True)
class WebProfile:
    """A profile the server shows, opened once, before serving, and read from then on."""

    folder: Path
    """Its folder."""
    settings: Settings
    """Its settings, as they were when the server started."""
    reader: Engine
    """Its database, opened read-only."""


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


def _refused(error: QueryError) -> JSONResponse:
    """
    Answer a refused or failed query with its reason, for the page to show.

    :param error: Why.
    :return: A 400 holding the reason as ``error``.
    """
    return JSONResponse({"error": str(error)}, status_code=400)


def make_web_app(profiles: Sequence[WebProfile]) -> FastAPI:
    """
    Build the web interface over some profiles.

    :param profiles: The profiles to show, each already opened.
    :return: The application, for uvicorn to serve.
    """
    served = {profile.settings.steamid: profile for profile in profiles}
    environment = Environment(
        loader=PackageLoader("steam_manager.web"), autoescape=True, undefined=StrictUndefined
    )
    templates = Jinja2Templates(env=environment)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(HOSTS))
    app.middleware("http")(_guard)
    app.mount("/static", StaticFiles(packages=[("steam_manager.web", "static")]), name="static")

    def served_profile(steamid: int) -> WebProfile:
        if steamid not in served:
            raise HTTPException(404, f"no profile {steamid}")
        return served[steamid]

    def named(profile: WebProfile, name: str) -> list[str]:
        names = exportable(profile.reader)
        if name not in names:
            raise HTTPException(404, f"no table or report {name!r}")
        return names

    @app.get("/")
    def index(request: Request) -> Response:
        if len(served) == 1:
            return RedirectResponse(f"/p/{next(iter(served))}/grid/{_FIRST_PAGE}")
        settings = [profile.settings for profile in served.values()]
        return templates.TemplateResponse(request, "index.html", {"profiles": settings})

    @app.get("/p/{steamid}/grid/{name}")
    def grid(
        request: Request, steamid: int, name: str, where: str = "", order: str = ""
    ) -> Response:
        profile = served_profile(steamid)
        names = named(profile, name)
        home = profile.settings.home_country
        columns = grid_columns(profile.reader, name, home_country=home)
        shown = shown_columns(name, columns, None)
        hidden = [column for column in columns if column.name not in set(shown)]
        kinds = {column.name: column.kind for column in columns}
        config = {
            "rows": f"/p/{steamid}/rows/{name}",
            "reorder": f"/p/{steamid}/order",
            "where": where,
            "order": order,
            "page_sizes": PAGE_SIZES,
            "columns": [
                *({"name": column, "kind": kinds[column], "shown": True} for column in shown),
                *({"name": column.name, "kind": column.kind, "shown": False} for column in hidden),
            ],
        }
        report_names = [report for report in reports(home_country=home) if report in names]
        context = {
            "settings": profile.settings,
            "name": name,
            "where": where,
            "order": order,
            "report_names": report_names,
            "table_names": [table for table in names if table not in report_names],
            "config": config,
        }
        return templates.TemplateResponse(request, "grid.html", context)

    @app.get("/p/{steamid}/rows/{name}")
    def rows(
        steamid: int, name: str, *, where: str = "", order: str = "", page: int = 1, size: int = 50
    ) -> Response:
        profile = served_profile(steamid)
        named(profile, name)
        try:
            found = read_page(profile.reader, name, where=where, order=order, page=page, size=size)
        except QueryError as error:
            return _refused(error)
        data = [dict(zip(found.columns, row, strict=True)) for row in found.rows]
        last_page = max(1, math.ceil(found.total / size))
        return JSONResponse({"last_page": last_page, "last_row": found.total, "data": data})

    @app.get("/p/{steamid}/order")
    def reorder(steamid: int, column: str, order: str = "") -> Response:
        served_profile(steamid)
        try:
            return JSONResponse({"order": order_to_front(order, column)})
        except QueryError as error:
            return _refused(error)

    return app
