# Cloud Copies, Part 1: the Spike's Findings and the Deferred Minors, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** write what the live spike of 2026-12-18 found into the spec and the roadmap, then fix or delete every deferred minor
this stage owes: milestone 4, part 4's five, and the presets minors in code that cloud copies touch.

**Architecture:** one pull request from `third-party-sync`, which already holds the stage's three design commits. Work happens in
the main checkout while no sync runs; if one starts, the work moves to a worktree, as `CLAUDE.md` says. Task 1 is docs. Tasks 2 to 5 each fix one area, test
first, and each deletes its minors from the roadmap and adds its CHANGELOG lines.

**Tech stack:** nothing new. **Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Cloud copies*, *Steam writes*
(applied tags), *Presets*, *Exports*. **Roadmap:** `docs/superpowers/plans/README.md`, *Cloud copies*.

## Context

The owner approved the cloud copies design on 2026-12-18. Its roadmap gives part 1 to the live spike and to the deferred minors.
The spike ran that evening with the owner's Notion integration and Google service account. Its full findings are in
`~/.claude/plans/steam-manager-cloud-copies-handoff.md`, under *Spike results*. Everything the design relies on worked:

- **Notion (API `2026-03-11`):**
  - It creates a database with its data source under a page.
  - Options keep the order sent; a reorder by name keeps their ids.
  - Commas are refused.
  - A row takes at most 100 multi-select values.
  - A cover can come from a URL.
- **Google Sheets:**
  - The service account's RS256 token works.
  - Batched `RAW` writes keep `=1+1` as text.
  - `ONE_OF_RANGE` dropdowns work.
- **Credential store:** the key fits in two entries.

Five findings change the spec:

1. Sheets' API now sets a multi-select chip dropdown: `allowMultipleSelections` with `customUiMode: CHIP` (discovery revision
   20261215). The spec said steam-manager never sets the `custom_lists` column's validation, because no API could.
1. Notion refuses two options that differ only in case, and quietly maps a name written in other capitals onto the existing option.
   steam-manager's status and list names are case-sensitive keys (`organize/` never folds case).
1. `cryptography` is in `uv.lock` only as keyring's dependency on Linux (through `secretstorage`), and Windows' environment lacks it.
1. A credential-store entry holds 2,560 bytes, which is 1,280 characters because keyring writes UTF-16. The key file has 2,380
   characters, so it takes two entries.
1. Notion's limit is now a budget of 180 requests a minute per integration (600 on Business and Enterprise plans). Queries are held
   to about 3 a second, and a 429 or 529 answer carries a `Retry-After` of at most 60 seconds. `retry_wait` in `transport.py`
   already retries 429 and every 5xx.

The spike also found that:

- Removing an option clears it from every row that holds it.
- An API write ignores even a strict dropdown.
- A read leaves out a row's trailing empty cells.

**The owner's answers (2026-12-18):** yes to every visual check:

- the covers show;
- the UI keeps the options' order;
- `metacritic` is under *Deleted properties*;
- the chips show;
- a list name outside the range is flagged, not refused.

The owner also decided that steam-manager sets the `custom_lists` dropdown itself: multiple selections, in the chip style, taking
its choices from `<copy> lists`, warning rather than refusing a new name.

**Builder's calls** (say so if you disagree with one):

- **An export refuses two status or list names that differ only in case**, on both platforms, as it refuses a comma. Notion takes
  such names for one option. One rule keeps a copy movable between platforms.
- **Of milestone 4, part 4's five minors, three are fixed and two deleted.**
- **Fixed:**
  - the QR code's number across a server restart, and the tab that keeps a QR code after another tab began a password
    sign-in;
  - the word that a sign-in was kept, which outlives the profile's removal;
  - tag runs read the pages, send the votes and read the pages again a hundred apps at a time.
- **Deleted, a page whose tags no model reads.** The sync's summary already names that answer (`actions/summaries.py` reports
  `malformed`). The run reads the page again and sends that app nothing (`test_an_app_whose_tags_no_model_reads_isnt_sent`).
  Only the preview can then call the app already without the tag. A fix would need the database to remember which answers no
  model read: a migration for a case nobody has met. If wrong, a withdrawal's preview can call such an app already without the
  tag until the model reads it.
