"""
Save, rename and delete the presets a profile keeps, and offer them in a page's menu.

A built-in preset can't be changed, only saved under another name. Two names that differ only in
case or spacing are one preset.
"""

from typing import TYPE_CHECKING, Final, NamedTuple
from urllib.parse import quote, urlencode

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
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
from steam_manager.presets import GridPreset, PresetKind, find_preset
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

__all__ = ["GridState", "grid_state", "preset_menu", "preset_routes"]

_STAYS: Final = "{} comes with steam-manager, so it stays as it is"
"""Why a built-in preset isn't renamed or deleted."""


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

    preset: GridPreset
    """What it keeps."""
    replace: bool = False
    """Whether it is the open preset, which must still exist: *Save*, rather than *Save as*."""
    apply: bool = False
    """Whether the user agreed to replace the preset of that name."""


class _Renaming(_Change):
    """A preset to rename."""

    new: str
    """Its new name."""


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
    """What the preset names that the grid no longer has; empty for nothing."""
    carried: Sequence[str]
    """The address's columns, which Apply carries on with a preset open; none without one."""


def _lines(text: str) -> str:
    """
    Read SQL as a text box sends it: lines end in LF, whatever ended them there.

    :param text: The SQL.
    :return: It with CR LF as LF, stripped.
    """
    return text.replace("\r\n", "\n").strip()


def _address(steamid: int, report: str, name: str | None = None) -> str:
    """
    Write the address of a grid, with a preset open or none.

    :param steamid: The profile's SteamID64.
    :param report: The table or report.
    :param name: The preset, or ``None``.
    :return: The address, the report and the preset encoded whole.
    """
    grid = f"/p/{steamid}/grid/{quote(report, safe='')}"
    return grid if name is None else f"{grid}?{urlencode({'preset': name})}"


def _built_in(report: str, name: str) -> str | None:
    """
    Find the built-in preset a name is, in any case and spacing.

    :param report: The table or report.
    :param name: The name.
    :return: The built-in preset's name, or ``None``.
    """
    seen = seen_name(name)
    return next((found for found in BUILT_IN.get(report, {}) if seen_name(found) == seen), None)


def _new_name(report: str, text: str) -> str:
    """
    Read a name a preset is to take.

    :param report: The table or report.
    :param text: The name typed.
    :return: It without the spaces around it.
    :raise UserDataError: When it is empty, holds a control character, or is a built-in's.
    """
    name = clean_name(text, "preset")
    if (built := _built_in(report, name)) is not None:
        message = f"{built} comes with steam-manager: save it under another name"
        raise UserDataError(message)
    return name


def _found(presets: Mapping[str, GridPreset], name: str, report: str) -> str:
    """
    Find one of the user's presets that must still exist.

    :param presets: The user's presets of the grid.
    :param name: Its name, in any case.
    :param report: The table or report.
    :return: Its name as kept.
    :raise HTTPException: 404, naming the presets there are, when none has that name.
    """
    try:
        return find_preset(presets, name, report=report)[0]
    except UserDataError as error:
        raise HTTPException(404, str(error)) from error


