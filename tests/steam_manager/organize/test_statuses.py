"""Tests for the tracking statuses: the set the user customizes, and each app's status."""

from datetime import date
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import insert, select

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.user_tables import TrackedApp
from steam_manager.organize import statuses
from steam_manager.organize.common import Changes, ImportFileError, UserDataError
from steam_manager.organize.statuses import Given, StatusError, Tracked

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy import Engine

TODAY: Final = date(2026, 12, 8)
"""The day the tests change statuses on."""
EARLIER: Final = date(2026, 11, 30)
"""A day before it."""
DEFAULTS: Final = ["backlog", "playing", "played", "dropped", "on-hold"]
"""The statuses a profile starts with, in order."""
MANY: Final = range(1, 1201)
"""More apps than one statement on the narrow engine can name."""


def _rows(engine: Engine) -> list[tuple[int, str, str]]:
    """
    Read every tracked app.

    :param engine: The database.
    :return: Each app, its status and the day it changed, by appid.
    """
    query = select(
        TrackedApp.appid, TrackedApp.tracking_status, TrackedApp.tracking_status_changed
    ).order_by(TrackedApp.appid)
    with engine.connect() as connection:
        return [(row[0], row[1], row[2]) for row in connection.execute(query)]


def test_giving_a_status_dates_it_today(engine: Engine) -> None:
    """Apps given a status get it with today's date, and the count of those it changed."""
    assert statuses.give(engine, "playing", [620, 440], TODAY) == Given(2, 0, created=False)

    assert _rows(engine) == [(440, "playing", "2026-12-08"), (620, "playing", "2026-12-08")]


def test_giving_the_status_an_app_has_keeps_its_date(engine: Engine) -> None:
    """An app given the status it has is left as it was, and counted apart."""
    statuses.give(engine, "playing", [620], EARLIER)

    assert statuses.give(engine, "playing", [620, 440], TODAY) == Given(1, 1, created=False)

    assert _rows(engine) == [(440, "playing", "2026-12-08"), (620, "playing", "2026-11-30")]


def test_giving_apps_the_status_they_have_changes_nothing(engine: Engine) -> None:
    """Apps given the status each has already are all counted as unchanged."""
    statuses.give(engine, "playing", [620], EARLIER)

    assert statuses.give(engine, "playing", [620], TODAY) == Given(0, 1, created=False)

    assert _rows(engine) == [(620, "playing", "2026-11-30")]


def test_giving_another_status_changes_it_and_its_date(engine: Engine) -> None:
    """An app given another status takes it with today's date."""
    statuses.give(engine, "playing", [620], EARLIER)

    statuses.give(engine, "played", [620], TODAY)

    assert _rows(engine) == [(620, "played", "2026-12-08")]


def test_an_unknown_status_names_the_statuses(engine: Engine) -> None:
    """A status that doesn't exist is refused, naming the ones there are, and nothing changes."""
    with pytest.raises(StatusError) as error:
        statuses.give(engine, "finished", [620], TODAY)

    assert str(error.value) == (
        'no status "finished"; the statuses are: backlog, playing, played, dropped, on-hold'
    )
    assert _rows(engine) == []


def test_with_no_status_left_the_error_says_how_to_add_one(engine: Engine) -> None:
    """With every status removed, the error says how to add one."""
    for name in DEFAULTS:
        statuses.remove(engine, name, to=None, today=TODAY)

    with pytest.raises(StatusError, match=r"^there are no statuses$") as error:
        statuses.give(engine, "playing", [620], TODAY)

    assert error.value.advice == "add one with steam-manager tracking add-status"


def test_give_names_more_apps_than_a_statement_binds(narrow_engine: Engine) -> None:
    """Apps past what one statement can name are given the status all the same, and counted."""
    assert statuses.give(narrow_engine, "playing", MANY, TODAY) == Given(1200, 0, created=False)
    assert statuses.give(narrow_engine, "playing", MANY, TODAY) == Given(0, 1200, created=False)


def test_clear_names_more_apps_than_a_statement_binds(
    engine: Engine, narrow_engine: Engine
) -> None:
    """Apps past what one statement can name lose their status all the same, and are counted."""
    statuses.give(engine, "playing", MANY, TODAY)

    assert statuses.clear(narrow_engine, MANY) == 1200

    assert _rows(engine) == []


