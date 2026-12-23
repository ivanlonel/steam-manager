# Cloud Copies, Part 4: the Browser, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a user keeps their cloud copies from the browser: a *Cloud copies* page adds, renames, exports, imports and removes
them with the commands' own previews, and the Profile page keeps and forgets the Notion token and the Google key.

**Architecture:** two pull requests. **A**, the engine and the commands: part 3's deferred minors, actions that take any open
profile, previews that know the copy they read, a record that waits out a sync's load, `cloud rename` and `cloud preset`.
**B**, the browser: exports and imports are runs beside the syncs', a preview is a run whose plan waits in the server for
*Go ahead* or *Cancel*, and the Sync page's script serves both pages.

**Tech stack:** nothing new: FastAPI, Jinja2, plain ES modules, SQLAlchemy over SQLite, Pydantic.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Cloud copies* (normative).
**Roadmap:** `docs/superpowers/plans/README.md`, *Cloud copies* and *Deferred minors*.
**This file** is committed as `docs/superpowers/plans/2026-12-23-cloud-part4-browser.md` with Task 1.

## Context

Cloud copies (parts 1 to 3) work from the command line alone: a profile's tracking statuses and custom lists go to a Notion
database or a Google sheet and come back, each time after a preview. Part 4 brings them to the browser, where the rest of
steam-manager already is, and settles the 18 minors part 3 deferred, which sit in the code the browser calls.

**The owner's answers (2026-12-23):**

1. **A page of their own**, *Cloud copies*, linked beside *Statuses and lists* and *Sync*, holds the copies, the form that adds
   one, and the run with its preview. The Notion token and the Google key are on the Profile page. (The spec said the Profile
   page adds and removes copies.)
1. **A copy can change its name and its preset**, on the page and by command.

**What the code showed (2026-12-23):**

- A sync's load holds SQLite's write lock for its whole length, which can be minutes. An export records each batch the platform
  took, and gives up after 5 seconds of waiting for that lock: one that meets a load stops halfway, the command's too.
- The actions take an `OpenProfile` and use only its folder and its engine. Opening one writes the profile's views, which the
  same lock holds up; the server has the folder and the engine already.
- An export saves `settings.json` from its own thread, and the server's routes save it under a lock the export doesn't know.

### Builder's calls (say so if you disagree with one)

**Runs and previews**

- **Exports and imports don't wait for syncs, nor syncs for them**: they are a second `Runs`, since they ask other hosts. One
  export, import or preview runs at a time in the whole server.
- **A preview is a run too**: reading 10,000 rows takes Notion 100 requests, half a minute at best. Its lines then show on the
  page with **Go ahead** and **Cancel**, in no dialog. The server keeps the plan in memory, one per profile: used once, replaced by
  the next preview, and dropped by Cancel, by a change of the copies, by the profile's removal and by a restart. Go ahead names
  the preview by its number, so that a tab never runs another tab's. One with nothing to do asks nothing and is recorded at
  once, as the commands do.
- **An old preview is refused.** An export writes over an edit made in the cloud after the preview read it, and a page can wait
  all night, so Go ahead after 15 minutes says to export again; an edit made sooner is written over, as now. An export whose copy
  was changed, exported or imported since is refused too. Both rules hold for the command. An import needs no age limit: an edit it missed comes in with the next one.
- **An export waits up to 10 minutes for a sync's load** each time it records what was sent, and Stop works meanwhile. An import,
  a rename and a removal still say "another program is writing this profile's files" after 5 seconds, as organizing does: nothing
  was sent yet, so nothing is lost.

**The copies**

- **A rename changes steam-manager's name alone.** It sends nothing, keeps the export record, and says that the database or the
  sheet keeps its title.
- **A new preset counts from the next export**, whose preview shows the apps and columns that come and go.
- **While a profile's export, import or preview runs, the page changes none of its copies**: adding, renaming, removing and giving
  another preset wait for its end. A command still can, as now, and a rename or a removal then stops the export.
- **Deleting a preset that copies export asks first and names them**, in the one dialog there is now.

**The keys**

- **The key file is chosen in the page, which sends its text.** The server checks it with Google and keeps it in the credential
  store; nothing writes it to disk. Only the first 64 KB are read, so a wrong choice, however big, is refused as no key.
- **An error says what the command says**, advice included, such as `run steam-manager notion keep`, above a link to the Profile
  page.

**The minors**

- All 18 are settled in PR A. Half of two is dropped rather than fixed. A change sent to Sheets again after a lost answer still goes
  where the first one did: reading the sheet between the two would move the transport's retries into the adapter. An app a sync
  fetched without a name still reads "(no name)" in an import: "(not fetched yet)" would be wrong.
- The roadmap's six other minors are about signing in, which this stage doesn't touch. They stay listed.
- `cloud/exporting.py` has 998 lines of pylint's 1,000: it gets the `too-many-lines` disable `sync.py` and `writes.py` carry.