def _store(
    folder: Path, settings: Settings, report: str, presets: Mapping[str, GridPreset]
) -> None:
    """
    Write a grid's presets into the settings, leaving the grid out when it has none.

    :param folder: The profile's folder.
    :param settings: The settings, read under the lock.
    :param report: The table or report.
    :param presets: Its presets, by name.
    """
    every = dict(settings.grid_presets)
    if presets:
        every[report] = frozendict(presets)
    else:
        every.pop(report, None)
    save_settings(folder, settings.model_copy(update={"grid_presets": frozendict(every)}))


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
    names = {column.name for column in columns}
    notes = [
        f"{name} has no column {column!r}, which the preset shows."
        for column in preset.columns
        if column not in names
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
    :return: The state.
    :raise HTTPException: 404, naming the presets there are, when the preset isn't one.
    """
    if preset is None:
        shown = shown_columns(name, columns, asked or settings.columns.get(name))
        return GridState(
            where or "", order or "", shown, None, changed=False, notice="", carried=()
        )
    try:
        found, chosen = find_preset(grid_presets(settings, name), preset, report=name)
    except UserDataError as error:
        raise HTTPException(404, str(error)) from error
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


def preset_menu(
    steamid: int, settings: Settings, report: str, *, opened: str | None, changed: bool
) -> dict[str, object]:
    """
    Gather what a grid's preset menu offers.

    :param steamid: The profile's SteamID64.
    :param settings: The profile's settings.
    :param report: The table or report.
    :param opened: The open preset's name, or ``None``.
    :param changed: Whether the page shows something other than it.
    :return: The template's ``menu``.
    """
    built = BUILT_IN.get(report, {})
    yours = [each for each in grid_presets(settings, report) if each not in built]
    return {
        "kind": PresetKind.GRID,
        "report": report,
        "opened": opened,
        "changed": changed,
        "yours_open": opened is not None and opened not in built,
        "none": _address(steamid, report),
        "built_in": [(each, _address(steamid, report, each)) for each in built],
        "yours": [(each, _address(steamid, report, each)) for each in yours],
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
            name = _new_name(asked.report, asked.name)
            preset = GridPreset(
                where=_lines(check_fragment(asked.preset.where, what="the filter")),
                order=_lines(check_fragment(asked.preset.order, what="the order")),
                columns=tuple(dict.fromkeys(asked.preset.columns)),
            )
        except (UserDataError, QueryError) as error:
            return refused(error)
        with saving:
            # Found under the lock a removal takes it out under, as a settings save finds it.
            profile = served_profile(served, steamid, asked.report)
            settings = read_settings(profile.folder)
            kept = dict(settings.grid_presets.get(asked.report, {}))
            seen = seen_name(name)
            taken = next((each for each in kept if seen_name(each) == seen), None)
            if asked.replace:
                name = _found(kept, name, asked.report)
            elif taken is not None and not asked.apply:
                return JSONResponse({"question": f"Replace the preset {taken}?"})
            kept = {each: value for each, value in kept.items() if seen_name(each) != seen}
            _store(profile.folder, settings, asked.report, {**kept, name: preset})
        return JSONResponse({"go": _address(steamid, asked.report, name)})

    @app.post("/p/{steamid}/presets/rename")
    def rename(steamid: int, asked: _Renaming) -> Response:
        if (built := _built_in(asked.report, asked.name)) is not None:
            return refused(UserDataError(_STAYS.format(built)))
        try:
            new = _new_name(asked.report, asked.new)
        except UserDataError as error:
            return refused(error)
        with saving:
            profile = served_profile(served, steamid, asked.report)
            settings = read_settings(profile.folder)
            kept: Mapping[str, GridPreset] = settings.grid_presets.get(asked.report, {})
            old = _found(kept, asked.name, asked.report)
            seen = seen_name(new)
            taken = next((each for each in kept if seen_name(each) == seen and each != old), None)
            if taken is not None:
                return refused(UserDataError(f"{asked.report} has a preset {taken!r} already"))
            renamed = {(new if each == old else each): value for each, value in kept.items()}
            _store(profile.folder, settings, asked.report, renamed)
        return JSONResponse({"go": _address(steamid, asked.report, new)})

    @app.post("/p/{steamid}/presets/delete")
    def delete(steamid: int, asked: _Change) -> Response:
        if (built := _built_in(asked.report, asked.name)) is not None:
            return refused(UserDataError(_STAYS.format(built)))
        with saving:
            profile = served_profile(served, steamid, asked.report)
            settings = read_settings(profile.folder)
            kept: Mapping[str, GridPreset] = settings.grid_presets.get(asked.report, {})
            old = _found(kept, asked.name, asked.report)
            left = {each: value for each, value in kept.items() if each != old}
            _store(profile.folder, settings, asked.report, left)
        return JSONResponse({"go": _address(steamid, asked.report)})
