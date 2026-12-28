# Bundle Advisor (milestone 6) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with
> test-driven development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a *Bundles* page that lists the bundles costing less than the apps the user cares about
in them would cost bought separately, and two report columns that say what a game's missing DLC
costs.

**Architecture:** `db/reports/missing_dlc.py` defines once, in SQL, what the account has and what a
DLC costs; `v_games`, `v_wishlist` and the page share it. `browse/bundles.py` reads the home
country's offers and judges each bundle in Python. `web/bundles.py` turns the address into what is
asked, and the answer into words, without a script. Three pull requests: **A**, the overdue minors
(Task 1); **B**, the columns (Task 2); **C**, the page (Tasks 3 to 8).

**Tech stack:** nothing new.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Bundle advisor (milestone
6)* and *Reports* (normative; the owner approved the design on 2026-12-28).
**Roadmap:** `docs/superpowers/plans/README.md`, *Bundle advisor* and *Deferred minors*.

## Context

What the checks showed on 2026-12-28, on a real database of 280,000 apps opened read-only:

- **The two columns** take 0.9 s for every app and 0.2 s for a whole wishlist. But for the calls
  below, they match an independent script of the same rules.
- **SQLAlchemy correlates a subquery only with the query right around it.** One that named a table
  two levels up got that table into its own FROM, and almost every DLC looked sold with another
  app.
- **The page takes about 1.5 s** when it reads the home country's offers whole and judges them in
  Python. Asked only for the offers of the bundles' apps, by an `IN` over `offer_app`, SQLite tried
  every app of that list for every price, and ran for over a minute.
- **The packages of every bundle sold at home** are worked out in 0.1 s, so the currency's step can
  rest on all of them, not only on those looked at.
- **IsThereAnyDeal's unit** comes from one query over each app's best offer, in 0.06 s.

### Builder's calls (say so if you disagree with one)

- **The roadmap's eleven deferred minors are two stages old or more**, so they are settled first:
  five are fixed and the rest deleted, for the reasons in Task 1. The owed items sit in code this
  stage doesn't touch.
- **A DLC that costs nothing isn't missing DLC**, as the store doesn't sell it: 0.2% of them.
- **A DLC's price comes from the packages on its own store page.** Short records would add 0.05%.
- ***Sale ends* counts the discounts of the bundle's packages too**, as the end of either raises
  what the user pays.
- **A package on an app's page that holds only other apps**, such as its soundtrack's, is no way to
  buy the app. The design didn't say so, and counting it would hide 1% of the bundles.
- **What else a bundle brings** shows at its price in the bundle, as the apps cared about do.
- **A bundle left out for several reasons counts once**, under the first of the spec's list.
- **A heading sorts from the smallest first**, and the other way when clicked again; blanks come
  last both ways. *Apps you care about* doesn't sort.
- **The form has `autocomplete="off"`**, so that Back never shows choices other than the address's.

## Global Constraints

- The page and the columns ask no source for anything and sign in to nothing. No table changes, so
  no profile is rebuilt.
- Amounts are whole hundredths, as `int`, until they are written out; a float never holds one.
- At most 500 bundles show. The page is sent with `Cache-Control: no-store`. A value it doesn't
  offer is refused under the form with status 400.
- The words that make a DLC an extra, the 2% of a past price and the flag 524288 are the spec's.
- The glossary's terms: **bundle**, **missing DLC**, **app** (never item), **custom list**,
  **wishlist category**.
- `CLAUDE.md`'s rules: test first, each test seen failing; Sphinx docstrings; every new module has
  an `__all__` and is in its package's; tests mirror `src/`; the spec changes with the behaviour.
- The repository is public: no count, name, shop or category of a real account in it. Real
  databases are opened read-only, or copied to a scratch home.
- Each pull request: `just check`, a fresh docs build, under 150,000 diff characters, one fresh
  reviewer on Opus, merged by rebase on green CI. A release waits for the owner's word.

## Review Focus

1. **A profile that never signed in, or never synced.** The page says what no sync has fetched, and
   judges with the rest. Task 7: `test_a_new_profile_is_told_what_to_sync`.
1. **The sale is over and no sync ran since.** Every bundle is left out, so the page says why and
   links to Sync, not just that there is none. Task 7: `test_a_sale_that_is_over_says_to_sync`.
