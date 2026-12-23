"""A fake Steam for the sync's tests: recorded answers, and made-up ones, routed by path."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NoReturn
from urllib.parse import parse_qsl

import httpx2

from tests._fakes import FakeClock, no_dial, transport_for
from tests.steam_manager._cm import FakeCM
from tests.steam_manager._tokens import fake_token

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from steam_manager.transport import Transport
    from tests.steam_manager._cm import Reaction, Received

FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "steam"
"""The recorded Steam answers."""
AUGMENTED: Final = (
    Path(__file__).parents[1] / "fixtures" / "augmented_steam" / "augmented_app-620.json"
)
"""The answer Augmented Steam's server gives about any app: the one recorded for 620."""
IGDB_FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "igdb"
"""The answers recorded from IGDB and Twitch, about a few public apps."""
ITAD_FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "itad"
"""The answers recorded from IsThereAnyDeal, about a few public apps."""
TOKEN: Final = fake_token(76561197960265729, datetime(2030, 1, 1, tzinfo=UTC))
"""The access token the fake Steam accepts; it refuses any other as Steam does."""

type Item = dict[str, object]
"""A store item, as ``GetItems`` or ``Query`` sends it."""


def recorded(name: str) -> Any | None:  # noqa: ANN401  # JSON of any shape
    """
    Read a recorded answer, when there is one.

    :param name: Its path under the fixtures, such as ``store_item/620-BR.json``.
    :return: Its JSON, or ``None`` when nothing was recorded under that name.
    """
    path = FIXTURES / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def not_sold(appid: int) -> Item:
    """
    Make the answer a store gives for an app it doesn't sell, as 12170's recorded one is.

    :param appid: The app.
    :return: The item, with ``success`` 15.
    """
    return {
        "item_type": 0,
        "id": appid,
        "success": 15,
        "visible": False,
        "name": "",
        "store_url_path": "app/0/",
        "store_url_slug": "",
        "appid": 0,
    }


def sold(appid: int, **fields: object) -> Item:
    r"""
    Make a short store item for an app a store sells.

    :param appid: The app.
    :param \*\*fields: Fields to add or replace, such as ``reviews``.
    :return: The item.
    """
    return {
        "item_type": 0,
        "id": appid,
        "success": 1,
        "visible": True,
        "name": f"App {appid}",
        "appid": appid,
        "type": 0,
    } | fields


def store_page(
    appid: int,
    mine: Sequence[Item],
    *,
    shown: Sequence[Item] = (),
    signed_in: bool = True,
    token: str = TOKEN,
) -> str:
    """
    Write what matters of an app's store page: who is signed in, and what its tagging script gets.

    A page signed out makes the same call, with no tag of the user's, as a copy of 620's kept by
    the Web Archive does (read 2026-12-17).

    :param appid: The app.
    :param mine: The user's own tags, as the page lists them.
    :param shown: The app's tags, as the page lists them.
    :param signed_in: Whether the page is an account's.
    :param token: A token the page also holds, as a signed-in one does.
    :return: The page.
    """
    lists = [json.dumps(list(tags)).replace("/", r"\/") for tags in (shown, mine)]
    account, name = (22202, "a-login-name") if signed_in else (0, "")
    return f"""<!DOCTYPE html>
<html><body>
<script>g_AccountID = {account};</script>
<div id="application_config" data-account="{name}" data-store_token="{token}"></div>
<script type="text/javascript">
    $J( function() {{
        InitAppTagModal( {appid},
            {lists[0]},
            {lists[1]},
            "1_5_9__410",
            "1_5_9__411",
            null,
            false       );
    }});
</script>
</body></html>"""


def _unexpected(received: Received) -> NoReturn:
    """
    Fail the test: Steam's client servers were sent something it didn't script.

    :param received: What they were sent.
    :raise AssertionError: Always.
    """
    message = f"no message {received.number} to Steam's client servers was expected"
    raise AssertionError(message)


@dataclass
class FakeCategory:
    """A wishlist category, as the fake Steam keeps it."""

    name: str
    """Its name."""
    apps: set[int]
    """The apps in it."""
    notifies: bool = False
    """Whether its notifications are on."""


