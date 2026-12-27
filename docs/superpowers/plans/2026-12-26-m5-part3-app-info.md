# Licenses and App Info, Part 3: App Info, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the database holds all that Steam tells its own client of each of the account's apps, and `v_games` says how large each
one is to install and to download.

**Architecture:** A new step, `app-info`, asks about the account apps and the apps of every license over the connection that isn't
signed in, which part 2 built. The raw archive keeps each app's text as Steam sends it. A load turns it into one row of `app_info`,
with the whole as JSON and the two sizes, and `v_games` reads the sizes there, and a name and a type where nothing else has them.

**Tech stack:** nothing new.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Licenses and app info (milestone 5)* (normative).
**Decision:** `docs/adr/0008-package-contents-and-app-info-without-the-account.md`.
**Roadmap:** `docs/superpowers/plans/README.md`, *Licenses and app info*.

## Context

What the check of 2026-12-26 showed, with no account signed in:

- **Steam told of some 15,000 apps in 61 requests and 82 seconds:** 81 MB of text, which the archive compresses to about 26, and
  67 MB of JSON in the database. Reading it all takes about 9 seconds. It left no app out, and knew them all.
- **7 in 100 came incomplete,** as Steam tells the rest only to those who own the app. Most of these still bring a name and a type.
  Asked for the access tokens of some 1,000 such apps, Steam gave 4.
- **The text is regular:** one block, `appinfo`, of quoted keys and values, with `\\` and `\"` as its only escapes. Two apps' texts
  aren't UTF-8, and 16 hold a key twice in one block.
- **The sizes agree with the Steam client's.** Of some 40 installed games, all but two were the same to the byte, once a depot taken from
  another app counts and only the redistributables (`sharedinstall`) don't. Of these two, the client files a depot of one under its
  DLC, and the other had an update waiting.
- **Three conditions more tell depots apart,** which the spec doesn't name: 34 apps in 8,700 have a second version for the Steam
  Deck (`steamdeck`), 30 depots are for Steam China (`realm`), and 57 soundtracks have a high-quality copy that Steam downloads only
  when its user asks for one (`highqualityaudio`).
- **No DLC has a size of its own.** Its files are listed under its game, so no rule is needed to leave its row blank.

Part 2's review left three small things for this part, each fixed by a commit of its own at the start of the task it belongs to:

- An answer whose header holds an error isn't taken for one, so the server isn't left for another (Task 1).
- A number too large for the database, or contents nested some thousands deep, end the load with an error that names no answer, and
  the profile doesn't open (Task 2). Nothing that Steam sent came near either.
- Of two licenses of one package, the last one's access token is asked with, even when it is 0 (Task 3).

### Builder's calls (say so if you disagree with one)

- **No access tokens for apps.** The spec has the session ask for those of the incomplete apps, then for these apps once more.
  That takes another kind of request, and about a tenth more of them, to complete 4 apps in 15,000. So an incomplete app stays
  incomplete, and `app_info.missing_token` says which ones are.
- **The sizes leave out what Windows doesn't install by itself:** the Steam Deck's version, Steam China's, and a soundtrack's
  high-quality copy. Counted, they would double some sizes.
- **Only an answer that brings an app's contents is kept,** as for packages. One without them, as of an app Steam doesn't know,
  would erase what an earlier one told: a warning names the app instead, and the next sync asks again. An incomplete answer does
  replace a whole one, as the newest answer of every source does, so an app whose publisher hides more can lose its sizes.
- **A key that repeats in a block holds a list in the JSON,** its values in Steam's order. Nothing else there is a list.
- **The sizes are bytes in `app_info`, which the load works out,** and millions of bytes, to one decimal, in `v_games`.
- **The type that `v_games` falls back to is the store's number for the same word:** game 0, demo 1, mod 2, movie 3, DLC 4,
  guide 5, application 6, video 7, series 8, episode 9, hardware 10, music 11, beta 12, tool 13, advertising 14. A type the store
  has no number for, such as Config, leaves it blank; the JSON has the word.
- **Each of the two steps logs on for itself,** ten seconds apart, and only when it has something to ask.
- **Neither reader of KeyValues goes deeper than 100 blocks.** Steam's go 6 deep at most.
- **A number the database can't hold (2^63 or more) makes its answer malformed, whatever the source,** where a load adds its rows.

## Global Constraints

- "The account sends Steam nothing new." Nothing in this part uses the account's connection.
- Nothing in the anonymous session names the profile or the account.
- `_client.proto` declares only the messages and fields used, with upstream's names and numbers; `just protos` writes
  `_client_pb2.py` and its `.pyi`, never a hand.
- "**Report, don't drop.**" A field no message declares is archived under its number, and a load counts it.
- Test first, each test seen failing. Mirrored test files; 90% branch coverage. Docstrings, typing, suppressions and `__all__` as
  `CLAUDE.md` says; new submodules go in their package's `__all__`. The spec and the docs change in the commit that changes the
  behaviour.
