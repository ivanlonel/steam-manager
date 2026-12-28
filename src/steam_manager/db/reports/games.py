"""The games report: every app the store or the account knows, with all that is known of it."""

from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import (
    Float,
    Integer,
    Text,
    aggregate_order_by,
    and_,
    case,
    exists,
    func,
    inspect,
    join,
    select,
    union,
)
from sqlalchemy.orm import aliased
from sqlalchemy.sql.functions import coalesce

from steam_manager.db.account_apps import ACCOUNT_SELECTS
from steam_manager.db.app_names import app_name
from steam_manager.db.reports.missing_dlc import missing_dlc_columns
from steam_manager.db.reports.scores import (
    history_total,
    labelled,
    merged,
    score_label,
    scores,
)
from steam_manager.db.reports.store_columns import (
    Store,
    active_discounts,
    content_descriptors,
    genres,
    itad_columns,
    library_collections,
    outside_columns,
    rating_descriptors,
    store_categories,
    store_columns,
    tracking_columns,
    wishlist_categories,
)
from steam_manager.db.schema.account import AppliedTag, FollowedApp, IgnoredApp, WishlistItem
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.augmented import AugmentedApp
from steam_manager.db.schema.classification import AppLanguage, AppTag
from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.db.schema.itad import ItadApp
from steam_manager.db.schema.library import AchievementProgress, OwnedGame, Playtime, PrivateApp
from steam_manager.db.schema.licenses import License, PackageApp
from steam_manager.db.schema.lookups import Language, Tag
from steam_manager.db.schema.reviews import (
    AppReviewHistogram,
    AppReviewSummary,
    ReviewHistory,
)

if TYPE_CHECKING:
    from collections.abc import Collection

    from sqlalchemy import ColumnElement, SQLColumnExpression

    from steam_manager.db.reports.scores import Columns, Report
    from steam_manager.db.schema import SteamBase

__all__ = ["games"]

_SHOWN_APP_COLUMNS: Final = ("name", "type", "is_listed", "steam_release_date")
"""The columns of ``app`` the notebook's columns show already."""

# Only columns of store.app: one of another alias would join every row of its table to each app.
_LISTED_COLUMNS: Final = {
    "publishers": "publishers",
    "developers": "developers",
    "franchises": "franchises",
    "manufacturers": "extra.links_and_info.manufacturers",
    "demos": "demos",
    "standalone_demos": "standalone_demos",
    "playtests": "playtests",
    "dlc_parent_appids": "dlc_parent_appids",
    "related_f2p_appid": "related_f2p.appid",
    "related_f2p_header_text": "related_f2p.header_text",
    "related_f2p_description_text": "related_f2p.description_text",
    "season_pass_appid": "extra.season_pass.appid",
    "interactive_elements": "extra.interactive_elements",
    "rating_type": "rating_type",
    "steam_awards": "extra.steam_award",
    "available_documents": "extra.links_and_info.available_documents",
    "genreids": "extra.links_and_info.genreids",
    "anticheat_name_loc": "extra.anticheat.name_loc",
}
"""The store columns no table holds once per app, and what the account's lists call each."""


def _every_column(
    source: type[SteamBase], *, prefix: str = "", leave_out: Collection[str] = ()
) -> dict[str, SQLColumnExpression[Any]]:
    """
    Name every column of a table holding one row per app, but its keys and its BBCode texts.

    The BBCode texts are long: the app page shows them, and the owner chose the short ones only.

    :param source: The table's model, or its alias in the report.
    :param prefix: What each name starts with, where the column's own name would be unclear.
    :param leave_out: Columns not to name, such as those the report shows already.
    :return: The columns, in the table's order, by name.
    """
    mapper = inspect(source).mapper
    keys = {column.key for column in mapper.primary_key}
    return {
        f"{prefix}{attribute.key}": getattr(source, attribute.key)
        for attribute in mapper.column_attrs
        if attribute.key not in keys
        and attribute.key not in leave_out
        and not attribute.key.endswith("_bbcode")
    }


def _summary(summary: type[AppReviewSummary], prefix: str) -> dict[str, SQLColumnExpression[Any]]:
    """
    Name a review summary's columns, its score's label among them.

    :param summary: The summary's alias.
    :param prefix: What each name starts with: the summary's scope.
    :return: The count, the percentage, the score and its label, by name.
    """
    label = score_label(summary)
    return {**_every_column(summary, prefix=prefix), f"{prefix}review_score_label": label}


def _tags(appid: SQLColumnExpression[int]) -> ColumnElement[Any]:
    """
    List an app's tags by name, the heaviest first, leaving out a tag without a name.

    :param appid: The app's appid in the report.
    :return: One JSON array, blank when the app has none.
    """
    names = aggregate_order_by(func.json_group_array(Tag.name), AppTag.weight.desc(), AppTag.tagid)
    return (
        select(func.nullif(names, "[]", type_=Text))
        .select_from(join(AppTag, Tag, AppTag.tagid == Tag.tagid))
        .where(AppTag.appid == appid, Tag.name.is_not(None))
        .scalar_subquery()
    )


