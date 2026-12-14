# The Web Interface: Charts (milestone 3, part 5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** chart any report or table in the browser: a bar chart, a histogram, a line over dates or a
scatter chart of the rows its filter keeps, from a Chart page whose address holds the whole chart.
Before that, pay down all of part 4's deferred minors; after it, close milestone 3 as 0.3.0.

**Architecture:** a new module, `browse/chart.py`, turns a grid, its applied filter and order, and the
chart asked for into the figures to draw. Its SQL aggregates on the server, under the grid's guard
and time limit, so the browser gets only bars, bins, periods, or at most 5,000 points. A new module,
`web/charts.py`, serves `GET /p/<steamid>/chart/<name>`: a page whose GET form *is* the chart, so its
address keeps it. Chart.js, vendored as Tabulator is, draws it in a canvas from the page's JSON; a
table under the canvas holds the same figures. Three pull requests: **A** part 4's minors,
**B** charts, **C** the release.

**Tech stack:** Chart.js 4.6.3 (MIT): its `dist/chart.umd.min.js`, a classic script as Tabulator's is. It
injects no CSS and sets only its own canvas's style through the DOM (checked on Context7,
2026-12-14), so the Content-Security-Policy stays as it is. Nothing new in Python.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *The web interface (milestone 3)*
(line 407), *Reports* (1355), *Left to the builder* (1764). Roadmap: `docs/superpowers/plans/README.md`.

## Context

Part 4 is merged (#74–#75, #81–#82, #85), and so are the web linters (#86: Biome for the pages' JS and
CSS, djLint for the templates). Charts are the last part of milestone 3 in the owner's order of
2026-12-12, and the spec leaves the chart library to the builder. No notebook drew charts, so there is
no prior work to match. Sourcery's budget is spent until 2027-01-07. Before Task 1, ask the owner
whether a sync runs on this machine; if one does, follow CLAUDE.md's worktree recipe.

**The owner's decisions (2026-12-14):**

- **Chart any grid.** Every report and table gets a Chart page that draws the rows its WHERE box
  keeps. The user picks the kind, the column to chart, and what to measure. No fixed dashboard.
- **Kinds:** a bar chart, a histogram, a line over dates, a scatter chart.
- **Keeping:** a chart lives in its address and nowhere else. Saved charts wait for milestone 6's
  saved filters and rankings.
- **Minors:** part 5 pays down all of part 4's deferred minors, as milestone 2's part 5 did for its
  parts 3 and 4: milestone 3 has no part 6.

**Builder's calls** (Task 9 writes each into the spec):

- **The library:** Chart.js 4.6.3, under `web/static/vendor/chartjs/` (`chart.umd.min.js`, `LICENSE.md`, a
  README with the checksums and the update steps), byte for byte from the npm tarball, as Tabulator's.
