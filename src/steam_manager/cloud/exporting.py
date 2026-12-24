"""
Plan an export to a cloud copy, and apply the plan.

A plan compares what the profile wants the copy to hold with what the copy holds, and with the
export record, which tells an edit made in the cloud from what the last export sent. The plan is
what runs: the copy isn't read again once the user agreed, and only the cells that change are
sent, so an edit made meanwhile in a cell that doesn't change survives for an import to find.

A run shapes the columns first, then changes, removes and adds rows, as many to a request as the
platform takes, recording each request it takes. Changes go first and removals from the last row
up, so that a platform that knows a row by its place finds each where the preview did; additions
go last, so that a run cut off never holds more rows than the copy will. Only once every row was
written does it drop the options and columns no longer wanted: dropping an option clears it from
the rows still holding it, which an import would read as the user's edit.
"""

# pylint: disable=too-many-lines  # the plan, its words and its run share what they know of a row

import contextlib
import itertools
import math
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy.exc import OperationalError

from steam_manager.cloud.model import (
    LISTS,
    STATUS,
    CellKind,
    Change,
    CloudError,
    Column,
    Names,
    RefusedError,
    Row,
    printable,
)
from steam_manager.cloud.record import (
    Sent,
    drop_record,
    exported,
    finish_record,
    read_record,
    record_apps,
    recording,
    start_record,
)
from steam_manager.cloud.wanted import STORE_PAGE
from steam_manager.db.engine import BUSY, is_busy
from steam_manager.organize.common import NOT_FETCHED, writing
from steam_manager.steam.store import NotAnAppError, appid_from
from steam_manager.sync import QUIET, showing
from steam_manager.transport import FetchError, RequestFailedError

# Lazy: the profiles read cloud.model, so a plain import would go round in a circle.
lazy from steam_manager.profiles import keep_copy, read_settings

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        Awaitable,
        Callable,
        Collection,
        Iterable,
        Mapping,
        Sequence,
    )
    from contextlib import AbstractContextManager
    from datetime import datetime

    from sqlalchemy import Connection

    from steam_manager.cloud.model import Adapter, CloudCopy, Held, HeldRow, Value
    from steam_manager.cloud.record import Record
    from steam_manager.cloud.wanted import Wanted
    from steam_manager.profiles import ProfileFiles
    from steam_manager.sync import Part, Progress

__all__ = [
    "Changing",
    "ExportPlan",
    "ExportReport",
    "Removing",
    "apply_export",
    "apps_named",
    "plan_export",
]

_SHOWN: Final = 10
"""How many rows of each kind a preview or a report names."""
_IN_A_ROW: Final = 10
"""How many requests failing in a row end a run, as a lost token or a full workspace fails all."""
_NAMED: Final = (
    ("status", STATUS, CellKind.CHOICE, "becomes", "goes"),
    ("lists", LISTS, CellKind.NAMES, "become", "go"),
)
"""The columns an import reads, what a preview calls them, and its verbs for a change and loss."""
_RENAME: Final = "rename it: steam-manager tracking rename-status, or steam-manager lists rename"
_NO_NAMES: Final = Names((), ())
_UNLOCKED: Final = contextlib.nullcontext()
"""What the settings are saved under when nothing else saves them meanwhile: no lock."""


class _GoneError(CloudError):
    """The cloud copy was removed, or exported again, while its export ran, which can't go on."""


@dataclass(frozen=True, slots=True)
class Changing:
    """A row an export changes."""

    key: str
    """The row's id in the copy."""
    appid: int
    """Its app."""
    shown: str
    """How a preview names the app, such as ``620 Portal 2``."""
    values: dict[str, Value]
    """The cells that change, settled."""
    cover: str | None
    """The address of its new cover, or ``None`` to leave the one it has."""
    sent: Sent
    """The status and lists it holds once changed."""


@dataclass(frozen=True, slots=True)
class Removing:
    """A row an export removes."""

    key: str
    """The row's id in the copy."""
    shown: str
    """How a preview names it: by the app it names and its name, or its name alone."""


def _noun(count: int, noun: str) -> str:
    """
    Put a noun in the plural unless there is one.

    :param count: How many.
    :param noun: What, in the singular.
    :return: Such as ``row`` or ``rows``.
    """
    return noun if count == 1 else f"{noun}s"


def _count(count: int, noun: str) -> str:
    """
    Count things in words.

    :param count: How many.
    :param noun: What, in the singular.
    :return: Such as ``1 row`` or ``2 rows``.
    """
    return f"{count:,} {_noun(count, noun)}"


def _as_they_should(count: int, *, was: bool = False) -> str:
    """
    Say that rows are as they should be.

    :param count: How many.
    :param was: Whether to say it of the past.
    :return: Such as ``1 row is as it should be``.
    """
    verb = ("was" if was else "is") if count == 1 else ("were" if was else "are")
    return f"{_count(count, 'row')} {verb} as {'it' if count == 1 else 'they'} should be"


