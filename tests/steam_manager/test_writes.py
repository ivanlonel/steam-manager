"""Tests for previewing a Steam write, then sending and logging it."""

# pylint: disable=too-many-lines  # one module of tests per module of the package

import asyncio
import json
import re
import time
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

import httpx2
import pytest
from sqlalchemy import event, insert, select

from steam_manager import writes
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.classification import AppTag
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.user_tables import SteamWrite
from steam_manager.organize.common import UserDataError
from steam_manager.profiles import DATABASE_FILE, open_profile
from steam_manager.steam.community import INDIVIDUAL_BASE
from steam_manager.steam.writes import IgnoreReason
from steam_manager.sync import Step, sync
from steam_manager.writes import (
    Planned,
    Write,
    WriteAction,
    WritePlan,
    WriteReport,
    apply_write,
    plan_write,
)
from tests._fakes import FakeClock, transport_for
from tests.steam_manager._database import portal_profile
from tests.steam_manager._locks import write_locked
from tests.steam_manager._progress import Recorder
from tests.steam_manager._steam import (
    TOKEN,
    FakeCategory,
    FakeSteam,
    fake_transport,
    store_page,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence
    from pathlib import Path

    from steam_manager.profiles import OpenProfile

NOW: Final = datetime(2026, 12, 15, 20, 11, 5, tzinfo=UTC)
"""When every write of these tests is answered."""
ADD: Final = Write(WriteAction.WISHLIST_ADD)
"""Adding to the wishlist."""
REMOVE: Final = Write(WriteAction.WISHLIST_REMOVE)
"""Removing from it."""
FOLLOW: Final = Write(WriteAction.FOLLOW)
"""Following."""
RANK: Final = Write(WriteAction.WISHLIST_RANK)
"""Ranking the wishlist: the apps are its whole order."""
PUT: Final = Write(WriteAction.CATEGORY_ADD, category="Co-op")
"""Putting apps in a wishlist category."""
TAKE: Final = Write(WriteAction.CATEGORY_REMOVE, category="Co-op")
"""Taking them out of it."""
SORT: Final = "SetWishlistItemCategoryBulk"
"""The method that does either."""
OFF_WISHLIST: Final = (
    "Nothing to change: 2 apps aren't on the wishlist, so no category can hold them."
)
"""What is told when none of two apps can go in a category."""
ADDED: Final = "2023-11-14 22:13:20"
"""When the recorded wishlist dates app 620."""


@pytest.fixture(name="profile")
def profile_fixture(tmp_path: Path) -> Generator[OpenProfile]:
    """
    Open a profile that knows Portal 2 (620) by name; the recorded wishlist names Portal (400).

    :param tmp_path: The data folder.
    :yield: The open profile.
    """
    with open_profile(portal_profile(tmp_path, INDIVIDUAL_BASE + 1234)) as opened:
        yield opened


def load(profile: OpenProfile, steam: FakeSteam) -> None:
    """
    Load the account's lists as a sync leaves them, then forget what it asked.

    :param profile: The profile.
    :param steam: The fake Steam.
    """
    steps = {Step.WISHLIST, Step.FOLLOWED, Step.IGNORED}
    asyncio.run(sync(profile, fake_transport(steam), steps=steps, access_token=TOKEN))
    steam.asked.clear()


def sorted_wishlist(*apps: int, wishlist: Sequence[int] = (620, 400, 70)) -> FakeSteam:
    r"""
    Fake Steam for a wishlist with one category, Co-op (7).

    :param \*apps: The apps in it.
    :param wishlist: The wishlist's apps.
    :return: The fake Steam.
    """
    return FakeSteam(wishlist=wishlist, categories={7: FakeCategory("Co-op", set(apps))})


def category(steam: FakeSteam, name: str = "Co-op") -> set[int]:
    """
    Tell which apps Steam has in a category.

    :param steam: The fake Steam.
    :param name: The category.
    :return: The apps.
    """
    return next(each.apps for each in (steam.categories or {}).values() if each.name == name)


def applied(
    profile: OpenProfile,
    steam: FakeSteam,
    write: Write,
    appids: Sequence[int],
    progress: Recorder | None = None,
) -> WriteReport:
    """
    Send a write to a fake Steam.

    :param profile: The profile.
    :param steam: The fake Steam.
    :param write: The write.
    :param appids: The apps.
    :param progress: Records its parts, when given.
    :return: The report.
    """
    return asyncio.run(
        apply_write(
            profile,
            fake_transport(steam),
            TOKEN,
            write,
            appids,
            now=lambda: NOW,
            progress=progress or Recorder(),
        )
    )


def logged(profile: OpenProfile) -> list[tuple[str, int, str]]:
    """
    Read the write log.

    :param profile: The profile.
    :return: Each row's action, app and outcome, in order.
    """
    query = select(SteamWrite.action, SteamWrite.appid, SteamWrite.outcome)
    with profile.engine.connect() as connection:
        rows = connection.execute(query.order_by(SteamWrite.writeid))
        return [(row.action, row.appid, row.outcome) for row in rows]


def failing(
    method: str, appid: int, answered: Callable[[], int | httpx2.Response]
) -> Callable[[httpx2.Request], int | httpx2.Response | None]:
    """
    Make a fake Steam answer one app's write in another way.

    :param method: The end of the write's path.
    :param appid: The app.
    :param answered: Gives the answer.
    :return: What :class:`FakeSteam` takes as ``fail``.
    """

    def fail(request: httpx2.Request) -> int | httpx2.Response | None:
        # As a whole number: the random sessionid sent beside it can hold the same digits.
        named = re.search(rf"\b{appid}\b", request.content.decode())
        return answered() if method in request.url.path and named else None

    return fail


WISHLISTED: Final[dict[str, object]] = {
    "rank": 1,
    "priority": 1,
    "date_added": ADDED,
    "wishlist_categories": ["Category 1", "Category 2"],
}
"""What the recorded wishlist holds for app 620."""
UNLISTED: Final[dict[str, object]] = {
    "rank": 2,
    "priority": 2,
    "date_added": "2023-11-15 22:13:20",
    "wishlist_categories": ["Category 1"],
}
"""And for app 400."""


@pytest.mark.parametrize(
    ("write", "changing", "unchanged"),
    [
        (ADD, [Planned(999, None, None)], [620, 400]),
        (
            REMOVE,
            [Planned(620, "Portal 2", WISHLISTED), Planned(400, "Portal", UNLISTED)],
            [999],
        ),
        (FOLLOW, [Planned(999, None, None)], [620, 400]),
        (
            Write(WriteAction.UNFOLLOW),
            [Planned(620, "Portal 2", None), Planned(400, "Portal", None)],
            [999],
        ),
        (
            Write(WriteAction.IGNORE),
            [Planned(400, "Portal", {"reason": "owned elsewhere"}), Planned(999, None, None)],
            [620],
        ),
        (
            Write(WriteAction.IGNORE, IgnoreReason.OWNED_ELSEWHERE),
            [Planned(620, "Portal 2", {"reason": "not interested"}), Planned(999, None, None)],
            [400],
        ),
        (
            Write(WriteAction.UNIGNORE),
            [
                Planned(620, "Portal 2", {"reason": "not interested"}),
                Planned(400, "Portal", {"reason": "owned elsewhere"}),
            ],
            [999],
        ),
    ],
)
def test_plan_splits_what_changes_from_what_is_in_place(
    profile: OpenProfile, write: Write, changing: list[Planned], unchanged: list[int]
) -> None:
    """Each app named once, with what the list holds for it that the change would lose."""
    load(profile, FakeSteam(ignored={620: 0, 400: 2}))

    plan = plan_write(profile.engine, write, [620, 400, 999, 620])

    assert (plan.changing, plan.unchanged) == (changing, unchanged)


def test_plan_names_an_app_as_the_library_does(profile: OpenProfile) -> None:
    """An app the store doesn't name takes the library's name, as in v_games."""
    load(profile, FakeSteam())
    with profile.engine.begin() as connection:
        connection.execute(insert(App).values(appid=999))
        connection.execute(insert(OwnedGame).values(appid=999, library_name="Delisted"))

    plan = plan_write(profile.engine, FOLLOW, [999])

    assert plan.changing == [Planned(999, "Delisted", None)]


@pytest.mark.parametrize(
    ("write", "changing", "unchanged", "off"),
    [
        (PUT, [400], [620], [999]),
        (Write(WriteAction.CATEGORY_ADD, category=" co-OP ", create=True), [400], [620], [999]),
        (TAKE, [620], [400, 999], []),
    ],
)
def test_plan_sorts_the_apps_by_their_category(
    profile: OpenProfile, write: Write, changing: list[int], unchanged: list[int], off: list[int]
) -> None:
    """The plan takes the category's name as Steam has it, its id, and no app off the wishlist."""
    load(profile, sorted_wishlist(620))

    plan = plan_write(profile.engine, write, [620, 400, 999])

    assert [each.appid for each in plan.changing] == changing
    assert (plan.unchanged, plan.off_wishlist) == (unchanged, off)
    assert all(each.before is None for each in plan.changing)
    assert (plan.write.category, plan.write.create, plan.categoryid) == ("Co-op", False, 7)


def test_a_category_is_planned_for_every_catalog_app(profile: OpenProfile) -> None:
    """A wide filter over v_games, few of its apps on the wishlist, doesn't hold up the page."""
    load(profile, sorted_wishlist(620))
    began = time.monotonic()

    plan = plan_write(profile.engine, PUT, range(1, 100_001))

    took = time.monotonic() - began
    assert ([each.appid for each in plan.changing], plan.unchanged) == ([70, 400], [620])
    assert len(plan.off_wishlist) == 99_997
    assert took < 10  # under 1 s, or over 20 s when each app is looked for in a list


def test_only_a_write_told_to_creates_a_category(profile: OpenProfile) -> None:
    """Steam can't delete one, so a name it doesn't have is refused rather than created."""
    load(profile, sorted_wishlist())

    for write in (
        Write(WriteAction.CATEGORY_ADD, category="Duo"),
        Write(WriteAction.CATEGORY_REMOVE, category="Duo"),
        Write(WriteAction.CATEGORY_REMOVE, category="Duo", create=True),  # nothing to take out
    ):
        with pytest.raises(UserDataError, match=r"^no wishlist category is called Duo$"):
            plan_write(profile.engine, write, [620])
    plan = plan_write(
        profile.engine, Write(WriteAction.CATEGORY_ADD, category=" Duo ", create=True), [620]
    )

    assert (plan.write.category, plan.write.create, plan.categoryid) == ("Duo", True, None)
    assert plan.lines() == [
        "Put 1 app in Duo:",
        "  620 Portal 2",
        "It creates the category Duo, which Steam can rename but not delete.",
    ]


def test_a_category_needs_a_name(profile: OpenProfile) -> None:
    """Nothing is created without one."""
    load(profile, sorted_wishlist())

    with pytest.raises(UserDataError, match=r"^a wishlist category needs a name$"):
        plan_write(profile.engine, Write(WriteAction.CATEGORY_ADD, create=True), [620])


def test_a_categorys_preview_counts_the_apps_off_the_wishlist() -> None:
    """They are left out, and the time isn't told: up to 256 apps go in one request."""
    changing = [Planned(appid, f"App {appid}", None) for appid in range(1, 301)]

    lines = WritePlan(PUT, changing, [301, 302], off_wishlist=[999]).lines()

    assert lines[0] == "Put 300 apps in Co-op:"
    assert lines[-3:] == [
        "  ...and 290 more",
        "At the last sync, 2 apps were already in Co-op.",
        "1 app isn't on the wishlist, so no category can hold it.",
    ]


@pytest.mark.parametrize(
    ("unchanged", "off", "lines"),
    [
        (
            [],
            [998, 999],
            ["Nothing to change: 2 apps aren't on the wishlist, so no category can hold them."],
        ),
        (
            [620],
            [999],
            [
                "Nothing to change: at the last sync, 1 app was already in Co-op.",
                "1 app isn't on the wishlist, so no category can hold it.",
            ],
        ),
    ],
)
def test_preview_of_a_category_that_stays_as_it_is(
    unchanged: list[int], off: list[int], lines: list[str]
) -> None:
    """With nothing to put in, the preview says why for every app."""
    assert WritePlan(PUT, [], unchanged, off_wishlist=off).lines() == lines


def test_preview_names_ten_apps_and_the_time() -> None:
    """A long preview names ten apps, then counts the rest, those without a name and the time."""
    changing = [Planned(appid, f"App {appid}", None) for appid in range(1, 298)]
    changing += [Planned(appid, None, None) for appid in (298, 299, 300)]

    lines = WritePlan(ADD, changing, [301]).lines()

    assert lines == [
        "Add 300 apps to the wishlist:",
        *(f"  {appid} App {appid}" for appid in range(1, 11)),
        "  ...and 290 more",
        "At the last sync, 1 app was already on the wishlist.",
        "3 of them have no name in the database.",
        "It takes about 5 minutes, at one app a second.",
    ]


def test_preview_warns_that_a_removal_loses_the_date_added() -> None:
    """A removal's preview says what each app loses, and that Steam won't give it back."""
    bare: dict[str, object] = {
        "rank": 7,
        "priority": None,
        "date_added": None,
        "wishlist_categories": [],
    }

    lines = WritePlan(
        REMOVE, [Planned(620, "Portal 2", WISHLISTED), Planned(400, None, bare)], []
    ).lines()

    assert lines == [
        "Remove 2 apps from the wishlist:",
        "  620 Portal 2, rank 1, added 2023-11-14, in Category 1, Category 2",
        "  400 (not fetched yet), unranked",
        "1 of them has no name in the database.",
        (
            "Steam forgets each one's rank, date and categories: added back, it comes unranked, "
            "dated that day."
        ),
    ]


def test_a_removals_rank_is_the_one_the_stores_page_shows(profile: OpenProfile) -> None:
    """Steam's numbers skip some: the app numbered 7 is third, and the log keeps both."""
    load(profile, FakeSteam(wishlist={620: 1, 400: 2, 70: 7}))

    (planned,) = plan_write(profile.engine, REMOVE, [70]).changing

    assert planned.before is not None
    assert (planned.before["rank"], planned.before["priority"]) == (3, 7)
    assert "rank 3" in planned.line()


def test_preview_names_a_category_without_a_name() -> None:
    """A wishlist category Steam sent no name for is told as one, not as None."""
    before: dict[str, object] = {
        "rank": 3,
        "priority": 3,
        "date_added": None,
        "wishlist_categories": [None, "Co-op"],
    }

    line = Planned(620, "Portal 2", before).line()

    assert line == "620 Portal 2, rank 3, in a category without a name, Co-op"


def test_preview_tells_why_an_app_is_ignored() -> None:
    """An app ignored for another reason shows the one it would lose."""
    planned = Planned(620, "Portal 2", {"reason": "not interested"})

    lines = WritePlan(
        Write(WriteAction.IGNORE, IgnoreReason.OWNED_ELSEWHERE), [planned], []
    ).lines()

    assert lines == [
        "Ignore 1 app as owned elsewhere:",
        "  620 Portal 2, ignored as not interested",
    ]


def test_preview_of_no_change_says_so() -> None:
    """With every app in place already, the preview has one line."""
    plan = WritePlan(FOLLOW, [], [620, 400])

    assert plan.lines() == ["Nothing to change: at the last sync, 2 apps were already followed."]


PUZZLE: Final = 1664
"""The id of the tag Puzzle, which Steam lists and Portal 2 (620) shows."""
APPLY: Final = Write(WriteAction.TAG_ADD, tag="Puzzle")
"""Applying a tag."""
WITHDRAW: Final = Write(WriteAction.TAG_REMOVE, tag="Puzzle")
"""Taking it back."""
REPORT: Final = Write(WriteAction.TAG_REPORT, tag="Puzzle")
"""Reporting it as wrong."""
UNREPORT: Final = Write(WriteAction.TAG_UNREPORT, tag="Puzzle")
"""Taking the report back."""
VOTED: Final = {400: {"Puzzle": "applied"}, 70: {"Puzzle": "reported"}}
"""The user's own tags on two apps: one applied to Portal, and reported on Half-Life (70)."""


def show_tag(profile: OpenProfile, appid: int, tagid: int) -> None:
    """
    Have an app show a tag, as its full entry would bring it.

    :param profile: The profile.
    :param appid: The app.
    :param tagid: The tag.
    """
    with profile.engine.begin() as connection:
        connection.execute(insert(AppTag), [{"appid": appid, "tagid": tagid, "weight": 1}])


def load_tags(profile: OpenProfile, steam: FakeSteam, *appids: int) -> None:
    r"""
    Load Steam's tags, and the user's own on some apps, then forget what it asked.

    :param profile: The profile.
    :param steam: The fake Steam.
    :param \*appids: The apps whose pages are read.
    """
    steps = {Step.LOOKUPS, Step.APPLIED_TAGS}
    transport = fake_transport(steam)
    asyncio.run(sync(profile, transport, steps=steps, access_token=TOKEN, apps=appids))
    steam.asked.clear()


def votes_sent(steam: FakeSteam) -> list[dict[str, object]]:
    """
    List the changes to tags a fake Steam was sent.

    :param steam: The fake Steam.
    :return: Each one's fields but its session, in order.
    """
    return [
        {name: value for name, value in fields.items() if name != "sessionid"}
        for path, fields in steam.asked
        if path == "/tagdata/tagapp"
    ]


@pytest.mark.parametrize(
    ("write", "changing", "unchanged", "without_tag"),
    [
        (APPLY, {620: None, 70: {"vote": "reported"}, 999: None}, [400], []),
        (WITHDRAW, {400: None, 999: None}, [620, 70], []),
        (REPORT, {620: None, 999: None}, [70], [400]),
        (UNREPORT, {70: None, 999: None}, [620, 400], []),
    ],
)
def test_plan_of_a_tag_goes_by_what_the_user_said_of_it(
    profile: OpenProfile,
    write: Write,
    changing: dict[int, object],
    unchanged: list[int],
    without_tag: list[int],
) -> None:
    """A tag is applied, reported or neither; an app never read (999) may be any of them."""
    load_tags(profile, FakeSteam(votes=VOTED), 620, 400, 70)
    show_tag(profile, 400, 19)  # Action, so it is known not to show Puzzle

    plan = plan_write(profile.engine, write, [620, 400, 70, 999, 620])

    assert {each.appid: each.before for each in plan.changing} == changing
    assert (plan.unchanged, plan.without_tag) == (unchanged, without_tag)
    assert (plan.unread, plan.untold) == (1, int(write is REPORT))
    assert plan.write.tagid == PUZZLE


def test_a_report_replaces_a_tag_applied(profile: OpenProfile) -> None:
    """The preview and the log keep that the tag was applied."""
    load_tags(profile, FakeSteam(votes={620: {"Puzzle": "applied"}}), 620)

    plan = plan_write(profile.engine, REPORT, [620])

    assert plan.changing == [Planned(620, "Portal 2", {"vote": "applied"})]
    assert plan.lines() == [
        "Report the tag Puzzle as wrong on 1 app:",
        "  620 Portal 2, which you applied it to",
        "On 1 of them this replaces the tag you applied.",
        "A report is a public vote: Steam counts it against the tag everyone sees on the app.",
    ]


def test_a_tags_preview_says_what_the_run_will_find_out(profile: OpenProfile) -> None:
    """It tells a report replaced, the apps never read, and that a tag is a public vote."""
    load_tags(profile, FakeSteam(votes=VOTED), 620, 400, 70)

    lines = plan_write(profile.engine, APPLY, [620, 70, 400, 998, 999]).lines()

    assert lines == [
        "Apply the tag Puzzle to 4 apps:",
        "  620 Portal 2",
        "  70 Half-Life, which you reported it on",
        "  998 (not fetched yet)",
        "  999 (not fetched yet)",
        "At the last sync, 1 app was already tagged Puzzle by you.",
        "2 of them have no name in the database.",
        (
            "2 of the apps to change were never read for your tags: the run reads each app's "
            "store page first, and sends only what changes. Where it finds your report of it, "
            "this replaces it."
        ),
        "On 1 of them this replaces your report of it.",
        "A tag is a public vote: Steam counts it in the tags everyone sees on the app.",
    ]


def test_a_report_tells_the_apps_whose_tags_arent_known(profile: OpenProfile) -> None:
    """An app never fetched in full may show the tag: it isn't said to lack it."""
    load_tags(profile, FakeSteam(), 620, 999)

    lines = plan_write(profile.engine, REPORT, [620, 999]).lines()

    assert "Report the tag Puzzle as wrong on 2 apps:" in lines
    assert "The database has no tags for 1 of them: Steam may refuse the report there." in lines


def test_a_vote_replaced_is_told_beyond_the_apps_named(profile: OpenProfile) -> None:
    """Ten apps are named, so the count tells the report that the twelfth would lose."""
    steam = FakeSteam(votes={appid: {"Puzzle": "reported"} for appid in (12, 13)})
    load_tags(profile, steam, *range(1, 14))

    lines = plan_write(profile.engine, APPLY, range(1, 14)).lines()

    assert "which you reported it on" not in " ".join(lines)
    assert "On 2 of them this replaces your report of it." in lines


def test_a_tag_run_takes_three_requests_an_app() -> None:
    """The time told counts each app's page, read before and after, and those that don't change."""
    changing = [Planned(appid, f"App {appid}", None) for appid in range(1, 101)]

    assert WritePlan(WITHDRAW, changing, []).lines()[-1] == (
        "It takes about 8 minutes, as each app's store page is read before and after."
    )
    assert "minutes" not in WritePlan(WITHDRAW, changing[:13], []).lines()[-1]
    assert "about 6 minutes" in WritePlan(WITHDRAW, changing[:1], [*range(200, 420)]).lines()[-1]


@pytest.mark.parametrize(
    ("unchanged", "without_tag", "lines"),
    [
        (
            [],
            [998, 999],
            ["Nothing to change: 2 apps don't show the tag Puzzle, so there is none to report."],
        ),
        (
            [70],
            [999],
            [
                (
                    "Nothing to change: at the last sync, 1 app was already reported as wrongly "
                    "tagged Puzzle."
                ),
                "1 app doesn't show the tag Puzzle, so there is none to report.",
            ],
        ),
    ],
    ids=["none shows it", "one reported already"],
)
def test_preview_of_a_report_with_nothing_to_report(
    unchanged: list[int], without_tag: list[int], lines: list[str]
) -> None:
    """The store's page offers to report only a tag it shows, so the others are left out."""
    assert WritePlan(REPORT, [], unchanged, without_tag=without_tag).lines() == lines


def test_a_tag_goes_by_the_name_steam_gives_it(profile: OpenProfile) -> None:
    """Another case of a name finds the tag, and creates none."""
    load_tags(profile, FakeSteam())

    plan = plan_write(
        profile.engine, Write(WriteAction.TAG_ADD, tag=" puzzle ", create=True), [620]
    )

    assert (plan.write.tag, plan.write.create, plan.write.tagid) == ("Puzzle", False, PUZZLE)


def test_one_of_two_tags_with_a_name_goes_by_its_number(profile: OpenProfile) -> None:
    """In some languages two tags share a name: the run sends the one that was meant."""
    steam = FakeSteam()
    load_tags(profile, steam)
    with profile.engine.begin() as connection:
        connection.exec_driver_sql("UPDATE tag SET name = 'Puzzle' WHERE tagid = 19")

    plan = plan_write(profile.engine, Write(WriteAction.TAG_ADD, tag="19"), [620])
    report = applied(profile, steam, plan.write, [620])

    assert plan.lines()[0] == "Apply the tag Puzzle to 1 app:"
    assert votes_sent(steam) == [{"appid": "620", "tag": "Puzzle", "tagid": "19"}]
    assert report.done == [620]


def test_only_a_tag_write_told_to_takes_a_new_name(profile: OpenProfile) -> None:
    """A mistyped name would be a new tag for everyone to see, so it is refused."""
    load_tags(profile, FakeSteam())

    with pytest.raises(UserDataError, match=r"^Steam lists no tag called Puzle$") as caught:
        plan_write(profile.engine, Write(WriteAction.TAG_ADD, tag="Puzle"), [620])
    assert caught.value.advice == "add --create to apply it all the same"
    for action in (WriteAction.TAG_REMOVE, WriteAction.TAG_REPORT, WriteAction.TAG_UNREPORT):
        with pytest.raises(UserDataError, match=r"none read so far is yours$") as caught:
            plan_write(profile.engine, Write(action, tag="Puzle", create=True), [620])
        assert not caught.value.advice
    with pytest.raises(UserDataError, match=r"^a tag needs a name$"):
        plan_write(profile.engine, Write(WriteAction.TAG_ADD, create=True), [620])

    plan = plan_write(
        profile.engine, Write(WriteAction.TAG_ADD, tag=" Puzle ", create=True), [620]
    )

    assert (plan.write.tag, plan.write.create, plan.write.tagid) == ("Puzle", True, None)
    assert plan.lines()[-2:] == [
        "Steam lists no tag called Puzle: this may add it for everyone to see.",
        "A tag is a public vote: Steam counts it in the tags everyone sees on the app.",
    ]


def test_a_tag_is_planned_for_every_catalog_app(profile: OpenProfile) -> None:
    """A wide filter doesn't hold up the page."""
    load_tags(profile, FakeSteam(votes=VOTED), 400)
    show_tag(profile, 400, 19)
    began = time.monotonic()

    plan = plan_write(profile.engine, REPORT, range(1, 100_001))

    took = time.monotonic() - began
    assert (len(plan.changing), plan.untold, plan.without_tag) == (99_999, 99_998, [400])
    assert took < 10  # over 20 s when each app is looked for in a list


def test_a_tag_goes_only_where_the_page_lacks_it(profile: OpenProfile) -> None:
    """The run reads every app's page, sends what still changes, and reads those pages again."""
    steam = FakeSteam(votes={400: {"Puzzle": "applied"}, 620: {"Puzzle": "reported"}})
    load_tags(profile, steam)

    report = applied(profile, steam, APPLY, [620, 400])

    assert steam.pages_asked() == [400, 620, 620]
    assert votes_sent(steam) == [{"appid": "620", "tag": "Puzzle", "tagid": "1664"}]
    assert steam.votes == {400: {"Puzzle": "applied"}, 620: {"Puzzle": "applied"}}
    assert (report.done, report.unchanged, report.complete) == ([620], [400], True)
    assert report.lines() == [
        "Applied the tag Puzzle to 1 app.",
        "On 1 app this replaced your report of it.",
        "1 app was already tagged Puzzle by you.",
    ]
    with profile.engine.connect() as connection:
        (row,) = connection.execute(select(SteamWrite.__table__)).all()
    assert (row.action, row.appid, row.outcome, row.tag) == ("tag add", 620, "done", "Puzzle")
    assert (json.loads(row.before), row.category) == ({"vote": "reported"}, None)


@pytest.mark.parametrize(
    ("write", "vote", "fields", "left"),
    [
        (WITHDRAW, "applied", {"withdraw": "1"}, {}),
        (REPORT, None, {"reporttype": "2"}, {"Puzzle": "reported"}),
        (UNREPORT, "reported", {"withdraw": "1"}, {}),
    ],
    ids=["withdraw", "report", "unreport"],
)
def test_each_change_to_a_tag_is_sent(
    profile: OpenProfile,
    write: Write,
    vote: str | None,
    fields: dict[str, str],
    left: dict[str, str],
) -> None:
    """Withdrawing takes back a tag and a report alike, and the page then shows it."""
    steam = FakeSteam(votes={620: {"Puzzle": vote}} if vote else {})
    load_tags(profile, steam)

    report = applied(profile, steam, write, [620])

    assert votes_sent(steam) == [{"appid": "620", "tag": "Puzzle", "tagid": "1664"} | fields]
    assert steam.votes[620] == left
    assert (report.done, report.complete) == ([620], True)


@pytest.mark.parametrize("known", [True, False])
def test_an_app_whose_page_cant_be_read_isnt_sent(profile: OpenProfile, *, known: bool) -> None:
    """What it holds isn't known, even when an older sync read it; the others go on."""
    steam = FakeSteam()
    load_tags(profile, steam, *([400] if known else []))
    steam.fail = lambda request: 302 if request.url.path == "/app/400/" else None

    report = applied(profile, steam, APPLY, [400, 620])

    assert [fields["appid"] for fields in votes_sent(steam)] == ["620"]
    assert (report.done, report.failed, report.unsent) == ([620], [], 1)
    assert report.lines() == ["Applied the tag Puzzle to 1 app.", "1 app wasn't sent."]
    assert not report.complete
    assert ["/app/400/" in line for line in report.fetches.failed] == [True]


@pytest.mark.parametrize("answer", [302, 200], ids=["no page", "signed out"])
def test_a_run_that_reads_no_page_sends_nothing(profile: OpenProfile, answer: int) -> None:
    """Without one page read, no app is called unchanged: none was sent."""
    steam = FakeSteam()
    load_tags(profile, steam)
    page = "<script>g_AccountID = 0;</script>"
    steam.fail = lambda request: (
        httpx2.Response(answer, html=page) if request.url.path.startswith("/app/") else None
    )

    report = applied(profile, steam, APPLY, [400, 620])

    assert votes_sent(steam) == []
    assert (report.unsent, report.lines()) == (2, ["2 apps weren't sent."])
    assert not report.complete


def test_a_store_that_stops_between_pages_is_sent_nothing(profile: OpenProfile) -> None:
    """The host takes nothing more, so no app is logged as sent, even those already read."""
    steam = FakeSteam()
    load_tags(profile, steam)
    steam.fail = lambda request: (
        httpx2.Response(429, headers={"Retry-After": "7200"})
        if request.url.path == "/app/620/"
        else None
    )

    report = applied(profile, steam, APPLY, [400, 620])

    assert (votes_sent(steam), logged(profile)) == ([], [])
    assert (report.unsent, len(report.fetches.stopped)) == (2, 1)


def test_a_sign_out_between_pages_sends_nothing(profile: OpenProfile) -> None:
    """The token that a page refused would be refused by every change too."""
    steam = FakeSteam()
    load_tags(profile, steam)
    page = httpx2.Response(200, html="<script>g_AccountID = 0;</script>")
    steam.fail = lambda request: page if request.url.path == "/app/620/" else None

    report = applied(profile, steam, APPLY, [400, 620])

    assert (votes_sent(steam), logged(profile)) == ([], [])
    assert (report.unsent, report.complete) == (2, False)


def test_a_tag_the_page_doesnt_show_is_told(profile: OpenProfile) -> None:
    """Steam said yes, and the page read right after doesn't have the tag: try again."""
    answer = httpx2.Response(200, json={"tagid": PUZZLE, "name": "Puzzle"})
    steam = FakeSteam()
    load_tags(profile, steam)
    steam.fail = failing("tagapp", 620, lambda: answer)

    report = applied(profile, steam, APPLY, [620, 400])

    assert (report.done, report.failed, report.misplaced) == ([620, 400], [], 1)
    assert report.lines()[-1] == (
        "Steam doesn't show 1 app tagged Puzzle by you, though it took the change: try again."
    )
    assert not report.complete


def test_a_tag_isnt_blamed_on_a_page_not_read_again(profile: OpenProfile) -> None:
    """An app whose page fails after the change is reported as that alone; the other is checked."""
    steam = FakeSteam()
    load_tags(profile, steam)
    steam.fail = lambda request: (
        302 if request.url.path == "/app/400/" and votes_sent(steam) else None
    )

    report = applied(profile, steam, APPLY, [400, 620])

    assert (report.done, report.misplaced) == ([400, 620], 0)
    assert len(report.fetches.failed) == 1
    assert not report.complete


def test_a_lock_after_a_tag_went_blames_no_app(profile: OpenProfile) -> None:
    """A page read again but never loaded tells nothing, so no app is said to lack the tag."""
    steam = FakeSteam()
    load_tags(profile, steam)
    event.listen(
        profile.engine,
        "checkout",
        lambda connection, *_: connection.execute("PRAGMA busy_timeout = 0"),
    )

    with ExitStack() as held:
        locks = iter([write_locked(profile.folder / DATABASE_FILE)])

        def fail(request: httpx2.Request) -> None:
            if votes_sent(steam) and request.url.path == "/app/620/":
                for lock in locks:
                    held.enter_context(lock)

        steam.fail = fail
        report = applied(profile, steam, APPLY, [620])

    assert report.lines() == ["Applied the tag Puzzle to 1 app."]
    assert logged(profile) == [("tag add", 620, "done")]
    assert report.fetches.stopped == ["another program is writing this profile's files"]
    assert (report.misplaced, report.complete) == (0, False)


def test_an_app_whose_tags_no_model_reads_isnt_sent(profile: OpenProfile) -> None:
    """Its page came, but what it says isn't known; the others go on."""
    steam = FakeSteam()
    load_tags(profile, steam)
    odd = httpx2.Response(200, html=store_page(400, [{"name": "Puzzle"}]))
    steam.fail = lambda request: odd if request.url.path == "/app/400/" else None

    report = applied(profile, steam, APPLY, [400, 620])

    assert [fields["appid"] for fields in votes_sent(steam)] == ["620"]
    assert (report.done, report.unsent, report.complete) == ([620], 1, False)


def page_and_vote_order(steam: FakeSteam) -> list[tuple[str, int]]:
    """
    List the store pages a fake Steam was asked for and the votes it was sent, in order.

    :param steam: The fake Steam.
    :return: Each as ``page`` or ``vote``, with its app.
    """
    return [
        ("vote", int(fields["appid"]))
        if path == "/tagdata/tagapp"
        else ("page", int(path.split("/")[2]))
        for path, fields in steam.asked
        if path == "/tagdata/tagapp" or (path.startswith("/app/") and not path.endswith("/v2"))
    ]


def test_a_tag_run_goes_a_batch_at_a_time(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each batch's pages are read, its votes sent and its pages read again before the next's."""
    monkeypatch.setattr(writes, "TAG_BATCH", 2)
    steam = FakeSteam()
    load_tags(profile, steam)

    report = applied(profile, steam, APPLY, [70, 400, 620])

    first, second = [("page", 70), ("page", 400)], [("page", 620)]
    assert page_and_vote_order(steam) == [
        *first,
        ("vote", 70),
        ("vote", 400),
        *first,
        *second,
        ("vote", 620),
        *second,
    ]
    assert (report.done, report.unsent, report.complete) == ([70, 400, 620], 0, True)


def test_ten_refusals_across_batches_stop_a_tag_run(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steam's refusals count on from one batch to the next; the tenth in a row ends the run."""
    monkeypatch.setattr(writes, "TAG_BATCH", 4)
    steam = FakeSteam()
    load_tags(profile, steam)
    refused = httpx2.Response(500, json="15")
    steam.fail = lambda request: refused if request.url.path == "/tagdata/tagapp" else None
    apps = list(range(1001, 1017))

    report = applied(profile, steam, APPLY, apps)

    assert len(votes_sent(steam)) == 10
    assert not set(steam.pages_asked()).intersection(apps[12:])
    assert (len(report.failed), report.unsent) == (10, 6)
    assert report.fetches.stopped == [
        "Steam refused 10 changes in a row, the last one with: EResult 15"
    ]


def test_a_new_tag_keeps_its_id_across_batches(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tag the first batch created goes by Steam's id, though no page read since names it."""
    monkeypatch.setattr(writes, "TAG_BATCH", 1)
    steam = FakeSteam()
    load_tags(profile, steam)
    odd = httpx2.Response(200, html=store_page(400, [{"name": "Portals"}]))
    steam.fail = lambda request: (
        odd if request.url.path == "/app/400/" and votes_sent(steam) else None
    )

    report = applied(
        profile, steam, Write(WriteAction.TAG_ADD, tag="Portals", create=True), [400, 620]
    )

    first, second = votes_sent(steam)
    assert "tagid" not in first
    assert second["tagid"] == str(steam.tags["Portals"])
    assert report.done == [400, 620]


def test_a_tag_runs_counts_add_up_across_batches(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The summary counts what every batch found in place, replaced, or saw unchanged after it."""
    monkeypatch.setattr(writes, "TAG_BATCH", 1)
    reported = {"Puzzle": "reported"}
    steam = FakeSteam(votes={400: {"Puzzle": "applied"}, 70: dict(reported), 620: dict(reported)})
    load_tags(profile, steam)
    taken = {"name": "Puzzle", "tagid": PUZZLE, "withdraw": False, "is_reported": False}
    # Steam says it took 70's vote, and its page goes on showing the report.
    steam.fail = failing("tagapp", 70, lambda: httpx2.Response(200, json=taken))

    report = applied(profile, steam, APPLY, [400, 70, 620])

    assert (report.done, report.unchanged) == ([70, 620], [400])
    assert (report.replaced, report.misplaced, report.complete) == (2, 1, False)


def test_a_report_counts_the_apps_without_the_tag_of_every_batch(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app of an earlier batch that doesn't show the tag is still told at the end."""
    monkeypatch.setattr(writes, "TAG_BATCH", 1)
    steam = FakeSteam()
    load_tags(profile, steam)
    show_tag(profile, 400, 19)

    report = applied(profile, steam, REPORT, [400, 620])

    assert (report.done, report.without_tag) == ([620], [400])


def test_a_new_tag_takes_the_id_steam_gives_it(profile: OpenProfile) -> None:
    """The first app's answer names the tag, so that the next ones are sent the same."""
    steam = FakeSteam()
    load_tags(profile, steam)

    report = applied(
        profile, steam, Write(WriteAction.TAG_ADD, tag="Portals", create=True), [620, 400]
    )

    first, second = votes_sent(steam)
    assert "tagid" not in first
    assert second["tagid"] == str(steam.tags["Portals"])
    assert (report.done, report.misplaced, report.complete) == ([620, 400], 0, True)


def test_a_refused_tag_is_logged_and_tried_for_the_next_app(profile: OpenProfile) -> None:
    """Steam's refusal names its number, and says nothing of a wishlist category."""
    steam = FakeSteam()
    load_tags(profile, steam)
    steam.fail = failing("tagapp", 620, lambda: httpx2.Response(500, json="15"))

    report = applied(
        profile, steam, Write(WriteAction.TAG_ADD, tag="Portals", create=True), [620, 400]
    )

    assert report.lines() == [
        "Applied the tag Portals to 1 app.",
        "1 app failed: 620 Portal 2 (EResult 15).",
    ]
    assert logged(profile) == [
        ("tag add", 620, "failed: EResult 15"),
        ("tag add", 400, "done"),
    ]


def test_a_tag_gone_since_the_preview_changes_nothing(profile: OpenProfile) -> None:
    """A tag known only from an app that had it, and no longer does, can't be named: it is told."""
    steam = FakeSteam()
    steam.tags["Portals"] = 900_000
    steam.votes = {620: {"Portals": "applied"}}
    load_tags(profile, steam, 620)
    steam.votes = {}

    report = applied(profile, steam, Write(WriteAction.TAG_REMOVE, tag="Portals"), [620])

    assert (votes_sent(steam), report.lines()) == ([], ["1 app wasn't sent."])
    assert report.fetches.stopped == [
        "Steam lists no tag called Portals, and none read so far is yours"
    ]
    assert not report.complete


def test_a_report_leaves_out_the_apps_without_the_tag(profile: OpenProfile) -> None:
    """The run says so, and sends the others."""
    steam = FakeSteam()
    load_tags(profile, steam)
    show_tag(profile, 400, 19)

    report = applied(profile, steam, REPORT, [620, 400])

    assert [fields["appid"] for fields in votes_sent(steam)] == ["620"]
    assert report.lines() == [
        "Reported the tag Puzzle as wrong on 1 app.",
        "1 app doesn't show the tag Puzzle, so there is none to report.",
    ]


def test_apply_fetches_before_and_after_and_logs_each_app(profile: OpenProfile) -> None:
    """The list is fetched, each app sent and logged with what it lost, the list fetched again."""
    steam = FakeSteam(wishlist=[620, 400, 70])
    load(profile, steam)
    progress = Recorder()

    report = applied(profile, steam, REMOVE, [620, 400, 10], progress)

    # The last one is asked until a page adds nothing.
    fetch = ["GetWishlist", "GetWishlistCategories", *["GetWishlistSortedFiltered"] * 2]
    assert steam.methods() == [*fetch, *["RemoveFromWishlist"] * 2, *fetch]
    assert steam.wishlist == [70]
    assert (report.done, report.unchanged) == ([620, 400], [10])
    assert (report.failed, report.unsent) == ([], 0)
    assert report.fetches.fetched["wishlist"] == 2
    assert (progress.totals["wishlist remove"], progress.done["wishlist remove"]) == (2, 2)
    with profile.engine.connect() as connection:
        rows = connection.exec_driver_sql("SELECT * FROM steam_write ORDER BY writeid").all()
    assert [tuple(row)[:6] for row in rows] == [
        (1, "2026-12-15 20:11:05", "wishlist remove", 620, None, "done"),
        (2, "2026-12-15 20:11:05", "wishlist remove", 400, None, "done"),
    ]
    assert json.loads(rows[0].before) == {
        "rank": 1,
        "priority": 1,
        "date_added": ADDED,
        "wishlist_categories": ["Category 1", "Category 2"],
    }
    assert not plan_write(profile.engine, REMOVE, [620, 400]).changing


@pytest.mark.parametrize(
    ("write", "followed", "ignored", "reason"),
    [
        (ADD, [], {}, None),
        (FOLLOW, [620], {}, None),
        (Write(WriteAction.UNFOLLOW), [], {}, None),
        (Write(WriteAction.IGNORE), [], {620: 0}, "not interested"),
        (
            Write(WriteAction.IGNORE, IgnoreReason.OWNED_ELSEWHERE),
            [],
            {620: 2},
            "owned elsewhere",
        ),
        (Write(WriteAction.UNIGNORE), [], {}, None),
    ],
)
def test_apply_sends_each_action(
    profile: OpenProfile,
    write: Write,
    followed: list[int],
    ignored: dict[int, int],
    reason: str | None,
) -> None:
    """Every action changes its own list on Steam, and the log keeps an ignore's reason."""
    steam = FakeSteam(
        wishlist=[],
        followed=[620] if write.action is WriteAction.UNFOLLOW else [],
        ignored=[620] if write.action is WriteAction.UNIGNORE else [],
    )
    load(profile, steam)

    report = applied(profile, steam, write, [620])

    assert report.done == [620]
    assert steam.wishlist == ([620] if write is ADD else [])
    assert steam.followed == followed
    assert steam.ignored == ignored
    with profile.engine.connect() as connection:
        assert connection.scalar(select(SteamWrite.reason)) == reason


def test_a_refused_app_is_logged_and_the_rest_go_on(profile: OpenProfile) -> None:
    """An app Steam refuses, or a request that fails, is logged and told; the others are sent."""
    refused = failing("followgame", 999, lambda: httpx2.Response(404, text="null"))
    broken = failing("followgame", 620, lambda: 403)
    steam = FakeSteam(followed=[], fail=lambda request: refused(request) or broken(request))
    load(profile, steam)

    report = applied(profile, steam, FOLLOW, [999, 620, 400])

    assert logged(profile) == [
        ("follow", 999, "failed: no such app"),
        ("follow", 620, "failed: HTTP 403"),
        ("follow", 400, "done"),
    ]
    assert report.lines()[:2] == [
        "Followed 1 app.",
        "2 apps failed: 999 (not fetched yet) (no such app), 620 Portal 2 (HTTP 403).",
    ]
    assert not report.complete


@pytest.mark.parametrize(
    ("method", "refusal", "sent", "stopped"),
    [
        (
            "AddToWishlist",
            lambda: httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "84"}),
            10,
            ["Steam refused 10 changes in a row, the last one with: EResult 84"],
        ),
        ("followgame", lambda: httpx2.Response(500, json=False), 12, []),
        ("followgame", lambda: httpx2.Response(404, text="null"), 12, []),
        (
            "AddToWishlist",
            lambda: httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "2"}),
            12,
            [],
        ),
    ],
)
def test_ten_refusals_in_a_row_end_the_run(
    profile: OpenProfile,
    method: str,
    refusal: Callable[[], httpx2.Response],
    sent: int,
    stopped: list[str],
) -> None:
    """A refusal of every change, as a rate limit's, ends a run; one of one app alone doesn't."""
    steam = FakeSteam(
        wishlist=[],
        followed=[],
        fail=lambda request: refusal() if method in request.url.path else None,
    )
    write = ADD if method == "AddToWishlist" else FOLLOW
    load(profile, steam)

    report = applied(profile, steam, write, range(1, 13))

    assert steam.methods().count(method) == sent
    assert (len(report.failed), report.unsent) == (sent, 12 - sent)
    assert report.fetches.stopped == stopped
    assert not report.complete


