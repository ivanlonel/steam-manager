"""The ``lists`` commands: custom lists of apps, each kept until it is deleted."""

from typing import TYPE_CHECKING
lazy from collections.abc import Sequence  # cyclopts reads the annotations of a command
lazy from pathlib import Path

from cyclopts import App

from steam_manager.cli.common import (
    NOT_FETCHED,
    asked,
    fail,
    organizing,
    refusing,
    replace_after_asking,
    report_unknown,
)
from steam_manager.organize import custom_lists
from steam_manager.organize.common import app_count
from steam_manager.steam.store import appid_from

if TYPE_CHECKING:
    from steam_manager.actions.context import Context
    from steam_manager.organize.common import Changes

__all__ = ["register"]


def _summary(found: Changes) -> str:
    """
    Say what importing a file would change.

    :param found: The changes.
    :return: The sentence.
    """
    created = f"; it creates the lists: {', '.join(found.created)}" if found.created else ""
    return (
        f"The file puts {app_count(found.added)} in a list"
        f" and takes {app_count(found.removed)} out{created}."
    )


class _Lists:
    """The ``lists`` commands, as methods that share their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    @refusing
    def create(self, name: str, *, profile: str | None = None) -> int:
        """
        Create an empty custom list.

        :param name: Its name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            created = custom_lists.create(opened.engine, name)
        print(f"Created the list {created}.")
        return 0

    @refusing
    def delete(self, name: str, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Delete a custom list, asking first when it holds apps.

        :param name: The list.
        :param yes: Delete it without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            if held := dict(custom_lists.listed(opened.engine)).get(name):
                question = f"Delete the list {name} and its {app_count(held)}? [y/N] "
                agreed = asked(question, yes=yes)
                if agreed is None:
                    refusal = f"deleting {name} takes its {app_count(held)} out of it"
                    return fail(f"{refusal}; confirm with --yes")
                if not agreed:
                    print(f"Kept the list {name}.")
                    return 0
            custom_lists.delete_list(opened.engine, name)
        print(f"Deleted the list {name}.")
        return 0

    @refusing
    def rename(self, name: str, new: str, *, profile: str | None = None) -> int:
        """
        Rename a custom list, which keeps its apps.

        :param name: The list.
        :param new: Its new name.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            renamed = custom_lists.rename(opened.engine, name, new)
        print(f"Renamed {name} to {renamed}.")
        return 0

    @refusing
    def add(self, name: str, apps: Sequence[str], *, profile: str | None = None) -> int:
        """
        Put apps in a custom list.

        :param name: The list.
        :param apps: The apps, each by appid or store URL. One no sync has fetched yet is
            fetched by the next.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        appids = [appid_from(app) for app in apps]
        with organizing(self._context, profile) as opened:
            added = custom_lists.add(opened.engine, name, appids)
            were = "was" if added.had == 1 else "were"
            already = f"; {app_count(added.had)} {were} in it already" if added.had else ""
            print(f"Added {app_count(added.added)} to {name}{already}.")
            report_unknown(opened.engine, appids)
        return 0

    @refusing
    def remove(self, name: str, apps: Sequence[str], *, profile: str | None = None) -> int:
        """
        Take apps out of a custom list.

        :param name: The list.
        :param apps: The apps, each by appid or store URL.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        appids = [appid_from(app) for app in apps]
        with organizing(self._context, profile) as opened:
            removed = custom_lists.remove(opened.engine, name, appids)
        print(f"Took {app_count(removed)} out of {name}.")
        return 0

    @refusing
    def show(self, name: str | None = None, *, profile: str | None = None) -> int:
        """
        List the custom lists with their sizes, or one list's apps by appid and name.

        :param name: The list whose apps to list; every list when left out.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        with organizing(self._context, profile) as opened:
            if name is None:
                rows = [
                    (listed, str(count)) for listed, count in custom_lists.listed(opened.engine)
                ]
                empty = "No custom list yet."
            else:
                found = custom_lists.members(opened.engine, name)
                rows = [(str(appid), title or NOT_FETCHED) for appid, title in found]
                empty = f"{name} holds no app."
        if not rows:
            print(empty)
            return 0
        wide = max(len(first) for first, _ in rows)
        for first, second in rows:
            print(f"{first:<{wide}}  {second}")
        return 0

    @refusing
    def import_(self, file: Path, *, yes: bool = False, profile: str | None = None) -> int:
        """
        Replace every custom list's apps with a CSV file's, after saying what changes.

        The file needs ``appid``, and ``custom_list`` (a row per list an app is in, as an
        export of ``custom_list_app`` has it) or ``custom_lists`` (a JSON array of names, as
        an export of ``v_tracked`` has it); other columns are ignored. A list the file leaves
        out is kept, empty, and one it names that doesn't exist is created.

        :param file: The CSV file, UTF-8, separated by commas, semicolons or tabs.
        :param yes: Replace without asking.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        wanted = custom_lists.read_import(file)
        with organizing(self._context, profile) as opened:
            found = custom_lists.changes(opened.engine, wanted)
            return replace_after_asking(
                found,
                summary=_summary(found),
                replaced="the custom lists' apps",
                kept="the custom lists",
                refusal="importing replaces every list's apps; confirm with --yes",
                replace=lambda: custom_lists.replace(opened.engine, wanted),
                yes=yes,
            )


def register(app: App, context: Context) -> None:
    """
    Add the ``lists`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    commands = _Lists(context)
    lists = App(name="lists", help="Keep custom lists of apps.")
    lists.command(commands.create)
    lists.command(commands.delete)
    lists.command(commands.rename)
    lists.command(commands.add)
    lists.command(commands.remove)
    lists.command(commands.show)
    lists.command(commands.import_, name="import")
    app.command(lists)
