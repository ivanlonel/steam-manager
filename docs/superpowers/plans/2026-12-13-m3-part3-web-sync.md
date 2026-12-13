# The Web Interface: Syncs from the Browser (milestone 3, part 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** in the browser, start a sync or a full catalog fetch, watch its parts' progress, and stop
it. Also sync chosen apps on demand: one app from its page, the ticked rows, or every row a grid's
filter keeps.

**Architecture:** the orchestration that `_Steam.sync` and `_Steam.fetch` in `cli/sync.py` run today
(settings checks, keys, sign-in renewal, `open_profile`, `sync`, the summary) becomes two functions,
`run_sync` and `run_full_catalog`. Each returns a `SyncOutcome` instead of printing. The command line
prints that outcome. The server runs the same functions in a thread of their own, each with its own
event loop (`asyncio.run`), so a minutes-long load never blocks uvicorn. A `RecordedProgress` (a
`Progress`) keeps each part's count, and the page polls it as JSON. `sync()` gains `apps=`: those apps
stand in for the account apps in the per-app steps. Four pull requests: **A** the sync and
IsThereAnyDeal minors, **B** the web minors, **C** syncs from the browser, **D** chosen apps on demand.

**Tech stack:** what parts 1 and 2 brought (FastAPI, Jinja2, Tabulator 6.7.1 vendored, Pydantic
bodies). Nothing new: native `<progress>` elements, `fetch` polling, `threading` and `asyncio`.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *The web interface (milestone 3)*
and *Sync*. Roadmap: `docs/superpowers/plans/README.md`.

## Context

