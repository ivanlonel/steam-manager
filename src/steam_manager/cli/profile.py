"""The ``profile`` commands: add, list, show and remove the profiles in the data folder."""

import asyncio
import shutil
from typing import TYPE_CHECKING, Annotated
lazy from collections.abc import Sequence  # cyclopts reads the annotations of a command

from cyclopts import App, Parameter
from pydantic import ValidationError

from steam_manager.cli.common import asked, fail
from steam_manager.cli.signin import sign_out
from steam_manager.credentials import (
    CredentialStoreError,
    NoCredentialStoreError,
    forget_itad_key,
    forget_twitch_app,
    recall,
    recall_itad_key,
    recall_twitch_app,
)
from steam_manager.profiles import Settings, create_profile, list_profiles, read_settings
from steam_manager.steam.community import INDIVIDUAL_BASE, ProfileNotFoundError, resolve_steamid
from steam_manager.steam.signin import SignInError, token_claims
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from datetime import datetime

    from steam_manager.actions.context import Context
    from steam_manager.credentials import Credentials

__all__ = ["commands"]


def _invalid(error: ValidationError) -> str:
    """
    Say which settings are wrong and why.

    :param error: The validation error.
    :return: Each failure's setting and message, such as ``home_country: Value error, …``.
    """
    return "; ".join(
        f"{'.'.join(map(str, failure['loc']))}: {failure['msg']}"
        for failure in error.errors(include_url=False, include_context=False, include_input=False)
    )


def _signed_in(store: Credentials, steamid: int, now: datetime) -> str:
    """
    Say whether a profile is signed in, and until when.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param now: The current time, in UTC.
    :return: The line ``profile show`` prints.
    """
    try:
        sign_in = recall(store, steamid)
    except CredentialStoreError as error:
        return f"Signed in: unknown, {error}"
    if sign_in is None:
        return "Signed in: no"
    try:
        expires = token_claims(sign_in.token).expires
    except SignInError as error:
        return f"Signed in: unknown, {error}"
    if not sign_in.renewable and expires <= now:
        return f"Signed in: no, the pasted token expired at {expires:%Y-%m-%d %H:%M} UTC"
    return f"Signed in: until {expires:%Y-%m-%d %H:%M} UTC"


def _igdb(store: Credentials, steamid: int) -> str:
    """
    Say whether a profile asks IGDB: whether it keeps a Twitch app.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The line ``profile show`` prints.
    """
    try:
        app = recall_twitch_app(store, steamid)
    except CredentialStoreError as error:
        return f"IGDB: unknown, {error}"
    return "IGDB: off" if app is None else "IGDB: on"


def _itad(store: Credentials, settings: Settings) -> str:
    """
    Say whether a profile asks IsThereAnyDeal: whether the setting is on, and a key is kept.

    :param store: The credential store.
    :param settings: The profile's settings.
    :return: The line ``profile show`` prints.
    """
    try:
        key = recall_itad_key(store, settings.steamid)
    except CredentialStoreError as error:
        # Off, the profile asks nothing, whether a key is kept or not.
        return "IsThereAnyDeal: off" if not settings.itad else f"IsThereAnyDeal: unknown, {error}"
    if not settings.itad:
        return "IsThereAnyDeal: off" if key is None else "IsThereAnyDeal: off, a key is kept"
    if key is None:
        return "IsThereAnyDeal: on, but no key is kept: run steam-manager itad keep"
    return "IsThereAnyDeal: on"