def _listed(title: str, items: Sequence[str]) -> list[str]:
    """
    List the first ten of some rows under a title.

    :param title: The title.
    :param items: The rows, as a preview names each.
    :return: The title, the first ten, and how many more.
    """
    more = [f"  ...and {len(items) - _SHOWN:,} more"] if len(items) > _SHOWN else []
    return [title, *(f"  {item}" for item in items[:_SHOWN]), *more]


@dataclass(frozen=True, slots=True)
class ExportPlan:  # pylint: disable=too-many-instance-attributes  # a field per line it tells
    """What an export changes in a cloud copy."""

    cloud: type[Adapter]
    """The platform the copy is on."""
    columns: tuple[Column, ...]
    """The copy's columns once the export ends."""
    names: Names
    """The statuses and lists it offers once the export ends."""
    creating: bool = False
    """Whether it creates what holds the copy's rows, as nothing was exported to it yet."""
    offered: Names = _NO_NAMES
    """What it offers while the rows are written: the names it keeps, then those it drops."""
    reshaping: bool = False
    """Whether the columns, or what they offer, change before the rows are written."""
    add_columns: tuple[Column, ...] = ()
    """The columns it adds."""
    drop_columns: tuple[str, ...] = ()
    """The columns it drops, once every row is written."""
    adding: list[Row] = field(default_factory=list)
    """The rows it adds, settled, in the preset's order."""
    changing: list[Changing] = field(default_factory=list)
    """The rows it changes."""
    removing: list[Removing] = field(default_factory=list)
    """The rows it removes."""
    kept: dict[int, Sent] = field(default_factory=dict)
    """The apps whose rows are as they should be, with the status and lists those hold."""
    cut: int = 0
    """How many names it leaves out, past those a cell takes."""
    edits: list[str] = field(default_factory=list)
    """Each edit made in the cloud that it overwrites, no import having brought it in."""
    unknown: list[str] = field(default_factory=list)
    """Each row it removes that names no app steam-manager knows."""
    made: list[str] = field(default_factory=list)
    """Each name it drops that was made in the cloud, such as ``the status wish``."""
    missing: list[str] = field(default_factory=list)
    """The columns the preset names and the report lacks."""
    record: Record | None = None
    """The export record the plan read, which the export checks is still the same."""

    @property
    def unchanged(self) -> int:
        """How many rows are as they should be."""
        return len(self.kept)

    @property
    def dropping(self) -> bool:
        """Whether it drops columns or names once every row is written."""
        return bool(self.drop_columns) or self.offered != self.names

    @property
    def nothing(self) -> bool:
        """Whether it changes nothing in the copy, which then gets no write."""
        return not (
            self.creating
            or self.reshaping
            or self.dropping
            or self.adding
            or self.changing
            or self.removing
        )

    @property
    def writes(self) -> int:
        """How many requests change the copy."""
        rows = sum(
            math.ceil(len(each) / self.cloud.batch)
            for each in (self.changing, self.removing, self.adding)
        )
        return rows + (self.creating or self.reshaping) + self.dropping

    def _notes(self) -> list[str]:
        """
        Tell what the copy leaves out.

        :return: The names past those a cell takes, and the columns the report lacks.
        """
        notes: list[str] = []
        if self.cut:
            are = "is" if self.cut == 1 else "are"
            most = self.cloud.most_names
            notes.append(
                f"{_count(self.cut, 'name')} past the {most} a cell takes {are} left out."
            )
        if self.missing:
            notes.append(
                f"The games' report has no column {', '.join(self.missing)}, which the preset "
                "names: it is left out."
            )
        return notes

    def _shape_lines(self) -> list[str]:
        """
        Tell what the export does to the copy's columns.

        :return: That it creates what holds the copy, or the columns it adds and removes, and the
            names made in the cloud that it drops.
        """
        lines: list[str] = []
        if self.creating:
            lines.append(self.cloud.creates.format(columns=len(self.columns)))
        if self.add_columns:
            added = ", ".join(column.name for column in self.add_columns)
            lines.append(f"It adds the {_noun(len(self.add_columns), 'column')} {added}.")
        if self.drop_columns:
            removes = (
                f"It removes the {_noun(len(self.drop_columns), 'column')} "
                f"{', '.join(self.drop_columns)}."
            )
            lines.append(" ".join(filter(None, (removes, self.cloud.on_dropping))))
        if self.made:
            lines.append(
                "It drops what was made in the cloud copy and never imported: "
                f"{', '.join(self.made)}."
            )
        return lines

    def _row_lines(self) -> list[str]:
        """
        Tell what the export does to the rows.

        :return: The first ten rows it adds, changes and removes, the edits it overwrites, the
            rows naming no app steam-manager knows, how many stay as they are, and whether the
            copy ends empty.
        """
        changed = [
            f"{each.shown}: {', '.join([*each.values, *(['cover'] if each.cover else [])])}"
            for each in self.changing
        ]
        lines: list[str] = []
        for verb, named in (
            ("adds", [_app(row.appid, row.values["name"]) for row in self.adding]),
            ("changes", changed),
            ("removes", [each.shown for each in self.removing]),
        ):
            if named:
                lines += _listed(f"It {verb} {_count(len(named), 'row')}:", named)
        if self.edits:
            edits = _count(len(self.edits), "edit")
            lines += _listed(
                f"It overwrites {edits} made in the cloud copy that no import brought in:",
                self.edits,
            )
        if self.unknown:
            title = (
                f"{len(self.unknown):,} of the rows it removes name no app steam-manager knows, "
                "such as rows added in the cloud copy and never imported:"
            )
            lines += _listed(title, self.unknown)
        if self.kept:
            lines.append(f"{_as_they_should(len(self.kept))}.")
        if not (self.kept or self.changing or self.adding):
            lines.append("The preset's filter keeps no app: this empties the copy.")
        return lines

    def lines(self) -> list[str]:
        """
        Tell the preview, for the user to agree to.

        :return: What it does to the copy's columns and to its rows, what it leaves out, what the
            platform says of adding rows when it adds some, and how long a long run takes; or that
            nothing changes.
        """
        if self.nothing:
            return [f"Nothing changes: {_as_they_should(len(self.kept))}.", *self._notes()]
        lines = [*self._shape_lines(), *self._row_lines(), *self._notes()]
        if self.adding and self.cloud.on_adding:
            lines.append(self.cloud.on_adding)
        if self.writes > (per_minute := self.cloud.per_minute):
            minutes = math.ceil(self.writes / per_minute)
            lines.append(
                f"It takes about {minutes} minutes, at about {per_minute} writes a minute."
            )
        return lines


