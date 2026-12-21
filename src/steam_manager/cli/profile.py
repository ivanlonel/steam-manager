"""The ``profile`` commands: add, list, show and remove the profiles in the data folder."""

from typing import TYPE_CHECKING, Annotated
lazy from collections.abc import Sequence  # cyclopts reads the annotations of a command

from cyclopts import App, Parameter
from pydantic import ValidationError

from steam_manager.actions.profiles import (
    NO_ITAD_KEY,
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
from steam_manager.cli.common import asked, fail
from steam_manager.profiles import Settings, list_profiles, read_settings
from steam_manager.steam.community import INDIVIDUAL_BASE

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["commands"]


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
            return fail(invalid(error))
        try:
            folder = await add_profile(self._context, account, settings)
        except ProfileChangeError as error:
            return fail(str(error))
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
        Show a profile's folder, settings, sign-in, and the keys it keeps.

        The keys' lines say whether it asks IGDB and IsThereAnyDeal, and whether it keeps a Notion
        token and a Google service account's key.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        settings = read_settings(folder)
        print(folder)
        print(settings.model_dump_json(indent=2))
        store = self._context.credentials()
        print(igdb_line(store, settings.steamid))
        itad = itad_line(store, settings)
        print(f"{itad}: run steam-manager itad keep" if itad == NO_ITAD_KEY else itad)
        print(notion_line(store, settings.steamid))
        print(google_line(store, settings.steamid))
        print(sign_in_line(store, settings.steamid, self._context.now()))
        return 0

    async def remove(self, *, profile: str | None = None, yes: bool = False) -> int:
        """
        Remove a profile, its archive and its database, the user's own data in it.

        It signs the profile out first, and forgets its Twitch app, its IsThereAnyDeal key, its
        Notion token and its Google service account's key.

        :param profile: The profile's SteamID; the only one when there is one.
        :param yes: Remove it without asking.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        question = (
            f"Remove {folder}, its archive, its database and its tracking statuses, custom lists"
            " and write log? [y/N] "
        )
        agreed = asked(question, yes=yes)
        if agreed is None:
            return fail(
                f"removing {folder} deletes its archive, which takes hours to fetch again, and its"
                " tracking statuses, custom lists and write log; confirm with --yes"
            )
        if not agreed:
            print(f"Kept {folder}.")
            return 0
        try:
            await remove_profile(self._context, folder)
        except ProfileChangeError as error:
            return fail(str(error))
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