def test_a_category_takes_256_apps_a_request(profile: OpenProfile) -> None:
    """300 apps go in two requests, and the second names the category by the id Steam gave it."""
    apps = range(1, 301)
    steam = sorted_wishlist(wishlist=apps)
    load(profile, steam)
    progress = Recorder()

    write = Write(WriteAction.CATEGORY_ADD, category="Duo", create=True)
    report = applied(profile, steam, write, apps, progress)

    sent = [params["input_json"] for path, params in steam.asked if SORT in path]
    assert [len(each["appids"]) for each in sent] == [256, 44]
    assert [(each.get("category_name"), each.get("categoryid")) for each in sent] == [
        ("Duo", None),
        (None, "8"),
    ]
    assert category(steam, "Duo") == set(apps)
    assert (report.complete, report.done) == (True, list(apps))
    assert report.lines() == ["Put 300 apps in Duo."]
    assert (progress.totals["category add"], progress.done["category add"]) == (300, 300)
    assert {outcome for *_, outcome in logged(profile)} == {"done"}
    with profile.engine.connect() as connection:
        assert set(connection.scalars(select(SteamWrite.category))) == {"Duo"}
        assert set(connection.scalars(select(SteamWrite.before))) == {None}


def test_a_known_category_goes_by_its_id(profile: OpenProfile) -> None:
    """Sent by name, Steam could create a second one, which nothing can delete."""
    steam = sorted_wishlist()
    load(profile, steam)

    write = Write(WriteAction.CATEGORY_ADD, category="co-op", create=True)
    report = applied(profile, steam, write, [620])

    sent = [params["input_json"] for path, params in steam.asked if SORT in path]
    assert sent == [{"appids": [620], "categoryid": "7", "remove": False}]
    assert report.complete


