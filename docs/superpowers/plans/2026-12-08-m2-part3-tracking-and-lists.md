# Tracking Statuses and Custom Lists (milestone 2, part 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a user gives apps a tracking status and puts them in custom lists, from the command line or a CSV
file. The reports show both, and the sync treats those apps as account apps. These are the first tables of
the user's own data: a rebuild never touches them, and Alembic migrates them.

**Architecture:** the user tables are declared on their own base, `UserBase`, so the Steam schema's drop
and fingerprint never see them. Alembic's baseline creates them, with the five default statuses. Every open
runs it first, before the Steam schema check, so that a database from a newer release is refused before
anything changes. The open only reads when the file is current, and otherwise takes the write lock first,
as `ensure_steam_schema` does. No user table references a Steam table. A new package, `steam_manager.organize`,
holds the operations the command line and, later, the web interface call. Two pull requests: A is the tables,
the reports and the sync (Tasks 0–5); B is the commands and the import (Tasks 6–11).

**Tech stack:** Alembic 1.20.1, the first new runtime dependency since milestone 1 (PyPI, checked 2026-12-08;
it needs SQLAlchemy ≥ 2.0 and Mako). The CSV import uses the standard library's `csv`.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *Goals* and *Anti-goals* (22–53), *The account*
(214–221), *Commands* (342–361) and its builder's calls, the database (735–778), *Reports* (780–815) and the
sync's account apps (~970–985). Glossary: **Tracking status**, **Custom list**, **Account apps**. ADR 0002 and
ADR 0004. Roadmap: `docs/superpowers/plans/README.md`.

## Context

