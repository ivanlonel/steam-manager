"""Plan and apply an import: the statuses and lists a cloud copy brings back."""

import itertools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import select

from steam_manager.cloud.exporting import _app, _count, _held_app, _listed, apps_named
from steam_manager.cloud.model import LISTS, STATUS, CloudError, Names
from steam_manager.cloud.notion import printable
from steam_manager.cloud.record import (
    Sent,
    read_record,
    record_apps,
    record_names,
    start_record,
)
from steam_manager.cloud.wanted import ALWAYS
from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import CustomList, CustomListApp, TrackedApp, TrackingStatus
from steam_manager.organize import custom_lists, statuses
from steam_manager.organize.common import BATCH, app_count, clean_name, seen_name, writing

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, MutableSequence, Sequence
    from datetime import date, datetime

    from sqlalchemy import Connection, Engine

    from steam_manager.cloud.model import Held, HeldRow
    from steam_manager.cloud.record import Record

__all__ = ["ImportPlan", "Mine", "apply_import", "plan_import", "read_mine"]


@dataclass(frozen=True, slots=True)
class Mine:
    """What the profile holds, which an import compares a cloud copy with."""

    statuses: dict[int, str]
    """Each tracked app's status."""
    lists: dict[int, frozenset[str]]
    """The lists of each app in one."""
    names: Names
    """Every status, in order, and every list."""
    known: frozenset[int]
    """Of the apps asked about, those a sync fetched."""


def read_mine(connection: Connection, appids: Collection[int]) -> Mine:
    """
    Read what the profile holds.

    :param connection: The profile database.
    :param appids: The apps to tell fetched from not.
    :return: Its statuses and lists, and which of the apps a sync fetched.
    """
    tracked = select(TrackedApp.appid, TrackedApp.tracking_status)
    lists: dict[int, set[str]] = {}
    for appid, name in connection.execute(select(CustomListApp.appid, CustomListApp.custom_list)):
        lists.setdefault(appid, set()).add(name)
    names = Names(
        tuple(connection.scalars(select(TrackingStatus.name).order_by(TrackingStatus.position))),
        tuple(connection.scalars(select(CustomList.name).order_by(CustomList.name))),
    )
    known: set[int] = set()
    for chunk in itertools.batched(sorted(appids), BATCH, strict=False):
        known.update(connection.scalars(select(App.appid).where(App.appid.in_(chunk))))
    return Mine(
        dict(connection.execute(tracked).all()),
        {appid: frozenset(named) for appid, named in lists.items()},
        names,
        frozenset(known),
    )


