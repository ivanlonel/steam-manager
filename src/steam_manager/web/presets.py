"""
Save, rename and delete the presets a profile keeps, and offer them in a page's menu.

A built-in preset can't be changed, only saved under another name. Two names that differ only in
case or spacing are one preset.
"""

from typing import TYPE_CHECKING, Final, NamedTuple
from urllib.parse import quote, urlencode

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.exc import DBAPIError

from steam_manager.browse.grid import (
    BUILT_IN,
    QUERY_SECONDS,
    grid_presets,
    guarded,
    names_alone,
    query_error,
    select_text,
    shown_columns,
)
from steam_manager.browse.sql import QueryError, check_fragment
from steam_manager.organize.common import UserDataError, clean_name, seen_name
from steam_manager.presets import (
    ChartPreset,
    GridPreset,
    PresetKind,
    Ranking,
    find_preset,
    match_columns,
)
from steam_manager.profiles import read_settings, save_settings
from steam_manager.web.common import refused, served_profile

if TYPE_CHECKING:
    import threading
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from fastapi import FastAPI, Response
    from sqlalchemy import Engine

    from steam_manager.browse.grid import GridColumn
    from steam_manager.profiles import Settings
    from steam_manager.web.common import WebProfile

__all__ = [
    "GridState",
    "Opened",
    "asked_preset",
    "grid_state",
    "open_fields",
    "preset_menu",
    "preset_routes",
]

type _Preset = GridPreset | ChartPreset | Ranking
"""A preset of any kind."""

_STAYS: Final = "{} comes with steam-manager, so it stays as it is"
"""Why a built-in preset isn't renamed or deleted."""
_MODELS: Final[Mapping[PresetKind, type[GridPreset | ChartPreset | Ranking]]] = {
    PresetKind.GRID: GridPreset,
    PresetKind.CHART: ChartPreset,
    PresetKind.RANKING: Ranking,
}
"""What each kind keeps."""


class _Change(BaseModel):
    """A change of one preset."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: PresetKind
    """What the preset keeps."""
    report: str
    """The table or report it belongs to."""
    name: str
    """The preset's name, as typed or as the page opened it."""


class _Saving(_Change):
    """A preset to save."""

    preset: dict[str, object]
    """What it keeps, read by its kind."""
    replace: bool = False
    """Whether it is the open preset, which must still exist: *Save*, rather than *Save as*."""
    apply: bool = False
    """Whether the user agreed to replace the preset of that name."""


class _Renaming(_Change):
    """A preset to rename."""

    new: str
    """Its new name."""


class _Deleting(_Change):
    """A preset to delete."""

    apply: bool = False
    """Whether the user agreed to delete it."""


class GridState(NamedTuple):
    """What a grid page shows, from its address and the preset it opens."""

    where: str
    """The filter."""
    order: str
    """The order."""
    shown: list[str]
    """The columns shown, in order."""
    preset: str | None
    """The open preset's name, or ``None``."""
    changed: bool
    """Whether the address asks for something other than the open preset."""
    notice: str
    """What the preset names that the grid lacks, or why it isn't open; empty for nothing."""
    carried: Sequence[str]
    """The address's columns, which Apply carries on with a preset open; none without one."""
    status: int = 200
    """The page's HTTP status: 404 when the preset the address names is gone."""


class Opened(NamedTuple):
    """A page's fields, from its address and the preset it opens."""

    preset: str | None
    """The open preset's name, or ``None``."""
    fields: dict[str, str]
    """Each field, the address's, else the preset's."""
    changed: bool
    """Whether the address asks for something other than the open preset."""
    notice: str = ""
    """Why the preset the address names isn't open, or empty."""


def _lines(text: str) -> str:
    """
    Read SQL as a text box sends it: lines end in LF, whatever ended them there.

    :param text: The SQL.
    :return: It with CR LF as LF, stripped.
    """
    return text.replace("\r\n", "\n").strip()


