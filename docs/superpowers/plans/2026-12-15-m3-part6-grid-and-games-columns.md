# Grid and report follow-ups (milestone 3, part 6) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (the README's "How a stage runs": inline, test-driven) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Context

The owner, using the web grid after the v0.3.0 release, asked on 2026-12-15 for five things:

1. `v_achievement_status` should show each app's name.
1. `v_wishlist_category_size` should show each category's name.
1. The pager should default to 100 rows and also offer 500, 1000 and All.
1. Why `"hltb_complete_minutes" >= 3600 AND "wishlist" = 1 AND "tracking_status" <> 'played'` keeps no row.
   **Answered:** an app with no status has a blank `tracking_status` (NULL); `NULL <> 'played'` is unknown, and
   WHERE drops it. `"tracking_status" IS NOT 'played'` keeps blanks. The header filter writes exactly that `<>` text.
1. `v_games` should carry every attribute that is one per app, and some one-to-many ones as JSON lists
   (tags heaviest first, for example).

The owner's decisions (2026-12-15, asked in plan mode):

- Lists in `v_games`: **classification** (tags by weight, genres, store categories, content descriptors) and
  **languages** (interface, full audio, subtitles). Not credits, not related apps.
- `app_text`: the **short texts only**; the BBCode ones stay in `app_text` and on the app page.
- The header filter's `<>` / `!=` **stays as is**; the web guide says blanks drop out and that `IS NOT` keeps them.
- A page carries **only the columns the grid shows**; showing a hidden column reads the page again.
- Added once the pull request was open: the pager also offers **2500, 5000 and 10000** rows. Task 2, below, keeps the
  sizes first planned.

Measured read-only on the owner's real profile (2026-12-15, SQLite 3.53.1): `v_games` has 227,960 rows and 48
columns; `SELECT * … ORDER BY name LIMIT 100` takes 0.32 s, 0.36 s with three JSON-list subqueries added, 0.10 s
selecting two columns of the widened query; every row with every column, 1.5 s. Width is no speed risk.

This stage runs before milestone 4, part 1; that plan and the `m4-part1-handoff` memory stay as they are.

**Goal:** Names in two small reports, a wider `v_games`, and a pager with 100 by default, 500, 1000 and All that
sends only the shown columns.

**Architecture:** `v_games` gains, after its notebook columns, every column of each table holding one row per app,
read from the SQLAlchemy models so a column a later schema adds shows up by itself, then seven list columns built
the way `store_columns.py` builds its lists. The grid's rows endpoint takes the shown columns, and size 0 for All.

**Tech Stack:** Python 3.15, SQLAlchemy 2.1, SQLite 3.53, FastAPI, vendored Tabulator 6.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md` (*Reports* ~L1420–1495; the grid ~L445–555).

## Global Constraints

- CLAUDE.md rules: test first (seen failing), Sphinx docstrings, typing, an `__all__` of own names, English only.
- The spec is normative: amend it in the commit that changes the behaviour.
- Every view column declares INTEGER, REAL or TEXT: every column goes through `labelled`; a new `func.*` call
  needs `type_=` (CLAUDE.md, *Known constraints*).
- Order inside an aggregate with `aggregate_order_by`, never in a FROM subquery (CLAUDE.md).
- Commit messages: Conventional Commits, at most 72 characters, a body that says why.
- One pull request, never a draft; `just check` and `just docs` green first; diff under 150,000 characters.

## Review Focus

1. **All on a big grid** (unfiltered `v_games`, 227,960 rows) loads, and the counter says "Showing all 227960 rows",
   not Tabulator's remote "1-1 of …". Tests: Task 2's `test_rows_reads_every_row_at_size_0`; Task 6's browser check.
1. **Showing a hidden column** after the page loaded fills its cells (the page is read again). Task 6's browser check.
1. **Ticking rows with `appid` hidden** still organizes and syncs them: `appid` always travels when
   `config.organize`. Task 6's browser check.
1. **Column names holding a comma or a quote** (a user table) survive the `columns` parameter: it is repeated, never
   comma-joined. Test: Task 3's `test_rows_sends_only_the_columns_asked`.
1. **A later schema column colliding with a `v_games` name** fails the build loudly instead of silently overwriting
   a dict key. Test: Task 4's `test_merged_refuses_a_name_twice`.

______________________________________________________________________

### Task 0: Record the stage

**Files:** Create `docs/superpowers/plans/2026-12-15-m3-part6-grid-and-games-columns.md` (this plan); Modify
`docs/superpowers/plans/README.md`.

- [ ] **Step 1:** Branch `feat/wider-games-report` from `main`. No sync ran at planning time; if one runs, work in a
  worktree as CLAUDE.md says.
- [ ] **Step 2:** Copy this plan into the file above. In the README's Milestone 3 table add part 6, "The owner's
  follow-ups: names in two reports, page sizes, a wider `v_games`", and a paragraph "The owner's decisions of
  2026-12-15, for part 6" with the four decisions above.
- [ ] **Step 3:** Commit `docs(plans): plan milestone 3's follow-ups`.