@dataclass(frozen=True, slots=True)
class ImportPlan:  # pylint: disable=too-many-instance-attributes  # a field per line it tells
    """What an import brings in from a cloud copy."""

    statuses: dict[int, str | None]
    """The status each app takes, or ``None`` to take its status away."""
    added: list[tuple[int, str]]
    """Each app and a list it goes in."""
    removed: list[tuple[int, str]]
    """Each app and a list it leaves."""
    creating: Names
    """The statuses and lists created, a status after the others."""
    kept: list[str]
    """The apps whose status changed on both sides, which keep steam-manager's, and both."""
    skipped: list[str]
    """The rows that bring nothing in, and why."""
    deleted: list[str]
    """Each status and list deleted here since the export that an app holds in the cloud."""
    sent: dict[int, Sent]
    """What the export record holds of each app afterwards."""
    names: Names
    """The statuses and lists the copy offers, which the record holds afterwards."""
    before: dict[int, str | None] = field(default_factory=dict)
    """The status each app whose status changes has now."""
    shown: dict[int, str] = field(default_factory=dict)
    """How the preview names each app."""
    unfetched: int = 0
    """How many of the apps it gives a status or a list no sync has fetched."""
    replacing: bool = False
    """Whether nothing was exported to compare with, so the copy replaces what the apps have."""
    exported_at: str | None = None
    """When the export the record keeps began, as the plan read it, or ``None`` without one."""

    @property
    def nothing(self) -> bool:
        """Whether it changes nothing in the profile."""
        return not (self.statuses or self.added or self.removed or any(self.creating))

    def lines(self) -> list[str]:
        """
        Tell what the import brings in.

        :return: The names it creates, the first ten apps whose status or lists it changes, the
            apps whose status it keeps, the rows it skips, the names it doesn't bring back, and
            how many apps no sync has fetched.
        """
        replaces = (
            "Nothing was exported to the copy from this profile: its statuses and lists replace "
            "those of the apps it holds."
        )
        lines = [replaces] if self.replacing and not self.nothing else []
        lines += [
            f"It creates the {one if len(created) == 1 else many} {', '.join(created)}."
            for many, one, created in (
                ("statuses", "status", self.creating.statuses),
                ("lists", "list", self.creating.lists),
            )
            if created
        ]
        changing = [
            f"{self.shown[appid]}: {self.before[appid] or 'none'} becomes {status or 'none'}"
            for appid, status in sorted(self.statuses.items())
        ]
        puts, takes = self._grouped(self.added), self._grouped(self.removed)
        for title, items in (
            (f"It changes the status of {app_count(len(changing))}:", changing),
            (f"It puts {app_count(len(puts))} in lists:", puts),
            (f"It takes {app_count(len(takes))} out of lists:", takes),
            (f"It keeps the status of {app_count(len(self.kept))} changed here too:", self.kept),
            (f"It skips {_count(len(self.skipped), 'row')}:", self.skipped),
            ("It brings back nothing deleted or renamed here since the export:", self.deleted),
        ):
            if items:
                lines += _listed(title, items)
        if self.unfetched:
            come, them = ("comes", "it") if self.unfetched == 1 else ("come", "them")
            lines.append(
                f"{app_count(self.unfetched)} no sync has fetched {come} in; "
                f"the next sync fetches {them}."
            )
        if self.nothing:
            alone = (
                "the copy holds what steam-manager has"
                if self.replacing
                else "nothing changed in the copy since the last export or import"
            )
            lines.insert(
                0, f"Nothing to bring in: {alone}." if not lines else "Nothing to bring in."
            )
        return lines

    def summary(self) -> list[str]:
        """
        Tell what the import did, once it ran.

        :return: How many apps changed status, went in lists and left them, in one sentence.
        """
        puts, takes = {appid for appid, _ in self.added}, {appid for appid, _ in self.removed}
        done = [
            phrase
            for count, phrase in (
                (len(self.statuses), f"changed the status of {app_count(len(self.statuses))}"),
                (len(puts), f"put {app_count(len(puts))} in lists"),
                (len(takes), f"took {app_count(len(takes))} out of lists"),
            )
            if count
        ]
        return [f"{', '.join(done).capitalize()}."] if done else ["Nothing changed."]

    def _grouped(self, pairs: Sequence[tuple[int, str]]) -> list[str]:
        """
        Name each app with its lists.

        :param pairs: Each app and a list.
        :return: Such as ``620 Portal 2: Co-op, Couch``, by appid.
        """
        by_app: dict[int, list[str]] = {}
        for appid, name in sorted(pairs):
            by_app.setdefault(appid, []).append(name)
        return [f"{self.shown[appid]}: {', '.join(names)}" for appid, names in by_app.items()]


class _Spelling:
    """How the profile spells the names of one kind, and those it deleted since the export."""

    def __init__(self, ours: Iterable[str], sent: Iterable[str], what: str) -> None:
        """
        Read the names.

        :param ours: The profile's.
        :param sent: Those the last export sent, or none without a record.
        :param what: What they name, for an error.
        """
        self._ours = {seen_name(name): name for name in ours}
        self._gone = {seen_name(name) for name in sent} - set(self._ours)
        self._what = what
        self.created: list[str] = []
        """The names the cloud holds that the profile lacks, in the order met."""

    def take(self, name: str) -> str | None:
        """
        Spell a name the cloud holds as the profile does, to be created if it lacks it.

        :param name: The name.
        :return: The profile's spelling, or ``None`` when the profile deleted it since the export.
        :raise UserDataError: When a name to create is empty or holds a control character.
        """
        folded = seen_name(name)
        if folded in self._gone:
            return None
        if folded not in self._ours:
            spelled = clean_name(name, self._what)
            self._ours[folded] = spelled
            self.created.append(spelled)
        return self._ours[folded]