def apps_named(row: HeldRow) -> tuple[int, ...]:
    """
    Tell which apps a row of a copy names, by its appid and by its store page's address.

    :param row: The row.
    :return: The apps, its appid's first, each once; none when it names none.
    """
    found: list[int] = []
    for value in (row.values.get("appid"), row.values.get(STORE_PAGE)):
        # Notion gives a number as JSON does, so 620 can come as 620.0.
        text = f"{value:.0f}" if isinstance(value, float) and value.is_integer() else str(value)
        with contextlib.suppress(NotAnAppError):
            found.append(appid_from(text))
    return tuple(dict.fromkeys(found))


def _app(appid: int, name: Value) -> str:
    """
    Name an app as the profile has it.

    :param appid: The app.
    :param name: Its name, or ``None`` when no sync fetched it.
    :return: Such as ``620 Portal 2``.
    """
    return f"{appid} {name or NOT_FETCHED}"


def _held_app(app: int | None, there: HeldRow, *, fetched: bool = True) -> str:
    """
    Name a row as the copy has it, printably.

    :param app: The app it names, or ``None``.
    :param there: The row.
    :param fetched: Whether a sync fetched the app: an export leaves the name of one that none
        did empty.
    :return: Its app and its name, or its name alone.
    """
    name = there.values.get("name")
    nameless = "(no name)" if fetched else NOT_FETCHED
    shown = printable(name) if isinstance(name, str) and name else nameless
    return shown if app is None else f"{app} {shown}"


def _blank(kind: CellKind) -> Value:
    """
    Tell what a cell holding nothing gives back.

    :param kind: What its column holds.
    :return: No for a flag, no names, or ``None``.
    """
    if kind is CellKind.FLAG:
        return False
    return () if kind is CellKind.NAMES else None


def _said(value: Value) -> str:
    """
    Write a status or some lists for a preview, printably.

    :param value: The status, the lists, or ``None``.
    :return: The names, joined, or ``none``.
    """
    names = value if isinstance(value, tuple) else (value,)
    return ", ".join(printable(name) for name in names if isinstance(name, str)) or "none"


def _sent(values: Mapping[str, Value]) -> Sent:
    """
    Read the status and lists a row holds.

    :param values: The row's values, settled.
    :return: Them, as the export record keeps them.
    """
    status = values[STATUS]
    lists = cast("tuple[str, ...]", values[LISTS])
    return Sent(status if isinstance(status, str) else None, frozenset(lists))