def _address(steamid: int, kind: PresetKind, report: str, name: str | None = None) -> str:
    """
    Write the address of the page a preset opens on, with it open or none.

    :param steamid: The profile's SteamID64.
    :param kind: What the preset keeps: a grid's, a chart's, or the wishlist's ranking.
    :param report: The table or report.
    :param name: The preset, or ``None``.
    :return: The address, the report and the preset encoded whole.
    """
    pages = {PresetKind.GRID: "grid/", PresetKind.CHART: "chart/", PresetKind.RANKING: ""}
    on = (
        f"/p/{steamid}/{pages[kind]}{quote(report, safe='')}"
        if pages[kind]
        else f"/p/{steamid}/ranking"
    )
    return on if name is None else f"{on}?{urlencode({'preset': name})}"


def _built_in(kind: PresetKind, report: str, name: str) -> str | None:
    """
    Find the built-in preset a name is, in any case and spacing.

    :param kind: What the preset keeps; only a grid's come built in.
    :param report: The table or report.
    :param name: The name.
    :return: The built-in preset's name, or ``None``.
    """
    seen = seen_name(name)
    built = BUILT_IN.get(report, {}) if kind is PresetKind.GRID else {}
    return next((found for found in built if seen_name(found) == seen), None)


def _new_name(kind: PresetKind, report: str, text: str) -> str:
    """
    Read a name a preset is to take.

    :param kind: What the preset keeps.
    :param report: The table or report.
    :param text: The name typed.
    :return: It without the spaces around it.
    :raise UserDataError: When it is empty, holds a control character, or is a built-in's, or the
        preset is a ranking of anything but the wishlist.
    """
    name = clean_name(text, "preset")
    if (built := _built_in(kind, report, name)) is not None:
        message = f"{built} comes with steam-manager: save it under another name"
        raise UserDataError(message)
    if kind is PresetKind.RANKING and report != "v_wishlist":
        message = f"a ranking orders the wishlist: {report} keeps none"
        raise UserDataError(message)
    return name


def _preset(kind: PresetKind, sent: Mapping[str, object]) -> _Preset:
    """
    Read a preset as a page sends it, its SQL checked and its lines ending in LF.

    :param kind: What it keeps.
    :param sent: Its fields.
    :return: The preset.
    :raise UserDataError: When a field is missing or unknown, naming each, but not what was sent.
    :raise steam_manager.browse.sql.QueryError: When its SQL isn't one balanced fragment.
    """
    try:
        preset = _MODELS[kind].model_validate(sent)
    except ValidationError as error:
        failures = error.errors(include_url=False, include_context=False, include_input=False)
        problems = "; ".join(
            f"body.preset.{'.'.join(map(str, failure['loc']))}: {failure['msg']}"
            for failure in failures
        )
        raise UserDataError(problems) from error
    if isinstance(preset, Ranking):
        return preset.model_copy(
            update={"by": _lines(check_fragment(preset.by, what="the order"))}
        )
    update: dict[str, object] = {
        "where": _lines(check_fragment(preset.where, what="the filter")),
        "order": _lines(check_fragment(preset.order, what="the order")),
    }
    if isinstance(preset, GridPreset):
        update["columns"] = tuple(dict.fromkeys(preset.columns))
    return preset.model_copy(update=update)


def _open_preset[P](presets: Mapping[str, P], name: str, report: str) -> tuple[str, P]:
    """
    Find one of the user's presets that a change names.

    :param presets: The presets of the change's kind and report.
    :param name: Its name, in any case.
    :param report: The table or report.
    :return: Its name as kept, and the preset.
    :raise fastapi.HTTPException: 404, naming the presets there are, when none has that name.
    """
    try:
        return find_preset(presets, name, report=report)
    except UserDataError as error:
        raise HTTPException(404, str(error)) from error


def asked_preset[P](
    presets: Mapping[str, P], name: str | None, report: str
) -> tuple[str | None, P | None, str]:
    """
    Find the preset a page's address names.

    :param presets: The presets of the page's kind and report.
    :param name: Its name, in any case, or ``None`` when the address names none.
    :param report: The table or report.
    :return: Its name as kept, and the preset; for one the address doesn't name, or that is gone,
        ``None`` for both, and why.
    """
    if name is None:
        return None, None, ""
    try:
        found, preset = find_preset(presets, name, report=report)
    except UserDataError as error:  # gone meanwhile, as in another tab
        return None, None, str(error)
    return found, preset, ""


