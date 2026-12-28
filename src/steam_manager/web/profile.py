"""The Profile page: a profile's folder, sign-in and keys, and the form that saves its settings."""

import asyncio
import shutil
import threading
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, Final

from fastapi import Body, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from steam_manager.actions.keys import (
    KeyRefusedError,
    keep_google_key,
    keep_itad_key,
    keep_notion_token,
    keep_twitch_app,
)
from steam_manager.actions.profiles import (
    ProfileChangeError,
    add_profile,
    google_line,
    igdb_line,
    invalid,
    itad_line,
    notion_line,
    remove_profile,
    sign_in_line,
)
from steam_manager.actions.signin import SCAN
from steam_manager.credentials import (
    CredentialStoreError,
    forget_google_key,
    forget_itad_key,
    forget_notion_token,
    forget_twitch_app,
)
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.db.reports import create_views
from steam_manager.profiles import (
    MAX_AGES,
    Settings,
    SettingsError,
    open_profile,
    read_settings,
    save_settings,
)
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.store import API_LANGUAGES
from steam_manager.web.common import (
    WebProfile,
    changing_profile,
    hurried,
    refused,
    served_profile,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Mapping, MutableMapping

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates

    from steam_manager.actions.context import Context
    from steam_manager.credentials import Credentials
    from steam_manager.web.syncs import Runs

__all__ = [
    "KEPT_TWITCH_APP",
    "MAX_AGE",
    "SAVED",
    "TURN_OFF",
    "TURN_ON",
    "form_settings",
    "profile_routes",
]

MAX_AGE: Final = "max_age:"
"""What names a maximum age's field before its kind, as in ``max_age:store_item``."""
SAVED: Final = "Saved the settings."
"""What a save says."""
KEPT_TWITCH_APP: Final = "Kept the Twitch app: each sync asks IGDB about every app in the catalog."
"""What keeping a Twitch app says."""
TURN_ON: Final = " Turn IsThereAnyDeal on in the settings to have each sync ask for prices."
"""What keeping an IsThereAnyDeal key adds while the profile doesn't ask IsThereAnyDeal."""
TURN_OFF: Final = " Turn IsThereAnyDeal off too, or each sync ends with an error asking for one."
"""What forgetting the key adds while the profile asks IsThereAnyDeal."""
_DURATION: Final = TypeAdapter(timedelta)
"""Writes a maximum age as ISO 8601, as the settings file holds it."""
_STAND_IN: Final = INDIVIDUAL_BASE + 1
"""The SteamID an addition's settings are checked with, before the account's is known."""


class _TwitchApp(BaseModel):
    """A Twitch app to keep, as the IGDB section sends it."""

    client_id: str
    """Its client ID."""
    secret: str
    """Its client secret."""


class _Key(BaseModel):
    """A key to keep: IsThereAnyDeal's, or the text of a Google service account's key file."""

    key: str
    """The key."""


class _NotionToken(BaseModel):
    """A Notion token to keep, as the Notion section sends it."""

    token: str
    """The token."""


def form_settings(fields: Mapping[str, str], base: Settings) -> Settings:
    """
    Read the settings form, checked as ``profile add`` checks its options.

    A box sends its field only when ticked. Fallback countries are separated by commas or
    spaces, and a maximum age left empty is the default.

    :param fields: The form's fields: ``home_country``, ``fallback_countries``, ``language``,
        ``augmented_steam``, ``itad`` and a ``max_age:<kind>`` per kind.
    :param base: The settings saved, whose other fields, such as the SteamID, the chosen columns,
        the ranking and the presets, the form leaves alone.
    :return: The settings.
    :raise SettingsError: When a setting isn't valid; it names each one, and why.
    """
    fallbacks = fields.get("fallback_countries", "").replace(",", " ").split()
    try:
        # Validated whole: model_copy would skip the checks.
        return Settings.model_validate(
            {
                **dict(base),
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
    runs: Runs,
    cloud_runs: Runs,
    forget: Callable[[int], None],
) -> None:
    """
    Add the Profile page, and the routes its forms and the Profiles page's send to.

    :param app: The application.
    :param served: The profiles, by SteamID64; a save serves the profile with its new settings,
        an addition serves a new profile, and a removal stops serving one.
    :param templates: The pages' templates.
    :param context: What the server runs with: the credential store, the connection, and the
        time.
    :param saving: Held while the profile's settings file is rewritten.
    :param runs: The syncs: a profile's removal is refused while its sync runs.
    :param cloud_runs: The exports and imports, as the syncs.
    :param forget: Forgets, by its SteamID64, what other pages keep of a removed profile: its
        sign-in, waiting or kept, and the preview of a cloud copy.
    """

    @app.get("/p/{steamid}/profile")
    def profile_page(request: Request, steamid: int) -> Response:
        profile = served_profile(served, steamid)
        settings = profile.settings
        store = context.credentials()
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
                "sign_in": sign_in_line(store, steamid, context.now()),
                "scan": SCAN,
                "igdb": igdb_line(store, steamid),
                "itad": itad_line(store, settings),
                "notion": notion_line(store, steamid),
                "google": google_line(store, steamid),
                "languages": sorted(API_LANGUAGES),
                "ages": ages,
            },
        )

    @app.post("/p/{steamid}/settings")
    def save(steamid: int, fields: Annotated[dict[str, str], Body()]) -> Response:
        with saving:
            # Found under the lock a removal takes it out under: a removed profile isn't put back.
            profile = served_profile(served, steamid)
            try:
                saved = read_settings(profile.folder)
                settings = form_settings(fields, saved)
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
            try:
                # Read again: a command can change the rest while the views wait for the database.
                settings = form_settings(fields, read_settings(profile.folder))
                save_settings(profile.folder, settings)
            except SettingsError as error:
                _restore_views(profile, saved.home_country)
                return JSONResponse({"error": str(error)}, status_code=500)
            served[steamid] = replace(profile, settings=settings)
        return JSONResponse({"message": SAVED})

    _keys(app, served, context, runs)
    _changing(app, served, context, runs, saving, cloud_runs=cloud_runs, forget=forget)


