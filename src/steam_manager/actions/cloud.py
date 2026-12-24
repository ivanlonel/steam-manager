"""Add, list and remove a profile's cloud copies, and preview and run exports and imports."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Final

from steam_manager.actions.sync import SyncOutcome
from steam_manager.browse.grid import grid_presets
from steam_manager.cloud.exporting import apply_export, apps_named, plan_export
from steam_manager.cloud.importing import apply_import, plan_import, read_mine
from steam_manager.cloud.model import CloudCopy, CloudError, Platform
from steam_manager.cloud.notion import Notion
from steam_manager.cloud.record import drop_record, exported, read_record, rename_record
from steam_manager.cloud.sheets import Sheets
from steam_manager.cloud.wanted import ALWAYS, GAMES, copy_columns, read_wanted
from steam_manager.credentials import (
    CredentialStoreError,
    recall_google_key,
    recall_notion_token,
)
from steam_manager.db.reports import reports
from steam_manager.organize.common import (
    UserDataError,
    clean_name,
    seen_name,
    unknown_apps,
    writing,
)
from steam_manager.presets import find_preset
from steam_manager.profiles import keep_copy, read_settings, save_settings
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
    from datetime import datetime
    from pathlib import Path

    from sqlalchemy import Engine

    from steam_manager.actions.context import Context
    from steam_manager.cloud.exporting import ExportPlan
    from steam_manager.cloud.importing import ImportPlan
    from steam_manager.cloud.model import Adapter, Held
    from steam_manager.cloud.record import Record
    from steam_manager.profiles import ProfileFiles, Settings
    from steam_manager.sync import Progress
    from steam_manager.transport import Transport

__all__ = [
    "ADAPTERS",
    "FRESH",
    "ExportPreview",
    "ImportPreview",
    "add_copy",
    "change_preset",
    "find_copy",
    "list_copies",
    "preview_export",
    "preview_import",
    "remove_copy",
    "rename_copy",
    "run_export",
    "run_import",
]


ADAPTERS: Final[Mapping[Platform, type[Adapter]]] = frozendict(
    {Platform.NOTION: Notion, Platform.SHEETS: Sheets}
)
"""The adapter of each platform."""
FRESH: Final = timedelta(minutes=15)
"""How long a preview can be exported: past it, too many edits made since could be written over."""


@dataclass(frozen=True, slots=True)
class ExportPreview:
    """What an export would change, and what it was worked out from."""

    name: str
    """The copy's name, as the settings spell it."""
    copy: CloudCopy
    """The copy."""
    record: Record | None
    """Its export record, or ``None`` when nothing was exported to it."""
    read_at: datetime
    """When the copy began to be read, in UTC."""
    plan: ExportPlan
    """What the export changes, for the user to agree to."""


@dataclass(frozen=True, slots=True)
class ImportPreview:
    """What an import would change, and what it was worked out from."""

    name: str
    """The copy's name, as the settings spell it."""
    copy: CloudCopy
    """The copy."""
    held: Held
    """What it holds."""
    plan: ImportPlan
    """What the import changes, for the user to agree to, and the export record it read."""


def find_copy(settings: Settings, name: str) -> tuple[str, CloudCopy]:
    """
    Find a cloud copy by its name, in any case and spacing.

    :param settings: The profile's settings.
    :param name: The name asked for.
    :return: The name the settings spell it with, and the copy.
    :raise UserDataError: When no copy has that name; the message lists those there are.
    """
    return find_preset(settings.cloud_copies, name, report="the profile", what="cloud copy")


def _reach(context: Context, steamid: int, platform: Platform) -> Callable[[Transport], Adapter]:
    """
    Recall what a profile keeps to reach a platform.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :param platform: The platform.
    :return: What makes its adapter, given a transport.
    :raise CloudError: When nothing is kept to reach it, or the store can't be read.
    """
    try:
        if platform is Platform.SHEETS:
            if (key := recall_google_key(context.credentials(), steamid)) is not None:
                return partial(Sheets, key=key, now=context.now)
            message = f"no Google service account key is kept for {steamid}"
            advice = "run steam-manager google keep <key file>"
        else:
            if (token := recall_notion_token(context.credentials(), steamid)) is not None:
                return partial(Notion, token=token)
            message = f"no Notion token is kept for {steamid}"
            advice = "run steam-manager notion keep"
    except CredentialStoreError as error:
        raise CloudError(str(error)) from error
    raise CloudError(message, advice=advice)


@asynccontextmanager
async def _cloud(context: Context, steamid: int, platform: Platform) -> AsyncGenerator[Adapter]:
    """
    Reach a platform with what a profile keeps to reach it.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :param platform: The platform.
    :yield: Its adapter.
    :raise CloudError: When nothing is kept to reach it, the store can't be read, or it doesn't
        answer.
    """
    reach = _reach(context, steamid, platform)
    try:
        async with context.connect() as transport:
            yield reach(transport)
    except FetchError as error:
        message = f"{ADAPTERS[platform].title} didn't answer ({error})"
        raise CloudError(message) from error


