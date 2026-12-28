# Library Collections (milestone 6) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with
> test-driven development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the user filters their games by the library collections they keep in the Steam client.

**Architecture:** a new step of the sync, `collections`, reads the client's file through
`steam/library_collections.py` and archives the collections as one answer. The loader turns that
answer into the table `library_collection_app`, from which `v_games` lists each app's collections.
Where Steam's folder can be is passed in, as the clock and the credential store are. Two pull
requests: **A**, the overdue minors (Task 1); **B**, the collections (Tasks 2 to 6).

**Tech stack:** nothing new.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Library collections
(milestone 6)* (normative; the owner approved the design on 2026-12-28).
**Roadmap:** `docs/superpowers/plans/README.md`, *Library collections* and *Deferred minors*.

## Context

What throwaway checks showed on 2026-12-28, with nothing asked of Steam:

- **The models of Task 2 read a real file whole**, in about a millisecond, with no field left over.
  An entry with neither `value` nor `is_deleted` got through, so its model has to refuse that
  itself.
- **Pydantic reads the file's outer list too**, as `list[tuple[str, JsonValue]]`, and tells what is
  wrong by its place and type, as the loader does of an answer.
- **Of the 15,964 DLC with a name in a whole catalog**, 38 say `the art of`: 33 are artbooks, 4 are
  recipe packs of one series, which say `expansion` too, and 1 is a campaign, which says so. The
  roadmap's other words are less clear. `music pack` and `song pack` (142) are mostly songs to play,
  or music for game makers; `ebook` (14) is also in the name of a game with DLC to play; and
  `bonus content` (28) is extras and quests alike.

### Builder's calls (say so if you disagree with one)

- **Four deferred minors are two stages old**, so they are settled first: one is fixed, two are
  fixed in part, and one is deleted, for the reasons in Task 1. The other minors and the owed items
  sit in code this stage doesn't touch, but for one that Task 1 deletes too.
- **`Context` says where Steam's folder can be, by default nowhere**, and only `main` gives it the
  real places. So a test that says nothing of it reads no file, rather than the tester's own.
- **Only `id` and `name` have to be in a collection.** The client writes nothing else of the one that
  Steam makes for EA Play, which gives no row; `added` was asked for too until the review found that
  one. A field that is there has to be of its type.
- **Two collections of one name stay two**: an app in both shows the name twice, and the header
  offers it once.
- **Every sync loads the collections again**, changed or not, since the answer is dated when the
  file is read. Reading it takes milliseconds; the load, 0.4 s with 10,000 invented apps and 5 s with
  228,000, as the review measured. Only a sync that found nothing else new had no load before.

## Global Constraints

- The step only reads Steam's folder. It asks no server anything and signs in to nothing, and the
  code stays 0 whatever it finds.
- No test reads the tester's own Steam or registry.
- What is wrong with the file is told by place and type, never with what the file says; and the
  file by its name, never its folder.
- The glossary's terms: **library collection** (never category, list or folder), **account app**.
- `CLAUDE.md`'s rules: test first, each test seen failing; Sphinx docstrings; every new module has
  an `__all__`; tests mirror `src/`; the spec changes with the behaviour.
- The repository is public: no count, name or id of a real account's collections in it. Fixtures
  are invented. Real files and databases are opened read-only, or copied to a scratch home.
- Each pull request: `just check`, a fresh docs build, under 2,500 changed lines, one fresh
  reviewer on Opus, merged by rebase on green CI. A release waits for the owner's word.

## Review Focus

1. **The file is cut short**, as while Steam writes it, or changes shape with an update of Steam.
   Nothing read before is lost, the summary names the file, and the next sync reads it again. Task
   5: `test_a_file_cut_short_keeps_what_was_read`.
1. **Another computer, or a Steam that only another account uses.** The sync says that it found
   none, and what an earlier one read stays. Task 5: `test_finding_no_collections_keeps_the_rows`.
1. **A collection renamed, emptied or deleted in Steam.** The next sync leaves nothing of it
   behind. Task 2: `test_library_collections_are_replaced_whole`.
1. **A name as people type them**: with a quote, a comma or HTML, or the same as another
   collection's. It shows and filters as typed. Task 3:
   `test_a_collections_name_filters_as_it_was_typed`.
1. **An id that is no app of the store**: a non-Steam game's, one listed twice, or one that no
   source names. None stops the load. Task 2: `test_a_collection_can_hold_any_id`.

______________________________________________________________________

## PR A: the overdue minors (`fix/bundle-advisor-minors`, from `main`)

### Task 1: What the bundle advisor left

**Files:** modify `web/static/run.js`, `cli/cloud.py`, `db/reports/missing_dlc.py`, the spec, the
roadmap, `CHANGELOG.md`; test `tests/steam_manager/cli/test_cloud.py` and
`tests/steam_manager/db/reports/test_missing_dlc.py`.

