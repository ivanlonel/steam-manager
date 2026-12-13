# The Web Interface: Organizing Apps (milestone 3, part 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking. On approval,
> Task 0 copies this plan to `docs/superpowers/plans/2026-12-13-m3-part2-web-organize.md`.

**Goal:** in the browser, give apps a tracking status or clear it, and put them in a custom list or take
them out. This works on the rows ticked in a grid, on every row the grid's filter keeps, and on one app
from its page. A new page adds, renames, reorders and removes the statuses and lists themselves.

**Architecture:** the server gets a second engine per profile, a **writer**
(`db/engine.py`'s `open_database`), used only through the `organize` functions the `tracking` and
`lists` commands call. Each change is one transaction that takes the write lock first. Reads stay on
the read-only engine. Ticked rows send their appids. A **search** sends the grid's name and its
applied filter: the server finds the distinct appids under the page's guard, answers how many with a
question, and changes only when asked again with `apply`. The JSON helpers move into an ES module,
`static/request.js`. Two pull requests: **A** organizing from the grid, **B** the app page and the
*Statuses and lists* page.

**Tech stack:** what part 1 brought (FastAPI 0.168, Jinja2, Tabulator 6.7.1 vendored), and Pydantic
models for the JSON bodies. No new dependency: FastAPI's form parsing would need `python-multipart`,
so every form posts JSON through a script. Checked with Context7 on 2026-12-13: Tabulator 6.7.1's
`selectableRows`, `selectableRowsRangeMode: "click"`, `rowHeader` with the `rowSelection`
formatter, `rowSelectionChanged`, `getSelectedData` and `deselectRow` (in the vendored file too, with
`pageSizeChanged`), and cyclopts' `validators.Number(gte=…, lte=…)`.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *The web interface (milestone 3)*
and *The account (milestone 2)*; the commands' builder's calls for `tracking` and `lists` (around line 676).
Roadmap: `docs/superpowers/plans/README.md`. Handoff: `~/.claude/plans/2026-12-12-m3-part2-handoff.md`.

## Context

Part 1 (browsing) is merged as #63–#65, and `main` is at 2dd2a25. Part 2 is *organizing apps from rows,
in bulk on a selection or a search*. No sync is running (the owner, 2026-12-13), so the work happens
in the main checkout.

**The owner's decisions (2026-12-13):**

- **Selection:** a tick column, with shift-click ranges. Changing the page clears the ticks. A
  separate choice acts on **every row the filter keeps** (the search), which the server finds.
- **Extras, all three:**
  - **Create on the way:** a status or list name nobody has yet is created first, in the browser
    only; the commands still refuse it.
  - **The app page's actions:** its one app's status and lists.
  - **Managing the sets:** add, rename, reorder and remove statuses; create, rename and delete lists.
- **Confirmation:** a search always says how many apps it changes and asks first. Ticked rows change
  at once, and so does the app page's one app.

**Builder's calls** (the spec records each one):

- **The server writes** the user's own tables, and nothing else, through the `organize` functions.
  This amends the spec's "the server never writes". When a sync's load holds the lock, a change waits
  SQLite's 5 s, then answers 409: `another program is writing this profile's files: try again once it ends`.
  That is the commands' sentence, which becomes `db/engine.py`'s `BUSY` for both.
- **A search** is the distinct `appid` values the **applied** filter keeps, that is what the grid shows,
  never text typed into the box but not yet applied. NULL, non-integer and non-positive values are
  skipped. It runs under the page's guard and 10 s limit, and a grid without an `appid` column
  offers no Organize menu.
- **Every name travels in a JSON body,** never in an address, so a name holding `/`, `?` or `%`
  works. Names lose their surrounding spaces. A control character is refused, as the commands refuse it.
- **Reordering** statuses is new: `statuses.move`, one step up or down, in the browser only.
  YAGNI for a command until someone asks.
- **After a change,** the grid reloads its current page and clears the ticks; the app page and the
  *Statuses and lists* page reload themselves. The latter puts the focus back on the button used.
- **Each search runs its filter twice,** once to ask and once to change, since rows can change in
  between (a sync's load). The answer to the second says what it actually changed.

**The queue this part owns** (the roadmap's rule; the handoff's list):

- From milestone 2, part 5: `Naming.error` becomes `type[UserDataError]` (Task 1). The rest of part 5's
  list stays with part 3, as the roadmap assigns it.

- From milestone 3, part 1, in code this part touches:

  - `app.js`:
    - the misplaced comment above `download`;
    - every error answer read as JSON;
    - column saves landing out of order, a failed save showing the status instead of the reason,
      and a network failure left as an unhandled rejection;
    - a failing values lookup stuck on "Searching ...";
    - the page size reset to 50 on every Apply;
    - the unencoded addresses, and the `%` in a download's name;
    - a download built from unapplied text, that shows nothing while it runs;
    - the blank appid 0.
  - `cli/web.py`: `--port` out of range, and a refused privileged port.
  - `app.html`'s nav.
  - `grid()`'s `set(shown)` per column.
  - `HOSTS` missing from `__all__`.

  Task 11 deletes each of these from the roadmap. Part 1's other minors stay queued: they lie in code
  this part doesn't touch.

## Global Constraints

- CLAUDE.md's rules hold: test first; Sphinx docstrings; `__all__` in every module; English;
  Conventional Commits of at most 72 characters; parameters typed abstractly and return types specific.
- Every POST needs the server's own `Origin` (`_guard`, already in place). A page passes its data as
  JSON in `<script type="application/json">`, never as inline script, and the CSP stays as it is.
- The organize functions remain the only writers of `tracked_app`, `tracking_status`, `custom_list` and
  `custom_list_app`. The tracking date is `today()`, the local date, passed into `make_web_app`
  (`cli/web.py` passes `context.today`).
- Use GLOSSARY terms: *tracking status*, *custom list*, *account apps*, *app*, *sync*. In the browser, the
  search is "every row the filter keeps".
- Keep each pull request under 150,000 diff characters (`git diff main...HEAD | wc -c` in Git Bash).

## Review Focus

1. **A search over the catalog** (`v_games` has about 225,000 rows): an unbatched `IN (…)` exceeds
   SQLite's bound parameters and fails. Batch every organize write, and test it with a narrowed
   `SQLITE_LIMIT_VARIABLE_NUMBER` (Task 1).
1. **A sync's load holding the write lock** while the user organizes: answer 409 with the busy
   sentence, change nothing, and keep the grid usable (Task 4).
1. **Awkward names:** surrounding spaces stripped; a control character refused with the reason; `/`,
   `?`, `%` and `<script>` all work and are escaped (Tasks 4 and 8).
1. **A grid without `appid`** (`tracking_status`, `custom_list`) shows no Organize menu, and a crafted
   search on it gets 400 (Tasks 3 and 5).
1. **Another site's page posting** to any of the new routes gets 403 (Tasks 4 and 8, one test
   parametrized over every new route).

______________________________________________________________________

## Pull request A: organizing from the grid (`feat/web-organize`)

### Task 0: Branch, carry CLAUDE.md's line, commit the plan

- [ ] **Step 1:** In the main checkout, `git switch -c feat/web-organize`. The uncommitted `CLAUDE.md`
  line about `dict(result)` comes along.
- [ ] **Step 2:** Commit it alone: `docs(claude): note that dict() can't read a SQLAlchemy result`.
- [ ] **Step 3:** Copy this plan to `docs/superpowers/plans/2026-12-13-m3-part2-web-organize.md`, and in the
  roadmap fill milestone 3's part 2 decisions paragraph (the owner's decisions above).
  Commit: `docs(plans): plan milestone 3, part 2: organizing`.