Out, as nobody asked: exports on a schedule, a link that opens the copy, a page per copy.

## Global Constraints

- "**Secrets never leak.** No token, key or cookie, and no query string of a URL this application requests, in a log line, an
  exception message, an export or the repository."
- "Nothing is automatic: a cloud copy changes only when the user exports to it, and steam-manager only when the user imports from
  it."
- "The preview's plan is what runs: the copy isn't read again after the user answers, and only the cells that change are sent."
- "Exports and imports are runs, as Steam writes are: progress, Stop in the browser, Ctrl-C. The browser exports and imports with
  the same previews".
- The settings lock is taken before SQLite's, never the other way round, and never held across an `await` or a request.
- Test first, each test seen failing; a test that pins what already holds is checked by breaking the code once. Mirrored test
  files; 90% branch coverage. Docstrings, typing, suppressions and `__all__` as `CLAUDE.md` says. The spec changes in the commit
  that changes the behaviour.
- Nothing here needs Steam: no step signs in or out, syncs or writes to it. The work stays in its worktree
  (`.claude/worktrees/cloud-web`, `uv run` for everything), and the main checkout as it is, while the sign-in's live check runs.

## Review Focus

1. **Go ahead in a tab whose preview another tab replaced, or clicked twice at once.** At most one export runs, and the stale tab
   is told to export again. Task 9: `test_go_ahead_runs_only_the_preview_it_names`, `test_two_go_aheads_at_once_start_one_run`.
1. **An export while a sync loads.** It waits, and every row sent is recorded. Task 5: `test_an_export_waits_for_a_load_to_end`.
1. **A preview left open for an hour while the copy is edited on a phone.** Go ahead sends nothing and says to export again.
   Task 4: `test_an_old_preview_isnt_exported`.
1. **Stop, or Ctrl-C on the server, halfway through an export.** What was sent is recorded, and the next export sends only the
   rest. Task 2: `test_a_stopped_export_keeps_what_was_sent`; Task 9: `test_closing_the_server_stops_an_export`.
1. **The wrong file chosen as the key.** It is refused, saying which file to download, kept nowhere and quoted nowhere. Task 11:
   `test_a_file_that_isnt_a_key_is_refused_unquoted`.

______________________________________________________________________

## PR A: the engine and the commands (branch `cloud-part4-engine`)

### Task 1: The plan

**Files:** Create `docs/superpowers/plans/2026-12-23-cloud-part4-browser.md` (this file).

- [ ] In the worktree, make the branch from `origin/main` and commit: `docs(plans): plan cloud copies in the browser`. Each later
  task deletes from the roadmap the minors it settles.

### Task 2: The export's and the import's minors

**Files:** Modify `src/steam_manager/cloud/{exporting,importing,notion,model}.py`, the spec (the line wrapped at 117 characters);
Test `tests/steam_manager/cloud/{test_exporting,test_importing,test_notion}.py`, `tests/steam_manager/actions/test_cloud.py`.

**Interfaces:** Produces `ExportReport.again: bool = True` (whether exporting again sends the rest).