- Nothing signs in to Steam. Only Task 1's live test contacts it, as the anonymous user. The repository is public: nothing here
  speaks of any real account.
- The work stays in a worktree of its own (`.claude/worktrees/m5-app-info`, `uv run` for everything), on top of part 2's branch.

## Review Focus

1. **One app's text can't be read.** Its earlier row stays, the others load, and the summary names it. Task 2:
   `test_an_app_whose_text_cant_be_read_keeps_its_row`.
1. **The profile was never signed in.** The step asks about its account apps all the same, and says nothing of licenses. Task 3:
   `test_app_info_needs_no_sign_in`.
1. **Steam refuses the anonymous logon.** The step ends alone, and the steps after it run. Task 3:
   `test_a_refused_anonymous_logon_ends_app_info_alone`.
1. **An app is for Linux or macOS alone,** or its only files are for another language. It has the size for the system it is for, or
   a blank one, not 0. Task 2: `test_an_app_with_nothing_for_windows_has_another_systems_size`.
1. **A user looks for an app the store no longer describes, by its name or its type.** The grid's filters find it. Task 4:
   `test_v_games_names_an_app_only_app_info_knows`.

### Task 1: What Steam tells its client of an app

**Files:** modify `src/steam_manager/steam/_client.proto`, `src/steam_manager/steam/client.py`,
`src/steam_manager/steam/packages.py`, `src/steam_manager/answers.py`, the spec, `CLAUDE.md`; test
`tests/steam_manager/_packages.py`, `steam/test_client.py`, `steam/test_packages.py`, `steam/test_live.py`.

**Consumes:** `SteamClient.product_info` and `Anonymous`, from part 2.
**Produces:**

```python
Kind.APP_INFO = "app_info"  # answers.py

# steam/packages.py
PRODUCTS_BATCH: Final = 255  # were PACKAGES_BATCH and PACKAGES_INTERVAL: they hold for apps too
PRODUCTS_INTERVAL: Final = 1.0
async def app_info(client: SteamClient, appids: Collection[int], *, reported: MutableSet[str]) -> list[Answer]

# tests/steam_manager/_packages.py
def app_text(appid: int, **blocks: object) -> bytes  # an app as Steam sends it: KeyValues text, then a zero byte
```

- [ ] In `test_client.py`, `test_product_info_from_a_failing_server_is_asked_elsewhere`: the first server answers with EResult 20 in
  the header, the second with the package. See it fail; `product_info` then checks each part's header as `_ask` does
  (`_check_here`). Commit: `fix(steam): leave a server that answers with an error for another`.
- [ ] `_client.proto`: the request gains `apps = 2`, each an `AppInfo` of `appid` 1. The answer gains `apps = 1`, each an
  `AppInfo` of `appid` 1, `change_number` 2, `missing_token` 3 (bool), `sha` 4 and `buffer` 5 (bytes), `only_public` 6 (bool) and
  `size` 7, and `unknown_appids = 2`. The others are uint32. Run `just protos`.
- [ ] Write the tests:

```python
def test_each_app_is_an_answer_of_its_own() -> None:
    # {"appid": 620, "change_number": 7, "sha": <base64>, "buffer": <the text, without its zero byte>, "size": …}
    # the request names the apps and holds no package
def test_an_incomplete_app_is_archived_and_asked_about_once() -> None:  # with missing_token; one request in all
def test_a_text_that_isnt_utf_8_shows_its_bytes() -> None:  # b"v\xfdtvory" is archived as r"v\xfdtvory"
@pytest.mark.parametrize(…, ids=["nothing", "unknown to Steam", "no contents"])
def test_an_app_without_contents_is_logged_and_not_archived(…) -> None:
def test_a_field_steam_adds_around_the_apps_is_logged_once(…) -> None:
```

- [ ] See them fail, then implement. `app_info` shares with `package_info` what follows the request: the undeclared fields, what
  came without contents, and an answer for each of the rest.
- [ ] A live test, `test_an_app_is_told_without_an_account`, asks about 620: its answer is fully declared and starts with
  `"appinfo"`. Run it once: `uv run pytest -m live -k an_app_is_told`.
- [ ] Spec: no access tokens for apps, and why; an app is archived only when its contents came, as a package is; how a text that
  isn't UTF-8 is archived. And `CLAUDE.md`, *Known constraints*, what part 2's review found: the raw archive keeps one answer a
  key, so an answer that tells nothing, once archived, erases what an earlier one told, and no rebuild brings it back.
- [ ] The tests, `just lint` and `just type-check` pass. Commit: `feat(steam): ask what Steam tells its client of an app`.

### Task 2: The table and the sizes