### Task 1: Organize writes in batches, and creates on the way

**Files:**

- Modify: `src/steam_manager/organize/common.py`, `statuses.py`, `custom_lists.py`;
  `src/steam_manager/cli/common.py`, `cli/tracking.py`, `cli/lists.py`
- Test: `tests/steam_manager/organize/test_statuses.py`, `test_custom_lists.py`, `conftest.py`

**Interfaces:**

- Produces:

  - `organize.common.app_count(count: int) -> str` moves here from `cli/common.py` and goes in `__all__`.
    `cli/tracking.py` and `cli/lists.py` import it from here, and `cli/common.py` drops it, so the docs
    list it once.
  - `Naming.error: type[UserDataError]`.
  - `class Given(NamedTuple)` in `statuses`: `changed: int`, `had: int`, `created: bool`.
    `statuses.give(engine, status, appids, today, *, create: bool = False) -> Given`. With `create`,
    the name is cleaned (`_NAMING.clean`) and, when missing, inserted after the others in the same
    transaction.
  - `class Added(NamedTuple)` in `custom_lists`: `added: int`, `had: int`, `created: bool`.
    `custom_lists.add(engine, name, appids, *, create: bool = False) -> Added`, alike.
  - `custom_lists.known(engine: Engine, name: str) -> str`: `_NAMING.known` on its own connection, for
    a search's question (Task 4).
  - `give`, `clear`, `custom_lists.add` and `custom_lists.remove` name at most `BATCH` apps per
    statement (`itertools.batched`, as `replace` does).
  - The CLI keeps its output byte for byte. It reads `.changed`/`.had` and `.added`/`.had`, and
    `lists add` takes its "already" count from `.had`.