- **Deleted, `tag` not reading again an app read before.** Reading every such page again would add about 1.5 s per app to every
  run. The guide already names **Sync this app**. If wrong, a tag changed on the store since the last read goes unseen until a
  sync.
- **The presets minors fixed here** are those in the settings file and in export's handling of a preset, which cloud copies reuse:
  - names that differ only in case;
  - a preset's columns;
  - `export nope --preset x`;
  - the Parquet test;
  - the missing `:raise:` lines;
  - the spec's `match` line.
- **Every other presets minor stays deferred**, as no code this stage touches holds it:
  - the grid and chart counts;
  - the browser presets;
  - `create_views`;
  - `wishlist rank --preset`'s wording.

## Global Constraints

- Every rule in `CLAUDE.md`. Tests first, each seen failing; the hooks' first rejection of a commit is expected.
- Live checks may use the owner's signed-in account for what it can do; none applies or withdraws a tag in this part (the owner's
  call). The sign-in stays as it is: no check signs the real profile out or in.
- Nothing private of the owner's in the repository, the spec, the roadmap or the CHANGELOG.
- The spike's scripts stay out of `src/` and out of the repository.

## Review Focus

1. A hand-edited `settings.json` holding `"Short"` beside `"short "`, or a user preset `"owned"` on `v_games`: refused with the file
   and both names, never one silently unreachable. (Task 4)
1. A preset naming `APPID`, or `name` twice: the export holds `appid` and `name` once each, in the table's spelling, in CSV, JSON and
   Parquet alike. (Task 5)
1. Steam refusing tag votes across a batch's edge, 6 at the end of one hundred and 4 at the start of the next: the run still stops at
   ten in a row. (Task 3)
1. A tag created by the first batch's first vote: later batches vote by the id Steam gave, never asking to create it again. (Task 3)
1. A tab left open across a server restart, polling: the new server never gives a number the old one gave, so the tab never keeps a
   dead code. (Task 2)

______________________________________________________________________

### Task 1: Record the spike

**Files:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, `docs/superpowers/plans/README.md`, this plan's copy.

- [ ] **Step 1:** Copy this plan to `docs/superpowers/plans/2026-12-18-cloud-part1-spike-and-minors.md`.
- [ ] **Step 2: Spec, *Cloud copies*.** The owner's Sheets bullet ("In Sheets, an app's custom lists are text…") keeps its first
  sentence. Its second becomes: steam-manager sets that column's validation, as it sets the status column's. The dropdown takes
  multiple selections in the chip style, takes its choices from the list names on `<copy> lists`, and warns rather than refuses a new
  name. Credit it to the owner, 2026-12-18, once the spike found that Sheets' API sets one.
- [ ] **Step 3: Spec, the builder's calls.**
  - Statuses-and-lists bullet: "which the status column's dropdown takes its choices from" becomes "which the status and list
    columns' dropdowns take their choices from". After the comma rule, add that an export refuses two names that differ only in
    case, naming them, as Notion takes them for one option and maps a name in other capitals onto the existing one.
  - Credential-store bullet: 2,560 bytes is 1,280 characters, keyring writing UTF-16, so the key file (about 2,400 characters) takes
    two entries.
  - `cryptography` bullet: "already in `uv.lock`" becomes "which part 3 declares: `uv.lock` holds it only as keyring's dependency
    on Linux".
  - A new bullet before *Left to the builder*:
    - **Notion:** API version `2026-03-11`, in which a database holds a data source; the rows and columns go by the data source's
      id, so the settings keep it. 180 requests a minute per integration (600 on Business and Enterprise), queries about 3 a
      second, and 429 or 529 with `Retry-After` of at most 60 s, which the transport retries.
    - **Sheets:** an API write ignores even a strict dropdown, so a rule the user sets never fails an export, and a read leaves out
      a row's trailing empty cells.
  - The spike bullet in the past tense, ending: "It found all of these hold (2026-12-18), and that removing an option clears it
    from every row holding it."
- [ ] **Step 4: Spec, the command line block.** `match <name> --where <filter> | --preset <name>` becomes
  `match <name> (--where <filter> | --preset <name>)`. This settles a presets part 2 minor.
