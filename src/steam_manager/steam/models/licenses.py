"""
Payload models of the account's licenses, and of what Steam tells about their packages.

Steam sends both over its client protocol, as messages: the raw archive holds their JSON form, by
the fields' names.
"""

from pydantic import Base64Bytes

from steam_manager.steam.models.base import SteamModel

__all__ = ["License", "LicensesAnswer", "PackageContents", "PackageInfo"]


class License(SteamModel):
    """A license, as Steam lists it at a logon. The protocol leaves out a number that is 0."""

    package_id: int = 0
    """The package it is for."""
    time_created: int | None = None
    """When it was granted, in epoch seconds."""
    time_next_process: int | None = None
    """When Steam next looks at it, in epoch seconds."""
    minute_limit: int | None = None
    """How many minutes it can be played for."""
    minutes_used: int | None = None
    """How many of them were used."""
    payment_method: int = 0
    """How it was paid for (``EPaymentMethod``)."""
    flags: int = 0
    """What else Steam says of it (``ELicenseFlags``), added up."""
    purchase_country_code: str | None = None
    """The country it was got from."""
    license_type: int | None = None
    """The kind of license it is (``ELicenseType``)."""
    territory_code: int | None = None
    """The territory it is for."""
    change_number: int | None = None
    """The last change made to it."""
    owner_id: int | None = None
    """The account ID of whoever owns it."""
    initial_period: int | None = None
    """How long its first period lasts."""
    initial_time_unit: int | None = None
    """The unit of its first period."""
    renewal_period: int | None = None
    """How long each renewal lasts."""
    renewal_time_unit: int | None = None
    """The unit of its renewals."""
    access_token: int = 0
    """What Steam asks for to tell all its package holds; a token, so no table has it."""
    master_package_id: int | None = None
    """The package that brought it."""


class LicensesAnswer(SteamModel):
    """The licenses Steam sends at a logon (``CMsgClientLicenseList``)."""

    eresult: int | None = None
    """Steam's result: 1, as no other is archived."""
    licenses: tuple[License, ...] = ()
    """Every license of the account, ended ones included."""


class PackageInfo(SteamModel):
    """
    What Steam tells about a package (``CMsgClientPICSProductInfoResponse.PackageInfo``).

    Only one that came with contents is archived.
    """

    packageid: int = 0
    """The package. The protocol leaves out a number that is 0."""
    change_number: int | None = None
    """The last change made to it."""
    missing_token: bool = False
    """Whether Steam held its contents back, as it does without its access token."""
    sha: Base64Bytes | None = None
    """The SHA-1 of the contents, without the number they start with."""
    buffer: Base64Bytes
    """The contents: the number 1 in 4 bytes, then binary KeyValues."""
    size: int | None = None
    """How many bytes the contents are."""


class PackageContents(SteamModel):
    """What a package's contents say, of which only what has a column is declared."""

    billingtype: int | None = None
    """How it is got (``EBillingType``)."""
    licensetype: int | None = None
    """The kind of license it gives (``ELicenseType``)."""
    status: int | None = None
    """Whether it can be got (``EPackageStatus``)."""
    appids: dict[str, int]
    """The apps it holds, by their place: an empty object when it holds none."""