Parts 1 and 2 are merged (#63–#67), and so is #69, which shows opening the profile as a part,
`opening`; `main` is at c6b9b8a. No sync is running on this machine (checked 2026-12-13: only editor
language servers), so the work happens in the main checkout. Sourcery's budget is spent until
2027-01-07, so no Sourcery review will come.

**The owner's decisions (2026-12-13):**

- **Chosen apps ask every source:** Steam's full entries (country passes), current players, review
  totals and histograms. They also ask Augmented Steam, IsThereAnyDeal and **IGDB** when the profile
  has each of them on. IGDB and Twitch then learn which apps were chosen. The owner accepts this, so
  the whole sync's "only once the catalog is listed" rule doesn't apply to chosen apps.
- **Always fetched again:** chosen apps are fetched whatever their answers' age (forced). A search
  still says how many apps it covers and asks first, as organizing does.
- **Only the chosen apps:** no referenced apps (DLC, parent, demos).
- **The browser starts:** `sync`, with its steps and options (`--force`, `--catalog-reviews`,
  `--augmented-all`), and `catalog fetch --full`. Not `catalog import`.

**Builder's calls** (Tasks 11 and 13 write each one into the spec):

- **One run at a time in the whole server,** whatever the profile. Each run has its own transport,
  so two runs would double the request rate to Steam's hosts. A second start answers 409:
  `a sync is already running for <steamid>: wait for it to end, or stop it`. A command-line sync on
  the same profile isn't prevented, as today.
- **A run lives in the server, not in the page.** Closing or reloading the page leaves it running,
  and any page of that profile shows its progress. The server keeps each profile's last outcome
  until the next run or a restart.
- **Stop** cancels the run's task, as Ctrl-C does: a load in progress finishes first, and what is
  waiting is archived. The outcome says
  `Stopped. What it fetched is archived; the next sync, or the next start of steam-manager web, loads it.`
  Stopping the server (Ctrl-C) stops a running sync the same way: the server's shutdown cancels it
  and waits for its thread.
- **A run that raises (a bug)** ends as `failed`. The page shows `The sync failed: <type>: <message>`,
  and the traceback goes to the server's console. The page never spins forever.
- **Progress JSON** (`GET /p/<steamid>/sync/progress`):
  `{"state": "idle"|"running"|"ended"|"stopped"|"failed", "what": "sync"|"catalog"|"apps"|null, "parts": [{"name", "done", "total", "failed", "ended"}], "code", "summary": [...], "notes": [...]}`.
  `summary` holds the lines the command prints to standard output; `notes` holds its
  `error: ` and `warning: ` lines. The page polls once a second while `state` is `running`.
- **Routes:** `GET /p/<steamid>/sync` (the page), `POST …/sync/run` (body: `steps`, `force`,
  `catalog_reviews`, `augmented_all`), `POST …/sync/catalog` (body: `force`; the page first asks
  `Fetch a full entry for every app the catalog lists? It takes hours.`), `POST …/sync/apps`
  (body: `appids`, or `grid` with `where` and `apply`), and `POST …/sync/stop` (204, or 409
  `no sync is running for <steamid>`). Every start answers 202 and the page goes to the Sync page.
- **Search question:** `Sync <n apps>, every one the filter keeps? It asks every source the profile uses about each again.`
- **Chosen apps on the command line:** none until someone asks, as with part 2's status move.
- **The `Archive.close()` owed item** stays queued: a run opens and closes its archive in its own
  thread, and no request reads it.

**The queue this part owns** (the roadmap's rule 2): all of milestone 2 part 5's list (part 3 owns it),
all of milestone 3 part 1's list (two stages old: fix or delete), and all of part 2's list (every item
lies in web code that this part touches). PRs A and B empty the *Deferred minors* section, except for
the minors that part 3's own review defers.

## Global Constraints

- CLAUDE.md's rules: test first; secrets never in messages (a run's error shows the exception text,
  which by rule 2 names endpoints only); Sphinx docstrings; `__all__` in every new module; English.
- Commits follow Conventional Commits, at most 72 characters, with a body that says why.
- Every PR: `just check`, plus `just docs` when docs or docstrings changed; under 150,000 diff
  characters (`git diff main...HEAD | wc -c` in Git Bash); never a draft; merged by rebase.
- Write files with LF line endings (memory: `write_bytes`, not `write_text`, in Python).

## Review Focus

1. **A second start while a run goes on** (two tabs, a double click): 409, and the first run carries
   on unharmed. Tasks 9 and 10.
1. **Ctrl-C on the server mid-run:** the run stops as the command line's does, the thread is joined,
   and the archive keeps what came. Task 10 (a lifespan shutdown test).
1. **A run that raises:** `state` becomes `failed` with the reason, and the next start is accepted.
   Task 9.
1. **A search over thousands of apps:** no SQL statement binds more than 500 appids (SQLite's limit;
   part 2's rule). The per-app steps filter in Python or in chunks. Task 12, with 1,200 chosen apps.
1. **The page reloaded mid-run, or another profile's page opened:** the progress still shows, and a
   start on the other profile gets the 409. Task 10.

______________________________________________________________________

## Task 1: Start the stage (in PR A)

- [ ] `git switch -c fix/m3p3-sync-minors main`. Copy this plan's part 3 sections to
  `docs/superpowers/plans/2026-12-13-m3-part3-web-sync.md`. In the roadmap, add the paragraph
  *The owner's decisions of 2026-12-13, for part 3* (the four decisions above, plus the plan's file
  name). Start the ledger with the executing-plans scripts.

## PR A: the sync and IsThereAnyDeal minors (milestone 2, part 5)

### Task 2: Small corrections

- **Files:** `tests/steam_manager/cli/test_common.py` (module docstring), `src/steam_manager/cli/common.py`
  (`Context.today` docstring names `zone`), `src/steam_manager/loader/itad.py`,
  `docs/usage/itad.md`, `src/steam_manager/cli/profile.py`, `src/steam_manager/cli/igdb.py`.
- [ ] **Two currencies:** test `test_three_currencies_are_named_as_several`, which expects
  `itad_app has prices in several currencies: BRL, EUR, USD`. Change the message. In the usage docs,
  say "shop" wherever the columns say `shop`.
- [ ] **`voucher`:** test that a deal whose `voucher` is set gets reported under
  `itad_app.prices.deals[].voucher`, and that a null one isn't. Take `voucher` out of `_DEAL`
  (rule 4: report, don't drop).
- [ ] **`profile show`:** test `test_itad_off_with_a_failing_store_says_off`, which expects the line
  `IsThereAnyDeal: off`. In `_itad`, with the setting off, a `CredentialStoreError` gives `off`.
- [ ] **`igdb keep`:** test that a non-ASCII or non-printable client ID is refused before anything
  is sent or kept, with the same wording as `itad keep` (`cli/itad.py:60`).
- [ ] Commit: `fix(itad): name several currencies, report vouchers, refuse odd IDs`.

### Task 3: IsThereAnyDeal answers that can't serve

- **Files:** `src/steam_manager/itad.py`, `tests/steam_manager/test_itad.py`,
  `tests/steam_manager/cli/test_itad.py`.
- [ ] **`check_key`:** test that a lookup naming no game for app 620 makes `itad keep` exit 1 with
  `IsThereAnyDeal named no game for app 620, which checks the key: try again later`, and that no
  prices request is sent. Raise a `FetchError` subclass, `ItadUncheckedError`, which `itad keep`
  already reports through its `except FetchError`.
- [ ] **A repeated item id:** test that a prices or historical-low answer holding one game id twice
  fails its batch. The batch is reported by its endpoint, and none of its answers is archived. In
  `_items`, raise `RequestFailedError("POST", endpoint, status=200, reason="a game id came twice", attempts=1)`.
- [ ] Commit: `fix(itad): refuse a check or a batch the answer can't serve`.

### Task 4: Failed batches in a row stop the step

- **Files:** `src/steam_manager/sync.py`, `tests/steam_manager/test_sync.py`, the spec's *Sync*
  (IGDB and IsThereAnyDeal bullets).
- **Produces:** `FAILED_BATCHES: Final = 3` in `sync.py`.
- [ ] **Tests:** `test_a_failed_itad_batch_is_reported_and_the_next_archived` (one failure, then
  success: one failed line, and the second batch archived). `test_three_failed_itad_batches_end_the_step`
  (the fourth batch isn't asked; `report.stopped` holds
  `stopping IsThereAnyDeal's batches: 3 failed in a row`; the later steps still run). The same pair
  for IGDB (`stopping IGDB's batches: …`).
- [ ] **Implementation:** count the failed batches in a row in `itad()` and `_igdb_batches()`. A
  success resets the count. The step ends with the line once the count reaches the limit. This also
  covers the queued `XK` item: a home country IsThereAnyDeal refuses now ends the step after three
  batches instead of failing all of them. Delete that item.
- [ ] Commit: `fix(sync): end itad and igdb after three failed batches in a row`.

### Task 4b: #69's minors (the `opening` part)

- **Files:** `src/steam_manager/sync.py` (`showing`), `src/steam_manager/cli/sync.py` (`_described`),
  `src/steam_manager/cli/{database,export,web,common}.py`, `tests/steam_manager/test_profiles.py`,
  `tests/steam_manager/cli/test_sync.py`.
- [ ] **Ctrl-C ends a part failed:** test that `showing` marks its part failed when the block raises
  `KeyboardInterrupt` (today it reads `done`). Catch `BaseException` there.
- [ ] **`opening`'s bar says what Ctrl-C does:** the open runs on the loop's thread, so a first Ctrl-C
  waits for it and a second interrupts the load (SQLite rolls it back). Describe that in `_described`,
  as `loading` is described.
- [ ] **Pin tests:** a failing open (busy profile) prints `opening: failed` before the error line;
  the upgrade, `ensure_steam_schema` and `create_views` run inside the `opening` block.
- [ ] **The other openers:** `rebuild`, `export`, `web` (each profile) and the organizing commands pass
  `opening=lambda: showing(progress, "opening", None)` with a progress on standard error, so the
  first command after an upgrade shows the minutes-long load. One test per command, which expects
  `opening: done` first on a pipe.

### Task 5: Pin what holds by construction

- [ ] Loader tests: an `itad_app` answer in two currencies keeps the previous row, and two appids
  naming one game each get a row. Both pass at once: they pin behaviour, with no production change.
  Commit: `test(loader): pin itad's currency and shared-game rows`.
- [ ] Roadmap: delete milestone 2 part 5's list. Open PR A, then run the review loop (roadmap steps 4
  to 6) and merge.

## PR B: the web minors (milestone 3, parts 1 and 2)

Branch `fix/m3p3-web-minors` from `main` after A is merged.

### Task 6: Server-side fixes from part 1

- **Files:** `src/steam_manager/web/app.py`, `src/steam_manager/browse/grid.py`,
  `src/steam_manager/browse/app_page.py`, `src/steam_manager/profiles.py`, and their tests.
- [ ] **favicon:** `GET /favicon.ico` answers 204. Test.
- [ ] **Overshooting the time limit:** inside `guarded`, `setlimit(SQLITE_LIMIT_LENGTH, 16 MiB)`,
  restored afterwards. Test that `SELECT randomblob(30000000)` is refused with SQLite's "too big".
  Check on the real-profile copy (memory recipe) that every grid still opens.
- [ ] **`_NUMBER`:** add `re.ASCII`. Test that `٣` gets "takes a number".
- [ ] **`reports()` twice:** build it once per grid page. The escape test gains a
  `pragma_table_info` case.
- [ ] **Settings replace on Windows:** `save_settings` flushes and `os.fsync`s the temporary file,
  then retries `replace` on `PermissionError` for up to 1 s. Tests: two failures then success saves
  the file; failure every time raises, and the old file stays whole.
- [ ] **Downloads:** close the temporary file on any error (`try/except BaseException: close; raise`),
  and call `check_extra` once. Tests: an export raising `RuntimeError` closes the file; one
  `check_extra` call per download.
- [ ] **App page:** drop the header's `?t=` when `assets_last_modified` is NULL. Leave out a section
  row that is the app's own row (`parent_appid = appid`, or an `app_related` row naming itself). The
  `app` section *naming it in parent_appid* shows only `appid`, `name` and `type`. One test each.
- [ ] **Untested paths:** `list_values` hitting SQLite's error and the time limit; a column save over
  a broken settings file.
- [ ] **v_owned's bare genre ids:** on the real-profile copy, run `sync apps` (the `_genres` step
  names unnamed genres), then check the genres dropdown. If the names appear, delete the item. If
  not, find out why `_genres` skips them and fix that, test first.
