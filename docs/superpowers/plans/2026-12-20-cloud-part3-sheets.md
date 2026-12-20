# Cloud Copies, Part 3: Google Sheets, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a user keeps a cloud copy in a sheet of a Google spreadsheet, reached with their service account, exactly as they keep one
in Notion: `google keep`, `cloud add --sheets`, then the same `cloud export` and `cloud import` with their previews.

**Architecture:** three pull requests. **A** pays down part 2's deferred minors and part 1's last one. **B** draws the adapter
protocol from `Notion`'s public methods and makes the engine batch its writes, with no change a user sees but wording and the
order of writes. **C** adds the service account (`cloud/google.py`, the `google` commands) and `Sheets`, the second adapter.

**Tech stack:** `cryptography~=51.0.1` (new: signs the service account's token; `uv.lock` has it only as keyring's Linux
dependency), httpx2 through `Transport`, Pydantic, keyring, cyclopts.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Cloud copies* (normative).
**Roadmap:** `docs/superpowers/plans/README.md`, *Cloud copies* and *Deferred minors*.
**This file** is committed as `docs/superpowers/plans/2026-12-20-cloud-part3-sheets.md` with Task 1.

## Context

Part 2 (#113–#115) built the engine, the export record, the `cloud` commands and Notion's adapter, and left the protocol to this
part: "the engine calls `Notion`'s public methods, and part 3 draws the protocol from the two adapters". Its 20 deferred minors
are in `~/.claude/plans/steam-manager-cloud-part2-rulings.md`; 3–12 are in the roadmap, 13–20 not yet.

**The owner's answers (2026-12-20):**

1. **`cloud add` goes by the tab the link opens.** A Sheets link always names a tab (`gid`). A tab whose row 1 holds `appid` is a
   copy's sheet, checked as a Notion database is; any other link makes the spreadsheet the target, and the first export adds a
   tab named after the copy.
1. **A Sheets copy holds at most 10,000 apps**, as a Notion one does.
1. **No images in Sheets.** Rows have no cover; `store_page` stays the link.

**Google's docs and discovery document (read 2026-12-20, revision 20261215):** 60 read and 60 write requests a minute per user;
no hard request size, 2 MB recommended; every `batchUpdate` is atomic; a request past 180 seconds times out.
`BooleanCondition.allowMultipleSelections` (ONE_OF_RANGE, chip mode) and `DataValidationRule.customUiMode` (`CHIP`) exist.
`appendCells` adds rows after the last row with data, inserting rows as needed. `ExtendedValue.stringValue` is never read as a
formula. `values:batchGetByDataFilter` selects by `sheetId`, so no request needs a tab's title but a dropdown's range.
**Notion's docs (read 2026-12-20):** a data source query takes `filter_properties` once per property, by name or id, in the
query string (minor 12).

### Builder's calls (say so if you disagree with one)

- **The protocol is `Adapter` in `cloud/model.py`**, beside what the copies share. Per-platform facts are class variables;
  `settle`, `same` and `link` are static; the rest is async I/O. `RefusedError`, `Found` and `printable` move there from `notion.py`.
- **The engine writes in batches of `Adapter.batch` rows**, one call each: Notion 1 (today's behaviour), Sheets 1,000 (about 1 MB,
  under the 2 MB Google recommends). A call writes all its rows or none; a refused call fails each of its rows; ten refused
  calls in a row stop the run.
- **Order of writes: changes, removals (last row first), additions.** In Sheets a row is its position: changes before removals
  keep positions valid, and removing from the bottom keeps the rows above in place. Notion doesn't care, and a run cut off still
  never holds more rows than the copy will.
- **A Sheets row's key is its row number and a checksum of its `appid` and `store_page` cells**, `"7:1a2b3c4d"`. A run reads the
  sheet again before its first row write and after each removal; a key it doesn't find there means rows were added, deleted,
  moved or sorted since the preview, and the run stops before writing that call: "export again". An ADR records why.
- **A row whose managed cells are all empty isn't a row of the copy**: a user's note or total under the data is never read,
  removed or imported. (Notion keeps counting such rows: a Notion row is a page.)
- **Sheets has no column types.** `Held.typed` is false and a managed column is checked by name alone; renaming one stops the
  run as in Notion. A header that two columns share, when it is a managed one, stops it too.
- **`CloudCopy.table` for Sheets is `"<spreadsheet>/<sheet>/<lists sheet>"`**, the two sheet ids; `target` is the spreadsheet's id.
- **The first export creates both tabs in one atomic request**, with sheet ids steam-manager draws, so a refused one leaves
  nothing behind. Row 1 is frozen. A title the spreadsheet already has is refused before sending, naming it.
- **Columns the preset adds go at the right end; columns it drops are deleted with their cells** (Sheets has no *Deleted
  properties*). The rows' order is the user's: new rows go at the bottom, in the preset's order.
- **`<copy> lists`** holds `tracking_status` and `custom_lists` in row 1 and the names from row 2, rewritten at every reshape.
  Both dropdowns are `ONE_OF_RANGE` over it, `strict: false`, set again at every reshape; the lists' with
  `allowMultipleSelections` and `customUiMode: CHIP`.
- **Cells are typed values through `updateCells` and `appendCells`**: numbers `numberValue`, flags `boolValue`, the rest `stringValue`
  (names joined by ", "), none a cleared cell. `stringValue` is what `RAW` gave the spike: `=1+1` stays text. Text is cut to
  50,000 characters, Sheets' cell limit. Reads are `UNFORMATTED_VALUE`, so a number never comes back in the user's locale.
- **Names differing only in case are refused for both platforms**: the import folds case, so it couldn't tell them apart.
- **The key is kept as three fields** (`client_email`, `private_key`, `private_key_id`) in entries of 1,280 characters (two for a
  real key). The token always goes to `https://oauth2.googleapis.com/token`, whatever the file says, so a crafted file can't
  send a signed assertion elsewhere. A token is kept for the run and asked again 5 minutes before it expires.
- **Minor 6 (Notion's 409) is deleted**, not fixed: the summary names the row and the next export sends it; Notion documents
  the conflict as rare.
- **PR C may pass 150,000 diff characters.** The guide's reason is Sourcery, whose budget is spent until January; cutting
  the service account from its only user would ship commands that do nothing.

## Global Constraints

- "**Secrets never leak.** No token, key or cookie, and no query string of a URL this application requests, in a log line, an
  exception message, an export or the repository." The key's `private_key`, the assertion and the access token never print.
- Test first: every production change has a test seen failing. Mirrored test files; 90% branch coverage.
- "Columns the user adds in the cloud are never read and never overwritten. A managed column renamed or retyped stops the run,
  which names the differences."
- "Neither platform is a source: what the cloud answers is never archived, and what no model reads is ignored."
- Nothing is automatic, and nothing is a step of `sync`.
- "Google Sheets is reached with a **service account** … gives steam-manager its key file, which the system's credential store
  keeps, and shares each spreadsheet with its email address."
- "In Sheets, an app's custom lists are text, their names joined by a comma and a space".
- Docstrings, typing, suppressions and `__all__` as `CLAUDE.md` says; new modules listed in `cloud/__init__.py`'s `__all__`.
  English only. Conventional Commits with a body that says why.
- Live checks write no tag to Steam, never sign the profile in or out, and never print the key or a token.
- Work in the main checkout while no sync runs; otherwise in a worktree, as `CLAUDE.md` says.

## Review Focus

1. **A friend inserts, deletes or sorts rows between the preview and *Go ahead*.** Nothing is written at a moved row; the run
   stops and says to export again. Task 9: `test_a_row_moved_since_the_preview_stops_the_run`.
1. **A note or a total typed under the data, in the user's own column.** It is never read as a row, removed or imported.
   Task 8: `test_a_row_with_only_the_users_cells_is_not_a_row`.
1. **Columns moved, or the user's own inserted between managed ones.** Every change and new row lands under its header, and
   the user's cells stay empty in new rows. Task 9: `test_writes_land_under_their_headers_after_columns_moved`.
1. **A status or list named `=1+1` or `+cmd`.** It goes as text and comes back as that name. Task 9:
   `test_a_name_like_a_formula_goes_as_text`.
1. **A file that isn't a service account's key** (an OAuth client's, a P12, a cut file). `google keep` refuses it, says which file to
   download, keeps nothing and prints none of it. Task 7: `test_keep_refuses_a_file_that_isnt_a_service_account_key`.

______________________________________________________________________

## PR A: the minors (branch `cloud-part3-minors`)

### Task 1: The roadmap carries part 2's last minors

**Files:** Modify `docs/superpowers/plans/README.md`; Create `docs/superpowers/plans/2026-12-20-cloud-part3-sheets.md` (this file).

- [ ] **Step 1:** Under *Deferred minors*, "Cloud copies, part 2", append minors 13–20 of the rulings file, worded as 3–12 are.
- [ ] **Step 2:** Commit both: `docs: carry part 2's last minors into the roadmap`. Each later task deletes the lines it settles.

### Task 2: Notion's and the transport's minors (4, 5, 6, 7, 9 in `notion.py`, 12)

**Files:** Modify `src/steam_manager/cloud/notion.py`, `src/steam_manager/transport.py`, `GLOSSARY.md`; Test
`tests/steam_manager/cloud/test_notion.py`, `tests/steam_manager/test_transport.py`, `tests/steam_manager/cloud/_notion.py` (FakeNotion).

**Interfaces:** Produces `Transport.patch(..., check=None)`; `Transport.get/post(params: Mapping[str, str | Sequence[str]] | None)`.

- [ ] **Step 1: Failing tests.**
  - `test_settle_keeps_the_first_of_names_alike`: `Notion.settle(CellKind.NAMES, ("Co-op", "Co-op", "co-op", "Solo")) == ("Co-op", "Solo")`.
  - `test_patch_fails_an_answer_its_check_refuses` (transport): a 200 PATCH whose check says `"not JSON"` raises `RequestFailedError`
    naming the endpoint only.
  - `test_a_change_answered_with_a_page_fails_the_row` (notion): FakeNotion answers a PATCH 200 with HTML → `RequestFailedError`, not
    `JSONDecodeError`.
  - `test_read_asks_only_for_the_managed_columns`: FakeNotion records each query's `filter_properties` and answers only those; with a
    user column `notes` in the database, the query names exactly the managed columns the schema holds, and no `notes` value is read.
  - `test_find_passes_on_a_refusal_other_than_absent`, `test_find_passes_on_a_page_refusal_other_than_absent`,
    `test_schema_passes_on_a_refusal_other_than_absent`: a 403 to each GET raises `RefusedError` with status 403 (lines 367, 379, 399).
  - `test_the_share_advice_names_a_connection`: the advice of a page Notion doesn't find contains "Connections" and "connection", and
    not "integration".
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_notion.py tests/steam_manager/test_transport.py`: the new tests fail.
- [ ] **Step 3: Implement.** `settle` keeps the first of each casefold with `dict.setdefault`, not identity. `patch` takes and forwards
  `check`; `Notion._ask` passes `_is_answer` to it. `read` sends `params={"filter_properties": [managed names the schema holds]}`.
  `_SHARE`: "in Notion, open its ••• menu, then Connections, and add your connection; a personal access token reaches every page
  you can open". GLOSSARY *Notion token*: an internal connection's token ("which Notion used to call an integration"), or a
  personal access token.
- [ ] **Step 4:** The same run passes. Delete minors 4, 5, 6 (deleted: say why in the commit body), 7, 12 and `notion.py`'s part of 9 from
  the roadmap. Commit, one per minor or one `fix(cloud): settle Notion's minors from part 2`.

### Task 3: The export's minors (3, 8, 9 elsewhere, 10, 11)

**Files:** Modify `src/steam_manager/cloud/exporting.py`, `src/steam_manager/actions/cloud.py`, `docs/usage/profiles.md`; Test
`tests/steam_manager/cloud/test_exporting.py`, `tests/steam_manager/actions/test_cloud.py`.

- [ ] **Step 1: Failing tests.**
  - `test_a_first_export_checks_the_page_before_asking`: a copy with no table whose page FakeNotion no longer shares → `preview_export`
    raises `CloudError` with the share advice; no plan is returned.
  - `test_a_failed_drop_stops_after_the_rows`: the final `shape(drop=…)` refused → report not complete, `stopped` names it, every row
    recorded, `finish_record` not reached.
  - `test_a_store_that_cant_be_read_is_a_cloud_error` and `test_a_token_forgotten_before_the_run_is_a_cloud_error` (actions).
  - `test_an_export_whose_copy_was_removed_meanwhile_stops`: the copy removed from the settings during the rows → `CloudError`
    "the cloud copy X was removed while the export ran", caught as a stop, and no record row left for it.
  - `test_a_tracked_app_no_sync_fetched_is_known`: a row naming an app with a status here and no `app` row is not in `plan.unknown`.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_exporting.py tests/steam_manager/actions/test_cloud.py`: they fail.
- [ ] **Step 3: Implement.** `preview_export` awaits `find(copy.target)` when the copy has no table. `_keep` raises `CloudError` when the copy
  is gone, after `drop_record`; `apply_export`'s last `_keep` moves inside a `try` that stops on it. `known` in `preview_export` adds the apps
  with a status or list here (`read_mine`'s `statuses` and `lists`). `profiles.md`: cloud copies (`cloud add`, `cloud remove`, an export's
  columns) change `settings.json` too, and the key list gains `cloud_copies`.
- [ ] **Step 4:** They pass. Delete minors 3, 8, 9, 10, 11 from the roadmap. Commit.

### Task 4: The import's minors (13–20)

**Files:** Modify `src/steam_manager/cloud/importing.py`, `src/steam_manager/actions/cloud.py`, `src/steam_manager/cli/cloud.py`,
`docs/usage/cloud.md`; Test `tests/steam_manager/cloud/test_importing.py`, `tests/steam_manager/cli/test_cloud.py`.

**Interfaces:** Produces `ImportPlan.exported_at: str | None` (the record's when the preview read it), and `ImportPlan` built by keyword only.

- [ ] **Step 1: Failing tests.**
  - `test_an_import_records_the_clouds_spelling` (13): the cloud holds `co-op  list` (two spaces) for the profile's `Co-op list`; after
    the import the record holds `co-op  list`, and `plan_export` on the same rows has no `edits`.
  - `test_an_app_no_sync_fetched_reads_not_fetched_yet` (14): a row naming an unknown app with an empty name is shown as
    `"620 (not fetched yet)"` (`NOT_FETCHED`).
  - `test_the_unfetched_count_leaves_out_apps_tracked_here` (15): an unfetched app that already has a status here isn't counted.
  - `test_an_export_since_the_preview_stops_the_import` (18): `start_record` with a later time between `plan_import` and `apply_import`
    → `CloudError` "an export or import of the cloud copy X ran since the preview", advice "import again"; nothing changed.
  - `test_the_deleted_heading_says_renamed_too` (20): the heading reads "It brings back nothing deleted or renamed here since the export:".
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_importing.py`: they fail.
- [ ] **Step 3: Implement.** `_plan_app` records the raw cloud names (status and lists). `_held_app` shows `NOT_FETCHED` for an app whose row has no
  name. `unfetched` subtracts `mine.statuses` and `mine.lists`. `apply_import(engine, name, held, *, exported_at, now, today)` compares
  the record's `exported_at` with the preview's under the lock; `run_import(opened, name, held, *, exported_at, now, today)`
  passes it on, and `cloud import` gives it `plan.exported_at`. `_apps(held, skipped: MutableSequence[str])` (16). Keywords throughout `ImportPlan(...)` (17). "since the last export
  or import" in `import_`'s docstring and `cloud.md` (19).
- [ ] **Step 4:** They pass, with `tests/steam_manager/cli/test_cloud.py`. Delete minors 13–20 from the roadmap. Commit.

### Task 5: `_tag_batch`'s callables get a `Protocol` (part 1's minor, now two stages old)

**Files:** Modify `src/steam_manager/writes.py`.

- [ ] **Step 1:** Give `fetch` and `change` private `Protocol`s whose `__call__` takes exactly what `_tag_batch` passes the `partial`s at
  lines 1273–1287 (read `_fetch` and `_change_all` for the names and types). A typing change: `just type-check` is its test; seen
  failing first by calling one with a wrong keyword in a scratch edit.
- [ ] **Step 2:** `just type-check` and `uv run pytest tests/steam_manager/test_writes.py` pass. Delete the "Cloud copies, part 1" minor.
  Commit `refactor(writes): type the tag batch's callables`.

### PR A

- [ ] `just check`; `just clean` then `just docs`. Push, open (not a draft), dispatch one fresh reviewer on Opus with the diff and the rulings
  file. Regrade by what a user gets; fix Critical and Important, each seen failing first; ledger the Minor ones. Merge by rebase on green CI.

______________________________________________________________________

## PR B: the adapter protocol (branch `cloud-adapter`)

### Task 6: `Adapter`, batched writes, and the engine through it

**Files:** Modify `src/steam_manager/cloud/model.py`, `notion.py`, `exporting.py`, `importing.py`, `src/steam_manager/actions/cloud.py`,
`src/steam_manager/cli/cloud.py`, the spec; Test `tests/steam_manager/cloud/test_model.py`, `test_exporting.py`, `test_notion.py`,
`test_importing.py`, `tests/steam_manager/actions/test_cloud.py`, `tests/steam_manager/cli/test_cloud.py`.

**Interfaces (produced; Tasks 8–10 implement and use them):**

```text
# cloud/model.py
class RefusedError(CloudError):              # moved; the adapter writes the whole message
    def __init__(self, status: int, message: str) -> None: ...   # .status
class Found(NamedTuple): target: str; table: str                 # moved
class Change(NamedTuple): key: str; values: dict[str, Value]; cover: str | None
def printable(text: str) -> str                                  # moved
# Held gains: typed: bool = True; def holds(self, column: Column) -> bool
#   (by name, and by kind when typed)

class Adapter(Protocol):
    title: ClassVar[str]              # "Notion" | "Google Sheets"
    holder: ClassVar[str]             # "database" | "sheet"
    creates: ClassVar[str]            # preview line, with {columns}
    on_adding: ClassVar[str]          # Notion's block-limit line | ""
    on_dropping: ClassVar[str]        # "Notion keeps removed columns under Deleted properties." | ""
    batch: ClassVar[int]              # 1 | 1000
    per_minute: ClassVar[int]         # 180 | 60
    most_rows: ClassVar[int]          # 10_000 | 10_000
    most_names: ClassVar[int | None]  # 100 | None
    most_options: ClassVar[int | None]  # 1000 | None
    covers: ClassVar[bool]            # True | False
    @staticmethod
    def link(text: str) -> str: ...
    @staticmethod
    def settle(kind: CellKind, value: Value) -> Value: ...
    @staticmethod
    def same(kind: CellKind, wanted: Value, held: Value) -> bool: ...
    async def find(self, target: str) -> Found: ...
    async def schema(self, table: str) -> Held: ...
    async def read(self, table: str, managed: Collection[str]) -> Held: ...
    async def create(self, target: str, title: str, columns: Sequence[Column], names: Names) -> str: ...
    async def shape(self, table: str, *, add: Sequence[Column] = (), drop: Iterable[str] = (), names: Names) -> None: ...
    async def add_rows(self, table: str, rows: Sequence[Row], columns: Sequence[Column]) -> None: ...
    async def change_rows(self, table: str, changes: Sequence[Change], columns: Sequence[Column]) -> None: ...
    async def remove_rows(self, table: str, keys: Sequence[str]) -> None: ...

# cloud/exporting.py
def plan_export(cloud: type[Adapter], wanted, held, *, managed, record, known) -> ExportPlan   # ExportPlan.cloud
async def apply_export(opened, cloud: Adapter, name, plan, *, now, progress) -> ExportReport
# ExportReport(unchanged, cut, most_names: int | None); ExportPlan.writes counts requests: ceil(rows / batch) per kind

# actions/cloud.py
ADAPTERS: Final[Mapping[Platform, type[Adapter]]]   # {Platform.NOTION: Notion}; Task 10 adds Sheets
async def add_copy(context, folder, name, *, platform: Platform, target: str, preset: str) -> str
```

`Notion` keeps `owner()` (used by `notion keep`), sets `link = staticmethod(notion_id)`, and its row methods loop over their one row.

- [ ] **Step 1: Failing tests**, with a small recording adapter in `test_exporting.py` (`batch = 2`, `covers = False`, no limits):
  - `test_rows_go_in_batches_of_the_adapters_size`: 5 rows to add → calls of 2, 2, 1; `plan.writes` counts 3.
  - `test_a_refused_batch_fails_each_of_its_rows`: the second call raises `RefusedError` → its 2 rows in `report.failed`, the others
    recorded.
  - `test_changes_go_before_removals_and_removals_last_row_first`: call order is changes, removals with keys in reverse copy order, adds.
  - `test_a_platform_without_covers_never_changes_one`: a held row with no cover and a wanted header image → kept, not changed.
  - `test_an_untyped_copy_checks_columns_by_name`: `Held(typed=False)` with every column of kind `None` plans no column error; one
    missing still raises naming it.
  - `test_the_preview_speaks_of_the_platform` (model of each wording below): no "Notion" in the lines of a plan made with the recorder.
  - `test_held_holds_by_name_alone_when_untyped` (model).
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud`: the new ones fail.
- [ ] **Step 3: Implement.** The engine takes every limit from `cloud`: `MOST_NAMES`, `MOST_OPTIONS`, `PER_MINUTE` and `MOST_ROWS` become the class
  variables (a `None` limit skips its check and its line); `settle` drops the cover when `not cloud.covers`. `_write_rows` sends
  `itertools.batched` chunks in the new order, advancing the progress by one per call. Wording, which no longer names Notion:
  "changed in the cloud copy" and "rename or retype them there as they were" (export and import), "rename them in the cloud
  copy, or take them out of the preset", "made in the cloud copy" (dropped names, overwritten edits), "added in the cloud copy
  and never imported", "a name can't hold a comma, which … holds", "differ only in case, which an import can't tell apart",
  "{title} offers at most …"; the creation line is `cloud.creates`, the drop line adds `cloud.on_dropping`, the block line is
  `cloud.on_adding`. `cloud list` says "in {title}", `cloud remove` "its {holder} stays in {title}", `cloud export`'s refusal "changes the
  cloud copy X". `_notion` becomes `_cloud(context, steamid, platform)`, yielding the adapter. `cli/cloud.py`'s `add` passes
  `platform=Platform.NOTION` (Task 10 adds `--sheets`). Spec: the builder's calls for part 2 lose "No adapter protocol yet" and the write
  order; part 3's section (Task 11) states both.
- [ ] **Step 4:** `just check` passes. Commit `refactor(cloud): reach each platform through an adapter`, body: why the order and the batches.

### PR B

- [ ] As PR A: `just check`, docs fresh, one Opus reviewer, fixes, merge by rebase on green CI.

______________________________________________________________________

## PR C: Google Sheets (branch `cloud-sheets`)

### Task 7: The service account and the `google` commands

**Files:** Create `src/steam_manager/cloud/google.py`, `src/steam_manager/cli/google.py`; Modify `pyproject.toml`, `uv.lock`,
`src/steam_manager/credentials.py`, `src/steam_manager/actions/keys.py`, `src/steam_manager/cli/__init__.py`, `cloud/__init__.py`;
Test `tests/steam_manager/cloud/test_google.py`, `tests/steam_manager/cli/test_google.py`, `tests/steam_manager/test_credentials.py`,
`tests/steam_manager/actions/test_keys.py`.

**Interfaces (produced):**

```text
# cloud/google.py
TOKEN_URL: Final = "https://oauth2.googleapis.com/token"
SCOPE: Final = "https://www.googleapis.com/auth/spreadsheets"
class ServiceKey(BaseModel):          # frozen; private_key: SecretStr; extra fields ignored
    client_email: str; private_key: SecretStr; private_key_id: str
def read_key(path: Path) -> ServiceKey                 # CloudError naming what to download
def assertion(key: ServiceKey, now: datetime) -> str   # RS256 JWT: kid, iss, scope, aud=TOKEN_URL, iat, exp=iat+3600
async def access_token(transport: Transport, key: ServiceKey, now: datetime) -> tuple[str, datetime]   # token, expiry
# credentials.py
GOOGLE_SERVICE: Final = "steam-manager-google"
def remember_google_key(store, steamid, key: ServiceKey) -> None   # JSON of the three fields, entries "{steamid}:1", ":2"...
def recall_google_key(store, steamid) -> ServiceKey | None          # CredentialStoreError "damaged" when the parts don't parse
def forget_google_key(store, steamid) -> bool
# actions/keys.py
def google_key_store(context, steamid) -> Credentials
async def keep_google_key(context, steamid, path: Path) -> str     # the account's email; KeyRefusedError
```

- [ ] **Step 1:** `uv add "cryptography~=51.0.1"`; deptry then passes once `google.py` imports it.
- [ ] **Step 2: Failing tests.** A test key is an RSA key generated in the test (no key file is committed).
  - `test_assertion_is_signed_by_the_key`: decode the JWT's three parts; header `{"alg": "RS256", "typ": "JWT", "kid": key id}`; claims
    `iss`, `scope == SCOPE`, `aud == TOKEN_URL`, `exp - iat == 3600`; the signature verifies with the public key.
  - `test_access_token_posts_the_assertion`: a fake token endpoint gets `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer` and
    the assertion as a form; returns the token and `now + expires_in`.
  - `test_a_refused_key_is_a_cloud_error`: 400 `invalid_grant` → `CloudError` with advice "run steam-manager google keep"; the message holds
    no part of the assertion (property test with `secret-`-prefixed text, as `test_transport.py` does).
  - `test_keep_refuses_a_file_that_isnt_a_service_account_key` (Review Focus 5): an OAuth client's JSON, a P12's bytes, a cut file →
    exit 1, "isn't a service account's key: in the Google Cloud console, open the service account, then Keys, Add key, JSON",
    nothing kept, no file content in the output.
  - `test_keep_prints_the_email_to_share_with`: `google keep key.json` → "Kept the service account's key for {steamid}. Share each
    spreadsheet with {email}, as an editor."
  - `test_a_key_longer_than_an_entry_takes_two` and `test_forget_removes_every_part` (credentials, with the fake store).
  - `test_forget_says_google_still_accepts_it`: "Forgot the service account's key kept for {steamid}. Google accepts it until you
    delete it in the Google Cloud console."
- [ ] **Step 3:** Run `uv run pytest tests/steam_manager/cloud/test_google.py tests/steam_manager/cli/test_google.py tests/steam_manager/test_credentials.py`: fail.
- [ ] **Step 4: Implement** as the interfaces say; `google keep` and `google forget` mirror `cli/notion.py` (the store checked before the file is
  read). The key's JSON for the store is written with `get_secret_value()`: `model_dump_json` masks a `SecretStr`.
- [ ] **Step 5:** They pass. Commit `feat(cloud): keep a Google service account's key`.

### Task 8: `Sheets`: links, finding, reading

**Files:** Create `src/steam_manager/cloud/sheets.py`, `tests/steam_manager/cloud/_sheets.py` (FakeSheets: an in-memory spreadsheet behind
the token endpoint, `GET spreadsheets/{id}`, `values:batchGetByDataFilter` and `:batchUpdate` with the requests Task 9 sends, applied
atomically); Test `tests/steam_manager/cloud/test_sheets.py`.

**Interfaces (produced):**

```text
API: Final = "https://sheets.googleapis.com/v4/spreadsheets"   # build "{id}:batchUpdate" in full: httpx joins with "/"
INTERVAL: Final = 1.0         # 60 reads and 60 writes a minute per user
BATCH: Final = 1000
MOST_TEXT: Final = 50_000
def sheets_link(text: str) -> str     # "<spreadsheet>" or "<spreadsheet>#<gid>"; CloudError never repeating the text
class Sheets:                         # Adapter; title "Google Sheets", holder "sheet"
    def __init__(self, transport: Transport, key: ServiceKey, *, now: Callable[[], datetime]) -> None
```

- [ ] **Step 1: Failing tests.**
  - `test_sheets_link_reads_the_id_and_the_tab`: `.../d/ID/edit?gid=5#gid=5`, `.../d/ID/edit#gid=5`, `.../d/ID`, a bare ID; a Notion link
    and junk raise `CloudError` whose message doesn't hold the text.
  - `test_find_takes_a_tab_holding_appid_as_a_copy`: tab 5 "Games" with `appid` in row 1 and a tab "Games lists" →
    `Found(ID, "ID/5/<lists id>")`; `test_find_takes_another_tab_as_the_spreadsheet` → `Found(ID, "")`; a copy's tab with no lists tab
    beside it → `CloudError` "isn't a cloud copy steam-manager made".
  - `test_an_unshared_spreadsheet_names_the_email`: 403 → `CloudError` advice "share it with {email} as an editor";
    `test_a_disabled_api_says_to_enable_it`: 403 with reason `SERVICE_DISABLED` → advice "enable the Google Sheets API in the service
    account's Google Cloud project"; 404 → "Google Sheets finds no spreadsheet there".
  - `test_schema_reads_headers_and_names`: `Held(columns={header: None}, names=Names(A2:A, B2:B), rows=[], typed=False)`; a deleted
    sheet → `CloudError` "it was deleted".
  - `test_read_parses_lists_and_pads_rows`: `"Co-op, Solo"` → `("Co-op", "Solo")`; a short row's missing cells read `None`; `""` → `None`;
    numbers and flags keep their types; the request asks `UNFORMATTED_VALUE`.
  - `test_a_row_with_only_the_users_cells_is_not_a_row` (Review Focus 2).
  - `test_a_shared_managed_header_stops_the_read`: two `appid` headers → `CloudError` naming `appid`; two of the user's `notes` don't.
  - `test_a_rows_key_is_its_number_and_its_app`: the same cells at the same row give the same key in two reads; another row or
    another appid gives another.
  - `test_settle_and_same`: text cut to 50,000; names deduped exactly, kept whole past 100; `same(NAMES, ("A","B"), "B, A")`;
    `same(NAMES, (), None)`; `same(CHOICE, "Backlog", "backlog")` is false; `same(NUMBER, 620, 620.0)`.
  - `test_the_token_is_asked_once_a_run`: three requests, one token request; at `expiry - 4 minutes` it asks again.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_sheets.py`: they fail.
- [ ] **Step 3: Implement.** Reads are `POST {API}/{id}/values:batchGetByDataFilter` with `gridRange: {sheetId}`,
  `valueRenderOption: UNFORMATTED_VALUE`, `dateTimeRenderOption: FORMATTED_STRING`, after `GET {API}/{id}?fields=sheets.properties(sheetId,title)`,
  which also tells a deleted sheet. The key is `f"{row}:{zlib.crc32(json.dumps([appid, store_page]).encode()):08x}"`. Errors as
  Notion's: 401 and the token's refusal stop with the `google keep` advice; 403 and 404 stop with the share or enable advice; 400 is
  `RefusedError(400, f"Google Sheets refused it: {printable(message)}")`; 429 is retried by the transport.
- [ ] **Step 4:** They pass. Commit `feat(cloud): read cloud copies in Google Sheets`.

### Task 9: `Sheets`: creating, shaping and writing rows

**Files:** Modify `src/steam_manager/cloud/sheets.py`, `tests/steam_manager/cloud/_sheets.py`; Test `tests/steam_manager/cloud/test_sheets.py`.

- [ ] **Step 1: Failing tests.**
  - `test_create_adds_both_tabs_in_one_request`: one `batchUpdate`: two `addSheet` (row 1 frozen), the headers, the names from row 2 of
    "X lists", the two dropdowns (status: `ONE_OF_RANGE` `='X lists'!A2:A`, `strict: false`; lists: `B2:B`, `allowMultipleSelections`,
    `customUiMode: CHIP`); returns `"ID/<sheet>/<lists>"`. A title in use → `CloudError` naming it, nothing sent. A tab title with `'`
    is quoted `''` in the range.
  - `test_create_is_sent_again_only_when_google_did_nothing`: 429 retried; 500 → `CloudError` "may have created the sheets".
  - `test_shape_appends_drops_and_rewrites_the_names`: added columns at the right end with their headers; dropped ones deleted
    (highest index first); the lists tab's names replaced whole; both dropdowns set at their columns' new places.
  - `test_writes_land_under_their_headers_after_columns_moved` (Review Focus 3): with `tracking_status` moved left and a user column
    between managed ones, `change_rows` and `add_rows` write under the right headers; the user's cells in new rows stay empty.
  - `test_a_name_like_a_formula_goes_as_text` (Review Focus 4): `=1+1` and `+cmd` go as `stringValue`, and read back as written.
  - `test_cells_go_typed`: `True` → `boolValue`, `620` → `numberValue`, a tuple → `"A, B"`, `None` → a cleared cell.
  - `test_remove_rows_deletes_from_the_bottom`: keys of rows 3, 9, 5 → `deleteDimension` 9, 5, 3 in one request.
  - `test_a_row_moved_since_the_preview_stops_the_run` (Review Focus 1): keys read, then FakeSheets inserts a row above them →
    `change_rows` raises `CloudError` "rows were added, deleted, moved or sorted in the sheet since the preview", advice "export again";
    the spreadsheet is unchanged. Same for `remove_rows`.
  - `test_an_export_and_an_import_go_round` (engine with FakeSheets): first export creates; a status and a list edited in the fake;
    import brings them; a second export changes nothing.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_sheets.py`: they fail.
- [ ] **Step 3: Implement.** `create` reads the tabs' titles and ids first, draws two unused ids (`random.randrange(1, 2**31)`), and
  sends one `batchUpdate` retried on 429 alone. The row writes keep a layout (headers, keys) read at the first row write of the
  instance and dropped after `shape` and each `remove_rows`; a key not in it stops the call before sending. `change_rows` is
  `updateCells` per changed cell; `add_rows` one `appendCells` with a cell for every column up to the last header; `remove_rows`
  `deleteDimension`s, highest row first. `shape` grows the lists tab's grid before writing its names. Rows of a new sheet: at
  least 2, so the frozen header isn't the whole grid (check it live, Task 11).
- [ ] **Step 4:** They pass. Commit `feat(cloud): write cloud copies in Google Sheets`.

### Task 10: `cloud add --sheets`, and the copies by platform

**Files:** Modify `src/steam_manager/cloud/model.py` (`Platform.SHEETS = "sheets"`; `CloudCopy.table`'s docstring), `actions/cloud.py`,
`cli/cloud.py`; Test `tests/steam_manager/actions/test_cloud.py`, `tests/steam_manager/cli/test_cloud.py`.

- [ ] **Step 1: Failing tests** (CLI, FakeSheets):
  - `test_add_with_sheets_takes_the_spreadsheet`: "Added the cloud copy X: its first export adds its sheet to the spreadsheet."
  - `test_add_takes_the_tab_of_a_copy_and_checks_it`: managed columns are ALWAYS and the preset's held by name; a tab lacking
    `store_page` is refused as "isn't a cloud copy steam-manager made".
  - `test_add_needs_one_platform`: neither or both of `--notion` and `--sheets` → exit 1, "give --notion or --sheets".
  - `test_no_key_kept_says_google_keep`: export with no key → "no Google service account key is kept for {steamid}", advice
    "run steam-manager google keep <key file>".
  - `test_cloud_list_names_the_platform`: "X: the preset P, in Google Sheets, never exported".
  - `test_export_and_import_through_the_cli`: `cloud export X --yes`, an edit in the fake, `cloud import X --yes`.
- [ ] **Step 2:** Run them: they fail.
- [ ] **Step 3: Implement.** `ADAPTERS` gains `Platform.SHEETS: Sheets`; `_cloud` recalls the key and builds `Sheets(transport, key, now=context.now)`.
  `add` takes `notion: str | None = None, sheets: str | None = None`. The `cloud` group's help: "in Notion or Google Sheets".
- [ ] **Step 4:** `just check` passes. Commit `feat(cli): add cloud copies in Google Sheets`.

### Task 11: Documents, and the live check

**Files:** Modify `docs/usage/cloud.md`, the spec, `CHANGELOG.md`, `docs/superpowers/plans/README.md`; Create `docs/adr/<next>-sheets-row-keys.md`.

- [ ] **Step 1: Guide.** `cloud.md` gains "A service account for Google Sheets" (a Google Cloud project, the Sheets API enabled, a
  service account, a JSON key, `google keep`, sharing the spreadsheet with its email as an editor, deleting the key file once
  kept) and the Sheets side of adding, what a copy holds (the lists tab, the chips, no covers, notes under the data left alone)
  and exporting (don't sort or insert rows while an export runs: it stops and says so).
- [ ] **Step 2: Spec.** *Cloud copies*: the owner's answers of 2026-12-20 and part 3's builder's calls (the list above, condensed),
  and "Sheets is written with plain values (`RAW`…)" restated as typed values whose text is never read as a formula. ADR: why a
  Sheets row's key is its position and a checksum of what names its app, and why the run reads again before writing.
- [ ] **Step 3: Live check**, in a scratch `STEAM_MANAGER_HOME` holding a copy of the profile (memory *real-profile-copy-check*; `db path`
  first), with `.env`'s `GOOGLE_KEY_FILE` and `SHEETS_TEST_SPREADSHEET`: `google keep`; `cloud add live --sheets` with a preset of the 60 apps
  part 2 used; export (time it); export again: nothing changes; a list named `=1+1` exported and read back; a status and a list
  edited through the API, then `cloud import live`; `cloud remove live`, then `cloud add live --sheets <link to its tab>`, as on another computer: the tab is taken with its
  managed columns, and the next export changes nothing. Ask the owner to look at the tab: chips on `custom_lists`, the status
  dropdown, the frozen header. Record each finding as a ruling.
- [ ] **Step 4:** CHANGELOG (*Added*: Sheets copies, `google keep` and `forget`; *Changed*: the order of an export's writes). Roadmap:
  part 3's pull requests, and the deferred minors of A and B. Commit `docs: guide cloud copies in Google Sheets`.

### PR C, and closing

- [ ] As PR A. Then report every ruling, with its cost if wrong, and every deferred minor to the owner; carry them into the
  roadmap; delete the ledger; update the memory note *cloud-copies-handoff* for part 4 (the browser).

## Verification

- Each task: its named tests RED, then GREEN; `just check` before each pull request; `just clean` then `just docs` when docs or
  docstrings changed.
- End to end: Task 11's live check against the owner's test spreadsheet, and the owner's look at the tab.
