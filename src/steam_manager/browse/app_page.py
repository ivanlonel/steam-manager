"""
Gather everything a profile's database holds about one app, for the app's page.

Every table of the Steam and user schemas that names an app, by an ``appid`` column or a foreign
key to ``app.appid``, gives a section: its rows naming the app there. A table naming apps in two
columns, such as ``app_dlc``, gives a section for each, so a DLC's page shows the app listing it.
A table keyed by an offer, such as ``offer_price``, gives a section of the rows of the offers the
app's store page sells, which ``app_offer`` lists. A table about packages, such as ``license``,
gives one of the packages that hold the app, which ``package_app`` lists.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from sqlalchemy import select, tuple_

from steam_manager.db.schema import SteamBase
from steam_manager.db.user_tables import UserBase
from steam_manager.organize.common import UserDataError
from steam_manager.steam.writes import IgnoreReason
from steam_manager.writes import Write, WriteAction, plan_write

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy import ColumnElement, Engine, Table

__all__ = [
    "STEAM_IMAGES",
    "STEAM_LISTS",
    "AppImages",
    "Screenshot",
    "Section",
    "SteamList",
    "app_images",
    "app_sections",
    "header_url",
    "steam_lists",
]

STEAM_IMAGES: Final = "https://shared.akamai.steamstatic.com/store_item_assets/"
"""Steam's image server; an asset's or a screenshot's path follows it (checked 2026-12-12)."""
STEAM_LISTS: Final = {
    "On the wishlist": (Write(WriteAction.WISHLIST_ADD), Write(WriteAction.WISHLIST_REMOVE)),
    "Followed": (Write(WriteAction.FOLLOW), Write(WriteAction.UNFOLLOW)),
    "Ignored": (
        Write(WriteAction.IGNORE, IgnoreReason.NOT_INTERESTED),
        Write(WriteAction.IGNORE, IgnoreReason.OWNED_ELSEWHERE),
        Write(WriteAction.UNIGNORE),
    ),
}
"""The changes the pages offer to each of the account's lists, the one that takes off it last."""


@dataclass(frozen=True, slots=True)
class Section:
    """The rows of one table that name an app in one column."""

    table: str
    """The table."""
    column: str | None
    """
    The column naming the app; ``packageid`` for a table about the packages that hold it, and
    ``None`` for one keyed by the offers its store page sells.
    """
    columns: list[str]
    """
    The columns shown, in order: the table's, or ``appid``, ``name`` and ``type`` for a brief
    section of another app's ``app`` row.
    """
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


@dataclass(frozen=True, slots=True)
class SteamList:
    """Whether an app is on one of the account's lists, and what would change that."""

    name: str
    """What the list says of its apps, such as ``Followed``."""
    state: str
    """``yes``, ``no``, why the app is ignored, or ``not fetched yet``."""
    writes: list[Write]
    """The changes that would change something."""


def _naming() -> tuple[tuple[Table, str | None], ...]:
    """
    Find every table that names an app, a package or an offer, with the column naming the app.

    :return: Each table with its column, ``packageid`` for one about packages and ``None`` for one
        keyed by an offer; the app's own row first, then by table and column.
    """
    found: list[tuple[Table, str | None]] = []
    for metadata in (SteamBase.metadata, UserBase.metadata):
        for table in metadata.tables.values():
            columns = {column.name for column in table.columns if column.name == "appid"}
            columns |= {
                key.parent.name
                for key in table.foreign_keys
                if (key.column.table.name, key.column.name) == ("app", "appid")
            }
            found += [(table, column) for column in columns]
    naming = {table for table, _ in found}
    found += [
        (table, "packageid")
        for table in SteamBase.metadata.tables.values()
        if table not in naming and "packageid" in table.c
    ]
    found += [
        (table, None)
        for table in SteamBase.metadata.tables.values()
        if table not in naming
        and any(
            (key.parent.name, key.column.table.name)
            in {("kind", "offer"), ("kind", "offer_price")}
            for key in table.foreign_keys
        )
    ]
    return tuple(sorted(found, key=lambda pair: (pair != _OWN, pair[0].name, pair[1] or "")))


