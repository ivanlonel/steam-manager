"""Turn an account's lists into rows: the public ones, and those only a sign-in reads."""

from collections import Counter
from typing import TYPE_CHECKING, Final

from steam_manager.db.schema.account import (
    AppliedTag,
    FollowedApp,
    IgnoredApp,
    LibraryCollectionApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.loader.rows import iso
from steam_manager.steam.models.account import (
    LibraryCollection,
    LibraryCollectionEntry,
    StoreUserdataAnswer,
)
from steam_manager.steam.writes import IgnoreReason, TagVote

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from steam_manager.loader.rows import Findings, Rows
    from steam_manager.steam.models.account import (
        AppliedTagsAnswer,
        FollowedAppsAnswer,
        LibraryCollectionsAnswer,
        WishlistAnswer,
        WishlistCategoriesAnswer,
        WishlistMembership,
    )

__all__ = [
    "IGNORED_REASONS",
    "applied",
    "categories",
    "followed",
    "ignored",
    "library_collections",
    "wishlist",
]

IGNORED_REASONS: Final = {int(reason): reason.label for reason in IgnoreReason}
"""What an ignored app's reason means, as Augmented Steam documents it; others keep a number."""


def wishlist(answer: WishlistAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the ``GetWishlist`` answer into a row per app, in Steam's order.

    :param answer: The answer.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    """
    response = answer.response
    findings.rest(answer, "wishlist", {"response"})
    findings.rest(response, "wishlist.response", {"items"})
    # Positions count from 1, as the notebook's line numbers did.
    for position, item in enumerate(response.items if response else (), 1):
        findings.rest(item, "wishlist.response.items[]", {"appid", "priority", "date_added"})
        rows.add(
            WishlistItem,
            appid=item.appid,
            position=position,
            priority=item.priority or None,  # 0 means unranked
            date_added=iso(item.date_added),
        )


def followed(answer: FollowedAppsAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the ``GetGamesFollowed`` answer into a row per app.

    :param answer: The answer.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    """
    response = answer.response
    findings.rest(answer, "followed_apps", {"response"})
    findings.rest(response, "followed_apps.response", {"appids"})
    for appid in response.appids if response else ():
        rows.add(FollowedApp, appid=appid)


def ignored(answer: StoreUserdataAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the store's userdata into a row per ignored app, with its reason.

    :param answer: The answer.
    :param rows: Where the rows go.
    :param findings: Where fields nothing declares are counted: of the declared ones, only the
        ignored apps are stored, and the rest are owed to a later milestone.
    """
    findings.rest(answer, "store_userdata", StoreUserdataAnswer.model_fields.keys())
    for appid, reason in dict(answer.rgIgnoredApps or {}).items():
        rows.add(IgnoredApp, appid=appid, reason=IGNORED_REASONS.get(reason, str(reason)))


def applied(appid: int, answer: AppliedTagsAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the user's own tags on an app into a row each, applied or reported.

    :param appid: The app.
    :param answer: The tags, as the app's store page lists them.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    """
    findings.rest(answer, "applied_tags", {"user_tags"})
    # browseable is the tag's, not the user's, and the last two follow from the vote: skipped.
    used = {"tagid", "name", "is_reported", "browseable", "report_type", "weight"}
    for tag in answer.user_tags:
        findings.rest(tag, "applied_tags.user_tags[]", used)
        vote = TagVote.REPORTED if tag.is_reported else TagVote.APPLIED
        rows.add(AppliedTag, appid=appid, tagid=tag.tagid, name=tag.name, vote=str(vote))


def categories(
    answer: WishlistCategoriesAnswer,
    rows: Rows,
    findings: Findings,
    *,
    memberships: Iterable[WishlistMembership],
    wishlisted: Collection[int],
) -> None:
    """
    Turn the wishlist's categories into rows, and each wishlisted app's place in them.

    :param answer: The ``GetWishlistCategories`` answer.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores, and memberships that can't be stored, are
        counted; so is a category whose count its memberships don't give.
    :param memberships: Each app's categories, as ``GetWishlistSortedFiltered`` sent them.
    :param wishlisted: The apps the wishlist holds: only theirs are stored.
    """
    response = answer.response
    findings.rest(answer, "wishlist_categories", {"response"})
    findings.rest(response, "wishlist_categories.response", {"categories"})
    counts: dict[int | None, int | None] = {}
    for category in response.categories if response else ():
        findings.rest(
            category,
            "wishlist_categories.response.categories[]",
            {"categoryid", "name", "item_count", "notification_opt_in"},
        )
        rows.add(
            WishlistCategory,
            categoryid=category.categoryid,
            name=category.name,
            notification_opt_in=category.notification_opt_in,
        )
        counts[category.categoryid] = category.item_count
    found: Counter[int | None] = Counter()
    for item in memberships:
        # priority and date_added: the wishlist holds them; store_item: the app's full entry.
        findings.rest(
            item,
            "wishlist_item_categories",
            {"appid", "category_ids", "priority", "date_added", "store_item"},
        )
        # The archive keeps the last answer of an app off the wishlist: it contradicts nothing.
        for categoryid in item.category_ids if item.appid in wishlisted else ():
            listed = categoryid in counts
            findings.same("wishlist_item_categories.category_ids", stored=True, derived=listed)
            if listed:
                rows.add(WishlistItemCategory, appid=item.appid, categoryid=categoryid)
                found[categoryid] += 1
    for key, item_count in counts.items():
        if item_count is not None:
            findings.same("wishlist_categories.item_count", item_count, found[key])


def library_collections(answer: LibraryCollectionsAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the library collections into a row per app of each.

    A dynamic one gives none: the client works its apps out, and the answer holds only those the
    user put in by hand, which would pass for all of it.

    :param answer: The entries of the collections, deleted ones among them.
    :param rows: Where the rows go.
    :param findings: Where fields nothing declares are counted: the declared ones either make the
        rows, or say why there are none and how Steam merges two computers' changes.
    """
    path = "library_collections.entries[]"
    findings.rest(answer, "library_collections", {"entries"})
    for entry in answer.entries:
        findings.rest(entry, path, LibraryCollectionEntry.model_fields.keys())
        found = entry.value
        findings.rest(found, f"{path}.value", LibraryCollection.model_fields.keys())
        if found is None or found.filterSpec is not None:
            continue
        for appid in found.added:
            # Steam can leave the id of a non-Steam game here, from 2**31 up.
            if 0 < appid < 2**31:
                rows.add(
                    LibraryCollectionApp,
                    appid=appid,
                    collectionid=found.id,
                    collection=found.name,
                )
