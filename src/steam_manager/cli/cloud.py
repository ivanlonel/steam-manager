"""The ``cloud`` commands: add, list, change and remove a profile's cloud copies, and run them."""

import asyncio
from typing import TYPE_CHECKING

from cyclopts import App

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
from steam_manager.cli.common import asked, fail, organizing, printed, refusing
from steam_manager.cli.output import stderr_progress
from steam_manager.cloud.model import Platform
from steam_manager.sync import showing

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["register"]


class _Cloud:
    """The ``cloud`` commands, as methods sharing their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    @refusing
    def add(
        self,
        name: str,
        *,
        preset: str,
        notion: str | None = None,
        sheets: str | None = None,
        profile: str | None = None,
    ) -> int:
        """
        Add a cloud copy of the games a preset picks, in Notion or Google Sheets, to edit anywhere.

        Nothing is written there. Under a Notion page shared with your connection, or in a
        spreadsheet shared with your service account, the first export creates the copy; a copy
        made on another computer is taken as it is, once its columns are checked.

        :param name: The copy's name, which titles its database or sheet.
        :param preset: The preset of the games that picks its apps and its columns.
        :param notion: The link of the Notion page or database, as Notion copies it, or its id.
        :param sheets: The link of a sheet of the Google spreadsheet, as the address bar shows it
            with that sheet open, or the spreadsheet's id.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        if notion is not None and sheets is None:
            platform, target = Platform.NOTION, notion
        elif sheets is not None and notion is None:
            platform, target = Platform.SHEETS, sheets
        else:
            return fail("give --notion or --sheets")
        with organizing(self._context, profile) as opened:
            adding = add_copy(
                self._context, opened, name, platform=platform, target=target, preset=preset
            )
            print(asyncio.run(adding))
        return 0

    @refusing
    def listed(self, *, profile: str | None = None) -> int:
        """
        List a profile's cloud copies, and when each was last exported.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            copies = list_copies(opened)
        if not copies:
            print("No cloud copy yet: add one with steam-manager cloud add.")
        for name, copy, when in copies:
            exported = f"last exported {when} UTC" if when else "never exported"
            title = ADAPTERS[copy.platform].title
            print(f"{name}: the preset {copy.preset}, in {title}, {exported}")
        return 0

    @refusing
    def rename(self, name: str, new: str, *, profile: str | None = None) -> int:
        """
        Rename a cloud copy here; its database or sheet keeps its title.

        :param name: The copy's name.
        :param new: Its new name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            print(rename_copy(self._context, opened, name, new))
        return 0

    @refusing
    def preset(self, name: str, preset: str, *, profile: str | None = None) -> int:
        """
        Give a cloud copy another preset, which the next export follows.

        That export's preview shows the apps and columns that come and go.

        :param name: The copy's name.
        :param preset: The preset of the games that picks its apps and its columns.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        print(change_preset(self._context, self._context.profile(profile), name, preset))
        return 0

    @refusing
    def remove(self, name: str, *, profile: str | None = None) -> int:
        """
        Remove a cloud copy, and what steam-manager recorded of its exports.

        Its database or sheet stays where it is, for you to delete.

        :param name: The copy's name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            print(remove_copy(self._context, opened, name))
        return 0

    @refusing
    def export(self, name: str, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Export to a cloud copy, after showing what it changes there.

        It reads the copy first. Edit it there once the export has ended: a cell
        edited meanwhile can be written over.

        :param name: The copy's name.
        :param yes: Export without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when a row failed or the export stopped.
        """
        with organizing(self._context, profile) as opened:
            with showing(stderr_progress(self._context), "reading the copy", None):
                preview = asyncio.run(preview_export(self._context, opened, name))
            plan = preview.plan
            print("\n".join(plan.lines()))
            if not plan.nothing:
                agreed = asked("Go ahead? [y/N] ", yes=yes)
                if agreed is None:
                    return fail(f"an export changes the cloud copy {name}; confirm with --yes")
                if not agreed:
                    print("Nothing was sent.")
                    return 0
            progress = stderr_progress(self._context)
            outcome = asyncio.run(run_export(self._context, opened, preview, progress=progress))
        # Nothing to send still records the export, which has nothing more to say.
        return outcome.code if plan.nothing else printed(outcome)

    @refusing
    def import_(self, name: str, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Import from a cloud copy the statuses and lists edited there, after showing what changes.

        Only what changed in the copy since the last export or import comes in, and an app whose
        status changed here too keeps the one it has here. A copy nothing was exported to from
        this profile, such as one added on another computer, replaces the statuses and lists of
        the apps it holds.

        :param name: The copy's name.
        :param yes: Import without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            with showing(stderr_progress(self._context), "reading the copy", None):
                preview = asyncio.run(preview_import(self._context, opened, name))
            plan = preview.plan
            print("\n".join(plan.lines()))
            if not plan.nothing:
                agreed = asked("Go ahead? [y/N] ", yes=yes)
                if agreed is None:
                    return fail(
                        "an import changes the profile's statuses and lists; confirm with --yes"
                    )
                if not agreed:
                    print("Nothing was changed.")
                    return 0
            outcome = run_import(self._context, opened, preview)
        # Nothing to bring in still records what the copy holds, which has nothing to say.
        return outcome.code if plan.nothing else printed(outcome)


def register(app: App, context: Context) -> None:
    """
    Add the ``cloud`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    cloud = _Cloud(context)
    commands = App(
        name="cloud",
        help="Keep the tracking statuses and custom lists in Notion or Google Sheets.",
    )
    commands.command(cloud.add)
    commands.command(cloud.listed, name="list")
    commands.command(cloud.rename)
    commands.command(cloud.preset)
    commands.command(cloud.remove)
    commands.command(cloud.export)
    commands.command(cloud.import_, name="import")
    app.command(commands)
