"""The commands that fill the archive, ``sync`` and ``catalog``, with a bar per part."""

import sys
from typing import TYPE_CHECKING, Annotated

# cyclopts reads the annotations of a command.
lazy from collections.abc import Sequence
lazy from pathlib import Path  # cyclopts reads the annotations of a command

from cyclopts import App, Parameter

from steam_manager.actions.summaries import import_summary
from steam_manager.actions.sync import run_full_catalog, run_sync
from steam_manager.cli.common import fail
from steam_manager.cli.output import stderr_progress
from steam_manager.kaggle import ImportInputError, import_catalog
from steam_manager.profiles import open_profile
from steam_manager.sync import Step, showing

if TYPE_CHECKING:
    from steam_manager.actions.context import Context
    from steam_manager.actions.sync import SyncOutcome
    from steam_manager.sync import Progress

__all__ = ["register"]


def _printed(outcome: SyncOutcome) -> int:
    """
    Print a run's outcome as its command does: the notes on standard error, then the summary.

    :param outcome: The outcome.
    :return: Its exit code.
    """
    for note in outcome.notes:
        print(note, file=sys.stderr)
    if outcome.summary:
        print("\n".join(outcome.summary))
    return outcome.code


class _Steam:
    """The commands that talk to Steam, as methods that share their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    def _progress(self) -> Progress:
        """
        Make the progress of a run: bars on standard error when it is a terminal.

        :return: The progress.
        """
        return stderr_progress(self._context)

    async def sync(
        self,
        steps: Annotated[Sequence[Step], Parameter(show_default=False)] = (),
        *,
        profile: str | None = None,
        force: bool = False,
        catalog_reviews: bool = False,
        augmented_all: bool = False,
    ) -> int:
        """
        Fetch what is stale from Steam and the other sources, archive it as it arrives, load it.

        :param steps: The steps to run, in their own order; all of them when none is named.
        :param profile: The profile's SteamID; the only one when there is one.
        :param force: Fetch fresh answers too.
        :param catalog_reviews: Fetch exact review totals for every app with enough reviews,
            not only for the account apps.
        :param augmented_all: Ask Augmented Steam about every stale account app, 18 s apart so
            its hourly limit holds; the sync waits for it. It runs ``augmented`` whatever other
            steps are named.
        :return: The exit code: 1 when a host, or the ``itad`` or ``igdb`` step's batches, kept
            failing and the later steps went on without it, when ``augmented`` or
            ``--augmented-all`` is named for a profile that hasn't opted in, when the profile's
            sign-in couldn't serve, when ``ignored`` or ``library`` is named for a profile that
            isn't signed in, when ``igdb`` is named for one that keeps no Twitch app, when
            Twitch refused the one it keeps or the credential store failed to give it, when
            ``itad`` is named for a profile that doesn't ask IsThereAnyDeal, or when a profile
            that asks it has no key it can read, or its key was refused.
        """
        outcome = await run_sync(
            self._context,
            self._context.profile(profile),
            steps=steps,
            force=force,
            catalog_reviews=catalog_reviews,
            augmented_all=augmented_all,
            progress=self._progress(),
        )
        return _printed(outcome)

    async def fetch(
        self, *, full: bool = False, profile: str | None = None, force: bool = False
    ) -> int:
        """
        Fetch a full entry for every app a store of the profile lists, as the catalog showed.

        It takes hours; a run stopped halfway goes on, when run again, with what is still stale.

        :param full: Confirm the whole catalog is meant.
        :param profile: The profile's SteamID; the only one when there is one.
        :param force: Fetch fresh full entries too.
        :return: The exit code: 1 without ``--full``, or when a host kept failing.
        """
        if not full:
            return fail(
                "catalog fetch asks Steam for every app the catalog lists, which takes hours: "
                "confirm with --full (`steam-manager sync catalog` lists the catalog first)"
            )
        outcome = await run_full_catalog(
            self._context, self._context.profile(profile), force=force, progress=self._progress()
        )
        return _printed(outcome)

    def import_(self, folder: Path, *, profile: str | None = None) -> int:
        """
        Import the catalog the steam-games Kaggle notebook publishes, in minutes, and load it.

        :param folder: The folder that holds the notebook's files, as downloaded:
            ``steam_games_raw.jsonl.gz``, and ``steam_games.csv`` for exact review totals.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code: 1 when the files are missing, damaged or not the notebook's.
        """
        chosen = self._context.profile(profile)
        progress = self._progress()
        with open_profile(chosen, opening=lambda: showing(progress, "opening", None)) as opened:
            try:
                report = import_catalog(opened, folder, progress=progress, now=self._context.now)
            except ImportInputError as error:
                return fail(str(error))
            report.load.merge(opened.report)
        print("\n".join(import_summary(report)))
        return 0


def register(app: App, context: Context) -> None:
    """
    Add ``sync`` and the ``catalog`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    steam = _Steam(context)
    catalog = App(name="catalog", help="The store's whole catalog.")
    catalog.command(steam.fetch)
    catalog.command(steam.import_, name="import")
    app.command(steam.sync)
    app.command(catalog)
