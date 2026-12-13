"""Tests for turning IsThereAnyDeal's answers about an app into its row."""

import json
from collections import Counter
from pathlib import Path
from typing import Any, Final

import pytest

from steam_manager.itad import ItadAppAnswer
from steam_manager.loader.itad import prices
from steam_manager.loader.rows import Findings, MalformedAnswerError, Rows
from tests.steam_manager.db.reports._samples import ITAD_COLUMNS

FIXTURES: Final = Path(__file__).parents[2] / "fixtures" / "itad"
"""IsThereAnyDeal's recorded answers, and the answers about apps built from them."""
BEST: Final = ITAD_COLUMNS[1:6]
"""The columns of the best deal now."""
LOW: Final = ITAD_COLUMNS[6:11]
"""The columns of the historical low."""
PERIODS: Final = ITAD_COLUMNS[11:]
"""The columns of the lows of the last year and the last three months."""


def recorded(name: str) -> Any:  # noqa: ANN401  # JSON data a test edits in place
    """
    Read a recorded answer.

    :param name: Its file's name, without ``.json``.
    :return: The answer, as JSON data.
    """
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


def answer_for(appid: int) -> dict[str, object]:
    """
    Build an app's answer from the recorded answers, as the sync does.

    :param appid: One of the recorded public apps.
    :return: The answer, as JSON data.
    """
    game = recorded("lookup")[f"app/{appid}"]
    return {
        "game": game,
        "prices": next((item for item in recorded("prices") if item["id"] == game), None),
        "history_low": next((item for item in recorded("historylow") if item["id"] == game), None),
    }


def turned(appid: int, answer: object) -> tuple[list[dict[str, object]], Findings]:
    """
    Turn an answer from the US into rows.

    :param appid: The app the answer is about.
    :param answer: The answer, as JSON data.
    :return: The ``itad_app`` rows, and what the turn found.
    """
    rows, findings = Rows(), Findings()
    prices(appid, "US", ItadAppAnswer.model_validate(answer), rows, findings)
    return rows.tables["itad_app"], findings


def test_an_itad_answer_becomes_the_apps_row() -> None:
    """The game, the best deal now, the historical low with its shop and date, and two lows."""
    rows, findings = turned(620, recorded("itad_app-620"))

    assert rows == [
        {
            "appid": 620,
            "country": "US",
            "itad_game_id": "018d937f-21e1-728e-86d7-9acb3c59f2bb",
            "itad_currency": "USD",
            "itad_best_price_amount_int": 999,
            "itad_best_regular_amount_int": 999,
            "itad_best_cut": 0,
            "itad_best_shop": "Steam",
            "itad_best_url": "https://itad.link/018d9386-b04c-7082-93ee-cf4eb9246544/?app=fixture",
            "itad_low_price_amount_int": 99,
            "itad_low_regular_amount_int": 999,
            "itad_low_cut": 90,
            "itad_low_shop": "Steam",
            "itad_low_at": "2019-06-26T06:04:36+02:00",
            "itad_low_1y_amount_int": 199,
            "itad_low_3m_amount_int": 199,
        }
    ]
    assert findings.unknown == Counter()


def test_an_appid_itad_doesnt_know_gets_no_row() -> None:
    """An answer naming no game gives the app no row at all."""
    rows, _ = turned(228980, recorded("itad_app-unknown"))

    assert rows == []


def test_the_best_deal_is_the_lowest_price_then_the_lowest_shop() -> None:
    """Recorded: Blizzard undersells Steam on Witcher 3; on Hades, Epic wins a three-way tie."""
    best = []
    for appid in (292030, 1145360):
        [row], _ = turned(appid, answer_for(appid))
        best.append(
            (row["itad_best_shop"], row["itad_best_price_amount_int"], row["itad_best_cut"])
        )

    assert best == [("Blizzard", 1999, 60), ("Epic Game Store", 2499, 0)]


def test_a_lower_price_beats_a_lower_shop_id() -> None:
    """Steam, the highest shop id in Hades' three-way tie, wins once it undersells the others."""
    answer: Any = answer_for(1145360)
    [steam] = [deal for deal in answer["prices"]["deals"] if deal["shop"]["id"] == 61]
    steam["price"] |= {"amount": 19.99, "amountInt": 1999}

    [row], _ = turned(1145360, answer)

    assert (row["itad_best_shop"], row["itad_best_price_amount_int"]) == ("Steam", 1999)


def test_a_game_without_deals_has_blank_best_columns() -> None:
    """A game left out of the prices has blank best and period columns; no deals, best only."""
    left_out = recorded("itad_app-620")
    left_out["prices"] = None
    empty = recorded("itad_app-620")
    empty["prices"]["deals"] = []

    [without], _ = turned(620, left_out)
    [emptied], _ = turned(620, empty)

    assert [without[column] for column in (*BEST, *PERIODS)] == [None] * 7
    assert [without[column] for column in LOW] == [
        99,
        999,
        90,
        "Steam",
        "2019-06-26T06:04:36+02:00",
    ]
    assert without["itad_currency"] == "USD"
    assert [emptied[column] for column in BEST] == [None] * 5
    assert [emptied[column] for column in PERIODS] == [199, 199]


def test_a_game_without_a_low_has_blank_low_columns() -> None:
    """Recorded: Team Fortress 2 has no low for a year or three months; here, no historical low."""
    answer = answer_for(440)
    answer["history_low"] = None

    [row], _ = turned(440, answer)

    assert [row[column] for column in (*LOW, *PERIODS)] == [None] * 7
    assert (row["itad_best_price_amount_int"], row["itad_best_shop"]) == (0, "Steam")


def test_two_currencies_make_the_answer_malformed() -> None:
    """A low in another currency than the deals can't share their columns, so none is stored."""
    answer = recorded("itad_app-620")
    answer["history_low"]["low"]["price"]["currency"] = "EUR"

    with pytest.raises(
        MalformedAnswerError, match="itad_app has prices in more than one currency: EUR, USD"
    ):
        turned(620, answer)


def test_three_currencies_are_named_together() -> None:
    """Every currency an answer mixes is named, however many there are."""
    answer = recorded("itad_app-620")
    answer["prices"]["deals"][0]["price"]["currency"] = "BRL"
    answer["history_low"]["low"]["price"]["currency"] = "EUR"

    with pytest.raises(
        MalformedAnswerError, match="itad_app has prices in more than one currency: BRL, EUR, USD"
    ):
        turned(620, answer)


def test_a_deal_with_a_voucher_is_reported() -> None:
    """Nothing stores a voucher, so a deal that needs one is counted where it sits."""
    answer = recorded("itad_app-620")
    answer["prices"]["deals"][0]["voucher"] = "SAVE10"

    _, findings = turned(620, answer)

    assert findings.unknown == Counter({"itad_app.prices.deals[].voucher": 1})


def test_itad_fields_nothing_stores_are_reported() -> None:
    """A field IsThereAnyDeal adds to a deal is counted where it sits."""
    answer = recorded("itad_app-620")
    answer["prices"]["deals"][0]["extra"] = 1

    _, findings = turned(620, answer)

    assert findings.unknown == Counter({"itad_app.prices.deals[].extra": 1})
