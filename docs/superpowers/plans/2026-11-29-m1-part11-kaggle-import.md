# Milestone 1, part 11: the Kaggle import — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `steam-manager catalog import <folder>` fills a profile with the full catalog from the steam-games Kaggle notebook's output: about 205k full store items and the exact review totals. It takes minutes, where `catalog fetch --full` takes hours. Older imported answers never overwrite fresher shared rows.

**Architecture:**

- The import is a source named `kaggle`. It writes raw answers to the archive, and the existing loader turns them into rows (ADR 0002).
  - Each JSONL record's `store_item` becomes an ordinary `store_item` answer.
  - Each exact CSV row becomes a new `review_totals` answer.
  - Both are dated by their file's modification time.
- The loader learns two things:
  - Shared rows remember their answer's fetch time, and only a newer answer replaces them.
  - Kaggle's exact totals apply when they are newer than Steam's.

**Tech stack:** stdlib only (`gzip`, `csv`, `json`); no new dependency.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, sections *Sources* (Kaggle files), *Raw archive*, *Loader* and *Commands*. Roadmap: `docs/superpowers/plans/README.md`, part 11, and its owed items under **Kaggle import**.

## Context

Part 10 shipped the CLI. Part 11 is the Kaggle import the spec names (`catalog import <folder>`).

The notebook (`D:\ivanl\git\steam-collection\steam-games\steam-games.ipynb`) writes three files:

- `steam_games_raw.jsonl.gz`: one line per app, `{"appid", "store_item", "is_listed", "store_country"}`.
  - `store_item` is Steam's own item from a BR Query, or from a US or BR GetItems call with the same data request as ours (`FULL_DATA_REQUEST`).
  - The notebook overwrote the item's `appid` with its `id`, because Steam sends 0 for delisted apps.
- `steam_games.csv`: one row per app, holding `review_count`, `positive`, `negative` and `counts_exact` (`True`/`False`) among many columns.
- `steam_lookups.json`.

The roadmap owes three decisions to this stage:

- shared rows take the last loaded answer's values;
- exact review counts come from the source `steam` only;
- what to do with a record's `is_listed`.

## Decisions

**The owner's (2026-11-29):**

- A record's `is_listed` isn't stored. `app.is_listed` follows the profile's own listings only.
- `steam_lookups.json` isn't read. A sync's lookups step names tags and categories (two requests), and its genres step names the genres imported apps reference.
- Shared rows are guarded by fetch time:
  - `offer`, `offer_price`, `creator` and `trailer` get a `fetched_at` column.
  - A newer answer replaces values and an offer's groups; an older one only adds what's missing.
  - The schema change reloads everything once.
- Two pull requests: A, the guard; B, the import.

**The builder's calls:**

- **Raw file:**
  - Required; the CSV is optional. Without the CSV there are no exact totals, and the summary says so.
  - A raw answer: source `kaggle`, kind `store_item`, key `str(appid)`, country `store_country`, body `json.dumps(store_item, ensure_ascii=False)`.
  - Its fetch time is the file's `st_mtime` in UTC.
- **CSV:**
  - Rows with `counts_exact == "True"` and `int(review_count) > 100` become `review_totals` answers: key `str(appid)`, country `""`.
  - The body is `{"positive": <as sent>, "negative": <as sent>}`: the row's own text, so the archive keeps what the file says.
  - Rows at or under 100 reviews follow from the store item already, and estimated rows add nothing.
- **Exact totals:** Kaggle's totals apply only when their stamp is newer than every Steam `app_reviews` stamp of the app; otherwise Steam's choice stands.
- **Batches and re-imports:**
  - Answers are put in batches of `IMPORT_BATCH = 1000`.
  - The archive's "latest" rule makes a re-import of the same files replace nothing, and a newer file replace the older answers.