# One attribute per endpoint it shapes, and the requests it was sent.
class FakeSteam:  # pylint: disable=too-many-instance-attributes
    """Answers every endpoint the sync asks, and keeps what it was asked."""

    # Each argument shapes one endpoint's answers.
    def __init__(  # noqa: PLR0913  # pylint: disable=too-many-locals
        self,
        *,
        wishlist: Sequence[int] | Mapping[int, int] | None = None,
        categories: Mapping[int, FakeCategory] | None = None,
        followed: Sequence[int] | None = None,
        listings: Mapping[str, Sequence[int]] | None = None,
        totals: Mapping[str, int] | None = None,
        items: Mapping[tuple[int, str], Item] | None = None,
        reviews: Mapping[int, tuple[int, int]] | None = None,
        owned: Sequence[int] | None = None,
        ignored: Sequence[int] | Mapping[int, int] | None = None,
        private: Sequence[int] | None = None,
        votes: Mapping[int, Mapping[str, str]] | None = None,
        envelope: Mapping[str, object] | None = None,
        token: str = TOKEN,
        auth: Reaction = _unexpected,
        fail: Callable[[httpx2.Request], int | httpx2.Response | None] | None = None,
    ) -> None:
        """
        Shape the answers.

        :param wishlist: The wishlist's apps, ranked in order or each with its rank, 0 for an
            unranked one; the recorded wishlist when ``None``.
        :param categories: The wishlist's categories, by id; the recorded ones, which no write
            changes, when ``None``.
        :param followed: The followed apps; the recorded ones when ``None``.
        :param listings: The apps each country lists.
        :param totals: The total a country's listing reports, when not its length.
        :param items: Full entries by app and country, before the recorded ones; an app with
            neither isn't sold there.
        :param reviews: Each app's exact positive and negative totals; zero when missing.
        :param owned: The library's apps; the recorded library when ``None``.
        :param ignored: The ignored apps, each with Steam's number for why, 0 for a list without
            them; the recorded ones when ``None``.
        :param private: The private apps; the recorded ones when ``None``.
        :param votes: By app, the names of the tags the user applied or reported there, each with
            ``applied`` or ``reported``.
        :param envelope: Fields sent beside the items of every ``GetItems`` and
            ``GetAchievementsProgress`` answer.
        :param token: The access token it accepts.
        :param auth: How its client servers react, which sign-ins go through; they fail the test
            unless it is given.
        :param fail: Gives a status, or a whole answer, to answer a request with instead, or
            ``None``.
        """
        self.wishlist = wishlist
        """The wishlist's apps in order, or with their ranks; the recorded one when ``None``."""
        self.categories = None if categories is None else dict(categories)
        """The wishlist's categories, by id; the recorded ones when ``None``."""
        self.followed = followed
        """The followed apps; the recorded ones when ``None``."""
        self.listings: dict[str, Sequence[int]] = dict(listings or {})
        """The apps each country lists."""
        self.totals: dict[str, int] = dict(totals or {})
        """The total a country's listing reports, when not its length."""
        self.items: dict[tuple[int, str], Item] = dict(items or {})
        """Full entries by app and country, before the recorded ones."""
        self.reviews: dict[int, tuple[int, int]] = dict(reviews or {})
        """Each app's exact positive and negative totals."""
        self.owned = owned
        """The library's apps; the recorded library when ``None``."""
        self.ignored: dict[int, int] | None = None
        """Why each ignored app is, by Steam's number; the recorded ones when ``None``."""
        if ignored is not None:
            self.ignored = dict(
                ignored if isinstance(ignored, Mapping) else dict.fromkeys(ignored, 0)
            )
        self.private = private
        """The private apps; the recorded ones when ``None``."""
        self.votes: dict[int, dict[str, str]] = {
            appid: dict(tags) for appid, tags in (votes or {}).items()
        }
        """By app, the user's own tags there, each ``applied`` or ``reported``."""
        self.tags: dict[str, int] = {
            tag["name"]: tag["tagid"] for tag in (recorded("tags.json") or {})["response"]["tags"]
        }
        """Each tag's id, by its name."""
        self.envelope: dict[str, object] = dict(envelope or {})
        """Fields sent beside the items of every batched answer the sync asks."""
        self.token = token
        """The access token it accepts; any other is refused."""
        self.servers = FakeCM(auth)
        """Its client servers, which sign-ins go through."""
        self.fail: Callable[[httpx2.Request], int | httpx2.Response | None] = fail or (
            lambda _request: None
        )
        """Gives a status, or a whole answer, to answer a request with instead, or ``None``."""
        self.asked: list[tuple[str, dict[str, Any]]] = []
        """Each request's path and parameters, ``input_json`` decoded, in order."""

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """
        Answer a request, unless :attr:`fail` gives a status or an answer for it.

        A token other than :attr:`token` is refused as Steam refuses it: a 401 from the Web API,
        and userdata with every list empty from the store.

        :param request: The request.
        :return: The answer.
        """
        params: dict[str, Any] = dict(request.url.params)
        if request.url.host == "api.igdb.com":
            params["query"] = request.content.decode()  # Apicalypse, not a form
        elif request.url.host == "api.isthereanydeal.com":
            params["ids"] = json.loads(request.content)  # a JSON list, not a form
        elif request.url.path == "/wishlist/action":
            params |= json.loads(request.content)
        elif request.method == "POST":
            params |= dict(parse_qsl(request.content.decode()))
        if "input_json" in params:
            params["input_json"] = json.loads(params["input_json"])
        path = request.url.path
        self.asked.append((path, params))
        if isinstance(status := self.fail(request), httpx2.Response):
            return status
        if status is not None:
            return httpx2.Response(status, json={"response": {}})
        cookie = request.headers.get("Cookie", "")
        signed_in = cookie.endswith(f"%7C%7C{self.token}")
        if request.url.host == "store.steampowered.com" and path.startswith("/app/"):
            answer = self._store_page(int(path.split("/")[2]), signed_in=signed_in)
        elif path == "/dynamicstore/userdata/" and not signed_in:
            answer = httpx2.Response(200, json=recorded("account/store_userdata_refused.json"))
        elif params.get("access_token", self.token) != self.token:
            page = "<html><head><title>401 Unauthorized</title></head></html>"
            answer = httpx2.Response(401, html=page)
        elif (written := self._write(path, params, cookie)) is not None:
            answer = written
        else:
            answer = httpx2.Response(200, json=self._answer(path, params))
        return answer

    def _store_page(self, appid: int, *, signed_in: bool) -> httpx2.Response:
        """
        Make an app's store page, with the user's own tags when it is theirs.

        :param appid: The app.
        :param signed_in: Whether the login cookie holds the token.
        :return: The answer.
        """
        mine: list[Item] = [
            {
                "tagid": self.tags[name],
                "name": name,
                "is_reported": 1 if vote == "reported" else None,
                "report_type": 2 if vote == "reported" else None,
                "weight": -1 if vote == "reported" else 1,
                "browseable": True,
            }
            for name, vote in self.votes.get(appid, {}).items()
        ]
        page = store_page(appid, mine if signed_in else [], signed_in=signed_in, token=self.token)
        return httpx2.Response(200, html=page)

    def _write(self, path: str, params: Mapping[str, Any], cookie: str) -> httpx2.Response | None:
        """
        Change one of the account's lists, answering as Steam did live on 2026-12-15 and 16.

        :param path: The request's path.
        :param params: Its parameters.
        :param cookie: Its cookies.
        :return: The answer, or ``None`` for a request that only reads.
        """
        part = path.strip("/").split("/")[1]
        if (change := self._wishlist_writes().get(part)) is not None:
            return change(params["input_json"])
        if path == "/wishlist/action":
            return self._rank_wishlist(params["mp"][0], signed_in=f"%7C%7C{self.token};" in cookie)
        store = {
            "followgame": self._follow,
            "ignorerecommendation": self._ignore,
            "tagapp": self._vote,
        }
        if part not in store:
            return None
        if not cookie.endswith(f"%7C%7C{self.token}; sessionid={params['sessionid']}"):
            return httpx2.Response(401, text="null")
        return store[part](int(params["appid"]), params)

    def _follow(self, appid: int, params: Mapping[str, Any]) -> httpx2.Response:
        """
        Follow an app or stop, refusing one already so.

        :param appid: The app.
        :param params: The request's form.
        :return: The answer.
        """
        apps, adding = list(self.followed or ()), "unfollow" not in params
        changes = (appid in apps) != adding
        if changes:
            self.followed = [*apps, appid] if adding else [app for app in apps if app != appid]
        return httpx2.Response(200 if changes else 500, json=changes)

    def _ignore(self, appid: int, params: Mapping[str, Any]) -> httpx2.Response:
        """
        Ignore an app or stop.

        :param appid: The app.
        :param params: The request's form.
        :return: The answer.
        """
        self.ignored = {app: why for app, why in (self.ignored or {}).items() if app != appid}
        if params["remove"] == "0":
            self.ignored[appid] = int(params["ignore_reason"])
        return httpx2.Response(200, json={"success": True})

    def _vote(self, appid: int, params: Mapping[str, Any]) -> httpx2.Response:
        """
        Apply a tag to an app, report it or withdraw either, answering as Steam did on 2026-12-17.

        :param appid: The app.
        :param params: The request's form.
        :return: The answer.
        """
        name = params["tag"]
        tagid = int(params.get("tagid") or self.tags.setdefault(name, 900_000 + len(self.tags)))
        votes = self.votes.setdefault(appid, {})
        votes.pop(name, None)
        withdrawn, reported = "withdraw" in params, params.get("reporttype") == "2"
        if not withdrawn:
            votes[name] = "reported" if reported else "applied"
        answer = {
            "name": name,
            "tagid": tagid,
            "withdraw": withdrawn,
            "is_reported": reported,
            "browseable": True,
            "weight": -1 if reported else 1,
        }
        return httpx2.Response(200, json=answer)

    def _write_wishlist(self, appid: int, *, on: bool) -> httpx2.Response:
        """
        Put an app on the wishlist or take it off, refusing one already so.

        :param appid: The app.
        :param on: Whether to put it on.
        :return: The answer.
        """
        held = self.wishlist or ()
        if (appid in held) == on:
            refusal = {"x-eresult": "2" if on else "42"}
            return httpx2.Response(200, json={"response": {}}, headers=refusal)
        left = [app for app in held if app != appid]
        for category in (self.categories or {}).values():
            category.apps.discard(appid)
        if isinstance(held, Mapping):
            self.wishlist = {app: held[app] for app in left} | ({appid: 0} if on else {})
        else:
            self.wishlist = [*left, appid] if on else left
        body = {"response": {"wishlist_count": len(self.wishlist)}}
        return httpx2.Response(200, json=body, headers={"x-eresult": "1"})

    def _wishlist_writes(self) -> dict[str, Callable[[Mapping[str, Any]], httpx2.Response]]:
        """
        Name what answers each write of the wishlist, and of the categories a test gives.

        :return: Each method's answerer, which takes the request's ``input_json``.
        """
        return {
            "AddToWishlist": lambda asked: self._write_wishlist(asked["appid"], on=True),
            "RemoveFromWishlist": lambda asked: self._write_wishlist(asked["appid"], on=False),
            "SetWishlistItemCategoryBulk": self._sort,
            "RenameWishlistCategory": self._rename_category,
            "SetWishlistCategoryNotifications": self._notify_categories,
        }

    def _category(self, categoryid: int) -> Item:
        """
        Describe a category as Steam does.

        :param categoryid: The category.
        :return: Its JSON.
        """
        assert self.categories is not None
        category = self.categories[categoryid]
        return {
            "categoryid": str(categoryid),
            "name": category.name,
            "item_count": len(category.apps),
            "notification_opt_in": category.notifies,
        }

    def _sort(self, asked: Mapping[str, Any]) -> httpx2.Response:
        """
        Put apps in a category or take them out, as Steam did live on 2026-12-16.

        An app already so is in neither list of the answer, and one off the wishlist failed. Two
        answers weren't tried live: an id no category has is refused, and a name always creates
        one, even a name another has, so that a write which should send the id shows.

        :param asked: The request's ``input_json``.
        :return: The answer.
        """
        assert self.categories is not None
        if (name := asked.get("category_name")) is not None:
            categoryid = max(self.categories, default=100000) + 1
            self.categories[categoryid] = FakeCategory(name, set())
        elif (categoryid := int(asked["categoryid"])) not in self.categories:
            return httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "8"})
        apps = self.categories[categoryid].apps
        failed = [appid for appid in asked["appids"] if appid not in self._priorities()]
        updated = [
            appid
            for appid in asked["appids"]
            if appid not in failed and (appid in apps) == asked["remove"]
        ]
        apps.symmetric_difference_update(updated)
        lists = {"appids_updated": updated, "appids_failed": failed}
        body = {"category": self._category(categoryid)} | {
            key: value for key, value in lists.items() if value
        }
        return httpx2.Response(200, json={"response": body}, headers={"x-eresult": "1"})

    def _rename_category(self, asked: Mapping[str, Any]) -> httpx2.Response:
        """
        Rename a category.

        :param asked: The request's ``input_json``.
        :return: The answer.
        """
        assert self.categories is not None
        self.categories[int(asked["categoryid"])].name = asked["name"]
        return httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "1"})

    def _notify_categories(self, asked: Mapping[str, Any]) -> httpx2.Response:
        """
        Turn categories' notifications on or off.

        :param asked: The request's ``input_json``.
        :return: The answer.
        """
        assert self.categories is not None
        for each in asked["categories"]:
            self.categories[int(each["categoryid"])].notifies = each["notification_opt_in"]
        return httpx2.Response(200, json={"response": {}}, headers={"x-eresult": "1"})

    def _priorities(self) -> dict[int, int]:
        """
        Tell each wishlisted app's rank.

        :return: The ranks given, or counted from 1 for apps given in order.
        """
        if isinstance(self.wishlist, Mapping):
            return dict(self.wishlist)
        return {appid: place for place, appid in enumerate(self.wishlist or (), start=1)}

    def _rank_wishlist(
        self, pairs: Sequence[Mapping[str, int]], *, signed_in: bool
    ) -> httpx2.Response:
        """
        Give wishlisted apps new ranks, passing over any other app.

        :param pairs: Each app's ``appid`` and ``priority``.
        :param signed_in: Whether the login cookie holds the token.
        :return: The answer.
        """
        if not signed_in:
            return httpx2.Response(200, json={"data": {"result": 15}})
        held = self._priorities()
        self.wishlist = held | {
            pair["appid"]: pair["priority"] for pair in pairs if pair["appid"] in held
        }
        return httpx2.Response(200, json={"data": {"result": 1}})

    def methods(self) -> list[str]:
        """
        Name each request's method or page, such as ``GetItems`` or ``appdetails``, in order.

        :return: The names.
        """
        parts = [path.strip("/").split("/") for path, _ in self.asked]
        first = {"appreviewhistogram", "app", "lookup"}
        return [part[0] if part[0] in first else part[1] for part in parts]

    def augmented_asked(self) -> list[int]:
        """
        List the apps Augmented Steam's server was asked about, in order.

        :return: The appids.
        """
        return [
            int(path.split("/")[2])
            for path, _ in self.asked
            if path.startswith("/app/") and path.endswith("/v2")
        ]

    def pages_asked(self) -> list[int]:
        """
        List the apps whose store page was read, in order.

        :return: The appids.
        """
        return [
            int(path.split("/")[2])
            for path, _ in self.asked
            if path.startswith("/app/") and not path.endswith("/v2")
        ]

    def igdb_asked(self) -> list[list[int]]:
        """
        List the appids IGDB was asked about, a batch at a time, in order.

        :return: Each request's appids.
        """
        return [
            [int(uid) for uid in re.findall(r'"(\d+)"', params["query"])]
            for path, params in self.asked
            if path == "/v4/external_games"
        ]

    def itad_asked(self) -> list[list[int]]:
        """
        List the appids IsThereAnyDeal was asked about, a batch at a time, in order.

        :return: Each lookup's appids.
        """
        return [
            [int(shop_id.removeprefix("app/")) for shop_id in params["ids"]]
            for path, params in self.asked
            if path.startswith("/lookup/")
        ]

    def items_asked(self, country: str) -> list[int]:
        """
        List the apps whose full entries were asked in one country, in order.

        :param country: The country.
        :return: The appids, a batch after another.
        """
        return [
            entry["appid"]
            for path, params in self.asked
            if path.endswith("/GetItems/v1/")
            and params["input_json"]["context"]["country_code"] == country
            for entry in params["input_json"]["ids"]
        ]

    def _answer(self, path: str, params: Mapping[str, Any]) -> object:
        """
        Make the answer of one endpoint.

        :param path: The request's path.
        :param params: Its parameters.
        :return: The answer's JSON.
        """
        if path.startswith("/appreviewhistogram/"):
            return self._histogram(int(path.rsplit("/", 1)[1]))
        if path.startswith("/app/"):
            return json.loads(AUGMENTED.read_bytes())
        if path == "/oauth2/revoke":
            return {}  # Twitch's 200 has no body; nothing reads this one
        if path in {"/oauth2/token", "/v4/external_games", "/v4/game_time_to_beats"}:
            return _igdb(path, params.get("query", ""))
        if path.startswith(("/lookup/", "/games/")):
            return _itad(path, params["ids"])
        routes: dict[str, Callable[[], object]] = {
            "/IStoreBrowseService/GetStoreCategories/v1/": lambda: recorded(
                "store_categories.json"
            ),
            "/IStoreService/GetTagList/v1/": lambda: recorded("tags.json"),
            "/ISteamDirectory/GetCMListForConnect/v1/": self.servers.listing,
            "/IWishlistService/GetWishlist/v1/": self._wishlist,
            "/IStoreService/GetGamesFollowed/v1/": self._followed,
            "/IStoreBrowseService/GetItems/v1/": lambda: self._items(params["input_json"]),
            "/IStoreQueryService/Query/v1/": lambda: self._page(params["input_json"]),
            "/api/appdetails": lambda: self._genres(params["appids"]),
            "/IUserReviewsService/GetAppReviews/v1/": lambda: self._reviews(params["input_json"]),
            "/ISteamUserStats/GetNumberOfCurrentPlayers/v1/": lambda: {
                "response": {"player_count": 7, "result": 1}
            },
            "/IPlayerService/GetOwnedGames/v1/": self._owned,
            "/IPlayerService/ClientGetLastPlayedTimes/v1/": lambda: recorded(
                "account/last_played_times.json"
            ),
            "/IAccountPrivateAppsService/GetPrivateAppList/v1/": self._private,
            "/IWishlistService/GetWishlistCategories/v1/": self._categories,
            "/IWishlistService/GetWishlistSortedFiltered/v1/": self._memberships,
            "/IUserGameNotesService/GetGamesWithNotes/v1/": lambda: recorded(
                "account/games_with_notes.json"
            ),
            "/IUserGameNotesService/GetNotesForGame/v1/": lambda: self._notes(
                params["input_json"]
            ),
            "/IPlayerService/GetAchievementsProgress/v1/": lambda: self._achievements(
                params["input_json"]
            ),
            "/dynamicstore/userdata/": self._userdata,
        }
        return routes[path]()

    def _owned(self) -> object:
        """
        Make the library's answer.

        :return: The recorded library, or one of :attr:`owned`'s apps, never played.
        """
        if self.owned is None:
            return recorded("account/owned_games.json")
        games = [
            {"appid": appid, "name": f"App {appid}", "playtime_forever": 0} for appid in self.owned
        ]
        return {"response": {"game_count": len(games), "games": games}}

    def _private(self) -> object:
        """
        Make the private apps' answer.

        :return: The recorded one, or one of :attr:`private`'s apps.
        """
        if self.private is None:
            return recorded("account/private_apps.json")
        return {"response": {"private_apps": {"appids": list(self.private)}}}

    def _userdata(self) -> object:
        """
        Make the store's userdata.

        :return: The recorded one, with :attr:`ignored`'s apps when given.
        """
        found = dict(recorded("account/store_userdata.json") or {})
        if self.ignored is not None:
            found["rgIgnoredApps"] = {str(appid): why for appid, why in self.ignored.items()}
        return found

    @staticmethod
    def _notes(asked: Mapping[str, Any]) -> object:
        """
        Make a game's notes.

        :param asked: The request's ``input_json``.
        :return: The recorded notes for 620, and none for any other game.
        """
        if asked.get("appid") == 620:  # the app the notes were recorded for
            return recorded("account/game_notes.json")
        return {"response": {"notes": []}}

    def _achievements(self, asked: Mapping[str, Any]) -> object:
        """
        Make a ``GetAchievementsProgress`` answer.

        :param asked: The request's ``input_json``.
        :return: Every app asked, with no achievement.
        """
        found = [
            {"appid": appid, "unlocked": 0, "total": 0, "percentage": 0, "all_unlocked": False}
            for appid in asked["appids"]
        ]
        return {"response": {"achievement_progress": found, **self.envelope}}

    def _wishlist(self) -> object:
        """
        Make the wishlist's answer.

        :return: The recorded wishlist, or one of :attr:`wishlist`'s apps.
        """
        if self.wishlist is None:
            return recorded("wishlist.json")
        items = [
            {"appid": appid, "priority": priority, "date_added": 1700000000}
            for appid, priority in self._priorities().items()
        ]
        return {"response": {"items": items}}

    def _categories(self) -> object:
        """
        Make the answer of the wishlist's categories.

        :return: The recorded one, or one of :attr:`categories`.
        """
        if self.categories is None:
            return recorded("account/wishlist_categories.json")
        return {"response": {"categories": [self._category(each) for each in self.categories]}}

    def _memberships(self) -> object:
        """
        Make the answer that gives each wishlisted app's categories.

        :return: The recorded one, or one of :attr:`categories`'s apps.
        """
        if self.categories is None:
            return recorded("account/wishlist_sorted_filtered.json")
        items = [
            {
                "appid": appid,
                "priority": priority,
                "date_added": 1700000000,
                "category_ids": [
                    str(each) for each, found in self.categories.items() if appid in found.apps
                ],
            }
            for appid, priority in self._priorities().items()
        ]
        return {"response": {"items": items}}

    def _followed(self) -> object:
        """
        Make the followed apps' answer.

        :return: The recorded one, or one of :attr:`followed`'s apps.
        """
        if self.followed is None:
            return recorded("followed_apps.json")
        return {"response": {"appids": list(self.followed)}}

    @staticmethod
    def _genres(appid: str) -> object:
        """
        Make an ``appdetails`` answer for genres.

        :param appid: The app asked.
        :return: The recorded one, or one with no genre.
        """
        empty = {appid: {"success": True, "data": {"genres": []}}}
        return recorded(f"app_genres-{appid}.json") or empty

    def _items(self, asked: Mapping[str, Any]) -> object:
        """
        Make a ``GetItems`` answer.

        :param asked: The request's ``input_json``.
        :return: Each app's full entry in the country asked.
        """
        country = asked["context"]["country_code"]
        found = []
        for entry in asked["ids"]:
            appid = entry["appid"]
            item = self.items.get((appid, country)) or recorded(
                f"store_item/{appid}-{country}.json"
            )
            found.append(item or not_sold(appid))
        return {"response": {"store_items": found, **self.envelope}}

    def _page(self, asked: Mapping[str, Any]) -> object:
        """
        Make one ``Query`` page from :attr:`listings`.

        :param asked: The request's ``input_json``.
        :return: The page.
        """
        country = asked["context"]["country_code"]
        start, count = asked["query"]["start"], asked["query"]["count"]
        listed = self.listings.get(country, [])
        ids = listed[start : start + count]
        total = self.totals.get(country, len(listed))
        metadata = {"total_matching_records": total, "start": start, "count": len(ids)}
        found = {
            "metadata": metadata,
            "ids": [{"appid": appid} for appid in ids],
            "store_items": [sold(appid) for appid in ids],
        }
        return {"response": found}

    def _reviews(self, asked: Mapping[str, Any]) -> object:
        """
        Make a ``GetAppReviews`` answer.

        :param asked: The request's ``input_json``.
        :return: The app's totals from :attr:`reviews`, else the recorded ones, else zero.
        """
        appid, kind = asked["appid"], asked["purchase_type"]
        if appid not in self.reviews and (found := recorded(f"app_reviews-{appid}-{kind}.json")):
            return found
        positive, negative = self.reviews.get(appid, (0, 0))
        summary = {
            "num_reviews": 1,
            "total_positive": positive,
            "total_negative": negative,
            "total_reviews": positive + negative,
        }
        return {"response": {"query_summary": summary, "reviews": []}}

    @staticmethod
    def _histogram(appid: int) -> object:
        """
        Make a review histogram.

        :param appid: The app.
        :return: The recorded one, or an empty one.
        """
        results = {
            "start_date": 1700000000,
            "end_date": 1700000000,
            "weeks": [],
            "rollups": [],
            "rollup_type": "month",
            "recent": [],
        }
        return recorded(f"review_histogram-{appid}.json") or {"success": 1, "results": results}