- [ ] Commits, one per fix.

### Task 7: Browser fixes from part 2

- **Files:** `src/steam_manager/web/static/forms.js`, `app.js`, templates, `app.css`,
  `src/steam_manager/organize/{statuses,custom_lists}.py`, `src/steam_manager/cli/{tracking,lists}.py`.
- [ ] **Busy buttons:** a form or menu disables its submit button while its request runs, and
  re-enables it after. This covers Apply and Up/Down double clicks. `forms.js` clears `#message`
  and `#error` on each submit.
- [ ] **Live regions:** `#message` and `#error` are always in the tree, empty rather than `hidden`.
  Template test.
- [ ] **The commands' advice:** `UserDataError` gets an `advice` field, which the commands print
  after the message and the server leaves out. Web tests: removing from a list when none exists, and
  removing a status apps have without `to`, mention neither `steam-manager` nor `--to`. CLI tests keep
  today's wording.
- [ ] The Statuses and lists page's SteamID links to `/`. Rename `organize.html` to
  `statuses_and_lists.html`, and merge the duplicate CSS rules.
- [ ] **Pin tests:** the organize route re-raises a non-busy `OperationalError`; the app page escapes
  its Organize section; `up=false`; `statuses/remove` with an unknown `to`.
- [ ] **In Chrome:** a double click on Down moves the status one place; a slow Apply shows its
  button disabled.
