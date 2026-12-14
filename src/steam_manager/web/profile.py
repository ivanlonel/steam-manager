"""The Profile page: a profile's folder, sign-in and keys, and the form that saves its settings."""

from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, Final

from fastapi import Body, Request, Response
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import OperationalError

from steam_manager.actions.profiles import igdb_line, invalid, itad_line, sign_in_line
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.db.reports import create_views
from steam_manager.profiles import (
    MAX_AGES,
    Settings,
    SettingsError,
    read_settings,
    save_settings,
)
from steam_manager.steam.store import API_LANGUAGES
from steam_manager.web.common import refused, served_profile

if TYPE_CHECKING:
    import threading
    from collections.abc import Mapping, MutableMapping

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates

    from steam_manager.actions.context import Context
    from steam_manager.web.common import WebProfile

__all__ = ["MAX_AGE", "SAVED", "form_settings", "profile_routes"]

MAX_AGE: Final = "max_age:"
"""What names a maximum age's field before its kind, as in ``max_age:store_item``."""
SAVED: Final = "Saved the settings."
"""What a save says."""
_DURATION: Final = TypeAdapter(timedelta)
"""Writes a maximum age as ISO 8601, as the settings file holds it."""


def form_settings(fields: Mapping[str, str], base: Settings) -> Settings:
    """
    Read the settings form, checked as ``profile add`` checks its options.

    A box sends its field only when ticked. Fallback countries are separated by commas or
    spaces, and a maximum age left empty is the default.

    :param fields: The form's fields: ``home_country``, ``fallback_countries``, ``language``,
        ``augmented_steam``, ``itad`` and a ``max_age:<kind>`` per kind.
    :param base: The settings saved, whose SteamID and chosen columns the form leaves alone.
    :return: The settings.
    :raise SettingsError: When a setting isn't valid; it names each one, and why.
    """
    fallbacks = fields.get("fallback_countries", "").replace(",", " ").split()
    try:
        # Validated whole: model_copy would skip the checks.
        return Settings.model_validate(
            {
                "steamid": base.steamid,
                "home_country": fields.get("home_country", ""),
                "fallback_countries": fallbacks,
                "language": fields.get("language", "").strip(),
                "max_ages": {
                    key.removeprefix(MAX_AGE): age
                    for key, value in fields.items()
                    if key.startswith(MAX_AGE) and (age := value.strip())
                },
                "augmented_steam": "augmented_steam" in fields,
                "itad": "itad" in fields,
                "columns": base.columns,
            }
        )
    except ValidationError as error:
        message = invalid(error)
        raise SettingsError(message) from error


def _iso(age: timedelta | None) -> str:
    """
    Write a maximum age as the form shows it.

    :param age: The age, or ``None``.
    :return: It in ISO 8601, such as ``P7D``; empty for ``None``.
    """
    return "" if age is None else str(_DURATION.dump_python(age, mode="json"))


def profile_routes(
    app: FastAPI,
    *,
    served: MutableMapping[int, WebProfile],
    templates: Jinja2Templates,
    context: Context,
    saving: threading.Lock,
) -> None:
    """
    Add the Profile page, and the route its settings form sends to.

    :param app: The application.
    :param served: The profiles, by SteamID64; a save serves the profile with its new settings.
    :param templates: The pages' templates.
    :param context: What the server runs with: the credential store, and the time.
    :param saving: Held while the profile's settings file is rewritten.
    """

    @app.get("/p/{steamid}/profile")
    def profile_page(request: Request, steamid: int) -> Response:
        profile = served_profile(served, steamid)
        settings = profile.settings
        store = context.credentials()
        lines = [
            sign_in_line(store, steamid, context.now()),
            igdb_line(store, steamid),
            itad_line(store, settings),
        ]
        ages = [
            (kind, _iso(settings.max_ages.get(kind)), _iso(default))
            for kind, default in MAX_AGES.items()
        ]
        return templates.TemplateResponse(
            request,
            "profile.html",
            {
                "settings": settings,
                "folder": profile.folder,
                "lines": lines,
                "languages": sorted(API_LANGUAGES),
                "ages": ages,
            },
        )

    @app.post("/p/{steamid}/settings")
    def save(steamid: int, fields: Annotated[dict[str, str], Body()]) -> Response:
        profile = served_profile(served, steamid)
        with saving:
            try:
                settings = form_settings(fields, read_settings(profile.folder))
            except SettingsError as error:
                return refused(error)
            try:
                # First, so a database another program holds saves nothing: the views show the
                # home country's prices.
                create_views(profile.writer, home_country=settings.home_country)
            except OperationalError as error:
                if not is_busy(error):
                    raise
                return JSONResponse({"error": BUSY}, status_code=409)
            save_settings(profile.folder, settings)
            served[steamid] = replace(profile, settings=settings)
        return JSONResponse({"message": SAVED})