- [ ] **Step 1: Failing tests.**
  - `test_settle_replaces_commas_before_telling_names_apart`: `Notion.settle(CellKind.NAMES, ("A, B", "A; B")) == ("A; B",)`.
  - `test_an_export_whose_copy_was_removed_meanwhile_stops` (there already) gains: the report's last line is `The export stopped: the cloud copy Games was removed or renamed while the export ran.`, with no "Export again" after it.
  - `test_an_integrity_error_beside_a_kept_record_is_raised`: `record_apps` patched to raise `IntegrityError` while the record is
    there: `apply_export` raises it.
  - `test_a_reshape_whose_answer_is_lost_keeps_the_columns_it_added`: the platform adds the preset's new column and the answer is
    lost: the run stops, the settings' `columns` hold the column, and the next `plan_export` isn't refused.
  - `test_a_skipped_row_says_when_no_sync_fetched_its_app`: two rows that disagree, their name cells empty, give
    `999990 (not fetched yet): its rows disagree` for an app no sync fetched and `620 (no name): its rows disagree` for one it did.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud tests/steam_manager/actions/test_cloud.py`: they fail.
- [ ] **Step 3: Implement.** `settle` replaces the comma, then folds. `_removed` words the message above and clears `again`, which
  `lines()` reads. `_write_rows` raises the `IntegrityError` unless `read_record` gives `None`. `_shape`, on a `FetchError` from a
  reshape that adds columns, reads `cloud.schema`, keeps in the settings those that are there, and raises the first error, as it
  does when the schema can't be read either. `_held_app` takes `fetched: bool = True`; `_plan_app` and the rows that disagree tell
  it whether the app is in `Mine.known`. The `too-many-lines` disable goes in with its reason.
- [ ] **Step 4: Pin what already holds.**
  - `test_an_import_records_the_clouds_spelling` gains: `plan_export` on the same rows afterwards has `edits == []`.
  - `test_ten_requests_refused_in_a_row_stop_a_run_in_batches`: `Recorder(refusing=range(1, 11))`, 2 rows a request, 24 to add:
    10 calls, 20 rows failed, `10 requests failed in a row, the last with: Elsewhere refused it: no`.
  - `test_the_progress_counts_requests`: 5 rows to add to a copy the export creates, 2 a request: the `export` part ends at 4 of 4
    (`Recorder` of `tests/steam_manager/_progress.py`).
  - `test_an_untyped_copy_is_checked_by_its_columns_names`: a `Held(typed=False)` without `tracking_status` is refused as
    `tracking_status is missing`; with every name and no type, it is planned.
  - `test_every_platform_has_an_adapter`: `set(ADAPTERS) == set(Platform)`.
  - `test_a_stopped_export_keeps_what_was_sent`: the platform holds the second request; the task is cancelled: the record has the
    first request's apps alone, and a plan over the rows then there adds only the others.
- [ ] **Step 5: Words.** `Adapter`'s docstring says which errors fail a request's rows (`RefusedError`, `RequestFailedError`) and that
  any other stops the run; `Held.rows`, that they come in the copy's order, top to bottom. `ExportPlan.creating`, `_shape_lines` and
  `lines()` stop naming Notion's database and block limit. The spec's line is wrapped again.
- [ ] **Step 6:** Step 2's run passes. Commit: `fix(cloud): settle the export's and the import's minors`.

### Task 3: Sheets' minors

**Files:** Modify `src/steam_manager/cloud/sheets.py`, the spec's *builder's calls for part 3* and ADR 0006 (when a run reads the
sheet again); Test `tests/steam_manager/cloud/test_sheets.py`.

- [ ] **Step 1: Failing tests.**
  - `test_shape_names_a_column_deleted_since_the_preview`: without the `custom_lists` header, `shape` raises `CloudError` `these columns were renamed or deleted in the sheet since the preview: custom_lists`, advice `export again`, and sends no change.
  - `test_each_batch_of_changes_finds_its_rows_again`: the sheet is sorted between two `change_rows`: the second raises "rows were
    added, deleted, moved or sorted" and writes nothing.
  - `test_create_refuses_a_title_in_other_capitals`: a sheet `GAMES`, a copy `Games`: `the spreadsheet already has a sheet named GAMES`, as the sheet spells it, and the advice there is; nothing sent.
  - `test_the_advice_for_a_deleted_names_sheet_works`: `Games lists` gone: the advice is `undo that in Google Sheets; or remove the cloud copy, delete what is left of its two sheets, and add it again with the spreadsheet's link`, and doing the second creates
    both sheets again.
  - `test_the_advice_for_a_renamed_sheet_works`: `Games` renamed `Mine`: `find` advises `if you renamed it, rename the sheet of its names to Mine lists`, and finds the copy once that is done.
  - `test_a_link_that_isnt_one_says_what_to_copy`: `in Google Sheets, open the sheet and copy the address`.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_sheets.py`: they fail.
- [ ] **Step 3: Implement.** `_laid`'s missing-columns error becomes `_gone(missing: Iterable[str]) -> CloudError`, which `shape` raises
  too. `change_rows` drops the layout first, as `remove_rows` does. Titles compare by `casefold`. The four roles lose their doubled
  backticks, and "tab" its place in what the user reads.
- [ ] **Step 4:** They pass. Commit: `fix(cloud): settle Google Sheets' minors`.

### Task 4: Actions for any open profile, and previews that know their copy

**Files:** Modify `src/steam_manager/profiles.py`, `actions/context.py`, `actions/cloud.py`, `cloud/{exporting,record}.py`,
`cli/{cloud,common}.py`, `organize/common.py`, the spec, `docs/usage/cloud.md` (when a preview is refused); Test their mirrors.

**Interfaces (produced):**

