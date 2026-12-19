"""Tests for the commands that change the account's lists on Steam."""

from typing import TYPE_CHECKING, NoReturn

import pytest

from steam_manager.credentials import SignIn, remember
from steam_manager.presets import GridPreset, Ranking
from steam_manager.profiles import DATABASE_FILE, SETTINGS_FILE, read_settings, save_settings
from tests.steam_manager._accounts import ACCESS, GABEN, add_profile
from tests.steam_manager._database import first_opened
from tests.steam_manager._steam import FakeCategory, FakeSteam
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    import httpx2

    from tests._fakes import MemoryStore
    from tests.steam_manager.cli.conftest import Run


@pytest.fixture(name="folder")
def folder_fixture(home: Path, store: MemoryStore) -> Path:
    """
    Create a signed-in profile.

    :param home: The data folder.
    :param store: The credential store.
    :return: The profile's folder.
    """
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    return add_profile(home)


def logged(folder: Path) -> list[tuple[str, int, str | None, str]]:
    """
    Read the write log.

    :param folder: The profile's folder.
    :return: Each row's action, app, reason and outcome, in order.
    """
    query = "SELECT action, appid, reason, outcome FROM steam_write ORDER BY writeid"
    with first_opened(folder / DATABASE_FILE) as engine, engine.connect() as connection:
        return [tuple(row) for row in connection.exec_driver_sql(query)]


def synced(run: Run, steam: FakeSteam, capsys: pytest.CaptureFixture[str]) -> None:
    """
    Sync the followed apps, then forget what was asked and printed.

    :param run: Runs a command.
    :param steam: The fake Steam.
    :param capsys: Captures what is printed.
    """
    assert run("sync", "followed", steam=steam) == 0
    steam.asked.clear()
    capsys.readouterr()