def _applied_tags(appid: SQLColumnExpression[int]) -> ColumnElement[Any]:
    """
    List the tags the user applied to an app, by name, without the ones they reported.

    :param appid: The app's appid in the report.
    :return: One JSON array, blank when there is none known; a tag without a name is left out.
    """
    names = aggregate_order_by(func.json_group_array(AppliedTag.name), AppliedTag.name)
    return (
        select(func.nullif(names, "[]", type_=Text))
        .where(
            AppliedTag.appid == appid,
            AppliedTag.vote == "applied",
            AppliedTag.name.is_not(None),
        )
        .scalar_subquery()
    )


def _languages(
    appid: SQLColumnExpression[int], flag: SQLColumnExpression[bool | None]
) -> ColumnElement[Any]:
    """
    List the languages an app supports one way, by name, in Steam's order of languages.

    :param appid: The app's appid in the report.
    :param flag: The way: ``supported`` (the interface), ``full_audio`` or ``subtitles``.
    :return: One JSON array, blank when the app has none; a language without a name is left out.
    """
    names = aggregate_order_by(func.json_group_array(Language.name), AppLanguage.elanguage)
    return (
        select(func.nullif(names, "[]", type_=Text))
        .select_from(join(AppLanguage, Language, AppLanguage.elanguage == Language.elanguage))
        .where(AppLanguage.appid == appid, flag.is_(True), Language.name.is_not(None))
        .scalar_subquery()
    )


def _licenses(appid: SQLColumnExpression[int]) -> dict[str, ColumnElement[Any]]:
    """
    Say when and how the account first got an app, from its licenses in force.

    :param appid: The app's appid in the report.
    :return: The earliest license's day, payment method and country, then how many there are, by
        name; each blank when there is none.
    """
    held = (
        select()
        .select_from(join(PackageApp, License, PackageApp.packageid == License.packageid))
        .where(PackageApp.appid == appid, License.in_force.is_(True))
    )
    # One license gives all three: its place in Steam's list settles two of one moment.
    first = held.order_by(License.time_created.nulls_last(), License.position).limit(1)
    columns = {
        "license_date": first.add_columns(func.substr(License.time_created, 1, 10, type_=Text)),
        "license_payment": first.add_columns(License.payment_method),
        "license_country": first.add_columns(License.purchase_country_code),
        "license_count": held.add_columns(func.nullif(func.count(), 0, type_=Integer)),
    }
    return {name: query.scalar_subquery() for name, query in columns.items()}


def _app_info(
    appid: SQLColumnExpression[int], column: SQLColumnExpression[Any]
) -> ColumnElement[Any]:
    """
    Look up a fact of an app's app info, by the table's key.

    :param appid: The app's appid in the report.
    :param column: The fact's column of ``app_info``.
    :return: The fact; blank for an app without app info.
    """
    return select(column).where(AppInfo.appid == appid).scalar_subquery()


def _sizes(appid: SQLColumnExpression[int]) -> dict[str, ColumnElement[Any]]:
    """
    Say how large an app is, in millions of bytes to one decimal.

    :param appid: The app's appid in the report.
    :return: What Steam installs, then what it downloads for that, by name.
    """
    sizes = {"install_mb": AppInfo.install_bytes, "download_mb": AppInfo.download_bytes}
    return {
        name: func.round(_app_info(appid, size) / 1_000_000.0, 1, type_=Float)
        for name, size in sizes.items()
    }


def _play_times(library: type[OwnedGame]) -> dict[str, SQLColumnExpression[Any]]:
    """
    Name an app's play times: 0 minutes for a game owned and never played, to be filtered by.

    :param library: The library's alias in the report.
    :return: The columns, in the table's order, by name.
    """
    return {
        name: case((library.appid.is_not(None), coalesce(column, 0)), else_=column)
        if name.startswith("playtime_")
        else column
        for name, column in _every_column(Playtime).items()
    }


