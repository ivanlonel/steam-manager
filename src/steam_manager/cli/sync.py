"""The commands that fill the archive, ``sync`` and ``catalog``, with a bar per part."""

import sys
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Annotated, Final, override

# cyclopts reads the annotations of a command.
lazy from collections.abc import Collection, Sequence
lazy from pathlib import Path  # cyclopts reads the annotations of a command

from cyclopts import App, Parameter
from pydantic import ValidationError
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeRemainingColumn,
)
from rich.progress import Progress as Bars

from steam_manager.actions.summaries import import_summary, sync_summary
from steam_manager.answers import Kind
from steam_manager.cli.common import fail
from steam_manager.credentials import (
    CredentialStoreError,
    DamagedItadKeyError,
    DamagedTwitchAppError,
    NoCredentialStoreError,
    access_token,
    recall_itad_key,
    recall_twitch_app,
)
from steam_manager.kaggle import ImportInputError, import_catalog
from steam_manager.profiles import SETTINGS_FILE, open_profile, read_settings
from steam_manager.steam.models.listing import ListingAnswer
from steam_manager.steam.signin import SignInError
from steam_manager.steam.webapi import STEAM
from steam_manager.sync import Part, Progress, Step, fetch_full_catalog, showing
from steam_manager.sync import sync as sync_profile
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from steam_manager.cli.common import Context
    from steam_manager.igdb import TwitchApp
    from steam_manager.itad import ItadKey
    from steam_manager.profiles import OpenProfile
    from steam_manager.sync import SyncReport
    from steam_manager.transport import Transport

__all__ = [
    "PlainProgress",
    "RichProgress",
    "SyncOutcome",
    "progress_for",
    "register",
    "run_full_catalog",
    "run_sync",
]

_LOADING: Final = "loading (Ctrl-C waits for the load to finish)"
_OPENING: Final = "opening (Ctrl-C may wait for it to end; a second one stops it)"
"""
A sync's open runs on its event loop's thread, so a first Ctrl-C waits for it; a second stops
it, and the next open loads again what it had loaded.
"""
_SIGNED_IN: Final = (Step.IGNORED, Step.LIBRARY)
"""The steps that need a sign-in."""
_TOKENED: Final = frozenset({Step.WISHLIST, *_SIGNED_IN})
"""The steps that use an access token: the wishlist reads more with one."""
_PER_APP: Final = (Step.APPS, Step.AUGMENTED, Step.ITAD, Step.IGDB, Step.REVIEWS)
"""The steps that ask about each app: the ones chosen apps get."""


def _described(part: str) -> str:
    """
    Describe a part: what Ctrl-C does to a load or an open, which can't stop at once, is said.

    :param part: The part's name.
    :return: Its description.
    """
    return {"loading": _LOADING, "opening": _OPENING}.get(part, part)


class _Bar(Part):
    """A part drawn as a bar of its progress's."""

    def __init__(self, bars: Bars, task: TaskID) -> None:
        """
        Hold the bar.

        :param bars: The bars it is drawn among.
        :param task: Its task among them.
        """
        self._bars = bars
        self._task = task
        self._failed = False

    @override
    def resize(self, total: int) -> None:
        """
        Set the bar's total.

        :param total: The total.
        """
        self._bars.update(self._task, total=total)

    @override
    def advance(self, done: int) -> None:
        """
        Advance the bar.

        :param done: How much more is done.
        """
        self._bars.advance(self._task, done)

    @override
    def fail(self) -> None:
        """Mark the bar failed, which its description says when it ends."""
        self._failed = True

    @override
    def end(self) -> None:
        """Leave the bar as it ended, above the bars still open: finished, unless it failed."""
        bars = self._bars
        task = next(task for task in bars.tasks if task.id == self._task)
        # A part without a total, as a load, is whole once it ends: its count becomes its total.
        bars.update(
            self._task,
            total=task.completed if task.total is None else task.total,
            description=f"{task.description} (failed)" if self._failed else task.description,
            refresh=True,
        )
        if len(bars.task_ids) > 1:
            # Printed above the live display, which keeps only the open bars: a full sync's
            # twenty-odd bars would overflow the terminal.
            bars.console.print(bars.make_tasks_table([task]))
        else:
            bars.stop()
        bars.remove_task(self._task)


class RichProgress(Progress):
    """Draw each part as a bar with its count and time left, left on screen when it ends."""

    def __init__(self, console: Console) -> None:
        """
        Prepare the bars.

        :param console: The terminal to draw on.
        """
        remaining = TimeRemainingColumn()
        # Its half-second cache keeps a bar with nothing done at -:--:-- once it has ended.
        remaining.max_refresh = 0
        self._bars = Bars(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            remaining,
            console=console,
        )

    @override
    def begin(self, part: str, total: int | None) -> Part:
        """
        Draw the part's bar.

        :param part: Its name.
        :param total: How much it has to do, or ``None``.
        :return: The bar.
        """
        task = self._bars.add_task(_described(part), total=total)
        self._bars.start()
        return _Bar(self._bars, task)