def test_give_creates_the_status_when_asked(engine: Engine) -> None:
    """Asked to, giving a status nobody has creates it after the others, without its spaces."""
    assert statuses.give(engine, "  wishlisted ", [620], TODAY, create=True) == Given(
        1, 0, created=True
    )

    assert statuses.listed(engine) == [*((name, 0) for name in DEFAULTS), ("wishlisted", 1)]
    assert _rows(engine) == [(620, "wishlisted", "2026-12-08")]


def test_give_with_create_uses_a_status_there_is(engine: Engine) -> None:
    """Asked to create a status that exists, giving it creates nothing."""
    assert statuses.give(engine, " playing", [620], TODAY, create=True) == Given(
        1, 0, created=False
    )

    assert [name for name, _ in statuses.listed(engine)] == DEFAULTS


def test_give_with_create_refuses_a_control_character(engine: Engine) -> None:
    """A status to create holding a control character is refused, and nothing changes."""
    with pytest.raises(UserDataError, match="control character"):
        statuses.give(engine, "a\x1bb", [620], TODAY, create=True)

    assert [name for name, _ in statuses.listed(engine)] == DEFAULTS
    assert _rows(engine) == []


def test_a_status_added_goes_last_without_its_spaces(engine: Engine) -> None:
    """A status added comes after the others, named as typed but for its surrounding spaces."""
    assert statuses.add(engine, " finished ") == "finished"

    assert statuses.listed(engine) == [(name, 0) for name in [*DEFAULTS, "finished"]]


def test_a_status_needs_a_name(engine: Engine) -> None:
    """A status of spaces alone is refused."""
    with pytest.raises(ValueError, match=r"needs a name"):
        statuses.add(engine, "  ")


def test_a_name_taken_is_refused(engine: Engine) -> None:
    """Adding or renaming to a status that exists is refused, naming it."""
    with pytest.raises(StatusError, match=r'^there is already a status "playing"$'):
        statuses.add(engine, "playing")
    with pytest.raises(StatusError, match=r'^there is already a status "played"$'):
        statuses.rename(engine, "playing", "played")


def test_renaming_a_status_carries_its_apps(engine: Engine) -> None:
    """A status renamed keeps its place, and its apps keep it, with their dates."""
    statuses.give(engine, "playing", [620], EARLIER)

    assert statuses.rename(engine, "playing", " in progress ") == "in progress"

    assert statuses.listed(engine)[1] == ("in progress", 1)
    assert _rows(engine) == [(620, "in progress", "2026-11-30")]


def test_renaming_a_status_to_its_own_name_changes_nothing(engine: Engine) -> None:
    """Renaming a status to the name it has is no conflict, and leaves it as it was."""
    assert statuses.rename(engine, "playing", "playing ") == "playing"

    assert [name for name, _ in statuses.listed(engine)] == DEFAULTS


def test_renaming_an_unknown_status_is_refused(engine: Engine) -> None:
    """A status that doesn't exist can't be renamed."""
    with pytest.raises(StatusError, match=r'^no status "finished"'):
        statuses.rename(engine, "finished", "done")


def test_removing_a_status_apps_have_is_refused(engine: Engine) -> None:
    """A status apps have stays, and the error says how many and how to move them."""
    statuses.give(engine, "on-hold", [620, 440], TODAY)
    statuses.give(engine, "dropped", [10], TODAY)

    with pytest.raises(StatusError) as error:
        statuses.remove(engine, "on-hold", to=None, today=TODAY)
    with pytest.raises(StatusError, match=r'^1 app has the status "dropped"'):
        statuses.remove(engine, "dropped", to=None, today=TODAY)

    assert str(error.value) == '2 apps have the status "on-hold"'
    assert error.value.advice == "move them with --to <status>"
    assert [name for name, _ in statuses.listed(engine)] == DEFAULTS


def test_removing_a_status_with_to_moves_its_apps_today(engine: Engine) -> None:
    """With another status to move them to, the apps move, dated today, and the status goes."""
    statuses.give(engine, "on-hold", [620, 440], EARLIER)

    assert statuses.remove(engine, "on-hold", to="dropped", today=TODAY) == 2

    assert "on-hold" not in [name for name, _ in statuses.listed(engine)]
    assert _rows(engine) == [(440, "dropped", "2026-12-08"), (620, "dropped", "2026-12-08")]