def games(home_country: str) -> Report:
    """
    Build the games report: one row per app the store described or of the account's, by appid.

    The notebook's columns come first, then every column of each table holding one row per app,
    the short texts but not the BBCode ones, then its tags, the user's own among them, genres,
    store categories, content descriptors and languages, then what else the account's own lists
    say of an app, such as its credits and demos. The price shows only for apps the home
    store described, in its currency, as the notebook showed only Brazilian prices. The library,
    the licenses and the ignored apps are known only to a sync signed in. The tracking status and
    custom lists are the user's own data. The apps of the account the store no longer describes are
    there too, under the name the library gives them, or else the one Steam's client shows, and so
    is one the user organized that no sync has fetched.

    :param home_country: The profile's home country.
    :return: The query behind ``v_games``.
    """
    # One flat UNION: through UNION ALL the grid's first page took 278 ms instead of none, and
    # read from ``app`` alone the report would miss the apps no sync has fetched (measured
    # 2026-12-17).
    appid = union(select(App.appid), *ACCOUNT_SELECTS).subquery("d").c.appid
    store = Store.aliases()
    totals, app, summary = store.totals, store.app, store.filtered
    best, offer, price = store.best, store.offer, store.price
    listed = store_columns(store, home_country)
    # Aliased, so that the flags' EXISTS below reads the tables, not these joins.
    wished = aliased(WishlistItem, name="w")
    library = aliased(OwnedGame, name="g")
    ignored = aliased(IgnoredApp, name="i")
    notebook: Columns = {
        "appid": appid,
        "name": app_name(app.name, appid),
        "type": func.coalesce(app.type, _app_info(appid, AppInfo.type)),
        "is_listed": app.is_listed,
        "review_count": case(
            (totals.appid.is_not(None), func.coalesce(summary.review_count, 0)),
            else_=summary.review_count,
        ),
        "percent_positive": case((summary.review_count > 0, summary.percent_positive)),
        "positive": totals.positive,
        "negative": totals.negative,
        "counts_exact": totals.counts_exact,
        **scores(totals),
        "price": func.coalesce(price.original_price_in_cents, price.final_price_in_cents) / 100.0,
        **itad_columns(),
        "steam_release_date": func.substr(app.steam_release_date, 1, 10, type_=Text),
        **outside_columns(),
        "wishlist": exists().where(WishlistItem.appid == appid),
        "owned": exists().where(OwnedGame.appid == appid),
        "ignored": exists().where(IgnoredApp.appid == appid),
        "followed": exists().where(FollowedApp.appid == appid),
        # Where the notebook had its status: the glossary's term, and when and in what lists.
        **tracking_columns(appid),
    }
    columns = merged(
        notebook,
        _every_column(app, leave_out=_SHOWN_APP_COLUMNS),
        _every_column(store.text),
        {"review_score": summary.review_score, "review_score_label": score_label(summary)},
        _summary(store.language, "language_"),
        _summary(store.unfiltered, "unfiltered_"),
        _every_column(AppReviewHistogram, prefix="histogram_"),
        {"offer_kind": offer.kind, "offer_id": offer.id},
        _every_column(best, prefix="offer_", leave_out={"is_best"}),
        _every_column(offer, prefix="offer_"),
        _every_column(price, leave_out={"fetched_at"}),
        {"price_fetched_at": price.fetched_at},
        _every_column(AugmentedApp, leave_out=outside_columns()),
        _every_column(IgdbApp, leave_out=outside_columns()),
        _every_column(ItadApp, leave_out={*itad_columns(), "country"}),
        _every_column(library),
        _play_times(library),
        {"is_private": exists().where(PrivateApp.appid == appid)},
        _every_column(AchievementProgress, prefix="achievements_"),
        _every_column(wished, prefix="wishlist_"),
        _every_column(ignored, prefix="ignored_"),
        _licenses(appid),
        _sizes(appid),
        missing_dlc_columns(appid, app.type, home_country),
        {
            "tags": _tags(appid),
            "applied_tags": _applied_tags(appid),
            "genres": genres(app),
            "store_categories": store_categories(app),
            "content_descriptorids": content_descriptors(app),
            "interface_languages": _languages(appid, AppLanguage.supported),
            "full_audio_languages": _languages(appid, AppLanguage.full_audio),
            "subtitle_languages": _languages(appid, AppLanguage.subtitles),
            "wishlist_categories": wishlist_categories(appid),
            "library_collections": library_collections(appid),
            "hist_positive": history_total(ReviewHistory.recommendations_up, appid),
            "hist_negative": history_total(ReviewHistory.recommendations_down, appid),
            "active_discounts": active_discounts(store, home_country),
            **{name: listed[theirs] for name, theirs in _LISTED_COLUMNS.items()},
            "rating_descriptors": rating_descriptors(app),
        },
    )
    return (
        select(*labelled(columns))
        .select_from(appid.table)
        .outerjoin(totals, totals.appid == appid)
        .outerjoin(app, app.appid == appid)
        .outerjoin(store.text, store.text.appid == appid)
        .outerjoin(summary, and_(summary.appid == appid, summary.scope == "filtered"))
        .outerjoin(
            store.language,
            and_(store.language.appid == appid, store.language.scope == "language"),
        )
        .outerjoin(
            store.unfiltered,
            and_(store.unfiltered.appid == appid, store.unfiltered.scope == "unfiltered"),
        )
        .outerjoin(AppReviewHistogram, AppReviewHistogram.appid == appid)
        .outerjoin(best, and_(best.appid == appid, best.is_best.is_(True)))
        .outerjoin(offer, and_(offer.kind == best.kind, offer.id == best.id))
        .outerjoin(
            price,
            and_(
                price.kind == best.kind,
                price.id == best.id,
                price.country == home_country,
                app.store_country == home_country,
            ),
        )
        .outerjoin(AugmentedApp, AugmentedApp.appid == appid)
        .outerjoin(IgdbApp, IgdbApp.appid == appid)
        .outerjoin(ItadApp, and_(ItadApp.appid == appid, ItadApp.country == home_country))
        .outerjoin(library, library.appid == appid)
        .outerjoin(Playtime, Playtime.appid == appid)
        .outerjoin(AchievementProgress, AchievementProgress.appid == appid)
        .outerjoin(wished, wished.appid == appid)
        .outerjoin(ignored, ignored.appid == appid)
        .order_by(appid)
    )