```python
# profiles.py: OpenProfile is one already; WebProfile becomes one in Task 7
class ProfileFiles(Protocol):
    @property
    def folder(self) -> Path: ...
    @property
    def engine(self) -> Engine: ...


# actions/context.py: held while settings.json is rewritten; the server gives its lock
Context.saving: AbstractContextManager[object] = nullcontext()

# organize/common.py: a property, the message, then ": " and its advice when it has one
UserDataError.told: str


# cloud/record.py: when each copy's last export began, in one query
def exported(connection: Connection) -> dict[str, str]: ...


# cloud/exporting.py
async def apply_export(
    profile: ProfileFiles,
    cloud: Adapter,
    name: str,
    plan: ExportPlan,
    *,
    now: Callable[[], datetime],
    progress: Progress,
    saving: AbstractContextManager[object] = nullcontext(),
) -> ExportReport: ...


# actions/cloud.py
FRESH: Final = timedelta(minutes=15)


@dataclass(frozen=True)
class ExportPreview:
    name: str
    copy: CloudCopy
    record: Record | None
    read_at: datetime
    plan: ExportPlan


@dataclass(frozen=True)
class ImportPreview:
    name: str
    copy: CloudCopy
    held: Held
    plan: ImportPlan


async def add_copy(
    context: Context,
    profile: ProfileFiles,
    name: str,
    *,
    platform: Platform,
    target: str,
    preset: str,
) -> str: ...
def list_copies(profile: ProfileFiles) -> list[tuple[str, CloudCopy, str | None]]: ...
def remove_copy(context: Context, profile: ProfileFiles, name: str) -> str: ...
async def preview_export(context: Context, profile: ProfileFiles, name: str) -> ExportPreview: ...
async def run_export(
    context: Context, profile: ProfileFiles, preview: ExportPreview, *, progress: Progress
) -> SyncOutcome: ...
async def preview_import(context: Context, profile: ProfileFiles, name: str) -> ImportPreview: ...
def run_import(context: Context, profile: ProfileFiles, preview: ImportPreview) -> SyncOutcome: ...
```

- [ ] **Step 1: Failing tests** (`tests/steam_manager/actions/test_cloud.py` unless named).
  - `test_an_export_refuses_a_copy_added_again_elsewhere`: previewed in Notion, then removed and added in Sheets by the same name:
    `CloudError` `the cloud copy Games was changed, exported or imported since the preview`, advice `export again`; nothing is asked.
  - `test_an_export_refuses_a_preview_used_already`: `run_export` twice with one preview: the second raises the same.
  - `test_an_old_preview_isnt_exported`: 15 minutes on it runs; a second later it raises `the preview of the cloud copy Games is more than 15 minutes old, and the copy may have been edited since`, advice `export again`, nothing sent.
  - `test_an_import_refuses_a_copy_changed_since_the_preview`: another `table` in the settings: `the cloud copy Games was changed since the preview`, advice `import again`.
  - `test_add_refuses_a_name_taken_while_the_platform_answered`: `games` is saved while Notion answers for `Games`: `UserDataError`, and
    `read_settings` still reads the file.
  - `test_the_settings_are_saved_under_the_lock_alone`: `Context.saving` is a `threading.Lock`: locked at each `save_settings` of
    `add_copy`, `remove_copy` and an export that creates its database, and free at each request.
  - `test_a_removal_the_settings_refuse_keeps_the_record`: `save_settings` raises `SettingsError`: the copy and its record stay.
  - `test_a_copy_never_exported_leaves_nothing_behind`: its removal says `Removed the cloud copy Games.`, naming no database.
  - `test_exported_tells_when_each_copy_was_exported` (`test_record.py`): two recorded copies, one query (`before_cursor_execute`).
  - `test_an_error_is_told_with_its_advice` (`organize/test_common.py`): `UserDataError("no", advice="do that").told == "no: do that"`.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/actions tests/steam_manager/cloud tests/steam_manager/organize/test_common.py`:
  they fail.
- [ ] **Step 3: Implement.** `run_export` compares `(copy, record)`, then the age, before it reaches the platform. `_keep` reads and
  saves inside `saving`. `add_copy` checks the name before the requests; under `saving` it reads the settings again and checks the
  name and the table in them. It reads the columns through `profile.engine`, so `cloud add` opens the profile with `organizing`.
  `remove_copy` saves the settings inside the record's transaction, before its commit. The spec gains *The owner's answers to part 4's plan* and *The builder's calls for part 4*, which the later
  tasks add to.
- [ ] **Step 4:** They pass, with `tests/steam_manager/cli/test_cloud.py`. Commits: `refactor(cloud): take any open profile`, then
  `fix(cloud): refuse a preview its copy outran`.

### Task 5: An export waits for a sync's load

**Files:** Modify `src/steam_manager/cloud/{record,exporting}.py`, the spec, `docs/usage/cloud.md`; Test
`tests/steam_manager/cloud/{test_record,test_exporting}.py`.

**Interfaces:** Produces, in `cloud/record.py`, `WAIT: Final = 600.0` and
`@asynccontextmanager async def recording(engine: Engine, *, seconds: float = WAIT) -> AsyncGenerator[Connection]`.

- [ ] **Step 1: Failing tests**, over an engine that waits 0.1 s itself.
  - `test_recording_waits_for_another_writer`: `write_locked(path, seconds=0.3)`: the row is written.
  - `test_recording_gives_up_in_the_end`: held throughout, `seconds=0`: the `OperationalError` `is_busy` knows.
  - `test_recording_fails_at_once_for_any_other_reason`: over `open_reader(path)`: raised at the first try.
  - `test_a_stop_ends_the_wait`: the task cancelled as it waits ends with `CancelledError` and writes nothing.
  - `test_an_export_waits_for_a_load_to_end`: the lock is taken for 0.3 s as the platform takes the first request: the report is
    complete and the record holds every row.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_record.py tests/steam_manager/cloud/test_exporting.py`: they fail.