def open_fields(
    presets: Mapping[str, BaseModel], report: str, address: Mapping[str, str], keys: Sequence[str]
) -> Opened:
    """
    Read a page's fields from its address, those it leaves out from the preset it opens.

    :param presets: The presets of the page's kind and report.
    :param report: The table or report.
    :param address: The address's query; ``preset`` names the preset to open.
    :param keys: The fields, each named as the address and the preset name it.
    :return: The fields, and the preset; with a preset that is gone, the address's fields alone,
        and why.
    """
    name, preset, notice = asked_preset(presets, address.get("preset"), report)
    if preset is None:
        fields = {key: address.get(key, "") for key in keys}
        return Opened(None, fields, changed=False, notice=notice)
    saved = preset.model_dump()
    fields = {key: address.get(key, saved[key]) for key in keys}
    return Opened(name, fields, any(_lines(fields[key]) != _lines(saved[key]) for key in keys))


def _kept(settings: Settings, kind: PresetKind) -> Mapping[str, Mapping[str, _Preset]]:
    """
    Read the user's presets of one kind.

    :param settings: The profile's settings.
    :param kind: What they keep.
    :return: Them, by report, then by name.
    """
    match kind:
        case PresetKind.GRID:
            return settings.grid_presets
        case PresetKind.CHART:
            return settings.chart_presets
        case PresetKind.RANKING:
            return settings.ranking_presets


def _store(
    folder: Path,
    settings: Settings,
    kind: PresetKind,
    report: str,
    presets: Mapping[str, _Preset],
) -> None:
    """
    Write a report's presets of one kind into the settings, leaving it out when it has none.

    :param folder: The profile's folder.
    :param settings: The settings, read under the lock.
    :param kind: What they keep.
    :param report: The table or report.
    :param presets: Its presets, by name.
    """
    every = dict(_kept(settings, kind))
    if presets:
        every[report] = frozendict(presets)
    else:
        every.pop(report, None)
    save_settings(folder, settings.model_copy(update={f"{kind}_presets": frozendict(every)}))


def _exporting(settings: Settings, asked: _Change, name: str) -> list[str]:
    """
    List the cloud copies that take their apps and columns from a preset.

    :param settings: The settings, read under the lock.
    :param asked: The preset's change, which says what it keeps and of which report.
    :param name: The preset's name.
    :return: The copies' names; none unless it is a preset of the games, which alone has any.
    """
    if (asked.kind, asked.report) != (PresetKind.GRID, "v_games"):
        return []
    seen = seen_name(name)
    return [each for each, copy in settings.cloud_copies.items() if seen_name(copy.preset) == seen]


def _followed(settings: Settings, copies: Sequence[str], new: str) -> Settings:
    """
    Give the cloud copies of a renamed preset its new name.

    :param settings: The settings, read under the lock.
    :param copies: The names of the copies that export it.
    :param new: The preset's new name.
    :return: The settings, to save with the renamed preset.
    """
    renamed = {
        name: copy.model_copy(update={"preset": new}) if name in copies else copy
        for name, copy in settings.cloud_copies.items()
    }
    return settings.model_copy(update={"cloud_copies": frozendict(renamed)})


def _deletion(name: str, copies: Sequence[str]) -> str:
    """
    Ask whether to delete a preset.

    :param name: The preset's name.
    :param copies: The names of the cloud copies that export it.
    :return: The question, which names those copies and says what they need then.
    """
    question = f"Delete the preset {name}?"
    match copies:
        case []:
            return question
        case [copy]:
            return (
                f"{question} The cloud copy {copy} exports it: give it another preset before its "
                "next export."
            )
        case _:
            return (
                f"{question} The cloud copies {', '.join(copies[:-1])} and {copies[-1]} export "
                "it: give them another preset before their next export."
            )


