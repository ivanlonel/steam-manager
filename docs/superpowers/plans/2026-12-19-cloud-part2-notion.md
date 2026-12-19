# Cloud Copies, Part 2: the Engine, the Export Record, the "cloud" Commands and Notion, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a user keeps their tracking statuses and custom lists in a Notion database that a preset of `v_games` drives: they
export to it after a preview, edit it anywhere, and import the edits after a preview.

**Architecture:** a new package `src/steam_manager/cloud/`. Pure functions compare what the profile wants with what the cloud
holds and with the export record, and give a plan that prints its own preview. Applying a plan goes through one class,
`Notion`, which is the adapter. The CLI calls `actions/cloud.py`, which part 4's browser will call too.

**Tech stack:** nothing new: httpx2 through `Transport`, Pydantic, SQLAlchemy, Alembic, keyring, cyclopts.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Cloud copies* (normative), *Presets*, *Transport*.
**Roadmap:** `docs/superpowers/plans/README.md`, *Cloud copies* and *Deferred minors*.
**This file** is committed as `docs/superpowers/plans/2026-12-19-cloud-part2-notion.md` with Task 3.

## Context

Part 1 (#111) checked the design live and left the building to this part. The owner answered two questions on 2026-12-19:

1. **Both kinds of Notion token are accepted, and the preview warns.** Notion limits the blocks of Free workspaces: 1,000 for
   life with two or more members, 5,000 for a one-person workspace created since 2026-11-23. Each row is a block, and
   deleting gives none back. A personal access token isn't subject to the limit; an integration's token is. Each preview that
   adds rows says so.
1. **The 10,000-result cap rests on Notion's docs**, not on a live check. The spec will say that.

Other facts from Notion's docs (read 2026-12-19) that shape the code:

- A write can be saved and still answer 500–504. Only 429 and 529 are safe to send again when creating a page.
- `2026-12-01` is a newer API version whose queries return only titles by default. We stay on `2026-03-11`, which the spike checked.
- Limits: 2,000 characters per text object, 100 values per multi-select, 1,000 options per schema request, a schema of about 50 KB.

### Builder's calls (say so if you disagree with one)

- **Three pull requests**, each with one fresh Opus reviewer before its merge: A, the deferred minors; B, the token and the
  export; C, the import. One would pass 150,000 diff characters.
- **No `Adapter` protocol yet.** `CLAUDE.md` forbids an abstraction with one implementation. The engine uses only the public
  methods of `Notion`; part 3 extracts the protocol when Sheets is the second.
- **A row Notion refuses doesn't stop the run; ten in a row do**, as in Steam writes. The block limit and a refused token stop it at once.
- **Options and columns are dropped last, and only when every row was written.** Dropping an option clears it from the rows that
  still hold it, and the next import would read that as your edit.
- **Order of writes: removals, changes, additions.** A run cut off then never holds more than 10,000 rows.
- **The preview's plan is what runs.** The cloud isn't read again after you answer. Only changed cells are sent, so an edit made
  meanwhile in a cell that doesn't change survives and the next import finds it.
- **Previews name the first ten** of each kind and count the rest, as Steam writes do.
- **An import updates the export record too.** Otherwise a list you removed here after an import would come back at the next one.
- **A row added in the cloud only adds**: it never clears a status or takes an app out of a list.
- **The store link's column is `store_page`**: no `v_games` column has that name.
- **A preset that names no columns sends the grid's default ones**, not all 281.
- **Other columns go as the report has them**: `publishers` stays JSON text, as in an export file.
- **A comma in a source's name** (a tag, a wishlist category) becomes a semicolon, since Notion refuses it. None has one today.

## Global Constraints

- "**Secrets never leak.** No token, key or cookie, and no query string of a URL this application requests, in a log line, an
  exception message, an export or the repository." The Notion token is read unseen and never an argument.
- Test first: every production change has a test seen failing. Mirrored test files; 90% branch coverage.
- "Columns the user adds in the cloud are never read and never overwritten. A managed column renamed or retyped stops the run,
  which names the differences."
- "A copy of more than 10,000 apps is refused in Notion." Multi-selects are "cut to Notion's 100 values in a row, the cut
  counted in the summary".
- "Neither platform is a source: what the cloud answers is never archived, and what no model reads is ignored."
- Nothing is automatic, and nothing is a step of `sync`.
- Docstrings, typing, suppressions and `__all__` as `CLAUDE.md` says. English only. Commits are Conventional Commits with a body that says why.
- Live checks write no tag to Steam, never sign the profile in or out, and never print the token.
- Work in the main checkout while no sync runs; otherwise in a worktree, as `CLAUDE.md` says.

## Review Focus

1. **The database is in Notion's trash, deleted, or no longer shared.** The run stops before writing anything and says which; the settings keep the copy. (Task 8)
1. **The preset gains a column whose name the user already gave one of their own.** The export refuses and names it, rather than write over it. (Task 9)
1. **An export is cut off, or one row is refused.** No option or column is dropped, so no row loses a status, and the next export finishes the work. (Task 9)
1. **The preset's filter keeps no app.** The preview says that this empties the copy. (Task 9)
1. **The user pastes a link to a database view or a shared page** (`?v=…`, `?pvs=4`, `#…`). The id comes from the path, and no message shows the query string. (Task 8)

## File Structure

| File                                                                      | Holds                                                                                         |
| ------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `src/steam_manager/cloud/model.py`                                        | `Platform`, `CloudCopy`, cell kinds, rows, names, `CloudError`; imports nothing of `profiles` |
| `src/steam_manager/cloud/wanted.py`                                       | What a copy should hold, read from the profile                                                |
| `src/steam_manager/cloud/record.py`                                       | The export record's reads and writes                                                          |
| `src/steam_manager/cloud/notion.py`                                       | The adapter: Notion's requests, models, cell formats and refusals                             |
| `src/steam_manager/cloud/exporting.py`, `importing.py`                    | Planning, previewing and applying each direction                                              |
| `src/steam_manager/actions/cloud.py`                                      | Add, list, remove, preview and run, printing nothing                                          |
| `src/steam_manager/cli/cloud.py`, `cli/notion.py`                         | The commands, modelled on `cli/writes.py` and `cli/itad.py`                                   |
| `src/steam_manager/db/migrations/versions/v0006_cloud_export.py`          | The record's three tables                                                                     |
| `docs/usage/cloud.md`, `docs/adr/0005-cloud-platforms-are-not-sources.md` | The guide and the decision                                                                    |

Each module gets `tests/steam_manager/…/test_<module>.py`. `tests/steam_manager/cloud/_notion.py` holds `FakeNotion`, an
in-memory Notion behind `fake_transport`: pages, data sources, options, paging, and a switch to refuse or cut off the nth write.

______________________________________________________________________

## Pull request A: the deferred minors (branch `cloud-minors`)

### Task 1: Preset columns and counts

**Files:** Modify `src/steam_manager/presets.py`, `export.py`, `browse/grid.py`, `browse/chart.py`, `web/presets.py`, `profiles.py`, `cli/writes.py` and their tests.

**Interfaces, produced:**

- `presets.match_columns(asked: Sequence[str], columns: Iterable[str]) -> list[str | None]`: each asked name as the table spells it, or `None`. It folds ASCII only (`name.encode().lower()`), as SQLite does.

- `presets.find_preset(presets, name, *, report: str, what: str = "preset")`.

- `browse.grid.count_rows(connection: Connection, name: str, where: str) -> int`: today's `_count`, public, building its own `SELECT 1 FROM`.

- [ ] **Step 1: Write the failing tests.**

  - `test_match_columns_folds_ascii_alone`: `match_columns(["APPID", "É"], ["appid", "é"]) == ["appid", None]`.
  - `test_a_grid_shows_a_presets_columns_in_any_case`: a preset with `("APPID", "Name", "appid")` shows `["appid", "name"]` and gives no notice.
  - `test_rank_refuses_a_missing_preset_as_a_ranking`: stderr has `v_wishlist has no ranking 'Nope' `.
  - `test_a_built_ins_name_is_refused_in_its_own_spelling`: settings with a user preset `owned` name `Owned` in the error.
  - `test_a_charts_counts_read_no_column`: count statements of `read_chart` on `v_games` hold `SELECT 1` and no `SELECT *`.

- [ ] **Step 2: Run them.** `uv run pytest tests/steam_manager/test_presets.py tests/steam_manager/browse tests/steam_manager/web/test_presets.py tests/steam_manager/cli/test_writes.py` → the five fail.

- [ ] **Step 3: Implement.** `preset_columns`, `shown_columns` and `_notice` all use `match_columns`; both counts in `chart.py` use `count_rows`.

- [ ] **Step 4: Run them again** → pass. **Step 5: Commit** `fix(presets): match columns in any case everywhere`.

### Task 2: The browser's minors

**Files:** Modify `src/steam_manager/web/app.py`, `web/charts.py`, `web/presets.py`, `web/static/app.js`; tests `web/test_app.py`, `test_charts.py`, `test_presets.py`, `conftest.py`.

- [ ] **Step 1: Write the failing tests.**
  - `test_the_grid_and_chart_pages_are_not_stored`: both answer `cache-control: no-store`.
  - `test_a_ranking_preset_is_kept_for_the_wishlist_alone`: saving one under `v_games` answers 400 and leaves the settings as they were.
  - Pins, which pass at once: a chart preset whose filter differs only in CR LF opens unchanged; *Save as* is hidden on a refused and on an undone ranking.
  - Move `grid_config` from `test_app.py` to `conftest.py`.
- [ ] **Step 2: Run** `uv run pytest tests/steam_manager/web` → the first two fail.
- [ ] **Step 3: Implement.** In `keepColumns`, with no preset open, delete `columns` from the address once the profile has kept them, so a reload shows the choice.
- [ ] **Step 4: Run** → pass. Check in Chrome and Firefox, Back and reload included: open `?columns=appid`, hide a column, reload; then save a preset, go Back.
- [ ] **Step 5: Commit** `fix(web): keep a column choice made over an address`.

### Task 3: Views, a category's refusal, the documents

**Files:** Modify `db/reports/__init__.py`, `db/reports/games.py` (the `_LISTED_COLUMNS` note), `steam/writes.py`, `browse/grid.py` (`_TAIL`'s docstring), `docs/usage/reports.md`, the spec, the roadmap, `CHANGELOG.md`; tests beside them.

- [ ] **Step 1: Write the failing tests.**
  - `test_a_retired_view_another_process_dropped_is_no_error`: drop it on a second connection after the names are read; `create_views` ends normally.
  - `test_a_category_refused_without_an_eresult_may_exist`: an answer with no `x-eresult` gives `outright is False`, and the report says that Steam may have created the category.
- [ ] **Step 2: Run** → fail. **Step 3: Implement:** `DROP VIEW IF EXISTS`; `outright` is true only for an `x-eresult` that is present and not `1`.
- [ ] **Step 4: Documents.**
  - Spec: a pointer from milestone 2's report notes to *Presets*; the count is of a grid's rows.
  - Spec: how a release adds a built-in preset. The user's preset of that name must stay readable, so that release renames the user's when it reads the settings.
  - Roadmap: delete presets parts 1 to 4. Deleted unfixed, as only a hand-edited file shows them: the ranking preset with spaces and the chart preset missing a field.
  - Roadmap: add **Cloud copies, part 1** with the one minor still open, `_tag_batch`'s `Protocol`. The grid's matching, ASCII folding, the built-in's spelling and the new built-ins are fixed here. The Parquet test is dropped: one code path serves every format.
- [ ] **Step 5:** `just check`, the docs build, commit, pull request, review, merge by rebase on green CI.

______________________________________________________________________

## Pull request B: the token and the export (branch `cloud-notion`)

### Task 4: PATCH, and sending again only what is safe

**Files:** Modify `src/steam_manager/transport.py`, `tests/steam_manager/test_transport.py`.

**Interfaces, produced:** `Transport.post(…, retry: bool | Collection[int] = True)`, where a collection names the only statuses sent again, and `Transport.patch(url: str, *, interval: float, content: str, headers: Mapping[str, str] | None = None, allow: Collection[int] = (), check=None) -> httpx2.Response`, retried as a GET is.

- [ ] **Step 1: Write the failing tests.**
  - `test_a_post_is_sent_again_only_for_the_statuses_named`: `retry={429, 529}`; 529 then 200 sends 2 requests; 503 sends 1 and raises `RequestFailedError` with `status == 503`; a `ReadTimeout` sends 1.
  - `test_patch_sends_its_body_and_is_retried`: 503 then 200 sends 2 `PATCH` requests with the same body.
- [ ] **Step 2: Run** → fail. **Step 3: Implement** in `_send`, beside `retries`. **Step 4: Run** → pass. **Step 5: Commit** `feat(transport): send PATCH, and name what to retry`.

### Task 5: The Notion token

**Files:** Create `cloud/__init__.py`, `cloud/notion.py` (`owner` only), `cli/notion.py`. Modify `credentials.py`, `actions/keys.py`, `actions/profiles.py`, `cli/__init__.py`, `cli/profile.py`, and the test that counts the commands.

**Interfaces, produced:**

- `credentials`: `NOTION_SERVICE = "steam-manager-notion"`, `remember_notion_token(store, steamid, token)`, `recall_notion_token(store, steamid) -> str | None`, `forget_notion_token(store, steamid) -> bool`. The `forget_*` functions share one private helper.

- `actions.keys`: `notion_token_store(context, steamid) -> Credentials`, `async keep_notion_token(context, steamid, token) -> str` (the workspace's name); `actions.profiles.notion_line(store, steamid) -> str`.

- `cloud.notion.Notion(transport: Transport, token: str)` with `async owner() -> str` from `GET /v1/users/me` (`bot.workspace_name`). Every request sends `Notion-Version: 2026-03-11`.

- [ ] **Step 1: Write the failing tests,** after `itad`'s.

  - `keep` stores an accepted token and prints `Kept the Notion token for <steamid>, which reaches the workspace <name>.`; the token is nowhere in the output.
  - A 401 keeps nothing and exits 1 with `Notion refused the token: it is wrong, revoked or expired`.
  - A token with a newline or a non-ASCII character is refused before any request, without being shown.
  - `forget` forgets it; `profile show` has a Notion line; `profile remove` forgets it too.

- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass. **Step 5: Commit** `feat(cli): keep and forget a Notion token`.

### Task 6: Where a copy and its export record are kept

**Files:** Create `cloud/model.py`, `cloud/record.py`, `v0006_cloud_export.py`. Modify `profiles.py`, `db/user_tables.py`, `web/presets.py` (rename), `tests/steam_manager/db/test_user_schema.py` (`USER_TABLES`).

**Interfaces, produced:**

```python
class Platform(StrEnum): NOTION = "notion"
class CloudCopy(BaseModel):  # frozen, extra="forbid"
    platform: Platform; target: str; preset: str
    table: str = ""                  # the data source's id, once created
    columns: tuple[str, ...] = ()    # the managed columns last written
class CellKind(StrEnum): TITLE, NUMBER, FLAG, DATE, LINK, CHOICE, NAMES, TEXT
type Value = str | float | bool | tuple[str, ...] | None
class Column(NamedTuple): name: str; kind: CellKind
class Names(NamedTuple): statuses: tuple[str, ...]; lists: tuple[str, ...]
class Row: appid: int; values: dict[str, Value]; cover: str | None
class HeldRow: key: str; values: dict[str, Value]; cover: str | None
class Held: columns: dict[str, CellKind | None]; names: Names; rows: list[HeldRow]  # None: a type never managed
class CloudError(UserDataError): ...
# profiles.py
Settings.cloud_copies: frozendict[str, CloudCopy]   # left out when empty; names apart in case and spacing
def keep_copy(folder: Path, name: str, copy: CloudCopy | None) -> None   # None removes it; reads the settings again first
# record.py
class Sent(NamedTuple): status: str | None; lists: frozenset[str]
class Record: exported_at: str; apps: dict[int, Sent]; names: Names
def read_record(connection, copy: str) -> Record | None
def start_record(connection, copy: str, names: Names, now: datetime) -> None   # adds names to those it has
def record_apps(connection, copy: str, apps: Mapping[int, Sent]) -> None
def finish_record(connection, copy: str, names: Names, appids: Collection[int]) -> None  # exactly these
def drop_record(connection, copy: str) -> None
```

Tables, STRICT and WITHOUT ROWID: `cloud_export(cloud_copy PK, exported_at)`; `cloud_export_app(cloud_copy, appid, tracking_status NULL, custom_lists)`, the lists a JSON array; `cloud_export_name(cloud_copy, kind, name)`, `kind` being `status` or `list`. The last two point at the first with `ON UPDATE CASCADE ON DELETE CASCADE`, and at nothing else: a status deleted here must stay in the record.

- [ ] **Step 1: Write the failing tests.**
  - Settings without `cloud_copies` read and save unchanged; two copies named `Games` and `games ` are refused.
  - `test_the_migrations_build_the_declared_tables` with the three tables added.
  - `test_a_record_reads_back_as_written`; `test_finishing_drops_what_the_copy_no_longer_holds`; `test_dropping_takes_apps_and_names_along`; `test_a_status_deleted_here_stays_in_the_record`.
  - `test_renaming_a_preset_renames_it_in_the_cloud_copies`, of `v_games` alone. Deleting one leaves the copy as it is.
- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass. **Step 5: Commit** `feat(cloud): keep cloud copies and their export record`.

### Task 7: What a copy should hold

**Files:** Create `cloud/wanted.py`. Modify `browse/app_page.py`: split out `header_url(owner: int, filename: str) -> str`, without the `?t=`.

**Interfaces, produced:**

- `class Wanted: columns: tuple[Column, ...]; names: Names; rows: dict[int, Row]; missing: list[str]`, the rows in the preset's order.
- `read_wanted(engine: Engine, report: Report, preset: GridPreset) -> Wanted`, which runs the preset as `export()` does (`select_text` under `guarded` and `names_alone`, errors through `query_error`).
- `cell_kind(column: GridColumn) -> CellKind`, `ALWAYS: tuple[Column, ...]`, `STORE_PAGE = "store_page"`.

Rules:

- `ALWAYS` is `name` (title), `appid`, `tracking_status` (choice), `tracking_status_changed` (date), `custom_lists` (names), `store_page` (link). The preset's other columns follow, each once.

- Kinds: the grid's NUMBER, FLAG and LIST become NUMBER, FLAG and NAMES (`genres` split on `, `).

- A text column is a LINK when it is `website` or ends in `_url`, except `img_icon_url`, which holds a hash.

- It is a DATE when it ends in `_date`, `_date_added`, `_at`, `_playtime`, `_start`, `_end`, `_ends`, `_changed`, `_updated` or `_cache_time`. Anything else is TEXT.

- Statuses are read in their order, lists by name, unused and empty ones included.

- [ ] **Step 1: Write the failing tests.**

  - `test_every_date_and_link_column_of_v_games_is_known`: the exact two sets of names, so a new report column makes someone look.
  - `test_a_copy_always_holds_its_own_columns`: a preset of `("price", "APPID")` gives `ALWAYS` and then `price`.
  - `test_a_preset_without_columns_sends_the_grids_defaults`; `test_unused_statuses_and_empty_lists_are_wanted`;
    `test_a_tracked_app_no_sync_fetched_is_wanted`, with `name` `None`; `test_rows_follow_the_presets_order`;
    `test_the_cover_is_the_header_image`, of the app `assets_appid` names, when there is one.

- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass. **Step 5: Commit** `feat(cloud): work out what a cloud copy holds`.

### Task 8: Notion's adapter

**Files:** Modify `cloud/notion.py`; create `tests/steam_manager/cloud/_notion.py`.

**Interfaces, produced:**

```python
MOST_ROWS: Final = 10_000; MOST_OPTIONS: Final = 1_000; MOST_NAMES: Final = 100; PER_MINUTE: Final = 180
def notion_id(text: str) -> str                # an id, dashed or not, or a notion.so / notion.com link: the last 32 hex digits of its path
class Found(NamedTuple): target: str; table: str   # table is "" for a page
class RowRefusedError(CloudError): ...             # this row alone
class Notion:
    @staticmethod
    def settle(kind: CellKind, value: Value) -> Value   # the value as it is sent, and as Notion gives it back
    @staticmethod
    def same(kind: CellKind, wanted: Value, held: Value) -> bool   # whether a settled value is already there
    async def find(self, target: str) -> Found
    async def read(self, table: str) -> Held
    async def create(self, page: str, title: str, columns: Sequence[Column], names: Names) -> str   # the table
    async def shape(self, table: str, *, add: Sequence[Column] = (), drop: Sequence[str] = (), names: Names | None = None) -> None
    async def add_row(self, table: str, row: Row, columns: Sequence[Column]) -> None
    async def change_row(self, key: str, values: Mapping[str, Value], columns: Sequence[Column], cover: str | None) -> None
    async def remove_row(self, key: str) -> None        # in_trash: true
```

Rules:

- The eight kinds are `title`, `number`, `checkbox`, `date`, `url`, `select`, `multi_select` and `rich_text`, one to one.

- `settle`: an unknown flag is `False`; an empty text is `None`; names lose their commas to semicolons and are cut to 100; a date-time is in UTC.

- `same`: names compare without case or order, and date-times to the minute, whether or not Notion keeps seconds.

- Text goes in objects of 1,000 characters, which stay under 2,000 UTF-16 units.

- A query asks 100 rows a page, oldest first. `request_status` `incomplete` raises `CloudError`: the database holds more than 10,000 rows.

- Statuses 400, 401, 403, 404 and 409 are answers, read for `code` and `message`. A message is shown printable and cut to 200 characters. 401 says to keep a new token; 403 with `additional_data.block_limit` names the Free plan's block limit. Both stop the run.

- `add_row` is sent again only on 429 and 529. Other requests repeat safely.

- The interval is 0.1 s after each answer: the answers' own time keeps near 180 a minute, and a 429 covers the rest.

- [ ] **Step 1: Write the failing tests.**

  - `test_notion_id_reads_links_and_ids`: parametrized with a page link, `?v=<32 hex>`, `?pvs=4`, `#<32 hex>`, a dashed id, a bare id. A link to another site is refused, and the message holds nothing after `?`.
  - `test_settle_gives_what_notion_gives_back`, parametrized by kind; every value written to `FakeNotion` reads back equal to its settled self.
  - `test_read_follows_the_pages` (250 rows, 3 queries); `test_an_incomplete_query_stops`; `test_the_users_columns_are_not_read`.
  - `test_a_database_in_the_trash_stops` and `test_a_database_not_shared_stops`, each with its own message and no write sent.
  - `test_a_created_row_is_not_sent_twice`: a 503 raises after one request. `test_the_block_limit_says_so`; `test_a_refused_token_says_so`.
  - `test_shape_keeps_the_order_of_the_names`; `test_find_tells_a_page_from_a_database`; a database with two data sources is refused.

- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass. **Step 5: Commit** `feat(cloud): read and write a Notion database`.

### Task 9: Planning and applying an export

**Files:** Create `cloud/exporting.py`.

**Interfaces, produced:**

- `apps_named(row: HeldRow) -> tuple[int, ...]`: the apps its `appid` and `store_page` name, the `appid`'s first, each once (`appid_from` reads both).
- `plan_export(wanted: Wanted, held: Held | None, *, managed: Sequence[str], record: Record | None, known: Collection[int]) -> ExportPlan`; `held` is `None` before the first export.
- `ExportPlan` with `adding: list[Row]`, `changing`, `removing`, `unchanged: int`, `cut: int` (values past the 100 a row takes), `nothing: bool`, `lines() -> list[str]`.
- `async apply_export(opened: OpenProfile, notion: Notion, name: str, plan: ExportPlan, *, now: Callable[[], datetime], progress: Progress) -> ExportReport` with `complete: bool` and `lines()`.

Refusals, before anything is written: a status or list name with a comma; two that differ only in case; over 1,000 of either; over 10,000 apps; a managed column missing or of another type; a column to add that the user already has.

Applying, in order:

1. Create the database, and save its id and columns at once; or add the missing columns and put the options in order, those to drop last.
1. Start the record with the names, and record the rows that stay as they are.
1. Remove, change and add rows, recording each once Notion took it, its lists as they were sent: a list cut at 100 isn't one you removed.
1. Only when every row was written: drop the options and columns no longer wanted, save the columns, finish the record.

- [ ] **Step 1: Write the failing planning tests.**
  - One app each to add, change, remove and leave; a change holds only the cells that differ.
  - `test_an_edit_no_import_brought_in_is_named`: record `backlog`, cloud `played`, here `playing` → a line `620 Portal 2: status played becomes playing`. With the cloud equal to the record, no line. Without a record, every difference is named. A row to remove that holds such an edit is named too.
  - `test_a_status_renamed_here_is_no_edit`; `test_a_status_made_in_the_cloud_is_named_before_it_is_dropped`.
  - `test_a_row_naming_no_known_app_is_named_before_it_goes`; `test_a_row_named_by_its_link_is_matched`; `test_the_later_of_two_rows_of_an_app_goes`.
  - `test_a_name_kept_in_other_capitals_is_no_change`; `test_a_changed_managed_column_stops` (renamed, retyped, deleted), naming each.
  - `test_a_column_of_the_users_own_stops_the_export`; `test_a_filter_that_keeps_no_app_says_it_empties_the_copy`.
  - `test_the_preview_warns_of_the_block_limit` only when rows are added; over 180 writes it says about how many minutes.
- [ ] **Step 2: Write the failing applying tests,** through `FakeNotion`.
  - `test_a_second_export_changes_nothing`: `plan.nothing`, and no write sent.
  - `test_an_app_in_more_than_100_lists_is_cut_and_counted`: the preview and the summary count 1 for 101 lists, and the record holds 100.
  - `test_a_refused_row_drops_no_option`: the row is named, the code is 1, the old option and column are still there, and the next export finishes.
  - `test_a_first_export_cut_off_goes_on_in_the_same_database`; `test_ten_refusals_in_a_row_stop`; `test_the_block_limit_stops_at_once`, after the removals and changes.
  - `test_a_row_whose_answer_was_lost_isnt_added_twice`: 503 after saving, then a second export finds it.
- [ ] **Step 3: Run** → fail. **Step 4: Implement.** **Step 5: Run** → pass. **Step 6: Commit** `feat(cloud): preview and run an export`.

### Task 10: The `cloud` commands, the documents, the live check

**Files:** Create `actions/cloud.py`, `cli/cloud.py`, `docs/usage/cloud.md`, `docs/adr/0005-…md`. Modify `cli/__init__.py`, `docs/index.md`, the spec, `GLOSSARY.md`, the roadmap, `CHANGELOG.md`, `README.md` if it lists commands.

**Interfaces, produced:** `add_copy(context, folder, name, *, target, preset) -> str`, `remove_copy(opened, name) -> str`, `preview_export(context, opened, name) -> ExportPlan`, `run_export(context, opened, name, plan, *, progress) -> SyncOutcome`; all but `remove_copy` are `async`.

Commands: `cloud add NAME --notion LINK --preset NAME`, `cloud list`, `cloud remove NAME`, `cloud export NAME [--yes]`. The export prints the preview, asks `Go ahead? [y/N] `, and exits 1 when anything failed.

- [ ] **Step 1: Write the failing CLI tests.**

  - `add` with a page keeps its id and writes nothing to Notion. With a database steam-manager made, it checks the columns; with another tool's, it names what is missing and keeps nothing. A 404 says to share the page with the integration.
  - `add` refuses a name taken in another case, a missing preset, a missing token, and a database another copy already uses.
  - `remove` drops the settings' entry and the record, and says that the database stays in Notion.
  - `export` answered `n` writes nothing; `--yes` doesn't ask; a preset that is gone is named with the copy; `list` shows `never` before the first export.

- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass.

- [ ] **Step 5: Documents.**

  - The guide: an integration or a personal token and when to choose each, sharing the page, the block limit, not editing while an export runs.
  - The ADR: why cloud platforms aren't sources and are never archived.
  - The spec: the owner's two answers, the calls above, the record kept `when` by copy, and the non-goal that still says "No communication with Google Sheets".

- [ ] **Step 6: Live check** with a script in the scratchpad: a copy of the profile in a scratch home, and a `MemoryStore` given the token from `.env`, so the real credential store isn't touched. Use a preset of about 20 apps under the test page. Check that:

  - a second export in a row says that nothing changes: dates, decimals and a `website` that isn't a link included;
  - a schema with the 426 tags, 66 store categories and 30 languages is taken, or its refusal names the column to drop;
  - `find` tells a database's id from a page's, and what a 101-character list name does.

  Write what it finds into the spec. Leave the database for the owner to look at.

- [ ] **Step 7:** `just check`, the docs build, commit, pull request, review, merge by rebase on green CI.

______________________________________________________________________

## Pull request C: the import (branch `cloud-import`)

### Task 11: Planning and applying an import

**Files:** Create `cloud/importing.py`. Modify `organize/statuses.py` and `organize/custom_lists.py`, which each gain a function that works on an open connection.

**Interfaces, produced:**

- `statuses.write(connection, wanted: Mapping[int, str | None], today: date) -> None` (`None` clears) and `statuses.append(connection, name)`, from today's `_set` and `_append`; `custom_lists.write(connection, added: Iterable[tuple[int, str]], removed: Iterable[tuple[int, str]]) -> None`.
- `class Mine: statuses: dict[int, str]; lists: dict[int, frozenset[str]]; names: Names; known: frozenset[int]` and `read_mine(connection) -> Mine`.
- `plan_import(held: Held, mine: Mine, record: Record | None) -> ImportPlan` with `nothing: bool` and `lines()`.
- `apply_import(engine: Engine, name: str, held: Held, *, now: datetime, today: date) -> ImportPlan`, which plans again under the write lock, then writes and updates the record in one transaction.

| The row                                        | What comes in                                                                                                                                                                      |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| In the record                                  | The status, if the cloud's differs from the record. If ours changed too and the two differ, ours stays and the app is named. Lists added and removed in the cloud since the record |
| Not in the record                              | Its status if it has one, and its lists, added to ours                                                                                                                             |
| No record at all                               | Its status and lists replace ours, an empty one clearing them                                                                                                                      |
| Names no app, or two                           | Nothing: named and skipped                                                                                                                                                         |
| Two rows of one app that disagree              | Nothing: named and skipped                                                                                                                                                         |
| An app we don't know, with neither             | Nothing: named and skipped                                                                                                                                                         |
| A status or list deleted here since the export | Nothing for that name: the app is named                                                                                                                                            |

Names match in any case and spacing. Names we lack are created, unused ones included, a status last. Afterwards the record holds the cloud's state, except for the apps kept or skipped.

- [ ] **Step 1: Write the failing tests:** one per row of the table, with exact statuses and lists, and:
  - `test_an_app_missing_from_the_cloud_keeps_its_status`; `test_a_change_is_dated_the_day_of_the_import`;
  - `test_a_list_removed_here_after_an_import_stays_removed`; `test_a_status_renamed_in_the_cloud_comes_in_as_a_new_one`;
  - `test_an_import_into_a_new_profile_restores_everything`: export, then import into an empty profile; statuses in order, empty lists and every app are equal;
  - `test_a_status_set_after_the_preview_is_kept`; `test_an_import_that_fails_changes_nothing`.
- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass. **Step 5: Commit** `feat(cloud): bring statuses and lists back from a copy`.

### Task 12: `cloud import`, and closing the part

**Files:** Modify `actions/cloud.py` (`async preview_import(context, opened, name) -> tuple[Held, ImportPlan]`, `run_import(opened, name, held, *, now, today) -> SyncOutcome`), `cli/cloud.py`, `docs/usage/cloud.md`, the spec, the glossary, the roadmap, `CHANGELOG.md`.

- [ ] **Step 1: Write the failing CLI tests:** the preview, then `n` changes nothing; `--yes`; a copy never exported says so; a preview with nothing to bring in doesn't ask; apps no sync has fetched are counted, as `tracking set` does.
- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** → pass.
- [ ] **Step 5: Documents.** The spec and the glossary say that an import updates the export record, and that a row added in the cloud only adds. The roadmap gets the three pull requests' numbers and the new deferred minors.
- [ ] **Step 6: Live check** on Task 10's database, its edits made through the API as a phone would make them: a status, a list, a new option, a row added by its store link, a row deleted. Import, then export: nothing is named as overwritten, and the deleted row is back.
- [ ] **Step 7:** `just check`, the docs build, commit, pull request, review, merge by rebase on green CI.
- [ ] **Step 8:** Report every ruling and deferred minor to the owner. Delete the ledger, and update the handoff file and the memory `cloud-copies-handoff`: next is part 3.

## Verification

- Every task: its tests seen failing, then passing. Every pull request: `just check` and the docs build, which is what CI runs.
- End to end: Task 12's live round trip against the owner's test page.
- Left to the owner: the first export and import of the real profile. About 9,500 account apps would take about an hour of writes; the *Tracked* preset, about 760 apps, about five minutes.