- [ ] Roadmap: delete parts 1 and 2's lists. Open PR B, review loop, merge.

## PR C: syncs from the browser

Branch `feat/web-sync` from `main` after B is merged.

### Task 8: `run_sync` and `run_full_catalog` return an outcome

- **Files:** `src/steam_manager/cli/sync.py`, `tests/steam_manager/cli/test_sync.py`.
- **Produces:**
  - `@dataclass(frozen=True) class SyncOutcome: code: int; summary: list[str]; notes: list[str]`.
    `notes` hold full lines, `error: …` and `warning: …`.
  - `async def run_sync(context: Context, folder: Path, *, steps: Sequence[Step] = (), force: bool = False, catalog_reviews: bool = False, augmented_all: bool = False, appids: Collection[int] | None = None, progress: Progress) -> SyncOutcome`
    (`appids` is used from Task 13 on).
  - `async def run_full_catalog(context: Context, folder: Path, *, force: bool = False, progress: Progress) -> SyncOutcome`.
- [ ] Test `test_run_sync_returns_its_summary_without_printing`: `capsys` is empty, and
  `outcome.summary` equals what `sync` prints today for the same fake Steam.
- [ ] Move the bodies of `_Steam.sync` and `_Steam.fetch` into these functions. Each early `fail(…)`
  becomes `SyncOutcome(1, [], [f"error: {message}"])`. `_finish` becomes
  `_outcome(…) -> SyncOutcome`, with the empty-listing warnings in `notes`. The commands print
  `notes` to standard error and `summary` to standard output, and return `code`. Every existing CLI
  test passes unchanged.
