"""
The signed-in account's licenses, the packages they are for, and the apps those packages hold.

They come from archived answers like the rest of the Steam tables, so they are dropped,
recreated and rebuilt with them. No column holds a package's access token, which stays in the
raw archive.
"""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, STRICT_WITHOUT_ROWID, SteamBase

__all__ = ["License", "Package", "PackageApp"]


class Package(SteamBase):
    """
    What Steam grants a license for: a set of apps under one number.

    A package whose license goes keeps its row, and one whose contents Steam hasn't told has only
    its number.
    """

    __tablename__ = "package"
    __table_args__ = STRICT

    packageid: Mapped[int] = mapped_column(primary_key=True)
    """The package."""
    change_number: Mapped[int | None]
    """Steam's number for the last change made to it."""
    billing_type: Mapped[int | None]
    """
    How Steam charges for it, as Steam's number (``EBillingType``).

    0 no cost, 1 once, 2 monthly, 3 only with a proof of purchase, such as a key, 4 guest pass, 5
    hardware promotion, 6 gift, 7 granted automatically, 8 with a computer or a part of one, 9
    recurring option, 10 once, or by a key, 11 can be bought again, 12 free on demand, 13 rental,
    14 commercial license, 15 free commercial license.
    """
    license_type: Mapped[int | None]
    """The kind of license it gives, as Steam's number: see :attr:`License.license_type`."""
    status: Mapped[int | None]
    """Whether it can be got (``EPackageStatus``): 0 yes, 1 as a preorder, 2 no, 3 invalid."""
    contents: Mapped[str | None]
    """All that Steam tells of it, as a JSON object, its apps and its depots included."""


class License(SteamBase):
    """
    What the account was granted for one package: when, how, and from which country.

    Steam's latest list gives the rows, ended licenses among them, and can name a package twice.
    """

    __tablename__ = "license"
    __table_args__ = STRICT

    position: Mapped[int] = mapped_column(primary_key=True)
    """Its place in Steam's list, from 0."""
    packageid: Mapped[int] = mapped_column(ForeignKey(Package.packageid), index=True)
    """The package it is for."""
    time_created: Mapped[str | None]
    """When it was granted."""
    time_next_process: Mapped[str | None]
    """When Steam next looks at it, such as to renew it."""
    minute_limit: Mapped[int | None]
    """How many minutes it can be played for, when it has a limit."""
    minutes_used: Mapped[int | None]
    """How many of them were used."""
    payment_method: Mapped[str | None]
    """
    How it was paid for, in words, such as ``card``.

    The others are ``key``, ``PayPal``, ``gift``, ``automatic``, ``wallet``, ``promotion``,
    ``subscription`` and ``free``; then come Steam's own names for the rarer ones
    (``EPaymentMethod``), and the number of one that this release doesn't know.
    """
    flags: Mapped[int | None]
    """
    What else Steam says of it, as the sum of these numbers (``ELicenseFlags``).

    1 renews, 2 failed to renew, 4 pending, 8 expired, 16 cancelled by the user, 32 cancelled by
    Steam, 64 low-violence version, 128 brought over from Steam's older system, 256 runs only in
    its region, 512 that restriction has ended, 1024 cancelled over a disputed payment, 2048 not
    activated, 8192 refund pending, 16384 borrowed, 32768 works whatever the app's release state,
    262144 cancelled by the publisher, 524288 not permanent, 1048576 the preferred one to borrow.
    """
    in_force: Mapped[bool]
    """
    Whether it is the account's own and hasn't ended.

    It isn't when its flags hold pending, expired, cancelled, not activated or borrowed.
    """
    purchase_country_code: Mapped[str | None]
    """The code of the country it was got from, such as ``BR``."""
    license_type: Mapped[int | None]
    """
    The kind of license it is, as Steam's number (``ELicenseType``).

    0 none, 1 a single purchase, 2 the same with limited use, 3 a recurring charge, 4 the same with
    limited use, 5 the same with limited use and overages, 6 recurring option, 7 limited use,
    activated later.
    """
    territory_code: Mapped[int | None]
    """Steam's number for the territory it is for."""
    change_number: Mapped[int | None]
    """Steam's number for the last change made to it."""
    owner_id: Mapped[int | None]
    """The account ID of its owner: another account's, when it is borrowed."""
    initial_period: Mapped[int | None]
    """How long its first period lasts, in :attr:`initial_time_unit`."""
    initial_time_unit: Mapped[int | None]
    """Steam's number for the unit of its first period."""
    renewal_period: Mapped[int | None]
    """How long each renewal lasts, in :attr:`renewal_time_unit`."""
    renewal_time_unit: Mapped[int | None]
    """Steam's number for the unit of its renewals."""
    master_package_id: Mapped[int | None]
    """The package that brought it, when it came with another."""


class PackageApp(SteamBase):
    """An app a package holds, whether the store describes it or not."""

    __tablename__ = "package_app"
    __table_args__ = STRICT_WITHOUT_ROWID

    packageid: Mapped[int] = mapped_column(ForeignKey(Package.packageid), primary_key=True)
    """The package."""
    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True, index=True)
    """The app."""