def _edits(
    cloud: type[Adapter], shown: str, sent: Sent | None, there: HeldRow, row: Row | None
) -> list[str]:
    """
    Tell the edits made in the cloud to a row's status and lists that an export overwrites.

    :param cloud: The platform the copy is on.
    :param shown: How the preview names the row.
    :param sent: What the last export sent of its app, or ``None`` when it sent nothing of
        it: whatever the row holds then counts as an edit.
    :param there: The row.
    :param row: What the export writes in it, settled, or ``None`` when it removes it.
    :return: A line for each.
    """
    lines: list[str] = []
    for word, column, kind, becomes, goes in _NAMED:
        there_now = there.values.get(column, _blank(kind))
        if sent is not None:
            before: Value = sent.status if kind is CellKind.CHOICE else tuple(sent.lists)
            if cloud.same(kind, before, there_now):
                continue
        if row is None:
            if there_now:
                lines.append(f"{shown}: {word} {_said(there_now)} {goes} with the row")
        elif not cloud.same(kind, row.values[column], there_now):
            lines.append(
                f"{shown}: {word} {_said(there_now)} {becomes} {_said(row.values[column])}"
            )
    return lines


def _refuse_names(cloud: type[Adapter], names: Names) -> None:
    """
    Refuse statuses and lists a platform would refuse, or an import take for one.

    :param cloud: The platform the copy is on.
    :param names: The statuses and lists.
    :raise CloudError: When there are more of either than a column offers there, or a name holds
        a comma, or two differ only in case; the message names them.
    """
    kinds = (("status", "statuses", names.statuses), ("list", "lists", names.lists))
    for _, plural, named in kinds:
        if cloud.most_options is not None and len(named) > cloud.most_options:
            message = (
                f"{cloud.title} offers at most {cloud.most_options:,} names in a column, and "
                f"there are {len(named):,} {plural}"
            )
            raise CloudError(message)
    commas = [f"the {word} {name!r}" for word, _, named in kinds for name in named if "," in name]
    if commas:
        holds = "holds" if len(commas) == 1 else "hold"
        message = f"a name can't hold a comma, which {' and '.join(commas)} {holds}"
        raise CloudError(message, advice=_RENAME)
    for _, plural, named in kinds:
        apart: dict[str, list[str]] = {}
        for name in named:
            apart.setdefault(name.casefold(), []).append(name)
        if alike := [" and ".join(map(repr, same)) for same in apart.values() if len(same) > 1]:
            message = (
                f"the {plural} {'; '.join(alike)} differ only in case, which an import can't "
                "tell apart"
            )
            raise CloudError(message, advice=_RENAME)


def _columns(
    columns: Sequence[Column], held: Held, managed: Collection[str]
) -> tuple[tuple[Column, ...], tuple[str, ...]]:
    """
    Work out the columns an export adds and drops.

    :param columns: The columns the copy should have.
    :param held: What it holds.
    :param managed: The columns the last export wrote.
    :return: The columns to add, and the names of those to drop, which are there.
    :raise CloudError: When a column steam-manager wrote, and still writes, is missing or holds
        another type; or when one it would add is there already, the user's own.
    """
    kinds = {column.name: column.kind for column in columns}
    changed = [
        f"{name} is missing"
        if name not in held.columns
        else f"{name} isn't a {kinds[name]} column any more"
        for name in managed
        if name in kinds and not held.holds(Column(name, kinds[name]))
    ]
    if changed:
        message = (
            f"the columns steam-manager writes changed in the cloud copy: {'; '.join(changed)}"
        )
        raise CloudError(message, advice="rename or retype them there as they were")
    if own := [
        column.name
        for column in columns
        if column.name not in managed and column.name in held.columns
    ]:
        message = (
            "the cloud copy already has columns of its own named like those the export adds: "
            f"{', '.join(own)}"
        )
        advice = "rename them in the cloud copy, or take them out of the preset"
        raise CloudError(message, advice=advice)
    return (
        tuple(column for column in columns if column.name not in managed),
        tuple(name for name in managed if name not in kinds and name in held.columns),
    )


def _fold(cloud: type[Adapter], name: str) -> str:
    """
    Fold a name as a platform tells names apart.

    :param cloud: The platform.
    :param name: The name.
    :return: It, in no case when the platform takes a name in other capitals for the same.
    """
    return name.casefold() if cloud.folds else name


def _folded(cloud: type[Adapter], names: Names) -> list[list[str]]:
    """
    Fold the statuses and lists as a platform tells them apart.

    :param cloud: The platform.
    :param names: The statuses and lists.
    :return: Each, in order, folded.
    """
    return [[_fold(cloud, name) for name in named] for named in names]