- [ ] Commit: `refactor(cli): return a sync's outcome instead of printing it`.

### Task 9: The run registry

- **Files:** create `src/steam_manager/web/syncs.py` and `tests/steam_manager/web/test_syncs.py`.
- **Produces:**
  - `class RecordedProgress(Progress)`, thread-safe under a `threading.Lock`, with
    `parts() -> list[PartState]`, where `PartState` is a `TypedDict` with `name`, `done`, `total`,
    `failed` and `ended`.
  - `class Runs`, with:
    - `start(steamid: int, what: Literal["sync", "catalog", "apps"], work: Callable[[Progress], Coroutine[object, object, SyncOutcome]]) -> int | None`,
      which returns `None` once started, or the SteamID whose run is going on;
    - `state(steamid: int) -> RunState` (the progress JSON's `TypedDict`);
    - `stop(steamid: int) -> bool`;
    - `stop_all() -> None`, which cancels the current run and joins its thread.
- [ ] **Tests:** parts record `begin`, `resize`, `advance`, `fail` and `end`. A second start returns
  the running SteamID. `stop` turns `state` to `stopped` with the sentence above. Work that raises
  `ValueError("boom")` ends `failed` with `The sync failed: ValueError: boom`, and a new start is
  then accepted. `stop_all` joins the thread. Work is a coroutine gated on a `threading.Event`.
- [ ] **Implementation:** a non-daemon thread per run, `asyncio.run(main())`. `main` records its task
  and loop, so that `stop` can call `loop.call_soon_threadsafe(task.cancel)`. A stop asked before the
  task exists is kept in a flag, which `main` checks first. Log the traceback of a failed run with
  `logging`.
- [ ] Commit: `feat(web): run one sync at a time in a thread, recording its parts`.

### Task 10: Routes and the Sync page

- **Files:** `src/steam_manager/web/app.py`, `src/steam_manager/cli/web.py`, create
  `src/steam_manager/web/templates/sync.html` and `src/steam_manager/web/static/sync.js`, the nav in
  `grid.html`, `app.html` and `statuses_and_lists.html`, `tests/steam_manager/web/test_app.py`, and
  `tests/steam_manager/_steam.py` (a `fake_context(home, steam, store)` helper, which
  `cli/conftest.py` reuses).
- **Interfaces:** `make_web_app(profiles: Sequence[WebProfile], context: Context) -> FastAPI` replaces
  the `today=` parameter (`context.today`). A FastAPI lifespan calls `runs.stop_all()` on shutdown.
  `cli/web.py` passes its `context`. The `web` command's docstring says the server also runs syncs.
- [ ] **Tests**, through `TestClient`, with `FakeSteam`:
  - `POST sync/run {"steps": ["lookups"]}` answers 202; polling reaches `ended` with code 0, parts
    `opening`, then `lookups`, then `loading`, and the summary the command prints.
  - A second start, on this profile or another, answers 409 with the sentence.
  - `sync/stop` with nothing running answers 409.
  - `sync/catalog` on an unlisted profile ends with code 1 and the note
    `error: the catalog isn't listed yet: run steam-manager sync catalog first`.
  - `augmented_all` on a profile that hasn't opted in ends with the command's error.
  - Leaving the `with TestClient` block mid-run (a gated fake) stops the run, and the thread is gone.
  - A cross-site `POST` is refused (the guard covers it; one test).
- [ ] **Page:** a checkbox per `Step` (none ticked means all, as the command), the three options and
  *Start*; a separate *Fetch the whole catalog* button with its `force` box and the question; *Stop*;
  then a list of parts, each with a `<progress>` (indeterminate when `total` is null), and the
  summary and notes in `<pre>`. `sync.js` uses `request.js`'s helpers and polls once a second while
  running. The nav gains *Sync*.
- [ ] **In Chrome,** on a scratch copy of the real profile (memory recipe, max ages raised): start
  `lookups wishlist`, watch the bars, stop one run midway, and reload the page mid-run.
- [ ] Commits.

### Task 11: Spec, usage docs, CHANGELOG

- [ ] Spec: *The owner's decisions for part 3* (the four decisions) and *The builder's calls for
  part 3*. In PR C, everything but chosen apps; amend *The builder's calls (2026-12-12)*, "holds no
  archive", to say that a run opens the profile in its own thread. `docs/usage/web.md` gains
  *Syncing*. CHANGELOG: under *Added*, syncs and the full catalog from the browser.
- [ ] `just check` and `just docs`, then open PR C, review loop, merge.

## PR D: chosen apps on demand

Branch `feat/web-sync-apps` from `main` after C is merged.

### Task 12: `sync(apps=…)`

- **Files:** `src/steam_manager/sync.py`, `tests/steam_manager/test_sync.py`, the spec's *Sync*.
- **Interfaces:** `sync(…, apps: Collection[int] | None = None)`. With `apps`, the per-app steps
  (`apps`, `augmented`, `itad`, `igdb`, `reviews`) ask about those apps instead of the account apps.
  `apps` asks no referenced apps. `igdb` skips the listed-catalog rule, and `reviews` gets exact
  totals for the chosen apps above `EXACT_UP_TO`. The caller names the steps and passes `force`.
- [ ] **Tests**, one per step: only the chosen apps are asked (`FakeSteam`'s `items_asked`, players,
  histograms, augmented, itad and igdb request logs). No referenced app is asked. IGDB is asked about
  a chosen app on a profile with no listing. With 1,200 chosen apps, no statement binds more than
  500 parameters (an SQLAlchemy `before_cursor_execute` listener counts them).
- [ ] **Implementation:** `_Sync(…, chosen: frozenset[int] | None)` and `_account_apps() -> set[int]`,
  which returns the chosen apps or `_ACCOUNT`'s. Where SQL filtered with `in_(_ACCOUNT)` (`reviews`,
  `itad`), filter the query's rows in Python against the set.