- **Lines that don't fit:**
  - A raw line that isn't JSON, lacks `store_item` or `store_country`, has a `store_country` that isn't two capital letters, or an `appid` that isn't its item's `id`, is skipped.
  - Each skip is named as `<file> line <n>: <reason>`, and the import goes on.
  - A gzip that ends early, or isn't gzip, ends the import with `ImportInputError`. The batches already put stay and load at the next open.
  - A CSV missing any of `appid`, `review_count`, `positive`, `negative` or `counts_exact` is refused before anything is archived.
- **Offers:** an offer row keeps the latest writer's `fetched_at`, from any country.
  - A newer answer merges as today: home overwrites; abroad fills blanks in `COUNTRY_DEPENDENT` columns.
  - An older answer only fills blanks.
  - Edge: an abroad answer that filled a country-dependent blank keeps it against an older home answer. Ledger it.
- **`fetched_at` format:** ISO text in UTC with microseconds, as the load's stamps (`_STAMP`) and `loaded_answer` hold it, so it passes through unconverted and text order is time order. (Ruled in A1: the plan first said integer microseconds, the archive file's own form.)
  - A blank parent row has `NULL`, which counts as oldest.
  - A row written with no time (a test's `write()`) counts as older than any timed row, which keeps today's behaviour for untimed writes.
- **Staleness:** a sync reads only source `steam`'s times (`archive.fetched_at(STEAM, …)` in `sync.py:205`), so an import never makes a sync or `catalog fetch` skip an app. No change is needed; B2 pins it with a test.
- **Where the code lives:**
  - `src/steam_manager/kaggle.py` holds the source: its name, the file names, the review-totals model, the reader and `import_catalog`.
  - `loader/__init__.py` imports the model from it, so `kaggle.py` imports `load` with `lazy from` to break the cycle. Ledger it.
- **The command** lives on the existing `catalog` sub-app in `cli/sync.py`, as `catalog import`.
  - The summary lists skipped lines up to 10, then `…and N more`.
  - Exit 0 when the import finished, skipped lines included; 1 on `ImportInputError` or a missing folder.

## Global Constraints

- **CLAUDE.md rules all apply:**
  - test first, each test seen failing;
  - full typing;
  - Sphinx docstrings, with an attribute docstring for every field and column;
  - `tests/` mirrors `src/`;
  - an `__all__` in every new module;
  - suppression comments name the rule and give a reason;
  - Conventional Commits with a body;
  - GLOSSARY terms.
- **"Report, don't drop":** the model of a Kaggle answer reports undeclared fields (`SteamModel`), and the loader checks them with `findings.rest`.
- **No global mutable state.** Keep csv's default field limit: the live import confirms the main CSV fits it, since long text lives in `steam_media_and_text.csv`.
- **Each pull request:**
  - is never a draft;
  - stays under 150,000 diff characters;
  - passes `just check` and `just docs` before it opens.
- **Merges** are by rebase on green CI, after one fresh review on the most capable model and one fix pass. Sourcery gets one round; its budget may be spent until about 11-30.

## Review Focus

1. **An older answer loaded after a newer one** never overwrites a shared row's values or an offer's groups, within one load (two apps of a batch) or across loads (Task A1).
1. **Importing the same files again** replaces no answer, and the next open loads nothing (Task B2: `test_importing_again_changes_nothing`).
1. **A line that isn't the notebook's** (not JSON, no `store_item`, an appid that isn't its id, a bad country) is skipped and named, and the import goes on (Task B2).
1. **A raw file cut short**, as a stopped download leaves it, ends the import with an error naming the file. What was archived stays (Task B2: `test_a_cut_short_file_is_an_error`).
1. **A CSV without the notebook's columns** is refused before anything is archived (Task B2: `test_a_csv_without_the_columns_is_refused_first`).

______________________________________________________________________

## PR A: shared rows by fetch time (`feat/kaggle-import`, which already holds f040c1d, the CLAUDE.md note)

### Task A1: The guard (`db/schema`, `loader/write.py`, `loader/__init__.py`)

**Files:**

- `src/steam_manager/db/schema/offers.py`, `creators.py`, `media.py`
- `src/steam_manager/loader/write.py`
- `src/steam_manager/loader/__init__.py`
- Tests: `tests/steam_manager/loader/test_write.py`, `test___init__.py`

**Interfaces — produces:**

- `fetched_at: Mapped[str | None]` on `Offer`, `OfferPrice`, `Creator` and `Trailer`. Its docstring: "When the answer that last wrote it was fetched, as the load's stamps give it; `None` for a blank row."

- `Writer.apps(self, batch: Sequence[tuple[Described, str, str]]) -> None`. Each item is an app's rows, the country that sent them, and the answer's `fetched_at` (the stamp's text).

  - `_Load._write` passes `stamp.fetched_at`.
  - The existing tests' `apps([(d, "BR")])` calls gain a time.

- [ ] **Step 1: failing tests** (`test_write.py`, which gets the times `OLD: Final = "2026-11-01T00:00:00.000000+00:00"` and `NEW: Final = "2026-11-28T00:00:00.000000+00:00"`).

  - `test_an_older_answer_only_fills_a_shared_rows_blanks`:
    - Write a trailer, a creator and an offer price from `NEW` with a name and no `screenshot_small`.
    - Then write them from `OLD` with another name and a `screenshot_small`.
    - Stored: `NEW`'s name, `OLD`'s screenshot, and `fetched_at == NEW`.
  - `test_a_newer_answer_replaces_a_shared_row`: `OLD`, then `NEW` with the name changed and `screenshot_small=None`. Stored: `NEW`'s values, the screenshot cleared, as `OR REPLACE` did.
  - `test_an_older_answer_keeps_an_offers_groups`:
    - `NEW` with a BR discount, then `OLD` without one: the discount stays.
    - Same for `offer_app`, and for `offer_category`, which is guarded by `offer.fetched_at`.
  - `test_the_newest_in_a_batch_wins_a_shared_row`: one `apps()` call where two apps share a trailer, the `NEW` one first and the `OLD` one second. Stored: `NEW`'s values.
  - `test_an_older_home_answer_only_fills_an_offers_blanks`: `NEW` home name "A", then `OLD` home name "B" plus a `type` that `NEW` left blank. Stored: `("A", <OLD's type>)`.
  - The existing `test_home_offer_fields_overwrite_and_others_fill_blanks` still passes: untimed writes behave as before.
  - `test___init__.py`: `test_an_older_imported_answer_keeps_a_fresh_price`.
    - Archive app 620's item from source `steam` at `AT` with bundle X's BR price, and load.
    - Then archive another app's item from source `kaggle` at `AT - 30 days`, with bundle X's BR price changed, and load again.
    - `offer_price` for X still holds the first price.

- [ ] **Step 2:** run them and see each fail.

- [ ] **Step 3: implement.**

  - The four `fetched_at` columns. The fingerprint changes, so `ensure_steam_schema` recreates the tables.
  - `apps()` stamps each guarded row (`offer`, `offer_price`, `creator`, `trailer`) with its answer's `fetched_at`. `_GUARDED = frozenset({"offer_price", "creator", "trailer"})` leaves `_REPLACED` for an upsert. Each non-key column is set to `CASE WHEN <newer> THEN excluded.col ELSE coalesce(col, excluded.col) END`, and `fetched_at` to the newer of the two. Here `<newer>` is `old.fetched_at IS NULL OR excluded.fetched_at >= old.fetched_at`.
  - `_offers` wraps today's merge in the same `CASE`; when older, every column is `coalesce(old, new)`.
  - `_groups` carries each group's answer time. Within a batch the newest group per key wins. Before replacing, it reads the guard's stored `fetched_at` in chunks: `offer_price` for `offer_discount`, `offer` for `offer_app`, `offer_category` and `offer_content_descriptor` (ruled in A1: an included offer names its apps in a country without always quoting a price there, but always writes the offer). It replaces only the groups whose answer is at least as new; the parents are written first, so the comparison is against the newer of the two.
  - Check that no report selects these tables with `*`, so `fetched_at` never reaches a view.

- [ ] **Step 4:** pass, then commit `feat(loader): keep a shared row's newest values, by fetch time`.

### Task A2: Docs and PR A

- [ ] **Spec, *Loader*:**
  - The shared-row rule, replacing "takes the last loaded answer's values".
  - The four columns.
  - The offer edge, as a builder's call.
- [ ] **README:**
  - Strike the owed "shared row" item.
  - Part 11 row: "(in progress: two pull requests, the fetch-time guard, the import)".
- [ ] **CHANGELOG:** "Loader: a row apps share keeps the newest answer's values; this release reloads the database once".
- [ ] **Commit this plan** as `docs/superpowers/plans/2026-11-29-m1-part11-kaggle-import.md`.
- [ ] **Gates:** `just check`, `just docs`, and a diff-size check.
- [ ] **Live check:** open a copy of `scratchpad/smoke-b` (205,827 apps). Time the one-off reload, then check that a second open is instant.
- [ ] **Ship:** open PR A, wait for green CI, run one fresh review, make one fix pass, record the review in the README, and merge by rebase.

## PR B: the import (`feat/kaggle-import-b`, cut from main after A)

### Task B1: Kaggle's exact totals in the loader (`answers.py`, `kaggle.py`, `loader`)

**Interfaces — produces:**

- `Kind.REVIEW_TOTALS = "review_totals"`, documented as "An app's exact positive and negative review totals, as an import carries them."

- In `src/steam_manager/kaggle.py`:

  - `KAGGLE: Final = "kaggle"`
  - `RAW_FILE: Final = "steam_games_raw.jsonl.gz"`
  - `GAMES_FILE: Final = "steam_games.csv"`
  - `class ReviewTotalsAnswer(SteamModel)`, with `positive: int | None = None` and `negative: int | None = None`.

- `review_total(..., imported: tuple[int, int] | None = None, ...)` in `loader/reviews.py`: when given, these are the exact counts, `counts_exact=True`.

- `_Load._imported(self, appids: Collection[int]) -> dict[int, tuple[int, int]]`: the Kaggle totals newer than every Steam `app_reviews` stamp of their app. `_totals` also targets apps whose `review_totals` stamps changed.

- [ ] **Step 1: failing tests** (`loader/test___init__.py`, `loader/test_reviews.py`, `test_kaggle.py`).

  - `test_imported_totals_newer_than_steams_win`: Steam's `app_reviews` for 620 at `AT - 30 days` and Kaggle's `review_totals` at `AT`. `app_review_total` gets Kaggle's numbers, exact.
  - `test_steams_newer_totals_stand`: the same with the times swapped. Steam's numbers stand.
  - `test_imported_totals_alone_are_exact`: only Kaggle's answer; its numbers, exact.
  - `test_an_imported_totals_field_nothing_declares_is_reported`: `{"positive": "5", "negative": "1", "x": 1}`. `report.unknown["review_totals.x"] == 1`.
  - `test_review_totals_model_reads_text_counts`: `ReviewTotalsAnswer.model_validate_json('{"positive": "305472", "negative": "4100"}')` gives ints, and `unknown_fields(...) == []`.

- [ ] **Step 2:** run them and see each fail.

- [ ] **Step 3: implement**, as in the Interfaces.

- [ ] **Step 4:** pass, then commit `feat(loader): take an import's exact review totals when newer`.

### Task B2: The import (`kaggle.py`)

**Interfaces — produces** (in `kaggle.py`):

- `IMPORT_BATCH: Final = 1000`

- `class ImportInputError(ValueError)`: the folder, the raw file, a cut-short gzip, or the CSV's columns, named in its message.

- `@dataclass class ImportReport`, with attribute docstrings:

  - `imported: Counter[str]`: answers by `"<kind> <country>"`, `"review_totals"` for the CSV's;
  - `skipped: list[str]`;
  - `load: LoadReport`.

- `import_catalog(profile: OpenProfile, folder: Path, *, progress: Progress = QUIET) -> ImportReport`:

  - checks the inputs;
  - archives the raw file under the part `"Kaggle store items"` (total `None`, advanced per batch);
  - archives the CSV under `"Kaggle review totals"`;
  - then loads under `"loading"`.

- [ ] **Step 1: failing tests** (`tests/steam_manager/test_kaggle.py`).

  - The fixtures write a small folder in `tmp_path`:
    - The gzip holds records built as the notebook builds them: `{"appid", "store_item": {**item, "appid": id}, "is_listed", "store_country"}`, from `store_item/620-BR.json` and `570-BR.json`, plus one as `US`.
    - The CSV header is `appid,name,review_count,percent_positive,positive,negative,counts_exact`.
    - `os.utime` sets the files' times.
  - `test_each_record_becomes_a_store_item_answer`:
    - The archive holds `kaggle/store_item/620/BR` dated by the file's time.
    - Its body has the record's `store_item`, with no `is_listed` or `store_country`.
    - `report.imported == {"store_item BR": 2, "store_item US": 1, "review_totals": 1}`.
  - `test_only_exact_rows_above_100_reviews_import`: rows with 50 reviews exact, 5,000 estimated, and 5,000 exact. Only the last is archived, with the row's own text.
  - `test_the_import_loads_the_profile`: after the import, `app` holds 620 with its name, and `app_review_total` holds the CSV's numbers.
  - `test_importing_again_changes_nothing` (Review Focus 2): the second import's `load` report is empty, and no stamp's time changed.
  - `test_a_newer_file_replaces_the_answers`: the same records with a later time and a changed name. The app's name follows.
  - `test_lines_that_arent_the_notebooks_are_skipped` (Review Focus 3):
    - the lines are: not JSON, no `store_item`, `appid` 1 with `store_item.id` 2, `store_country` `"usa"`;
    - each is named in `skipped` as `steam_games_raw.jsonl.gz line <n>: <reason>`;
    - the good lines import.
  - `test_a_cut_short_file_is_an_error` (Review Focus 4):
    - the gzip is truncated by 100 bytes;
    - `ImportInputError` names `steam_games_raw.jsonl.gz`;
    - the archive holds the batches before the cut (with `IMPORT_BATCH` monkeypatched to 1).
  - `test_a_csv_without_the_columns_is_refused_first` (Review Focus 5): a CSV without `counts_exact` raises `ImportInputError`, and the archive holds no answer.
  - `test_a_missing_raw_file_is_refused`: an empty folder raises `ImportInputError` naming `steam_games_raw.jsonl.gz`.
  - `test_the_csv_is_optional`: only the raw file. It imports, and `imported` has no `review_totals`.
  - `test_an_import_leaves_the_sync_its_fetches`: after an import of 620, `stale(archive, Kind.STORE_ITEM, ["620"], country="BR", …)` from `sync.py` still names 620.
  - `test_the_import_reports_its_parts`: with the `Recorder` from `tests/steam_manager/test_sync.py`, moved to a shared test helper if needed. The parts are the two Kaggle parts, then `loading`, with no overlap.

- [ ] **Step 2:** run them and see each fail.

- [ ] **Step 3: implement.**

  - Stream with `gzip.open(..., "rt", encoding="utf-8")` and `csv.DictReader`.
  - Turn `EOFError`, `gzip.BadGzipFile` and `zlib.error` into `ImportInputError`.
  - Date with `datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)`.
  - Put with `profile.archive.put(batch)`.
  - Load with `lazy from steam_manager.loader import LoadReport, load`, which breaks the loader ↔ kaggle cycle.

- [ ] **Step 4:** pass, then commit `feat(kaggle): import the steam-games notebook's catalog`.

### Task B3: `catalog import` (`cli/sync.py`, `cli/output.py`)

**Interfaces — produces:**

- `import_summary(report: ImportReport) -> list[str]` in `cli/output.py`:

  - `"Imported N answers: review_totals n, store_item BR n, …."`;
  - `"Skipped <line>"` lines, up to 10, then `"…and N more skipped"`;
  - `"No steam_games.csv: no exact review totals imported."` when the CSV was absent;
  - then `load_summary(report.load)`.

  This needs `ImportReport.csv: bool`, added to B2's dataclass. Ledger it if it goes in after B2.

- `_Steam.import_(self, folder: Path, *, profile: str | None = None) -> int`, registered with `catalog.command(steam.import_, name="import")`. `Path` uses `lazy from`, because cyclopts reads the annotations.

- [ ] **Step 1: failing tests** (`cli/test_sync.py`, `cli/test_output.py`).

  - `test_catalog_import_imports_and_summarizes`: exit 0. The summary names the counts, then the load summary; standard output has no progress.
  - `test_catalog_import_of_a_folder_without_the_files_exits_1`: an empty folder exits 1, and standard error names `steam_games_raw.jsonl.gz`.
  - `test_catalog_import_reports_what_opening_loaded`: the open's report is merged in, as for `sync`.
  - `test_import_summary_caps_the_skipped_lines`: 12 skipped give 10 lines and `…and 2 more skipped`.

- [ ] **Step 2:** run them and see each fail.

- [ ] **Step 3: implement.**

  - `ImportInputError` becomes `fail(...)`.
  - Progress comes from `self._progress()`.
  - `report.load.merge(opened.report)` runs inside the `with`.

- [ ] **Step 4:** pass, then commit `feat(cli): add catalog import`.

### Task B4: Docs, live import, and PR B

- [ ] **Spec:**
  - *Sources*, Kaggle files:
    - the two files read, and `steam_lookups.json` not read (owner, 2026-11-29);
    - `is_listed` not stored (owner, 2026-11-29);
    - the `review_totals` kind and which rows become one.
  - *Loader*: the exact-totals rule.
  - *Commands*: `catalog import`'s summary and exit codes.
- [ ] **README:**
  - Strike the owed "exact counts" and "is_listed" items.
  - Mark part 11 done, and part 12 (HowLongToBeat) next.
- [ ] **CHANGELOG:** "Command line: `catalog import` loads the steam-games Kaggle notebook's catalog and exact review totals".
- [ ] **Gates:** `just check` and `just docs`.
- [ ] **Live import** (use the `kaggle-notebook` skill for the download):
  - Download `steam_games_raw.jsonl.gz` and `steam_games.csv` of `ivanlonel/steam-games`'s latest version into `scratchpad/kaggle-import/`, from `list_kernel_session_output`'s URLs, never `kernels output`.
  - Import into a fresh throwaway profile (BR, US).
  - Record: the time; the counts by kind and country; skipped lines (expected 0); the load report (expected healthy, or new unknown fields reported).
  - Then `export v_games` and spot-check Portal 2: reviews exact, positive > 300,000.
  - Run the import again and see that it changes nothing.
  - Delete the downloaded files.
- [ ] **Ship:** open PR B, wait for green CI, run one fresh review, make one fix pass, record the review, and merge by rebase.

## Verification

- **Per task:** each named test is seen failing, then passing. The suite stays at 100% branch coverage.
- **End to end:**
  - After A: a copy of the smoke profile reloads once on open and reopens instantly. A test pins that an older import keeps a fresh bundle price.
  - After B: a real import of the notebook's output, then a second import that changes nothing, and `v_games` showing exact totals for Portal 2.
- **Gates:** `just check` and `just docs` locally. CI on Ubuntu, Windows and macOS for each PR.

## Execution

Inline, with `superpowers:executing-plans`, under the ledger at `.superpowers/sdd/2026-11-29-m1-part11-kaggle-import/progress.md`. The plan authorizes pushing, opening each PR, and merging it by rebase after its review's fix pass and green CI.