- [ ] **Step 5: Roadmap, *Cloud copies*.** Add the owner's decision of 2026-12-18 after the spike (the dropdown), a sentence on what
  the spike found (the five points above, short), and "Its plan is `2026-12-18-cloud-part1-spike-and-minors.md`." Delete the presets
  part 2 line about the spec's `match` line, keeping its `:raise:` half for Task 5.
- [ ] **Step 6:** Commit `docs: record what the cloud copies spike found`.

### Task 2: Sign-in minors

**Files:**

- `src/steam_manager/web/signin.py`, `src/steam_manager/web/profile.py`, `src/steam_manager/web/app.py` (wiring).
- `src/steam_manager/web/static/signin.js`.
- `tests/steam_manager/web/test_signin.py`, `tests/steam_manager/web/test_profile.py`, `tests/steam_manager/web/conftest.py`.

**Interfaces:**

- **Produces:**

  - `_SignIns.forget(steamid: int) -> None`.
  - `signin_routes(...) -> Callable[[int], None]`, which returns `forget`.
  - `profile_routes(..., forget_sign_in: Callable[[int], None])`.
  - `serving(..., now: datetime = NOON)`.

- **Consumes:** `context.now()`.

- [ ] **Step 1: Failing tests.**

  - `test_qr_numbers_go_on_past_a_restart` (test_signin): a server at `NOON` begins a QR sign-in and renews it once. A second server
    at `NOON + timedelta(seconds=1)` then begins one. Its number is greater than both of the first server's.
  - The existing QR tests assert numbers from a new `FIRST_QR = int(NOON.timestamp() * 1000)`: `FIRST_QR`, `FIRST_QR + 1` and so on,
    in place of 1, 2 and 3.
  - `test_a_password_sign_in_tells_polls_so`: a QR sign-in begins, a password sign-in replaces it, and a poll answers
    `{"state": "waiting", "password": True}`. Existing password tests that assert a poll's bare `{"state": "waiting"}` gain the
    key.
  - `test_a_removed_profile_forgets_its_sign_in` (test_profile): a QR sign-in is approved, so a poll answers `signed-in`. The profile
    is removed, then added again as the existing add tests do. `signin/cancel` now answers 204, and `signin/poll` answers 409 with
    `NOTHING`.

- [ ] **Step 2:** Run them and see each fail for the right reason.

- [ ] **Step 3: Implement.**

  - `self._codes = count(int(self._context.now().timestamp() * 1000))`, with a `ponytail:` comment naming its ceiling: one number
    per Steam answer, so a later start is always above the last number, unless the clock goes back.
  - `_Pending.waiting()` adds `"password": True` for a `PasswordChallenge`.
  - `forget` pops the profile's entry under `_lock`.
  - `app.py` calls `signin_routes` before `profile_routes` and passes its result.
  - `remove()` calls `forget_sign_in(steamid)` after `runs.forget(steamid)`.

- [ ] **Step 4: `signin.js`'s `poll()`.** When `!scan.hidden && answer.password`, hide the scan and set `message` to "Another tab
  began a sign-in by password." Leave the poll going, so that tab's success still reloads this one.

- [ ] **Step 5: Run the tests.** `uv run pytest tests/steam_manager/web -q` passes.

- [ ] **Step 6: Browser check, in Chrome and Firefox, Back and reload included.**

  - Serve a scratch home holding one hand-written `settings.json` for SteamID `76561197960265729`. That id has no credential entry,
    so the real sign-in is untouched. The answers are canned because the password half needs a second, real sign-in.
  - With Playwright (memory `playwright-installed-chrome`), route `signin/qr`, `signin/qr.svg` and `signin/poll` to canned answers:
    a code, then a renewal, then `password: true`.
  - Each browser must draw the code, swap it on the renewal, then hide it and show the message.
  - Stop the server by its port's PID (CLAUDE.md).

- [ ] **Step 7:** Commit `fix(web): keep each QR number and sign-in word to one server`. Delete part 4's first two minors from the
  roadmap. Add a CHANGELOG *Fixed* line for each.

### Task 3: Tag runs a hundred apps at a time, and two deleted minors