- [ ] **Step 1: Write the failing tests.**

  - The conftest gains `narrow_engine`: an engine over the fixture's file whose connections call
    `setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)`.
  - `test_give_names_more_apps_than_a_statement_binds`: give `playing` to appids 1..1,200 on
    `narrow_engine` → `Given(1200, 0, False)`; again → `Given(0, 1200, False)`.
  - `test_clear_names_more_apps_than_a_statement_binds`, `test_add_names_more_apps_than_a_statement_binds`,
    `test_remove_names_more_apps_than_a_statement_binds`: the same shape, counts 1,200.
  - `test_give_creates_the_status_when_asked`: `give(engine, "  wishlisted ", [620], today, create=True)`
    → `Given(1, 0, True)`. `listed(engine)[-1] == ("wishlisted", 1)`, after `on-hold`.
  - `test_give_with_create_refuses_a_control_character`: `"a\x1bb"` → `UserDataError`, nothing written.
  - `test_add_creates_the_list_when_asked`: `add(engine, " favs ", [620, 400], create=True)` →
    `Added(2, 0, True)`, and `listed` holds `("favs", 2)`.
  - `test_known_names_the_lists_there_are`: an unknown list → `ListError` naming the lists.

- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/organize -q`: the new tests fail. The batch tests
  fail with `too many SQL variables`.

- [ ] **Step 3:** Implement. Existing CLI tests stay green unchanged.

- [ ] **Step 4:** `uv run pytest tests/steam_manager/organize tests/steam_manager/cli -q` passes;
  `just check`.

- [ ] **Step 5:** Commit: `fix(organize): name apps in batches, and create on request`. Split it as
  `refactor(organize): …` (app_count, Naming.error) plus `feat(organize): …` when the hooks make
  one commit awkward.

### Task 2: `web --port` refuses what no socket takes

**Files:** Modify `src/steam_manager/cli/web.py`; Test `tests/steam_manager/cli/test_web.py`.

- `port: Annotated[int, Parameter(validator=validators.Number(gte=0, lte=65535))] = 8765`.

- A `PermissionError` from `socket.create_server` → `fail(f"port {port} is refused to this program: choose another with --port")`.
  Any other `OSError` keeps the "is taken" line.

- [ ] **Step 1:** Write the failing tests:

  - `test_web_refuses_a_port_out_of_range`, parametrized over 70000 and -1: exit 1, no traceback, and
    no profile opened;
  - `test_web_names_a_refused_port`: `create_server` monkeypatched to raise `PermissionError` → that line.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `fix(cli): refuse a port no socket can take`.

### Task 3: The apps a filter keeps

**Files:** Modify `src/steam_manager/browse/grid.py`; Test `tests/steam_manager/browse/test_grid.py`.

**Interfaces:**

- Produces `filtered_appids(engine: Engine, name: str, *, where: str) -> list[int]`, in `__all__`:

  - it runs `_check_name`, then refuses a name without an `appid` column (`QueryError`:
    `{name} has no appid column`);
  - it runs `SELECT DISTINCT "appid" FROM (\n<select_text(name, columns=("appid",), where=where, order="")>\n)`
    under `guarded(connection, seconds=QUERY_SECONDS)`, mapping `DBAPIError` through `query_error`;
  - it returns the sorted integers ≥ 1, skipping NULL, non-integers and values below 1.

- [ ] **Step 1: Write the failing tests:**

  - `test_filtered_appids_keeps_what_the_filter_keeps`: on a table with repeated appids, each once,
    sorted, and only those the filter keeps;
  - `test_filtered_appids_skips_what_names_no_app`: a user-made table holding NULL, 0, -5 and `'x'`
    beside 620 → `[620]`;
  - `test_filtered_appids_refuses_a_grid_without_appid`, on `tracking_status`;
  - `test_filtered_appids_refuses_a_bad_filter` (`1; DROP TABLE app`), and
    `test_filtered_appids_stops_at_the_limit`: `QUERY_SECONDS` monkeypatched small with a
    `randomblob` filter, as the page's limit test does.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(browse): find the apps a grid's filter keeps`.