class _Profiles:
    """The ``profile`` commands, as methods that share the context they run with."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    async def add(
        self,
        account: str,
        *,
        country: str,
        # --empty-fallback is how a profile asks no fallback country.
        fallback: Annotated[Sequence[str], Parameter(negative_iterable="empty-")] = ("US",),
        language: str = "english",
        augmented_steam: bool = False,
        itad: bool = False,
    ) -> int:
        """
        Add a profile for a Steam account, whose profile must be public.

        :param account: The account's SteamID64, its profile URL, or the name its custom URL ends
            in.
        :param country: The store country whose prices the reports show, such as BR.
        :param fallback: A country asked for the apps the earlier ones don't sell; repeat it for
            more, in order.
        :param language: Steam's API code for the language of the answers, such as brazilian.
        :param augmented_steam: Ask Augmented Steam's server, in each sync, for HowLongToBeat's
            times and other figures about the account apps, which tells it their ids.
        :param itad: Ask IsThereAnyDeal, in each sync, for the account apps' prices at other
            stores, with the key ``itad keep`` keeps.
        :return: The exit code.
        """
        try:
            # Checked before the lookup, with a stand-in SteamID, so a typo costs no request.
            settings = Settings(
                steamid=INDIVIDUAL_BASE + 1,
                home_country=country,
                fallback_countries=tuple(fallback),
                language=language,
                augmented_steam=augmented_steam,
                itad=itad,
            )
        except ValidationError as error:
            return fail(_invalid(error))
        try:
            async with self._context.connect() as transport:
                steamid = await resolve_steamid(transport, account)
            folder = create_profile(
                self._context.home, settings.model_copy(update={"steamid": steamid})
            )
        except (ProfileNotFoundError, FetchError) as error:
            return fail(str(error))
        except FileExistsError as error:
            return fail(f"the account has a profile already: {error.filename}")
        print(folder)
        return 0

    def list_(self) -> int:
        """
        List the profiles: SteamID, home country, fallback countries and language.

        :return: The exit code: 1 when a profile's settings can't be read.
        """
        found, errors = list_profiles(self._context.home)
        if not (found or errors):
            print("No profiles yet: add one with `steam-manager profile add`.")
        for settings in found:
            fallbacks = ",".join(settings.fallback_countries) or "-"
            print(
                f"{settings.steamid}  {settings.home_country}  fallback {fallbacks}  "
                f"{settings.language}"
            )
        for error in errors:
            fail(str(error))
        return 1 if errors else 0

    def show(self, *, profile: str | None = None) -> int:
        """
        Show a profile's folder, settings, sign-in, and whether it asks IGDB and IsThereAnyDeal.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        settings = read_settings(folder)
        print(folder)
        print(settings.model_dump_json(indent=2))
        store = self._context.credentials()
        print(_igdb(store, settings.steamid))
        print(_itad(store, settings))
        print(_signed_in(store, settings.steamid, self._context.now()))
        return 0

    def remove(self, *, profile: str | None = None, yes: bool = False) -> int:
        """
        Remove a profile, its archive and its database with its tracking statuses and custom lists.

        It signs the profile out first, and forgets its Twitch app and its IsThereAnyDeal key.

        :param profile: The profile's SteamID; the only one when there is one.
        :param yes: Remove it without asking.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        question = (
            f"Remove {folder}, its archive, its database and its tracking statuses and custom"
            " lists? [y/N] "
        )
        agreed = asked(question, yes=yes)
        if agreed is None:
            return fail(
                f"removing {folder} deletes its archive, which takes hours to fetch again, and its"
                " tracking statuses and custom lists; confirm with --yes"
            )
        if not agreed:
            print(f"Kept {folder}.")
            return 0
        try:
            # Named by its folder, whose settings may be what is broken.
            asyncio.run(sign_out(self._context, int(folder.name)))
            forget_twitch_app(self._context.credentials(), int(folder.name))
            forget_itad_key(self._context.credentials(), int(folder.name))
        except NoCredentialStoreError:
            pass  # nowhere to keep a sign-in, a Twitch app or a key, so none to end
        except (CredentialStoreError, SignInError, FetchError) as error:
            return fail(f"{error}; {folder} was kept")
        # Moved aside first: on Windows a file a SQL tool holds open makes the move fail before
        # anything is deleted, instead of leaving half a profile.
        doomed = folder.with_name(f".{folder.name}.removing")
        try:
            folder.rename(doomed)
        except OSError as error:
            reason = error.strerror or error
            return fail(f"can't remove {folder}: {reason}; close what has its files open")
        shutil.rmtree(doomed)
        print(f"Removed {folder}.")
        return 0


def commands(context: Context) -> App:
    """
    Build the ``profile`` commands.

    :param context: What they run with.
    :return: The ``profile`` app, to mount on the command line.
    """
    profiles = _Profiles(context)
    app = App(name="profile", help="Add, list, show and remove profiles.")
    app.command(profiles.add)
    app.command(profiles.list_, name="list")
    app.command(profiles.show)
    app.command(profiles.remove)
    return app