class _Line(Part):
    """A part counted until it ends, then printed as one line."""

    def __init__(self, stream: IO[str], part: str, total: int | None) -> None:
        """
        Start counting.

        :param stream: Where the line goes.
        :param part: The part's name.
        :param total: How much it has to do, or ``None``.
        """
        self._stream = stream
        self._part = part
        self._total = total
        self._done = 0
        self._failed = False

    @override
    def resize(self, total: int) -> None:
        """
        Set the part's total.

        :param total: The total.
        """
        self._total = total

    @override
    def advance(self, done: int) -> None:
        """
        Count what the part did.

        :param done: How much more is done.
        """
        self._done += done

    @override
    def fail(self) -> None:
        """Mark the part failed, which its line says."""
        self._failed = True

    @override
    def end(self) -> None:
        """Print the part's line: its count, and whether it failed."""
        if self._total is not None:
            counted = f"{self._done} of {self._total}" + (", failed" if self._failed else "")
        elif self._failed:
            counted = "failed"
        else:
            counted = str(self._done) if self._done else "done"
        print(f"{self._part}: {counted}", file=self._stream)


class PlainProgress(Progress):
    """Print a line per part when it ends, for a pipe or a log: no bar and no escape code."""

    def __init__(self, stream: IO[str]) -> None:
        """
        Prepare the lines.

        :param stream: Where they go.
        """
        self._stream = stream

    @override
    def begin(self, part: str, total: int | None) -> Part:
        """
        Start counting a part.

        :param part: Its name.
        :param total: How much it has to do, or ``None``.
        :return: The part, printed when it ends.
        """
        return _Line(self._stream, part, total)


def progress_for(console: Console) -> RichProgress | PlainProgress:
    """
    Pick how to show a sync's progress, by where the output goes.

    :param console: The console the output goes to.
    :return: Bars on a terminal, plain lines otherwise.
    """
    # rich calls a pipe a terminal when FORCE_COLOR is set, as CI often sets it: a log would
    # fill with the bars' redraws.
    if console.is_terminal and console.file.isatty():
        return RichProgress(console)
    return PlainProgress(console.file)


def _empty_listings(profile: OpenProfile) -> list[str]:
    """
    Name the countries whose latest listing holds no app, as a code Steam doesn't know gives.

    :param profile: The open profile.
    :return: The countries, in the profile's order.
    """
    empty: list[str] = []
    for country in profile.settings.countries:
        answer = profile.archive.get(STEAM, Kind.LISTING, "", country)
        if answer is None:
            continue
        try:
            listing = ListingAnswer.model_validate_json(answer.body)
        except ValidationError:
            continue  # the load reports it
        if not listing.appids:
            empty.append(country)
    return empty


def _no_twitch_app(why: CredentialStoreError | None) -> str:
    """
    Say why the ``igdb`` step, named, can't run: the profile keeps no Twitch app it can read.

    :param why: Why the Twitch app couldn't be read, or ``None`` when there is none.
    :return: The error's message.
    """
    if isinstance(why, DamagedTwitchAppError):
        return str(why)  # it names the profile, and what to run
    tail = f", and {why}" if why else ": run steam-manager igdb keep"
    return f"the profile has no Twitch app for IGDB{tail}"


def _no_itad_key(why: CredentialStoreError | None) -> str:
    """
    Say why the ``itad`` step can't run for a profile that turned it on: no key it can read.

    :param why: Why the key couldn't be read, or ``None`` when none is kept.
    :return: The reason, which ends an error or the summary's line.
    """
    if isinstance(why, DamagedItadKeyError):
        return str(why)  # it names the profile, and what to run
    tail = f", and {why}" if why else ": run steam-manager itad keep"
    return f"the profile has no IsThereAnyDeal key{tail}"


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    """What a sync or a catalog fetch ended with, as its command prints it."""

    code: int
    """The exit code, as the command's docstring gives it."""
    summary: list[str]
    """The lines for standard output: what was fetched and loaded, and what kept failing."""
    notes: list[str]
    """The lines for standard error, each whole, such as ``error: …`` or ``warning: …``."""


def _failed(message: str) -> SyncOutcome:
    """
    End a run before it fetched anything, with one error.

    :param message: What went wrong.
    :return: The outcome, code 1.
    """
    return SyncOutcome(1, [], [f"error: {message}"])