Part 2 is merged (#46, #47, #49). Part 3 is next in the owner's order of 2026-12-01.

**The owner's decisions (2026-12-08):**

- **Editing:** commands, plus a CSV import, so that many apps can be edited in a spreadsheet and loaded back.
- **No importer for the notebook's `list_entry`**.
- **Reports:** the tracking status, its date and the custom lists show in `v_games` and in the account reports
  (`v_wishlist`, `v_owned`, `v_followed`, `v_ignored`). A new report, `v_tracked`, lists every app with a status or in a
  list, including apps no sync has fetched yet.
- **Naming an app:** an appid or a store URL. An appid the database doesn't know is accepted, and the next sync
  fetches it as an account app.
- **Import replaces, after asking:** the file becomes the whole set. The command prints what it would add,
  change and clear, and the statuses or lists it would create, then asks. `--yes` skips the question, as in
  `profile remove`.
- **Removing a status that apps hold** is refused, with the number of apps, unless `--to <status>` moves them first.
- **Lists of their own:** `lists create` and `lists delete`. An empty list stays until it is deleted.

**Builder's calls (the spec records each one, dated 2026-12-08):**

- **Tables** (STRICT, WITHOUT ROWID):
  - `tracking_status(name TEXT PK, position INTEGER NOT NULL UNIQUE)`, the customizable set. The baseline inserts
    backlog 1, playing 2, played 3, dropped 4 and on-hold 5. A status that is added goes last.
  - `tracked_app(appid INTEGER PK, tracking_status TEXT NOT NULL → tracking_status.name ON UPDATE CASCADE, tracking_status_changed TEXT NOT NULL)`.
    Deleting a status that an app holds fails, since the foreign key has no `ON DELETE` action.
  - `custom_list(name TEXT PK)`.
  - `custom_list_app(custom_list TEXT → custom_list.name ON UPDATE CASCADE ON DELETE CASCADE, appid INTEGER)`, with
    primary key `(appid, custom_list)`, so the reports' lookups by app use the key.
- **The load checks only the Steam tables' references** (`PRAGMA foreign_key_check(<table>)` for each). It
  turns foreign keys off and touches only those tables, and a user row broken by another tool must not stop
  every sync. `db check` still checks the whole file.
- **Every write to the user tables begins with `BEGIN IMMEDIATE`**, before any read, as the loader does
  (`loader/__init__.py:313-315`). A count, then a change, can't then race another process. The 5 s wait
  also applies: a transaction that has read first fails at once.
- **No foreign key to a Steam table:**
  - An app can have a status before any sync knows it.
  - A Steam rebuild runs with foreign keys off, and checks every reference before it commits. A tracked app
    that the archive lacks would fail that check.
- **The date** is the local date of the change, ISO `YYYY-MM-DD` (ADR 0004: it records a user action).
  - Setting the status an app already has keeps its date.
  - Moving apps with `--to` changes them, so they take today's date.
  - An import dates only what it adds or changes. It never reads a date from the file.
- **Names** of statuses and lists are stripped of surrounding spaces, must not be empty, and match exactly
  (case included).
  - `tracking set` refuses an unknown status and names the statuses there are, and `lists add` does the same
    for an unknown list.
  - Only an import creates what it names, and its question shows what it would create.
- **Report columns** `tracking_status`, `tracking_status_changed` and `custom_lists` (a JSON array of names, sorted by
  name, blank when there are none). In `v_games` they follow `followed`, where the notebook had `status`. The
  glossary's term replaces the notebook's name, an exception the spec records beside `store_categories`. The
  account reports show them last, after Augmented Steam's columns. `v_tracked` shows them after `name`, then
  `v_followed`'s columns.
- **User-data commands open without loading:** `open_profile(folder, skip_load=True)`. A `tracking set` typed during a
  sync's hours-long step then doesn't run that step's load. When the open has just recreated the Steam tables,
  it loads anyway, or the database would show no app. While a load holds the write lock, a command waits
  SQLite's 5 s and then prints the existing one-line "another program is writing" error. This answers the
  "busy timeout" item that was owed.
- **Migrations are written by hand** in `src/steam_manager/db/migrations/versions/`. A test compares them with
  `UserBase`, so there is no `alembic.ini`, no Mako template and no autogenerate setup. The app never
  downgrades, so the baseline has no `downgrade()`.
- **A database that a newer release migrated** (its `alembic_version` names a revision this release doesn't know)
  ends every command that opens the profile with `DatabaseVersionError`'s line and code 1, and nothing is written.
- **Command groups** are `tracking` and `lists` (see Task 10). `status` remains the archive's command.

**Verified while planning (2026-12-08):**

- Alembic rel_1_20_1 resolves `script_location = "steam_manager.db:migrations"` as a package resource.
- Its `begin_transaction()` returns a `nullcontext` when the connection is already in a transaction, so the
  caller's `BEGIN IMMEDIATE` holds the migration.
- `SQLiteImpl.transactional_ddl` is `False`.
- SQLite 3.54.1 creates a view over a missing table without complaint, then refuses every `ALTER TABLE … RENAME`
  (`error in view v: no such table`). The first migration that alters a user table must therefore drop the
  reports' views first (owed, below).
- `pkgutil.iter_modules` skips a folder without `__init__.py`, so the API docs never import `env.py`.

## Global Constraints

- **A running sync** (CLAUDE.md, *Known constraints*): Task 0 asks the owner. While a sync runs, work in a
  worktree with its own `.venv` and a scratch `STEAM_MANAGER_HOME`.
- **Anti-goal:** an upgrade must never lose the user's tracking statuses or custom lists. Nothing in this stage
  drops, empties or recreates a user table.
- **Test first;** every task's tests are seen failing first. Typing, docstrings, `__all__`, `pathlib` and
  suppression comments follow CLAUDE.md's rules 5–8. Every new module gets an `__all__` of its own names.
- **Glossary:** use *tracking status* and *custom list*. Never write "category", "collection", "tag" or "state"
  for either.
- **Private data:** these tables are the user's own data. Nothing logs their contents, and the fixtures are
  made up.
- **Busy errors:** a busy file reaches `main` as the existing `OperationalError`. Never catch it earlier.
- **Pull requests:** each one passes `just check` and `just docs`, stays under 150,000 diff characters, is never a
  draft, and is merged by rebase.

## Review Focus

1. **An existing profile from before this release** (no `alembic_version`, Steam tables current) gains the user tables
   and the five statuses, and its Steam tables aren't rebuilt. A second open writes nothing. Task 1 and Task 2.
1. **A Steam schema change, or `rebuild`,** keeps every status, its date and every list membership. Task 2.
1. **A database from a newer release** gives one error line and code 1, and nothing in it changes. Task 1 and
   Task 2.
1. **A CSV that Excel saved** (a BOM, `;` separators, CRLF, the extra columns of a `v_tracked` export) imports. A
   cp1252 file, a missing column or a bad appid gives one error naming the lines, and changes nothing. Task 9.
1. **An app tracked before any sync knows it** shows in `v_tracked` with blank store columns, and the next sync
   fetches it. Task 3 and Task 4.

______________________________________________________________________

## Pull request A: the tables, the reports and the sync

### Task 0: Before starting

- [ ] Ask the owner whether a sync is running. If one is: `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/tracking -b feat/tracking-tables main`,
  then `uv sync --locked` there. Otherwise run `git switch -c feat/tracking-tables`.
- [ ] Copy this plan to `docs/superpowers/plans/2026-12-08-m2-part3-tracking-and-lists.md` and commit
  `docs(plans): plan part 3, tracking statuses and custom lists`.

### Task 1: The user tables and Alembic's baseline

**Files:**

- Create `src/steam_manager/db/user_tables.py`: `UserBase`, `TrackingStatus`, `TrackedApp`, `CustomList` and `CustomListApp`.
- Create `src/steam_manager/db/user_schema.py`: `upgrade_user_tables` and `DatabaseVersionError`.
- Create `src/steam_manager/db/migrations/env.py` and `src/steam_manager/db/migrations/versions/v0001_baseline.py`,
  with no `__init__.py` in either folder. A file name can't start with a digit, or mypy refuses it.
- Modify `pyproject.toml`:
  - Add `alembic~=1.20.1` to `dependencies`.
  - Add a ruff per-file ignore for `src/steam_manager/db/migrations/**/*.py`: INP001, because Alembic loads its
    scripts by path.
  - Add `steam_manager.db.user_tables.UserBase` to `runtime-evaluated-base-classes`.
- Modify `uv.lock` (`uv lock`).
- Tests: `tests/steam_manager/db/test_user_tables.py` and `tests/steam_manager/db/test_user_schema.py`. Alembic's two
  scripts get no mirror test. Say so in `test_user_schema.py`'s module docstring, as `test_live.py` records its own
  exception: Alembic runs them, and these tests cover them.

**Interfaces (produces):**

- `UserBase(DeclarativeBase)`, with `SteamBase`'s `type_annotation_map`.

- Mapped classes:

  - `TrackingStatus.name` and `.position`.
  - `TrackedApp.appid`, `.tracking_status` and `.tracking_status_changed`.
  - `CustomList.name`.
  - `CustomListApp.custom_list` and `.appid`.

- `upgrade_user_tables(engine: Engine) -> bool` returns `True` when it migrated.

- `DatabaseVersionError(RuntimeError)` takes `(revision: str)`. Its message:
  `the database was migrated by a newer release (revision <revision>); upgrade steam-manager to open it`.

- [ ] **Failing tests**, all in `test_user_schema.py` unless marked:

  - `test_a_new_database_gets_the_user_tables_and_the_default_statuses`: the first call returns `True`, and the
    statuses by position are `[("backlog", 1), ("playing", 2), ("played", 3), ("dropped", 4), ("on-hold", 5)]`.
  - `test_the_migrations_build_the_declared_tables`:
    - `alembic.autogenerate.compare_metadata(MigrationContext.configure(connection), UserBase.metadata) == []`.
    - `PRAGMA table_list` gives each user table `strict = 1` and `wr = 1`.
  - `test_a_current_database_is_left_alone`: the second call returns `False`, and a `before_cursor_execute`
    listener sees no `BEGIN IMMEDIATE`.
  - `test_a_current_database_opens_while_another_process_writes`: under `tests/steam_manager/_locks.write_locked`,
    as in `test_steam_schema.py`.
  - `test_two_threads_upgrading_migrate_once`: `test_two_threads_upgrading_recreate_once`'s barriers. The second
    barrier is on `CREATE TABLE`, and the results are `[False, True]`.
  - `test_a_database_from_a_newer_release_is_refused`:
    - Set `alembic_version.version_num` to `"9999"`.
    - `DatabaseVersionError` is raised, and its message names 9999.
    - The tables and their rows are as they were.
  - `test_renaming_a_status_renames_it_on_its_apps`, `test_a_status_an_app_holds_cant_be_deleted` (an
    `IntegrityError`) and `test_deleting_a_list_deletes_its_memberships`. These pin the foreign keys.
  - `test_user_tables.py::test_user_tables_reference_no_steam_table`:
    - `UserBase.metadata.tables` and `SteamBase.metadata.tables` are disjoint.
    - Every foreign key's target table is in `UserBase.metadata`.

- [ ] Run `uv run pytest tests/steam_manager/db/test_user_schema.py tests/steam_manager/db/test_user_tables.py`. They
  fail on the imports.

- [ ] **Implement.**

  - `upgrade_user_tables` follows `ensure_steam_schema`'s shape:
    - Build a `Config()` with `script_location` set to `"steam_manager.db:migrations"`.
    - Read `MigrationContext.configure(connection).get_current_revision()` and
      `ScriptDirectory.from_config(config).get_current_head()`.
    - A revision not in `walk_revisions()` raises `DatabaseVersionError`. The head returns `False`.
    - Otherwise run `BEGIN IMMEDIATE` and read the revision again. If it is still behind, set
      `config.attributes["connection"] = connection` and run `command.upgrade(config, "head")`, then commit. Roll back in
      `finally`.
  - `env.py` configures the context with that connection and `target_metadata=UserBase.metadata`, then runs
    `begin_transaction()` and `run_migrations()`.
  - The baseline:
    - `revision = "0001"` and `down_revision = None`.
    - `op.create_table` for each table, with `sqlite_strict=True` and `sqlite_with_rowid=False`.
    - `op.bulk_insert` adds the five statuses, which the migration keeps as its own literal copy.

- [ ] Run the same command again; the tests pass. Then run `uv run pytest tests/steam_manager/db`.

- [ ] Commit `feat(db): keep tracking statuses and custom lists in tables of their own`.

### Task 2: Open a profile with its user tables

**Files:**

- Modify `src/steam_manager/profiles.py` (`open_profile`).
- Modify `src/steam_manager/cli/__init__.py` (`main` and `ask_secret`).
- Tests: `tests/steam_manager/test_profiles.py` and `tests/steam_manager/cli/test___init__.py`.

**Interfaces:** `open_profile(folder: Path, *, rebuild_all: bool = False, skip_load: bool = False)`. The order is
`upgrade_user_tables`, then `ensure_steam_schema`, then the load, then `create_views`. The load is skipped (giving
`LoadReport()`) only when `skip_load` is set and `ensure_steam_schema` returned `False`.
`check_foreign_keys(connection, tables: Iterable[str] | None = None)`: the load passes `SteamBase.metadata.tables`,
and `db check` passes nothing, so it still checks every table.

Also modify `src/steam_manager/loader/write.py` (`check_foreign_keys`) and `src/steam_manager/loader/__init__.py`
(its call at about line 481). That file holds `_held`, so part 2's minor is fixed in the same pass: `holders`
becomes `Mapping[str, AbstractSet[int]]`.

The test engines that will query a report must have the user tables. Call `upgrade_user_tables(engine)`, not
`UserBase.metadata.create_all`, which would leave out the five statuses that a sample's `tracked_app` row needs:

- `tests/steam_manager/loader/conftest.py:41`, the `engine` fixture, for `loader/test___init__.py:1188-1194`;

- `tests/steam_manager/db/reports/_parity.py:110`;

- `tests/steam_manager/db/reports/test___init__.py:67` and `:83`;

- `tests/steam_manager/db/reports/test_games.py:208-220`.

- [ ] **Failing tests:**

  - `test_opening_a_profile_from_before_the_user_tables_adds_them`:
    - Build the database the way the last release did: `ensure_steam_schema` alone.
    - `open_profile` adds the four tables.
    - `ensure_steam_schema` reported nothing to recreate.
  - `test_a_steam_schema_change_keeps_the_users_own_data`:
    - Add a status and a list membership.
    - Age `steam_schema`, as `_age` does in `test_steam_schema.py`.
    - Reopen. The Steam tables were recreated and the user's rows are intact.
  - `test_a_rebuild_keeps_the_users_own_data`: the same check with `rebuild_all=True`.
  - `test_opening_without_loading_leaves_the_archive_for_later`:
    - Archive one answer, then open with `skip_load=True`.
    - The report is empty, and the `app` row is missing.
    - The next open loads it.
  - `test_opening_without_loading_still_loads_recreated_tables`: age `steam_schema`, then open with `skip_load=True`.
    The `app` rows are back.
  - `loader/test___init__.py::test_a_broken_user_reference_doesnt_stop_a_load`:
    - With foreign keys off, give a `tracked_app` row a status that doesn't exist.
    - A load commits.
    - `db check` still reports `tracked_app`.
  - `cli/test___init__.py::test_main_reports_a_database_from_a_newer_release`:
    - The profile's `alembic_version` is `9999`, and its `steam_schema` is aged too.
    - `export app` prints one `error:` line naming 9999 and exits 1.
    - The Steam tables weren't recreated: an `app` row is still there.
  - `cli/test___init__.py::test_end_of_input_at_a_hidden_prompt_is_an_empty_answer` (part 2's minor):
    - `getpass` raises `EOFError`, and `ask_secret` returns `""`.
    - `signin --token` then ends with its empty-answer error, not a traceback.

- [ ] Run them and see them fail.

- [ ] **Implement:**

  - In `open_profile`, call `upgrade_user_tables` first and add `skip_load`.
  - Limit the load's foreign key check, and retype `_held`.
  - In `main`, catch `DatabaseVersionError` with `ArchiveVersionError`.
  - In `ask_secret`, return `""` on `EOFError`.

- [ ] Run `uv run pytest tests/steam_manager/test_profiles.py tests/steam_manager/cli tests/steam_manager/loader`; they pass.

- [ ] Commit `feat(profiles): add the user tables when a profile opens`. It includes the foreign key check, since
  without it a user row would stop the load.

- [ ] Commit `fix(cli): read end of input at a hidden prompt as no answer`. It is a separate commit, since the
  change is unrelated.

### Task 3: The reports show the tracking status and the custom lists, and `v_tracked`

**Files:**

- Modify `src/steam_manager/db/reports/store_columns.py`, `games.py`, `followed.py`, `wishlist.py`, `library.py`,
  `ignored.py` and `reports/__init__.py`.
- Create `src/steam_manager/db/reports/tracked.py`.
- Tests: `tests/steam_manager/db/reports/test_store_columns.py`, `test_games.py`, `test_tracked.py` and
  `test___init__.py`. Task 2 already gave their engines the user tables.
- The exact column lists at `test_followed.py:16`, `test_ignored.py:27`, `test_library.py:54`, `test_wishlist.py:49` and
  `test_games.py:144` gain the new columns. Add `TRACKING_COLUMNS` to `_samples.py`, next to `AUGMENTED_COLUMNS`.
  In `test_games.py`, the three columns take the place of the notebook's `status`, and `ACCOUNT_COLUMNS` becomes
  `("on_notion",)`.

**Interfaces:**

- `tracking_columns(appid: SQLColumnExpression[int]) -> dict[str, SQLColumnExpression[Any]]` builds scalar subqueries
  keyed on *appid*, so no report gains a row. `custom_lists` is
  `json_rows(func.json_quote(CustomListApp.custom_list), CustomListApp.custom_list, …)`, as `wishlist.py:98` quotes
  names. `json_rows` wraps each item in `json()`, and a bare name isn't JSON.

- `Store.report(columns, item, appid, home_country)` takes the list's alias or subquery and its appid column. It
  joins `listed` with an outer join, which gives the same rows for Steam's lists: their foreign key guarantees
  the app. `Store.listed`'s docstring stops saying the app always exists. It ends with `augmented_columns()`, then `tracking_columns(appid)`.

- `catalog_report(item, appid, home_country, after_name)`.

- `tracked(home_country: str) -> Report` is `catalog_report` over
  `union(select(TrackedApp.appid), select(CustomListApp.appid)).subquery("w")`, with
  `after_name=tracking_columns(w.c.appid)`. The merge keeps those three columns after `name`.

- `reports()` gains `"v_tracked"`.

- [ ] **Failing tests:**

  - `test_account_reports_show_the_tracking_status_and_lists_last`, parametrized over `v_wishlist`, `v_owned`,
    `v_followed` and `v_ignored`:
    - The listed app has status `playing`, dated `2026-12-08`, in lists `Co-op` and `Backlog picks`.
    - The last three columns are `("playing", "2026-12-08", '["Backlog picks","Co-op"]')`.
    - An app with neither shows `(None, None, None)`.
  - `test_games_shows_the_tracking_status_after_followed`: column order and values, as above.
  - `test_tracked_lists_every_app_with_a_status_or_in_a_list`:
    - An app with only a status, one only in a list, and one with both each appear once.
    - An untracked app doesn't appear.
  - `test_an_app_no_sync_fetched_shows_in_tracked_with_blanks`: appid 999 has no `app` row, a status and a list. It
    shows with its status and lists, and its `name` is `None`.
  - The existing tests in `test___init__.py` cover the new view: `test_every_report_becomes_a_view` and
    `test_every_view_column_declares_a_type`. Each new column declares TEXT.

- [ ] Run `uv run pytest tests/steam_manager/db/reports` and see the new tests fail.

- [ ] Implement. Update `ACCOUNT_COLUMNS`' docstring: Notion's flag is the only notebook column left out, and the
  tracking status is now `tracking_status`.

- [ ] Run it again; everything passes.

- [ ] Commit `feat(reports): show the tracking status and custom lists, and v_tracked`.

### Task 4: The sync fetches the tracked and listed apps

**Files:** modify `src/steam_manager/sync.py` (`_ACCOUNT`). Test: `tests/steam_manager/test_sync.py`.

- [ ] **Failing test** `test_an_app_with_a_tracking_status_or_in_a_list_is_an_account_app`. Model it on
  `test_account_apps_and_their_references_get_full_entries`:
  - App 620 has only a status, and app 440 is only in a list.
  - `sync apps` fetches a full entry for both, and the DLC that app 620's full entry names.
  - The reviews step asks for both apps' histograms.
  - The augmented step, on a profile that opted in, asks about both.
  - `_ACCOUNT` also feeds current players and exact review totals. No existing sync test has user rows, so none
    changes.
- [ ] Run it; it fails.
- [ ] Add `select(TrackedApp.appid)` and `select(CustomListApp.appid)` to `_ACCOUNT`.
- [ ] Run it again; it passes.
- [ ] Commit `feat(sync): fetch the apps the user tracks or lists`.

### Task 5: Docs for pull request A, then the pull request

- [ ] **Spec:**
  - The database section:
    - Name the four tables.
    - The baseline in `steam_manager/db/migrations` runs at every open before the load. A current file is only
      read, and a newer revision is an error.
    - No user table references a Steam table.
    - A rebuild never touches the user tables.
  - *Reports:* the three columns, where they go, and `v_tracked`. Record `tracking_status` as the exception to the
    notebook's `status`.
  - *The account:* the default statuses, and the date as the local date.
  - The sync's account apps.
  - Date every change 2026-12-08 and name it the owner's decision or a builder's call, as listed under *Context*.
- [ ] **Usage docs:**
  - `docs/usage/reports.md`: the three columns and `v_tracked`.
  - `docs/usage/sync.md`:
    - Tracked and listed apps are account apps.
    - Fix part 2's minor: the list of apps that get full entries names the DLC that an account DLC requires.
    - `rebuild` keeps the user's own data.
  - `docs/usage/profiles.md:22`: `rebuild` refills everything except the tracking statuses and custom lists,
    which only the database holds.
  - `docs/usage/profiles.md:137-143`, `sync.md:24-41` and the spec (about lines 494-495 and 998-1003): a profile
    that opted in tells Augmented Steam the appids of the apps it tracks or lists, as it does for the other
    account apps.
  - `CONTRIBUTING.md` and `docs/development/contributing.md`: a change to a user table needs a revision written
    by hand in `db/migrations/versions/`, and `test_the_migrations_build_the_declared_tables` fails until it
    matches.
- [ ] **CHANGELOG** *Added*: the tables, the report columns, `v_tracked`, and that the sync fetches tracked and listed
  apps (and asks Augmented Steam about them when the profile opted in). *Fixed*: end of input at a hidden prompt.
- [ ] **Verify:**
  - `just check` and `just docs` pass, and the API pages hold no `migrations` page.
  - `uv build --wheel` produces a wheel, and `python -m zipfile -l dist/*.whl` lists `db/migrations/env.py` and
    `db/migrations/versions/v0001_baseline.py`.
  - `git diff main...HEAD | wc -c` is under 150,000.
- [ ] **Pull request A** (not a draft). Then one fresh reviewer, the regrade and its fixes, and a merge on green CI.

## Pull request B: the commands and the import

Branch `feat/tracking-commands` from `main` once A is merged.

### Task 6: Name an app by appid or store URL

**Files:** modify `src/steam_manager/steam/store.py`. Test: `tests/steam_manager/steam/test_store.py`.

**Interfaces:** `appid_from(text: str) -> int` raises `ValueError`. It reads stripped digits (1 to 2³²−1) or
`[http[s]://]store.steampowered.com/[agecheck/]app/<digits>[/…][?…][#…]`.

- [ ] **Failing tests:**
  - `test_an_app_is_named_by_appid_or_store_url`, parametrized over `"620"`, `" 620 "`,
    `"https://store.steampowered.com/app/620/Portal_2/"`, `"http://store.steampowered.com/app/620"`,
    `"store.steampowered.com/app/620/?snr=1_7"` and `"https://store.steampowered.com/agecheck/app/620/"`. Each gives 620.
  - `test_anything_else_is_refused`, over `"0"`, `"-5"`, `"4294967296"`, `"portal"`,
    `"https://steamcommunity.com/app/620"` and `"https://store.steampowered.com/sub/123"`.
    - The message is `<shown!r> isn't an appid or a store URL such as https://store.steampowered.com/app/620/`.
    - *shown* drops any query string or fragment, as `ProfileNotFoundError` does.
- [ ] Run them and see them fail. Implement. Run them again and see them pass.
- [ ] Commit `feat(steam): read an app from its appid or store URL`.

### Task 7: Tracking statuses

**Files:**

- Create `src/steam_manager/organize/__init__.py`. Its `__all__` lists the submodules.
- Create `organize/common.py` and `organize/statuses.py`.
- Tests: `tests/steam_manager/organize/__init__.py`. Without it, its `test_common.py` and
  `tests/steam_manager/cli/test_common.py` collide in pytest. Also `tests/steam_manager/organize/conftest.py`, with an `engine` fixture: `open_database`, then
  `ensure_steam_schema`, then `upgrade_user_tables`. Also `test_common.py` and `test_statuses.py`.

**Interfaces (produces):**

- `common`:

  - `clean_name(text: str, what: str) -> str` strips the name. An empty one raises `ValueError(f"a {what} needs a name")`.
  - `unknown_apps(engine: Engine, appids: Iterable[int]) -> list[int]` returns, sorted, the appids with no `app`
    row.

- `statuses`:

  - `StatusError(ValueError)`.
  - `Tracked(NamedTuple)`: `appid: int`, `name: str | None`, `status: str` and `changed: str`.
  - `listed(engine) -> list[tuple[str, int]]` gives each status and the number of apps holding it, by position.
  - `add(engine, name) -> str`, `rename(engine, name, new) -> str` and
    `remove(engine, name, *, to: str | None, today: date) -> int`. `remove` returns the number of apps moved.
  - `give(engine, status, appids: Iterable[int], today: date) -> tuple[int, int]` returns the apps changed and the
    apps that already had the status.
  - `clear(engine, appids) -> int`.
  - `tracked(engine, status: str | None = None) -> list[Tracked]` is ordered by the status's position, then appid.

- Messages:

  - An unknown status: `no status "<name>"; the statuses are: backlog, playing, …`, or `there are no statuses: add one with steam-manager tracking add-status`.
  - A taken name: `there is already a status "<name>"`.
  - Removing a status that apps hold: `<n> apps have the status "<name>": move them with --to <status>`.
  - `--to` naming the same status: `--to names the status being removed`.

- [ ] **Failing tests**, one per behaviour, in `test_statuses.py`:

  - `give` dates its changes with *today*. A status an app already has keeps its date and counts as unchanged.
  - An unknown status gives the message above.
  - `add` strips the name and puts the status last. An empty name and a taken name are refused.
  - `rename` carries the apps along.
  - `remove` refuses a status apps hold, unless `to` moves them, which dates them today. It removes an empty
    status.
  - `clear` counts only the apps that had a status.
  - `tracked` gives a missing `app` row a `None` name, and follows the position order.
  - In `test_common.py`: `clean_name` and `unknown_apps`.

- [ ] Run them and see them fail. Implement each operation as one transaction that starts with
  `BEGIN IMMEDIATE`, before any read (see *Builder's calls*). Run them again.

- [ ] Commit `feat(organize): give apps a tracking status`.

### Task 8: Custom lists

**Files:** create `src/steam_manager/organize/custom_lists.py`. Test: `tests/steam_manager/organize/test_custom_lists.py`.

**Interfaces:**

- `ListError(ValueError)`.

- `listed(engine) -> list[tuple[str, int]]` gives each list and its number of apps, by name.

- `create(engine, name) -> str`, `delete(engine, name) -> int` (the apps the list held) and
  `rename(engine, name, new) -> str`.

- `add(engine, name, appids) -> int` and `remove(engine, name, appids) -> int`. Each counts only the apps it changed.

- `members(engine, name) -> list[tuple[int, str | None]]` is ordered by appid.

- Messages:

  - An unknown list: `no list "<name>"; the lists are: …`, or `there are no lists yet: create one with steam-manager lists create`.
  - A taken name: `there is already a list "<name>"`.

- [ ] **Failing tests**, one per behaviour:

  - Create, rename (the apps follow) and delete (the apps go, and the count is returned).
  - `add` and `remove` count only the changes.
  - An unknown list and a taken name are refused.
  - `members` gives a missing `app` row a `None` name.
  - An empty list stays.

- [ ] Run them and see them fail. Implement. Run them again.

- [ ] Commit `feat(organize): keep custom lists`.

### Task 9: The CSV import

**Files:** modify `organize/common.py`, `organize/statuses.py` and `organize/custom_lists.py`, and their tests.
The fixtures are written by the tests, never recorded from Steam.

**Interfaces:**

- `common`:
  - `ImportFileError(ValueError)`.
  - `read_csv(path: Path, columns: Sequence[str]) -> list[tuple[int, tuple[str, ...]]]` gives each data row's line
    number and its cells for *columns*, in that order.
  - `Changes` is a frozen dataclass: `added: int`, `changed: int`, `removed: int` and
    `created: tuple[str, ...]`.
- `statuses`:
  - `read_import(path) -> dict[int, str]` reads the columns `appid` and `tracking_status`.
  - `changes(engine, wanted: Mapping[int, str]) -> Changes`.
  - `replace(engine, wanted, today: date) -> Changes`.
- `custom_lists`:
  - `read_import(path) -> dict[str, frozenset[int]]` reads `appid` and either `custom_list` (one list per row) or,
    when that column is missing, `custom_lists` (a JSON array of names per row, as `v_tracked` has it; blank
    means none). A cell that isn't such an array is a bad row.
  - `changes(engine, wanted) -> Changes`, where `changed` is always 0.
  - `replace(engine, wanted) -> Changes`.

**Rules:**

- **The file:**

  - The first line is a header, and columns are found by name. Other columns are ignored, so an export of
    `v_tracked`, `tracked_app` or `custom_list_app` imports as it is.
  - The separator is sniffed from the header line among `,`, `;` and a tab (`csv.Sniffer`).
  - The text is UTF-8, with or without a BOM (`utf-8-sig`).
  - An appid cell is read as `appid_from` reads one.

- **The rows:**

  - An empty `tracking_status` means no status, and an empty `custom_list` skips the row.
  - One appid given two different statuses is an error. A repeated membership counts once.

- **Errors:**

  - A file that can't be opened, isn't UTF-8 (`<path> isn't UTF-8 text: save it as CSV UTF-8`) or lacks a column
    (`<path> has no column <name>; it needs <columns>`) raises `ImportFileError`.
  - Bad rows are collected and reported together, as `line <n>: <why>`: the first ten, then `and <k> more`.

- **Replacing:**

  - The file becomes the whole set, in one transaction.
  - Statuses and lists that the file names but the database lacks are created, statuses in order of first
    appearance.
  - Lists the file doesn't name are kept, emptied.
  - Unchanged statuses keep their date, and added or changed ones take *today*.

- [ ] **Failing tests:**

  - `test_an_excel_csv_imports`: a BOM, `;`, CRLF and extra columns.
  - `test_a_file_that_isnt_utf8_is_refused`: cp1252 bytes, such as `é`.
  - `test_a_missing_column_is_named`.
  - `test_bad_rows_are_named_by_line_and_nothing_changes`: a bad appid on line 3, and conflicting statuses on lines 4
    and 7.
  - `test_changes_counts_what_a_replacement_would_do`: added, changed, cleared, and the statuses created.
  - `test_replacing_keeps_the_dates_of_unchanged_statuses`.
  - The lists' equivalents: `test_replacing_lists_creates_new_ones_and_empties_the_rest` and a repeated membership.
  - `test_a_tracked_export_imports_both`: one export of `v_tracked` gives `statuses.read_import` the statuses and
    `custom_lists.read_import` the memberships, through its `custom_lists` column.

- [ ] Run them and see them fail. Implement. Run them again.

- [ ] Commit `feat(organize): import tracking statuses and custom lists from CSV`.

### Task 10: The `tracking` and `lists` commands

**Files:**

- Create `src/steam_manager/cli/tracking.py` and `src/steam_manager/cli/lists.py`. Each has a `register(app, context)`.
- Modify `cli/common.py` (add `confirm`), `cli/__init__.py` (register both groups and list them in `__all__`)
  and `cli/profile.py`.
- Tests: `tests/steam_manager/cli/test_tracking.py`, `test_lists.py`, `test_common.py` and `test_profile.py`.

**Commands** (each takes `--profile`; `<app>` is anything `appid_from` reads):

```text
steam-manager tracking set <status> <app>...          # give apps a tracking status
steam-manager tracking clear <app>...                 # take it away
steam-manager tracking show [<status>]                # appid, status, date and name, by status
steam-manager tracking import <file> [--yes]          # replace every app's status with a CSV's
steam-manager tracking statuses                       # the statuses in order, with how many apps hold each
steam-manager tracking add-status <name>
steam-manager tracking rename-status <name> <new>
steam-manager tracking remove-status <name> [--to <status>]
steam-manager lists create <name> | delete <name> [--yes] | rename <name> <new>
steam-manager lists add <list> <app>... | remove <list> <app>...
steam-manager lists show [<list>]                     # the lists with their sizes, or a list's apps
steam-manager lists import <file> [--yes]             # replace every list's apps with a CSV's
```

**Interfaces:** `confirm(question: str) -> bool` asks at a terminal. Only `y` or `yes` (any case) is a yes, and end of
input is a no. The caller checks `sys.stdin.isatty()` first and refuses without `--yes`. `profile remove` uses
`confirm` too, and its tests pass unchanged.

**Behaviour:**

- Every command opens with `open_profile(folder, skip_load=True)`.

- *today* is `context.now().astimezone().date()`.

- `StatusError`, `ListError`, `ImportFileError` and `appid_from`'s `ValueError` end the command with `fail(str(error))`,
  code 1. A bad `<app>` is found before anything is written.

- `tracking set` and `lists add` end with
  `Not in the database yet; the next sync fetches them: <appids>` when `unknown_apps` finds any.

- **Imports:**

  - An import first prints its `Changes`, then asks `Replace the tracking statuses? [y/N] ` or
    `Replace the custom lists' apps? [y/N] `.
  - When the file would change nothing, it prints `Nothing to change.` and exits 0.
  - Without a terminal and without `--yes`:
    `importing replaces every tracking status (or every list's apps); confirm with --yes`.
  - A no prints `Kept the tracking statuses.` (or `Kept the custom lists.`) and exits 0.

- **`lists delete`** asks `Delete the list <name> and its <n> apps? [y/N] ` only when the list holds apps. Without a
  terminal: `deleting <name> takes its <n> apps out of it; confirm with --yes`.

- **`profile remove`** asks `Remove <folder>, its archive, its database and its tracking statuses and custom lists? [y/N] `.
  Without a terminal:
  `removing <folder> deletes its archive, which takes hours to fetch again, and its tracking statuses and custom lists; confirm with --yes`.

- `import` is a Python keyword. The methods are `import_`, registered with `name="import"`, as `list_` is at
  `cli/profile.py:210`.

- Other success lines are the builder's to word, in the glossary's terms. One line each.

- [ ] **Failing tests**, a few per command, through the `run` fixture, with `capsys` and a `Terminal` stdin for the
  questions. The `run` fixture's `NOW` is 12:00 UTC, so the expected date is `NOW.astimezone().date()`, whatever
  the machine's time zone:

  - `set` with a store URL.
  - The unknown-app note.
  - An unknown status: code 1, and nothing written.
  - `remove-status`, refused and then with `--to`.
  - An import answered no, then yes, then refused without a terminal.
  - `lists delete` on an empty list doesn't ask.
  - `show` with a not-yet-fetched app.
  - `confirm` in `test_common.py`.
  - `profile remove`'s new question.

- [ ] Run them and see them fail. Implement. Run `uv run pytest tests/steam_manager/cli`.

- [ ] Commit `feat(cli): set tracking statuses and custom lists`.

### Task 11: Docs for pull request B, the roadmap, then the pull request

- [ ] **Spec:**
  - The *Commands* block gains both groups.
  - A builder's-calls entry for part 3's commands covers the imports, the questions, the date, exact names,
    `skip_load` and the 5 s wait.
  - `profile remove`'s question.
- [ ] **Usage docs:**
  - A new `docs/usage/tracking.md`, *Tracking statuses and custom lists*, goes in `docs/index.md`'s toctree after
    `usage/sync`. It covers:
    - the statuses and their defaults;
    - the lists;
    - naming apps;
    - the round trip: `export v_tracked`, edit the statuses and the `custom_lists` arrays, then `tracking import`
      and `lists import` from that one file (`tracked_app` and `custom_list_app` export as they import, too);
    - that an import dates what it changes today;
    - backing up the user's own data with `export`;
    - that `rebuild` keeps it and `profile remove` deletes it.
  - `docs/usage/profiles.md`: `profile remove` deletes them too.
- [ ] **CHANGELOG** *Added*: the commands and the import.
- [ ] **Roadmap** (`docs/superpowers/plans/README.md`):
  - Part 3's row gets both pull requests.
  - Record the owner's decisions of 2026-12-08.
  - Owed items:
    - Delete the `v_games` tracking status item (done).
    - Delete the busy-timeout item (answered by the 5 s rule).
    - Replace the Alembic item with: "The first migration that alters a user table drops the reports' views
      first, since SQLite refuses a rename while a view names a missing table, and the open writes them again.
      A release that retires a report drops its view by name."
  - Deferred minors:
    - Delete #47's file-naming minor. The database now holds the user's own data, so neither file is one to
      delete, and `db check` names the database's damage.
    - Delete #46's mintty minor. Without a terminal, Python can't hide what is typed, and a prompt on a pipe
      would print into scripted runs.
    - Delete #46's `EOFError` minor (fixed in Task 2), #47's `_held` minor (fixed in Task 2) and #47's `sync.md` minor
      (fixed in Task 5).
    - Carry this stage's new minors.
- [ ] **Verify:** `just check` and `just docs` pass, and the diff is under 150,000 characters.
- [ ] **Pull request B** (not a draft), the reviewer, the regrade and its fixes, then a merge on green CI.
- [ ] Report every ruling and every deferred minor to the owner. Delete the ledger.

## Verification

- **Pull request A:**
  - `just check` and `just docs` pass.
  - The wheel holds the migrations.
  - On a copy of the owner's real profile, in a scratch `STEAM_MANAGER_HOME` and once no sync runs:
    - `steam-manager export tracking_status` lists the five statuses.
    - The Steam tables weren't rebuilt: the first command prints no long load.
    - `db check` passes.
- **Pull request B**, in that scratch home:
  - `tracking set playing https://store.steampowered.com/app/620/Portal_2/`, then `tracking show`.
  - `lists create Co-op`, then `lists add Co-op 620 440`.
  - `export v_tracked --output t.csv`. Open it in Excel, change one status, save it as CSV, then
    `tracking import t.csv`. The question counts one change.
  - `rebuild` keeps all of it.
  - A `sync apps` fetches a tracked app that the catalog didn't hold.