def _restore_views(profile: WebProfile, home_country: str) -> None:
    """
    Put the views back on the home country the settings file still names, if the lock allows.

    :param profile: The profile.
    :param home_country: The file's home country.
    :raise sqlalchemy.exc.OperationalError: When the database fails, other than being busy; busy,
        the views wait for the profile's next open, which writes them.
    """
    try:
        create_views(profile.writer, home_country=home_country)
    except OperationalError as error:
        if not is_busy(error):
            raise


def _changing(
    app: FastAPI,
    served: MutableMapping[int, WebProfile],
    context: Context,
    runs: Runs,
    saving: threading.Lock,
    *,
    cloud_runs: Runs,
    forget: Callable[[int], None],
) -> None:
    """
    Add the routes that add a profile, served at once, and remove one that nothing runs for.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the server runs with: the data folder, the credential store, and the
        connection.
    :param runs: The syncs.
    :param saving: Held while a profile's settings file is rewritten, and while a removal stops
        serving its profile.
    :param cloud_runs: The exports and imports.
    :param forget: Forgets what other pages keep of a removed profile, by its SteamID64.
    """
    changing = threading.Lock()  # one addition or removal at a time: each changes `served`

    @app.post("/profiles/add")
    def add(fields: Annotated[dict[str, str], Body()]) -> Response:
        try:
            # Checked before the lookup, with a stand-in SteamID, so a typo costs no request.
            settings = form_settings(fields, Settings(steamid=_STAND_IN, home_country="US"))
        except SettingsError as error:
            return refused(error)
        with changing:
            try:
                folder = asyncio.run(add_profile(context, fields.get("account", ""), settings))
            except ProfileChangeError as error:
                return refused(error)
            try:
                with open_profile(folder):
                    pass  # creates its database and writes the views, as the command's open does
                profile = WebProfile.open(folder, read_settings(folder))
            except (OSError, RuntimeError, SettingsError, SQLAlchemyError) as error:
                shutil.rmtree(folder, ignore_errors=True)  # else a retry says it exists
                failed = f"can't open the new profile: {error}"
                return JSONResponse({"error": failed}, status_code=500)
            served[profile.settings.steamid] = profile
        return JSONResponse({"go": f"/p/{profile.settings.steamid}/profile"})

    @app.post("/p/{steamid}/remove")
    def remove(steamid: int) -> Response:
        with changing:
            served_profile(served, steamid)
            with (
                changing_profile(runs, steamid) as syncing,
                changing_profile(cloud_runs, steamid) as exporting,
            ):
                if (refusal := syncing or exporting) is not None:
                    return refusal
                with saving:  # a save under way ends first, and none starts after
                    profile = served.pop(steamid)
                # Its files let go of first: on Windows the server's own connections hold them.
                profile.close()
                try:
                    said = asyncio.run(remove_profile(context, profile.folder))
                except ProfileChangeError as error:
                    served[steamid] = profile  # its engines connect again as they are used
                    return refused(error)
                runs.forget(steamid)
                forget(steamid)
        return JSONResponse({"go": "/profiles", "message": said})


