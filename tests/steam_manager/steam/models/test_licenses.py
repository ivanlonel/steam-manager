"""Tests for the models of the licenses and of what a package holds."""

from hashlib import sha1

from steam_manager.steam._client_pb2 import (
    CMsgClientLicenseList,
    CMsgClientPICSProductInfoResponse,
)
from steam_manager.steam.models.base import unknown_fields
from steam_manager.steam.models.licenses import (
    License,
    LicensesAnswer,
    PackageContents,
    PackageInfo,
)
from steam_manager.steam.packages import licenses_answer
from tests.steam_manager._cm import ACCOUNT, LICENSES
from tests.steam_manager._packages import archived, contents


def test_every_field_of_the_messages_is_declared() -> None:
    """A load reports the fields no model declares, so the models have all of the messages'."""
    for model, message in (
        (LicensesAnswer, CMsgClientLicenseList),
        (License, CMsgClientLicenseList.License),
        (PackageInfo, CMsgClientPICSProductInfoResponse.PackageInfo),
    ):
        assert list(model.model_fields) == [field.name for field in message.DESCRIPTOR.fields]


def test_the_licenses_are_read() -> None:
    """A number of 64 bits, which the archive holds as text, is a number again."""
    answer = LicensesAnswer.model_validate_json(licenses_answer(ACCOUNT, LICENSES).body)

    assert unknown_fields(answer) == []
    assert answer.eresult == 1
    assert [license_.time_created for license_ in answer.licenses] == [1325376000, 1400023800]
    assert {license_.access_token for license_ in answer.licenses} == {2**63 + 5}


def test_what_steam_leaves_out_of_a_license_is_zero() -> None:
    """The protocol leaves out a number that is 0: the package's is one all the same."""
    (license_,) = LicensesAnswer.model_validate({"licenses": [{}]}).licenses

    assert (license_.package_id, license_.payment_method, license_.flags) == (0, 0, 0)
    assert license_.time_created is None


def test_a_package_is_read() -> None:
    """Its contents and their hash, which the archive holds in base64, are bytes again."""
    held = contents(17906, 90)

    info = PackageInfo.model_validate_json(archived(17906, held))

    assert unknown_fields(info) == []
    assert (info.packageid, info.change_number, info.size) == (17906, 7, len(held))
    assert info.buffer == held
    assert info.sha == sha1(held[4:], usedforsecurity=False).digest()


def test_a_packages_contents_keep_what_no_column_has() -> None:
    """Only what has a column is declared: the rest is stored with the whole."""
    held = PackageContents.model_validate({"status": 0, "appids": {"0": 90}, "extended": {}})

    assert (held.status, held.appids) == (0, {"0": 90})
    assert held.model_extra == {"extended": {}}