1. **A sync loads while the page reads.** The page shows one state of the database, whole, and
   never a server error. Task 7: `test_the_page_reads_one_state_of_the_database`.
1. **A currency without cents.** Steam's yen are hundredths and IsThereAnyDeal's aren't: sums,
   shops and past prices agree, without decimals. Task 7: `test_a_page_in_yen_shows_whole_amounts`.
1. **Text from a store:** a name that holds HTML, or a shop's link that isn't `https://`. The first
   shows as text and the second isn't a link. Task 7: `test_store_text_is_never_markup_or_a_link`.

______________________________________________________________________

## PR A: the overdue minors (`fix/overdue-minors`, from `main`)

### Task 1: Five fixes, and an empty list

**Files:** create `src/steam_manager/db/app_names.py`; modify `db/reports/games.py`,
`organize/custom_lists.py`, `organize/statuses.py`, `ranking.py`, `writes.py`, `actions/cloud.py`,
`web/cloud.py`, the roadmap, `CHANGELOG.md`; test `tests/steam_manager/db/test_app_names.py`,
`organize/test_custom_lists.py`, `organize/test_statuses.py`, `test_ranking.py`, `test_writes.py`,
`cli/test_cloud.py`, `web/test_cloud.py`, `web/conftest.py`.

**Produces:** the store's name, or else the library's, or else app info's, as `v_games` has it now:

```python
def app_name(  # db/app_names.py
    stored: SQLColumnExpression[str | None], appid: SQLColumnExpression[int]
) -> ColumnElement[str | None]
```

- [ ] **Names:** `tracking show`, `lists show`, the ranking and the writes' previews say
  `(not fetched yet)` of an app that only the library or app info names. Their four queries take
  `app_name` in place of `App.name`, as `v_games` does, with a test of each, and
  `test_an_app_takes_the_first_name_known` over the four cases. Commit:
  `fix(organize): name the apps only the library knows`.
- [ ] **A record left behind:** `add_copy` drops the export record under the new copy's name, in
  one `writing` block with `keep_copy`, as `rename_copy` does.
  `test_a_new_copy_takes_no_record_left_behind`: `cloud list` says `never exported`. Commit:
  `fix(cloud): start a new copy without an old record`.
- [ ] **A long preview:** `_Previews.preview` works under
  `showing(progress, "reading the copy", None)`. `test_a_preview_shows_that_it_reads`, its gate
  closed: `parts` holds that one name. Commit: `fix(web): show that a preview reads the copy`.
- [ ] **A name with a space:** the advice ends in `steam-manager cloud export "Games"`, always
  quoted; the test that quotes it changes first. Commit:
  `fix(cloud): quote the copy's name in the advice`.
- [ ] **The tests' gate:** `gated_context` gives up after 30 s with `the gate never opened`.
  Commit: `test(web): give the gate a deadline`.
- [ ] Delete the whole *Deferred minors* list, and say in the commit why the others go unfixed. App
  info that Steam cuts short: it matters only for an app that neither the store nor the library
  names. An empty library name: never seen. Contents that end early: the reader's tests cover them.
  A Stop while columns are added: the refusal says what to do. A save without the database's lock:
  it takes two processes in the same milliseconds. Text typed in another form: as on the older
  pages. The previews' lock: two other checks stand behind it. Commit:
  `docs(plans): settle the deferred minors`.
- [ ] Open pull request A, review, merge.

______________________________________________________________________

## PR B: missing DLC in the reports (`feat/bundle-advisor`, rebased on A)

### Task 2: `missing_dlc_count` and `missing_dlc_price_in_cents`

**Files:** create `src/steam_manager/db/reports/missing_dlc.py`; modify `db/reports/__init__.py`,
`db/reports/games.py`, `db/reports/wishlist.py`, `browse/grid.py`, the spec,
`docs/usage/reports.md`, `CHANGELOG.md`, `CLAUDE.md`; test
`tests/steam_manager/db/reports/test_missing_dlc.py`, `test_games.py`, `test_wishlist.py` and
`tests/steam_manager/browse/test_grid.py`.

**Produces:**

```python
def held(appid: SQLColumnExpression[int]) -> ColumnElement[bool]  # the account has the app
def described_in_full(appid: SQLColumnExpression[int], home_country: str) -> ColumnElement[bool]
def missing_dlc(home_country: str) -> Select[int, int, str | None, int]
    # a row per game and DLC it lacks: app_dlc.appid, dlc_appid, the DLC's name and price
def missing_dlc_columns(
    appid: SQLColumnExpression[int], kind: SQLColumnExpression[int | None], home_country: str
) -> Columns  # the two columns, by name
```