@pytest.mark.parametrize(
    "refused", ["GetWishlist/", "GetWishlistCategories/", "GetWishlistSortedFiltered/"]
)
def test_a_list_steam_refuses_to_give_isnt_empty(profile: OpenProfile, refused: str) -> None:
    """A refusal comes as a 200 without a list: read as an empty one, it would create a second."""
    load(profile, FakeSteam(wishlist=[620], categories={}))
    steam = sorted_wishlist()
    limited = httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "84"})
    steam.fail = lambda request: limited if refused in request.url.path else None

    write = Write(WriteAction.CATEGORY_ADD, category="Co-op", create=True)
    report = applied(profile, steam, write, [620])

    assert SORT not in steam.methods()
    assert (report.unsent, report.complete) == (1, False)
    assert len(steam.categories or {}) == 1


def test_a_failed_creation_ends_the_run(profile: OpenProfile) -> None:
    """Its answer may be what was lost: asked by name again, Steam could create it twice."""
    apps = range(1, 301)
    steam = sorted_wishlist(wishlist=apps)
    steam.fail = lambda request: 500 if SORT in request.url.path else None
    load(profile, steam)

    write = Write(WriteAction.CATEGORY_ADD, category="Duo", create=True)
    report = applied(profile, steam, write, apps)

    assert steam.methods().count(SORT) == 1
    assert (len(report.failed), report.unsent, report.complete) == (256, 44, False)
    assert report.lines()[-2:] == [
        "44 apps to go in Duo weren't sent.",
        "Steam may have created the category Duo all the same: trying again uses it if so.",
    ]
    assert {outcome for *_, outcome in logged(profile)} == {"failed: HTTP 500"}