### Task 4: Organize from the server

**Files:**

- Modify: `src/steam_manager/web/app.py`, `src/steam_manager/cli/web.py`, `src/steam_manager/db/engine.py`,
  `src/steam_manager/cli/__init__.py`
- Test: `tests/steam_manager/web/test_app.py`, `tests/steam_manager/cli/test_web.py`

**Interfaces:**

- Consumes: Task 1's `give`, `clear`, `custom_lists.add`, `custom_lists.remove`, `known`, `listed` and
  `app_count`; `unknown_apps`; Task 3's `filtered_appids`.

- Produces:

  - `db.engine.BUSY: Final = "another program is writing this profile's files: try again once it ends"`.
    `cli/__init__.py` uses it.

  - `WebProfile.writer: Engine`: `open_database(folder / DATABASE_FILE)`, opened in `_opened` and
    disposed of with the reader.

  - `make_web_app(profiles, *, today: Callable[[], date] = date.today)`. `cli/web.py` passes
    `context.today`.

  - `class OrganizeAction(StrEnum)` in `web/app.py`, in `__all__`: `SET_STATUS = "set-status"`,
    `CLEAR_STATUS = "clear-status"`, `ADD_TO_LIST = "add-to-list"`, `REMOVE_FROM_LIST = "remove-from-list"`.

  - `POST /p/{steamid}/organize`, its body a private Pydantic model:

    - `action: OrganizeAction`;
    - `target: str = ""`;
    - `appids: list[PositiveInt] | None = None`;
    - `grid: str | None = None`;
    - `where: str = ""`;
    - `apply: bool = False`.

    Exactly one of `appids` and `grid` is given; otherwise 400 with
    `name the apps, or the grid whose filter keeps them`.

  - What it answers:

    - for `appids`, or a `grid` with `apply`: it changes, then answers
      `{"apps": n, "message": …, "statuses": [names], "lists": [names]}`;
    - for a `grid` without `apply`: `{"apps": n, "question": …}`, after checking the target (cleaned
      for set and add, `known` for remove);
    - when the filter keeps no app: `{"apps": 0, "message": "The filter keeps no app."}`.

  - Its errors: `UserDataError` or `QueryError` → 400 `{"error"}`. An unknown profile or grid → 404.
    An `OperationalError` that `is_busy` → 409 `{"error": BUSY}`; any other is re-raised.

  - Its copy (`N` is `app_count`; the parts in brackets show only when they apply):

    - set: `Gave {status} to {N}[; {N had} had it already].[ Created the status {status}.]`
    - clear: `Cleared the status of {N}.`
    - add: `Added {N} to {list}[; {N had} {was|were} in it already].[ Created the list {list}.]`
    - remove: `Took {N} out of {list}.`
    - set and add then append, for apps no sync has fetched yet,
      ` {N} {isn't|aren't} in the database yet: the next sync fetches {it|them}.`
    - the questions:
      - `Give the status {status} to {N}, every one the filter keeps?[ It creates the status {status}.]`
      - `Clear the status of {N}, every one the filter keeps?`
      - `Add {N}, every one the filter keeps, to {list}?[ It creates the list {list}.]`
      - `Take {N}, every one the filter keeps, out of {list}?`

  Register the route in a new `_organizing(app, served, today)` helper, beside `_choosing`.
  Add `HOSTS` to `__all__`.