- [ ] Write `test_missing_dlc.py`. Its sample is game 620, described in full by the Brazilian store
  and owned, a loaded `licenses` answer, and one DLC of type 4, `Extra levels`, sold in Brazil in a
  package of its own at 10.99. `test_missing_dlc_is_what_the_account_lacks_and_the_store_sells`
  changes the DLC and checks the game's two columns in `v_games`:

  | The DLC                                                                  | Count, price |
  | ------------------------------------------------------------------------ | ------------ |
  | as it is; without a name; named `FROSTY HOSTEL`                          | 1, 1099      |
  | in a second package of its own too, at 5.00                              | 1, 500       |
  | named `Extra Soundtrack`, `DIGITAL ARTBOOK`, `Extra OST` or `OST: Extra` | 0, 0         |
  | of type 11; sold at 0                                                    | 0, 0         |
  | sold only with app 70, only by the month, or only in the US              | 0, 0         |
  | in the library, or in a package with a license in force                  | 0, 0         |
  | in the library through the family alone                                  | 1, 1099      |
  | with that license ended, paid by a subscription, or flagged 524288       | 1, 1099      |

- [ ] And what isn't known, in the same file:

```python
def test_missing_dlc_is_blank_where_it_isnt_known(...) -> None:
    # (None, None): an app of type 4; a game whose full entry is the US store's; one with a short
    # record only; an owned game while no "licenses" answer is loaded
    # (1, 1099): a game the account lacks while no "licenses" answer is loaded
def test_the_wishlist_shows_missing_dlc_as_the_games_do(...) -> None:
    # both columns of one app, in v_wishlist and in v_games
```

- [ ] In the tests there are: the two names follow `download_mb` in `v_games` and come before
  `hltb_story_minutes` in `v_wishlist`; `DEFAULT_COLUMNS["v_wishlist"]` holds
  `missing_dlc_price_in_cents` after `date_added`, and no built-in preset of `v_games` does.
- [ ] See them fail, then implement. The price is the least `offer_price.final_price_in_cents`
  above 0 at home, of the packages in the DLC's own `app_offer` that don't renew and for which
  `offer_app` names no other app at home. `OST` is a `GLOB` over the name between two spaces; the
  other words are `icontains`. `described_in_full` looks up `loaded_answer` (`steam`, `store_item`,
  the appid as text, the home country) for one that `describes`. Every condition is an `EXISTS` by
  key: `test_games_finds_one_app_by_its_key` still finds no other SCAN.
- [ ] Measure on the real database, read-only, with and without the columns: the first page of both
  reports, `v_games` sorted by the amount, and each report whole. If a first page gains more than
  50 ms, or the sort takes over 1 s, change the query before the commit.
- [ ] Docs: *Missing DLC* in `docs/usage/reports.md`, after *Sizes*, with what blank means, the
  spec's three things the figure can't tell, and the filter `owned AND missing_dlc_count > 0`; the
  changelog; the two calls on DLC in the spec; and in `CLAUDE.md`, beside the item on correlation,
  that a subquery sees only the query right around it.
- [ ] `uv run pytest tests/steam_manager` passes. Commit:
  `feat(reports): show what missing DLC costs`.
- [ ] Open pull request B, with the design and this plan in it, review, merge.

______________________________________________________________________

## PR C: the *Bundles* page (`feat/bundles-page`, from `main`)

### Task 3: What the page offers and is asked

**Files:** create `src/steam_manager/browse/bundles.py`; test
`tests/steam_manager/browse/test_bundles.py`.

**Consumes:** `held`, from Task 2. **Produces**, all frozen dataclasses with slots:

```python
class BundleSort(StrEnum)  # name, pay, separately, saved, dlc, other, have, ends

class Choice:
    value: str  # "wishlist", "category:1" or "list:Co-op"
    label: str  # "Wishlist", "Wishlist category: Later" or "Custom list: Co-op"
    count: int  # its apps, without what the account has

class Choices:
    apps: tuple[Choice, ...]  # the wishlist, its categories by id, the custom lists by name
    shops: tuple[str, ...]  # by name, Steam left out
    unit: int | None  # the hundredths in one of IsThereAnyDeal's units: 1 or 100
    mismatched: bool  # its prices are there, but aren't Steam's: unit is None, and shops empty
    unfetched: tuple[Kind, ...]  # of OWNED_GAMES and LICENSES, those no sync has fetched

class BundleAsk:
    apps: str = "wishlist"
    shops: frozenset[str] = frozenset()  # every shop offered, for "any"
    pay: Decimal | None = None  # in hundredths, as dlc
    dlc: Decimal | None = None
    name: str = ""
    beaten: bool = False
    sort: BundleSort = BundleSort.SAVED
    descending: bool = True

def read_choices(connection: Connection, home_country: str) -> Choices
def bundle_ask(params: Mapping[str, str], shops: Collection[str], choices: Choices) -> BundleAsk
    # raises QueryError
```

- [ ] Write the tests:

```python
def test_the_menu_counts_what_each_choice_leaves(...) -> None:
    # three wished apps, one of them owned; a category without a name; a custom list
    assert choices.apps == (
        Choice("wishlist", "Wishlist", 2),
        Choice("category:1", "Wishlist category: Later", 1),
        Choice("category:2", "Wishlist category 2", 0),
        Choice("list:Co-op", "Custom list: Co-op", 1),
    )
def test_the_shops_are_those_with_copies_for_steam(...) -> None:
    # left out: Steam, a GOG copy, one whose DRM is blank, and one of an app asked about in the US
    assert choices.shops == ("Fanatical", "GreenManGaming")

@pytest.mark.parametrize(
    ("steam", "itad", "unit", "mismatched"),
    [(3399, 3399, 1, False), (198000, 1980, 100, False), (3399, 680, None, True)],
)
def test_steams_own_price_tells_itads_unit(...) -> None:  # one odd app among three changes nothing

def test_the_address_is_read(...) -> None:
    assert bundle_ask({}, [], choices) == BundleAsk()
    assert bundle_ask({}, ["any"], choices).shops == {"Fanatical", "GreenManGaming"}
    # and every field, "pay=49.90" as Decimal(4990) and "sort=-ends" as ENDS, descending
def test_a_shop_passes_unused_without_itads_prices(...) -> None:
    assert bundle_ask({}, ["Fanatical"], replace(choices, shops=(), unit=None)) == BundleAsk()
```

- [ ] `test_a_value_the_page_doesnt_offer_is_refused`, with these messages:

  | Asked                                        | Refused with                                                                            |
  | -------------------------------------------- | --------------------------------------------------------------------------------------- |
  | `apps=category:9`                            | `Apps you care about has no choice 'category:9'`                                        |
  | `shop=Nope`                                  | `Separately at has no shop 'Nope'`                                                      |
  | `pay=x`, `-1`, `nan`, `49,90`, `1e999999999` | `You pay up to takes an amount such as 50 or 49.90, not 'x'`                            |
  | `dlc=x`                                      | `Missing DLC up to takes an amount such as 50 or 49.90, not 'x'`                        |
  | `beaten=yes`                                 | `Also those another beats takes 1 or nothing, not 'yes'`                                |
  | `sort=price`                                 | `the page sorts by name, pay, separately, saved, dlc, other, have or ends, not 'price'` |

- [ ] See them fail, implement, see them pass. Commit:
  `feat(browse): read what a search of bundles asks`.

### Task 4: What a bundle costs, and what its apps cost at Steam

**Files:** as Task 3. **Consumes:** `app_name`, from Task 1.

**Produces**, as frozen dataclasses with slots; Tasks 5 and 6 fill the fields marked so:

```python
MOST_BUNDLES: Final = 500
STEPS: Final = (1, 5, 10, 100, 500, 1000, 5000, 10000, 50000, 100000)

class AppCost:
    appid: int
    name: str | None
    price: int  # that of the package, for an app that comes only with others
    beside: tuple[str, ...] = ()  # the names of the apps it comes only with

class Separately:
    price: int
    shop: str = "Steam"
    url: str | None = None  # Task 5
    package: str | None = None  # the Steam package's name, when it brings more than the app

class WantedApp:
    cost: AppCost  # in the bundle, less its discount
    separately: Separately
    past: Past | None = None  # Task 5

class Bundle:
    bundleid: int
    name: str | None
    pay: int
    separately: int
    wanted: tuple[WantedApp, ...]  # by appid
    other: tuple[AppCost, ...]  # by appid
    have: int
    ends: str | None  # YYYY-MM-DD
    dlc: tuple[AppCost, ...] = ()  # Task 6
    dlc_at_least: bool = False  # Task 6

class LeftOut(StrEnum)  # UNPRICED, IN_PART, UNMATCHED, ENDED, in the order they are looked for

class Found:
    bundles: tuple[Bundle, ...]
    total: int
    left_out: Mapping[LeftOut, int]
    whole: bool  # the step is 100 or more: amounts show no decimals
    steam_days: tuple[str, str] | None  # the oldest and the newest, of the bundles shown
    itad_days: tuple[str, str] | None  # Task 5

def discounted(price: int, percent: int, step: int) -> int:
    return price - (price * percent + 50 * step) // (100 * step) * step

def find_bundles(
    connection: Connection, ask: BundleAsk, choices: Choices, *, home_country: str, now: datetime
) -> Found  # raises UserDataError, as the Ranking page's plan does, for a wishlist never fetched
```

- [ ] Write the tests, over rows of the apps, packages and bundles of the recorded *Portal Bundle*
  (234: apps 400 and 620, each 33.99 alone, 25% off, 50.98), all of them wished:

```python
@pytest.mark.parametrize(
    ("price", "percent", "step", "left"),
    [
        (3399, 25, 1, 2549),
        (1990, 25, 1, 1492),
        (99800, 25, 100, 74800),
        (550000, 15, 1000, 467000),
    ],
)
def test_a_discount_rounds_half_up_to_the_currencys_step(...) -> None:

@pytest.mark.parametrize(("owned", "figures"), [((), (5098, 6798, 0)), ((400,), (2549, 3399, 1))])
def test_a_bundle_costs_only_what_the_account_lacks(...) -> None:
    assert (bundle.pay, bundle.separately, bundle.have) == figures

def test_a_bundle_names_what_else_it_brings(...) -> None:  # with 104600, 4.49 alone, not wished
    assert bundle.pay == 5435
    assert bundle.other == (AppCost(104600, "Portal 2 - The Final Hours", 337),)
def test_the_step_is_the_one_most_bundles_fit(...) -> None:
    # packages of 198000 and 99800, 25% off: 223300 adds up by 100, not by 1, 5 or 10; found.whole
def test_apps_sold_only_together_count_once(...) -> None:
    # package 38 holds 280 and 360 at 33.99, 10% off: pay 3059, separately 3399, each beside the
    # other's name
def test_an_app_takes_its_cheapest_package(...) -> None:
    # in the bundle, the cheapest that holds nothing else; never one that renews; a short record's
    # when its own page lists none; 0 when free
def test_a_package_without_the_app_is_no_way_to_buy_it(...) -> None:
    # 8187, on 620's page at 4.49, holds 104600 alone: separately stays 6798
def test_a_cheaper_package_that_brings_more_counts_once(...) -> None:
    # one of both apps at 20.00, and the bundle 75% off: pay 1700, separately 2000, each naming it
def test_a_sale_ends_with_its_first_discount(...) -> None:  # the bundle's or a package's
def test_a_bundle_that_saves_nothing_isnt_shown(...) -> None:  # and isn't counted as left out
def test_a_wishlist_never_fetched_is_refused(...) -> None:
    # UserDataError "no sync has fetched the wishlist yet"; a custom list needs no wishlist
```

- [ ] `test_a_bundle_that_cant_be_judged_is_left_out` asserts `found.left_out == {reason: 1}` for:
  `UNPRICED`, 620 without a price at home; `IN_PART`, `must_purchase_as_set` with 400 owned, and
  package 38 with 280 owned; `UNMATCHED`, Steam's price a cent off, and an owned app without a
  price; `ENDED`, a discount of the bundle, or of one of its packages, that ended after
  `fetched_at` and by `now`. One that ended before the fetch, or ends after `now`, leaves nothing
  out.
- [ ] `test_only_bundles_on_a_cared_about_page_are_looked_at`: nothing found and nothing left out
  for a bundle on no wished app's page, one not sold at home, one that holds the app only in the
  US, and one whose apps are all owned.