@pytest.mark.parametrize(
    ("headers", "said"),
    [
        ({"x-eresult": "8"}, ["1 app to go in Duo failed: 620 Portal 2 (EResult 8)."]),
        (
            {},
            [
                "1 app to go in Duo failed: 620 Portal 2 (no EResult).",
                (
                    "Steam may have created the category Duo all the same: trying again uses it "
                    "if so."
                ),
            ],
        ),
        (
            {"x-eresult": "1"},
            [
                "1 app to go in Duo failed: 620 Portal 2 (no category in the answer).",
                (
                    "Steam may have created the category Duo all the same: trying again uses it "
                    "if so."
                ),
            ],
        ),
    ],
)
def test_a_creation_steam_refuses_outright_made_no_category(
    profile: OpenProfile, headers: dict[str, str], said: list[str]
) -> None:
    """A refusal doesn't send the user to look for one; a yes or no word that names none does."""
    steam = sorted_wishlist()
    answer = httpx2.Response(200, json={"response": {}}, headers=headers)
    steam.fail = lambda request: answer if SORT in request.url.path else None
    load(profile, steam)

    write = Write(WriteAction.CATEGORY_ADD, category="Duo", create=True)
    report = applied(profile, steam, write, [620])

    assert report.lines() == said


def test_an_app_steam_passes_over_fails_alone(profile: OpenProfile) -> None:
    """The rest of its request is done, and the log tells them apart."""
    steam = sorted_wishlist(620)
    load(profile, steam)

    def passing_over(request: httpx2.Request) -> None:
        if SORT in request.url.path:
            steam.wishlist = [620, 70]  # 400 was bought since the list was fetched

    steam.fail = passing_over

    report = applied(profile, steam, PUT, [620, 400, 70, 999])

    assert logged(profile) == [
        ("category add", 400, "failed: off the wishlist, or in too many categories"),
        ("category add", 70, "done"),
    ]
    assert report.lines() == [
        "Put 1 app in Co-op.",
        "1 app was already in Co-op.",
        "1 app isn't on the wishlist, so no category can hold it.",
        "1 app to go in Co-op failed: 400 Portal (off the wishlist, or in too many categories).",
    ]
    assert not report.complete