def _match(
    cloud: type[Adapter],
    held: Iterable[HeldRow],
    wanted: Collection[int],
    *,
    known: Collection[int],
    sent: Mapping[int, Sent],
) -> tuple[dict[int, HeldRow], list[Removing], list[str], list[str]]:
    """
    Find each wanted app's row: the oldest that names it first, by its appid, then its link.

    :param cloud: The platform the copy is on.
    :param held: The copy's rows, the oldest first.
    :param wanted: The apps it should hold.
    :param known: The apps steam-manager knows.
    :param sent: What the last export sent of each app.
    :return: Each wanted app's row; the rows to remove; the edits these hold; and how the preview
        names those that name no app steam-manager knows.
    """
    taken: dict[int, HeldRow] = {}
    removing: list[Removing] = []
    edits: list[str] = []
    unknown: list[str] = []
    for there in held:
        apps = apps_named(there)
        app = apps[0] if apps else None
        if app is not None and app in wanted and app not in taken:
            taken[app] = there
            continue
        shown = _held_app(app, there)
        removing.append(Removing(there.key, shown))
        if app is None or app not in known:
            unknown.append(shown)
        else:
            edits += _edits(cloud, shown, sent.get(app), there, None)
    return taken, removing, edits, unknown


def _compare(
    cloud: type[Adapter],
    rows: Mapping[int, Row],
    taken: Mapping[int, HeldRow],
    kinds: Mapping[str, CellKind],
    sent: Mapping[int, Sent],
) -> tuple[list[Row], list[Changing], dict[int, Sent], list[str]]:
    """
    Compare each wanted row with the copy's row of its app.

    :param cloud: The platform the copy is on.
    :param rows: The wanted rows, settled.
    :param taken: Each app's row in the copy.
    :param kinds: What each column holds; one the copy lacks holds blanks.
    :param sent: What the last export sent of each app.
    :return: The rows to add, those to change, the status and lists of those that stay as they
        are, and the edits made in the cloud that the changes overwrite.
    """
    adding: list[Row] = []
    changing: list[Changing] = []
    kept: dict[int, Sent] = {}
    edits: list[str] = []
    for appid, row in rows.items():
        if (there := taken.get(appid)) is None:
            adding.append(row)
            continue
        shown = _app(appid, row.values["name"])
        edits += _edits(cloud, shown, sent.get(appid), there, row)
        values = {
            name: value
            for name, value in row.values.items()
            if not cloud.same(kinds[name], value, there.values.get(name, _blank(kinds[name])))
        }
        cover = row.cover if row.cover not in {None, there.cover} else None
        if values or cover:
            changing.append(Changing(there.key, appid, shown, values, cover, _sent(row.values)))
        else:
            kept[appid] = _sent(row.values)
    return adding, changing, kept, edits


def _offered(
    cloud: type[Adapter], held: Names, wanted: Names, recorded: Names
) -> tuple[Names, list[str]]:
    """
    Work out the names to offer while the rows are written, and those made in the cloud.

    :param cloud: The platform the copy is on.
    :param held: What the copy offers.
    :param wanted: What it should offer.
    :param recorded: What the last export sent.
    :return: The wanted names, then those to drop once every row is written; and how the preview
        names those to drop that no export sent.
    """
    wants, sent = ([set(each) for each in _folded(cloud, names)] for names in (wanted, recorded))
    gone = [
        [name for name in there if _fold(cloud, name) not in want]
        for there, want in zip(held, wants, strict=True)
    ]
    made = [
        f"the {word} {printable(name)}"
        for word, dropped, was in zip(("status", "list"), gone, sent, strict=True)
        for name in dropped
        if _fold(cloud, name) not in was
    ]
    return Names(*(want + tuple(drop) for want, drop in zip(wanted, gone, strict=True))), made