- **The address:** `GET /p/<steamid>/chart/<name>` takes `where` and `order` (the grid's applied boxes), and
  `kind` (`bar`, `histogram`, `line`, `scatter`), `x`, `y`, `measure` (`count`, `sum`, `avg`;
  `count` by default), `bins` (10, 20 or 50; 20 by default) and `by` (`year`, `month`; `year` by
  default). Each is text: a value the page doesn't offer is refused on the page, not with a JSON 422.
  Without `kind`, the page shows the form alone. Each grid's menus gain a *Chart* link that carries its
  applied filter and order; the Chart page's *Grid* link carries them back.
- **Bar:** the rows grouped by x's value. A list column counts each of its names: a JSON list
  through `json_each`, `genres` split on `, `. An empty list and a blank value both count under
  `(blank)`. A flag shows `yes` and `no`, blank counting as no, as the header filter reads it. The
  measure is the count of rows, or the sum or average of a number column y. The 50 largest bars show
  (`MOST_BARS`), largest first, ties by label. A number x keeps its own order, ascending, blank last,
  and shows its first 50 values. The caption says how many bars were left out.
- **Histogram:** a number x in about `bins` bins of a round width: 1, 2 or 5 × 10ⁿ, at least 1 when
  every value is an integer. The first bin starts at the minimum rounded down to that width. A bin
  holds its lower bound but not its upper one, so the last bin holds the maximum. Empty bins show 0.
  A blank, or text in the column, is left out and counted.
- **Line:** x's dates by year (`%Y`) or month (`%Y-%m`). Text is read by SQLite's `date()`; an integer
  is read as Unix time (`'unixepoch'`), as the reports' `epoch` columns hold dates. A value that is no
  date is left out and counted. Every period from the first to the last shows: an empty one as 0
  for a count or a sum, and blank for an average. At most 1,200 periods (`MOST_PERIODS`); a longer
  span is refused with what to do. A list or flag x is refused.
- **Scatter:** one point per row whose x and y are both numbers, in the grid's order, the first
  5,000 of them (`MOST_POINTS`). The ORDER BY box chooses which points show. A point's tooltip names
  its row's `name`, and a click opens its app's page when the grid has an `appid` column.
- **Safety:** one chart's queries run together under the grid's `guarded` and `QUERY_SECONDS` (10 s).
  Columns are checked against the grid's and quoted. A refusal shows under the form, with status 400,
  and nothing is drawn: a bad fragment, a column the grid lacks, a kind that needs a number column,
  the time limit, or SQLite's own message. Another site's page can open a chart only by navigating
  to it, as it can a grid (the existing guard).
- **Look** (the dataviz skill): one series, so one hue and no legend. The reference palette's blue
  is `--series: #257de0` in light mode and `#338ced` under `prefers-color-scheme: dark`, in `app.css`.
  Axis text uses the page's computed `color`; the grid lines use the borders' `#8884`. Bars have
  4 px rounded ends at the top, and histogram bins have a 2 px gap between them. Lines are 2 px;
  scatter markers are 4 px in radius. Animation is off, and the tooltips are Chart.js's own. The
  canvas has `role="img"` and an `aria-label` the server writes. A *Data* table (`<details>`), drawn by
  the server, holds the same figures.
- **Left out:** clicking a bar to see its rows in the grid (add when asked: the bar's condition is
  `column_filter`'s), downloading a chart, and more than one series (a second measure would need a
  second axis, which the dataviz rules forbid, or a second chart).
- **Release:** once B merges, milestone 3 closes as 0.3.0, as milestone 2 did (e612aaa).

**The queue:** all 23 of part 4's deferred minors, in PR A.

## Global Constraints

- CLAUDE.md's rules: test first; Sphinx docstrings; `__all__` in every new module; tests mirror `src/`
  (`browse/chart.py` → `tests/steam_manager/browse/test_chart.py`, `web/charts.py` →
  `tests/steam_manager/web/test_charts.py`); English; the glossary's terms (an **app**, never a game,
  unless it is one; no unqualified "category": a bar chart's groups are *bars*).
- A page passes its data to its script as JSON (`|tojson` in `<script type="application/json">`),
  never as inline script. The CSP stays as it is. No Node toolchain: Biome and djLint run as hooks.
- Commits follow Conventional Commits, at most 72 characters, with a body that says why.
- Every PR: `just check`, plus `just docs` when docs or docstrings changed; under 150,000 diff
  characters (`git diff main...HEAD | wc -c` in Git Bash; `.gitattributes`' `-diff` keeps the vendored
  file out of it); never a draft; one fresh reviewer on Opus; merged by rebase on green CI.
- Files with LF line endings (`write_bytes` in Python).
- Browser checks run on a scratch copy of a real profile (memory: *Real-profile copy check*), never
  the live one.

## Review Focus

1. **A grid of 200,000 rows** (`v_games`, the `app` table): each kind answers within the time limit or
   says so. A scatter chart sends 5,000 points, and a bar chart of `name` sends 50 bars and says how
   many it left out. Task 7: `test_a_large_grid_sends_at_most_its_limits`.
1. **Store text in a label** (`</script>`, HTML): it never runs as script and never breaks the page's
   JSON or its table. Task 8: `test_chart_page_escapes_its_labels`.
1. **A filter that keeps no rows:** every kind draws nothing, says so, and raises no error (a
   histogram's minimum is NULL then). Task 7: `test_every_kind_of_no_rows_is_empty`.
1. **Odd values:** text stored in a number column (views are loosely typed), negative numbers, and
   one value repeated in every row. Each is left out and counted, binned, or put in one bin. Task 7:
   `test_histogram_leaves_out_text_in_a_number_column`, `test_histogram_bins_negative_numbers`,
   `test_histogram_of_one_value_has_one_bin`.
1. **A stray far date** (1970 from a 0 timestamp, the year 1000 or 9999): by month, the span would be
   thousands of periods. The page refuses it and says to chart by year or filter the dates, instead
   of sending them. Task 7: `test_line_refuses_too_many_periods`.

______________________________________________________________________

## PR A: part 4's minors

### Task 1: Start the stage

- [ ] `git switch main && git pull --ff-only && git switch -c fix/m3p5-minors`. Copy this plan to
  `docs/superpowers/plans/2026-12-14-m3-part5-web-charts.md`. In the roadmap, add the paragraph
  *The owner's decisions of 2026-12-14, for part 5* (the four decisions and the plan's file name).
  Start the ledger with the executing-plans scripts.

### Task 2: Sync and command-line minors

- **Files:** `src/steam_manager/sync.py`, `profiles.py`, `cli/common.py`, `actions/__init__.py`,
  `actions/context.py`, `actions/profiles.py`, the spec, `CLAUDE.md`, CHANGELOG, their tests.
- [ ] **The genres of chosen apps:** `_genres(self, among: AbstractSet[int] | None = None)` limits the
  holders to `among`, and a sync of chosen apps calls it with them. A chosen app's own unnamed genre is
  then named, and no other app is asked. Test `test_chosen_apps_ask_their_own_unnamed_genres`: an
  unnamed genre held by a chosen app is asked about; one held only by an app not chosen isn't. It
  replaces `test_chosen_apps_ask_no_genre_names`. Amend the CHANGELOG's *a sync of chosen apps asks
  no genre names: their holder may be another app*, `apps`' docstring, and the spec's *Sync* wherever it
  says so.
- [ ] **`_waiting`'s docstring:** `:raise PermissionError: When it is refused: at once off Windows, and on Windows after :data:`REPLACE_SECONDS`.`
- [ ] **The spec's progress paragraph:** "An open that skips the load, as a `tracking` or `lists`
  command's on a loaded profile, shows no part; a sync's open of an up-to-date archive still shows
  `opening: done`."
- [ ] **CLAUDE.md's lazy-import item:** drop its last sentence, about `organizing` (the lazy `contextlib`
  import it explained moved to `actions/context.py`). Run `rg -n "lazy from contextlib" src` first: if a
  module still returns a context manager instead of using `@contextmanager` for that reason, name that
  module instead.
