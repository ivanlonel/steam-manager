"""Tests for IsThereAnyDeal's answers about an app, against its recorded answers."""

import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError

from steam_manager.itad import ItadAppAnswer
from steam_manager.steam.models.base import unknown_fields

FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "itad"
"""The answers recorded from IsThereAnyDeal, and the answers about apps built from them."""


def test_an_itad_answer_reads_every_field() -> None:
    """An answer gives the app's game, its deals, its lows and its historical low, all known."""
    answer = ItadAppAnswer.model_validate_json((FIXTURES / "itad_app-620.json").read_bytes())

    assert answer.game == "018d937f-21e1-728e-86d7-9acb3c59f2bb"
    assert answer.prices is not None
    assert answer.prices.id == answer.game
    lows = answer.prices.history_low
    assert lows.all_time is not None
    assert lows.y1 is not None
    assert lows.m3 is not None
    assert (lows.all_time.amount_int, lows.y1.amount_int, lows.m3.amount_int) == (99, 199, 199)
    [deal] = answer.prices.deals
    assert (deal.shop.id, deal.shop.name) == (61, "Steam")
    assert (deal.price.amount, deal.price.amount_int, deal.price.currency) == (9.99, 999, "USD")
    assert (deal.regular.amount_int, deal.cut) == (999, 0)
    assert deal.store_low is not None
    assert deal.store_low.amount_int == 99
    assert (deal.voucher, deal.flag, deal.drm, deal.expiry) == (None, None, (), None)
    assert [platform.name for platform in deal.platforms] == ["Windows", "Linux"]
    assert deal.timestamp == "2026-10-08T19:19:57+02:00"
    assert deal.url == "https://itad.link/018d9386-b04c-7082-93ee-cf4eb9246544/?app=fixture"
    assert answer.history_low is not None
    assert answer.history_low.id == answer.game
    low = answer.history_low.low
    assert (low.shop.id, low.price.amount_int, low.regular.amount_int, low.cut) == (
        61,
        99,
        999,
        90,
    )
    assert low.timestamp == "2019-06-26T06:04:36+02:00"
    assert unknown_fields(answer) == []


def test_an_unknown_app_reads_as_no_game() -> None:
    """The answer built for an appid IsThereAnyDeal doesn't know names no game and no prices."""
    answer = ItadAppAnswer.model_validate_json((FIXTURES / "itad_app-unknown.json").read_bytes())

    assert (answer.game, answer.prices, answer.history_low) == (None, None, None)


@pytest.mark.parametrize(
    "body",
    [
        {"game": None, "prices": None},
        {"game": None, "history_low": None},
        {"prices": None, "history_low": None},
    ],
)
def test_an_answer_missing_a_key_is_malformed(body: dict[str, None]) -> None:
    """All three keys are always built, so an answer lacking one isn't one built here."""
    with pytest.raises(ValidationError):
        ItadAppAnswer.model_validate_json(json.dumps(body))