- [ ] Commit: `feat(sync): sync chosen apps instead of the account apps`.

### Task 13: `run_sync(appids=…)` and the route

- [ ] `run_sync` with `appids` runs `APPS, AUGMENTED, ITAD, IGDB, REVIEWS` with `force=True`, and
  without renewing the sign-in. Test: a chosen-app run on a signed-in profile sends no renewal.
- [ ] Split `_Organizing`'s app fields into a base `_Chosen` (`appids`, `grid`, `where`, `apply`).
  Extract the organize route's appid resolution as `_chosen_appids(profile, asked) -> tuple[list[int], str]`.
  `POST …/sync/apps` uses both: no app gives `{"apps": 0, "message": …}`; a search without `apply`
  gives `{"apps": n, "question": …}`; otherwise the route starts the run (202), or answers 409.
  Tests: ticked apps, a search asking first, then `apply` starting the run, and an empty search.
- [ ] **Page controls:** the grid gets a *Sync* menu beside *Organize* (Ticked rows (n) / Every row the
  filter keeps, then *Sync now*). The app page gets a *Sync this app* button. Each goes to the Sync
  page once the run has started; `forms.js` gains a `data-go` address that it opens instead of
  reloading. The grid's menu appears only where *Organize* does (an `appid` column). Check both in
  Chrome on the scratch copy.
- [ ] Spec (the rest of part 3's calls), `docs/usage/web.md` (*Syncing chosen apps*: one app, ticked
  rows, a search; a list's apps are the search its header filter makes), CHANGELOG.
- [ ] **Roadmap:** part 3's row gets its PR numbers, and part 3's own deferred minors are carried.
  Delete the ledger. `just check` and `just docs`, then open PR D, review loop, and merge. Report
  every ruling and every deferred minor to the owner.

## Verification

- Every PR: `just check` (all hooks, then pytest) and `just docs` pass locally, and CI is green before
  the merge.
- End to end, on a scratch copy of the real profile (`STEAM_MANAGER_HOME` set,
  `steam-manager db path` printed first; max ages raised as the memory says):
  `uv run steam-manager web --port 0`. In Chrome:
  - start a `lookups` sync and watch it end with the same summary that `steam-manager sync lookups`
    prints;
  - start a whole sync, stop it, and see the stopped sentence;
  - from the app page of 620, *Sync this app*: the Sync page shows `full entries BR` with a total of 1,
    and so on;
  - from `v_games` filtered to one custom list, *Sync now* asks with the count, then runs;
  - press Ctrl-C on the server mid-run: it exits cleanly, and the next `steam-manager web` loads what
    was archived.
- Compare the real profile's files (size and mtime) before and after: unchanged.
