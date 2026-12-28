"""Tests for what a game's missing DLC costs, as the games report and the wishlist show it."""

from typing import TYPE_CHECKING, Final

import pytest

from tests.steam_manager.db.reports._parity import report_view

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

COLUMNS: Final = ("missing_dlc_count", "missing_dlc_price_in_cents")
"""How many DLC a game lacks, and what they cost together."""

GAME: Final = {"appid": 620, "name": "Portal 2", "type": 0, "store_country": "BR", "success": 1}
"""The game."""
OTHER: Final = {"appid": 70, "name": "Half-Life"}
"""Another app, which a package can hold beside the DLC."""
DLC: Final = {"appid": 630, "name": "Extra levels", "type": 4}
"""The game's one DLC."""

EXTRAS: Final = (
    "art book",
    "artbook",
    "bonus content",
    "concept art",
    "digital art",
    "digital extras",
    "digital goodies",
    "digital goods",
    "original score",
    "sound track",
    "soundtrack",
    "the art of",
    "wall paper",
    "wallpaper",
)
"""What the name of a DLC with nothing to play in it says."""

LICENSES: Final = {
    "source": "steam",
    "kind": "licenses",
    "key": "76561197960287930",
    "country": "",
    "fetched_at": "2026-12-28 10:00:00",
    "describes": 0,
}
"""The mark of the licenses a sync fetched."""
PACKAGE: Final = {**LICENSES, "kind": "package_info", "key": "7"}
"""The mark of what a sync read of a package they are for."""


def _entry(
    *, kind: str = "store_item", country: str = "BR", describes: bool = True
) -> dict[str, object]:
    """
    Mark one of the game's answers as loaded.

    :param kind: Its kind: a full entry's, or a light one's.
    :param country: The store that gave it.
    :param describes: Whether it described the game.
    :return: The row.
    """
    return {**LICENSES, "kind": kind, "key": "620", "country": country, "describes": describes}


SAMPLE: Final[Sample] = {
    "app": [OTHER, GAME, DLC],
    "app_dlc": [{"appid": 620, "dlc_appid": 630, "position": 0}],
    "offer": [{"kind": "package", "id": 7}],
    "offer_app": [{"kind": "package", "id": 7, "country": "BR", "appid": 630}],
    "app_offer": [{"appid": 630, "kind": "package", "id": 7, "is_best": 1}],
    "offer_price": [
        {"kind": "package", "id": 7, "country": "BR", "final_price_in_cents": 1099},
    ],
    "owned_game": [{"appid": 620}],
    "loaded_answer": [_entry(), LICENSES, PACKAGE],
}
"""A game the account has, and its one DLC, sold in a package of its own at 10.99."""


def _dlc(**changes: object) -> Sample:
    r"""
    Change the DLC's row.

    :param \**changes: The columns to change.
    :return: The apps' rows.
    """
    return {"app": [OTHER, GAME, {**DLC, **changes}]}


def _licensed(**changes: object) -> Sample:
    r"""
    Give the account a license for a package that holds the DLC, beside one for another package.

    :param \**changes: The license's columns, beside its being in force.
    :return: The rows.
    """
    return {
        "package": [{"packageid": 7}, {"packageid": 8}],
        "license": [
            {"position": 0, "packageid": 7, "in_force": 1, **changes},
            {"position": 1, "packageid": 8, "in_force": 1},
        ],
        "package_app": [{"packageid": 7, "appid": 630}, {"packageid": 8, "appid": 70}],
    }


def _second_package(price: int = 500) -> Sample:
    """
    Sell the DLC in a second package of its own, for less.

    :param price: What that one costs, in cents.
    :return: The rows of the offers.
    """
    return {
        table: [*SAMPLE[table], *({**row, "id": 8, **cheaper} for row in SAMPLE[table])]
        for table, cheaper in {
            "offer": {},
            "offer_app": {},
            "app_offer": {"is_best": 0},
            "offer_price": {"final_price_in_cents": price},
        }.items()
    }