_OWN: Final = (SteamBase.metadata.tables["app"], "appid")
"""The app's own row."""
_BRIEF: Final = ("appid", "name", "type")
"""
The columns another app's row shows where it names the app, as a child names its parent: its
whole row is on its own page, and a parent can have hundreds of children.
"""
_APP_OFFER: Final = SteamBase.metadata.tables["app_offer"]
"""The offers each app's store page sells."""
_PACKAGE_APP: Final = SteamBase.metadata.tables["package_app"]
"""The apps each package holds."""
_NAMING: Final = _naming()
"""Every table that names an app, a package or an offer, in the order a page shows them."""


def app_sections(engine: Engine, appid: int) -> list[Section]:
    """
    Read every row the database holds about an app.

    :param engine: The profile database.
    :param appid: The app.
    :return: A section per table and column naming the app, per table about the packages that hold
        it and per table keyed by the offers its store page sells, empty ones left out; the app's
        own row first when the database has it. A row naming the app in two columns shows once, in
        its ``appid`` section, and an ``app`` row naming it in another column shows only its
        appid, name and type.
    """
    offers = select(_APP_OFFER.c.kind, _APP_OFFER.c.id).where(_APP_OFFER.c.appid == appid)
    packages = select(_PACKAGE_APP.c.packageid).where(_PACKAGE_APP.c.appid == appid)
    sections: list[Section] = []
    with engine.connect() as connection:
        for table, column in _NAMING:
            naming: ColumnElement[bool]
            brief = False
            if column is None:
                naming = tuple_(table.c.kind, table.c.id).in_(offers)
            elif column == "packageid":
                naming = table.c.packageid.in_(packages)
            else:
                naming = table.c[column] == appid
                if column != "appid" and "appid" in table.c:
                    # A row naming the app twice, as its own parent, shows in its first section.
                    naming &= table.c.appid != appid
                    brief = table is _OWN[0]
            chosen = [table.c[name] for name in _BRIEF] if brief else list(table.c)
            query = select(*chosen).where(naming)
            result = connection.execute(query.order_by(*table.primary_key.columns))
            rows: list[tuple[object, ...]] = [tuple(row) for row in result]
            if rows:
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


def header_url(owner: int, filename: str) -> str:
    """
    Address an app's header on Steam's image server, whatever its version.

    :param owner: The app whose images it shows: its own, or another's when the store says so.
    :param filename: The image's file, as the store sends it.
    :return: The address.
    """
    return f"{STEAM_IMAGES}steam/apps/{owner}/{filename}"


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
        header = header_url(cast("int", owner), str(files["header"]))
        if modified is not None:
            header += f"?t={modified}"
    screenshots = [
        Screenshot(f"{STEAM_IMAGES}{record['filename']}", alt if isinstance(alt, str) else None)
        for record in _records(sections, "app_screenshot")
        for alt in [record["alt_text"]]
    ]
    return AppImages(header, screenshots)


def steam_lists(engine: Engine, appid: int) -> list[SteamList]:
    """
    Tell which of the account's lists an app is on, as the last sync left them.

    :param engine: The profile database.
    :param appid: The app.
    :return: Each list: the wishlist, the followed apps and the ignored apps.
    """
    found: list[SteamList] = []
    for name, writes in STEAM_LISTS.items():
        try:
            plans = [plan_write(engine, write, [appid]) for write in writes]
        except UserDataError:
            found.append(SteamList(name, "not fetched yet", []))
            continue
        state = "no"
        for planned in plans[-1].changing:  # on the list: taking it off would change that
            state = str((planned.before or {}).get("reason", "yes"))
        found.append(SteamList(name, state, [plan.write for plan in plans if plan.changing]))
    return found