- [ ] **A preview's `0`:** in `run.js`, a part without a total that has counted nothing shows no
  number while it goes on; its bar moves already. No test runs the scripts, so call the exported
  `show` in Chrome and in Firefox, on the *Cloud copies* page, with such a part going on, ended and
  failed: nothing, `done` and `failed`. Commit:
  `fix(web): show no number before a part counts anything`.
- [ ] **A long read in the commands:** `export` and `import_` get their preview under
  `showing(stderr_progress(self._context), "reading the copy", None)`. The export's run keeps a
  progress of its own, as one used twice would draw the first bar again. The two tests of a run
  with nothing to do, `…_says_so_alone`, change first: standard error is `reading the copy: done`.
  So do those that compare all of standard error, where `reading the copy: failed` now comes before
  the `error:` line of a preview that is refused. Commit:
  `fix(cloud): show that a command reads the copy`.
- [ ] **Artbooks that count as missing DLC:** a name with `the art of` is an artbook's, unless it says
  `campaign` or `expansion` too: in `missing_dlc.py`, the spec and the test. Commit: `fix(reports): count no artbook called "The Art of" as missing DLC`.
- [ ] Delete the roadmap's list of the bundle advisor's part 1, and say in the commit why the rest
  goes unfixed. `done` after a Stop: the server can't tell a part cut short from one that ended,
  and the line above says that the preview stopped. `(not fetched yet)` of an app that a sync
  fetched: no database seen has one. The other words: the figures above. Delete one of part 2's as
  well, on a package that Steam doesn't sell at home: none had a price in a whole catalog. Commit:
  `docs(plans): settle the bundle advisor's first minors`.
- [ ] Open pull request A, review, merge.

______________________________________________________________________

## PR B: the library collections (`feat/library-collections`, rebased on A)

### Task 2: From the answer to rows

**Files:** create `tests/fixtures/steam/account/library_collections.json`; modify `answers.py`,
`steam/models/base.py`, `steam/models/account.py`, `db/schema/account.py`, `loader/account.py`,
`loader/__init__.py`, the spec (the kinds of answers, the tables, what is read and not stored);
test `test_answers.py`, `steam/models/test_base.py`, `steam/models/test_account.py`,
`db/schema/test_base.py`, `loader/test_account.py`, `loader/test___init__.py`.

**Produces:**

```python
Kind.LIBRARY_COLLECTIONS = "library_collections"  # answers.py, the last

def invalid_fields(error: ValidationError) -> str  # steam/models/base.py: the loader's _reason

class LibraryCollection(SteamModel):  # steam/models/account.py
    id: str
    name: str
    added: tuple[int, ...] = ()
    removed: tuple[int, ...] = ()
    filterSpec: Mapping[str, JsonValue] | None = None

class LibraryCollectionEntry(SteamModel):  # refused unless it has value or is_deleted, not both
    key: str | None = None
    timestamp: int | None = None
    version: str | None = None
    value: Json[LibraryCollection] | None = None
    is_deleted: bool = False
    conflictResolutionMethod: str | None = None
    strMethodId: str | None = None

class LibraryCollectionsAnswer(SteamModel):
    entries: tuple[LibraryCollectionEntry, ...]

class LibraryCollectionApp(SteamBase):  # db/schema/account.py: library_collection_app
    appid: Mapped[int]  # with collectionid, the key
    collectionid: Mapped[str]
    collection: Mapped[str]

def library_collections(  # loader/account.py
    answer: LibraryCollectionsAnswer, rows: Rows, findings: Findings
) -> None
```

- [ ] Write the fixture, `{"entries": [...]}`, all invented: `Co-op` (`uc-AAAAAAAAAAAA`: 550, 620)
  with every field of the spec's example, `Favorites` (`favorite`: 620) without the two that can be
  missing, `Short` (`uc-BBBBBBBBBBBB`: 400), which has a `filterSpec`, and a deleted
  `from-tag-RPG`.
- [ ] Write the tests:

```python
# steam/models/test_account.py; the fixture also joins those whose models leave no field unknown
@pytest.mark.parametrize("entry", [...])  # neither, a null value alone, and both
def test_an_entry_has_a_collection_or_is_deleted(...) -> None:  # ValidationError

# steam/models/test_base.py
def test_invalid_fields_tells_the_place_and_the_type() -> None:
    # "entries.0.value.name: missing"; at the top, "answer: json_invalid"; never a value sent

# loader/test_account.py
def test_library_collections_give_a_row_per_app() -> None:
    # (550, "uc-AAAAAAAAAAAA", "Co-op"), (620, "uc-AAAAAAAAAAAA", "Co-op"),
    # (620, "favorite", "Favorites"): nothing of Short, and no field unknown
def test_a_new_field_of_a_collection_is_reported() -> None:
    # "library_collections.entries[].value.colour", and the rows are there all the same

# loader/test___init__.py; the fixture joins signed_in and ACCOUNT_TABLES, and the malformed
# answers gain {"entries": [{}]}, skipped for "entries.0: value_error"
def test_library_collections_are_replaced_whole(...) -> None:
    # then Co-op holds 620 alone, as "Together", and Favorites is deleted: that one row is left
def test_a_collection_can_hold_any_id(...) -> None:
    # added [620, 620, 99, 0, 2147483648]: 99 and 620, once each; 99 gets a blank row in app
```

- [ ] See them fail, then implement. Ids outside 1 to 2147483647 make no row. The table is filled
  by `_replace_list`, after the licenses. The tests pass. Commit:
  `feat(loader): store the account's library collections`.

### Task 3: The column

**Files:** modify `db/reports/store_columns.py`, `db/reports/games.py`, `browse/grid.py`, the spec
(the last columns of `v_games`, the lists of the web interface, the comma that a name can now hold
in a cloud copy); test `db/reports/test_games.py`, `browse/test_grid.py`.

**Consumes:** `LibraryCollectionApp`. **Produces**, beside `wishlist_categories` and shaped as it
is: `library_collections(appid: SQLColumnExpression[int]) -> ColumnElement[str | None]` in
`store_columns.py`.

- [ ] Write the tests:

```python
# db/reports/test_games.py
def test_games_lists_the_library_collections(...) -> None:
    # 620 in Favorites and Co-op: '["Co-op","Favorites"]'; 400 in none: None
    # the column follows wishlist_categories, and v_wishlist has none

# browse/test_grid.py
def test_owned_alone_shows_the_library_collections() -> None:
    # after last_playtime; in no default columns and no other built-in preset
@pytest.mark.parametrize("name", ["Co-op, later", 'The "best"', "it's <b>x</b>", "já zerei"])
def test_a_collections_name_filters_as_it_was_typed(...) -> None:
    # two collections of that name, 620 in both and 400 in one: list_values gives it once, and
    # the header filter's SQL for it keeps 400 and 620
```

- [ ] See them fail, then implement: `LIST_COLUMNS` and the preset *Owned* take the column. The
  tests pass. Commit: `feat(reports): list the library collections of each game`.

### Task 4: The file

**Files:** create `src/steam_manager/steam/library_collections.py`,
`tests/steam_manager/steam/test_library_collections.py` and `tests/steam_manager/_steam_folder.py`.

**Consumes:** `invalid_fields` and `LibraryCollectionsAnswer`, from Task 2. **Produces:**

```python
class CollectionsFileError(Exception)  # "cloud-storage-namespace-1.json: <what is wrong>"
def steam_folders() -> list[Path]  # where Steam's folder can be, whether it is there or not
def library_collections(folders: Iterable[Path], steamid: int) -> Answer | None
    # None when no folder has the account's file, or when the file has no collection

# tests/steam_manager/_steam_folder.py
def keep_file(folder: Path, steamid: int, content: str | None = None) -> Path
    # writes the account's file in a Steam folder: by default, the fixture's entries as pairs,
    # and one pair of the client's own that is no collection
```

- [ ] Write the tests:

```python
def test_the_accounts_collections_are_read(...) -> None:
    # beside another account's file, after a folder that isn't there: an answer of "steam", keyed
    # by the SteamID64, in no country, dated now, whose body is the fixture's
def test_of_several_files_the_last_written_is_read(...) -> None:  # whichever folder comes first
def test_nothing_to_read_gives_no_answer(...) -> None:
    # no folder; another account's file alone; "[]"; no key of a collection; all of them deleted
@pytest.mark.parametrize(("content", "why"), [
    ('[["user-collections.uc-A", {"key"', "answer: json_invalid"), ("{}", "answer: list_type"),
    (..., "entries.0.value: json_invalid"), (..., "entries.0.value.name: missing"),
    (..., "entries.0.value.added.0: int_parsing"), (..., "entries.0: value_error"),
])
def test_a_file_of_another_shape_is_refused(...) -> None:
def test_a_file_that_cant_be_opened_is_refused(...) -> None:
    # reading it raises PermissionError(13, "Permission denied"): that text, and no folder
def test_the_registry_tells_where_steam_is_on_windows(...) -> None:
    # a stand-in for winreg: [Path("c:/games/steam")] from SteamPath; no such key: []
@pytest.mark.parametrize(("platform", "places"), [("darwin", ...), ("linux", ...)])
def test_steam_has_its_usual_places_elsewhere(...) -> None:  # the spec's, under a patched home
```