def _cells(there: HeldRow) -> tuple[str | None, tuple[str, ...]]:
    """
    Read a row's status and lists.

    :param there: The row.
    :return: Its status, or ``None``, and its lists.
    """
    status, lists = there.values.get(STATUS), there.values.get(LISTS)
    named = tuple(name for name in lists if name) if isinstance(lists, tuple) else ()
    return (status if isinstance(status, str) and status.strip() else None), named


def _folded(there: HeldRow) -> tuple[str | None, frozenset[str]]:
    """
    Tell a row's status and lists apart from another's, whatever their case and spacing.

    :param there: The row.
    :return: Its status and lists, folded.
    """
    status, lists = _cells(there)
    return (status and seen_name(status)), frozenset(seen_name(name) for name in lists)


def _same(one: str | None, other: str | None) -> bool:
    """
    Tell whether two statuses are one, whatever their case and spacing.

    :param one: A status, or ``None``.
    :param other: Another.
    :return: Whether they are.
    """
    return (one and seen_name(one)) == (other and seen_name(other))


def _apps(held: Held, skipped: MutableSequence[str]) -> dict[int, HeldRow]:
    """
    Take the row of each app, naming those that name no app or two, or disagree.

    :param held: What the copy holds.
    :param skipped: Where a row skipped goes, with why.
    :return: Each app's row, by appid.
    """
    rows: dict[int, list[HeldRow]] = {}
    for there in held.rows:
        apps = apps_named(there)
        if not apps:
            skipped.append(f"{_held_app(None, there)}: names no app")
        elif len(apps) > 1:
            skipped.append(f"{_held_app(apps[0], there)}: names two apps, {apps[0]} and {apps[1]}")
        else:
            rows.setdefault(apps[0], []).append(there)
    chosen: dict[int, HeldRow] = {}
    for app, found in sorted(rows.items()):
        if len({_folded(there) for there in found}) > 1:
            skipped.append(f"{_held_app(app, found[0])}: its rows disagree")
        else:
            chosen[app] = found[0]
    return chosen


def _check_columns(held: Held) -> None:
    """
    Refuse a copy whose columns every copy has were renamed, deleted or retyped.

    Read as it is, such a copy holds no status or no list in any row, which an import would bring
    in as each one cleared.

    :param held: What the copy holds.
    :raise CloudError: When one is missing or holds another type, naming each.
    """
    if changed := [
        f"{column.name} is missing"
        if column.name not in held.columns
        else f"{column.name} isn't a {column.kind} column any more"
        for column in ALWAYS
        if held.columns.get(column.name) is not column.kind
    ]:
        message = f"the columns steam-manager writes changed in Notion: {'; '.join(changed)}"
        raise CloudError(message, advice="rename or retype them in Notion as they were")