def fake_transport(steam: Callable[[httpx2.Request], httpx2.Response]) -> Transport:
    """
    Build a transport whose answers come from *steam*, and whose waits take no time.

    :param steam: The fake Steam, whose client servers it reaches too, or another fake service.
    :return: The transport.
    """
    dial = steam.servers.dial if isinstance(steam, FakeSteam) else no_dial
    return transport_for(steam, FakeClock(), dial)


def _igdb(path: str, query: str) -> object:
    """
    Answer Twitch's token request, or an IGDB query, from the recorded answers.

    :param path: The request's path.
    :param query: The Apicalypse query, for IGDB.
    :return: The token, or the recorded rows the query's list names: uids or game ids.
    """
    name = {"/oauth2/token": "token", "/v4/external_games": "external_games"}.get(
        path, "game_time_to_beats"
    )
    found = json.loads((IGDB_FIXTURES / f"{name}.json").read_bytes())
    if name == "token":
        return found
    listed = re.search(r"= \(([^)]*)\);", query)
    wanted = set(listed.group(1).replace('"', "").split(",")) if listed else set()
    field = "uid" if name == "external_games" else "game_id"
    return [row for row in found if str(row[field]) in wanted]


def _itad(path: str, ids: Sequence[str]) -> object:
    """
    Answer a request to IsThereAnyDeal from the recorded answers.

    :param path: The request's path.
    :param ids: What it asks about: appids, such as ``app/620``, or games.
    :return: The lookup's game for each appid, null for one not recorded; or the recorded items
        of the games asked.
    """
    if path.startswith("/lookup/"):
        games = json.loads((ITAD_FIXTURES / "lookup.json").read_bytes())
        return {shop_id: games.get(shop_id) for shop_id in ids}
    name = "prices" if path == "/games/prices/v3" else "historylow"
    items = json.loads((ITAD_FIXTURES / f"{name}.json").read_bytes())
    return [item for item in items if item["id"] in ids]


def refused_by_itad(request: httpx2.Request) -> httpx2.Response | None:
    """
    Refuse the key at IsThereAnyDeal's prices, as it refuses a wrong one, as FakeSteam's ``fail``.

    :param request: The request.
    :return: The recorded refusal for the prices, or ``None``.
    """
    if request.url.path != "/games/prices/v3":
        return None
    return httpx2.Response(403, json=json.loads((ITAD_FIXTURES / "refused.json").read_bytes()))
