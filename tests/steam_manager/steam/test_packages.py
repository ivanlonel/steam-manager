"""Tests for the licenses and what their packages hold, as the raw archive keeps them."""

import asyncio
import json
from base64 import b64encode
from hashlib import sha1
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.answers import Kind
from steam_manager.steam._client_pb2 import (
    CMsgClientLicenseList,
    CMsgClientPICSProductInfoRequest,
    CMsgClientPICSProductInfoResponse,
)
from steam_manager.steam.client import Anonymous, SteamClient
from steam_manager.steam.packages import licenses_answer, package_info
from tests.steam_manager._cm import ACCOUNT, LICENSES, FakeCM, informing, welcoming
from tests.steam_manager._packages import contents, told

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableSet

    from steam_manager.answers import Answer

TOKEN: Final = 2**63 + 5
"""A package's access token, which a signed number of 64 bits couldn't hold."""
ADDED: Final = b"\x98\x01\x05" + b"\x98\x01\x06" + b"\xa2\x01\x02\xff\x00"
"""Two fields no message declares: 19, the numbers 5 and 6, and 20, the bytes FF 00."""


def asked(
    servers: FakeCM, tokens: Mapping[int, int], reported: MutableSet[str] | None = None
) -> list[Answer]:
    """
    Ask what packages hold, as Steam's anonymous user.

    :param servers: The servers.
    :param tokens: Each package's access token.
    :param reported: The fields logged so far, or ``None`` for none.
    :return: The answers.
    """

    async def run() -> list[Answer]:
        async with SteamClient(servers.transport(), Anonymous()) as client:
            return await package_info(
                client, tokens, reported=set() if reported is None else reported
            )

    return asyncio.run(asyncio.wait_for(run(), 3))


def test_the_licenses_are_archived_by_their_fields_names() -> None:
    """The archive keeps each license as Steam sent it, with its package's access token."""
    answer = licenses_answer(ACCOUNT, LICENSES)

    assert (answer.source, answer.kind, answer.key) == ("steam", Kind.LICENSES, str(ACCOUNT))
    assert not answer.country
    expired = {
        "package_id": 17906,
        "time_created": 1325376000,
        "payment_method": 1024,
        "flags": 8,
        "purchase_country_code": "BR",
        "license_type": 1,
        "access_token": "9223372036854775813",
    }
    kept = expired | {"time_created": 1400023800, "payment_method": 1, "flags": 0}
    assert json.loads(answer.body) == {"eresult": 1, "licenses": [expired, kept]}


def test_a_field_steam_adds_is_archived_under_its_number() -> None:
    """A field no message declares keeps its number, at every depth, for a load to report."""
    license_ = CMsgClientLicenseList.License.FromString(b"\x08\x07" + ADDED)
    package = told(7, contents(7))
    package.MergeFromString(ADDED)
    servers = FakeCM(welcoming(informing(CMsgClientPICSProductInfoResponse(packages=[package]))))

    licenses = licenses_answer(
        ACCOUNT,
        CMsgClientLicenseList.FromString(
            CMsgClientLicenseList(licenses=[license_]).SerializeToString() + ADDED
        ),
    )
    (info,) = asked(servers, {7: TOKEN})

    added = {"19": [5, 6], "20": ["/wA="]}
    assert json.loads(licenses.body) == {"licenses": [{"package_id": 7} | added]} | added
    kept = json.loads(info.body)
    assert {name: kept[name] for name in ("packageid", *added)} == {"packageid": 7} | added


def test_each_package_is_an_answer_of_its_own() -> None:
    """A package goes by its number, and the token it was asked with isn't kept with it."""
    held = contents(17906, 90, 205)
    whole = CMsgClientPICSProductInfoResponse(packages=[told(17906, held), told(1, contents(1))])
    servers = FakeCM(welcoming(informing(whole)))

    first, second = asked(servers, {17906: TOKEN, 1: 0})

    assert (first.source, first.kind, first.key) == ("steam", Kind.PACKAGE_INFO, "17906")
    assert json.loads(first.body) == {
        "packageid": 17906,
        "change_number": 7,
        "sha": b64encode(sha1(held[4:], usedforsecurity=False).digest()).decode(),
        "buffer": b64encode(held).decode(),
        "size": len(held),
    }
    assert second.key == "1"
    request = CMsgClientPICSProductInfoRequest.FromString(servers.received[2].body)
    sent = [(package.packageid, package.access_token) for package in request.packages]
    assert sent == [(17906, TOKEN), (1, 0)]


@pytest.mark.parametrize(
    "said",
    [
        CMsgClientPICSProductInfoResponse(),
        CMsgClientPICSProductInfoResponse(unknown_packageids=[17906]),
        CMsgClientPICSProductInfoResponse(
            packages=[
                CMsgClientPICSProductInfoResponse.PackageInfo(packageid=17906, missing_token=True)
            ]
        ),
    ],
    ids=["nothing", "unknown to Steam", "held back"],
)
def test_a_package_without_contents_is_logged_and_not_archived(
    caplog: pytest.LogCaptureFixture, said: CMsgClientPICSProductInfoResponse
) -> None:
    """Its answer would replace one that told more, so it is named, to be asked about again."""
    whole = CMsgClientPICSProductInfoResponse(packages=[told(1, contents(1))])
    whole.MergeFrom(said)

    (answer,) = asked(FakeCM(welcoming(informing(whole))), {17906: TOKEN, 1: 0})

    assert answer.key == "1"
    assert caplog.messages == ["ClientPICSProductInfo left out 1 of 2 packages asked: 17906"]


def test_a_field_steam_adds_around_the_packages_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only the packages are archived, so what comes beside them is named, once a run."""
    known = CMsgClientPICSProductInfoResponse(
        packages=[told(1, contents(1))], meta_data_only=False
    )
    beside = CMsgClientPICSProductInfoResponse.FromString(known.SerializeToString() + ADDED)
    servers = FakeCM(welcoming(informing(beside)))
    reported: set[str] = set()

    for _ in range(2):
        asked(servers, {1: 0}, reported)

    assert caplog.messages == ["ClientPICSProductInfo sent fields nothing stores: 19, 20"]