- [ ] **`cli/common.py`:** import `showing` plainly (`cli.output` loads `steam_manager.sync` already).
- [ ] **`stderr_progress`' environment:** test `test_stderr_progress_reads_the_contexts_environment`
  in `tests/steam_manager/cli/test_output.py`: a context whose environ sets `COLUMNS=37` gives a console
  37 wide. See it fail with `_environ=` removed, then put the argument back.
- [ ] **Docstrings:** `Context`: "What the commands and the web server run with…".
  `actions/__init__`: `summaries` is no action; it words how a sync ended, for both callers.
  `add_profile`'s `:param settings:`: "The profile's settings, already checked; their SteamID, a
  stand-in, is replaced by the account's."
- [ ] One commit per fix.

### Task 3: Web server minors

- **Files:** `src/steam_manager/web/syncs.py`, `web/common.py`, `web/profile.py`, `web/signin.py`,
  their tests.
- **Produces:** `Runs.forget(steamid: int) -> None` (drops a profile's last run).
  `changing_profile(runs: Runs, steamid: int) -> AbstractContextManager[JSONResponse | None]`, in
  `web/common.py`, which replaces `running_refusal`. It yields the 409 while the profile's sync runs.
  Otherwise it holds the profile until the block ends (a count per profile, so two tabs' holds may
  overlap), and `Runs.start` refuses a held profile: 409
  `<steamid>'s sign-in or profile is changing: start the sync once that ends`.
  `POST /p/<steamid>/signin/cancel` answers 204.
- [ ] **A run whose handler raises:** `Runs._run` starts at `failed`, with the reason `The sync failed`,
  and turns `ended` only once the work returns. The `BaseException` branch logs as the `Exception`
  one does. Tests: work raising an exception whose `__str__` raises ends `failed` with the summary
  `["The sync failed"]`; work raising `SystemExit` logs `the sync of <id> failed` (caplog).
- [ ] **A save racing a removal:** the removal holds `saving` too (pass it to `_changing`). A save
  looks its profile up again under `saving` and answers 404 when it is gone. Test
  `test_a_save_after_a_removal_serves_nothing`: a save that waits while a gated removal runs
  answers 404, and `/p/<id>/profile` stays 404.
- [ ] **An addition whose open fails:** `add` deletes the new folder (`shutil.rmtree`) when
  `open_profile` or `WebProfile.open` raises, and answers 500
  `{"error": "can't open the new profile: <reason>"}`. Test: `open_profile` patched to raise leaves no
  folder, and the same addition then succeeds. `WebProfile.open` lists `:raise RuntimeError:` and
  `:raise sqlalchemy.exc.DatabaseError:` as `open_database` does.
- [ ] **The old run of a removed profile:** the removal calls `runs.forget`. Test: run, remove, add the
  same account, and `/sync/progress` says `idle`.
- [ ] **What a removal says:** `{"go": "/profiles", "message": "Removed <folder>."}`, the command's
  sentence. Test on the answer; Task 4 shows it.
- [ ] **The sign-ins' writes:** every write of `_pending` (the beginnings, `token`, `signout`, cancel)
  goes through `_set(steamid, pending | None)` under `_lock`; `_settle` keeps its compare-and-set. Test:
  `_pending` replaced by a dict whose writes assert `_lock.locked()`, with each route run once.
- [ ] **A sync racing a sign-out or a removal:** every sign-in route (each can end or keep a sign-in)
  and the removal run inside `changing_profile`. Tests: while a gated `sign_out` runs,
  `/sync/run` answers 409 with the message above; while a sync runs, a sign-out answers today's 409.
- [ ] **Cancel:** `POST …/signin/cancel` drops the sign-in that waits. Test: a poll after it answers 409
  `no sign-in is going on for <steamid>`.
- [ ] One commit per fix.

### Task 4: Page minors

- **Files:** `src/steam_manager/web/static/forms.js`, `request.js`, `signin.js`, `templates/profile.html`,
  `profiles.html`, the template tests.
- [ ] **forms.js:** a refusal empties the form's `input[type=password]` fields. An answer's `message` is
  kept for the page that `go` opens, as for a reload, and `profiles.html` loads forms.js if it doesn't.
- [ ] **request.js:** delete the `Array.isArray(body.detail)` branch (the server answers 400 with `error`).
- [ ] **signin.js:** `waits()` hides the QR code, the code form and the approval line, so a QR
  beginning after a refused code leaves none of them. While a password sign-in polls, `#message`
  says `Waiting for Steam to confirm the sign-in…`. A *Cancel* button (`#signin-cancel`) shows while a
  sign-in waits: it stops the polls, hides the forms, enables the starts again, and sends cancel.
- [ ] **profile.html:** under the QR button: "Beginning ends the sign-in the profile has, before the
  code is scanned." Template test.
- [ ] Check in Chrome on a scratch home with Gabe Newell's SteamID (76561197960287930), never the
  owner's: a refused key empties its box; a removal shows its message on Profiles; QR, Cancel, QR.
- [ ] One commit per fix.

### Task 5: Test minors, then PR A

- **Files:** create `tests/steam_manager/fakes.py`; modify `tests/steam_manager/cli/conftest.py` and every
  test module importing from it outside `cli/`, `tests/steam_manager/web/test_profile.py`,
  `web/test_signin.py`, `actions/test_signin.py`.
- [ ] **Shared fakes:** `GABEN`, `OTHER`, `NOW`, `ACCESS`, `REPLACEMENT`, `NO_STORE`, `Auth`, `fake_context`
  and `add_profile` move to `tests/steam_manager/fakes.py` (a helper, not a test module).
  `cli/conftest.py` imports them from there, and `rg "cli.conftest import" tests --glob '!tests/steam_manager/cli/**'`
  finds nothing. Commit `test: share the fakes outside the cli tests`.
- [ ] **Missing tests:** a malformed `igdb/keep` and `itad/keep` body answers 400 without its input; a
  password sign-in answer with both a code and an approval (`state` `code`, `approval` set); an empty
  password answers 400 `no password was given`.
- [ ] `tests/steam_manager/actions/test_signin.py`' docstring names what it tests now.
- [ ] **The two `ResourceWarning`s** (`superpowers:systematic-debugging`): find their source with
  `PYTHONTRACEMALLOC=25 uv run pytest -W error::ResourceWarning tests/steam_manager/cli/test_web.py`,
  widening to the whole suite if that file is clean. Fix whatever leaves the connection open; if it
  is `test_web_dates_changes_by_the_local_date`'s requests after the command closed its engines, the
  test sends them while it serves. Done when `just check` shows no `ResourceWarning`; if no source is
  found within the session, write a `Ruling:` line and keep the minor.
- [ ] Roadmap: delete the minors fixed. `just check`, `just docs`; open PR A, review, fix, merge.

______________________________________________________________________

## PR B: charts

### Task 6: Vendor Chart.js 4.6.3

- **Files:** create `src/steam_manager/web/static/vendor/chartjs/{chart.umd.min.js,LICENSE.md,README.md}`.
- [ ] `git switch main && git pull --ff-only && git switch -c feat/m3p5-charts`.
- [ ] Download `https://registry.npmjs.org/chart.js/-/chart.js-4.6.3.tgz` into an empty scratch folder and
  check it against `sha512-KbF9XJ3USE/eqhh5yNJh5fNIu/yDtVabYaNk2SueG86wpmN4XPAp+EAiOsTMQWdvnhUEDfvqd3RJuM37cWEKXg==`.
  Copy `package/dist/chart.umd.min.js` and `package/LICENSE.md` byte for byte. The README follows
  Tabulator's, with each file's SHA-256 and the update steps (read the release notes for the options
  `../../charts.js` uses). `.gitattributes` and the hooks already cover `vendor/`.
- [ ] Commit `build(web): vendor Chart.js 4.6.3`.

### Task 7: `browse/chart.py`

- **Files:** create `src/steam_manager/browse/chart.py` and `tests/steam_manager/browse/test_chart.py`; add
  `chart` to `browse/__init__.py`' `__all__` if it lists submodules.

- **Consumes:** `grid.py`'s `GridColumn`, `ColumnKind`, `LIST_COLUMNS`, `QUERY_SECONDS`, `guarded`, `query_error`,
  `select_text`; `sql.py`'s `QueryError`, `quote_name`, `and_condition`.

- **Produces:**

  - `MOST_BARS: Final = 50`, `MOST_POINTS: Final = 5000`, `MOST_PERIODS: Final = 1200`, `BIN_COUNTS: Final = (10, 20, 50)`.
  - `class ChartKind(StrEnum)`: `BAR = "bar"`, `HISTOGRAM = "histogram"`, `LINE = "line"`, `SCATTER = "scatter"`.
    `class Measure(StrEnum)`: `COUNT = "count"`, `SUM = "sum"`, `AVERAGE = "avg"`. `class Period(StrEnum)`:
    `YEAR = "year"`, `MONTH = "month"`.
  - `@dataclass(frozen=True, slots=True) class ChartAsk`: `kind: ChartKind`, `x: str`, `y: str = ""`,
    `measure: Measure = Measure.COUNT`, `bins: int = 20`, `by: Period = Period.YEAR`.
  - `chart_ask(params: Mapping[str, str]) -> ChartAsk | None`: `None` without `kind`. It raises `QueryError` for a
    kind, measure, period or bins count not offered, with the values it takes:
    `the kind takes bar, histogram, line or scatter, not 'pie'`, and likewise for the others.
  - `@dataclass(frozen=True, slots=True) class Point`: `x: float`, `y: float`, `appid: int | None`,
    `name: str | None`.
  - `@dataclass(frozen=True, slots=True) class Chart`: `labels: list[str]`, `values: list[float | None]`
    (bar, histogram, line), `points: list[Point]` (scatter), `rows: int` (what the filter keeps),
    `left_out: int` (rows with no value to place), `more: int` (bars or points not shown).
  - `nice_step(span: float, bins: int, *, whole: bool) -> float`: `span / bins` rounded up to 1, 2 or
    5 × 10ⁿ, at least 1 when `whole`; 1 for a span of 0.
  - `read_chart(engine: Engine, name: str, columns: Sequence[GridColumn], ask: ChartAsk, *, where: str, order: str, seconds: float = QUERY_SECONDS) -> Chart`.
    `columns` are `grid_columns`' for the name; `order` matters only to a scatter chart. It raises
    `QueryError` (fragments, columns, kinds, periods, SQLite, the time limit).

- [ ] **Write the failing tests.** The fixture is a plain (not STRICT) table opened with `open_reader`, as
  `test_grid.py`'s `made_reader` does:

  ```sql
  CREATE TABLE t (appid INTEGER, name TEXT, kind TEXT, custom_lists TEXT, genres TEXT,
                  score REAL, n INTEGER, day TEXT, stamp INTEGER, flag BOOLEAN);
  INSERT INTO t VALUES
    (1, 'A', 'game', '["x","y"]', 'Action, Indie', 0.0,   3,    '2020-05-01', 1577836800, 1),
    (2, 'B', 'game', '["x"]',     'Indie',         4.9,   1,    '2022-01-15', NULL,       0),
    (3, 'C', 'dlc',  '[]',        NULL,            5.0,   2,    'soon',       NULL,       NULL),
    (4, 'D', NULL,   NULL,        'Indie',         100.0, NULL, NULL,         NULL,       1);
  ```

  Each test reads `read_chart(reader, "t", grid_columns(reader, "t", report=None), ask, where="", order="")`
  unless it says otherwise. The results are `(labels, values)`:

  | Test                                                | Ask                                                                   | Expected                                                                                                                    |
  | --------------------------------------------------- | --------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
  | `test_bar_counts_each_value_largest_first`          | bar, x `kind`                                                         | `["game", "(blank)", "dlc"]`, `[2, 1, 1]`; rows 4                                                                           |
  | `test_bar_counts_each_name_of_a_list`               | bar, x `custom_lists`                                                 | `["(blank)", "x", "y"]`, `[2, 2, 1]`                                                                                        |
  | `test_bar_splits_genres_on_their_separator`         | bar, x `genres`                                                       | `["Indie", "(blank)", "Action"]`, `[3, 1, 1]`                                                                               |
  | `test_bar_sums_a_number`                            | bar, x `kind`, sum of `n`                                             | `["game", "dlc", "(blank)"]`, `[4, 2, None]`                                                                                |
  | `test_bar_of_a_flag_reads_blank_as_no`              | bar, x `flag`                                                         | `["no", "yes"]`, `[2, 2]`                                                                                                   |
  | `test_bar_of_a_number_keeps_its_order`              | bar, x `n`                                                            | `["1", "2", "3", "(blank)"]`, `[1, 1, 1, 1]`                                                                                |
  | `test_histogram_bins_of_a_round_width`              | histogram, x `score`, 20 bins                                         | 21 bins; `labels[0] == "0–5"`, `labels[20] == "100–105"`; `values[0] == 2`, `values[1] == 1`, `values[20] == 1`, the rest 0 |
  | `test_histogram_of_integers_bins_at_least_one_wide` | histogram, x `n`, 20 bins                                             | `["1", "2", "3"]` (a bin 1 wide over integers is labelled by its value), `[1, 1, 1]`; left_out 1                            |
  | `test_line_counts_every_year_between`               | line, x `day`                                                         | `["2020", "2021", "2022"]`, `[1, 0, 1]`; left_out 2                                                                         |
  | `test_line_by_month`                                | line, x `day`, by month                                               | 21 labels from `"2020-05"` to `"2022-01"`; sum of values 2                                                                  |
  | `test_line_reads_an_integer_as_unix_time`           | line, x `stamp`                                                       | `["2020"]`, `[1]`; left_out 3                                                                                               |
  | `test_line_average_leaves_empty_periods_blank`      | line, x `day`, avg of `n`                                             | `[3.0, None, 1.0]`                                                                                                          |
  | `test_scatter_keeps_the_grids_order`                | scatter, x `score`, y `n`, order `n DESC`, `MOST_POINTS` patched to 2 | `[Point(0.0, 3, 1, "A"), Point(5.0, 2, 3, "C")]`; more 1, left_out 1                                                        |

  Also:

  - `test_nice_step`, parametrized: `(100, 20, False) → 5`, `(2, 20, True) → 1`, `(0.37, 10, False) → 0.05`,
    `(130, 20, False) → 10`, `(0, 20, False) → 1`.
  - `test_histogram_leaves_out_text_in_a_number_column` (one more row with `score` `'n/a'`: left_out 1),
    `test_histogram_bins_negative_numbers` (−7 and 3, 10 bins: step 1, the first label `"-7"`, 11 bins),
    `test_histogram_of_one_value_has_one_bin` (`where="score = 5"`: one bin, value 1).
  - `test_every_kind_of_no_rows_is_empty`, parametrized over the four kinds with `where="0"`: empty
    labels, values and points; rows 0.
  - `test_line_refuses_too_many_periods`: one more row dated `1000-01-01`, by month (the last date
    is 2022-01-15), is refused with `the dates span 12,265 months; a line chart shows at most 1,200: chart them by year, or filter them`.
  - `test_a_large_grid_sends_at_most_its_limits`: 20,000 rows made by a recursive CTE give a scatter chart
    of 5,000 points with more 15,000, and a bar chart of a distinct name with 50 bars and more 19,950.
  - `test_read_chart_refuses`, parametrized, each with its message:
    x missing → `choose the column to chart`; x `nope` → `t has no column 'nope'`;
    histogram of `name` → `name isn't a number column: a histogram needs one`;
    scatter with y `name` → `name isn't a number column: a scatter chart needs two`;
    sum without y → `choose the number column to sum`; average of `name` →
    `name isn't a number column: an average needs one`; line of `custom_lists` →
    `custom_lists is a list column: a line chart needs dates` (a flag likewise: `is a flag column`).
  - `test_chart_ask`: no kind → `None`; defaults filled; `kind=pie`, `measure=max`, `by=day`, `bins=7`
    each refused, naming what it takes.
  - `test_read_chart_refuses_a_bad_fragment` (`where="1; DELETE FROM t"`) and
    `test_read_chart_stops_at_the_limit` (as `test_read_page_stops_at_the_limit`).

- [ ] Run `uv run pytest tests/steam_manager/browse/test_chart.py`: every test fails on the missing module.

- [ ] **Implement.** Every query wraps `select_text(name, columns=…, where=where, order=…)` as a subquery, so
  the user's fragments go through `check_fragment` exactly as a page's do. One connection, one
  `guarded(…, seconds=seconds)` block for all of a chart's statements. A JSON list unnests through
  `LEFT JOIN json_each(t.<col>)`, so an empty list keeps its row as blank. `genres` becomes a JSON
  array by `replace` (its `\` and `"` escaped first, then `, ` → `","`). The bars' count comes from
  `count(*) OVER ()` beside the `LIMIT`. A histogram's bin is
  `CAST((x - start) / step AS INTEGER)` over `typeof(x) IN ('integer', 'real')` rows. Periods are filled
  in Python. Labels format with `:g`, the bounds rounded to the step's decimals.

- [ ] Run the tests: all pass. Commit `feat(browse): work out a grid's charts on the server`.

### Task 8: The Chart page

- **Files:** create `src/steam_manager/web/charts.py`, `templates/chart.html`, `static/charts.js`,
  `tests/steam_manager/web/test_charts.py`. Modify `web/app.py` (register the routes),
  `templates/grid.html` (the *Chart* link), `static/app.css`, and `web/__init__.py`' `__all__` if it lists
  submodules.
- **Consumes:** Task 7's `chart_ask`, `read_chart`, `Chart`, `MOST_BARS`, `MOST_POINTS`, `BIN_COUNTS`;
  `served_profile`, `grid_columns`, `reports`.
- **Produces:** `chart_routes(app: FastAPI, *, served: Mapping[int, WebProfile], templates: Jinja2Templates) -> None`,
  which adds `GET /p/{steamid}/chart/{name}`.
- [ ] **Write the failing tests** (the `client` fixture's Portal 2 profile):
  - `test_chart_page_without_a_kind_shows_the_form`: 200; the form, its x choices listing `v_games`'
    columns, and the WHERE box holding `where`; the config's `labels` is empty.
  - `test_chart_page_draws_a_bar_chart`: `?kind=bar&x=type` → 200; the config's labels hold `"game"`,
    and the Data table lists it with its count.
  - `test_chart_page_shows_a_refusal`: `?kind=histogram&x=name` → 400, `#error` holds
    `name isn't a number column: a histogram needs one`, and the page has no data.
  - `test_chart_page_of_an_unknown_grid_is_404`.
  - `test_chart_page_escapes_its_labels`: a table the test adds, whose value is `</script><b>x`, charted
    by that column: the JSON holds `\u003c/script\u003e`, and the table cell holds `&lt;/script&gt;`.
  - `test_grid_links_to_its_chart`: the grid page of `v_games?where=price>1&order=name` links to
    `/p/<id>/chart/v_games?where=price%3E1&order=name`, and the chart page links back the same way.
  - `test_another_sites_fetch_of_a_chart_is_refused`: `Sec-Fetch-Site: cross-site`,
    `Sec-Fetch-Mode: cors` → 403.
  - `test_a_scatter_point_names_its_app`: `?kind=scatter&x=price&y=review_count` (or two number
    columns Portal 2 fills): a point carries `appid` 620 and its name, and the config carries the app
    page's base address.
- [ ] Run them: they fail on the missing route.
- [ ] **Implement.** The route reads its query as text, builds the ask with `chart_ask`, and renders
  `chart.html` with status 400 and the reason on a `QueryError`. The page has the profile nav
  (`nav.html`, no current page), an `h1` of *Chart of <name>*, and a GET form holding WHERE, ORDER BY,
  *Kind*, *X* (every column), *Measure*, *Y* (number columns), *Bins* and *By*. Each field's wrapper has
  `data-kinds`, and charts.js hides those the kind doesn't use; without the script, all show. Then
  *Apply*, the *Grid* link, `#error`, a `<figure>` with the canvas in a sized `.chart` box
  (`maintainAspectRatio: false`) and a `<figcaption>`, and the *Data* table. The caption says, as
  they apply: `<rows> rows`; `<n> left out: no number in <x>` (no date, for a line; `in <x> or <y>`
  for a scatter chart); `the 50 largest bars; <more> more not shown` (`the first 50 values` for a
  number x); `the first 5,000 points in the grid's order; <more> more not shown`. The `aria-label` is
  the kind and what it measures by what, such as `Bar chart: count of rows by genres`. The config JSON holds
  the kind, the labels, values and points, the measure's axis title, and the app page's base.
  charts.js sets `Chart.defaults.color` from the page's computed colour, reads `--series` from the canvas,
  and draws per *Look* above. On a scatter chart, a click on a point with an appid opens its page.
  The grid's *Chart* link sits in its `.menus` and is built with Jinja's `urlencode` on
  `{"where": where, "order": order}`.
- [ ] Run the tests: all pass; `just prek biome` and `just prek djlint` pass. Commit `feat(web): chart the rows a grid's filter keeps`.

### Task 9: Docs, the browser check, PR B

- **Files:** `docs/usage/web.md`, CHANGELOG, the spec, the roadmap.
- [ ] **web.md:** a *Charts* section after *Columns*. It covers what each kind draws, what Measure,
  Bins and By do, what the caption's left out and not shown mean, that the ORDER BY box chooses a
  scatter chart's points, that the address keeps the chart (bookmark it), and the Data table.
- [ ] **CHANGELOG**, *Added*: "Web interface: a grid's Chart link draws the rows its filter keeps as a
  bar chart, a histogram, a line over a date column by year or month, or a scatter chart whose points
  open their apps' pages. The address keeps the chart, and a Data table under it holds its figures."
- [ ] **Spec:** under *The web interface*, the paragraph *The owner's decisions for part 5, charts
  (2026-12-14)* and *The builder's calls for part 5*, from this plan's two lists. *Left to the
  builder*'s last item records both choices: Tabulator 6.7.1 (part 1) and Chart.js 4.6.3 (part 5).
- [ ] **Browser check** in Chrome, on a scratch copy of a real profile: each kind on `v_games` with no
  filter (the time each takes; under 10 s or the limit's message), a bar chart of `genres`, a line of
  `steam_release_date` by month, and a scatter chart of `price` against `wilson_score` whose point
  opens its app. Check dark mode (`prefers-color-scheme`), the keyboard path through the form, and a
  console free of errors and CSP reports. Write the times in the ledger.
- [ ] `just check`, `just docs`, the diff size; open PR B, review, fix, merge. The roadmap's part 5 row
  gets its pull requests.

______________________________________________________________________

## PR C: the release

### Task 10: Close milestone 3 as 0.3.0

- [ ] `git switch main && git pull --ff-only && git switch -c docs/release-0.3.0`. As e612aaa did:
  the CHANGELOG's *Unreleased* entries move under `## [0.3.0] - <date>` (plus the link at the
  bottom, if the file has them), `pyproject.toml`'s version becomes `0.3.0`, `uv lock` updates
  `uv.lock`'s, and the roadmap says milestone 3 is done with v0.3.0 as its release and carries in any
  minors PR B deferred. Commit `docs: release milestone 3 as 0.3.0`; PR, merge on green CI.
- [ ] Ask the owner before tagging `v0.3.0` on `main` and pushing the tag. Then report every ruling, with
  its cost if wrong, and every deferred minor. Delete the ledger.

## Verification

- Each PR: `just check` green locally (every hook, then the tests at ≥ 90% coverage), `just docs` with
  no warning, CI green, and the reviewer's Critical and Important findings fixed, each seen failing
  first.
- PR A: the Chrome check in Task 4, and `just check` with no `ResourceWarning` (or a ruling).
- PR B: `uv run pytest tests/steam_manager/browse/test_chart.py tests/steam_manager/web/test_charts.py`,
  then Task 9's browser check: four kinds on the real copy's `v_games`, timed, in light and dark, with no
  console error.