def plan_export(  # pylint: disable=too-many-locals  # each part of the plan, as it goes in
    cloud: type[Adapter],
    wanted: Wanted,
    held: Held | None,
    *,
    managed: Collection[str],
    record: Record | None,
    known: Collection[int],
) -> ExportPlan:
    """
    Work out what an export changes in a cloud copy.

    :param cloud: The platform the copy is on.
    :param wanted: What the copy should hold.
    :param held: What it holds, or ``None`` before its first export, which creates it.
    :param managed: The columns the last export wrote, which steam-manager alone writes.
    :param record: What the last export sent, or ``None`` when there was none here, as on
        another computer.
    :param known: The apps steam-manager knows; a row that names none of them is told before it
        goes.
    :return: The plan.
    :raise CloudError: When the platform would refuse a status or list, or an import couldn't tell
        two apart, or a column steam-manager writes changed there, or one it would add is the
        user's own: the message names each.
    """
    _refuse_names(cloud, wanted.names)
    kinds = {column.name: column.kind for column in wanted.columns}
    rows = {
        appid: Row(
            appid,
            {name: cloud.settle(kind, row.values[name]) for name, kind in kinds.items()},
            row.cover if cloud.covers else None,
        )
        for appid, row in wanted.rows.items()
    }
    most = cloud.most_names
    cut = sum(
        max(0, len(cast("tuple[str, ...]", row.values[name])) - most)
        for row in wanted.rows.values()
        for name, kind in kinds.items()
        if kind is CellKind.NAMES and most is not None
    )
    plan = partial(
        ExportPlan,
        cloud,
        wanted.columns,
        wanted.names,
        cut=cut,
        missing=list(wanted.missing),
        record=record,
    )
    if held is None:
        return plan(creating=True, offered=wanted.names, adding=list(rows.values()))
    add_columns, drop_columns = _columns(wanted.columns, held, managed)
    sent = record.apps if record is not None else {}
    taken, removing, gone_edits, unknown = _match(cloud, held.rows, rows, known=known, sent=sent)
    adding, changing, kept, edits = _compare(cloud, rows, taken, kinds, sent)
    offered, made = _offered(
        cloud, held.names, wanted.names, record.names if record else _NO_NAMES
    )
    return plan(
        offered=offered,
        reshaping=bool(add_columns) or _folded(cloud, offered) != _folded(cloud, held.names),
        add_columns=add_columns,
        drop_columns=drop_columns,
        adding=adding,
        changing=changing,
        removing=removing,
        kept=kept,
        edits=gone_edits + edits,
        unknown=unknown,
        made=made,
    )


@dataclass
class ExportReport:  # pylint: disable=too-many-instance-attributes  # a field per line it reports
    """What an export did."""

    unchanged: int
    """How many rows were as they should be."""
    cut: int
    """How many names it left out, past those a cell takes."""
    most_names: int | None
    """The most names a cell takes on the platform, or ``None`` for no limit."""
    done: Counter[str] = field(default_factory=Counter)
    """How many rows the platform ``added``, ``changed`` and ``removed``."""
    failed: list[str] = field(default_factory=list)
    """Each row that failed, with why, such as ``620 Portal 2 (Notion refused it: ...)``."""
    stopped: list[str] = field(default_factory=list)
    """Why the run ended before the end, if it did."""
    advice: str = ""
    """What the command line can do about it, or nothing."""
    again: bool = True
    """Whether exporting again sends the rest, when the run ended before the end."""

    @property
    def complete(self) -> bool:
        """Whether every row was written, and what is no longer wanted dropped."""
        return not (self.failed or self.stopped)

    def lines(self) -> list[str]:
        """
        Tell what became of the rows.

        :return: How many rows were added, changed and removed, how many were as they should be,
            what was left out, the first ten that failed and why the run stopped, a line each
            that isn't none; and that exporting again sends the rest, when it does.
        """
        done = [
            f"{verb} {_count(count, 'row')}"
            for verb in ("added", "changed", "removed")
            if (count := self.done[verb])
        ]
        lines = [f"{', '.join(done).capitalize()}."] if done else []
        if self.unchanged:
            lines.append(f"{_as_they_should(self.unchanged, was=True)}.")
        if self.cut:
            were = "was" if self.cut == 1 else "were"
            lines.append(
                f"{_count(self.cut, 'name')} past the {self.most_names} a cell takes {were} "
                "left out."
            )
        if self.failed:
            more = len(self.failed) - _SHOWN
            named = ", ".join(self.failed[:_SHOWN]) + (f" and {more:,} more" if more > 0 else "")
            lines.append(f"{_count(len(self.failed), 'row')} failed: {named}.")
        lines += [
            f"The export stopped: {why}{'' if why.endswith('.') else '.'}" for why in self.stopped
        ]
        if self.again and not self.complete:
            lines.append("Export again to send the rest.")
        return lines or ["Nothing changed."]


def _stop(report: ExportReport, error: Exception) -> None:
    """
    End a run on an error that would fail every request.

    :param report: The run's report, which tells why.
    :param error: The error.
    """
    report.stopped.append(str(error))
    report.again = not isinstance(error, _GoneError)
    if isinstance(error, CloudError):
        report.advice = error.advice