def plan_import(  # pylint: disable=too-many-locals  # each part of the plan as it is worked out
    held: Held, mine: Mine, record: Record | None
) -> ImportPlan:
    """
    Work out what an import brings in, as the spec's *Cloud copies* says.

    :param held: What the copy holds.
    :param mine: What the profile holds.
    :param record: What the last export sent, or ``None`` when nothing was exported to it.
    :return: The plan.
    :raise UserDataError: When a status or list to create is empty or holds a control character.
    :raise CloudError: When a column every copy has was renamed, deleted or retyped.
    """
    _check_columns(held)
    sent_names = record.names if record is not None else Names((), ())
    tracking = _Spelling(mine.names.statuses, sent_names.statuses, "tracking status")
    listing = _Spelling(mine.names.lists, sent_names.lists, "custom list")
    # Every name the profile lacks is created, those no row holds too.
    for spelling, offered in ((tracking, held.names.statuses), (listing, held.names.lists)):
        for each in offered:
            spelling.take(each)
    plan = ImportPlan(
        statuses={},
        added=[],
        removed=[],
        creating=Names((), ()),
        kept=[],
        skipped=[],
        deleted=[],
        sent={},
        names=held.names,
    )
    for app, there in _apps(held, plan.skipped).items():
        _plan_app(plan, there, app=app, mine=mine, record=record, spelling=(tracking, listing))
    unfetched = {appid for appid, status in plan.statuses.items() if status}
    unfetched |= {appid for appid, _ in plan.added}
    tracked = set(mine.statuses) | set(mine.lists)
    return ImportPlan(
        statuses=plan.statuses,
        added=sorted(plan.added),
        removed=sorted(plan.removed),
        creating=Names(tuple(tracking.created), tuple(listing.created)),
        kept=plan.kept,
        skipped=plan.skipped,
        deleted=plan.deleted,
        sent=plan.sent,
        names=held.names,
        before=plan.before,
        shown=plan.shown,
        unfetched=len(unfetched - mine.known - tracked),
        replacing=record is None,
        exported_at=record.exported_at if record is not None else None,
    )


def _decide(
    status: str | None, ours: str | None, was: Sent | None, *, recorded: bool
) -> tuple[str | None, bool]:
    """
    Choose the status an app takes from its row.

    :param status: The row's, spelled as the profile does, or ``None``.
    :param ours: The profile's, or ``None``.
    :param was: What the last export sent of the app, or ``None`` when it sent nothing of it.
    :param recorded: Whether anything was exported to the copy.
    :return: The status, and whether both sides changed it since the export, ours staying.
    """
    if not recorded:
        return status, False
    if was is None:
        return status or ours, False
    if _same(status, was.status):
        return ours, False
    if _same(ours, was.status) or _same(ours, status):
        return status, False
    return ours, True


def _decide_lists(
    cloud: Mapping[str, str], ours: Mapping[str, str], was: Sent | None, *, recorded: bool
) -> tuple[list[str], list[str]]:
    """
    Choose the lists an app goes in and leaves, from its row.

    :param cloud: The row's lists, by their folded names, spelled as the profile does.
    :param ours: The profile's, likewise.
    :param was: What the last export sent of the app, or ``None`` when it sent nothing of it.
    :param recorded: Whether anything was exported to the copy.
    :return: The lists it goes in, and those it leaves.
    """
    sent = {seen_name(name) for name in was.lists} if was is not None else set()
    puts = [name for folded, name in cloud.items() if folded not in ours and folded not in sent]
    if not recorded:
        return puts, [name for folded, name in ours.items() if folded not in cloud]
    takes = [name for folded, name in ours.items() if folded in sent and folded not in cloud]
    return puts, takes


def _spell_lists(raw: Iterable[str], listing: _Spelling) -> tuple[dict[str, str], list[str]]:
    """
    Spell a row's lists as the profile does.

    :param raw: The lists, as the cloud spells them.
    :param listing: How the profile spells the lists.
    :return: The lists it keeps, by their folded names, and those deleted here since the export.
    """
    kept: dict[str, str] = {}
    gone: list[str] = []
    for name in raw:
        if (spelled := listing.take(name)) is None:
            gone.append(name)
        else:
            kept[seen_name(spelled)] = spelled
    return kept, gone