- [ ] **Step 3: Implement.** `recording` enters `writing(engine)` through a `contextlib.ExitStack`, so that a busy try leaves nothing open,
  and sleeps 0.2 s between tries, where a stop is heard. The export's four record writes use it; `_removed`, `_copy` and `_keep`
  become coroutines, and `_keep` lets go of `saving` before it drops the record of a copy that is gone.
- [ ] **Step 4:** They pass. The guide says that an export beside a sync waits while the sync loads. Commit:
  `fix(cloud): wait for a sync's load to record an export`.

### Task 6: `cloud rename` and `cloud preset`

**Files:** Modify `src/steam_manager/cloud/record.py`, `actions/cloud.py`, `cli/cloud.py`, the spec (*Cloud copies*, and *Commands*, which
lacks the `cloud`, `notion` and `google` lines), `docs/usage/cloud.md`, `CHANGELOG.md`; Test their mirrors.

**Interfaces (produced):** `rename_record(connection: Connection, old: str, new: str) -> None`;
`rename_copy(context: Context, profile: ProfileFiles, name: str, new: str) -> str`;
`change_preset(context: Context, folder: Path, name: str, preset: str) -> str`; commands `cloud rename <name> <new>` and
`cloud preset <name> <preset>`.

- [ ] **Step 1: Failing tests.**
  - `test_rename_copy_keeps_its_record_and_its_place`: the second of three copies: the names are in the same order, the record is
    whole under the new name (this pins `ON UPDATE CASCADE`) and gone under the old; the answer is `Renamed the cloud copy Games to Library. Its database in Notion keeps its title.`, without the second sentence before a first export.
  - `test_rename_copy_can_change_the_case_alone`: `games` to `Games`, the record kept.
  - `test_rename_copy_refuses_what_add_refuses`: another copy's name in other capitals, an empty one, one with a control character.
  - `test_rename_copy_replaces_a_record_left_under_the_new_name`.
  - `test_a_rename_the_settings_refuse_changes_nothing`: `SettingsError`, the old name and its record stay.
  - `test_change_preset_sends_nothing`: only `preset` changes, spelled as the preset is; the answer is `The cloud copy Library takes its apps and columns from the preset Wishlist now: the next export changes it.` An unknown preset is refused, naming those there are.
  - `test_an_export_after_a_new_preset_adds_and_removes_columns`, and `test_cloud_rename_and_preset_say_what_changed` (CLI).
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/cloud/test_record.py tests/steam_manager/actions/test_cloud.py tests/steam_manager/cli/test_cloud.py`: they fail.
- [ ] **Step 3: Implement.** `rename_copy` holds `context.saving`, then `writing(profile.engine)`: `rename_record` first, the settings saved
  before the commit. `rename_record` drops a record under the new name unless the two names are one.
- [ ] **Step 4:** They pass. Commit: `feat(cloud): rename a copy or give it another preset`.

### PR A

- [ ] `just check`; `just clean`, then `just docs`. Push, open (not a draft), dispatch one fresh reviewer on Opus. Regrade by what a user
  gets; fix Critical and Important, each seen failing first; ledger the Minor ones. Merge by rebase on green CI.

______________________________________________________________________

## PR B: the browser (branch `cloud-web`)

### Task 7: Runs of their own

**Files:** Modify `src/steam_manager/web/{syncs,common,app}.py`; Test `tests/steam_manager/web/{test_syncs,test_common,test_app}.py`.

**Interfaces (produced):**

```python
# web/syncs.py: What gains "preview", "export" and "import"
class Runs:
    # What its refusals call a run, and what else changes under a hold: attributes of these names.
    def __init__(
        self, named: str = "a sync or a Steam write", changes: str = "sign-in"
    ) -> None: ...


# web/common.py: a property, the writer, which makes it a ProfileFiles
WebProfile.engine: Engine


# web/common.py: these move from app.py, where they are private
async def ending(work: Work, progress: Progress) -> SyncOutcome: ...
def started(runs: Runs, steamid: int, what: What, work: Work) -> Response: ...
def already_running(runs: Runs, steamid: int) -> JSONResponse: ...
def running_refusal(runs: Runs) -> JSONResponse | None: ...