def _outcome(
    report: SyncReport,
    empty: Sequence[str],
    sign_in: SignInError | CredentialStoreError | FetchError | None = None,
    igdb: CredentialStoreError | None = None,
    itad: str | None = None,
) -> SyncOutcome:
    """
    Say what a sync did, after a warning per country that listed nothing.

    The ``IGDB:`` line, then the ``IsThereAnyDeal:`` line, come before the ``Sign-in:`` line,
    which ends the summary.

    :param report: What it did and found.
    :param empty: The countries whose listing holds no app.
    :param sign_in: Why the profile's sign-in couldn't serve, or ``None``.
    :param igdb: Why the profile's Twitch app couldn't be read, or ``None``.
    :param itad: Why the profile, which asks IsThereAnyDeal, has no key it can read, or ``None``.
    :return: The outcome. Its code is 1 when a host, or a step's batches, kept failing; when
        Twitch refused the Twitch app, or a working credential store couldn't give it; when
        IsThereAnyDeal refused the key, or a profile asking it has none; or when a sign-in kept
        in a working credential store couldn't serve, Steam's refusal and its failing to answer
        alike.
    """
    notes = [
        f"warning: the {country} store lists no app; check its code "
        "(the United Kingdom's is GB, not UK)"
        for country in empty
    ]
    summary = list(sync_summary(report))
    code = 1 if report.stopped else 0
    if report.igdb_refused:
        summary.append(f"IGDB: {report.igdb_refused}; run steam-manager igdb keep.")
        code = 1
    elif report.igdb_unlisted:
        summary.append("IGDB: the catalog isn't listed yet; run steam-manager sync catalog.")
    # With no store, no Twitch app can have been kept: IGDB is off, which is fine.
    elif igdb is not None and not isinstance(igdb, NoCredentialStoreError):
        summary.append(f"IGDB: {igdb}.")
        code = 1
    # The profile asked for prices, so even no store at all is a reason to say why none came.
    if report.itad_refused:
        summary.append(f"IsThereAnyDeal: {report.itad_refused}; run steam-manager itad keep.")
        code = 1
    elif itad is not None:
        summary.append(f"IsThereAnyDeal: {itad}.")
        code = 1
    # With no store, no sign-in can have been kept: a public profile's sync, which is fine.
    if isinstance(sign_in, NoCredentialStoreError):
        summary.append(f"Sign-in: {sign_in}.")
    elif isinstance(sign_in, (FetchError, CredentialStoreError)):  # signing in won't help yet
        summary.append(f"Sign-in: {sign_in}.")
        code = 1
    elif sign_in is not None:
        summary.append(f"Sign-in: {sign_in}; run steam-manager signin.")
        code = 1
    return SyncOutcome(code, summary, notes)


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


async def _access(
    context: Context, transport: Transport, steamid: int, progress: Progress
) -> tuple[str | None, SignInError | CredentialStoreError | FetchError | None]:
    """
    Get an access token from the profile's sign-in, renewing it if it renews.

    :param context: What the run runs with.
    :param transport: Sends the renewal.
    :param steamid: The profile's SteamID64.
    :param progress: Shows the renewal, a part named ``sign-in``.
    :return: The token, or ``None``; and why the sign-in couldn't serve, or ``None`` when it
        served or there is none.
    """
    try:
        store = context.credentials()
        token = await access_token(
            transport,
            store,
            steamid,
            now=context.now(),
            renewing=lambda: showing(progress, "sign-in", None),
        )
    except (SignInError, CredentialStoreError, FetchError) as error:
        return None, error
    return token, None


def _twitch_app(
    context: Context, steamid: int
) -> tuple[TwitchApp | None, CredentialStoreError | None]:
    """
    Read the profile's Twitch app, which turns the ``igdb`` step on.

    :param context: What the run runs with.
    :param steamid: The profile's SteamID64.
    :return: The Twitch app, or ``None``; and why it couldn't be read, or ``None`` when it
        was, or there is none.
    """
    try:
        return recall_twitch_app(context.credentials(), steamid), None
    except CredentialStoreError as error:
        return None, error


def _itad_key(
    context: Context, folder: Path, steps: Sequence[Step]
) -> tuple[ItadKey | None, str | None]:
    """
    Read the profile's IsThereAnyDeal key, when it asks IsThereAnyDeal and the step runs.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param steps: The steps named; all of them when none is.
    :return: The key, or ``None``; and why the step can't run though it should, or ``None``.
        The setting off is a reason only when the step is named.
    """
    settings = read_settings(folder)
    if not settings.itad:
        if Step.ITAD not in steps:
            return None, None  # the store isn't read: the profile didn't ask for prices
        return None, (
            'the profile doesn\'t ask IsThereAnyDeal: set "itad": true in '
            f"{folder / SETTINGS_FILE}"
        )
    if steps and Step.ITAD not in steps:
        return None, None
    try:
        key = recall_itad_key(context.credentials(), settings.steamid)
    except CredentialStoreError as error:
        return None, _no_itad_key(error)
    return key, None if key is not None else _no_itad_key(None)