def _plan_app(  # pylint: disable=too-many-locals  # one app's every part, read in order
    plan: ImportPlan,
    there: HeldRow,
    *,
    app: int,
    mine: Mine,
    record: Record | None,
    spelling: tuple[_Spelling, _Spelling],
) -> None:
    """
    Work out what an import brings in of one app, into the plan.

    :param plan: The plan so far.
    :param there: The app's row.
    :param app: The app.
    :param mine: What the profile holds.
    :param record: What the last export sent, or ``None``.
    :param spelling: How the profile spells the statuses, then the lists.
    """
    tracking, listing = spelling
    # The export leaves the name of an app no sync fetched empty.
    unnamed = app not in mine.known and not there.values.get("name")
    shown = _app(app, None) if unnamed else _held_app(app, there)
    raw_status, raw_lists = _cells(there)
    was = record.apps.get(app) if record is not None else None
    ours = mine.statuses.get(app)
    ours_lists = {seen_name(name): name for name in mine.lists.get(app, ())}
    if raw_status is None and not raw_lists:
        unknown = record is None and app not in mine.known and ours is None and not ours_lists
        if (record is not None and was is None) or unknown:
            plan.skipped.append(f"{shown}: neither a status nor a list")
            return
    status = tracking.take(raw_status) if raw_status is not None else None
    if raw_status is not None and status is None:
        if was is None or not _same(raw_status, was.status):
            plan.deleted.append(f"{shown}: the status {printable(raw_status)}")
        wanted, both = ours, False
        recorded_status: str | None = raw_status
    else:
        wanted, both = _decide(status, ours, was, recorded=record is not None)
        recorded_status = was.status if both and was is not None else raw_status
    if both:
        plan.kept.append(f"{shown}: {ours or 'none'} here, {status or 'none'} in the cloud")
    if not _same(wanted, ours):
        plan.statuses[app] = wanted
        plan.before[app] = ours
    cloud, gone = _spell_lists(raw_lists, listing)
    sent = {seen_name(name) for name in was.lists} if was is not None else set()
    plan.deleted.extend(
        f"{shown}: the list {printable(raw)}" for raw in gone if seen_name(raw) not in sent
    )
    puts, takes = _decide_lists(cloud, ours_lists, was, recorded=record is not None)
    plan.added.extend((app, name) for name in puts)
    plan.removed.extend((app, name) for name in takes)
    plan.shown[app] = shown
    # As the cloud spells them: the next export compares the copy with the record.
    plan.sent[app] = Sent(recorded_status, frozenset(raw_lists))


def apply_import(
    engine: Engine,
    name: str,
    held: Held,
    *,
    exported_at: str | None,
    now: datetime,
    today: date,
) -> ImportPlan:
    """
    Import from a cloud copy what it holds, planned again under the write lock.

    What the profile holds is read again once the lock is taken, so that a status set since the
    preview counts as a change made here. The changes and the export record are written in one
    transaction: an import that fails changes nothing.

    :param engine: The profile database.
    :param name: The copy's name, as the settings spell it.
    :param held: What the copy holds, as the preview read it.
    :param exported_at: When the export the record keeps began, as the preview read it.
    :param now: The time, in UTC, which a record the import begins keeps.
    :param today: The day the statuses it changes are dated.
    :return: What it did.
    :raise UserDataError: When a status or list to create is empty or holds a control character.
    :raise CloudError: When a column every copy has was renamed, deleted or retyped, or an export
        or import began the record since the preview, which read the copy before it.
    """
    appids = {apps[0] for there in held.rows if len(apps := apps_named(there)) == 1}
    with writing(engine) as connection:
        record = read_record(connection, name)
        if (record.exported_at if record is not None else None) != exported_at:
            # The copy read before that export would undo what it sent.
            message = f"an export or import of the cloud copy {name} ran since the preview"
            raise CloudError(message, advice="import again")
        plan = plan_import(held, read_mine(connection, appids), record)
        for status in plan.creating.statuses:
            statuses.append(connection, status)
        statuses.write(connection, plan.statuses, today)
        custom_lists.write(connection, plan.added, plan.removed, created=plan.creating.lists)
        if record is None:
            start_record(connection, name, plan.names, now)
        else:
            record_names(connection, name, plan.names)
        record_apps(connection, name, plan.sent)
    return plan