def _gone(engine: Engine, name: str, preset: GridPreset) -> str:
    """
    Tell whether a preset's filter or order names a column the grid no longer has.

    Quoted, such a name would be read as text, which every row matches or sorts alike.

    :param engine: The profile database, opened read-only.
    :param name: The table or report.
    :param preset: The preset.
    :return: SQLite's reason; empty when there is none, or the SQL fails for another reason,
        which the rows then say.
    """
    try:
        sql = f"{select_text(name, columns=(), where=preset.where, order=preset.order)}\nLIMIT 0"
        with (
            engine.connect() as connection,
            guarded(connection, seconds=QUERY_SECONDS),
            names_alone(connection),
        ):
            connection.exec_driver_sql(sql)
    except QueryError:
        return ""
    except DBAPIError as error:
        reason = str(query_error(error, QUERY_SECONDS))
        return reason if reason.startswith("no such column") else ""
    return ""


def _notice(engine: Engine, name: str, columns: Sequence[GridColumn], preset: GridPreset) -> str:
    """
    Say what a preset names that its grid no longer has: a column, or one its SQL names.

    :param engine: The profile database, opened read-only.
    :param name: The table or report.
    :param columns: Its columns.
    :param preset: The preset.
    :return: A sentence for each; empty for none.
    """
    found = match_columns(preset.columns, [column.name for column in columns])
    notes = [
        f"{name} has no column {column!r}, which the preset shows."
        for column, match in zip(preset.columns, found, strict=True)
        if match is None
    ]
    if reason := _gone(engine, name, preset):
        notes.append(f"The preset's filter or order: {reason}.")
    return " ".join(notes)


def grid_state(  # the page's address, and what it reads it against
    engine: Engine,
    settings: Settings,
    name: str,
    columns: Sequence[GridColumn],
    *,
    preset: str | None,
    where: str | None,
    order: str | None,
    asked: Sequence[str] | None,
) -> GridState:
    """
    Work out what a grid page shows: what its address asks for, else what the preset keeps.

    :param engine: The profile database, opened read-only.
    :param settings: The profile's settings.
    :param name: The table or report.
    :param columns: Its columns.
    :param preset: The preset the address opens, or ``None``.
    :param where: The address's filter, or ``None``.
    :param order: The address's order, or ``None``.
    :param asked: The address's columns, or ``None`` for the preset's, else the user's choice.
    :return: The state; with a preset that is gone, what the rest of the address asks for, and why.
    """
    found, chosen, gone = asked_preset(grid_presets(settings, name), preset, name)
    if chosen is None:
        shown = shown_columns(name, columns, asked or settings.columns.get(name))
        return GridState(
            where or "",
            order or "",
            shown,
            None,
            changed=False,
            notice=gone,
            carried=(),
            status=404 if gone else 200,
        )
    state = (
        _lines(chosen.where if where is None else where),
        _lines(chosen.order if order is None else order),
        shown_columns(name, columns, asked or chosen.columns or None),
    )
    saved = (
        _lines(chosen.where),
        _lines(chosen.order),
        shown_columns(name, columns, chosen.columns or None),
    )
    notice = _notice(engine, name, columns, chosen)
    return GridState(*state, found, changed=state != saved, notice=notice, carried=asked or ())


def preset_menu(  # the page, and what it shows
    steamid: int,
    settings: Settings,
    kind: PresetKind,
    report: str,
    *,
    opened: str | None,
    changed: bool,
    savable: bool = True,
) -> dict[str, object]:
    """
    Gather what a page's preset menu offers.

    :param steamid: The profile's SteamID64.
    :param settings: The profile's settings.
    :param kind: What the page's presets keep.
    :param report: The table or report.
    :param opened: The open preset's name, or ``None``.
    :param changed: Whether the page shows something other than it.
    :param savable: Whether the page shows something to save: a chart drawn, a ranking previewed.
    :return: The template's ``menu``.
    """
    built = BUILT_IN.get(report, {}) if kind is PresetKind.GRID else {}
    yours = sorted(_kept(settings, kind).get(report, {}), key=str.casefold)
    return {
        "kind": kind,
        "report": report,
        "opened": opened,
        "changed": changed,
        "savable": savable,
        "yours_open": opened is not None and opened not in built,
        "none": _address(steamid, kind, report),
        "built_in": [(each, _address(steamid, kind, report, each)) for each in built],
        "yours": [
            (each, _address(steamid, kind, report, each)) for each in yours if each not in built
        ],
        "routes": {
            route: f"/p/{steamid}/presets/{route}" for route in ("save", "rename", "delete")
        },
    }