- [ ] **Step 1: Write the failing tests.** The `web_profile` helper opens a writer too, and the fixture
  disposes of it. `make_web_app` gets `today=lambda: date(2026, 12, 13)`. Every POST sends
  `Origin: LOCAL`.

  - `test_organize_gives_ticked_apps_a_status`: `[620]`, `playing` → "Gave playing to 1 app.", and
    `tracked_app` holds `(620, "playing", "2026-12-13")`;
  - `test_organize_creates_a_status_on_the_way`: `" wishlisted "` → the message ends with
    "Created the status wishlisted.", and `statuses[-1] == "wishlisted"`;
  - `test_organize_clears_a_status`, and `test_organize_adds_to_and_removes_from_a_list`;
  - `test_organize_names_apps_no_sync_has_fetched`: `[999999]` → "… 1 app isn't in the database yet:
    the next sync fetches it.";
  - `test_organize_a_search_asks_first`:
    - `grid="v_games"`, `where="appid = 620"` →
      `{"apps": 1, "question": "Give the status playing to 1 app, every one the filter keeps?"}`,
      and nothing changed;
    - the same with `apply` → changed;
  - `test_organize_a_search_that_keeps_no_app`;
  - `test_organize_refuses_a_bad_request`, parametrized:
    - both scopes or neither → 400;
    - an unknown grid → 404;
    - `tracking_status` as the grid → 400;
    - `1; DROP TABLE app` → 400;
    - target `"a\x1bb"` → 400;
    - removing from an unknown list → 400 naming the lists;
  - `test_organize_names_a_busy_database`: the organize function monkeypatched to raise a busy
    `OperationalError`, built as `tests/steam_manager/cli/test___init__.py`'s busy test builds one
    → 409 with `BUSY`;
  - `test_new_routes_need_our_origin`: parametrized over the new POST routes (this one now, Task 8's
    later); without `Origin` → 403, and nothing changed;
  - `test_web_passes_the_local_date` in `test_web.py`: the app gets `context.today`.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(web): give rows a tracking status or a custom list`.

### Task 5: The grid's Organize menu, ticks and the shared request module

**Files:**

- Create: `src/steam_manager/web/static/request.js`
- Modify: `src/steam_manager/web/static/app.js`, `app.css`, `templates/grid.html`, `web/app.py` (`grid()`)
- Test: `tests/steam_manager/web/test_app.py`

**Interfaces:**

- `request.js`, an ES module:

  - `export async function getJSON(url, params)`;
  - `export async function sendJSON(method, url, body)`: a 204 resolves `null`.

  Both throw `Error(reason)`. The reason is the body's `error`, else `detail` when it is a string,
  else the first `detail[].msg` (a 422), else the body's text when it isn't JSON (the guard's
  plain-text 403), else `${status} ${statusText}`.

- `app.js` becomes `<script type="module">` and imports them.

- `grid()` takes `size: int = 50` (one not in `PAGE_SIZES` reads as 50). Its config adds:

  - `"name"`;
  - `"size"`;
  - `"organize"`: `/p/{steamid}/organize`, or `null` when the grid has no `appid` column.

  Every address naming the grid is `quote(name, safe="")`. `set(shown)` is built once. The
  page gets `<datalist id="statuses">` and `<datalist id="lists">` from `statuses.listed` and
  `custom_lists.listed` on the reader.

- `grid.html`, when `config.organize`:

  - `<details id="organize"><summary>Organize</summary>` holds a form with:
    - an *Apps* fieldset of two radios, `Ticked rows (<output id="ticked">0</output>)` (the default)
      and `Every row the filter keeps`;
    - an *Action* select of the four actions, worded "Set the tracking status", "Clear the tracking
      status", "Add to a custom list" and "Remove from a custom list";
    - a *Name* input whose `list` follows the action, disabled for clear;
    - an Apply button;
  - `<p id="message" role="status">` sits beside `#error`;
  - the query form gains a hidden `size`.