### Task 1: Names in v_achievement_status and v_wishlist_category_size

**Files:** Modify `src/steam_manager/db/reports/library.py` (`achievement_status`),
`src/steam_manager/db/reports/wishlist.py` (`wishlist_category_size`); Test
`tests/steam_manager/db/reports/test_library.py`, `test_wishlist.py`; Docs `docs/usage/reports.md`, spec, CHANGELOG.

- [ ] **Step 1: Failing tests.**
  - `test_achievement_status_matches_the_notebook`: `assert found.columns == ["appid", "name", *expected.columns[1:]]`
    (`mismatches` already compares the shared columns only).
  - New `test_achievement_status_names_each_app`: `[(row["appid"], row["name"]) for row in found.rows]` equals the
    sample's `app` names for 70 and 620.
  - `test_wishlist_category_size_matches_the_notebook`: columns `["categoryid", "name", "item_count"]`; rows
    `[{"categoryid": 1, "name": "Most Wanted", "item_count": 2}, {"categoryid": 2, "name": None, "item_count": 0}]`;
    the notebook's rows equal the found rows less `name`.
- [ ] **Step 2:** `uv run pytest tests/steam_manager/db/reports/test_library.py tests/steam_manager/db/reports/test_wishlist.py` → FAIL.
- [ ] **Step 3: Implement.** `achievement_status`: `"name": App.name` after `appid`, outer join on appid.
  `wishlist_category_size`: `"name": WishlistCategory.name` after `categoryid`, also in `group_by`.
- [ ] **Step 4:** `uv run pytest tests/steam_manager/db/reports` → PASS.
- [ ] **Step 5: Docs.** reports.md: both entries say they name the app or category. Spec *Reports*: "The owner's
  decision (2026-12-15): `v_achievement_status` shows `name` after `appid`, `v_wishlist_category_size` `name` after
  `categoryid`." CHANGELOG [Unreleased] *Added*.
- [ ] **Step 6:** Commit `feat(reports): name the apps and wishlist categories`.

### Task 2: Page sizes: 100 by default, 500, 1000 and All

**Files:** Modify `src/steam_manager/browse/grid.py`, `src/steam_manager/web/app.py` (`grid`, `rows`),
`src/steam_manager/web/static/app.js`; Test `tests/steam_manager/browse/test_grid.py`,
`tests/steam_manager/web/test_app.py`; Docs `docs/usage/web.md` (L52, *Header filters*), spec (~L452, ~L551), CHANGELOG.

**Interfaces — Produces** (`grid.py`, in `__all__`):

- `PAGE_SIZES: Final = (25, 50, 100, 250, 500, 1000)`

- `EVERY_ROW: Final = 0`: the size that reads every row the filter keeps, offered as All.

- `DEFAULT_PAGE_SIZE: Final = 100`

- `read_page(..., size: int, ...)` takes one of `PAGE_SIZES` or `EVERY_ROW`.

- [ ] **Step 1: Failing tests.**

  - test_grid `test_read_page_reads_every_row_at_size_0`: on the `many` table, `size=EVERY_ROW` →
    `len(found.rows) == found.total > PAGE_SIZES[0]`. `test_read_page_refuses_other_sizes` stays.
  - test_app `test_grid_keeps_the_page_size`: parametrize `[("1000", 1000), ("0", 0), ("7", 100), ("", 100)]`,
    docstring "…one the pager doesn't offer reads as 100".
  - test_app `test_rows_reads_every_row_at_size_0`: `size=0` → `last_page == 1` and `len(data) == last_row`.

- [ ] **Step 2:** Run them → FAIL.