- [ ] See them fail, then implement. Read the home country's offers whole, in one query a table;
  join and choose in Python. An app's packages are those on its page, but for those that
  `offer_app` gives to other apps alone, or else those that `offer_app` says hold it. The packages
  of a bundle: first each app's own, then, by appid, the cheapest that holds each app left and only
  apps of the bundle, which also takes the place of the own packages of what it holds. Work them
  out for every bundle sold at home; the step is the first of `STEPS` by which the most add up.
- [ ] The tests pass. Commit: `feat(browse): work out what a bundle costs an account`.

### Task 5: Other shops and past prices

**Files:** as Task 3.

**Produces:** `class Past`, with `low: int`, `month: str` (such as `2024-07`) and
`year: int | None`, in hundredths; `WantedApp.past`, `Separately.url` and `Found.itad_days` filled.

- [ ] Write the tests:

```python
@pytest.mark.parametrize(
    ("ticked", "separately"),
    [
        ((), Separately(3399)),
        (("Fanatical",), Separately(2750, "Fanatical", "https://itad.link/1")),
        (("GreenManGaming",), Separately(3399)),  # the same price as Steam's
        (("Fanatical", "GreenManGaming"), Separately(2750, "Fanatical", "https://itad.link/1")),
    ],
)
def test_a_ticked_shops_cheaper_copy_counts(...) -> None:  # a GOG copy at 1.00 there never does
def test_itads_whole_units_become_hundredths(...) -> None:  # unit 100: 1500 is 150000; past too
def test_past_prices_stand_beside_an_app_sold_alone(...) -> None:
    assert portal_2.past == Past(low=369, month="2019-06", year=739)
    # None: sold only with others, unknown to IsThereAnyDeal, asked in the US, or no choices.unit
def test_the_days_of_the_prices_shown_are_told(...) -> None:  # the oldest and newest, each source
```

- [ ] See them fail, implement, see them pass. A `url` is kept only when it begins with `https://`.
  Commit: `feat(browse): compare bundles with other shops and past prices`.

### Task 6: Missing DLC, the limits and the bundles another beats

**Files:** as Task 3. **Consumes:** `missing_dlc` and `described_in_full`, from Task 2.

- [ ] Write the tests:

```python
def test_missing_dlc_is_that_of_the_games_cared_about(...) -> None:
    # two wished games that list one DLC, a DLC the bundle brings, and one of an owned game
    assert [(cost.appid, cost.price) for cost in bundle.dlc] == [(1002, 2000), (1001, 1099)]
def test_missing_dlc_is_at_least_that_without_a_full_entry(...) -> None:

@pytest.mark.parametrize(("limits", "ids"), [
    ({"pay": Decimal(5098)}, [234]), ({"pay": Decimal(5097)}, []),
    ({"dlc": Decimal(1099)}, [234]), ({"dlc": Decimal(0)}, []),
    ({"name": "PORTAL b"}, [234]), ({"name": "portal 2"}, [234]), ({"name": "half"}, []),
])
def test_a_limit_leaves_out_what_is_over_it(...) -> None:  # a name: the bundle's or a wished app's

@pytest.mark.parametrize(("bundles", "kept"), [  # each one's price, wished apps and missing DLC
    ([(10, "A", 0), (9, "A", 0)], [2]), ([(10, "A", 0), (10, "AB", 0)], [2]),
    ([(10, "A", 0), (10, "A", 0)], [1]), ([(10, "AB", 0), (9, "A", 0)], [1, 2]),
    ([(10, "A", 0), (9, "AB", 5)], [1, 2]),
])
def test_a_bundle_another_beats_is_hidden(...) -> None:  # and shown with beaten=True
def test_only_bundles_within_the_limits_beat_others(...) -> None:
def test_the_first_500_come_in_the_order_asked(...) -> None:
    # MOST_BUNDLES patched to 2 of 3: total 3; each sort both ways, blanks last, then the lower id
```

- [ ] See them fail, then implement. For the beaten: go by price, then most wished apps, then id;
  one is beaten when a survivor before it holds all of its apps and leaves no dearer missing DLC.
  Look only among the survivors that hold its rarest app, since comparing every pair is quadratic.
- [ ] The tests pass. Commit: `feat(browse): weigh bundles by missing DLC and one another`.

### Task 7: The page

**Files:** create `src/steam_manager/web/bundles.py`, `web/templates/bundles.html`; modify
`web/app.py`, `web/templates/nav.html` (*Bundles*, after *Statuses and lists*),
`web/static/app.css`; test `tests/steam_manager/web/test_bundles.py`.