- `app.js`:

  - **Ticks:**
    - `rowHeader: {formatter: "rowSelection", titleFormatter: "rowSelection", headerSort: false, resizable: false, hozAlign: "center", width: 40}`;
    - `selectableRows: true` and `selectableRowsRangeMode: "click"`, only when `config.organize`;
    - `rowSelectionChanged` updates `#ticked`.
  - **Organize submit:**
    - ticked, with none ticked → `showError("tick the rows to organize first")`;
    - ticked → post `appids` from `getSelectedData()`;
    - the filter → post `{grid: config.name, where: config.where}`; a `question` →
      `window.confirm(question)` → post again with `apply: true`;
    - a `message` shows in `#message`; the datalists refresh from `statuses` and `lists`; then
      `deselectRow()`, and `setPage(getPage())` reloads the page (check in the browser that it
      fetches again; else `setData()`).
  - **Part 1's minors:**
    - move the "Keep the columns shown…" comment onto `keepColumns`;
    - chain the column saves on one promise, and show the reason of a failed one;
    - a failed `valuesLookup` → `showError`, and resolve `[]`;
    - `pageSizeChanged` writes the hidden `size`, and `paginationSize` is `config.size`;
    - a download uses `config.where` and `config.order` (what the grid shows), is named from
      `config.name`, shows "Preparing the download…" in `#message`, and catches its failures;
    - an `appid` cell links whenever its value isn't null: a formatter that returns an `<a>`, since
      the `link` formatter blanks 0.

- [ ] **Step 1: Write the failing tests:**

  - `test_grid_offers_organizing_only_with_appids`: `v_games`' config has `organize`, and its page has
    `id="organize"`; the `tracking_status` table's has `null` and no menu;
  - `test_grid_lists_the_statuses_and_lists`: the five default statuses as `<option value=…>` in order,
    and a list created first;
  - `test_grid_keeps_the_page_size`: `?size=100` → `config["size"] == 100`, and `?size=7` → 50;
  - `test_grid_addresses_are_encoded`: a user-made table `app?x` →
    `config["rows"] == f"/p/{STEAMID}/rows/app%3Fx"`, and `config["name"] == "app?x"`;
  - `test_grid_loads_its_script_as_a_module`: `<script type="module" src="/static/app.js">`, and
    `/static/request.js` answers 200.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit as two commits:

  - `refactor(web): share the grid's requests as a module`: request.js plus part 1's minors;
  - `feat(web): organize ticked rows or every row the filter keeps`.

### Task 6: Docs, the browser check, pull request A

- [ ] **Step 1:** Update the docs:
  - `docs/usage/web.md` gets *Organizing apps*: ticks and shift-click, the filter's question,
    creating on the way, and the busy line. Its "While it runs, it only reads the profiles" becomes
    "it changes only your tracking statuses and custom lists";
  - `docs/usage/tracking.md` links it;
  - the spec's web section takes the owner's decisions and the builder's calls above (PR A's half);
  - a CHANGELOG *Added* entry.
- [ ] **Step 2: In the browser.** Use the *real-profile-copy-check* recipe: a scratch
  `STEAM_MANAGER_HOME` holding a copy of the profile,
  `uv run steam-manager web --no-browser --port 8766` moved to the background, and Playwright
  (`uv run --isolated --no-project --python 3.13 --with playwright python -I <script>`, Chrome
  channel). Confirm:
  - ticking three rows, and shift-clicking a range, counts them; Set status and Add to list change
    those rows, which show the new values after the reload;
  - a search on `v_owned` asks with the right count, Cancel changes nothing, OK changes them;
  - Space ticks a row from the keyboard;
  - the page size survives Apply;
  - a download names its file from the grid;
  - the console has no CSP violations or errors;
  - the real profile's files keep their size and mtime.