class _Run:
    """An export under way, which knows its copy by the export record that it began."""

    def __init__(
        self,
        profile: ProfileFiles,
        name: str,
        *,
        progress: Progress,
        saving: AbstractContextManager[object],
    ) -> None:
        """
        Hold what the steps of the run share.

        :param profile: The profile.
        :param name: The copy's name, as the settings spell it.
        :param progress: Shows each wait for the database.
        :param saving: Held while the settings are read and saved.
        """
        self._profile = profile
        self._progress = progress
        self._saving = saving
        self._began = ""
        self.name = name
        """The copy's name, which another terminal can change while the run goes on."""
        self.table = ""
        """The id of what holds the copy's rows; empty until a first export creates it."""

    async def begin(self, plan: ExportPlan, copy: CloudCopy, now: datetime) -> None:
        """
        Start the run's record, if the copy and its record still are what the preview read.

        Both are compared under the write lock, so of two runs that agree only the first goes on.

        :param plan: The plan, with the record it read.
        :param copy: The copy, as the plan read it in the settings.
        :param now: The time, in UTC.
        :raise CloudError: When either changed: nothing was sent.
        """
        async with recording(self._profile.engine, progress=self._progress) as connection:
            there = read_settings(self._profile.folder).cloud_copies.get(self.name)
            # ponytail: the record's time has whole seconds, so two runs would pass within the one
            # the last export began in; a preview takes longer. A counter would tell them apart.
            if (there, read_record(connection, self.name)) != (copy, plan.record):
                message = (
                    f"the cloud copy {self.name} was changed, exported or imported since the "
                    "preview"
                )
                raise CloudError(message, advice="export again")
            start_record(connection, self.name, plan.names, now)
            record_apps(connection, self.name, plan.kept)
            self._began = exported(connection)[self.name]
        self.table = copy.table

    def _find(self, began: Mapping[str, str]) -> CloudCopy:
        """
        Find the run's copy in the settings, by the name it has now.

        :param began: When the last export to each copy began, as the export record says.
        :return: The copy.
        :raise CloudError: When it was removed, or another export of it began.
        """
        copies = read_settings(self._profile.folder).cloud_copies
        mine = [
            name
            for name, copy in copies.items()
            # The table tells it from another copy whose export began in the same second.
            if copy.table == self.table and began.get(name) == self._began
        ]
        if not mine:
            message = (
                f"the cloud copy {self.name} was removed or exported again while the export ran"
            )
            raise _GoneError(message)
        if self.name not in mine:
            self.name = mine[0]
        return copies[self.name]

    @contextlib.asynccontextmanager
    async def recording(self) -> AsyncGenerator[Connection]:
        """
        Change the run's record in one transaction, sure that the copy is still the run's.

        :yield: The connection, inside the transaction, :attr:`name` being the copy's name now: a
            rename or a removal waits for the transaction to end.
        :raise CloudError: When the copy was removed, or another export of it began.
        :raise sqlalchemy.exc.OperationalError: When another program writes for too long.
        """
        async with recording(self._profile.engine, progress=self._progress) as connection:
            self._find(exported(connection))
            yield connection

    def keep(self, **changed: Any) -> None:  # noqa: ANN401  # its fields
        r"""
        Change the copy in the settings, read again, as the user may have changed others meanwhile.

        :param \*\*changed: The fields that change.
        :raise CloudError: When the copy was removed, or another export of it began.
        """
        with self._profile.engine.connect() as connection:
            began = exported(connection)
        with self._saving:
            copy = self._find(began)
            if (changing := copy.model_copy(update=changed)) != copy:
                keep_copy(self._profile.folder, self.name, changing)
        self.table = changed.get("table", self.table)

    def forget(self) -> None:
        """
        Drop the record of a first export that sent nothing: nothing was exported to its copy.

        A record the database's other writer keeps from going stays, as it does after a crash.
        """
        with (
            contextlib.suppress(OperationalError, _GoneError),
            writing(self._profile.engine) as connection,
        ):
            self._find(exported(connection))
            drop_record(connection, self.name)


async def _shape(run: _Run, cloud: Adapter, plan: ExportPlan, copy: CloudCopy) -> None:
    """
    Create what holds a copy's rows, or give it the columns and names its rows need.

    What steam-manager made is in the settings as soon as the platform answers, so that an export
    cut off afterwards goes on in the same place, and doesn't take a column it added for the
    user's. When the answer to a change of the columns is lost, the copy tells which were added.

    :param run: The run.
    :param cloud: The platform.
    :param plan: The plan.
    :param copy: The copy, as the run began.
    :raise CloudError: When the platform refuses, or the copy was removed or exported again.
    :raise steam_manager.transport.FetchError: When a request failed.
    """
    if plan.creating:
        table = await cloud.create(copy.target, run.name, plan.columns, plan.names)
        run.keep(table=table, columns=tuple(column.name for column in plan.columns))
    elif plan.reshaping:
        added = [column.name for column in plan.add_columns]
        try:
            await cloud.shape(copy.table, add=plan.add_columns, names=plan.offered)
        except FetchError:
            there: Collection[str] = ()
            if added:
                with contextlib.suppress(CloudError, FetchError):
                    there = (await cloud.schema(copy.table)).columns
            run.keep(columns=(*copy.columns, *(column for column in added if column in there)))
            raise
        run.keep(columns=(*copy.columns, *added))