def test_removing_a_status_to_itself_or_an_unknown_one_is_refused(engine: Engine) -> None:
    """Moving a status's apps to that status, or to one that doesn't exist, is refused."""
    with pytest.raises(StatusError, match=r"^--to names the status being removed$"):
        statuses.remove(engine, "on-hold", to="on-hold", today=TODAY)
    with pytest.raises(StatusError, match=r'^no status "finished"'):
        statuses.remove(engine, "on-hold", to="finished", today=TODAY)


def test_removing_an_empty_status(engine: Engine) -> None:
    """A status no app has is removed, moving nothing."""
    assert statuses.remove(engine, "on-hold", to=None, today=TODAY) == 0

    assert [name for name, _ in statuses.listed(engine)] == DEFAULTS[:-1]


def test_clearing_counts_only_apps_that_had_a_status(engine: Engine) -> None:
    """Clearing takes the status away, counting the apps that had one."""
    statuses.give(engine, "playing", [620], TODAY)

    assert statuses.clear(engine, [620, 440]) == 1

    assert _rows(engine) == []


def test_tracked_apps_come_by_status_then_appid_with_their_names(engine: Engine) -> None:
    """They come in the statuses' order, then by appid, named as in v_games when a source does."""
    with engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])
        connection.execute(insert(App).values(appid=440))
        connection.execute(insert(OwnedGame).values(appid=440, library_name="Delisted"))
    statuses.give(engine, "played", [620], EARLIER)
    statuses.give(engine, "backlog", [999, 440], TODAY)

    assert statuses.tracked(engine) == [
        Tracked(440, "Delisted", "backlog", "2026-12-08"),
        Tracked(999, None, "backlog", "2026-12-08"),
        Tracked(620, "Portal 2", "played", "2026-11-30"),
    ]
    assert statuses.tracked(engine, "played") == [Tracked(620, "Portal 2", "played", "2026-11-30")]
    with pytest.raises(StatusError, match=r'^no status "finished"'):
        statuses.tracked(engine, "finished")


def test_listed_counts_the_apps_each_status_has(engine: Engine) -> None:
    """Each status comes in order with how many apps have it."""
    statuses.give(engine, "playing", [620, 440], TODAY)

    assert statuses.listed(engine) == [
        ("backlog", 0),
        ("playing", 2),
        ("played", 0),
        ("dropped", 0),
        ("on-hold", 0),
    ]


def _file(tmp_path: Path, text: str) -> Path:
    """
    Write a CSV file to import.

    :param tmp_path: Where it goes.
    :param text: Its text.
    :return: The file.
    """
    path = tmp_path / "statuses.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_an_excel_csv_imports(tmp_path: Path) -> None:
    """Excel's file reads by column name, other columns ignored, an empty status as none."""
    path = tmp_path / "statuses.csv"
    path.write_bytes(
        b"\xef\xbb\xbfappid;name;tracking_status\r\n620;Portal 2;playing\r\n440;TF2;\r\n"
    )

    assert statuses.read_import(path) == {620: "playing"}


def test_an_app_is_read_from_its_store_url_too(tmp_path: Path) -> None:
    """An appid cell may hold the app's store URL, as a command argument may."""
    path = _file(
        tmp_path, "appid,tracking_status\nhttps://store.steampowered.com/app/620/,played\n"
    )

    assert statuses.read_import(path) == {620: "played"}


def test_bad_rows_are_named_by_line(tmp_path: Path) -> None:
    """Every bad row is named by its line, and the file gives nothing."""
    path = _file(
        tmp_path,
        "appid,tracking_status\n620,playing\nportal,playing\n440,playing\n70,backlog\n10,x\n440,dropped\n440,playing\n",
    )

    with pytest.raises(ImportFileError) as error:
        statuses.read_import(path)

    assert str(error.value) == (
        f"{path}: line 3: 'portal' isn't an appid or a store URL such as"
        " https://store.steampowered.com/app/620/; line 7: app 440 has the status"
        ' "playing" on line 4'
    )


def test_a_status_holding_a_control_character_is_a_bad_row(tmp_path: Path) -> None:
    """A status with a control character is refused by its line."""
    path = _file(tmp_path, 'appid,tracking_status\n620,"play\x1bing"\n')

    with pytest.raises(ImportFileError) as error:
        statuses.read_import(path)

    assert str(error.value) == (
        f"{path}: line 2: a tracking status's name can't hold a control character,"
        " as 'play\\x1bing' does"
    )


