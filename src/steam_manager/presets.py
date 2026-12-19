"""Presets: a grid's filter, sort and columns, a chart, or a ranking, kept under a name."""

from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from steam_manager.organize.common import UserDataError, seen_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = ["ChartPreset", "GridPreset", "PresetKind", "Ranking", "find_preset", "match_columns"]


class PresetKind(StrEnum):
    """What a preset keeps, which is also where a profile's settings keep it."""

    GRID = "grid"
    """A grid's filter, sort and columns, in ``grid_presets``."""
    CHART = "chart"
    """A chart, in ``chart_presets``."""
    RANKING = "ranking"
    """A ranking of the wishlist, in ``ranking_presets`` under ``v_wishlist``."""


class GridPreset(BaseModel):
    """A grid as its address asks for it: the filter, the sort and the columns."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    where: str = ""
    """The SQL filter; empty for none."""
    order: str = ""
    """The SQL ORDER BY, without the keywords; empty for the report's own."""
    columns: tuple[str, ...] = ()
    """The columns shown, in order; none for the grid's defaults."""


class ChartPreset(BaseModel):
    """A chart as its address asks for it, each field as the address holds it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    where: str = ""
    """The SQL filter; empty for none."""
    order: str = ""
    """The SQL ORDER BY of the grid it came from, without the keywords."""
    kind: str = ""
    """What it draws, such as ``bar``."""
    x: str = ""
    """The column charted across."""
    y: str = ""
    """The column measured, or the points' up; empty for none."""
    measure: str = ""
    """What a bar or a period measures, such as ``count``."""
    bins: str = ""
    """How many bins a histogram has, about."""
    by: str = ""
    """How a line chart groups its dates, such as ``year``."""


class Ranking(BaseModel):
    """How a profile ranks its wishlist: the sort, and the ranks whose apps stay."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    by: str
    """The SQL ORDER BY over the wishlist's report, such as ``wilson_score DESC``."""
    keep: str = ""
    """The ranks whose apps stay where they are, such as ``1-20,101-150``; empty for none."""


def match_columns(asked: Sequence[str], columns: Iterable[str]) -> list[str | None]:
    """
    Find the columns some names ask for, in any case, as SQLite finds a column.

    :param asked: The names, such as a preset's columns.
    :param columns: The table's columns.
    :return: For each name, the column as the table spells it, or ``None`` when it has none.
    """
    # Bytes fold ASCII letters alone, as SQLite does: its "É" isn't "é".
    spelled = {column.encode().lower(): column for column in columns}
    return [spelled.get(name.encode().lower()) for name in asked]


def find_preset[P](
    presets: Mapping[str, P], name: str, *, report: str, what: str = "preset"
) -> tuple[str, P]:
    """
    Find a preset by its name, in any case and spacing.

    :param presets: A grid's presets, by name.
    :param name: The name asked for.
    :param report: The grid, as the refusal names it.
    :param what: What the refusal calls the presets, such as ``ranking``.
    :return: The name the preset has, and the preset.
    :raise UserDataError: When no preset has that name; the message lists those there are.
    """
    seen = seen_name(name)
    for found, preset in presets.items():
        if seen_name(found) == seen:
            return found, preset
    there = f": {', '.join(presets)}" if presets else " none"
    message = f"{report} has no {what} {name!r}; it has{there}"
    raise UserDataError(message)