def test_an_app_passed_over_by_a_take_out_isnt_in_too_many_categories(
    profile: OpenProfile,
) -> None:
    """That reason is one for going in a category, never for coming out of it."""
    steam = sorted_wishlist(620, 400)
    load(profile, steam)

    def passing_over(request: httpx2.Request) -> None:
        if SORT in request.url.path:
            steam.wishlist = [620, 70]  # 400 was bought since the list was fetched

    steam.fail = passing_over

    report = applied(profile, steam, TAKE, [620, 400])

    assert report.lines() == [
        "Took 1 app out of Co-op.",
        "1 app to come out of Co-op failed: 400 Portal (off the wishlist).",
    ]


@pytest.mark.parametrize(
    ("write", "held", "said"),
    [
        (PUT, [], ["Put 2 apps in Co-op.", "Steam doesn't show 2 apps in Co-op"]),
        (
            TAKE,
            [620, 400],
            ["Took 2 apps out of Co-op.", "Steam doesn't show 2 apps out of Co-op"],
        ),
        (
            Write(WriteAction.CATEGORY_ADD, category="Duo", create=True),
            [],
            ["Put 2 apps in Duo.", "Steam doesn't show 2 apps in Duo"],
        ),
    ],
)
def test_a_category_that_doesnt_show_the_change_is_told(
    profile: OpenProfile, write: Write, held: list[int], said: list[str]
) -> None:
    """Steam saying yes isn't proof: the wishlist fetched at the end has to show every app."""
    answer = {"category": {"categoryid": "7"}, "appids_updated": [620, 400]}
    steam = sorted_wishlist(*held)
    load(profile, steam)
    steam.fail = lambda request: (
        httpx2.Response(200, json={"response": answer}, headers={"x-eresult": "1"})
        if SORT in request.url.path
        else None
    )

    report = applied(profile, steam, write, [620, 400])

    assert report.lines() == [said[0], f"{said[1]}, though it took the change: try again."]
    assert not report.complete