def _managed(
    cloud: type[Adapter], engine: Engine, settings: Settings, preset: str, held: Held
) -> tuple[str, ...]:
    """
    Tell which of a copy's columns are steam-manager's, refusing a copy it didn't make.

    :param cloud: The platform the copy is on.
    :param engine: The profile database.
    :param settings: The profile's settings.
    :param preset: The copy's preset, by the name it has.
    :param held: What the copy holds.
    :return: The columns every copy has, then those of the preset the copy holds by that name, and
        of that type where columns have one.
    :raise CloudError: When it lacks one of the columns every copy has, or holds it otherwise.
    """
    problems = [
        f"{column.name} is missing"
        if column.name not in held.columns
        else f"{column.name} isn't a {column.kind} column"
        for column in ALWAYS
        if not held.holds(column)
    ]
    if problems:
        message = (
            f"the {cloud.holder} isn't a cloud copy steam-manager made: {'; '.join(problems)}"
        )
        raise CloudError(message, advice=cloud.instead)
    report = reports(home_country=settings.home_country)[GAMES]
    columns, _ = copy_columns(engine, report, grid_presets(settings, GAMES)[preset])
    return tuple(column.name for column in columns if held.holds(column))


def _free_name(copies: Iterable[str], name: str) -> str:
    """
    Take a name for a cloud copy that no other copy of the profile has, in any case or spacing.

    :param copies: The other copies' names.
    :param name: The name, as the user gave it.
    :return: The name to keep.
    :raise UserDataError: When a copy has it, or it isn't one.
    """
    name = clean_name(name, "cloud copy")
    for taken in copies:
        if seen_name(taken) == seen_name(name):
            message = f"the profile has a cloud copy called {taken!r} already"
            raise UserDataError(message)
    return name


async def add_copy(  # pylint: disable=too-many-locals  # each check, before anything is kept
    context: Context,
    profile: ProfileFiles,
    name: str,
    *,
    platform: Platform,
    target: str,
    preset: str,
) -> str:
    """
    Add a cloud copy to a profile, once its platform shows where it goes, or the copy.

    Nothing is written there: a place for one gets the copy at the first export, and a copy is
    one a profile on another computer made, whose columns are checked.

    :param context: What the action runs with.
    :param profile: The profile.
    :param name: The copy's name.
    :param platform: The platform.
    :param target: The link of where it goes, or of the copy, or its id.
    :param preset: The preset of the games that picks its apps and columns.
    :return: What was added, for the command to say.
    :raise UserDataError: When the name is taken or isn't one, the preset is missing, or another
        copy uses the database.
    :raise CloudError: When the link isn't the platform's, nothing is kept to reach it, it
        refuses or doesn't find what the link names, or that isn't a copy steam-manager made.
    """
    settings = read_settings(profile.folder)
    name = _free_name(settings.cloud_copies, name)
    spelled, _ = find_preset(grid_presets(settings, GAMES), preset, report=GAMES)
    cloud = ADAPTERS[platform]
    asked = cloud.link(target)
    async with _cloud(context, settings.steamid, platform) as adapter:
        found = await adapter.find(asked)
        held = await adapter.schema(found.table) if found.table else None
    columns: tuple[str, ...] = ()
    if held is not None:
        columns = _managed(cloud, profile.engine, settings, spelled, held)
    copy = CloudCopy(
        platform=platform,
        target=found.target,
        preset=spelled,
        table=found.table,
        columns=columns,
    )
    with context.saving:
        # Read again: another terminal, or another page, can add one while the platform answers.
        copies = read_settings(profile.folder).cloud_copies
        _free_name(copies, name)
        for other, taken in copies.items():
            if found.table and taken.table == found.table:
                message = f"the cloud copy {other} uses that {cloud.holder} already"
                raise UserDataError(message)
        keep_copy(profile.folder, name, copy)
    if held is None:
        return f"Added the cloud copy {name}: {cloud.starts}."
    return (
        f"Added the cloud copy {name}, whose {cloud.holder} in {cloud.title} the next export "
        "reads first."
    )


def list_copies(profile: ProfileFiles) -> list[tuple[str, CloudCopy, str | None]]:
    """
    List a profile's cloud copies.

    :param profile: The profile.
    :return: Each copy's name and settings, and when its last export began, in UTC, or ``None``
        when none did.
    """
    with profile.engine.connect() as connection:
        when = exported(connection)
    copies = read_settings(profile.folder).cloud_copies
    return [(name, copy, when.get(name)) for name, copy in copies.items()]