**Files:** `src/steam_manager/writes.py`, `tests/steam_manager/test_writes.py`, `docs/usage/steam-writes.md`, the spec's *Steam
writes* (the run's order, the bullet "The run plans from the pages read at its start").

**Interfaces:**

- **Produces:**

  - `TAG_BATCH: Final = 100`.
  - `_change_all(..., in_a_row: int = 0) -> int`, which returns the refusal streak it ended on.

- **Consumes:** `_read_pages`, `plan_write`, `_change_all` and `_unshown`, as they are.

- [ ] **Step 1: Failing tests.** Each monkeypatches `writes.TAG_BATCH`, uses `applied` and `votes_sent`, and sets up as
  `test_an_app_whose_tags_no_model_reads_isnt_sent` does.

  - `test_a_tag_run_goes_a_batch_at_a_time`: `TAG_BATCH = 2`, 3 apps. Steam sees, in order: pages 1–2, votes 1–2, pages 1–2, then
    page 3, vote 3, page 3.
  - `test_ten_refusals_across_batches_stop_a_tag_run`: `TAG_BATCH = 4`, 16 apps, every vote refused with an EResult outside
    `ABOUT_ONE_APP`. Exactly 10 votes are sent, no page of apps 13–16 is read, `report.unsent == 6`, and `fetches.stopped` says
    Steam refused 10 changes in a row.
  - `test_a_new_tag_keeps_its_id_across_batches`: `TAG_BATCH = 1`, `--create` on 2 apps. The second vote carries the tag id Steam
    gave the first, and asks to create nothing.

- [ ] **Step 2:** Run them and see each fail.

- [ ] **Step 3: Implement.** `_apply_tag` loops over `batched(wanted, TAG_BATCH)`. Each batch reads its pages, plans, changes and
  reads the sent pages again, adding to one `WriteReport`: `unchanged`, `without_tag`, `unsent`, `replaced` and `misplaced` add up;
  `done` and `failed` grow in `_change_all`. The write is replaced with `tagid=report.tagid, create=False` once the report has one.
  The loop stops, counting the rest as unsent, when:

  - the fetches stopped;
  - a fetch says the profile is signed out;
  - `_change_all` stopped on ten in a row.

  The streak goes from one batch to the next.

- [ ] **Step 4:** Run `uv run pytest tests/steam_manager/test_writes.py -q`; it passes, the existing tag tests included. The preview's
  time estimate doesn't change. No live tag run in this part (the owner's call): the fakes pin the order of requests.

- [ ] **Step 5: Docs.**

  - `steam-writes.md`, beside "each app's store page says it": the run goes a hundred apps at a time. It reads their pages, sends
    what changes, and reads them again, so a refusal shows within minutes.
  - The spec's run bullet says the same.

- [ ] **Step 6:** Commit `fix(writes): send tag votes a hundred apps at a time`. Delete part 4's remaining three minors from the
  roadmap: the batches as fixed, the other two as deleted, with their reasons from *Builder's calls* in the commit body. Add a
  CHANGELOG *Changed* line.

### Task 4: Preset names apart in the settings file

**Files:** `src/steam_manager/profiles.py`, `tests/steam_manager/test_profiles.py`.

**Interfaces:**

- **Produces:** `Settings._names_apart`, a `model_validator(mode="after")`.

- **Consumes:** `seen_name` (`organize/common.py`), `BUILT_IN` (`browse/grid.py`).

- **Import:** plain. `grid.py` reads `Settings` only under `TYPE_CHECKING`. If an import cycle shows, move `BUILT_IN` and
  `_with_tail` to `presets.py` instead.

- [ ] **Step 1: Failing tests.**

  - `test_settings_refuse_preset_names_apart_only_in_case`, parametrized over `grid_presets`, `chart_presets` and
    `ranking_presets`: names `"Short"` and `" short"` under one grid. `read_settings` raises `SettingsError` naming the file and both
    names.
  - `test_settings_refuse_a_users_preset_named_as_a_built_in`: `grid_presets: {"v_games": {"owned": {...}}}`. `SettingsError` says
    `'owned' is the name of a preset steam-manager brings`.
  - The same names under two different grids are accepted.

