"""Tests for gathering everything the database holds about one app."""

import asyncio
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import text

from steam_manager.browse.app_page import (
    STEAM_IMAGES,
    Section,
    SteamList,
    app_images,
    app_sections,
    steam_lists,
)
from steam_manager.browse.grid import open_reader
from steam_manager.profiles import DATABASE_FILE, open_profile
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.writes import IgnoreReason
from steam_manager.sync import Step, sync
from steam_manager.writes import Write, WriteAction
from tests.steam_manager._database import portal_profile
from tests.steam_manager._steam import TOKEN, FakeSteam, fake_transport

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from sqlalchemy import Engine

PORTAL_2: Final = 620
"""Portal 2, whose store item the profile holds."""
DLC: Final = 323180
"""A DLC of Portal 2, known only from Portal 2's list of DLC."""


@pytest.fixture(name="reader")
def reader_fixture(tmp_path: Path) -> Generator[Engine]:
    """
    Load Portal 2, track it and put it in a custom list, then open the database read-only.

    :param tmp_path: The data folder.
    :yield: The database's reader.
    """
    folder = portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)
    with open_profile(folder) as profile, profile.engine.begin() as connection:
        connection.execute(text("INSERT INTO tracking_status VALUES ('Testing', 1000)"))
        connection.execute(text("INSERT INTO tracked_app VALUES (620, 'Testing', '2026-12-12')"))
        connection.execute(text("INSERT INTO custom_list VALUES ('Co-op')"))
        connection.execute(text("INSERT INTO custom_list_app VALUES ('Co-op', 620)"))
        write = (
            "INSERT INTO steam_write (written_at, action, appid, outcome)"
            " VALUES ('2026-12-15 20:11:00', 'follow', 620, 'done')"
        )
        connection.execute(text(write))
    engine = open_reader(folder / DATABASE_FILE)
    yield engine
    engine.dispose()


def row(section: Section) -> dict[str, object]:
    """
    Read a section's first row by column name.

    :param section: The section.
    :return: Its first row.
    """
    return rows(section)[0]


def rows(section: Section) -> list[dict[str, object]]:
    """
    Read a section's rows by column name.

    :param section: The section.
    :return: Its rows.
    """
    return [dict(zip(section.columns, values, strict=True)) for values in section.rows]


def test_app_sections_gathers_every_table(reader: Engine) -> None:
    """Every table holding rows about the app gives a section, the app's own row first."""
    sections = app_sections(reader, PORTAL_2)
    found = {(section.table, section.column) for section in sections}

    assert (sections[0].table, sections[0].column) == ("app", "appid")
    assert row(sections[0])["name"] == "Portal 2"
    assert {
        ("app_review_summary", "appid"),
        ("app_offer", "appid"),
        ("offer", "primary_appid"),
        ("tracked_app", "appid"),
        ("custom_list_app", "appid"),
        ("steam_write", "appid"),
    } <= found
    assert all(section.rows for section in sections)


def test_app_sections_follows_reverse_links(reader: Engine) -> None:
    """A DLC's page shows the row of the app that lists it."""
    found = {(section.table, section.column): section for section in app_sections(reader, DLC)}

    assert row(found["app_dlc", "dlc_appid"])["appid"] == PORTAL_2


def test_app_sections_of_an_unknown_app_is_empty(reader: Engine) -> None:
    """An app the database holds nothing about has no section."""
    assert not app_sections(reader, 1)


def test_app_images_address_steams_image_server(reader: Engine) -> None:
    """The header and the screenshots are addressed on Steam's image server, in order."""
    images = app_images(app_sections(reader, PORTAL_2))
    path = f"{STEAM_IMAGES}steam/apps/620/"

    assert (
        images.header == f"{path}faffc0f560786e2f05104a8d2fac837c6969bf13/header.jpg?t=1790187113"
    )
    assert len(images.screenshots) == 12
    assert (
        images.screenshots[0].url
        == f"{path}ss_f3f6787d74739d3b2ec8a484b5c994b3d31ef325.jpg?t=1790187113"
    )


def test_app_images_of_an_app_without_any(reader: Engine) -> None:
    """An app known only by name has no header and no screenshot."""
    images = app_images(app_sections(reader, DLC))

    assert images.header is None
    assert not images.screenshots


def test_app_sections_reach_the_apps_offers(reader: Engine) -> None:
    """The prices of the offers the app's store page sells show, keyed by their offer."""
    found = {
        (section.table, section.column): section for section in app_sections(reader, PORTAL_2)
    }
    offers = {(record["kind"], record["id"]) for record in rows(found["app_offer", "appid"])}

    prices = found["offer_price", None]
    assert {(record["kind"], record["id"]) for record in rows(prices)} <= offers
    assert ("offer_app", None) not in found


def changed(tmp_path: Path, *statements: str) -> Engine:
    """
    Load Portal 2, change its database, then open it read-only.

    :param tmp_path: The data folder.
    :param statements: The SQL that changes it.
    :return: The database's reader, for the test to dispose of.
    """
    folder = portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)
    with open_profile(folder) as profile, profile.engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))
    return open_reader(folder / DATABASE_FILE)