def rename_copy(context: Context, profile: ProfileFiles, name: str, new: str) -> str:
    """
    Rename a cloud copy here, keeping its export record; its platform isn't asked.

    :param context: What the action runs with.
    :param profile: The profile.
    :param name: The copy's name, in any case.
    :param new: Its new name, which can spell the old one otherwise.
    :return: What was renamed, for the command to say.
    :raise UserDataError: When no copy has that name, or another has the new one, or it isn't one.
    """
    with context.saving, writing(profile.engine) as connection:
        settings = read_settings(profile.folder)
        old, copy = find_copy(settings, name)
        new = _free_name((each for each in settings.cloud_copies if each != old), new)
        rename_record(connection, old, new)
        # In its place, and before the commit: settings that can't be saved keep the record too.
        copies = {
            (new if each == old else each): kept for each, kept in settings.cloud_copies.items()
        }
        changed = settings.model_copy(update={"cloud_copies": frozendict(copies)})
        save_settings(profile.folder, changed)
    said = f"Renamed the cloud copy {old} to {new}."
    if not copy.table:
        return said
    cloud = ADAPTERS[copy.platform]
    return f"{said} Its {cloud.holder} in {cloud.title} keeps its title."


def change_preset(context: Context, folder: Path, name: str, preset: str) -> str:
    """
    Give a cloud copy another preset, which counts from the next export; nothing is sent.

    :param context: What the action runs with.
    :param folder: The profile's folder.
    :param name: The copy's name, in any case.
    :param preset: The preset of the games that picks its apps and columns from now on.
    :return: What changed, for the command to say.
    :raise UserDataError: When no copy has that name, or no preset has that one.
    """
    with context.saving:
        settings = read_settings(folder)
        spelled, copy = find_copy(settings, name)
        chosen, _ = find_preset(grid_presets(settings, GAMES), preset, report=GAMES)
        keep_copy(folder, spelled, copy.model_copy(update={"preset": chosen}))
    return (
        f"The cloud copy {spelled} takes its apps and columns from the preset {chosen} now: the "
        "next export changes it."
    )


def remove_copy(context: Context, profile: ProfileFiles, name: str) -> str:
    """
    Remove a cloud copy from a profile, and its export record; the copy stays on its platform.

    :param context: What the action runs with.
    :param profile: The profile.
    :param name: The copy's name, in any case.
    :return: What was removed, for the command to say.
    :raise UserDataError: When no copy has that name.
    """
    with context.saving, writing(profile.engine) as connection:
        spelled, copy = find_copy(read_settings(profile.folder), name)
        drop_record(connection, spelled)
        # Before the commit: settings that can't be saved keep the record too.
        keep_copy(profile.folder, spelled, None)
    if not copy.table:
        return f"Removed the cloud copy {spelled}."
    cloud = ADAPTERS[copy.platform]
    return f"Removed the cloud copy {spelled}; its {cloud.holder} stays in {cloud.title}."


def _recorded(profile: ProfileFiles, name: str) -> Record | None:
    """
    Read a cloud copy's export record, which a preview does before it reads the copy.

    Read after it, the record could be that of an export or import that ended meanwhile, and the
    preview, though it read the copy before that one, would pass for a fresh one.

    :param profile: The profile.
    :param name: The copy's name, as the settings spell it.
    :return: The record, or ``None`` when nothing was exported to it.
    """
    with profile.engine.connect() as connection:
        return read_record(connection, name)


async def preview_export(  # pylint: disable=too-many-locals  # each part the plan reads
    context: Context, profile: ProfileFiles, name: str
) -> ExportPreview:
    """
    Work out what exporting a cloud copy changes, reading what it holds on its platform.

    :param context: What the action runs with.
    :param profile: The profile.
    :param name: The copy's name, in any case.
    :return: The preview, whose plan :func:`run_export` applies once the user agrees.
    :raise UserDataError: When no copy has that name, or its preset is gone.
    :raise CloudError: When nothing is kept to reach its platform, which refuses or doesn't
        answer, or the copy can't be exported as it is, as
        :func:`~steam_manager.cloud.exporting.plan_export` says.
    :raise steam_manager.browse.sql.QueryError: When the preset's filter or order is refused.
    """
    settings = read_settings(profile.folder)
    spelled, copy = find_copy(settings, name)
    try:
        _, preset = find_preset(grid_presets(settings, GAMES), copy.preset, report=GAMES)
    except UserDataError as error:
        message = f"the cloud copy {spelled} exports a preset that is gone: {error}"
        raise UserDataError(message) from error
    report = reports(home_country=settings.home_country)[GAMES]
    cloud = ADAPTERS[copy.platform]
    wanted = read_wanted(profile.engine, report, preset, most=cloud.most_rows)
    record = _recorded(profile, spelled)
    read_at = context.now()
    async with _cloud(context, settings.steamid, copy.platform) as adapter:
        if copy.table:
            held = await adapter.read(copy.table, copy.columns)
        else:
            # Nothing to read yet, but a place no longer shared is told before the user is asked.
            await adapter.find(copy.target)
            held = None
    with profile.engine.connect() as connection:
        mine = read_mine(connection, ())
    named = {apps[0] for row in held.rows if (apps := apps_named(row))} if held else set()
    # The preset's apps and those tracked here are known; only the others are looked for.
    tracked = set(wanted.rows) | set(mine.statuses) | set(mine.lists)
    named -= tracked
    known = tracked | (named - set(unknown_apps(profile.engine, named)))
    plan = plan_export(cloud, wanted, held, managed=copy.columns, record=record, known=known)
    return ExportPreview(spelled, copy, record, read_at, plan)


