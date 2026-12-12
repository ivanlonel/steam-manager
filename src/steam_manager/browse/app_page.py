"""
Gather everything a profile's database holds about one app, for the app's page.

Every table of the Steam and user schemas that names an app, by an ``appid`` column or a foreign
key to ``app.appid``, gives a section: its rows naming the app there. A table naming apps in two
columns, such as ``app_dlc``, gives a section for each, so a DLC's page shows the app listing it.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sqlalchemy import select

from steam_manager.db.schema import SteamBase
from steam_manager.db.user_tables import UserBase

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy import Engine, Table

__all__ = ["STEAM_IMAGES", "AppImages", "Screenshot", "Section", "app_images", "app_sections"]

STEAM_IMAGES: Final = "https://shared.akamai.steamstatic.com/store_item_assets/"
"""Steam's image server; an asset's or a screenshot's path follows it (checked 2026-12-12)."""


@dataclass(frozen=True, slots=True)
class Section:
    """The rows of one table that name an app in one column."""

    table: str
    """The table."""
    column: str
    """The column naming the app."""
    columns: list[str]
    """The table's columns, in order."""
    rows: list[tuple[object, ...]]
    """The rows naming the app, in the table's key order."""


@dataclass(frozen=True, slots=True)
class Screenshot:
    """A screenshot on Steam's image server."""

    url: str
    """Its address."""
    alt: str | None
    """Its description, for screen readers."""


@dataclass(frozen=True, slots=True)
class AppImages:
    """An app's store images, as its page shows them."""

    header: str | None
    """The header image's address, or ``None`` when the store sent none."""
    screenshots: list[Screenshot]
    """The screenshots, all-ages ones first, each in its place."""


def _naming() -> tuple[tuple[Table, str], ...]:
    """
    Find every table and column that names an app.

    :return: Each table with its column, the app's own row first, then by table and column.
    """
    found: list[tuple[Table, str]] = []
    for metadata in (SteamBase.metadata, UserBase.metadata):
        for table in metadata.tables.values():
            columns = {column.name for column in table.columns if column.name == "appid"}
            columns |= {
                key.parent.name
                for key in table.foreign_keys
                if (key.column.table.name, key.column.name) == ("app", "appid")
            }
            found += [(table, column) for column in columns]
    return tuple(sorted(found, key=lambda pair: (pair != _OWN, pair[0].name, pair[1])))


_OWN: Final = (SteamBase.metadata.tables["app"], "appid")
"""The app's own row."""
_NAMING: Final = _naming()
"""Every table and column that names an app, in the order a page shows them."""


def app_sections(engine: Engine, appid: int) -> list[Section]:
    """
    Read every row the database holds about an app.

    :param engine: The profile database.
    :param appid: The app.
    :return: A section per table and column naming the app, empty ones left out; the app's own
        row first when the database has it.
    """
    sections: list[Section] = []
    with engine.connect() as connection:
        for table, column in _NAMING:
            query = select(table).where(table.c[column] == appid)
            result = connection.execute(query.order_by(*table.primary_key.columns))
            if rows := [tuple(row) for row in result]:
                sections.append(Section(table.name, column, list(result.keys()), rows))
    return sections


def _records(sections: Sequence[Section], table: str) -> list[dict[str, object]]:
    """
    Read the rows of a table that name the app by its ``appid``, by column name.

    :param sections: The app's sections.
    :param table: The table.
    :return: Its rows; none when it has no section.
    """
    return [
        dict(zip(section.columns, row, strict=True))
        for section in sections
        if (section.table, section.column) == (table, "appid")
        for row in section.rows
    ]


def app_images(sections: Sequence[Section]) -> AppImages:
    """
    Address an app's header and screenshots on Steam's image server.

    :param sections: The app's sections, from :func:`app_sections`.
    :return: Its images; none for an app whose store item the database lacks.
    """
    header = None
    own = _records(sections, "app")
    files = {record["kind"]: record["filename"] for record in _records(sections, "app_asset")}
    if own and "header" in files:
        owner = own[0]["assets_appid"] or own[0]["appid"]
        modified = own[0]["assets_last_modified"]
        header = f"{STEAM_IMAGES}steam/apps/{owner}/{files['header']}?t={modified}"
    screenshots = [
        Screenshot(f"{STEAM_IMAGES}{record['filename']}", alt if isinstance(alt, str) else None)
        for record in _records(sections, "app_screenshot")
        for alt in [record["alt_text"]]
    ]
    return AppImages(header, screenshots)