@pytest.mark.parametrize("gone", ["app", "category"])
def test_a_category_change_isnt_blamed_for_what_went_since(
    profile: OpenProfile, gone: str
) -> None:
    """An app that left the wishlist during the run, or a category deleted then, shows nothing."""
    steam = sorted_wishlist()
    load(profile, steam)

    def going(request: httpx2.Request) -> None:
        if SORT in steam.methods() and "GetWishlist/" in request.url.path:
            steam.wishlist = [400, 70] if gone == "app" else steam.wishlist
            steam.categories = {} if gone == "category" else steam.categories

    steam.fail = going

    assert applied(profile, steam, PUT, [620, 400]).complete


def test_a_category_under_another_name_shows_the_change(profile: OpenProfile) -> None:
    """Steam may cut a new one's name: trying again, as the line says, would create a second."""
    steam = sorted_wishlist()
    load(profile, steam)

    def cutting(request: httpx2.Request) -> None:
        if SORT in steam.methods() and "GetWishlistCategories/" in request.url.path:
            for each in (steam.categories or {}).values():
                each.name = each.name[:3]

    steam.fail = cutting
    write = Write(WriteAction.CATEGORY_ADD, category="Played with friends", create=True)

    report = applied(profile, steam, write, [620, 400])

    assert report.lines() == ["Put 2 apps in Played with friends."]
    assert report.complete


def test_a_namesake_doesnt_hide_a_change_not_shown(profile: OpenProfile) -> None:
    """Another category of the name, created during the run, leaves the one sent to be checked."""
    steam = sorted_wishlist()
    load(profile, steam)
    answer = {"category": {"categoryid": "7"}, "appids_updated": [620]}

    def namesake(request: httpx2.Request) -> httpx2.Response | None:
        if SORT not in request.url.path:
            return None
        assert steam.categories is not None
        steam.categories[8] = FakeCategory("Co-op", {620})
        return httpx2.Response(200, json={"response": answer}, headers={"x-eresult": "1"})

    steam.fail = namesake

    report = applied(profile, steam, PUT, [620])

    assert report.misplaced == 1


def test_apps_passed_over_dont_end_the_run(
    profile: OpenProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steam took the request, so ten in a row say nothing of the next."""
    monkeypatch.setattr("steam_manager.writes.CATEGORY_BATCH", 1)
    steam = sorted_wishlist(wishlist=range(1, 13))
    load(profile, steam)

    def passing_over(request: httpx2.Request) -> None:
        if SORT in request.url.path:
            steam.wishlist = []

    steam.fail = passing_over

    report = applied(profile, steam, PUT, range(1, 13))

    assert (len(report.failed), report.unsent, report.fetches.stopped) == (12, 0, [])


def test_apps_come_out_of_a_category(profile: OpenProfile) -> None:
    """They stay on the wishlist, and one not in the category isn't sent."""
    steam = sorted_wishlist(620, 400)
    load(profile, steam)

    report = applied(profile, steam, TAKE, [620, 70])

    assert (category(steam), steam.wishlist) == ({400}, (620, 400, 70))
    assert report.lines() == ["Took 1 app out of Co-op.", "1 app was already out of Co-op."]
    assert report.complete
    assert logged(profile) == [("category remove", 620, "done")]


def test_a_category_gone_since_the_preview_changes_nothing(profile: OpenProfile) -> None:
    """Deleted by some means of Steam's own, it isn't created again: nobody agreed to that."""
    steam = sorted_wishlist()
    load(profile, steam)
    steam.categories = {}

    report = applied(profile, steam, PUT, [620, 400])

    assert SORT not in steam.methods()
    assert (report.unsent, report.complete) == (2, False)
    assert report.fetches.stopped == ["no wishlist category is called Co-op"]
    assert logged(profile) == []


def test_a_category_run_with_every_app_off_the_wishlist_says_so(profile: OpenProfile) -> None:
    """Bought since the preview, an app leaves nothing to send, which isn't a failure."""
    steam = sorted_wishlist()
    load(profile, steam)
    steam.wishlist = [70]

    report = applied(profile, steam, PUT, [620, 400])

    assert report.lines() == [OFF_WISHLIST]
    assert report.complete


def test_a_change_between_refusals_goes_on(profile: OpenProfile) -> None:
    """Only refusals in a row end a run: nine, a change, then nine more are all sent."""
    limited = httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "84"})
    steam = FakeSteam(wishlist=[])
    steam.fail = lambda request: (
        limited
        if "AddToWishlist" in request.url.path and b"%3A10%7D" not in request.content
        else None
    )
    load(profile, steam)

    report = applied(profile, steam, ADD, range(1, 20))

    assert (report.done, len(report.failed), report.unsent) == ([10], 18, 0)


def test_the_fresh_list_decides_what_is_sent(profile: OpenProfile) -> None:
    """An app changed on Steam since the last sync is neither sent nor logged."""
    steam = FakeSteam(wishlist=[620, 400])
    load(profile, steam)
    steam.wishlist = [400]

    report = applied(profile, steam, REMOVE, [620, 400])

    assert (report.done, report.unchanged) == ([400], [620])
    assert logged(profile) == [("wishlist remove", 400, "done")]
    assert report.lines() == [
        "Removed 1 app from the wishlist.",
        "1 app was already off the wishlist.",
    ]
    assert report.complete