def test_wishlist_remove_prints_the_preview_then_the_summary(
    run: Run,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A yes to the preview sends the change; the summary says what became of it."""
    steam = FakeSteam(token=ACCESS, wishlist=[620, 400])
    assert run("sync", "wishlist", steam=steam) == 0
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))

    url = "https://store.steampowered.com/app/620/Portal_2/"
    assert run("wishlist", "remove", url, "70", steam=steam) == 0

    assert steam.wishlist == [400]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Remove 1 app from the wishlist:"
    assert lines[1].startswith("  620 ")
    assert lines[2] == "At the last sync, 1 app was already off the wishlist."
    asked = next(line for line in lines if line.startswith("Go ahead? [y/N] "))
    assert asked == "Go ahead? [y/N] Removed 1 app from the wishlist."
    assert any(line.startswith("Fetched ") for line in lines)
    assert logged(folder) == [("wishlist remove", 620, None, "done")]


@pytest.mark.parametrize(
    ("tokens", "before", "row"),
    [
        (["wishlist", "add"], False, ("wishlist add", 620, None, "done")),
        (["follow"], False, ("follow", 620, None, "done")),
        (["unfollow"], True, ("unfollow", 620, None, "done")),
        (["ignore"], False, ("ignore", 620, "not interested", "done")),
        (["ignore", "--owned-elsewhere"], False, ("ignore", 620, "owned elsewhere", "done")),
        (["unignore"], True, ("unignore", 620, None, "done")),
    ],
)
def test_each_command_sends_its_own_change(
    run: Run,
    folder: Path,
    tokens: list[str],
    before: bool,  # noqa: FBT001  # pytest passes a parameter by name
    row: tuple[str, int, str | None, str],
) -> None:
    """With ``--yes`` nothing is asked, and each command's change reaches Steam and the log."""
    apps = [620] if before else []
    steam = FakeSteam(token=ACCESS, wishlist=[], followed=apps, ignored=apps)
    assert run("sync", "wishlist", "followed", "ignored", steam=steam) == 0

    assert run(*tokens, "620", "--yes", steam=steam) == 0

    assert logged(folder) == [row]


def test_answering_no_sends_nothing(
    run: Run, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Anything but a yes leaves Steam as it is, which the command says."""
    steam = FakeSteam(token=ACCESS, followed=[])
    synced(run, steam, capsys)
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))

    assert run("follow", "620", steam=steam) == 0

    assert capsys.readouterr().out.endswith("Go ahead? [y/N] Nothing was sent.\n")
    assert not steam.asked
    assert logged(folder) == []


def test_a_write_without_a_terminal_needs_yes(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A script can't answer, so without ``--yes`` the preview is shown and nothing is sent."""
    steam = FakeSteam(token=ACCESS, followed=[])
    synced(run, steam, capsys)

    assert run("follow", "620", steam=steam) == 1

    output = capsys.readouterr()
    assert output.out.startswith("Follow 1 app:\n")
    assert output.err.splitlines()[-1] == (
        "error: follow changes the account on Steam; confirm with --yes"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_a_write_without_a_sign_in_sends_nothing(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile that isn't signed in is told how to, and no request goes out."""
    folder = add_profile(home)
    steam = FakeSteam(followed=[])
    synced(run, steam, capsys)

    assert run("follow", "620", "--yes", steam=steam) == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: follow needs a sign-in: run steam-manager signin"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_a_list_no_sync_has_fetched_is_refused(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Before the list's first sync, no preview can be shown, so nothing is asked or sent."""
    steam = FakeSteam(token=ACCESS, ignored=[620])

    assert run("unignore", "620", "--yes", steam=steam) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.splitlines()[-1] == (
        "error: no sync has fetched the ignored apps yet: run steam-manager sync ignored"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_nothing_to_change_exits_0_without_asking(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With every app in place already, no question is asked and nothing is sent."""
    steam = FakeSteam(token=ACCESS, followed=[])
    synced(run, steam, capsys)

    assert run("unfollow", "620", steam=steam) == 0

    assert capsys.readouterr().out == (
        "Nothing to change: at the last sync, 1 app was already not followed.\n"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_a_bad_app_is_refused_before_anything_opens(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An argument that names no app ends the command before the profile opens."""
    assert run("wishlist", "add", "620", "Portal 2", "--yes") == 1

    assert capsys.readouterr().err.startswith("error: ")
    assert not (folder / DATABASE_FILE).exists()


RANKED = {620: 1, 400: 2, 70: 3, 10: 4}
"""The wishlist the ranking's tests start from, each app with its rank."""


def ranked(run: Run, capsys: pytest.CaptureFixture[str]) -> FakeSteam:
    """
    Sync a wishlist to rank, then forget what was asked and printed.

    :param run: Runs a command.
    :param capsys: Captures what is printed.
    :return: The fake Steam that holds it.
    """
    steam = FakeSteam(token=ACCESS, wishlist=RANKED)
    assert run("sync", "wishlist", steam=steam) == 0
    steam.asked.clear()
    capsys.readouterr()
    return steam


def test_wishlist_rank_shows_the_new_ranks_then_sends_the_order(
    run: Run,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A yes to the preview sends the order, and the profile keeps the ranking for the next."""
    steam = ranked(run, capsys)
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))

    assert run("wishlist", "rank", "--by", "appid DESC", "--keep", "2", steam=steam) == 0

    assert steam.wishlist == {620: 1, 400: 2, 70: 3, 10: 4}
    assert capsys.readouterr().out.splitlines() == [
        "Rank the wishlist by appid DESC, keeping ranks 2.",
        "Nothing to change: at the last sync, the wishlist was in this order already.",
    ]

    assert run("wishlist", "rank", "--by", "appid", "--keep", "2", steam=steam) == 0

    assert steam.wishlist == {10: 1, 400: 2, 70: 3, 620: 4}
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Rank the wishlist by appid, keeping ranks 2."
    assert lines[1] == "As of the last sync, 2 of 4 apps change rank:"
    assert lines[2].startswith("  1. 10 ")
    assert lines[2].endswith(", now 4")
    assert "Go ahead? [y/N] Ranked 2 apps." in lines
    assert "2 apps were already in place." in lines
    assert [row[:2] for row in logged(folder)] == [("wishlist rank", 10), ("wishlist rank", 620)]
    assert read_settings(folder).ranking == Ranking(by="appid", keep="2")


def test_wishlist_rank_goes_on_with_the_ranking_kept(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without options it ranks as the last time; an option given replaces only its own part."""
    steam = ranked(run, capsys)
    assert run("wishlist", "rank", "--by", "appid", "--keep", "1", "--yes", steam=steam) == 0
    assert steam.wishlist == {620: 1, 10: 2, 70: 3, 400: 4}
    steam.wishlist = RANKED
    assert run("sync", "wishlist", "--force", steam=steam) == 0

    assert run("wishlist", "rank", "--yes", steam=steam) == 0
    assert steam.wishlist == {620: 1, 10: 2, 70: 3, 400: 4}

    assert run("wishlist", "rank", "--keep", "", "--yes", steam=steam) == 0
    assert steam.wishlist == {10: 1, 70: 2, 400: 3, 620: 4}
    assert read_settings(folder).ranking == Ranking(by="appid")
    assert "Rank the wishlist by appid.\n" in capsys.readouterr().out


def test_wishlist_rank_undo_puts_the_order_back(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The undo is sent as a ranking is, keeps the profile's one, and undone itself, redoes."""
    steam = ranked(run, capsys)
    assert run("wishlist", "rank", "--by", "appid", "--yes", steam=steam) == 0
    kept = read_settings(folder).ranking
    capsys.readouterr()

    assert run("wishlist", "rank", "--undo", "--yes", steam=steam) == 0

    assert steam.wishlist == RANKED
    assert capsys.readouterr().out.startswith(
        "Put back the wishlist's order from before the ranking of "
    )
    assert read_settings(folder).ranking == kept

    assert run("wishlist", "rank", "--undo", "--yes", steam=steam) == 0

    assert steam.wishlist == {10: 1, 70: 2, 400: 3, 620: 4}


def test_wishlist_rank_undo_waits_for_the_wishlist_steam_has(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """After a run whose last fetch failed, an undo asks for a sync instead of misleading."""
    steam = ranked(run, capsys)
    fetches: list[str] = []

    def second_fetch(request: httpx2.Request) -> int | None:
        if "GetWishlist/" not in request.url.path:
            return None
        fetches.append(request.url.path)
        return 403 if len(fetches) > 1 else None

    steam.fail = second_fetch
    assert run("wishlist", "rank", "--by", "appid", "--yes", steam=steam) == 1
    assert steam.wishlist == {10: 1, 70: 2, 400: 3, 620: 4}
    # The test's commands run in the past, but a fetch is dated by the real clock.
    with first_opened(folder / DATABASE_FILE) as engine, engine.begin() as connection:
        connection.exec_driver_sql("UPDATE steam_write SET written_at = datetime('now')")
    capsys.readouterr()

    assert run("wishlist", "rank", "--undo", "--yes", steam=steam) == 1
    assert capsys.readouterr().err.endswith(": run steam-manager sync wishlist\n")

    steam.fail = lambda _request: None
    assert run("sync", "wishlist", steam=steam) == 0
    assert run("wishlist", "rank", "--undo", "--yes", steam=steam) == 0
    assert steam.wishlist == RANKED


def test_wishlist_rank_answered_no_keeps_nothing(
    run: Run, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A no leaves Steam, the write log and the profile's ranking as they were."""
    steam = ranked(run, capsys)
    monkeypatch.setattr("sys.stdin", Terminal("n\n"))

    assert run("wishlist", "rank", "--by", "appid", steam=steam) == 0

    assert capsys.readouterr().out.endswith("Go ahead? [y/N] Nothing was sent.\n")
    assert not steam.asked
    assert logged(folder) == []
    assert read_settings(folder).ranking is None


def test_wishlist_rank_that_cant_be_kept_sends_nothing(
    run: Run, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """While another program holds settings.json, the command says so in one line."""
    steam = ranked(run, capsys)

    def refuse(**_named: object) -> NoReturn:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("steam_manager.profiles.tempfile.mkstemp", refuse)

    assert run("wishlist", "rank", "--by", "appid", "--yes", steam=steam) == 1

    failed = f"error: can't save {folder / SETTINGS_FILE}: Permission denied"
    assert capsys.readouterr().err.splitlines()[-1] == failed
    assert not steam.asked


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ([], 'the profile keeps no ranking yet: give its order with --by, such as --by "name"'),
        (["--keep", "1-2"], "the profile keeps no ranking yet"),
        (["--undo"], "the write log holds no ranking to undo"),
        (["--undo", "--by", "appid"], "--undo puts an old order back, so it takes no --by"),
        (["--undo", "--keep", ""], "--undo puts an old order back, so it takes no --by"),
        (["--by", "appid", "--keep", "9-1"], '"9-1" isn\'t a range of ranks'),
        (["--by", '"wilson_rating"'], "no such column"),
        (["--by", "appid; x"], "the order holds a ';'"),
        (["--preset", "Best", "--by", "appid"], "--preset names a whole ranking, so it takes no"),
        (["--preset", "Best", "--keep", ""], "--preset names a whole ranking, so it takes no"),
        (["--preset", "Best", "--undo"], "--preset names a whole ranking, so it takes no"),
        (["--preset", "Best"], "v_wishlist has no ranking 'Best'; it has none"),
    ],
)
def test_wishlist_rank_refuses_what_it_cant_work_out(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str], options: list[str], message: str
) -> None:
    """What can't give an order ends the command with one line, before anything is asked."""
    steam = ranked(run, capsys)

    assert run("wishlist", "rank", *options, "--yes", steam=steam) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.splitlines()[-1].startswith(f"error: {message}")
    assert not steam.asked
    assert read_settings(folder).ranking is None


def test_wishlist_rank_takes_a_preset(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ranking kept under a name ranks as its order and ranks say, and is then the last one."""
    steam = ranked(run, capsys)
    best = frozendict({"v_wishlist": frozendict({"Best": Ranking(by="appid", keep="2")})})
    save_settings(folder, read_settings(folder).model_copy(update={"ranking_presets": best}))

    assert run("wishlist", "rank", "--preset", "best", "--yes", steam=steam) == 0

    assert steam.wishlist == {10: 1, 400: 2, 70: 3, 620: 4}
    assert capsys.readouterr().out.startswith("Rank the wishlist by appid, keeping ranks 2.\n")
    assert read_settings(folder).ranking == Ranking(by="appid", keep="2")


def test_wishlist_rank_without_a_terminal_needs_yes(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A script sees the preview, and must confirm with ``--yes``."""
    steam = ranked(run, capsys)

    assert run("wishlist", "rank", "--by", "appid", steam=steam) == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: wishlist rank changes the account on Steam; confirm with --yes"
    )
    assert logged(folder) == []


def test_wishlist_rank_before_any_sync_says_what_to_run(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no wishlist there is nothing to rank, and the command names the sync."""
    assert run("wishlist", "rank", "--by", "appid", "--yes") == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: there is no wishlist to rank yet: run steam-manager sync wishlist"
    )
    assert read_settings(folder).ranking is None


def sorted_wishlist(run: Run, capsys: pytest.CaptureFixture[str]) -> FakeSteam:
    """
    Sync a wishlist whose categories are Co-op, with 620 and 10, and Duo, then forget it all.

    :param run: Runs a command.
    :param capsys: Captures what is printed.
    :return: The fake Steam.
    """
    steam = FakeSteam(
        token=ACCESS,
        wishlist=RANKED,
        categories={
            7: FakeCategory("Co-op", {620, 10}),
            8: FakeCategory("Duo", set(), notifies=True),
        },
    )
    assert run("sync", "wishlist", steam=steam) == 0
    steam.asked.clear()
    capsys.readouterr()
    return steam


def in_category(steam: FakeSteam, categoryid: int = 7) -> set[int]:
    """
    Tell which apps Steam has in a category.

    :param steam: The fake Steam.
    :param categoryid: The category.
    :return: The apps.
    """
    assert steam.categories is not None
    return steam.categories[categoryid].apps


def test_wishlist_category_match_previews_both_halves_then_sends_them(
    run: Run, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One yes agrees to what goes in and what comes out."""
    steam = sorted_wishlist(run, capsys)
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))

    where = ("--where", "appid IN (620, 400)")
    assert run("wishlist", "category", "match", "co-op", *where, steam=steam) == 0

    assert in_category(steam) == {620, 400}
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Put 1 app in Co-op:"
    assert lines[1].startswith("  400 ")
    assert "At the last sync, 1 app was already in Co-op." in lines
    out = lines.index("Take 1 app out of Co-op:")
    assert lines[out + 1].startswith("  10 ")
    assert "Go ahead? [y/N] Put 1 app in Co-op." in lines
    assert "Took 1 app out of Co-op." in lines
    assert logged(folder) == [
        ("category add", 400, None, "done"),
        ("category remove", 10, None, "done"),
    ]


def test_wishlist_category_match_takes_a_presets_filter(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A preset of the wishlist's grid gives the filter, whatever the case of its name."""
    steam = sorted_wishlist(run, capsys)
    pair = frozendict(
        {"v_wishlist": frozendict({"Pair": GridPreset(where="appid IN (620, 400)")})}
    )
    save_settings(folder, read_settings(folder).model_copy(update={"grid_presets": pair}))

    assert (
        run("wishlist", "category", "match", "Co-op", "--preset", "pair", "--yes", steam=steam)
        == 0
    )

    assert in_category(steam) == {620, 400}


def test_wishlist_category_match_with_nothing_to_change_asks_nothing(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A category that holds those apps already is left alone."""
    steam = sorted_wishlist(run, capsys)

    where = ("--where", "appid IN (620, 10)")
    assert run("wishlist", "category", "match", "Co-op", *where, steam=steam) == 0

    assert capsys.readouterr().out == (
        "Nothing to change: at the last sync, 2 apps were already in Co-op.\n"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_wishlist_category_add_and_remove(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The apps are named one by one, as for the other lists."""
    steam = sorted_wishlist(run, capsys)

    assert run("wishlist", "category", "add", "Co-op", "400", "70", "--yes", steam=steam) == 0
    assert in_category(steam) == {620, 10, 400, 70}

    assert run("wishlist", "category", "remove", "co-op", "620", "--yes", steam=steam) == 0
    assert in_category(steam) == {10, 400, 70}
    assert [row[:2] for row in logged(folder)] == [
        ("category add", 400),
        ("category add", 70),
        ("category remove", 620),
    ]


@pytest.mark.parametrize(
    "tokens", [["add", "Trio", "620"], ["match", "Trio", "--where", "appid = 620"]]
)
def test_a_wishlist_category_is_created_only_when_asked(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str], tokens: list[str]
) -> None:
    """Steam can't delete one, so a name mistyped is refused, and the option is named."""
    steam = sorted_wishlist(run, capsys)

    assert run("wishlist", "category", *tokens, "--yes", steam=steam) == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: no wishlist category is called Trio: add --create to create it"
    )
    assert not steam.asked
    assert logged(folder) == []

    assert run("wishlist", "category", *tokens, "--create", "--yes", steam=steam) == 0

    assert in_category(steam, 9) == {620}
    said = "It creates the category Trio, which Steam can rename but not delete."
    assert said in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(
    ("tokens", "message"),
    [
        (["remove", "Trio", "620"], "no wishlist category is called Trio"),
        (["rename", "Trio", "Four"], "no wishlist category is called Trio"),
        (["notify", "Trio", "on"], "no wishlist category is called Trio"),
        (["rename", "Co-op", "duo"], "the wishlist has a category called Duo already"),
        (["rename", "Co-op", " "], "a wishlist category needs a name"),
        (["add", " ", "620", "--create"], "a wishlist category needs a name"),
        (["match", "Co-op", "--where", "nope = 1"], "no such column: nope"),
        (["match", "Co-op", "--where", '"nope" = 1'], 'no such column: "nope"'),
        (["match", "Co-op"], "give the filter with either --where or --preset"),
        (
            ["match", "Co-op", "--where", "", "--preset", "x"],
            "give the filter with either --where or --preset",
        ),
        (["match", "Co-op", "--preset", "x"], "v_wishlist has no preset 'x'; it has none"),
    ],
)
def test_wishlist_category_refuses_what_it_cant_do(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str], tokens: list[str], message: str
) -> None:
    """One line says why, before anything is asked of the user or of Steam."""
    steam = sorted_wishlist(run, capsys)

    assert run("wishlist", "category", *tokens, "--yes", steam=steam) == 1

    output = capsys.readouterr()
    assert (output.out, output.err.splitlines()[-1]) == ("", f"error: {message}")
    assert not steam.asked
    assert logged(folder) == []


@pytest.mark.usefixtures("folder")
def test_wishlist_category_rename_and_notify(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    """Each previews the category's change, then sends it."""
    steam = sorted_wishlist(run, capsys)
    assert steam.categories is not None

    assert run("wishlist", "category", "rename", "co-op", "Trio", "--yes", steam=steam) == 0
    assert steam.categories[7].name == "Trio"
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [
        "Rename the wishlist category Co-op to Trio.",
        "Renamed the wishlist category Co-op to Trio.",
    ]

    assert run("wishlist", "category", "notify", "Trio", "on", "--yes", steam=steam) == 0
    assert steam.categories[7].notifies
    assert run("wishlist", "category", "notify", "Duo", "off", "--yes", steam=steam) == 0
    assert not steam.categories[8].notifies
    capsys.readouterr()
    steam.asked.clear()

    assert run("wishlist", "category", "notify", "Duo", "off", steam=steam) == 0
    assert capsys.readouterr().out == (
        "Nothing to change: at the last sync, its notifications were already off.\n"
    )
    assert not steam.asked


@pytest.mark.parametrize(
    ("tokens", "action"),
    [
        (["add", "Co-op", "400"], "category add"),
        (["match", "Co-op", "--where", "appid = 620"], "category match"),
        (["rename", "Co-op", "Trio"], "category rename"),
        (["notify", "Co-op", "on"], "category notify"),
    ],
)
def test_a_wishlist_category_change_is_asked_first(  # each fixture is used
    run: Run,
    folder: Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tokens: list[str],
    action: str,
) -> None:
    """Without a terminal it needs ``--yes``, and a no sends nothing."""
    steam = sorted_wishlist(run, capsys)

    assert run("wishlist", "category", *tokens, steam=steam) == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"error: {action} changes the account on Steam; confirm with --yes"
    )

    monkeypatch.setattr("sys.stdin", Terminal("n\n"))
    assert run("wishlist", "category", *tokens, steam=steam) == 0
    assert capsys.readouterr().out.endswith("Go ahead? [y/N] Nothing was sent.\n")
    assert not steam.asked
    assert logged(folder) == []


@pytest.mark.usefixtures("folder")
def test_wishlist_categories_need_a_signed_in_sync(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """Before one, whether the wishlist has the category isn't known."""
    assert run("wishlist", "category", "rename", "Co-op", "Duo", "--yes") == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: no signed-in sync has fetched the wishlist's categories yet: "
        "run steam-manager sync wishlist"
    )


def tagged(run: Run, capsys: pytest.CaptureFixture[str]) -> FakeSteam:
    """
    Sync Steam's tags and those of three apps, then forget what was asked and printed.

    The user's own aren't read: only a sync of chosen apps or a change of their tags does.

    :param run: Runs a command.
    :param capsys: Captures what is printed.
    :return: The fake Steam, with Puzzle applied to 400 and reported on 70.
    """
    steam = FakeSteam(
        token=ACCESS,
        wishlist=[620, 400, 70],
        votes={400: {"Puzzle": "applied"}, 70: {"Puzzle": "reported"}},
    )
    assert run("sync", "wishlist", "lookups", "apps", steam=steam) == 0
    steam.asked.clear()
    capsys.readouterr()
    return steam


def test_tag_add_prints_the_preview_then_the_summary(
    run: Run, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tag is everyone's to see, so the preview says so; what it has already isn't sent."""
    steam = tagged(run, capsys)
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))

    assert run("tag", "add", "puzzle", "620", "400", steam=steam) == 0

    assert steam.votes[620] == {"Puzzle": "applied"}
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Apply the tag Puzzle to 2 apps:"
    assert lines[1].startswith("  620 ")
    assert "A tag is a public vote: Steam counts it in the tags everyone sees on the app." in lines
    assert "Go ahead? [y/N] Applied the tag Puzzle to 1 app." in lines
    assert "1 app was already tagged Puzzle by you." in lines
    assert logged(folder) == [("tag add", 620, None, "done")]


@pytest.mark.parametrize(
    ("action", "appid", "votes"),
    [
        ("add", 620, {"Puzzle": "applied"}),
        ("remove", 400, {}),
        ("report", 620, {"Puzzle": "reported"}),
        ("unreport", 70, {}),
    ],
)
def test_each_tag_command_sends_its_own_change(  # each fixture is used
    run: Run,
    folder: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    action: str,
    appid: int,
    votes: dict[str, str],
) -> None:
    """With ``--yes`` nothing is asked; a second run finds nothing to change and exits 0."""
    steam = tagged(run, capsys)

    assert run("tag", action, "Puzzle", str(appid), "--yes", steam=steam) == 0

    assert steam.votes.get(appid, {}) == votes
    assert logged(folder) == [(f"tag {action}", appid, None, "done")]
    steam.asked.clear()
    capsys.readouterr()

    assert run("tag", action, "Puzzle", str(appid), steam=steam) == 0

    assert capsys.readouterr().out.startswith("Nothing to change: at the last sync, 1 app was ")
    assert not steam.asked


@pytest.mark.parametrize(
    "tokens",
    [["add", "Puzzle", "620"], ["remove", "Puzzle", "400"], ["report", "Puzzle", "620"]],
)
def test_a_tag_change_is_asked_first(  # each fixture is used
    run: Run,
    folder: Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tokens: list[str],
) -> None:
    """Without a terminal it needs ``--yes``, and a no sends nothing."""
    steam = tagged(run, capsys)

    assert run("tag", *tokens, steam=steam) == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"error: tag {tokens[0]} changes the account on Steam; confirm with --yes"
    )

    monkeypatch.setattr("sys.stdin", Terminal("n\n"))
    assert run("tag", *tokens, steam=steam) == 0
    assert capsys.readouterr().out.endswith("Go ahead? [y/N] Nothing was sent.\n")
    assert not steam.asked
    assert logged(folder) == []


def test_a_tag_steam_doesnt_list_is_applied_only_when_asked(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Applying a name mistyped could add it for everyone, so the option has to say so."""
    steam = tagged(run, capsys)

    assert run("tag", "add", "Puzle", "620", "--yes", steam=steam) == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: Steam lists no tag called Puzle: add --create to apply it all the same"
    )
    assert not steam.asked
    assert logged(folder) == []

    assert run("tag", "add", "Puzle", "620", "--create", "--yes", steam=steam) == 0

    assert steam.votes[620] == {"Puzle": "applied"}
    said = "Steam lists no tag called Puzle: this may add it for everyone to see."
    assert said in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("action", ["remove", "report", "unreport"])
def test_a_tag_nobody_knows_cant_be_taken_back_or_reported(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str], action: str
) -> None:
    """One line says why, before anything is asked of the user or of Steam."""
    steam = tagged(run, capsys)

    assert run("tag", action, "Puzle", "620", "--yes", steam=steam) == 1

    output = capsys.readouterr()
    assert (output.out, output.err.splitlines()[-1]) == (
        "",
        "error: Steam lists no tag called Puzle, and none read so far is yours",
    )
    assert not steam.asked
    assert logged(folder) == []


def test_tags_need_the_lookups_synced(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Before Steam's tags are known, no name can be told from a mistyped one."""
    steam = FakeSteam(token=ACCESS)

    assert run("tag", "add", "Puzzle", "620", "--yes", steam=steam) == 1

    assert capsys.readouterr().err.splitlines()[-1] == (
        "error: no sync has fetched Steam's tags yet: run steam-manager sync lookups"
    )
    assert not steam.asked
    assert logged(folder) == []


def test_tag_report_reads_no_page_of_an_app_left_out(
    run: Run, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Portal 2 is known not to show the tag: nothing is sent about it, so nothing can fail."""
    steam = tagged(run, capsys)
    steam.fail = lambda request: 302 if request.url.path == "/app/620/" else None

    assert run("tag", "report", "Racing", "620", "400", "--yes", steam=steam) == 0

    assert steam.pages_asked() == [400, 400]
    said = "1 app doesn't show the tag Racing, so there is none to report."
    assert said in capsys.readouterr().out.splitlines()
    assert logged(folder) == [("tag report", 400, None, "done")]