# web/app.py, in make_web_app
cloud_runs = Runs("an export or an import", "list of cloud copies")
context = replace(context, saving=saving)
```

- [ ] **Step 1: Failing tests.**
  - `test_two_kinds_of_runs_go_on_together`: a sync and an export of one profile, both `running`.
  - `test_runs_are_refused_in_their_own_words`: `an export or an import is running for <steamid>: wait for it to end, or stop it`, `the list of cloud copies of <steamid> is changing: try again in a moment`, and `<steamid>'s list of cloud copies or profile is changing: try again once that ends`; the syncs' three don't change.
  - `test_a_stopped_cloud_run_says_what_it_left`: preview `Stopped. Nothing was sent or changed.`; export `Stopped. What was sent stays in the copy; export again to send the rest.`; import `Stopped. Nothing was changed.`
  - `test_a_users_error_ends_a_run_as_its_command_does`: work raising `CloudError("no", advice="do that")` ends with code 1 and
    `error: no: do that`; a `QueryError` with its message; another `ValueError` still reads `The export failed: ValueError: …`.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/web`: they fail.
- [ ] **Step 3: Implement.** `ending` also takes `UserDataError` (its `told`) and `QueryError`. A run's thread is named by what it is
  called. Closing the server, or its shutdown, stops the cloud's run first, then the syncs'.
- [ ] **Step 4:** They pass. Commit: `feat(web): run exports and imports beside the syncs`.

### Task 8: The *Cloud copies* page

**Files:** Create `src/steam_manager/web/cloud.py`, `web/templates/cloud.html`, `tests/steam_manager/web/test_cloud.py`; Modify
`web/app.py`, `web/__init__.py`, `web/templates/nav.html`.

**Interfaces:** Produces `cloud_routes(app: FastAPI, *, served: Mapping[int, WebProfile], templates: Jinja2Templates, context: Context, runs: Runs) -> Callable[[int], None]`, which gives back what forgets a removed profile's run and preview. `GET /p/<id>/cloud` (`no-store`)
and, under it, `POST` of JSON, names in the body:

| Route     | Body                                   | Answer                                                                     |
| --------- | -------------------------------------- | -------------------------------------------------------------------------- |
| `/add`    | `name`, `platform`, `target`, `preset` | `message`, what the command prints; 409 while a run of the profile goes on |
| `/rename` | `name`, `new`                          | the same, and 409 while its database is busy                               |
| `/preset` | `name`, `preset`                       | as `/add`                                                                  |
| `/remove` | `name`                                 | as `/rename`                                                               |

**The page**, top to bottom (its run comes with Task 10, **Export** and **Import** with Task 9):

1. `h1` *Cloud copies*, then `A cloud copy keeps your tracking statuses and custom lists in Notion or Google Sheets, beside the apps and columns a preset of the games picks. What reaches it, a Notion token or a Google service account's key, is on the Profile page.`,
   where *Profile page* is a link.
1. The run, above the copies so that its buttons are in sight.
1. The copies, one a line as *Statuses and lists* shows its sets: the name; `in Notion, last exported 2026-12-21 14:03:00 UTC`, or
   `never exported`; **Export** and **Import**; a box and **Rename**; a menu of presets and **Change preset**; and **Remove**, which asks
   `Remove the cloud copy Games? Its database stays in Notion; what steam-manager recorded of its exports goes.`, or the question
   alone of one never exported. With no copy, `No cloud copy yet.`
1. The form that adds one: *Name*, *Platform*, *Link* (`In Notion, a page shared with your connection, or a copy's database; in Google Sheets, a spreadsheet shared with the service account, or a copy's sheet.`), *Preset* and **Add**.

Every control has a label, or an `aria-label` naming its copy.