async def run_sync(  # pylint: disable=too-many-locals  # the command's options, then its run
    context: Context,
    folder: Path,
    *,
    steps: Sequence[Step] = (),
    force: bool = False,
    catalog_reviews: bool = False,
    augmented_all: bool = False,
    appids: Collection[int] | None = None,
    progress: Progress,
) -> SyncOutcome:
    """
    Sync a profile as the ``sync`` command does, printing nothing: the outcome says it all.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param steps: The steps to run, in their own order; all of them when none is named.
    :param force: Fetch fresh answers too.
    :param catalog_reviews: Fetch exact review totals for every app with enough reviews.
    :param augmented_all: Ask Augmented Steam about every stale account app, 18 s apart.
    :param appids: Chosen apps, which every per-app source the profile uses is asked about
        again, in place of *steps*: no other app, and no sign-in renewal, which no per-app step
        needs. ``None`` runs *steps*.
    :param progress: Shows the parts as they run.
    :return: What the run ended with; its code is the ``sync`` command's.
    """
    every = tuple(Step)
    if appids is not None:
        # Every source the profile uses is checked for, as for a whole sync, and asked again.
        steps, force, every = (), True, _PER_APP
    if augmented_all and steps:
        steps = (*steps, Step.AUGMENTED)  # the flag names the step it paces
    wants = Step.AUGMENTED in steps or augmented_all
    if wants and not read_settings(folder).augmented_steam:
        return _failed(
            'the profile doesn\'t ask Augmented Steam: set "augmented_steam": true in '
            f"{folder / SETTINGS_FILE}"
        )
    twitch_app, igdb = None, None
    if not steps or Step.IGDB in steps:
        # Read before the sign-in renews: naming igdb without a Twitch app sends nothing.
        twitch_app, igdb = _twitch_app(context, read_settings(folder).steamid)
        if Step.IGDB in steps and twitch_app is None:
            return _failed(_no_twitch_app(igdb))
    itad_key, itad = _itad_key(context, folder, steps)
    if Step.ITAD in steps and itad is not None:
        return _failed(itad)
    async with context.connect() as transport:
        token, sign_in = None, None
        if _TOKENED & set(steps or every):
            steamid = read_settings(folder).steamid
            token, sign_in = await _access(context, transport, steamid, progress)
        named = [str(step) for step in _SIGNED_IN if step in steps]
        if (
            named
            and token is None
            and (sign_in is None or isinstance(sign_in, NoCredentialStoreError))
        ):
            needs = "needs" if len(named) == 1 else "need"
            why = f", and {sign_in}" if sign_in else ": run steam-manager signin"
            return _failed(f"{' and '.join(named)} {needs} a sign-in{why}")
        with open_profile(folder, opening=lambda: showing(progress, "opening", None)) as opened:
            report = await sync_profile(
                opened,
                transport,
                steps=steps or every,
                force=force,
                catalog_reviews=catalog_reviews,
                augmented_all=augmented_all,
                now=context.now,
                progress=progress,
                access_token=token,
                igdb=twitch_app,
                itad=itad_key,
                apps=appids,
            )
            # Opening loaded what an interrupted sync archived: its findings are reported too.
            report.load.merge(opened.report)
            empty = _empty_listings(opened)
    return _outcome(report, empty, sign_in, igdb, itad)


async def run_full_catalog(
    context: Context, folder: Path, *, force: bool = False, progress: Progress
) -> SyncOutcome:
    """
    Fetch a full entry for every listed app, as ``catalog fetch --full`` does, printing nothing.

    :param context: What the run runs with.
    :param folder: The profile's folder.
    :param force: Fetch fresh full entries too.
    :param progress: Shows the parts as they run.
    :return: What the run ended with: code 1 when the catalog isn't listed yet, or a host kept
        failing.
    """
    with open_profile(folder, opening=lambda: showing(progress, "opening", None)) as opened:
        archive, countries = opened.archive, opened.settings.countries
        if all(archive.get(STEAM, Kind.LISTING, "", country) is None for country in countries):
            return _failed("the catalog isn't listed yet: run steam-manager sync catalog first")
        async with context.connect() as transport:
            report = await fetch_full_catalog(
                opened, transport, force=force, now=context.now, progress=progress
            )
        report.load.merge(opened.report)
    return _outcome(report, ())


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
        return progress_for(Console(stderr=True, _environ=self._context.environ))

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
