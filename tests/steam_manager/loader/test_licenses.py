"""Tests for turning the account's licenses, and what their packages hold, into rows."""

import json
from collections import Counter

import pytest

from steam_manager.loader.licenses import licenses, package
from steam_manager.loader.rows import Findings, MalformedAnswerError, Rows
from steam_manager.steam.models.licenses import LicensesAnswer, PackageInfo
from tests.steam_manager._packages import archived, contents, nested


def licensed(**sent: object) -> dict[str, object]:
    r"""
    Turn one license into its row, with nothing of it left unknown.

    :param \**sent: What Steam says of it, beside its package.
    :return: The row.
    """
    answer = {"eresult": 1, "licenses": [{"package_id": 17906, **sent}]}
    rows, findings = Rows(), Findings()
    licenses(LicensesAnswer.model_validate(answer), rows, findings)
    assert findings == Findings()
    (row,) = rows.tables["license"]
    return row


def packaged(sent: str) -> tuple[Rows, Findings]:
    """
    Turn what the archive keeps of a package into rows.

    :param sent: The answer's text.
    :return: The rows and the findings.
    """
    rows, findings = Rows(), Findings()
    package(PackageInfo.model_validate_json(sent), rows, findings)
    return rows, findings


def test_a_license_keeps_what_steam_says_of_it() -> None:
    """Numbers stay Steam's, dates become text, and the package's token goes nowhere."""
    numbers = {
        "minute_limit": 120,
        "minutes_used": 7,
        "flags": 0x2001,
        "license_type": 1,
        "territory_code": 3,
        "change_number": 9,
        "owner_id": 22202,
        "initial_period": 1,
        "initial_time_unit": 2,
        "renewal_period": 3,
        "renewal_time_unit": 4,
        "master_package_id": 5,
    }

    row = licensed(
        time_created=1400023800,
        time_next_process=1431559800,
        payment_method=1,
        purchase_country_code="BR",
        access_token=str(2**63 + 5),
        **numbers,
    )

    assert row == numbers | {
        "position": 0,
        "packageid": 17906,
        "time_created": "2014-05-13 23:30:00",
        "time_next_process": "2015-05-13 23:30:00",
        "payment_method": "key",
        "in_force": True,
        "purchase_country_code": "BR",
    }


def test_a_license_with_no_country_or_date_leaves_them_blank() -> None:
    """Steam's empty country and its date 0 say nothing, so neither is shown as something."""
    row = licensed(purchase_country_code="", time_next_process=0)

    assert (row["purchase_country_code"], row["time_next_process"]) == (None, None)


@pytest.mark.parametrize(
    ("flags", "in_force"),
    [(0, True), (0x1, True), (0x2000, True), (0x80000, True)]
    + [(ended, False) for ended in (0x4, 0x8, 0x10, 0x20, 0x400, 0x800, 0x4000, 0x40000)],
)
def test_a_license_is_in_force_until_it_ends(flags: int, *, in_force: bool) -> None:
    """One that is pending, expired, cancelled, not activated or borrowed isn't in force."""
    assert licensed(flags=flags)["in_force"] is in_force


@pytest.mark.parametrize(
    ("method", "word"),
    [
        (0, None),
        (1, "key"),
        (2, "card"),
        (3, "Giropay"),
        (4, "PayPal"),
        (8, "gift"),
        (64, "automatic"),
        (128, "wallet"),
        (129, "Valve"),
        (131, "promotion"),
        (134, "subscription"),
        (138, "PIX"),
        (160, "CashOptionsThailand"),
        (256, "OEMTicket"),
        (512, "Split"),
        (1024, "free"),
        (1025, "FamilyGroup"),
        (133, "133"),
        (9999, "9999"),
    ],
)
def test_a_payment_method_is_in_words(method: int, word: str | None) -> None:
    """The common methods read plainly, others by Steam's name, and an unknown one by number."""
    assert licensed(payment_method=method)["payment_method"] == word


def test_a_field_steam_adds_is_reported() -> None:
    """The archive holds one under its number, and a load counts it where it was."""
    rows, findings = Rows(), Findings()

    answer = {"licenses": [{"package_id": 5, "19": [5, 6]}], "20": ["/wA="]}
    licenses(LicensesAnswer.model_validate(answer), rows, findings)
    sent = json.loads(archived(5, contents(5))) | {"19": [5, 6]}
    package(PackageInfo.model_validate_json(json.dumps(sent)), rows, findings)

    names = ("licenses.20", "licenses.licenses[].19", "package_info.19")
    assert findings.unknown == Counter(names)


def test_a_package_gives_its_apps_and_its_contents() -> None:
    """Its numbers have columns, each app it holds has a row, and JSON keeps the whole of it."""
    held = contents(17906, 90, 205, billingtype=12, status=2)

    rows, findings = packaged(archived(17906, held))

    (row,) = rows.tables["package"]
    whole = json.loads(str(row.pop("contents")))
    numbers = {"change_number": 7, "billing_type": 12, "license_type": 1, "status": 2}
    assert row == {"packageid": 17906} | numbers
    assert whole == {
        "packageid": 17906,
        "billingtype": 12,
        "licensetype": 1,
        "status": 2,
        "extended": {},
        "appids": {"0": 90, "1": 205},
        "depotids": {},
        "appitems": {},
    }
    assert [tuple(row.values()) for row in rows.tables["package_app"]] == [
        (17906, 90),
        (17906, 205),
    ]
    assert findings.unknown == Counter()
    assert findings.mismatches.total() == 0


def test_package_0_may_come_without_its_number() -> None:
    """Every account has a license of it, and the protocol leaves out a number that is 0."""
    sent = json.loads(archived(0, contents(0, 7)))
    del sent["packageid"]

    rows, _ = packaged(json.dumps(sent))

    assert rows.tables["package_app"] == [{"packageid": 0, "appid": 7}]


def test_what_follows_from_a_packages_contents_is_checked() -> None:
    """Not stored: their size, their hash, and that Steam held nothing back; each is counted."""
    odd = {"size": 3, "sha": "AAAA", "missing_token": True}
    sent = json.loads(archived(17906, contents(17906, 90))) | odd

    _, findings = packaged(json.dumps(sent))

    assert findings.mismatches == Counter(f"package_info.{name}" for name in odd)


def test_a_package_starts_with_a_one() -> None:
    """Contents that start with another number are of a form this release can't read."""
    held = b"\x02" + contents(17906, 90)[1:]

    with pytest.raises(MalformedAnswerError, match=r"^its contents don't start with a 1$"):
        packaged(archived(17906, held))


@pytest.mark.parametrize(
    "held",
    [contents(5, 90), contents(17906, 90)[:-1] + nested("5") + b"\x08"],
    ids=["another's", "its own and another's"],
)
def test_another_packages_contents_are_malformed(held: bytes) -> None:
    """What isn't under the package's own number alone isn't taken for what it holds."""
    with pytest.raises(MalformedAnswerError, match=r"^its contents aren't under its number$"):
        packaged(archived(17906, held))
