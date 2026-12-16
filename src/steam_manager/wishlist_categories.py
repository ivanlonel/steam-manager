"""The categories the account sorts its wishlist into, as the last signed-in sync left them."""

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple
from unicodedata import normalize

from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.db.schema.account import WishlistCategory, WishlistItemCategory
from steam_manager.organize.common import (
    UserDataError,
    clean_name,
    name_problem,
    require_loaded,
)
from steam_manager.sync import Step

if TYPE_CHECKING:
    from sqlalchemy import Engine

__all__ = ["Category", "CategoryChange", "categories", "change_of", "find_category"]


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

    @property
    def shown(self) -> str:
        """Its name, or words for one that is blank."""
        return (self.name or "").strip() or "a category without a name"

    @property
    def nameable(self) -> bool:
        """Whether a request can name it: not when its name is blank or holds a control."""
        return bool((self.name or "").strip()) and name_problem(self.name or "", "") is None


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


def _seen(name: str) -> str:
    """
    Reduce a category's name to what tells it from another's: not its case, nor its spaces.

    :param name: The name.
    :return: It in one case, its accents composed, each run of spaces as one and none around it.
    """
    return " ".join(normalize("NFC", name).split()).casefold()


def find_category(engine: Engine, name: str) -> Category | None:
    """
    Find a wishlist category by its name: the exact one, else one that looks the same.

    Told that there is none, the user could create it again, which nothing undoes.

    :param engine: The profile database.
    :param name: The name.
    :return: The category, or ``None`` when none has the name.
    :raise UserDataError: When several have it, or no signed-in sync has fetched them.
    """
    alike = [
        each
        for each in categories(engine)
        if each.name is not None and _seen(each.name) == _seen(name)
    ]
    found = [each for each in alike if each.name == name] or alike
    if len(found) > 1:
        message = (
            f"{len(found)} wishlist categories are called {name}: rename one on the store's page"
        )
        raise UserDataError(message)
    return found[0] if found else None


@dataclass(frozen=True, slots=True)
class CategoryChange:
    """A new name for a wishlist category, or its notifications turned on or off."""

    category: Category
    """The category, as the last sync left it."""
    to: str | bool
    """Its new name, or whether its notifications are to be on."""

    @property
    def action(self) -> str:
        """What the command line calls it, such as ``category rename``."""
        return f"category {'rename' if isinstance(self.to, str) else 'notify'}"

    @property
    def needed(self) -> bool:
        """Whether the category isn't so already."""
        now = self.category.name if isinstance(self.to, str) else self.category.notifies
        return now != self.to

    def lines(self) -> list[str]:
        """
        Tell the preview, for the user to agree to.

        :return: What it will do, or that nothing would change.
        """
        if self.needed:
            return [self._told("Rename", "Turn")]
        if isinstance(self.to, str):
            return [f"Nothing to change: at the last sync, it was already called {self.to}."]
        state = "on" if self.to else "off"
        return [f"Nothing to change: at the last sync, its notifications were already {state}."]

    def done(self) -> str:
        """
        Say what it did.

        :return: Such as ``Renamed the wishlist category Co-op to Duo.``.
        """
        return self._told("Renamed", "Turned")

    def _told(self, renaming: str, turning: str) -> str:
        """
        Name the category and what becomes of it.

        :param renaming: The verb of a rename.
        :param turning: The verb of the notifications.
        :return: The sentence.
        """
        which = f"the wishlist category {self.category.name or 'without a name'}"
        if isinstance(self.to, str):
            return f"{renaming} {which} to {self.to}."
        return f"{turning} the notifications of {which} {'on' if self.to else 'off'}."


def change_of(engine: Engine, name: str, *, to: str | bool) -> CategoryChange:
    """
    Work out a change to one of the wishlist's categories.

    :param engine: The profile database, which is only read.
    :param name: The category's name.
    :param to: Its new name, or whether its notifications are to be on.
    :return: The change, which may not be needed.
    :raise UserDataError: When there is no such category, the new name is blank or another
        category's, or no signed-in sync has fetched them.
    """
    name = clean_name(name, "wishlist category")
    found = find_category(engine, name)
    if found is None:
        message = f"no wishlist category is called {name}"
        raise UserDataError(message)
    if isinstance(to, str):
        to = clean_name(to, "wishlist category")
        for each in categories(engine):
            if each != found and _seen(each.name or "") == _seen(to):
                message = f"the wishlist has a category called {each.name} already"
                raise UserDataError(message)
    return CategoryChange(found, to)