async def _write_rows(
    run: _Run, cloud: Adapter, plan: ExportPlan, *, report: ExportReport, part: Part
) -> bool:
    """
    Change, remove and add the rows, in that order and in batches, recording each batch taken.

    :param run: The run.
    :param cloud: The platform.
    :param plan: The plan.
    :param report: The report, which gains each row's outcome.
    :param part: The run's part, advanced by each request.
    :return: Whether every row was written.
    :raise CloudError: When the platform refuses what every request would get, or the copy was
        removed or exported again.
    :raise steam_manager.transport.FetchError: When the platform stopped answering.
    """
    sends: list[tuple[str, list[str], Callable[[], Awaitable[None]], dict[int, Sent]]] = [
        (
            "changed",
            [each.shown for each in chunk],
            partial(
                cloud.change_rows,
                run.table,
                [Change(each.key, each.values, each.cover) for each in chunk],
                plan.columns,
            ),
            {each.appid: each.sent for each in chunk},
        )
        for chunk in itertools.batched(plan.changing, plan.cloud.batch, strict=False)
    ]
    # From the last row up: a platform that knows a row by its place keeps those above it.
    sends += [
        (
            "removed",
            [each.shown for each in chunk],
            partial(cloud.remove_rows, run.table, [each.key for each in chunk]),
            {},
        )
        for chunk in itertools.batched(reversed(plan.removing), plan.cloud.batch, strict=False)
    ]
    sends += [
        (
            "added",
            [_app(row.appid, row.values["name"]) for row in chunk],
            partial(cloud.add_rows, run.table, chunk, plan.columns),
            {row.appid: _sent(row.values) for row in chunk},
        )
        for chunk in itertools.batched(plan.adding, plan.cloud.batch, strict=False)
    ]
    in_a_row = 0
    for verb, shown, send, sent in sends:
        try:
            await send()
        except (RefusedError, RequestFailedError) as error:
            # These rows' alone: the others may still go.
            report.failed += [f"{each} ({error})" for each in shown]
            in_a_row += 1
            if in_a_row == _IN_A_ROW:
                report.stopped.append(
                    f"{in_a_row} requests failed in a row, the last with: {error}"
                )
                return False
            continue
        finally:
            part.advance(1)
        in_a_row = 0
        report.done[verb] += len(shown)
        async with run.recording() as connection:
            record_apps(connection, run.name, sent)
    return not report.failed


async def apply_export(
    profile: ProfileFiles,
    cloud: Adapter,
    name: str,
    plan: ExportPlan,
    *,
    copy: CloudCopy,
    now: Callable[[], datetime],
    progress: Progress,
    saving: AbstractContextManager[object] = _UNLOCKED,
) -> ExportReport:
    """
    Apply an export's plan to its cloud copy, and record what the platform took.

    A request the platform refuses, or that fails, fails its rows and doesn't stop the others; ten
    in a row do, as do a refusal that every request would get, such as the token's or the block
    limit's, a host that stopped answering, and a program that writes the database for too long.
    What is no longer wanted is dropped only when every row was written. A copy renamed meanwhile,
    as in another terminal, is still the export's; one removed or exported again ends it.

    :param profile: The profile.
    :param cloud: The platform, asked with the user's credentials.
    :param name: The copy's name, as the settings spell it.
    :param plan: The plan the user agreed to.
    :param copy: The copy, as the plan read it in the settings.
    :param now: Tells the time, in UTC.
    :param progress: Shows the run as a part named ``export``, unless there is nothing to send, and
        each wait for the database.
    :param saving: Held while the settings are read and saved, and never while the platform is
        asked.
    :return: What it did.
    :raise CloudError: When the copy was changed, exported or imported since the plan read it.
    :raise steam_manager.profiles.SettingsError: When the settings can't be read or saved.
    """
    report = ExportReport(plan.unchanged, plan.cut, plan.cloud.most_names)
    run = _Run(profile, name, progress=progress, saving=saving)
    await run.begin(plan, copy, now())
    with showing(QUIET if plan.nothing else progress, "export", plan.writes) as part:
        try:
            try:
                await _shape(run, cloud, plan, copy)
            except BaseException:  # a stop included
                if plan.record is None:
                    run.forget()
                raise
            part.advance(plan.creating or plan.reshaping)
            if not await _write_rows(run, cloud, plan, report=report, part=part):
                return report
            if plan.dropping:
                await cloud.shape(run.table, drop=plan.drop_columns, names=plan.names)
                part.advance(1)
            run.keep(columns=tuple(column.name for column in plan.columns))
            appids = [
                *plan.kept,
                *(each.appid for each in plan.changing),
                *(row.appid for row in plan.adding),
            ]
            async with run.recording() as connection:
                finish_record(connection, run.name, plan.names, appids)
        except (CloudError, FetchError) as error:
            _stop(report, error)
        except OperationalError as error:
            if not is_busy(error):
                raise
            report.stopped.append(BUSY)
    return report
