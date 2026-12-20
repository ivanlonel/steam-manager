"""The ``cloud`` commands: add, list and remove a profile's cloud copies, export and import."""

import asyncio
from typing import TYPE_CHECKING

from cyclopts import App

from steam_manager.actions.cloud import (
    ADAPTERS,
    add_copy,
    list_copies,
    preview_export,
    preview_import,
    remove_copy,
    run_export,
    run_import,
)
from steam_manager.cli.common import asked, fail, organizing, printed, refusing
from steam_manager.cli.output import stderr_progress
from steam_manager.cloud.model import Platform
from steam_manager.sync import QUIET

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
    def add(self, name: str, *, notion: str, preset: str, profile: str | None = None) -> int:
        """
        Add a cloud copy: a Notion database of the games a preset picks, which you edit anywhere.

        Nothing is written to Notion. Under a page shared with your connection, the first export
        creates the database; a database a copy made on another computer is taken as it is,
        once its columns are checked.

        :param name: The copy's name, which titles its database.
        :param notion: The link of the page or database, as Notion copies it, or its id.
        :param preset: The preset of the games that picks its apps and its columns.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        folder = self._context.profile(profile)
        adding = add_copy(
            self._context, folder, name, platform=Platform.NOTION, target=notion, preset=preset
        )
        said = asyncio.run(adding)
        print(said)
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
    def remove(self, name: str, *, profile: str | None = None) -> int:
        """
        Remove a cloud copy, and what steam-manager recorded of its exports.

        Its database stays in Notion, where you can delete it.

        :param name: The copy's name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            print(remove_copy(opened, name))
        return 0

    @refusing
    def export(self, name: str, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Export to a cloud copy, after showing what it changes there.

        It reads the copy in Notion first. Edit it there once the export has ended: a cell
        edited meanwhile can be written over.

        :param name: The copy's name.
        :param yes: Export without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when a row failed or the export stopped.
        """
        with organizing(self._context, profile) as opened:
            plan = asyncio.run(preview_export(self._context, opened, name))
            print("\n".join(plan.lines()))
            if not plan.nothing:
                agreed = asked("Go ahead? [y/N] ", yes=yes)
                if agreed is None:
                    return fail(f"an export changes the cloud copy {name}; confirm with --yes")
                if not agreed:
                    print("Nothing was sent.")
                    return 0
            progress = QUIET if plan.nothing else stderr_progress(self._context)
            outcome = asyncio.run(run_export(self._context, opened, name, plan, progress=progress))
        # Nothing to send still records the export, which has nothing more to say.
        return outcome.code if plan.nothing else printed(outcome)

    @refusing
    def import_(self, name: str, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Import from a cloud copy the statuses and lists edited there, after showing what changes.

        Only what changed in Notion since the last export or import comes in, and an app whose
        status changed here too keeps the one it has here. A copy nothing was exported to from
        this profile, such as one added on another computer, replaces the statuses and lists of
        the apps it holds.

        :param name: The copy's name.
        :param yes: Import without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            held, plan = asyncio.run(preview_import(self._context, opened, name))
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
            now = self._context.now()
            outcome = run_import(
                opened,
                name,
                held,
                previewed=plan.record,
                now=now,
                today=self._context.today(),
            )
        # Nothing to bring in still records what the copy holds, which has nothing to say.
        return outcome.code if plan.nothing else printed(outcome)


def register(app: App, context: Context) -> None:
    """
    Add the ``cloud`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    cloud = _Cloud(context)
    commands = App(name="cloud", help="Keep the tracking statuses and custom lists in Notion.")
    commands.command(cloud.add)
    commands.command(cloud.listed, name="list")
    commands.command(cloud.remove)
    commands.command(cloud.export)
    commands.command(cloud.import_, name="import")
    app.command(commands)
