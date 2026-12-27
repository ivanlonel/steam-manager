"""Tests for the licenses, their packages and app info, as the raw archive keeps them."""

import asyncio
import json
from base64 import b64encode
from collections.abc import Collection, Mapping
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
from steam_manager.steam.packages import app_info, licenses_answer, package_info
from tests.steam_manager._cm import ACCOUNT, LICENSES, FakeCM, informing, welcoming
from tests.steam_manager._packages import app_text, contents, told, told_app

if TYPE_CHECKING:
    from collections.abc import MutableSet

    from steam_manager.answers import Answer

TOKEN: Final = 2**63 + 5
"""A package's access token, which a signed number of 64 bits couldn't hold."""
ADDED: Final = b"\x98\x01\x05" + b"\x98\x01\x06" + b"\xa2\x01\x02\xff\x00"
"""Two fields no message declares: 19, the numbers 5 and 6, and 20, the bytes FF 00."""


def asked(
    servers: FakeCM,
    products: Mapping[int, int] | Collection[int],
    reported: MutableSet[str] | None = None,
) -> list[Answer]:
    """
    Ask about packages or apps, as Steam's anonymous user.

    :param servers: The servers.
    :param products: Each package's access token, or the apps.
    :param reported: The fields logged so far, or ``None`` for none.
    :return: The answers.
    """
    logged = set() if reported is None else reported

    async def run() -> list[Answer]:
        async with SteamClient(servers.transport(), Anonymous()) as client:
            if isinstance(products, Mapping):
                return await package_info(client, products, reported=logged)
            return await app_info(client, products, reported=logged)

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
    package, app = told(7, contents(7)), told_app(7, app_text(7))
    package.MergeFromString(ADDED)
    app.MergeFromString(ADDED)
    whole = CMsgClientPICSProductInfoResponse(packages=[package], apps=[app])
    servers = FakeCM(welcoming(informing(whole)))

    licenses = licenses_answer(
        ACCOUNT,
        CMsgClientLicenseList.FromString(
            CMsgClientLicenseList(licenses=[license_]).SerializeToString() + ADDED
        ),
    )
    (info,), (told_of,) = asked(servers, {7: TOKEN}), asked(servers, [7])

    added = {"19": [5, 6], "20": ["/wA="]}
    assert json.loads(licenses.body) == {"licenses": [{"package_id": 7} | added]} | added
    kept, kept_app = json.loads(info.body), json.loads(told_of.body)
    assert {name: kept[name] for name in ("packageid", *added)} == {"packageid": 7} | added
    assert {name: kept_app[name] for name in ("appid", *added)} == {"appid": 7} | added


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


def test_each_app_is_an_answer_of_its_own() -> None:
    """An app goes by its number, its text as Steam sent it but for the zero byte that ends it."""
    held = app_text(620, common={"name": "Portal 2", "type": "game"})
    whole = CMsgClientPICSProductInfoResponse(apps=[told_app(620, held), told_app(7, app_text(7))])
    servers = FakeCM(welcoming(informing(whole)))

    first, second = asked(servers, [620, 7])

    assert (first.source, first.kind, first.key) == ("steam", Kind.APP_INFO, "620")
    assert json.loads(first.body) == {
        "appid": 620,
        "change_number": 7,
        "sha": b64encode(sha1(held[:-1], usedforsecurity=False).digest()).decode(),
        "buffer": held[:-1].decode(),
        "size": len(held),
    }
    assert second.key == "7"
    named = CMsgClientPICSProductInfoRequest.AppInfo
    assert CMsgClientPICSProductInfoRequest.FromString(
        servers.received[2].body
    ) == CMsgClientPICSProductInfoRequest(apps=[named(appid=620), named(appid=7)])


def test_an_incomplete_app_is_archived_and_asked_about_once() -> None:
    """What Steam tells only an app's owners isn't asked for again: the archive says it lacks."""
    app = told_app(7, app_text(7))
    app.missing_token = app.only_public = True
    servers = FakeCM(welcoming(informing(CMsgClientPICSProductInfoResponse(apps=[app]))))

    (answer,) = asked(servers, [7])

    kept = json.loads(answer.body)
    assert (kept["missing_token"], kept["only_public"]) == (True, True)
    assert servers.numbers == [9805, 5514, 8903, 706]


def test_a_text_that_isnt_utf_8_shows_its_bytes() -> None:
    """A few old apps' texts are in an encoding nothing names: their odd bytes show as numbers."""
    held = app_text(7, common={"name": "?"}).replace(b"?", b"\xe9")
    servers = FakeCM(
        welcoming(informing(CMsgClientPICSProductInfoResponse(apps=[told_app(7, held)])))
    )

    (answer,) = asked(servers, [7])

    assert r'"\xe9"' in json.loads(answer.body)["buffer"]


@pytest.mark.parametrize(
    "said",
    [
        CMsgClientPICSProductInfoResponse(),
        CMsgClientPICSProductInfoResponse(unknown_appids=[7]),
        CMsgClientPICSProductInfoResponse(
            apps=[CMsgClientPICSProductInfoResponse.AppInfo(appid=7, missing_token=True)]
        ),
    ],
    ids=["nothing", "unknown to Steam", "no contents"],
)
def test_an_app_without_contents_is_logged_and_not_archived(
    caplog: pytest.LogCaptureFixture, said: CMsgClientPICSProductInfoResponse
) -> None:
    """Its answer would replace one that told more, so it is named, to be asked about again."""
    whole = CMsgClientPICSProductInfoResponse(apps=[told_app(620, app_text(620))])
    whole.MergeFrom(said)

    (answer,) = asked(FakeCM(welcoming(informing(whole))), [7, 620])

    assert answer.key == "620"
    assert caplog.messages == ["ClientPICSProductInfo left out 1 of 2 apps asked: 7"]


@pytest.mark.parametrize(
    ("known", "products"),
    [
        (CMsgClientPICSProductInfoResponse(packages=[told(1, contents(1))]), {1: 0}),
        (CMsgClientPICSProductInfoResponse(apps=[told_app(1, app_text(1))]), [1]),
    ],
    ids=["packages", "apps"],
)
def test_a_field_steam_adds_around_the_products_is_logged_once(
    caplog: pytest.LogCaptureFixture,
    known: CMsgClientPICSProductInfoResponse,
    products: Mapping[int, int] | Collection[int],
) -> None:
    """Only the packages or the apps are archived: what comes beside them is named, once a run."""
    known.meta_data_only = False
    beside = CMsgClientPICSProductInfoResponse.FromString(known.SerializeToString() + ADDED)
    servers = FakeCM(welcoming(informing(beside)))
    reported: set[str] = set()

    for _ in range(2):
        asked(servers, products, reported)

    assert caplog.messages == ["ClientPICSProductInfo sent fields nothing stores: 19, 20"]