- [ ] **Step 3: Implement.** `read_page` binds `LIMIT ? OFFSET ?` to `(size or -1, (page - 1) * size)` (SQLite reads
  a negative LIMIT as none); its refusal lists the sizes and "0 for every row". `rows` and `grid` default to
  `DEFAULT_PAGE_SIZE`; `rows`: `last_page = 1 if size == EVERY_ROW else max(1, math.ceil(found.total / size))`;
  `grid` keeps a size in `(*PAGE_SIZES, EVERY_ROW)`, else `DEFAULT_PAGE_SIZE`.
  app.js: `paginationSize: config.size || true` and `paginationSizeSelector: [...config.page_sizes, true]`
  (Tabulator's `true` is its "All"); `rows()` sends `size: params.size === true ? 0 : params.size`;
  `pageSizeChanged` writes `size === true ? 0 : size` into the size box; and a counter of its own, since Tabulator's
  remote "rows" counter computes `row + true - 1`:

  ```js
  paginationCounter: (size, row, _page, total) =>
    !total ? "Showing 0 rows"
      : size === true ? `Showing all ${total} rows`
      : `Showing ${row}-${Math.min(row + size - 1, total)} of ${total} rows`,
  ```

- [ ] **Step 4:** Tests → PASS.

- [ ] **Step 5: Docs.** web.md L52: the pager "chooses 25, 50, 100 (the first), 250, 500 or 1000 rows a page, or All:
  every row the filter keeps, under the same 10-second limit". *Header filters*, after the operators: a comparison
  skips a blank value, so `<> played` on `tracking_status` leaves out the apps with no status; `"tracking_status" IS NOT 'played'` in WHERE keeps them. Spec L452: the same sizes; ~L551: `size=0` in the address is All. CHANGELOG
  *Added* (500, 1000, All) and *Changed* (100 by default).

- [ ] **Step 6:** Commit `feat(web): offer 500, 1000 and all rows a page`.

### Task 3: A page carries only the shown columns

**Files:** Modify `grid.py` (`read_page`), `web/app.py` (`rows`), `app.js`; Test test_grid, test_app; Docs web.md
(the Columns list), spec (~L485), CHANGELOG.

**Interfaces — Produces:** `read_page(engine, name, *, where, order, page, size, columns: Sequence[str] = (), seconds=…)`,
no columns reading every one; `GET /p/{steamid}/rows/{name}?columns=a&columns=b`.

- [ ] **Step 1: Failing tests.**
  - test_grid `test_read_page_reads_only_the_columns_asked`: `columns=["n"]` → `found.columns == ["n"]`, same `total`.
  - test_grid `test_read_page_refuses_an_unknown_column`: `columns=["nope"]` → `QueryError` matching "no such column".
  - test_app `test_rows_sends_only_the_columns_asked`: a user table `CREATE TABLE "t" (appid INTEGER, "a,b" TEXT, c TEXT)`
    with one row; `params=[("columns", "appid"), ("columns", "a,b")]` → `set(data[0]) == {"appid", "a,b"}`. Without
    `columns`, every column (the existing test stays green).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement.** `read_page` passes `columns` to the rows' `select_text`, which quotes them; the count
  keeps `*`. `rows` takes `columns: Annotated[list[str], Query()] = []`. app.js: a module-level
  `let fields = config.columns.filter((column) => column.shown).map((column) => column.name);`, set to
  `shownFields()` in `keepColumns` (`rows()` can run before `table` is assigned, so it must not call
  `shownFields`). `rows()` builds a `URLSearchParams` of where, order, page and size, appends each of `fields`, and
  `appid` when `config.organize` and not already there, and passes it to `getJSON`, which copies it. The Columns
  box's change handler reads the page again once it shows a column: `table.setPage(table.getPage())`.
- [ ] **Step 4:** Tests → PASS.
- [ ] **Step 5: Docs.** web.md, the Columns list: a page holds only the shown columns, so showing one reads the page
  again. Spec ~L485 the same. CHANGELOG *Changed*.
- [ ] **Step 6:** Commit `feat(web): send only the columns a grid shows`.

### Task 4: v_games shows every column that is one per app

**Files:** Modify `src/steam_manager/db/reports/games.py`, `src/steam_manager/db/reports/scores.py` (`merged`); Test
`tests/steam_manager/db/reports/test_games.py`, `test_scores.py`; Docs reports.md, spec, CHANGELOG.

**Interfaces — Produces:** `merged(*parts: Mapping[str, SQLColumnExpression[Any]]) -> Columns` in `scores.py` (in
`__all__`): joins column sets in order; `:raise ValueError:` naming a column two parts both name.

**The new columns**, after today's last one (`custom_lists`), in this order (builder's calls). Each source's columns
come from its model's `__table__.columns`, in table order, keys left out:

| Source (join)                                                   | Prefix                           | Also left out                                                     |
| --------------------------------------------------------------- | -------------------------------- | ----------------------------------------------------------------- |
| `App` (joined)                                                  | none                             | `name`, `type`, `is_listed`, `steam_release_date` (shown already) |
| `AppText` (outer)                                               | none                             | every `*_bbcode` column (the owner: short texts only)             |
| filtered summary (joined): `review_score`, `review_score_label` | none                             | `review_count`, `percent_positive` (shown already)                |
| `AppReviewSummary` scopes `language`, `unfiltered` (outer)      | `language_`, `unfiltered_`       | `scope`; each also gets `*review_score_label` by `score_label`    |
| `AppReviewHistogram` (outer)                                    | `histogram_`                     |                                                                   |
| best `AppOffer` (joined), its `Offer` (outer on kind and id)    | `offer_`                         | `is_best`; `kind` and `id` once, as `offer_kind` and `offer_id`   |
| home `OfferPrice` (joined)                                      | none: the account reports' names | `kind`, `id`, `country`; `fetched_at` becomes `price_fetched_at`  |
| `AugmentedApp`, `IgdbApp`, `ItadApp` (joined)                   | none                             | names shown already; `country` (so `itad_game_id` is new)         |
| `OwnedGame`, `Playtime` (outer)                                 | none                             |                                                                   |
| `is_private`: `exists()` on `PrivateApp`, as `v_owned`          | —                                |                                                                   |
| `AchievementProgress` (outer)                                   | `achievements_`                  |                                                                   |
| `WishlistItem` (outer)                                          | `wishlist_`                      |                                                                   |
| `IgnoredApp` (outer)                                            | `ignored_`                       |                                                                   |

Values as stored, blank where the table has no row: no `coalesce`, unlike `v_owned`'s play times. Lookups behind
foreign keys (`rating_type`, the anti-cheat's `name_loc`) stay out: they describe the agency or the software.

- [ ] **Step 1: Failing tests** (test_games.py; a sample app 620 with a row in every source above).
  - `test_games_has_the_notebooks_columns_less_the_owners_own`: compare `columns[: len(expected)] == expected`.
  - `test_games_shows_every_column_of_the_tables_one_per_app`: for each model and prefix of the table above, listed in
    the test itself (not imported), every non-key column's prefixed name is in `columns`, except the `*_bbcode` ones,
    which are not.
  - `test_games_shows_an_apps_own_rows`: for 620, one column per source equals the sample's value: `vr_valve_index`,
    `short_description`, `language_review_count`, `unfiltered_review_score_label`, `histogram_rollup_type`, `offer_name`,
    `final_price_in_cents`, `price_fetched_at`, `wsgf_4k`, `itad_game_id`, `library_name`, `playtime_forever`,
    `is_private`, `achievements_unlocked`, `wishlist_priority`, `ignored_reason`.
  - `test_games_column_names_are_unique`: `len(set(columns)) == len(columns)`.
  - test_scores `test_merged_refuses_a_name_twice`: `merged({"a": x}, {"a": y})` raises `ValueError` matching `'a'`;
    `list(merged({"a": x}, {"b": y})) == ["a", "b"]`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement** `merged`, then in `games.py` a private
  `_every_column(source: Any, *, prefix: str = "", leave_out: Collection[str] = ()) -> Columns` over the alias's
  `.c` (or `inspect(model).columns`); `games` builds `columns = merged(today's columns, …)` with the joins above.
  `labelled` stays as it is: table columns carry their types.
- [ ] **Step 4:** `uv run pytest tests/steam_manager/db/reports` → PASS, the parity and declared-type tests included.
- [ ] **Step 5: Docs.** Spec *Reports*: "The owner's decision (2026-12-15)" with the table's rule in prose (each
  source, its prefix, short texts only, values as stored, lookups out); the ITAD bullet's last sentence becomes
  "`itad_game_id` stays out of the account reports; `v_games` shows it among every column that is one per app".
  reports.md `v_games`: "then every column the database holds once per app, the short texts but not the BBCode
  ones". CHANGELOG *Added*.