def _shown(folder: Path, changes: Sample, view: str = "v_games") -> tuple[object, ...]:
    """
    Read what a report shows of the game's missing DLC.

    :param folder: Where the database goes.
    :param changes: The tables whose rows differ from the sample's.
    :param view: The report.
    :return: The two columns.
    """
    rows = report_view(folder, view, {**SAMPLE, **changes}).rows
    (row,) = (row for row in rows if row["appid"] == 620)
    return tuple(row[column] for column in COLUMNS)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param({}, (1, 1099), id="lacked"),
        pytest.param(_dlc(name=None), (1, 1099), id="without a name"),
        pytest.param(_dlc(name="FROSTY HOSTEL"), (1, 1099), id="ost inside a word"),
        pytest.param(_second_package(), (1, 500), id="the cheaper of two packages"),
        pytest.param(_second_package(price=0), (0, 0), id="free in one of two packages"),
        *(
            pytest.param(_dlc(name=f"Portal 2 - {word.title()} 1"), (0, 0), id=word)
            for word in EXTRAS
        ),
        pytest.param(_dlc(name="The Art of War Campaign"), (1, 1099), id="the art of, played"),
        pytest.param(
            _dlc(name='Recipe Expansion Pack "The Art of Battle"'), (1, 1099), id="recipes"
        ),
        pytest.param(_dlc(name="Extra OST"), (0, 0), id="an OST last"),
        pytest.param(_dlc(name="OST: Extra"), (0, 0), id="an OST first"),
        pytest.param(_dlc(type=11), (0, 0), id="music, not DLC"),
        pytest.param(
            {"offer_price": [{**SAMPLE["offer_price"][0], "final_price_in_cents": 0}]},
            (0, 0),
            id="free",
        ),
        pytest.param(
            {"offer_app": [*SAMPLE["offer_app"], {**SAMPLE["offer_app"][0], "appid": 70}]},
            (0, 0),
            id="sold only with another app",
        ),
        pytest.param(
            {"offer": [{"kind": "package", "id": 7, "renewal_time_period": 1}]},
            (0, 0),
            id="sold only by the month",
        ),
        pytest.param(
            {"offer_price": [{**SAMPLE["offer_price"][0], "country": "US"}]},
            (0, 0),
            id="sold only abroad",
        ),
        pytest.param(
            {"owned_game": [{"appid": 620}, {"appid": 630}]}, (0, 0), id="in the library"
        ),
        pytest.param(_licensed(), (0, 0), id="licensed"),
        pytest.param(
            {"owned_game": [{"appid": 620}, {"appid": 630, "family_shared": 1}]},
            (1, 1099),
            id="the family's",
        ),
        pytest.param(_licensed(in_force=0), (1, 1099), id="a license that ended"),
        pytest.param(
            _licensed(payment_method="subscription"), (1, 1099), id="while a subscription lasts"
        ),
        pytest.param(
            {
                **_licensed(payment_method="subscription"),
                "owned_game": [{"appid": 620}, {"appid": 630}],
            },
            (1, 1099),
            id="in the library while a subscription lasts",
        ),
        pytest.param(_licensed(flags=524288 + 64), (1, 1099), id="a license that will end"),
        pytest.param(_licensed(flags=64), (0, 0), id="a license with another flag"),
        pytest.param(_licensed(minute_limit=90), (1, 1099), id="a trial of some minutes"),
        pytest.param(_licensed(minute_limit=0), (0, 0), id="a license without a limit"),
    ],
)
def test_missing_dlc_is_what_the_account_lacks_and_the_store_sells(
    tmp_path: Path, changes: Sample, expected: tuple[int, int]
) -> None:
    """A DLC counts at its own price at home, unless it's an extra or the account has it."""
    assert _shown(tmp_path, changes) == expected


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param(
            {"app": [OTHER, {**GAME, "type": 4}, DLC]}, (None, None), id="an app that isn't a game"
        ),
        pytest.param(
            {"loaded_answer": [_entry(country="US"), LICENSES, PACKAGE]},
            (None, None),
            id="described abroad",
        ),
        pytest.param(
            {"loaded_answer": [_entry(kind="store_item_light"), LICENSES, PACKAGE]},
            (None, None),
            id="listed only",
        ),
        pytest.param(
            {"loaded_answer": [_entry(describes=False), LICENSES, PACKAGE]},
            (None, None),
            id="a full entry that told nothing",
        ),
        pytest.param(
            {"loaded_answer": [{**_entry(), "source": "kaggle"}, LICENSES, PACKAGE]},
            (1, 1099),
            id="described by the imported catalog",
        ),
        pytest.param(
            {"loaded_answer": [_entry()]}, (None, None), id="had, with licenses never fetched"
        ),
        pytest.param(
            {"loaded_answer": [_entry(), LICENSES]},
            (None, None),
            id="had, with the licenses' packages never read",
        ),
        pytest.param(
            {"loaded_answer": [_entry()], "owned_game": []},
            (1, 1099),
            id="lacked, with licenses never fetched",
        ),
    ],
)
def test_missing_dlc_is_blank_where_it_isnt_known(
    tmp_path: Path, changes: Sample, expected: tuple[int | None, int | None]
) -> None:
    """Only the home store's full entry lists a game's DLC, and only packages tell those had."""
    assert _shown(tmp_path, changes) == expected


def test_a_dlc_can_belong_to_two_games(tmp_path: Path) -> None:
    """Each game counts its own: one without DLC lacks none, one without an entry isn't known."""
    games = [{**GAME, "appid": appid} for appid in (70, 400, 500)]
    changes: Sample = {
        "app": [*games, GAME, DLC, {**DLC, "appid": 631, "name": "More levels"}],
        "app_dlc": [
            *SAMPLE["app_dlc"],
            {"appid": 620, "dlc_appid": 631, "position": 1},
            {"appid": 400, "dlc_appid": 630, "position": 0},
            {"appid": 500, "dlc_appid": 630, "position": 0},
        ],
        "offer": [*SAMPLE["offer"], {"kind": "package", "id": 8}],
        "app_offer": [
            *SAMPLE["app_offer"],
            {"appid": 631, "kind": "package", "id": 8, "is_best": 1},
        ],
        "offer_price": [
            *SAMPLE["offer_price"],
            {**SAMPLE["offer_price"][0], "id": 8, "final_price_in_cents": 250},
        ],
        "loaded_answer": [
            *({**_entry(), "key": key} for key in ("70", "400", "620")),
            LICENSES,
            PACKAGE,
        ],
    }

    rows = report_view(tmp_path, "v_games", {**SAMPLE, **changes}).rows

    shown = {row["appid"]: tuple(row[column] for column in COLUMNS) for row in rows}
    assert shown == {
        70: (0, 0),
        400: (1, 1099),
        500: (None, None),
        620: (2, 1349),
        630: (None, None),
        631: (None, None),
    }


def test_the_wishlist_shows_missing_dlc_as_the_games_do(tmp_path: Path) -> None:
    """The two reports share one definition."""
    changes: Sample = {"owned_game": [], "wishlist_item": [{"appid": 620, "position": 1}]}

    assert _shown(tmp_path, changes, "v_wishlist") == (1, 1099)