- [ ] **Step 1: Failing tests**, over `FakeNotion` through `serving`.
  - `test_the_page_lists_the_copies`: the line above, the copy's preset selected, `Cache-Control: no-store`, and the menu's link current.
  - `test_the_page_shows_a_copy_a_command_added`: `keep_copy` on disk while the server runs: the next request shows it.
  - `test_a_copy_whose_preset_is_gone_says_so`: its menu starts on `Couch (gone)`, which can't be sent.
  - `test_a_name_reads_as_text`: a copy called `<b>"x"'`: escaped in the text, the attributes and the question.
  - `test_add_says_what_the_command_says`: kept, `Added the cloud copy Games: its first export creates its database under the page.`; without
    a token, 400 `no Notion token is kept for <steamid>: run steam-manager notion keep`, nothing kept.
  - `test_a_copy_is_renamed_given_a_preset_and_removed`: each message, and the settings and the record after each.
  - `test_a_busy_database_changes_no_copy`: `write_locked` with `waiting_writer`: 409 `BUSY`, the settings as they were.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/web/test_cloud.py`: they fail.
- [ ] **Step 3: Implement.** The page reads `read_settings`, not the settings the server holds. `add` runs `hurried`, as the keys do. All four
  hold the profile with `changing_profile(runs, steamid)` and find it once held, so that no removal comes between. A refusal is
  `told`.
- [ ] **Step 4:** They pass. Commit: `feat(web): add, rename and remove cloud copies on a page`.

### Task 9: Previews, *Go ahead*, *Cancel* and *Stop*

**Files:** Modify `src/steam_manager/web/{cloud,app,profile}.py`; Test `tests/steam_manager/web/{test_cloud,test_profile}.py`, `conftest.py`
(`settled` takes the page, `serving` any fake, `gated_context` a store and a fake).

**Interfaces:** Produces, under `/p/<id>/cloud`: `POST /export` and `/import` (`name`) and `POST /go` (`number`), 202 with the run's state;
`POST /cancel` (`number`), `message` `Nothing was sent or changed.`; `POST /stop`, 204; `GET /progress`, the `RunState` and `asks: int | None`, the
number of the preview that waits, given once its run has ended. `profile_routes` takes `cloud_runs: Runs`, which a removal holds too, and
its `forget_sign_in` becomes `forget`, which also calls what `cloud_routes` gives back.

- [ ] **Step 1: Failing tests.**
  - `test_an_export_is_previewed_then_run`: `/export`: once settled, `what` is `preview`, the summary is `Export to Games:` then the command's
    lines, `asks` is a number, and Notion got no write. `/go`: `what` is `export`, `Export to Games:` then `Added 1 row.`, `asks` is `null`, and the
    database holds Portal 2.
  - `test_an_import_is_previewed_then_run`: a status edited in Notion: `Import from Games:`, the lines, then the app has it.
  - `test_a_preview_with_nothing_to_do_asks_nothing`: `asks` is `null`, and the record is there.
  - `test_go_ahead_runs_only_the_preview_it_names`: a replaced preview's number, and one never given: 409 `that preview is gone: export or import again`; nothing is sent, and the preview that waits still does.
  - `test_two_go_aheads_at_once_start_one_run`: two threads, one number: 202 and 409, each row sent once.
  - `test_cancel_drops_the_preview`: `idle`, and `/go` or `/cancel` with its number is then the same 409.
  - `test_a_copy_doesnt_change_while_a_run_goes_on`: 409 for `/add`, `/rename`, `/preset` and `/remove`, the settings as they were.
  - `test_a_change_of_the_copies_drops_the_preview`: after `/rename`, `asks` is `null` and the state `idle`; an export's result stays.
  - `test_a_preview_that_fails_says_what_to_do`: no token: code 1, `error: no Notion token is kept for <steamid>: run steam-manager notion keep`, `asks` `null`.
  - `test_an_export_starts_while_a_sync_runs`: 202 inside `syncing`, and the sync ends well.
  - `test_a_stopped_preview_changes_nothing`, and `test_closing_the_server_stops_an_export`: `app.state.close()` with the platform held.
  - `test_a_profile_isnt_removed_while_its_export_runs`: 409; and removed then added again, it has no run and no preview.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/web`: they fail.
- [ ] **Step 3: Implement.** `_Waiting(number: int, what: What, work: Work)`, a dictionary of them by SteamID and a lock, all made in
  `cloud_routes`. Numbers count from the start time in milliseconds, as the QR codes' do, so a restart repeats none. A preview's work
  first drops the one that waited; `/go` checks the number, starts the run and drops the preview under one hold of the lock, and keeps
  it when the run can't start.
- [ ] **Step 4:** They pass. Commit: `feat(web): export and import after a preview on the page`.

### Task 10: One script for both pages with a run

**Files:** Create `src/steam_manager/web/static/run.js`, `web/templates/run.html`; Modify `static/{sync,forms}.js`,
`templates/{sync,cloud}.html`, `static/app.css`; Test `tests/steam_manager/web/{test_syncs,test_cloud}.py`.

**Interfaces:** `run.js` takes from `sync.js` all but its two forms, and exports `error`, `show(state)`, `later()` and `poll()`. `<main>` gives it
`data-run` (`/p/<id>/sync` or `/p/<id>/cloud`), `data-idle` (`No sync has run since the server started.`, `Nothing is running.`) and `data-named` (`A sync or a Steam write`, `An export or an import`). `run.html` holds **Stop**, the state (`role="status"`), the parts, the summary, the notes and
the link to the Profile page.