- [ ] **Step 2:** Run them and see each fail.

- [ ] **Step 3: Implement the validator.** Raise `ValueError` with `f"{field}.{grid}: {a!r} and {b!r} differ only in case or spacing"` or `f"grid_presets.{grid}: {name!r} is the name of a preset steam-manager brings"`.

- [ ] **Step 4:** Run `uv run pytest tests/steam_manager/test_profiles.py tests/steam_manager/web/test_presets.py -q`; it passes.

- [ ] **Step 5:** Commit `fix(profiles): refuse presets whose names differ only in case`. Delete the minor from the roadmap. Add a
  CHANGELOG *Changed* line.

### Task 5: A preset's columns in an export

**Files:**

- `src/steam_manager/export.py`, `src/steam_manager/cli/export.py`, `src/steam_manager/cli/writes.py` (a docstring).
- `tests/steam_manager/test_export.py`, `tests/steam_manager/cli/test_export.py`.
- The spec's *Exports* (`export --preset`), `docs/usage/getting-started.md`.

**Interfaces:**

- **Produces:**

  - `preset_columns(types: Mapping[str, str], preset: GridPreset, *, name: str) -> tuple[list[str], list[str]]`. It returns the
    columns to export (each once, in the table's spelling, in the preset's order; every column when the preset names none) and
    the names the table lacks.
  - `NoColumnsError(ValueError)`, with `f"{name} has none of the columns the preset names: {', '.join(missing)}"`.

  Part 2's cloud copies reuse both.

- [ ] **Step 1: Failing tests.**

  - `test_a_presets_columns_go_once_each_in_the_tables_spelling`: columns `("name", "APPID", "name")` give the header
    `["name", "appid"]` in CSV and the same keys in JSON.
  - `test_a_preset_whose_columns_are_all_gone_is_refused`: columns `("nope", "gone")` raise `NoColumnsError` naming both. In the
    CLI test, the command exits 1 with that message and writes no file.
  - `test_export_runs_a_preset_to_parquet`: read back with pyarrow, the rows and columns are the preset's, with the declared types.
  - `test_export_names_an_unknown_table_before_its_preset`: `export nope --preset x` says `no table or report 'nope'`.

- [ ] **Step 2:** Run them and see each fail.

- [ ] **Step 3: Implement.**

  - Matching is case-insensitive, against `declared_types`' names.
  - `export()` uses `preset_columns` and raises `NoColumnsError`.
  - The CLI's `_preset` checks the name against `exportable` first, then warns from `preset_columns`' missing names in place of its
    own loop.
  - The CLI catches `NoColumnsError` beside `UnknownNameError`.
  - Each of `_preset`, `_to_stdout` and `category_match` gets one `:raise:` per exception it lets through.

- [ ] **Step 4:** Run `uv run pytest tests/steam_manager/test_export.py tests/steam_manager/cli/test_export.py -q`; it passes.

- [ ] **Step 5: Docs.** The spec's `export --preset` bullet and `getting-started.md` line 110 say three things: a column is matched
  in any case and exported once; one the report lacks is left out with a warning; a preset none of whose columns remain is
  refused.

- [ ] **Step 6:** Commit `fix(export): take a preset's columns once each, in any case`. Delete presets part 2's columns, `export nope`, Parquet-test and `:raise:` minors from the roadmap. Add a CHANGELOG *Changed* line.

### Task 6: The pull request

- [ ] `just check` and `just docs` pass (docstrings changed). `git diff main...HEAD | wc -c` is under 150,000.
- [ ] Push `third-party-sync`, open the pull request (never a draft), and dispatch one fresh reviewer on Opus. Sourcery's budget is
  spent until January.
- [ ] Regrade the findings by what a user would get. Fix Critical and Important ones, each seen failing first; ledger the Minor ones.
- [ ] Merge by rebase on green CI. Put the PR number in the roadmap's part 1 row. Report every ruling and deferred minor to the
  owner, then delete the ledger.

## Verification

- Each task's pytest run, then `just check` and `just docs` before the pull request, and green CI before the merge.
- Task 2's browser check in Chrome and Firefox, reported with what each showed.
- No live tag write, and no sign-in or sign-out of the real profile.
