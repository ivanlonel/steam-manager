"""A sync or a full catalog fetch as its command runs it, saying how it ended, printing nothing."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

# The docs read the annotations of run_sync and run_full_catalog.
lazy from collections.abc import Collection, Sequence
lazy from pathlib import Path

from pydantic import ValidationError

from steam_manager.actions.summaries import sync_summary
from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.credentials import (
    CredentialStoreError,
    DamagedItadKeyError,
    DamagedTwitchAppError,
    NoCredentialStoreError,
    access_token,
    recall,
    recall_itad_key,
    recall_twitch_app,
)
from steam_manager.profiles import ARCHIVE_FILE, SETTINGS_FILE, open_profile, read_settings
from steam_manager.steam.models.listing import ListingAnswer
from steam_manager.steam.packages import licenses_answer
from steam_manager.steam.signin import SignInError
from steam_manager.steam.webapi import STEAM
from steam_manager.sync import Progress, Step, fetch_full_catalog, showing
from steam_manager.sync import sync as sync_profile
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from steam_manager.actions.context import Context
    from steam_manager.igdb import TwitchApp
    from steam_manager.itad import ItadKey
    from steam_manager.profiles import OpenProfile
    from steam_manager.steam.signin import Renewal
    from steam_manager.sync import SyncReport
    from steam_manager.transport import Transport

__all__ = ["Access", "SyncOutcome", "access", "run_full_catalog", "run_sync"]

_SIGNED_IN: Final = (Step.IGNORED, Step.LIBRARY, Step.APPLIED_TAGS, Step.LICENSES)
"""The steps that need a sign-in."""
_TOKENED: Final = frozenset({Step.WISHLIST, *_SIGNED_IN})
"""The steps that use an access token: the wishlist reads more with one."""
_PER_APP: Final = (
    Step.APPLIED_TAGS,
    Step.APP_INFO,
    Step.AUGMENTED,
    Step.APPS,
    Step.ITAD,
    Step.IGDB,
    Step.REVIEWS,
)
"""The steps that ask about each app: the ones chosen apps get."""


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


@dataclass(frozen=True, slots=True)
class Access:
    """What a profile's sign-in gave a run: an access token, or why it gave none."""

    token: str | None = field(default=None, repr=False)
    """The access token, or ``None`` without a sign-in that serves."""
    refused: SignInError | CredentialStoreError | FetchError | None = None
    """Why the sign-in couldn't serve, or ``None`` when it served or there is none."""
    pasted: bool = False
    """Whether the profile keeps a pasted token, which logs nobody on and so brings no licenses."""
    fetched: tuple[str, ...] = ()
    """The kind of each answer the renewal brought, archived already, for the run's report."""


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
    found: Access,
    igdb: CredentialStoreError | None = None,
    itad: str | None = None,
) -> SyncOutcome:
    """
    Say what a sync did, after a warning per country that listed nothing.

    What a step has to say comes in the steps' order: the ``Licenses:`` line, the
    ``Library collections:`` line, the ``IGDB:`` line, then the ``IsThereAnyDeal:`` line. The
    ``Sign-in:`` line ends the summary.

    :param report: What it did and found.
    :param empty: The countries whose listing holds no app.
    :param found: What the profile's sign-in gave the run.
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
    if report.unlicensed:
        summary.append(
            "Licenses: a pasted token brings none."
            if found.pasted
            else "Licenses: Steam sends them when the sign-in is next renewed, within a day."
        )
    if report.uncollected:
        summary.append(
            "Library collections: found none of this account's in a Steam client on this computer."
        )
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
    sign_in = found.refused
    if isinstance(sign_in, NoCredentialStoreError):
        summary.append(f"Sign-in: {sign_in}.")
    elif isinstance(sign_in, (FetchError, CredentialStoreError)):  # signing in won't help yet
        summary.append(f"Sign-in: {sign_in}.")
        code = 1
    elif sign_in is not None:
        summary.append(f"Sign-in: {sign_in}; run steam-manager signin.")
        code = 1
    return SyncOutcome(code, summary, notes)


async def access(
    context: Context, transport: Transport, folder: Path, progress: Progress
) -> Access:
    """
    Get an access token from the profile's sign-in, renewing it if it renews.

    The licenses a renewal brings are archived at once, for the profile's next load: the run may be
    cut short, and no other renewal comes for a day.

    :param context: What the run runs with.
    :param transport: Sends the renewal.
    :param folder: The profile's folder.
    :param progress: Shows the renewal, a part named ``sign-in``.
    :return: What the sign-in gave.
    :raise SettingsError: When the profile's settings can't be read.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's archive.
    :raise sqlalchemy.exc.DatabaseError: When the profile's archive isn't SQLite.
    :raise ArchiveVersionError: When a newer release wrote the profile's archive.
    :raise ArchiveLayoutError: When the profile's archive holds tables an archive doesn't.
    """
    steamid = read_settings(folder).steamid
    renewals: list[Renewal] = []
    try:
        store = context.credentials()
        kept = recall(store, steamid)
        token = await access_token(
            transport,
            store,
            steamid,
            now=context.now(),
            renewing=lambda: showing(progress, "sign-in", None),
            renewed=renewals.append,
        )
    except (SignInError, CredentialStoreError, FetchError) as error:
        return Access(refused=error)
    brought = [
        licenses_answer(steamid, renewal.licenses)
        for renewal in renewals
        if renewal.licenses is not None
    ]
    if brought:
        with Archive(folder / ARCHIVE_FILE) as archive:
            archive.put(brought)
    return Access(
        token,
        pasted=kept is not None and not kept.renewable,
        fetched=tuple(str(answer.kind) for answer in brought),
    )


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
        again, in place of *steps*, and no other app. A sign-in renews for their store pages,
        which show the tags the user applied. ``None`` runs *steps*.
    :param progress: Shows the parts as they run.
    :return: What the run ended with; its code is the ``sync`` command's.
    :raise SettingsError: When the profile's settings can't be read.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's files.
    :raise sqlalchemy.exc.DatabaseError: When the profile's archive or database isn't SQLite.
    :raise DatabaseVersionError: When a newer release migrated the profile's database.
    :raise ArchiveVersionError: When a newer release wrote the profile's archive.
    :raise ArchiveLayoutError: When the profile's archive holds tables an archive doesn't.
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
        found = Access()
        if _TOKENED & set(steps or every):
            found = await access(context, transport, folder, progress)
        named = [str(step) for step in _SIGNED_IN if step in steps]
        if (
            named
            and found.token is None
            and (found.refused is None or isinstance(found.refused, NoCredentialStoreError))
        ):
            needs = "needs" if len(named) == 1 else "need"
            why = f", and {found.refused}" if found.refused else ": run steam-manager signin"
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
                access_token=found.token,
                igdb=twitch_app,
                itad=itad_key,
                apps=appids,
                steam_folders=context.steam_folders(),
            )
            # Opening loaded what an interrupted sync archived: its findings are reported too.
            report.load.merge(opened.report)
            report.fetched.update(found.fetched)
            empty = _empty_listings(opened)
    return _outcome(report, empty, found, igdb, itad)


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
    :raise SettingsError: When the profile's settings can't be read.
    :raise sqlalchemy.exc.OperationalError: When another program holds the profile's files.
    :raise sqlalchemy.exc.DatabaseError: When the profile's archive or database isn't SQLite.
    :raise DatabaseVersionError: When a newer release migrated the profile's database.
    :raise ArchiveVersionError: When a newer release wrote the profile's archive.
    :raise ArchiveLayoutError: When the profile's archive holds tables an archive doesn't.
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
    return _outcome(report, (), Access())