def _checked_key[T](
    served: Mapping[int, WebProfile],
    runs: Runs,
    steamid: int,
    keep: Callable[[], Coroutine[object, object, T]],
    said: Callable[[T], str],
) -> Response:
    """
    Keep a profile's key, holding the profile so that no removal leaves the key behind.

    :param served: The profiles, by SteamID64.
    :param runs: The syncs.
    :param steamid: The profile's SteamID64.
    :param keep: Checks the key with its service, then keeps it.
    :param said: Says that it was kept, from what the service told of it.
    :return: What it says, or why the key wasn't kept: it was refused, or a 409 while another
        change holds the profile.
    """
    with changing_profile(runs, steamid) as refusal:
        served_profile(served, steamid)  # once held: a removal may have just ended
        # Nothing removes a profile while its sync runs, which can take hours.
        if refusal is not None and runs.running() != steamid:
            return refusal
        try:
            kept = asyncio.run(keep())
        except (KeyRefusedError, CredentialStoreError) as error:
            return refused(error)
    return JSONResponse({"message": said(kept)})


def _keys(app: FastAPI, served: Mapping[int, WebProfile], context: Context, runs: Runs) -> None:
    """
    Add the routes that keep and forget a profile's Twitch app, keys and token.

    Each key is checked by its service before it is kept, as the commands check it, and only
    the credential store holds it: no answer, and no page after, shows it.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the server runs with: the credential store, and the connection.
    :param runs: The syncs.
    """
    context = replace(context, connect=hurried(context.connect))

    @app.post("/p/{steamid}/igdb/keep")
    def keep_igdb(steamid: int, asked: _TwitchApp) -> Response:
        return _checked_key(
            served,
            runs,
            steamid,
            lambda: keep_twitch_app(context, steamid, asked.client_id, asked.secret),
            lambda _: KEPT_TWITCH_APP,
        )

    @app.post("/p/{steamid}/itad/keep")
    def keep_itad(steamid: int, asked: _Key) -> Response:
        hint = "" if served_profile(served, steamid).settings.itad else TURN_ON
        return _checked_key(
            served,
            runs,
            steamid,
            lambda: keep_itad_key(context, steamid, asked.key),
            lambda _: f"Kept the IsThereAnyDeal key.{hint}",
        )

    @app.post("/p/{steamid}/notion/keep")
    def keep_notion(steamid: int, asked: _NotionToken) -> Response:
        return _checked_key(
            served,
            runs,
            steamid,
            lambda: keep_notion_token(context, steamid, asked.token),
            lambda workspace: (
                "Kept the Notion token"
                f"{f', which reaches the workspace {workspace}' if workspace else ''}."
            ),
        )

    @app.post("/p/{steamid}/google/keep")
    def keep_google(steamid: int, asked: _Key) -> Response:
        return _checked_key(
            served,
            runs,
            steamid,
            lambda: keep_google_key(context, steamid, asked.key, named="the file"),
            lambda email: (
                "Kept the service account's key. Share each spreadsheet with "
                f"{email}, as an editor."
            ),
        )

    _forgetting(app, served, context)


def _forgetting(app: FastAPI, served: Mapping[int, WebProfile], context: Context) -> None:
    """
    Add the routes that forget a profile's Twitch app, keys and token.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param context: What the server runs with: the credential store.
    """

    def forgotten(
        steamid: int, forget: Callable[[Credentials, int], bool], what: str, then: str = ""
    ) -> Response:
        served_profile(served, steamid)
        try:
            forgot = forget(context.credentials(), steamid)
        except CredentialStoreError as error:
            return refused(error)
        return JSONResponse(
            {"message": f"Forgot the {what}.{then}" if forgot else f"No {what} was kept."}
        )

    @app.post("/p/{steamid}/igdb/forget")
    def forget_igdb(steamid: int) -> Response:
        return forgotten(steamid, forget_twitch_app, "Twitch app")

    @app.post("/p/{steamid}/itad/forget")
    def forget_itad(steamid: int) -> Response:
        hint = TURN_OFF if served_profile(served, steamid).settings.itad else ""
        return forgotten(steamid, forget_itad_key, "IsThereAnyDeal key", hint)

    @app.post("/p/{steamid}/notion/forget")
    def forget_notion(steamid: int) -> Response:
        stays = " Notion still accepts it until you revoke it."
        return forgotten(steamid, forget_notion_token, "Notion token", stays)

    @app.post("/p/{steamid}/google/forget")
    def forget_google(steamid: int) -> Response:
        stays = " Google accepts it until you delete it in the Google Cloud console."
        return forgotten(steamid, forget_google_key, "service account's key", stays)