- [ ] **Step 6:** Commit `feat(reports): show every column that is one per app in v_games`.

### Task 5: v_games lists tags, genres, categories, descriptors and languages

**Files:** Modify `games.py`, `store_columns.py` (`_store_categories` becomes public `store_categories`, in `__all__`),
`browse/grid.py` (`LIST_COLUMNS`), `GLOSSARY.md`; Test test_games, test_grid; Docs reports.md, web.md (*Header
filters*, *Lists*), spec, CHANGELOG.

**The list columns, last, in this order:** `tags` (JSON names by `AppTag.weight` descending, then `tagid`; unnamed
tags left out); `genres` (reuse `genres()`: comma text, as the other reports); `store_categories` (reuse: internal
names, as the other reports); `content_descriptorids` (reuse `content_descriptors()`, as `v_owned`);
`interface_languages`, `full_audio_languages`, `subtitle_languages` (JSON names of the `AppLanguage` rows whose
`supported` / `full_audio` / `subtitles` is true, by `elanguage`, unnamed left out). Each is blank when empty, as
`json_rows` makes it. `LIST_COLUMNS` gains `tags` and the three language lists, each `None` (JSON).

- [ ] **Step 1: Failing tests.**
  - `test_games_lists_tags_heaviest_first`: tags Puzzle (weight 100), Co-op (300) and an unnamed one (500) →
    `json.loads(row["tags"]) == ["Co-op", "Puzzle"]`; an app without tags → `None`.
  - `test_games_lists_languages_by_how_each_is_supported`: English (0) interface, audio and subtitles; German (1)
    subtitles only; French (2) interface and subtitles → `["English", "French"]`, `["English"]`,
    `["English", "German", "French"]`.
  - `test_games_lists_genres_categories_and_descriptors`: the values `v_owned` shows for the same app.
  - test_grid `test_list_values_of_v_games_tags`: `list_values(reader, "v_games", "tags")` is the sorted names.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement** private `_tags(appid)` and `_languages(appid, flag)` in `games.py`, each a scalar
  subquery of `func.nullif(aggregate_order_by(func.json_group_array(name), *order), "[]", type_=Text)`, the pattern of
  `store_categories` (`json_rows` takes one order term; tags need two).
- [ ] **Step 4:** `uv run pytest tests/steam_manager/db tests/steam_manager/browse` → PASS.
- [ ] **Step 5: Docs.** GLOSSARY: **Tag**: "A label Steam's players give an app, such as roguelike, weighted by how
  many gave it. _Avoid_: category, custom list". reports.md `v_games`: the seven lists. web.md *Header filters*,
  *Lists*: add `tags` and the three language lists. Spec *Reports*: the lists, their order and their blanks.
  CHANGELOG *Added*.
- [ ] **Step 6:** Commit `feat(reports): list tags, languages and classification in v_games`.

### Task 6: Check on the real profile, then the pull request

- [ ] **Step 1:** Copy the profile into a scratch `STEAM_MANAGER_HOME` (memory `real-profile-copy-check`); the first
  command, `uv run steam-manager db path`, prints the scratch path, or stop. Record the real files' size and mtime.
- [ ] **Step 2:** `uv run steam-manager web` on the copy, which rewrites the views. In the browser: `v_games` opens at
  100 rows; All on unfiltered `v_games` loads and says "Showing all 227960 rows" (note how long); ORDER BY `name` at
  1000 rows; showing a hidden column fills it; with `appid` hidden, ticking two rows and organizing them works; the
  header filter on `tags` offers names; `v_achievement_status` and `v_wishlist_category_size` show names. Anything
  past 10 s, or wrong, is fixed before the PR.
- [ ] **Step 3:** The real files' size and mtime are unchanged.
- [ ] **Step 4:** `just check` and `just docs` green; `git diff main...HEAD | wc -c` under 150,000.
- [ ] **Step 5:** Push, open the PR (not a draft), dispatch one reviewer on Opus, fix the Critical and Important
  findings, merge by rebase on green CI (the README's "How a stage runs"); record the PR in the README's row.

## Verification

- Unit: `uv run pytest tests/steam_manager/db/reports tests/steam_manager/browse tests/steam_manager/web`.
- Gate: `just check`, `just docs`.
- End to end: Task 6, on a copy of the real profile, in the browser.
