"""The categories the account sorts its wishlist into, as the last signed-in sync left them."""

from collections import defaultdict
from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.db.schema.account import WishlistCategory, WishlistItemCategory
from steam_manager.organize.common import UserDataError, require_loaded
from steam_manager.sync import Step

if TYPE_CHECKING:
    from sqlalchemy import Engine

__all__ = ["Category", "categories", "find_category"]


class Category(NamedTuple):
    """A wishlist category."""

    categoryid: int
    """Its id, which is how Steam's requests name it."""
    name: str | None
    """Its name, or ``None`` when Steam sent none."""
    notifies: bool
    """Whether Steam tells the account about its apps."""
    apps: frozenset[int]
    """The wishlisted apps in it."""


def categories(engine: Engine) -> list[Category]:
    """
    Read the wishlist's categories.

    :param engine: The profile database.
    :return: Each one, empty ones too, by name whatever the case.
    :raise UserDataError: When no signed-in sync has fetched them.
    """
    apps: defaultdict[int, set[int]] = defaultdict(set)
    with engine.connect() as connection:
        require_loaded(
            connection,
            Kind.WISHLIST_CATEGORIES,
            "no signed-in sync has fetched the wishlist's categories yet",
            sync=Step.WISHLIST,
        )
        placed = select(WishlistItemCategory.appid, WishlistItemCategory.categoryid)
        for row in connection.execute(placed):
            apps[row.categoryid].add(row.appid)
        rows = connection.execute(select(WishlistCategory.__table__)).all()
    found = [
        Category(
            row.categoryid,
            row.name,
            bool(row.notification_opt_in),
            frozenset(apps[row.categoryid]),
        )
        for row in rows
    ]
    return sorted(found, key=lambda each: ((each.name or "").casefold(), each.categoryid))


def find_category(engine: Engine, name: str) -> Category | None:
    """
    Find a wishlist category by its name: the exact one, else one that differs by case alone.

    :param engine: The profile database.
    :param name: The name.
    :return: The category, or ``None`` when none has the name.
    :raise UserDataError: When several have it, or no signed-in sync has fetched them.
    """
    alike = [
        each
        for each in categories(engine)
        if each.name is not None and each.name.casefold() == name.casefold()
    ]
    found = [each for each in alike if each.name == name] or alike
    if len(found) > 1:
        message = (
            f"{len(found)} wishlist categories are called {name}: rename one on the store's page"
        )
        raise UserDataError(message)
    return found[0] if found else None