**Files:** create `src/steam_manager/db/schema/app_info.py`, `src/steam_manager/steam/models/app_info.py`,
`src/steam_manager/loader/app_info.py`; modify `src/steam_manager/loader/keyvalues.py`,
`src/steam_manager/loader/rows.py`, `src/steam_manager/loader/__init__.py`, `src/steam_manager/db/schema/__init__.py`, the
spec; test each new module's mirror, `loader/test_keyvalues.py`, `loader/test_rows.py`, `db/schema/test_base.py` and
`loader/test___init__.py`.

**Consumes:** `Kind.APP_INFO` and `app_text`, from Task 1.
**Produces:**

```python
class AppInfo(SteamBase):  # app_info; key: appid
    # change_number, name, type (the store's number), install_bytes, download_bytes, missing_token (Steam held something back),
    # contents (JSON; never blank)

def read_text(text: str) -> dict[str, object]  # loader/keyvalues.py; raises MalformedAnswerError, as read_binary does
def app_info(info: AppInfo, rows: Rows, findings: Findings) -> None  # loader/app_info.py
```

- [ ] In `test_rows.py`, `test_a_number_sqlite_cant_hold_is_malformed`: `2**63` and `-(2**63) - 1` raise `MalformedAnswerError`,
  naming the table and the column, and `2**63 - 1` is taken. See it fail, then have `Rows.add` check each value. Commit:
  `fix(loader): report a number too large for the database`.
- [ ] Write the tests:

```python
# test_keyvalues.py
def test_text_is_read() -> None:  # nested blocks, an empty value, an empty block, \\ and \" and \n and \t, and r"\x" as it is
def test_a_key_that_repeats_holds_each_value() -> None:  # {"string": ["a", {"b": "c"}, "a"]}
@given(length=st.integers(0, len(TEXT) - 1))
def test_text_cut_short_is_malformed(length: int) -> None:
@pytest.mark.parametrize("text", […], ids=["more after the end", "a word without quotes", "a block without a key"])
def test_text_that_cant_be_read_is_malformed(text: str) -> None:
def test_blocks_nested_too_deep_are_malformed() -> None:  # 101 of them, in text and in binary; 100 are read

# test_app_info.py
def test_the_sizes_add_up_what_windows_installs_in_english() -> None:
    # counted: for Windows; no system named; 64 bits; English; taken from another app (depotfromapp); realm steamglobal
    # not counted: macOS; 32 bits; German; low violence; a DLC's (dlcappid); shared (sharedinstall); no public version;
    # the Steam Deck's; Steam China's; high-quality audio
    assert (row["install_bytes"], row["download_bytes"]) == (0b111111, 0b111111 << 20)  # a bit for each depot that counts
@pytest.mark.parametrize(…)
def test_an_app_with_nothing_for_windows_has_another_systems_size(…) -> None:  # Linux's, else macOS's, else blank
@pytest.mark.parametrize(
    ("word", "number"), [("Game", 0), ("game", 0), ("DLC", 4), ("Application", 6), ("Tool", 13), ("Config", None), (None, None)]
)
def test_a_type_is_the_stores_number(word: str | None, number: int | None) -> None:
def test_only_public_says_what_missing_token_does() -> None:  # a mismatch is counted: app_info.only_public

# test___init__.py
def test_app_info_loads(…) -> None:  # the whole row, and a blank one in app for an app nothing else describes
def test_an_app_whose_text_cant_be_read_keeps_its_row(…) -> None:
```

- [ ] See them fail, then implement. `read_text` takes one token at a time with one regular expression, and keeps a list of the
  open blocks, as `read_binary` does. A model checks the parts that have a column: the name, the type, and the depots, those whose
  key is a number. `size` and `sha` are of the bytes as sent, so nothing checks them. The answers load by the pattern of
  `_packages`, and an app that has no row in `app` gets a blank one.
- [ ] Spec: the table's columns; how a repeated key shows; and in *Size columns*, the three conditions more, that of the depots
  apps share only the redistributables don't count, and the check's result in place of its *To check*.
- [ ] The tests, `just lint`, `just type-check` and a fresh docs build pass. Commit:
  `feat(db): store app info and work out its sizes`.

### Task 3: The step

**Files:** modify `src/steam_manager/sync.py`, `src/steam_manager/profiles.py`, `src/steam_manager/actions/sync.py`,
`src/steam_manager/cli/sync.py`, `docs/usage/sync.md`, `docs/usage/profiles.md`, `CHANGELOG.md`, the spec; test `_steam.py`,
`_accounts.py`, `test_sync.py`, `cli/test_sync.py`, `test_profiles.py`.

**Consumes:** `app_info` and `PRODUCTS_BATCH`, from Task 1; the table, from Task 2.
**Produces:**