- [ ] **Step 3:** Run `just docs` and `just check`, and keep `git diff main...HEAD | wc -c` under
  150,000. Push, open pull request A (never a draft), dispatch one fresh reviewer on Opus, regrade
  the findings, fix the Critical and Important ones in one pass (each seen failing first), ledger the
  Minor ones, and merge by rebase on green CI.

## Pull request B: the app page and the Statuses and lists page (`feat/web-organize-sets`)

Branch from `main` once A is merged.

### Task 7: Organize reads an app's status and lists, and moves a status

**Files:** Modify `organize/statuses.py`, `organize/custom_lists.py`; Test their mirrors.

**Interfaces:**

- `statuses.status_of(engine: Engine, appid: int) -> str | None`.

- `custom_lists.lists_of(engine: Engine, appid: int) -> list[str]`, by name.

- `statuses.move(engine: Engine, name: str, *, up: bool) -> None`. It swaps the status's position with
  its neighbour's, through a free position, since `position` is UNIQUE. At either end it raises
  `StatusError`: `{name} is already first` or `{name} is already last`. An unknown name raises
  `StatusError` too.

- [ ] **Step 1: Write the failing tests:**

  - `test_status_of_reads_an_apps_status` (and `None` for none);
  - `test_lists_of_reads_an_apps_lists`;
  - `test_move_swaps_a_status_with_its_neighbour`: `played` up →
    `backlog, played, playing, dropped, on-hold`, and the counts are kept;
  - `test_move_refuses_past_either_end`.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(organize): read an app's status and lists, and move a status`.

### Task 8: The Statuses and lists page

**Files:**

- Create: `src/steam_manager/web/templates/organize.html`, `src/steam_manager/web/static/forms.js`
- Modify: `web/app.py`, `templates/grid.html` (a nav link), `app.css`
- Test: `tests/steam_manager/web/test_app.py`

**Interfaces:**

- `GET /p/{steamid}/statuses-and-lists` renders `organize.html` from `statuses.listed` and
  `custom_lists.listed` (the reader).

- POST routes, each a JSON body. Each answers 204, or 400/409 as in Task 4, through one shared
  `_changed(change: Callable[[], object]) -> Response`:

  - `/p/{steamid}/statuses/add` `{name}`;
  - `/p/{steamid}/statuses/rename` `{name, new}`;
  - `/p/{steamid}/statuses/move` `{name, up}`;
  - `/p/{steamid}/statuses/remove` `{name, to}`: `to` `""` means none, else the apps move to it,
    dated `today()`;
  - `/p/{steamid}/lists/create` `{name}`;
  - `/p/{steamid}/lists/rename` `{name, new}`;
  - `/p/{steamid}/lists/delete` `{name}`.

- `forms.js`, an ES module importing `sendJSON` from `request.js`, posts every `form[data-post]`:

  - fields become JSON: an element with `data-array` gives an array; `up` is `"true"` or `"false"`,
    which Pydantic reads;
  - a `data-confirm` form asks `window.confirm` first;
  - on success it keeps the submitter's `data-key` in `sessionStorage` and reloads; on load it focuses
    `[data-key="…"]` (`CSS.escape`);
  - on failure it shows the reason in `#error`.