async def run_export(
    context: Context, profile: ProfileFiles, preview: ExportPreview, *, progress: Progress
) -> SyncOutcome:
    """
    Export a cloud copy as its preview says, printing nothing: the outcome says it all.

    :param context: What the action runs with.
    :param profile: The profile.
    :param preview: The preview the user agreed to.
    :param progress: Shows the run as it goes.
    :return: What it ended with: code 1 when a row failed or the run stopped.
    :raise UserDataError: When no copy has that name.
    :raise CloudError: When the copy was changed, exported or imported since the preview, the
        preview is older than :data:`FRESH`, or nothing is kept to reach its platform.
    """
    settings = read_settings(profile.folder)
    spelled, copy = find_copy(settings, preview.name)
    message = ""
    if (copy, _recorded(profile, spelled)) != (preview.copy, preview.record):
        message = f"the cloud copy {spelled} was changed, exported or imported since the preview"
    elif context.now() - preview.read_at > FRESH:
        message = (
            f"the preview of the cloud copy {spelled} is more than "
            f"{FRESH // timedelta(minutes=1)} minutes old, and the copy may have been edited since"
        )
    if message:
        raise CloudError(message, advice="export again")
    async with _cloud(context, settings.steamid, copy.platform) as adapter:
        report = await apply_export(
            profile,
            adapter,
            spelled,
            preview.plan,
            now=context.now,
            progress=progress,
            saving=context.saving,
        )
    notes = [f"error: {report.stopped[-1]}: {report.advice}"] if report.advice else []
    return SyncOutcome(0 if report.complete else 1, report.lines(), notes)


async def preview_import(context: Context, profile: ProfileFiles, name: str) -> ImportPreview:
    """
    Work out what importing from a cloud copy changes, reading what it holds on its platform.

    :param context: What the action runs with.
    :param profile: The profile.
    :param name: The copy's name, in any case.
    :return: The preview, which :func:`run_import` brings in once the user agrees.
    :raise UserDataError: When no copy has that name, it wasn't exported yet, or a name it holds
        can't be a status or a list.
    :raise CloudError: When nothing is kept to reach its platform, which refuses or doesn't
        answer, or a managed column was renamed or retyped.
    """
    settings = read_settings(profile.folder)
    spelled, copy = find_copy(settings, name)
    if not copy.table:
        message = f"the cloud copy {spelled} has no {ADAPTERS[copy.platform].holder} yet"
        advice = f"export to it first, with steam-manager cloud export {spelled}"
        raise UserDataError(message, advice=advice)
    record = _recorded(profile, spelled)
    async with _cloud(context, settings.steamid, copy.platform) as adapter:
        held = await adapter.read(copy.table, copy.columns)
    appids = {apps[0] for row in held.rows if len(apps := apps_named(row)) == 1}
    with profile.engine.connect() as connection:
        plan = plan_import(held, read_mine(connection, appids), record)
    return ImportPreview(spelled, copy, held, plan)


def run_import(context: Context, profile: ProfileFiles, preview: ImportPreview) -> SyncOutcome:
    """
    Import from a cloud copy what it holds, as the preview read it, planned again as it is written.

    :param context: What the action runs with: the statuses it changes are dated today.
    :param profile: The profile.
    :param preview: The preview the user agreed to.
    :return: What it did; an import changes everything or nothing, so its code is 0.
    :raise UserDataError: When no copy has that name, or a name it holds can't be a status or a
        list.
    :raise CloudError: When the copy was changed, exported or imported since the preview, or a
        column every copy has changed there.
    """
    spelled, copy = find_copy(read_settings(profile.folder), preview.name)
    if copy != preview.copy:
        message = f"the cloud copy {spelled} was changed since the preview"
        raise CloudError(message, advice="import again")
    plan = apply_import(
        profile.engine,
        spelled,
        preview.held,
        previewed=preview.plan.record,
        now=context.now(),
        today=context.today(),
    )
    return SyncOutcome(0, plan.summary(), [])