def test_more_than_ten_bad_rows_are_counted(tmp_path: Path) -> None:
    """The first ten bad rows are named, the rest counted."""
    path = _file(tmp_path, "appid,tracking_status\n" + "x,playing\n" * 12)

    with pytest.raises(ImportFileError, match=r"; line 11: .*; and 2 more$"):
        statuses.read_import(path)


def test_changes_counts_what_a_replacement_would_do(engine: Engine) -> None:
    """Added, changed and cleared apps are counted, and the statuses the file would create."""
    statuses.give(engine, "playing", [620], EARLIER)
    statuses.give(engine, "backlog", [440], EARLIER)
    statuses.give(engine, "dropped", [10], EARLIER)
    wanted = {620: "playing", 440: "played", 70: "finished", 730: "next", 80: "finished"}

    assert statuses.changes(engine, wanted) == Changes(
        added=3, changed=1, removed=1, created=("finished", "next")
    )
    assert _rows(engine) == [
        (10, "dropped", "2026-11-30"),
        (440, "backlog", "2026-11-30"),
        (620, "playing", "2026-11-30"),
    ]


def test_replacing_keeps_the_dates_of_unchanged_statuses(engine: Engine) -> None:
    """The file becomes every status: unchanged ones keep their date, new ones go last."""
    statuses.give(engine, "playing", [620], EARLIER)
    statuses.give(engine, "backlog", [440], EARLIER)
    statuses.give(engine, "dropped", [10], EARLIER)

    changes = statuses.replace(engine, {620: "playing", 440: "played", 70: "finished"}, TODAY)

    assert changes == Changes(added=1, changed=1, removed=1, created=("finished",))
    assert _rows(engine) == [
        (70, "finished", "2026-12-08"),
        (440, "played", "2026-12-08"),
        (620, "playing", "2026-11-30"),
    ]
    assert [name for name, _ in statuses.listed(engine)] == [*DEFAULTS, "finished"]


def test_replacing_with_the_statuses_apps_have_changes_nothing(engine: Engine) -> None:
    """A file giving every app the status it has creates, adds and clears nothing."""
    statuses.give(engine, "playing", [620], EARLIER)

    assert statuses.replace(engine, {620: "playing"}, TODAY) == Changes()

    assert _rows(engine) == [(620, "playing", "2026-11-30")]


def test_status_of_reads_an_apps_status(engine: Engine) -> None:
    """An app's tracking status reads back; an app without one reads as None."""
    statuses.give(engine, "playing", [620], TODAY)

    assert statuses.status_of(engine, 620) == "playing"
    assert statuses.status_of(engine, 440) is None


def _names(engine: Engine) -> list[str]:
    """
    Read the statuses' names.

    :param engine: The database.
    :return: The names, in order.
    """
    return [name for name, _ in statuses.listed(engine)]


def test_move_swaps_a_status_with_its_neighbour(engine: Engine) -> None:
    """A status moves one place up or down, past the one beside it, keeping its apps."""
    statuses.give(engine, "played", [620], TODAY)

    statuses.move(engine, "played", up=True)
    assert statuses.listed(engine)[:3] == [("backlog", 0), ("played", 1), ("playing", 0)]

    statuses.move(engine, "backlog", up=False)
    assert _names(engine) == ["played", "backlog", "playing", "dropped", "on-hold"]


def test_move_skips_the_place_a_removed_status_left(engine: Engine) -> None:
    """A status moves past the one beside it even when one removed between them left a gap."""
    statuses.remove(engine, "played", to=None, today=TODAY)

    statuses.move(engine, "dropped", up=True)

    assert _names(engine) == ["backlog", "dropped", "playing", "on-hold"]


def test_move_refuses_past_either_end(engine: Engine) -> None:
    """The first status can't move up, the last can't move down, and an unknown one can't move."""
    with pytest.raises(StatusError, match=r'^"backlog" is already first$'):
        statuses.move(engine, "backlog", up=True)
    with pytest.raises(StatusError, match=r'^"on-hold" is already last$'):
        statuses.move(engine, "on-hold", up=False)
    with pytest.raises(StatusError, match=r'^no status "nope"'):
        statuses.move(engine, "nope", up=True)
    assert _names(engine) == DEFAULTS