```python
Step.APP_INFO = "app-info"  # after LICENSES; for every profile; in _PER_APP, the steps a sync of chosen apps runs
MAX_AGES[Kind.APP_INFO] = timedelta(days=7)
Auth.apps: dict[int, bytes]
Auth.apps_asked: list[list[int]]  # _accounts.py; an app it has no text of is unknown
# FakeSteam (_steam.py) answers the anonymous user when a test gives no auth, as every profile's sync now logs it on
```

- [ ] In `test_sync.py`, `test_a_package_is_asked_about_with_the_token_a_license_has`: two licenses of one package, one with a token
  of 0, in both orders. See it fail, then have `_package_tokens` keep the one that isn't 0. Commit:
  `fix(sync): ask about a package with the access token that a license has`.
- [ ] Write the tests:

```python
# cli/test_sync.py
def test_app_info_needs_no_sign_in(run: Run, home: Path) -> None:
    assert run("sync", "app-info", steam=steam) == 0
    # the account apps, each once; the summary counts app_info; nobody but the anonymous user logged on
    # a second sync logs nobody on

# test_sync.py
def test_app_info_asks_about_the_account_apps_and_the_licensed_ones(profile: OpenProfile) -> None:
    # an app of an ended license too; not one of a package whose license went, nor one only the catalog lists
def test_a_sync_of_chosen_apps_asks_app_info_of_them_alone(profile: OpenProfile) -> None:
def test_app_info_goes_255_at_a_time(profile: OpenProfile) -> None:  # 256 apps: two requests, one anonymous logon
def test_an_app_is_asked_about_again_after_a_week(profile: OpenProfile) -> None:
def test_an_app_steam_tells_no_more_of_keeps_its_row(profile: OpenProfile) -> None:  # and the next sync asks about it again
def test_a_refused_anonymous_logon_ends_app_info_alone(profile: OpenProfile) -> None:
def test_three_failed_requests_in_a_row_end_app_info(profile: OpenProfile) -> None:
```

- [ ] See them fail, then implement. The two steps share a method that asks about stale numbers in batches over one
  `SteamClient(…, Anonymous())`. This one's part of the progress is `app info`.
- [ ] Docs: `sync.md` (the step, how long it takes, the steps a sync of chosen apps runs, *What leaves your computer*),
  `profiles.md` (the age), the `sync` command's docstring, the changelog and the spec.
- [ ] The tests, `just lint`, `just type-check` and a fresh docs build pass. Commit: `feat(sync): gather app info`.

### Task 4: The report and the pages

**Files:** modify `src/steam_manager/db/reports/games.py`, `src/steam_manager/browse/grid.py`, `src/steam_manager/web/app.py`,
`docs/usage/reports.md`, `docs/usage/web.md`, `CHANGELOG.md`, the spec; test `db/reports/test_games.py`, `browse/test_grid.py`,
`web/test_app.py`.

**Consumes:** `app_info`, from Task 2.
**Produces:** `install_mb` and `download_mb` in `v_games`, after the license columns.

- [ ] Write the tests:

```python
def test_v_games_shows_an_apps_sizes(…) -> None:  # 12,345,678,901 bytes: 12345.7; an app without app info: blank
def test_v_games_names_an_app_only_app_info_knows(…) -> None:
    # the store's name and type first, then the library's name, then app info's: found by name, and by type = 4
def test_v_games_shows_nothing_else_of_app_info(…) -> None:
def test_the_app_info_grid_hides_the_contents_at_first(…) -> None:
def test_an_apps_page_takes_its_title_from_app_info(…) -> None:  # and shows its contents folded
```

- [ ] See them fail, then implement. The name and the type are looked up by key only where the others are blank, as the library's
  name is. `contents` is the column's name in `package` too, which the page folds already.
- [ ] Docs: what the sizes are of, and that they can differ from the Steam client's, which knows what the account holds; that an app
  Steam holds something back of may have none, and DLC has none of its own; and where a name and a type come from.
- [ ] The tests, `just lint`, `just type-check` and a fresh docs build pass. Commit:
  `feat(reports): show how large each app is`.

## After the tasks

- [ ] With no request to Steam, on a copy of a real profile: load the app info that the check of 2026-12-26 kept. Time the load and
  the grid's first page, compare `install_bytes` with the Steam client's figures for the installed games, and look at an app's page
  and the `app_info` grid in Chrome and in Firefox, Back and reload included. Then delete the copy and the check's answers.
- [ ] `just check`, a fresh docs build, and `git diff m5-licenses...HEAD | wc -c` under 150,000.
- [ ] Once part 2 is on `main`, rebase on it and open the pull request, `feat: gather app info`; one fresh reviewer; its findings;
  the pull request's number in the roadmap; merge by rebase on green CI.
- [ ] Part 4 follows: the check with the account, on the owner's word, then v0.6.0. Nothing of this part waits for it.