**Produces**, called in `make_web_app` after `chart_routes`:

```python
def bundle_routes(
    app: FastAPI,
    *,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    now: Callable[[], datetime],
) -> None
```

The page's words, beyond the headings and labels in the spec's sketch:

- `2 bundles.`, `1 bundle.`, `The first 500 of 1,234 bundles.` or
  `No bundle costs less than the apps you care about in it.`; then
  `Steam's prices are of 2026-12-20 to 2026-12-27, IsThereAnyDeal's of 2026-12-27.`, with one day
  when the oldest and the newest are the same.

- `Left out:` and the reasons that apply, joined by semicolons:
  `3 with a new app that has no price at home`, `1 sold only whole, of which you have a part`,
  `4 whose packages don't add up to Steam's price`, `2 with a discount that has ended since`. With
  the last, `Sync to read the prices again.`, *Sync* a link.

- `No sync has fetched the library or the licenses yet: what only they would tell counts as new.`,
  or the one of the two.

- `IsThereAnyDeal's prices don't match Steam's here, so the page does without them.`

- An app reads `Portal 2: 25.49, or 33.99 at Steam`, and then ` in Portal Complete` for a package
  that brings more. One sold only with others reads
  `Episode One: 30.59 with Half-Life 2, or 33.99 at Steam in Half-Life 2 Pack`. After `; ` comes
  the past price, in the spec's words. One without a name reads `app 620`, or `bundle 234`.

- [ ] Write the tests, over the web tests' own profile with 400 and 620 wished:

```python
def test_the_page_shows_a_bundle(...) -> None:
    # links to https://store.steampowered.com/bundle/234/ and /p/<steamid>/app/620; "50.98",
    # "67.98", "17.00", "25%" and ": 25.49, or 33.99 at Steam"; no-store; current in the nav
@pytest.mark.parametrize(...)
def test_a_past_price_is_told_in_words(...) -> None:  # an app at 25.49 in the bundle
    # low 26.00: "below its historical low, 26.00"; year 24.98: "24.98 in the last year"
    # year 24.99, low 3.69: "historical low 3.69, in 2019-06"
def test_the_form_keeps_what_the_address_asks(...) -> None:
def test_a_heading_links_to_its_order(...) -> None:
    # the rest of the address kept, both shops included; aria-sort only on the one that sorts
def test_a_refused_value_is_told_under_the_form(...) -> None:
    # 400, the message in p.refusal, no table, and the menus still filled
def test_a_new_profile_is_told_what_to_sync(...) -> None:
    # no wishlist: 400, "no sync has fetched the wishlist yet" and the link to Sync; with one, and
    # neither library nor licenses: 200, the bundle, and the notice
def test_a_sale_that_is_over_says_to_sync(...) -> None:
def test_the_page_reads_one_state_of_the_database(...) -> None:
    # another connection deletes every offer_price after the page's first read: the bundle shows
def test_a_page_in_yen_shows_whole_amounts(...) -> None:  # "2,233", a shop's "1,500", no ".00"
def test_store_text_is_never_markup_or_a_link(...) -> None:
    # an app named <b>x</b> shows as text; a shop's javascript: link shows its name alone
```

- [ ] See them fail, then implement. The route opens one transaction (`BEGIN`, as `read_wanted` in
  `cloud/wanted.py` does) around `read_choices` and `find_bundles`. The shops are boxes in a
  `<details>` whose summary names those ticked.
- [ ] The tests pass. Commit: `feat(web): list the bundles worth a look`.

### Task 8: Docs, the real data and the browsers

- [ ] Docs: *Bundles* in `docs/usage/web.md`, after *An app's page*; a sentence in the README and
  in `docs/usage/itad.md`; the changelog; the other calls above in the spec. Commit:
  `docs: explain the Bundles page`.
- [ ] On a scratch copy of a real profile, compare the page with the independent script for the
  whole wishlist at Steam, at any shop, and for a wishlist category with both limits: the same
  bundles and amounts, but for the calls above. The page answers within 2 s.
- [ ] In Chrome and in Firefox, page memory on: tick shops, sort, open the lists, then Back, reload
  and a bookmark; by keyboard alone; in dark mode; in a narrow window.
- [ ] Open pull request C, review, merge. Then the roadmap's two rows get their pull requests.