- [ ] See them fail, then implement. `winreg` is imported at the top of the module, under
  `if sys.platform == "win32":`, so that a test can put its stand-in there on any system. The
  answer comes from `item_answer`, and its own body is validated, as the loader will. The tests
  pass, and `steam_folders` finds the real folder here. Commit:
  `feat(steam): read the library collections of the client`.

### Task 5: The step

**Files:** modify `sync.py`, `actions/context.py`, `actions/sync.py`, `cli/__init__.py`, the
docstrings of `MAX_AGES` in `profiles.py` and of `status` in `cli/database.py`,
`docs/usage/sync.md`, `docs/usage/profiles.md`, the spec (the order of the steps, the command's,
the parts, the maximum ages, what `-` means in `status`); test `test_sync.py`,
`actions/test_sync.py`, `cli/conftest.py`, `cli/test_sync.py`, `cli/test___init__.py`,
`cli/test_database.py`, `test_profiles.py`.

**Consumes:** `steam_folders`, `library_collections`, `CollectionsFileError` and `keep_file`, from
Task 4. **Produces:**

```python
Step.COLLECTIONS = "collections"  # after LICENSES
SyncReport.uncollected: bool = False  # the step ran and found none of the account's collections
async def sync(..., steam_folders: Iterable[Path] = ()) -> SyncReport
Context.steam_folders: Callable[[], Iterable[Path]] = tuple  # nowhere
def make_app(..., steam_folders: Callable[[], Iterable[Path]]) -> App
    # required, as the rest: main passes the real ones, the Run fixture those a test gives it
```

- [ ] Write the tests:

```python
# test_sync.py
def test_the_collections_are_read_without_a_request(...) -> None:
    # that step alone, without a token: the rows, nothing asked, the part "collections" ended
    # without a total; a second sync, at once, reads what the file says by then
def test_a_file_cut_short_keeps_what_was_read(...) -> None:
    # failed: ["cloud-storage-namespace-1.json: answer: json_invalid"], and the part too; the rows
    # and the archived answer as they were; the file whole again: the next sync reads it
def test_finding_no_collections_keeps_the_rows(...) -> None:  # uncollected, and nothing failed
def test_being_in_a_collection_makes_no_account_app(...) -> None:
    # 99, in a collection alone, shows in v_games, and no request of app-info or apps names it

# actions/test_sync.py
def test_a_sync_of_chosen_apps_reads_no_collections(...) -> None:

# cli/test_sync.py
def test_a_sync_says_when_it_finds_no_collections(...) -> None:
    # "Library collections: found none of this account's in a Steam client on this computer."
    # after the "Licenses:" line and before "IGDB:"; the code is 0, also of that step alone
def test_a_sync_says_which_file_it_cant_read(...) -> None:  # its "Failed:" line; the code is 0

# cli/test___init__.py
def test_main_looks_for_the_steam_of_this_computer(...) -> None:
    # steam_manager.cli.steam_folders patched to a folder with the file: sync collections has it
```

- [ ] In the tests there are: the steps run in the order of `Step`, this one after `licenses`;
  `status` shows `-` for the kind; a maximum age for it is refused; and the summary of every whole
  sync gains the line.
- [ ] See them fail, then implement. `_PER_APP`, `_SIGNED_IN` and `_TOKENED` stay as they are, so
  that every profile runs the step and nobody is signed in for it. The docs give the step, the `-`
  and both lines of the summary. The tests pass. Commit:
  `feat(sync): read the library collections`.

### Task 6: Docs, the real data and the browsers

- [ ] Docs: *Library collections* in `docs/usage/reports.md`, after *Tracking statuses and custom
  lists*: whose they are, how old, what has none (a dynamic collection, a non-Steam game), that
  *Favorites* and *Hidden* go by the client's language, and what a profile that isn't signed in
  does; the lists and *Owned* in `docs/usage/web.md`; the copy that uses *Owned*, *Hidden*
  included, in `docs/usage/cloud.md`; the README; and the changelog, with the rebuild on the first
  open. Commit: `docs: explain the library collections`.
- [ ] On a copy of a real profile in a scratch home: the first open rebuilds the Steam tables;
  `steam-manager sync collections`, which asks no server anything; then `v_games` against a script
  that reads the file with `json` alone: the same apps in each collection. The first page of
  `v_games` gains at most 50 ms, or the query changes.
- [ ] In Chrome and in Firefox, on that copy: choose a collection under the header in *Owned*; show
  the column with **Columns** elsewhere; Back, reload and a bookmark; and run the step alone from
  the *Sync* page.
- [ ] Open pull request B, with the design and this plan in it, review, merge. Then the roadmap's
  row gets its pull requests.