def test_a_run_with_nothing_to_change_sends_nothing(profile: OpenProfile) -> None:
    """With every app in place, the list is fetched once and no write goes out."""
    steam = FakeSteam(followed=[620])

    report = applied(profile, steam, FOLLOW, [620])

    assert steam.methods() == ["GetGamesFollowed"]
    assert report.lines() == ["Nothing to change: 1 app is already followed."]
    assert report.complete


def test_a_list_that_cant_be_fetched_sends_nothing(profile: OpenProfile) -> None:
    """Without the fresh list, what a write would change, or lose, isn't known."""
    steam = FakeSteam(
        wishlist=[620, 400],
        fail=lambda request: 403 if "GetWishlistCategories" in request.url.path else None,
    )

    report = applied(profile, steam, REMOVE, [620, 400])

    assert steam.wishlist == [620, 400]
    assert (report.unsent, logged(profile)) == (2, [])
    assert report.lines() == ["2 apps weren't sent."]
    assert not report.complete


def test_a_list_that_cant_be_fetched_is_never_called_unchanged(profile: OpenProfile) -> None:
    """What the last sync left isn't what Steam has: an app in place there isn't told as so."""
    steam = FakeSteam(followed=[620])
    load(profile, steam)
    steam.fail = lambda _request: 403

    report = applied(profile, steam, FOLLOW, [620, 620])

    assert report.lines() == ["1 app wasn't sent."]
    assert not report.complete


def test_a_list_that_cant_be_fetched_again_leaves_the_write_incomplete(
    profile: OpenProfile,
) -> None:
    """With the change made but the list not fetched again, the database doesn't show it."""
    steam = FakeSteam(followed=[])
    steam.fail = lambda request: (
        403 if "GetGamesFollowed" in request.url.path and steam.followed else None
    )

    report = applied(profile, steam, FOLLOW, [620])

    assert report.lines() == ["Followed 1 app."]
    assert len(report.fetches.failed) == 1
    assert not report.complete


def test_a_stopped_host_leaves_the_rest_unsent(profile: OpenProfile) -> None:
    """Once the host stops, the app it stopped at is logged failed, and the rest only counted."""
    pause = httpx2.Response(503, headers={"Retry-After": "3000"})
    steam = FakeSteam(followed=[], fail=failing("followgame", 400, lambda: pause))
    load(profile, steam)
    progress = Recorder()

    report = applied(profile, steam, FOLLOW, [620, 400, 70, 10], progress)

    assert (report.done, report.unsent) == ([620], 2)
    assert logged(profile) == [
        ("follow", 620, "done"),
        ("follow", 400, "failed: HTTP 503, Retry-After 3000 s"),
    ]
    assert len(report.fetches.stopped) == 1
    assert steam.methods()[-1] == "GetGamesFollowed"
    assert "fail" in progress.events
    assert not report.complete


@pytest.mark.parametrize("arrived", [True, False])
def test_a_cancelled_run_keeps_the_log_of_what_was_sent(
    profile: OpenProfile, *, arrived: bool
) -> None:
    """Stopped while its third write is out, a run keeps what that one loses, if Steam made it."""
    steam = FakeSteam(wishlist=[620, 400, 70, 10])
    load(profile, steam)

    async def cancelling(request: httpx2.Request) -> httpx2.Response:
        third = steam.methods().count("RemoveFromWishlist") == 2
        if not (third and "RemoveFromWishlist" in request.url.path):
            return steam(request)
        if arrived:
            steam(request)
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        await asyncio.sleep(10)  # where a cancel lands, as on a real connection
        message = "the request outlived its cancel"
        raise AssertionError(message)

    sending = apply_write(
        profile,
        transport_for(cancelling, FakeClock()),
        TOKEN,
        REMOVE,
        [620, 400, 70, 10],
        now=lambda: NOW,
        progress=Recorder(),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sending)

    assert steam.wishlist == ([10] if arrived else [70, 10])
    assert logged(profile) == [
        ("wishlist remove", 620, "done"),
        ("wishlist remove", 400, "done"),
        ("wishlist remove", 70, "unanswered"),
    ]
    with profile.engine.connect() as connection:
        before = connection.scalars(select(SteamWrite.before).order_by(SteamWrite.writeid)).all()
    assert json.loads(before[2] or "")["priority"] == 3


def ranks(profile: OpenProfile) -> list[tuple[int, int | None, object, str]]:
    """
    Read the rankings the write log holds.

    :param profile: The profile.
    :return: Each row's app, its new rank, the number Steam had for it, and the outcome, in order.
    """
    query = select(SteamWrite).where(SteamWrite.action == "wishlist rank")
    with profile.engine.connect() as connection:
        rows = connection.execute(query.order_by(SteamWrite.writeid)).all()
    return [(row.appid, row.rank, json.loads(row.before), row.outcome) for row in rows]


def test_a_ranking_goes_in_one_request(profile: OpenProfile) -> None:
    """Only the apps whose number changes are sent, all at once, each logged with both ranks."""
    steam = FakeSteam(wishlist={620: 1, 400: 4, 70: 0, 10: 5})
    load(profile, steam)
    progress = Recorder()

    report = applied(profile, steam, RANK, [620, 70, 10, 400], progress)

    assert steam.wishlist == {620: 1, 70: 2, 10: 3, 400: 4}
    sent = [params["mp"] for path, params in steam.asked if path == "/wishlist/action"]
    assert sent == [[[{"appid": 70, "priority": 2}, {"appid": 10, "priority": 3}]]]
    assert ranks(profile) == [
        (70, 2, {"priority": None}, "done"),
        (10, 3, {"priority": 5}, "done"),
    ]
    assert (report.done, sorted(report.unchanged), report.complete) == ([70, 10], [400, 620], True)
    assert report.lines() == ["Ranked 2 apps.", "2 apps were already in place."]
    assert (progress.totals["wishlist rank"], progress.done["wishlist rank"]) == (2, 2)
    assert not plan_write(profile.engine, RANK, [620, 70, 10, 400]).changing


def test_a_ranking_skips_apps_gone_and_puts_new_ones_last(profile: OpenProfile) -> None:
    """The order agreed to goes on over a wishlist that changed meanwhile, losing no app."""
    steam = FakeSteam(wishlist=[620, 400, 70])
    load(profile, steam)
    steam.wishlist = {620: 1, 70: 3, 10: 0}  # 400 was bought, and 10 added

    report = applied(profile, steam, RANK, [70, 400, 620])

    assert steam.wishlist == {70: 1, 620: 2, 10: 3}
    assert report.complete


def test_a_ranking_in_place_sends_nothing(profile: OpenProfile) -> None:
    """A wishlist numbered in this very order already needs no request, and no row in the log."""
    steam = FakeSteam(wishlist=[620, 400])
    load(profile, steam)

    report = applied(profile, steam, RANK, [620, 400])

    assert "action" not in steam.methods()
    assert report.lines() == ["Nothing to change: 2 apps are already in place."]
    assert ranks(profile) == []


def test_a_ranking_of_a_wishlist_emptied_meanwhile_changes_nothing(profile: OpenProfile) -> None:
    """With every app bought or removed since the preview, the run ends as with nothing to do."""
    steam = FakeSteam(wishlist=[620, 400])
    load(profile, steam)
    steam.wishlist = []

    report = applied(profile, steam, RANK, [400, 620])

    assert (report.done, report.unsent, report.complete) == ([], 0, True)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (lambda: httpx2.Response(200, json={"data": {"result": 15}}), "EResult 15"),
        (lambda: 500, "HTTP 500"),
    ],
)
def test_a_failed_ranking_is_logged_whole(
    profile: OpenProfile, answer: Callable[[], int | httpx2.Response], why: str
) -> None:
    """An order fails as one: every app it named, told once, and the list is fetched again."""
    steam = FakeSteam(wishlist=range(1, 13), fail=failing("/wishlist/action", 1, answer))
    load(profile, steam)

    report = applied(profile, steam, RANK, range(12, 0, -1))

    assert {outcome for *_, outcome in ranks(profile)} == {f"failed: {why}"}
    assert (len(ranks(profile)), report.done, report.unsent) == (12, [], 0)
    assert report.lines()[0].startswith(f"12 apps failed: 12 (not fetched yet) ({why}), 11 ")
    assert report.lines()[0].endswith(" and 2 more.")
    assert not report.complete
    assert report.fetches.fetched["wishlist"] == 2