- `organize.html`:

  - the statuses come in order, each with its count, Up and Down (disabled at the ends), Rename (a
    text input), and Remove. Remove holds a "move its apps to" select of the other statuses, `required`
    when the count is above 0;
  - then *Add a status*;
  - the lists, each with its count, Rename and Delete. Delete carries
    `data-confirm="Delete the list {name} and its {N}?"` (the command's question) when it holds apps;
  - then *Create a list*.

  The grid's and the app page's navs link to the page as "Statuses and lists".

- [ ] **Step 1: Write the failing tests:**

  - `test_statuses_and_lists_page_lists_them`: the five defaults in order with their counts, and a
    list with its count;
  - `test_status_routes_change_the_statuses`: add, rename, move and remove with `to`, each 204 and seen
    in `listed`;
  - `test_list_routes_change_the_lists`: create, rename and delete;
  - `test_set_routes_refuse_with_the_reason`: a name taken; an unknown one; a control character;
    removing a held status without `to` → 400 with the organize message;
  - `test_set_routes_take_any_name`: `a/b?c%` is created, renamed and deleted, and
    `<script>x</script>` shows escaped;
  - `test_new_routes_need_our_origin` extends to these seven routes.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(web): add, rename, reorder and remove statuses and lists`.

### Task 9: The app page organizes its app

**Files:** Modify `templates/app.html`, `web/app.py` (`app_page`), `app.css`; Test `test_app.py`.

- An *Organize* section below the links:

  - "Tracking status: {status or none}", a form posting `{action: "set-status", target, appids: [appid]}`
    to Task 4's route (an input with `list="statuses"`, so a new name creates one), and a Clear form
    when it has one;
  - "Custom lists:" a Take out form per list it is in, and a form adding it to one, with
    `list="lists"`.

  All of them are `data-post` forms (forms.js), with `appids` as a hidden `data-array` input. The page
  reads `status_of`, `lists_of`, and every status and list name, through the reader.

- Part 1's minor: the nav, labelled "Profile", links `/` with the SteamID, as the grid's does, then
  "Statuses and lists".

- [ ] **Step 1: Write the failing tests:**

  - `test_app_page_organizes_its_app`: the page holds the forms, the current status, a Take out form
    for its list, and both datalists;
  - posting the page's set form's body through the client changes `tracked_app`;
  - `test_app_page_nav_links_the_profile_and_the_sets`.

- [ ] **Step 2:** They fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(web): organize an app from its page`.

### Task 10: Docs, the browser check, pull request B

- [ ] **Step 1:** Update the docs:
  - `web.md` gets *An app's page* (its Organize section) and *Statuses and lists*;
  - the spec's web section takes PR B's half: `move` is browser-only, and the names go in the bodies;
  - CHANGELOG.
- [ ] **Step 2: In the browser** (as Task 6):
  - on an app's page, set a new status by typing it, take it out of a list, and see both after the
    reload;
  - on Statuses and lists:
    - Up and Down keep the focus on the moved status's button;
    - renaming a list keeps its apps;
    - deleting a list with apps asks first;
    - removing a held status needs a target, and moves its apps;
  - the console stays clean, and the real profile is untouched.
- [ ] **Step 3:** Run the gates, open pull request B, review, fix, and merge, as in Task 6.

### Task 11: Wrap-up

- [ ] **Step 1:** Update the roadmap:

  - fill in part 2's pull requests;
  - delete every minor listed under *The queue this part owns*;
  - carry this part's Minor findings into *Deferred minors* under *Milestone 3, part 2*;
  - note any owed item.

  Commit: `docs(plans): close milestone 3, part 2 in the roadmap`, through a small pull request, as
  part 1 closed.

- [ ] **Step 2:** Report every ruling, with its cost if wrong, and every deferred minor, to the owner.
  Delete the ledger. Write a handoff for part 3 in `~/.claude/plans/`. Offer to save any durable lesson
  (CLAUDE.md, memory).

## Verification

- **Each pull request:** `just check` (every hook, then the tests at 90% branch coverage), `just docs`
  with no warnings, then CI on Ubuntu, Windows and macOS.
- **Pinned by tests, not only by the browser:**
  - batching under a narrowed variable limit (Task 1);
  - the search's guard and limit (Task 3);
  - the question before a search, the busy 409, and the Origin check on every new route (Tasks 4
    and 8);
  - escaping and awkward names (Task 8).
- **End to end:** the Playwright checks in Tasks 6 and 10, on a scratch copy of the profile. Then
  `uv run steam-manager tracking show` and `lists show` on that copy agree with what the browser did,
  and the real profile's files keep their size and mtime.