def preset_routes(
    app: FastAPI, *, served: Mapping[int, WebProfile], saving: threading.Lock
) -> None:
    """
    Add the routes that save, rename and delete a profile's presets.

    Each answers the address to open next, as ``go``.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param saving: Held while the profile's settings file is rewritten.
    """

    @app.post("/p/{steamid}/presets/save")
    def save(steamid: int, asked: _Saving) -> Response:
        try:
            name = _new_name(asked.kind, asked.report, asked.name)
            preset = _preset(asked.kind, asked.preset)
        except (UserDataError, QueryError) as error:
            return refused(error)
        with saving:
            # Found under the lock a removal takes it out under, as a settings save finds it.
            profile = served_profile(served, steamid, asked.report)
            settings = read_settings(profile.folder)
            kept = dict(_kept(settings, asked.kind).get(asked.report, {}))
            seen = seen_name(name)
            taken = next((each for each in kept if seen_name(each) == seen), None)
            if asked.replace:
                name = _open_preset(kept, name, asked.report)[0]
            elif taken is not None and not asked.apply:
                return JSONResponse({"question": f"Replace the preset {taken}?"})
            kept = {each: value for each, value in kept.items() if seen_name(each) != seen}
            _store(profile.folder, settings, asked.kind, asked.report, {**kept, name: preset})
        return JSONResponse({"go": _address(steamid, asked.kind, asked.report, name)})

    @app.post("/p/{steamid}/presets/rename")
    def rename(steamid: int, asked: _Renaming) -> Response:
        if (built := _built_in(asked.kind, asked.report, asked.name)) is not None:
            return refused(UserDataError(_STAYS.format(built)))
        try:
            new = _new_name(asked.kind, asked.report, asked.new)
        except UserDataError as error:
            return refused(error)
        with saving:
            profile = served_profile(served, steamid, asked.report)
            settings = read_settings(profile.folder)
            kept = _kept(settings, asked.kind).get(asked.report, {})
            old = _open_preset(kept, asked.name, asked.report)[0]
            seen = seen_name(new)
            taken = next((each for each in kept if seen_name(each) == seen and each != old), None)
            if taken is not None:
                return refused(UserDataError(f"{asked.report} has a preset {taken!r} already"))
            renamed = {(new if each == old else each): value for each, value in kept.items()}
            settings = _followed(settings, _exporting(settings, asked, old), new)
            _store(profile.folder, settings, asked.kind, asked.report, renamed)
        return JSONResponse({"go": _address(steamid, asked.kind, asked.report, new)})

    @app.post("/p/{steamid}/presets/delete")
    def delete(steamid: int, asked: _Deleting) -> Response:
        if (built := _built_in(asked.kind, asked.report, asked.name)) is not None:
            return refused(UserDataError(_STAYS.format(built)))
        with saving:
            profile = served_profile(served, steamid, asked.report)
            settings = read_settings(profile.folder)
            kept = _kept(settings, asked.kind).get(asked.report, {})
            old = _open_preset(kept, asked.name, asked.report)[0]
            if not asked.apply:
                question = _deletion(old, _exporting(settings, asked, old))
                return JSONResponse({"question": question})
            left = {each: value for each, value in kept.items() if each != old}
            _store(profile.folder, settings, asked.kind, asked.report, left)
        return JSONResponse({"go": _address(steamid, asked.kind, asked.report)})