def test_a_ranking_steam_took_in_part_is_told(profile: OpenProfile) -> None:
    """Steam saying yes isn't proof: the list fetched at the end has to show every new rank."""

    def partly(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path != "/wishlist/action":
            return None
        steam.wishlist = {10: 1, 70: 2, 400: 3, 620: 4}  # asked for 620, 400, 70, 10
        return httpx2.Response(200, json={"data": {"result": 1}})

    steam = FakeSteam(wishlist=[10, 70, 400, 620], fail=partly)
    load(profile, steam)

    report = applied(profile, steam, RANK, [620, 400, 70, 10])

    assert not report.complete
    assert report.lines() == [
        "Ranked 4 apps.",
        "Steam shows another rank for 4 apps: rank again to send the rest, or undo.",
    ]


def test_a_ranking_isnt_blamed_for_an_app_gone_since(profile: OpenProfile) -> None:
    """An app that left the wishlist during the run has no rank to show."""

    def bought(request: httpx2.Request) -> None:
        if request.url.path == "/wishlist/action":
            steam.wishlist = {10: 1, 70: 2}

    steam = FakeSteam(wishlist=[10, 70, 400], fail=bought)
    load(profile, steam)

    assert applied(profile, steam, RANK, [400, 70, 10]).complete


def test_a_ranking_cut_off_stays_unanswered(profile: OpenProfile) -> None:
    """The rows are in the log before the request leaves, so a Stop loses no old rank."""
    steam = FakeSteam(wishlist={620: 2, 400: 7})
    load(profile, steam)
    seen: list[tuple[int, int | None, object, str]] = []

    async def cancelling(request: httpx2.Request) -> httpx2.Response:
        if request.url.path != "/wishlist/action":
            return steam(request)
        seen.extend(ranks(profile))
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        await asyncio.sleep(10)
        raise AssertionError

    sending = apply_write(
        profile,
        transport_for(cancelling, FakeClock()),
        TOKEN,
        RANK,
        [400, 620],
        now=lambda: NOW,
        progress=Recorder(),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sending)

    assert seen == [(400, 1, {"priority": 7}, "unanswered")]
    assert ranks(profile) == seen


@pytest.mark.parametrize("action", WriteAction)
def test_a_sync_after_a_cut_off_run_fetches_its_list(
    profile: OpenProfile, action: WriteAction
) -> None:
    """The run fetched the list before it changed it: however fresh, the next sync asks again."""
    adds = action in {
        WriteAction.WISHLIST_ADD,
        WriteAction.FOLLOW,
        WriteAction.IGNORE,
        WriteAction.CATEGORY_ADD,
        WriteAction.TAG_ADD,
        WriteAction.TAG_REPORT,
    }
    held = [] if adds else [620, 400]
    wishlist = {} if adds and action is not WriteAction.CATEGORY_ADD else {400: 1, 620: 2}
    coop = {7: FakeCategory("Co-op", set(held))}
    vote = "reported" if action is WriteAction.TAG_UNREPORT else "applied"
    votes = {appid: {"Puzzle": vote} for appid in held}
    steam = FakeSteam(wishlist=wishlist, categories=coop, followed=held, ignored=held, votes=votes)
    load(profile, steam)
    load_tags(profile, steam, 620, 400)
    with profile.engine.begin() as connection:  # only a tag an app shows is reported
        connection.exec_driver_sql("INSERT INTO app_tag (appid, tagid) VALUES (400, 1664)")
    write = Write(action, category="Co-op", tag="Puzzle")

    async def cancelling(request: httpx2.Request) -> httpx2.Response:
        answer = steam(request)
        if request.method == "POST":  # Steam made the change, and its answer is on the way
            task = asyncio.current_task()
            assert task is not None
            task.cancel()
            await asyncio.sleep(10)
        return answer

    sending = apply_write(
        profile,
        transport_for(cancelling, FakeClock()),
        TOKEN,
        write,
        [620, 400],
        now=lambda: datetime.now(UTC),
        progress=Recorder(),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sending)
    assert len(plan_write(profile.engine, write, [620, 400]).changing) == 2

    asyncio.run(sync(profile, fake_transport(steam), steps={write.step}, access_token=TOKEN))

    # The ranking and the categories' changes are sent whole, in one request.
    whole = {WriteAction.WISHLIST_RANK, WriteAction.CATEGORY_ADD, WriteAction.CATEGORY_REMOVE}
    left = [] if action in whole else [400]
    assert [each.appid for each in plan_write(profile.engine, write, [620, 400]).changing] == left


def test_a_sync_after_a_whole_run_asks_nothing_again(profile: OpenProfile) -> None:
    """A run that fetched its list at the end leaves it fresh, as any sync does."""
    steam = FakeSteam(followed=[])
    load(profile, steam)
    sending = apply_write(
        profile,
        fake_transport(steam),
        TOKEN,
        FOLLOW,
        [620],
        now=lambda: datetime.now(UTC) - timedelta(seconds=2),  # as a second's pacing leaves it
        progress=Recorder(),
    )
    assert asyncio.run(sending).complete
    steam.asked.clear()

    asyncio.run(sync(profile, fake_transport(steam), steps={Step.FOLLOWED}, access_token=TOKEN))

    assert not steam.asked


def locked(
    profile: OpenProfile, steam: FakeSteam, held: ExitStack, *, between: tuple[str, str]
) -> None:
    """
    Have another program write the database from one request to another.

    :param profile: The profile, which then waits for no lock.
    :param steam: The fake Steam.
    :param held: Holds the lock, and lets it go at the test's end at the latest.
    :param between: The ends of the paths of the request it starts at, once the wishlist has
        changed or is about to, and of the one it stops at.
    """
    first, last = between
    event.listen(
        profile.engine,
        "checkout",
        lambda connection, *_: connection.execute("PRAGMA busy_timeout = 0"),
    )
    locks = iter([write_locked(profile.folder / DATABASE_FILE)])

    def fail(request: httpx2.Request) -> None:
        if steam.methods().count("RemoveFromWishlist") and last in request.url.path:
            held.close()
        if steam.methods().count("RemoveFromWishlist") and first in request.url.path:
            for lock in locks:
                held.enter_context(lock)

    steam.fail = fail


def test_a_locked_log_stops_the_run_and_keeps_what_was_sent(profile: OpenProfile) -> None:
    """With another program holding the database, no app is sent without its row."""
    steam = FakeSteam(wishlist=[620, 400, 70])
    load(profile, steam)

    with ExitStack() as held:
        locked(profile, steam, held, between=("RemoveFromWishlist", "GetWishlist/"))
        report = applied(profile, steam, REMOVE, [620, 400, 70])

    assert steam.wishlist == [400, 70]
    assert logged(profile) == [("wishlist remove", 620, "unanswered")]
    assert (report.done, report.unsent) == ([620], 2)
    assert report.fetches.stopped == ["another program is writing this profile's files"]
    assert not report.complete


def test_a_lock_during_the_first_fetch_sends_nothing(profile: OpenProfile) -> None:
    """It is told, not raised: a match's second half would hide what the first one sent."""
    steam = FakeSteam(wishlist=[620])
    load(profile, steam)
    event.listen(
        profile.engine,
        "checkout",
        lambda connection, *_: connection.execute("PRAGMA busy_timeout = 0"),
    )

    with write_locked(profile.folder / DATABASE_FILE):
        report = applied(profile, steam, REMOVE, [620])

    assert (steam.wishlist, report.unsent, report.complete) == ([620], 1, False)
    assert report.lines() == ["1 app wasn't sent."]
    assert report.fetches.stopped == ["another program is writing this profile's files"]


def test_a_lock_during_the_last_fetch_still_tells_what_changed(profile: OpenProfile) -> None:
    """The changes are made and logged, so a load that can't be written doesn't hide them."""
    steam = FakeSteam(wishlist=[620, 400])
    load(profile, steam)

    with ExitStack() as held:
        locked(profile, steam, held, between=("GetWishlistCategories", "nothing"))
        report = applied(profile, steam, REMOVE, [620])

    assert report.lines() == ["Removed 1 app from the wishlist."]
    assert logged(profile) == [("wishlist remove", 620, "done")]
    assert report.fetches.stopped == ["another program is writing this profile's files"]
    assert not report.complete


UNREADABLE: Final[dict[str, dict[str, object]]] = {
    "GetWishlist/": {"items": [{"appid": 400, "priority": "first"}]},
    "GetWishlistCategories": {"categories": [{"categoryid": {"a": 1}, "name": 3}]},
    "GetWishlistSortedFiltered": {"items": [{"appid": 400, "category_ids": "none"}]},
}
"""Answers about the wishlist that no model reads, by the method that gives each."""


def unreadable(
    method: str, steam: FakeSteam
) -> Callable[[httpx2.Request], httpx2.Response | None]:
    """
    Give an answer nothing can read once app 620 is off the wishlist.

    :param method: The method that gives it.
    :param steam: The fake Steam.
    :return: What :class:`FakeSteam` takes as ``fail``.
    """

    def fail(request: httpx2.Request) -> httpx2.Response | None:
        if method not in request.url.path or 620 in (steam.wishlist or ()):
            return None
        return httpx2.Response(200, json={"response": UNREADABLE[method]})

    return fail


@pytest.mark.parametrize("method", UNREADABLE)
def test_a_list_that_cant_be_read_sends_nothing(profile: OpenProfile, method: str) -> None:
    """An answer no model reads leaves the last sync's list, which isn't what Steam has."""
    steam = FakeSteam(wishlist=[620, 400])
    load(profile, steam)
    steam.wishlist = [400]
    steam.fail = unreadable(method, steam)

    report = applied(profile, steam, REMOVE, [620, 400])

    assert steam.wishlist == [400]
    assert logged(profile) == []
    assert report.lines() == ["2 apps weren't sent."]
    assert not report.complete


@pytest.mark.parametrize("method", UNREADABLE)
def test_a_list_that_cant_be_read_again_leaves_the_write_incomplete(
    profile: OpenProfile, method: str
) -> None:
    """With the change made but the list unreadable since, the database doesn't show it."""
    steam = FakeSteam(wishlist=[620, 400])
    load(profile, steam)
    steam.fail = unreadable(method, steam)

    report = applied(profile, steam, REMOVE, [620])

    assert report.lines() == ["Removed 1 app from the wishlist."]
    assert not report.complete


@pytest.mark.parametrize(
    ("write", "message"),
    [
        (REMOVE, "no sync has fetched the wishlist yet"),
        (Write(WriteAction.UNFOLLOW), "no sync has fetched the followed apps yet"),
        (Write(WriteAction.UNIGNORE), "no sync has fetched the ignored apps yet"),
    ],
)
def test_a_list_no_sync_has_fetched_cant_be_previewed(
    profile: OpenProfile, write: Write, message: str
) -> None:
    """A list the database never had isn't an empty one: what would change isn't known."""
    with pytest.raises(UserDataError) as caught:
        plan_write(profile.engine, write, [620])

    assert str(caught.value) == message
    assert caught.value.advice == f"run steam-manager sync {write.step}"