def test_app_images_leave_out_a_missing_modified_time(tmp_path: Path) -> None:
    """A header whose modified time the store didn't send is addressed without one."""
    engine = changed(tmp_path, "UPDATE app SET assets_last_modified = NULL WHERE appid = 620")

    images = app_images(app_sections(engine, PORTAL_2))
    engine.dispose()

    assert images.header is not None
    assert images.header.endswith("/header.jpg")


def test_app_sections_show_the_apps_own_row_once(tmp_path: Path) -> None:
    """An app naming itself, as its own parent or its own related app, shows that row once."""
    engine = changed(
        tmp_path,
        "UPDATE app SET parent_appid = 620 WHERE appid = 620",
        "INSERT INTO app_related (appid, kind, related_appid) VALUES (620, 'engine', 620)",
    )

    found = {
        (section.table, section.column): section for section in app_sections(engine, PORTAL_2)
    }
    engine.dispose()

    own = [("app", "appid"), ("app_related", "appid")]
    again = [("app", "parent_appid"), ("app_related", "related_appid")]
    assert all(PORTAL_2 in [record["appid"] for record in rows(found[key])] for key in own)
    assert not [
        key
        for key in again
        if key in found
        for record in rows(found[key])
        if record["appid"] == PORTAL_2
    ]


def test_app_sections_show_another_apps_row_briefly(tmp_path: Path) -> None:
    """A child's row on its parent's page shows its appid, name and type, not its whole row."""
    engine = changed(tmp_path, "UPDATE app SET parent_appid = 620 WHERE appid = 323180")

    found = {
        (section.table, section.column): section for section in app_sections(engine, PORTAL_2)
    }
    engine.dispose()

    children = found["app", "parent_appid"]
    assert children.columns == ["appid", "name", "type"]
    assert [record["appid"] for record in rows(children)] == [DLC]


def test_an_apps_page_shows_its_licenses_and_packages(tmp_path: Path) -> None:
    """The packages that hold an app show, and the licenses of them, those that ended included."""
    engine = changed(
        tmp_path,
        "INSERT INTO package (packageid) VALUES (10), (20), (30)",
        "INSERT INTO package_app (packageid, appid) VALUES (10, 620), (20, 620), (30, 323180)",
        "INSERT INTO license (position, packageid, in_force)"
        " VALUES (0, 20, 0), (1, 30, 1), (2, 10, 1), (3, 20, 1)",
    )

    found = {
        (section.table, section.column): section for section in app_sections(engine, PORTAL_2)
    }
    engine.dispose()

    assert {table for table, column in found if column == "packageid"} == {"license", "package"}
    licenses = rows(found["license", "packageid"])
    assert [(record["position"], record["packageid"]) for record in licenses] == [
        (0, 20),
        (2, 10),
        (3, 20),
    ]
    packages = rows(found["package", "packageid"])
    assert [record["packageid"] for record in packages] == [10, 20]


def test_app_images_use_the_assets_owner(tmp_path: Path) -> None:
    """An app whose store assets belong to another app finds its header in that app's folder."""
    folder = portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)
    with open_profile(folder) as profile, profile.engine.begin() as connection:
        connection.execute(text("UPDATE app SET assets_appid = 323180 WHERE appid = 620"))
    engine = open_reader(folder / DATABASE_FILE)

    images = app_images(app_sections(engine, PORTAL_2))
    engine.dispose()

    owner = f"{STEAM_IMAGES}steam/apps/323180/"
    assert (
        images.header == f"{owner}faffc0f560786e2f05104a8d2fac837c6969bf13/header.jpg?t=1790187113"
    )


def test_steam_lists_of_an_app_no_sync_knows(tmp_path: Path) -> None:
    """An app the synced lists lack is on none, and each offers to put it there."""
    steam = FakeSteam(wishlist=[], followed=[])
    with open_profile(portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)) as profile:
        asyncio.run(
            sync(
                profile,
                fake_transport(steam),
                steps={Step.WISHLIST, Step.FOLLOWED},
                access_token=TOKEN,
            )
        )

        lists = steam_lists(profile.engine, 999)

    assert lists == [
        SteamList("On the wishlist", "no", [Write(WriteAction.WISHLIST_ADD)]),
        SteamList("Followed", "no", [Write(WriteAction.FOLLOW)]),
        SteamList("Ignored", "not fetched yet", []),
    ]


def test_steam_lists_tells_why_an_app_is_ignored(tmp_path: Path) -> None:
    """An ignored app shows its reason, and offers the other one or to stop."""
    steam = FakeSteam(ignored={PORTAL_2: 2})
    with open_profile(portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)) as profile:
        steps = {Step.IGNORED}
        asyncio.run(sync(profile, fake_transport(steam), steps=steps, access_token=TOKEN))

        ignored = steam_lists(profile.engine, PORTAL_2)[2]

    assert ignored == SteamList(
        "Ignored",
        "owned elsewhere",
        [Write(WriteAction.IGNORE, IgnoreReason.NOT_INTERESTED), Write(WriteAction.UNIGNORE)],
    )