- [ ] **Step 1: Failing tests.** `test_the_run_script_names_every_run` (every `What` is in `run.js`, as the Sync page's test had it) and
  `test_each_page_says_where_its_run_is` (the three attributes on both pages, `run.js` on both, `#asks` on the cloud's alone).
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/web`: they fail.
- [ ] **Step 3: Implement.** `run.js` calls the new runs `The preview`, `The export` and `The import`. While a preview waits it shows
  `#asks`, puts the number in its two forms, and says `The preview is ready: nothing is sent or changed until you go ahead.` When a run
  it showed running ends and asks nothing, a page with `#asks` loads again, once, for the time of the last export. The cloud page's
  run is hidden while nothing ran. `forms.js` also loads again a page brought back from memory that is marked `data-fresh`, as the
  cloud page is. Everything else on the page is a `form[data-post]`.
- [ ] **Step 4:** They pass. Commit: `feat(web): show a cloud copy's run and its preview`.

### Task 11: The Notion token and the Google key on the Profile page

**Files:** Modify `src/steam_manager/cloud/google.py`, `actions/keys.py`, `cli/google.py`, `web/profile.py`, `web/templates/profile.html`,
`web/static/forms.js`; Test their mirrors.

**Interfaces:** `read_key(content: str | bytes, named: str) -> ServiceKey` and `keep_google_key(context, steamid: int, content: str | bytes, *, named: str) -> str` replace those that took a path, which `google keep` now reads itself. `_checked_key` takes `said: Callable[[T], str]`, what
to say of what was kept, and answers it. Routes `POST /p/<id>/notion/keep` (`token`), `/notion/forget`, `/google/keep` (`key`, the file's
text) and `/google/forget`.

- [ ] **Step 1: Failing tests** (`test_profile.py` unless named).
  - `test_a_notion_token_is_kept_and_forgotten`: `Kept the Notion token, which reaches the workspace W.` (`Kept the Notion token.` when
    Notion names none), `Forgot the Notion token. Notion still accepts it until you revoke it.`, `No Notion token was kept.`; the
    page shows `notion_line`, never the token.
  - `test_a_google_key_is_kept_and_forgotten`: `Kept the service account's key. Share each spreadsheet with <email>, as an editor.`, `Forgot the service account's key. Google accepts it until you delete it in the Google Cloud console.`, `No service account's key was kept.`
  - `test_a_file_that_isnt_a_key_is_refused_unquoted`: another JSON file, a cut key, an empty file: 400 `the file isn't a service account's key: in the Google Cloud console, open the service account, then Keys, Add key, JSON`; nothing kept, and none of the
    file in the answer or the log.
  - `test_a_missing_key_file_is_named` (`cli/test_google.py`), as now: `can't read <path> (…)`.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/web/test_profile.py tests/steam_manager/cli tests/steam_manager/cloud/test_google.py`:
  they fail.
- [ ] **Step 3: Implement.** Two sections after IsThereAnyDeal's, like it: a password box, and `<input type="file" accept=".json,application/json">`. `forms.js`'s `fields` becomes async: its `FormData` is made before the first `await`, while the button is
  still enabled, and a chosen file becomes the text of its first 64 KB. A refusal empties file boxes too. The *Remove* section adds
  `Its cloud copies stay in Notion and Google Sheets.`
- [ ] **Step 4:** They pass. Commit: `feat(web): keep the Notion token and the Google key`.

### Task 12: Deleting a preset that copies export

**Files:** Modify `src/steam_manager/web/presets.py`, `web/static/presets.js`; Test `tests/steam_manager/web/test_presets.py`.

- [ ] **Step 1: Failing test.** `test_delete_asks_first_naming_the_copies`: without `apply`, `Delete the preset Couch?` and nothing deleted; with
  two copies on it, `Delete the preset Couch? The cloud copies Games and Phone export it: give them another preset before their next export.`, and for one, `The cloud copy Games exports it: give it another preset before its next export.`; with `apply`, deleted. A
  preset of that name on another grid, or of a chart, names no copy.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/web/test_presets.py`: it fails.
- [ ] **Step 3: Implement.** `delete` takes `apply: bool = False`. `presets.js` drops its own question and sends every action by `sendAsking`.
- [ ] **Step 4:** It passes, with the existing deletions sending `apply`. Commit: `feat(web): name the copies a deleted preset leaves`.

### Task 13: Docs

**Files:** `docs/usage/{web,cloud,profiles}.md`, the spec, the roadmap, `CHANGELOG.md`; `README.md` and `GLOSSARY.md` where they say less than the
browser now does.

- [ ] `web.md`: a *Cloud copies* section after *Statuses and lists*; Notion and Google Sheets in *A profile's page*; *Presets*' Delete. `cloud.md`:
  each step says where the page does it. The spec: what the server writes, the runs and their messages, who holds the settings
  lock, the keys, a profile's removal and the server's closing, the sentence that put copies on the Profile page.
- [ ] `just clean`, `just docs`. Commit: `docs: describe cloud copies in the browser`.

### PR B

- [ ] The checks below, then as PR A. After the merge: report the rulings and their cost if wrong, carry the deferred minors into the
  roadmap, delete the ledger.

## Verification

- **Each PR:** `just check`, `just clean`, `just docs`; `git diff main...HEAD | wc -c` under 150,000.
- **The pages, in Chrome and in Firefox** (Playwright, Chrome's page memory on), over the tests' fake platform: export, preview,
  reload, Go ahead; Cancel; Stop during a preview and an export; Back to the page before and after a run; a stale Go ahead in a
  second tab; the whole flow by keyboard alone; a right and a wrong key file; a preset deleted with one question; and the Sync page,
  which must start, show and stop a sync as before.
- **Live, once, before PR B merges:** a copy of a real profile in a scratch home, served from the worktree, against the test page and
  the test spreadsheet. In the browser: keep the token and the key, add a copy on each platform, export, edit a status there, import,
  rename, change the preset, export, remove; then forget the token and the key, since the credential store is the real one. So is the
  sign-in: on the Profile page only those two are touched, and nothing on the Sync page, a grid or an app's page.
