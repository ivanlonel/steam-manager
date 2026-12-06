"""Tests for the models of the ways to buy an app: packages and bundles, with their prices."""

import json
from pathlib import Path
from typing import Final

import pytest

from steam_manager.steam.models.base import unknown_fields
from steam_manager.steam.models.offers import PurchaseOption

FIXTURES: Final = Path(__file__).parents[3] / "fixtures" / "steam" / "store_item"
"""The recorded full entries."""
OFFERING: Final = [
    path
    for path in sorted(FIXTURES.glob("*.json"))
    if "purchase_options" in json.loads(path.read_text(encoding="utf-8"))
]
"""The recorded full entries that offer a package or a bundle."""


@pytest.mark.parametrize("path", OFFERING, ids=[path.stem for path in OFFERING])
def test_every_recorded_offer_is_declared(path: Path) -> None:
    """Each package and bundle a recorded full entry offers is read with no field left over."""
    item = json.loads(path.read_text(encoding="utf-8"))
    offers = [item.get("best_purchase_option"), *item["purchase_options"]]

    options = [PurchaseOption.model_validate(offer) for offer in offers if offer is not None]

    assert [unknown_fields(option) for option in options] == [[] for _ in options]


def test_a_recorded_package_reads_its_price() -> None:
    """A package's price comes as text and is read as cents."""
    item = json.loads((FIXTURES / "620-BR.json").read_text(encoding="utf-8"))

    option = PurchaseOption.model_validate(item["purchase_options"][0])

    assert (option.packageid, option.final_price_in_cents) == (7877, 3399)
    assert option.formatted_final_price == "R$33,99"


def test_a_discount_and_a_renewal_are_read() -> None:
    """A running discount and a subscription's renewal, which no recording holds, are read."""
    option = PurchaseOption.model_validate(
        {
            "packageid": 1,
            "active_discounts": [
                {
                    "discount_amount": "500",
                    "discount_description": "Sale",
                    "discount_end_date": 1767225600,
                }
            ],
            "recurrence_info": {
                "packageid": 1,
                "billing_agreement_type": 1,
                "renewal_time_unit": 3,
                "renewal_time_period": 1,
                "renewal_price_in_cents": "1999",
                "formatted_renewal_price": "R$ 19,99",
            },
        }
    )

    assert option.active_discounts[0].discount_amount == 500
    assert option.recurrence_info is not None
    assert option.recurrence_info.renewal_price_in_cents == 1999
    assert unknown_fields(option) == []


def test_a_free_to_keep_promotion_is_read() -> None:
    """A package given away for a while names when the offer ends and the package it gives."""
    option = PurchaseOption.model_validate(
        {
            "packageid": 1,
            "is_free_to_keep": True,
            "free_to_keep_ends": 1798221600,
            "free_to_keep_base_package": 2,
        }
    )

    assert option.is_free_to_keep is True
    assert option.free_to_keep_ends == 1798221600
    assert option.free_to_keep_base_package == 2
    assert unknown_fields(option) == []
