# The Web Interface: Browsing (milestone 3, part 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking. On approval,
> Task 0 copies this plan to `docs/superpowers/plans/2026-12-12-m3-part1-web-browse.md`.

**Goal:** `steam-manager web` serves the profiles' reports and tables on this computer. Each one opens
in a grid with server-side paging, a typed SQL filter and ORDER BY (as DBeaver has), header filters
that write into them, and a column chooser kept in the profile. Clicking an app opens a page of
everything the database holds about it, and Download exports what the grid shows.

**Architecture:** a new package, `browse`, holds everything that touches SQL: quoting, checking and
merging the user's fragments, and reading pages on a read-only connection that SQLite's authorizer
and a time limit guard. It needs no web library and pytest covers it. A new package, `web`
(FastAPI, Jinja2), serves pages and JSON over it. Tabulator, vendored, draws the grid in the
browser and asks the server for each page. The command opens every profile first, as other commands
do, so the server only reads. Three pull requests: **A** the server and the grid, **B** header
filters and the column chooser, **C** the app page and downloads.

**Tech stack:** a new extra, `web`: `fastapi~=0.168.0`, `jinja2~=3.1.6`, `uvicorn~=0.56.0` (plain, not
`[standard]`). Tabulator 6.7.1 (MIT), vendored as its two dist files. Versions checked on PyPI and
npm on 2026-12-12; check them again, and the APIs below with Context7, before relying on them
(rule 12).

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, sections *Goals*, *Non-goals* (no
Node toolchain), *Anti-goals*, *Constraints*, *Profiles and settings*, *Exports*, *Later milestones*,
*Commands*, *Reports*. Roadmap: `docs/superpowers/plans/README.md`. The model for an extra is `export.py`'s
`check_extra`; for a command, `cli/export.py`'s `register`.

## Context

v0.2.0 is released and `main` (e612aaa) is clean. Milestone 3, the web interface, began with its
interview with the owner on 2026-12-12.

**The owner's decisions (2026-12-12):**

- **What the browser is for:** browsing and filtering the reports; organizing apps (tracking
  statuses, custom lists); running syncs, sign-in, keys and profiles; charts. Also **syncing chosen
  apps on demand**: one app, a list's apps, or a search's results.
- **Reach:** this computer only: `127.0.0.1`, no password, with Host and cross-site checks.
- **Milestone 3's parts, in order:**
  1. browsing (this plan);
  1. organizing from rows, in bulk on a selection or a search;
  1. syncs from the browser with progress, and syncing chosen apps on demand;
  1. sign-in, keys and profiles in the browser;
  1. charts.
- **Filtering, as DBeaver does:** the filter is a SQL condition the user can type. A filter under
  each header, shaped by the column's type, adds its SQL equivalent to that condition, joined by
  AND. The existing part goes in parentheses when it has an operator of lower precedence than AND
  (in SQLite, only OR) outside parentheses, strings and quoted names. The column types and their
  filters: text contains; a number or date range; yes/no; list contains (genres, store categories,
  custom lists).
- **Sorting: an ORDER BY box too.** A header click moves that column to the front of the box,
  cycling ascending, then descending, then off. The other keys keep their order.
- **Tables:** Tabulator, vendored. The owner chose it over server-rendered HTML.
- **Columns:** each grid opens with defaults; a chooser shows or hides any column. The choice is
  kept in the profile.
- **App page:** everything the database holds about the app. The browser loads its images from
  Steam's image servers.
- **Download:** what the grid shows: the rows matching the filter, in its order, with the chosen
  columns, in any of the six formats.
- **Packaging:** a `web` extra, as `excel` and `parquet` are.
- **A Tables menu:** the grid browses any table of the database too.

**Builder's calls the owner heard and didn't correct:**

- `steam-manager web [--port 8765] [--no-browser]` on `127.0.0.1`, serving every profile.
- Header filters shaped by the column's kind (below).
- The user's SQL on a read-only connection, under SQLite's authorizer and a 10-second limit.
- The columns kept as `columns` in `settings.json`, only for grids the user changed: which
  columns show and their order, not their widths.
- Three pull requests.

**Builder's calls made while planning** (the spec records each, marked so):

- **Profiles open once, first:** the command opens every profile before it serves, as other commands
  do: it loads what the archive holds and writes the views, then prints the load summary. After
  that the server only reads, through a read-only engine, so it never holds an archive. The roadmap's
  owed item about `Archive.close()` therefore doesn't arise. A profile created while the server
  runs shows after a restart; part 4 manages profiles.

- **The grid shows values as stored:** prices in cents, `*_amount_int` as sent, dates as text. What the
  user sees is then what their SQL compares.

- **Column kinds,** from the SQLAlchemy type behind each column:

  - `Boolean` or the reports' `Flag` → **flag** (yes / no / either; `= 1`, `= 0`);
  - `Integer`, `Float` or `Numeric` → **number**: an operator and a value; a bare value means `=`;
  - a name in `LIST_COLUMNS` → **list**: a dropdown of the values present;
  - anything else → **text**: contains, through `LIKE` with `ESCAPE '\'`; a value that starts with an
    operator compares as text instead, which is how ISO dates get a range.

  A table no metadata declares falls back to its declared type: INTEGER or REAL → number.
  `LIST_COLUMNS` is `store_categories`, `custom_lists` and `wishlist_categories`, which are JSON arrays, and
  `genres`, which is joined with `, ` (`store_columns.py`, the `group_concat` near line 431).

- **Safety of the user's SQL,** in layers:

  1. `check_fragment` refuses a `;` outside quotes and comments, unbalanced parentheses, and an
     unterminated string, quoted name or comment;
  1. the fragment runs on its own line inside parentheses;
  1. the connection is `mode=ro` with `PRAGMA query_only = ON`;
  1. for the user's statement alone, an authorizer allows only `SQLITE_SELECT`, `SQLITE_READ`,
     `SQLITE_FUNCTION` and `SQLITE_RECURSIVE`, and a progress handler interrupts it after
     `QUERY_SECONDS` (10).

  A fragment can still read other tables of the same database: that is the user's own data, in
  their own browser.

- **Requests from elsewhere:** Starlette's `TrustedHostMiddleware` allows `127.0.0.1` and `localhost`,
  which stops DNS rebinding. Any method but GET and HEAD is refused (403) unless its `Origin` is the
  server's own. Every page sends `Content-Security-Policy: default-src 'self'; img-src 'self' https:; object-src 'none'; frame-ancestors 'none'`, so store text can't run script even if
  escaping failed. A page passes its data to `app.js` in a `<script type="application/json">`
  element, never as inline script.

- **The vendored files** live under `src/steam_manager/web/static/vendor/tabulator/` with Tabulator's
  `LICENSE` and a `README.md` giving the version, the source URLs and each file's SHA-256. The
  hooks skip that folder (one top-level `exclude:` in `.pre-commit-config.yaml` and
  `[tool.typos]` `files.extend-exclude`). `.gitattributes` marks it `-text -diff linguist-vendored`,
  so Windows never rewrites its line ends, and `git diff main...HEAD | wc -c` counts only our code.
  Renovate doesn't track it: updating it is a hand-made pull request, and the README says how.

- **CI and the docs** need the extra's packages: the `test` and `doc` groups list them, as `test`
  lists `pyarrow`. The docs ignore unresolvable `fastapi.*` and `starlette.*` references, as they
  ignore `httpx2.*`. FastAPI documents itself with MkDocs, so it has no inventory.

- **Default columns:** `DEFAULT_COLUMNS` names a dozen or so per report (Task 2). A report or
  table it doesn't name shows every column.

- **Sourcery** is out of reviews until 2027-01-07, so only the fresh Opus reviewer reads these pull
  requests. The 150,000-character limit still holds, with the vendored files left out of the count.

**Deferred minors in code this part touches** (the roadmap's rule): the spec's *Sync* section gets
its IsThereAnyDeal bullet, and `docs/usage/reports.md` links `itad.md` (Task 5). Part 5's other minors
lie in code part 1 doesn't touch. They stay queued: part 2 touches `organize` (`Naming.error`), and
part 3 touches the sync and `itad`. Task 11 notes this in the roadmap.

**Measured while planning (2026-12-12),** on this machine's copy of the owner's profile (2026-12-07,
before parts 3–5), read with `immutable=1`:

| Query                                    |        Time |
| ---------------------------------------- | ----------: |
| `count(*)` over `v_games` (224,725 rows) |      1.56 s |
| a page of `v_games` ordered by name      |      0.32 s |
| `v_games` filtered to 9,280 rows         | 0.12–0.15 s |
| a page of `v_owned`                      |      0.62 s |
| a page of `v_wishlist`                   |      1.30 s |

That is fast enough to count on every page request with no cache.

## Global Constraints

- Python 3.15+; lines up to 99 characters; everything annotated, tests included; Sphinx docstrings
  without `:type:` or `:rtype:` (CLAUDE.md rules 5–6).
- SQLAlchemy 2.1+ for every interaction with SQLite (*Constraints*); the authorizer and the progress
  handler go on the DBAPI connection underneath.
- No Node toolchain (*Non-goals*): JavaScript is hand-written `app.js` plus the vendored dist files.
- Bind `127.0.0.1` only. Nothing listens on another address.
- No token, key or cookie in a page, a log line or an error (Anti-goals). Part 1 reads none.
- A name from a URL reaches SQL only after it is checked against the database's tables and views
  (`exportable`); a column name only after it is checked against that grid's columns.
- Paths are `pathlib.Path`; no global mutable state: the app's state lives in what `make_web_app`
  is given.
- Every new module has `__all__` of its own names, and every new package lists its submodules
  (CLAUDE.md, *Known constraints*). Tests mirror `src/` one to one.
- 90% branch coverage; the vendored files and `app.js` aren't Python and aren't measured.

## Review Focus

1. **A typed filter that tries to escape its place:** `1) UNION SELECT …`, a second statement after
   `;`, an unclosed `/*` or quote. It is refused with a message, or it runs as a read of the user's
   own data. It never writes, never runs a second statement, and never drops the `LIMIT`. Task 2
   pins this with `test_read_page_refuses_writes_and_escapes`.
1. **Store text holding HTML or script** (a name or `short_description` with `<script>` or
   `<img onerror>`) shows as text in the grid and on the app page. Task 3 pins the CSP header and
   the JSON data element. Task 9 pins escaping on the app page. Task 5's browser check confirms
   that Tabulator's `plaintext` formatter escapes.
1. **Another site driving the server:** a form POST from another origin, or DNS rebinding with
   another `Host`, gets 403 or 400. Task 3: `test_foreign_origin_is_refused`,
   `test_foreign_host_is_refused`.
1. **A column whose name holds a dot or a quote** (`vr_support.vrhmd`) works in the grid, the order,
   the filters and the download. Tasks 1 and 6 pin the quoting. Task 3 sets Tabulator's
   `nestedFieldSeparator: false`, and Task 5's browser check sorts and filters one.
1. **A runaway or broken query** (a cross join of `v_games` with itself, a typo) ends at the limit, or
   at SQLite's error, with that message under the boxes, and the server stays up. Task 2:
   `test_read_page_stops_at_the_limit`. Task 3: `test_rows_reports_sqlite_errors`.

______________________________________________________________________

### Task 0: Where to work, and this plan in the repository

- [ ] **Step 1:** Ask the owner whether a sync is running. If one is, work in a worktree, as CLAUDE.md
  says (`git -c core.hooksPath=/dev/null worktree add .claude/worktrees/web-grid -b feat/web-grid main`,
  then `uv sync --locked` there). Otherwise `git switch -c feat/web-grid`.
- [ ] **Step 2:** Copy this plan to `docs/superpowers/plans/2026-12-12-m3-part1-web-browse.md`. In
  `docs/superpowers/plans/README.md`:
  - retitle it *Milestones 1 to 3*;
  - add a **Milestone 3** section: the five parts in the owner's order, part 1's pull requests to
    be filled in, and a paragraph with the owner's decisions of 2026-12-12 (*Context* above) that
    points at this plan.
- [ ] **Step 3:** Commit: `docs(plans): plan milestone 3, part 1: browsing`, with a body saying why.

## Pull request A: the server and the grid

### Task 1: Quoting, checking and ordering SQL text

**Files:**

- Create: `src/steam_manager/browse/__init__.py` (lists `sql` and `grid`), `src/steam_manager/browse/sql.py`
- Test: `tests/steam_manager/browse/test_sql.py` (and the package's test file as the repository does for
  other packages)

**Interfaces:**

- Produces:

  - `quote_name(name: str) -> str`: SQLite's quoted identifier, with `"` doubled;
  - `class QueryError(ValueError)`: what every refusal and failure of the user's SQL raises, its
    message shown to the user;
  - `class FragmentError(QueryError)`;
  - `check_fragment(fragment: str, *, what: str) -> str`: the fragment stripped, or `FragmentError`
    naming `what` (`"the filter"`, `"the order"`) and the problem;
  - `order_to_front(order: str, column: str) -> str`.

  One private lexer, `_tokens`, serves all three and Task 6's `and_condition`. It knows `'…'` (with
  `''`), `"…"`, `[…]`, `…` names, `--` and `/* */` comments, and parenthesis depth.

- [ ] **Step 1: Write the failing tests**

```python
@given(st.text(min_size=1).filter(lambda s: "\x00" not in s))
def test_quote_name_round_trips_through_sqlite(name: str) -> None:
    """A quoted name is read back by SQLite as the name itself."""
    with sqlite3.connect(":memory:") as connection:
        cursor = connection.execute(f"SELECT 1 AS {quote_name(name)}")
        assert cursor.description[0][0] == name


@pytest.mark.parametrize(
    "fragment",
    ["1; DROP TABLE app", "(1", "1)", "name = 'x", '"name', "1 /* open", "[name"],
)
def test_check_fragment_refuses(fragment: str) -> None:
    """A second statement, unbalanced parentheses and unterminated text are refused."""
    with pytest.raises(FragmentError, match="the filter"):
        check_fragment(fragment, what="the filter")


def test_check_fragment_allows_semicolons_and_parentheses_inside_text() -> None:
    """A semicolon or parenthesis inside a string, name or comment is the user's text."""
    assert check_fragment(" name = 'a;(b' -- );\n ", what="the filter") == "name = 'a;(b' -- );"


@pytest.mark.parametrize(
    ("order", "column", "expected"),
    [
        ("", "name", '"name" ASC'),
        ('"name" ASC', "name", '"name" DESC'),
        ("name", "name", '"name" DESC'),
        ('"name" DESC, "appid" ASC', "name", '"appid" ASC'),
        ('"appid" DESC', "name", '"name" ASC, "appid" DESC'),
        ("appid, NAME desc", "name", '"name" ASC, appid'),
        ("length(name) DESC", "name", '"name" ASC, length(name) DESC'),
        ("'a,b', appid", "x", "\"x\" ASC, 'a,b', appid"),
        ('"vr_support.vrhmd" ASC', "vr_support.vrhmd", '"vr_support.vrhmd" DESC'),
    ],
)
def test_order_to_front(order: str, column: str, expected: str) -> None:
    """A header click puts its column first, then reverses it, then removes it."""
    assert order_to_front(order, column) == expected
```

A term *names* the column when it is the column's name, bare (compared case-insensitively, as
SQLite compares names) or quoted in any of SQLite's styles, followed by nothing or by `ASC` or
`DESC`. An expression that uses the column is a different key and stays where it is.

- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/browse/test_sql.py`: it fails, because the
  module doesn't exist.
- [ ] **Step 3:** Implement `sql.py`. `order_to_front` splits at top-level commas, takes the column's
  first naming term's direction only when that term is first (`ASC` or none → `DESC`; `DESC` → removed),
  otherwise puts `quote_name(column) ASC` first. In every case it drops the other terms that name the
  column, and joins the terms with `", "`.
- [ ] **Step 4:** Run the tests: they pass. Run `just lint` and `just type-check`.
- [ ] **Step 5:** Commit: `feat(browse): quote, check and order SQL fragments`.

### Task 2: Reading a page safely

**Files:**

- Create: `src/steam_manager/browse/grid.py`
- Test: `tests/steam_manager/browse/test_grid.py`

**Interfaces:**

- Consumes: `check_fragment`, `quote_name`, `QueryError` (Task 1); `exportable` (`export.py`); `reports`
  (`db/reports/__init__.py`); `SteamBase.metadata`, `UserBase.metadata`; `Flag`
  (`db/reports/scores.py`).
- Produces:
  - `QUERY_SECONDS: Final = 10.0`;
  - `class ColumnKind(StrEnum)`: `NUMBER`, `FLAG`, `LIST`, `TEXT`;
  - `@dataclass(frozen=True, slots=True) class GridColumn`: `name: str`, `kind: ColumnKind`;
  - `LIST_COLUMNS: Final[Mapping[str, str | None]]`: the column → its separator, `None` for a JSON array:
    `{"store_categories": None, "custom_lists": None, "wishlist_categories": None, "genres": ", "}`;
  - `DEFAULT_COLUMNS: Final[Mapping[str, tuple[str, ...]]]`;
  - `@dataclass(frozen=True, slots=True) class Page`: `columns: list[str]`,
    `rows: list[tuple[object, ...]]`, `total: int`;
  - `open_reader(path: Path) -> Engine`;
  - `grid_columns(engine: Engine, name: str, *, home_country: str) -> list[GridColumn]`;
  - `shown_columns(name: str, columns: Sequence[GridColumn], kept: Sequence[str] | None) -> list[str]`:
    the kept names that still exist, in order. Failing that, the defaults. Failing those, all;
  - `select_text(name: str, *, columns: Sequence[str], where: str, order: str) -> str`: no
    columns selects `*`;
  - `read_page(engine: Engine, name: str, *, where: str, order: str, page: int, size: int, seconds: float = QUERY_SECONDS) -> Page`;
  - `guarded(connection: Connection, *, seconds: float | None) -> AbstractContextManager[None]`:
    installs the authorizer and, when `seconds` is given, the progress handler on the DBAPI
    connection, and removes both on exit.

`DEFAULT_COLUMNS`, each name checked by a test against its report:

| Grids        | Default columns                                                                                                                                                                                                                              |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `v_games`    | appid, name, type, review_count, percent_positive, wilson_score, price, itad_best_price_amount_int, itad_low_price_amount_int, steam_release_date, hltb_story_minutes, igdb_normally_minutes, wishlist, owned, tracking_status, custom_lists |
| `v_wishlist` | appid, priority, name, wishlist_categories, date_added, then the shared tail below                                                                                                                                                           |
| `v_owned`    | appid, name, playtime_forever, rtime_last_played, then the shared tail                                                                                                                                                                       |
| `v_followed` | appid, name, then the shared tail                                                                                                                                                                                                            |
| `v_ignored`  | appid, name, ignored_reason, then the shared tail                                                                                                                                                                                            |
| `v_tracked`  | appid, name, tracking_status, tracking_status_changed, custom_lists, then the shared tail                                                                                                                                                    |

The shared tail: type, review_count, percent_positive, wilson_score, formatted_final_price,
discount_pct, itad_best_price_amount_int, itad_low_price_amount_int, steam_release_date,
hltb_story_minutes, genres, tracking_status, custom_lists. It keeps the first of any name it
repeats.

`select_text` builds this, with the fragments checked and every name quoted:

```sql
SELECT "c1", "c2" FROM "name"
WHERE (
<where>
)
ORDER BY <order>
```

It leaves out `WHERE` or `ORDER BY` when its fragment is empty. `read_page` selects `*`, so the chooser can show a column
without a new request, and appends `LIMIT :size OFFSET :offset` on a line of its own. It raises
`QueryError` with SQLite's message, or "the query took longer than 10 s". It counts with `SELECT count(*) FROM (<select_text without ORDER BY>)`, and runs
both statements under one `guarded` block. `page` counts from 1. `size` must be one of 25, 50,
100 or 250, else `QueryError`. A name `exportable` doesn't list raises `QueryError` before any SQL
runs.

- [ ] **Step 1: Write the failing tests.** Build a small database with SQLAlchemy in `tmp_path`: one
  table of an INTEGER, a REAL, a Boolean, a TEXT and a `"vr_support.vrhmd"` column, plus a view over
  it. Then:
  - `test_read_page_pages_and_counts`: 7 rows, `size=25` with page 1, `where` `"n >= 3"` and `order`
    `'"n" DESC'` give `total == 5` and the rows in order.
  - `test_read_page_refuses_writes_and_escapes`: each of `"1) UNION SELECT sql FROM sqlite_schema --"`
    (it runs, but as a read, and the page still holds at most `size` rows), `"1; DELETE FROM t"`,
    `"(SELECT writefile('x', 1))"`, and `"n IN (SELECT 1 FROM pragma_table_info('t'))"` either raises
    `QueryError` (a `FragmentError` is one) or reads. Afterwards the table's rows are unchanged, and no file `x` exists.
  - `test_read_page_stops_at_the_limit`: a recursive CTE counting to 10⁹ in `where`, with
    `seconds=0.2`, raises `QueryError` matching `"longer than"` within about 2 s.
  - `test_read_page_reports_sqlite_errors`: `where="nope = 1"` raises `QueryError` matching
    `"no such column"`.
  - `test_read_page_refuses_unknown_names`: a name that isn't a table or view raises `QueryError`.
  - `test_grid_columns_kinds`: for the profile fixture the repository's report tests already use,
    `v_games`' `owned` is FLAG, `price` NUMBER, `name` TEXT, `custom_lists` LIST; `v_owned`'
    `genres` is LIST; a table's Boolean column is FLAG.
  - `test_default_columns_exist`: every name in `DEFAULT_COLUMNS[r]` is a column of report `r`.
  - `test_shown_columns`: kept names win in their order, unknown ones are skipped, an empty result
    falls back to the defaults, and a grid with no defaults shows every column.
  - `test_open_reader_is_read_only`: an `INSERT` through `open_reader`'s engine raises.
- [ ] **Step 2:** Run `uv run pytest tests/steam_manager/browse/test_grid.py`: it fails.
- [ ] **Step 3:** Implement `grid.py`.
  - `open_reader` builds `sqlite:///file:<posix path>?mode=ro&uri=true`. A `connect` listener runs
    `PRAGMA query_only = ON`, as `_configure` in `db/engine.py` does.
  - `guarded` reaches the `sqlite3.Connection` through
    `connection.connection.driver_connection`. Its handler returns non-zero past a `time.monotonic()`
    deadline. `read_page` maps `sqlalchemy.exc.OperationalError` (and `DatabaseError`) to `QueryError`:
    an `interrupted` error gives the time-limit message, any other gives the driver's own text
    (`error.orig`).
  - Kinds come from `reports(home_country=…)[name].selected_columns` for a report. For a table they
    come from the two metadata objects, else from `pragma_table_xinfo`'s declared type (`_DECLARED` in
    `export.py`).
- [ ] **Step 4:** Run the tests: they pass; `just lint`, `just type-check`.
- [ ] **Step 5:** Commit: `feat(browse): read a page of a table or report under a guard`.

### Task 3: The extra, Tabulator, and the web app

**Files:**

- Modify: `pyproject.toml` (`optional-dependencies.web`; the `test` and `doc` groups), `uv.lock`,
  `.pre-commit-config.yaml`, `.gitattributes`, `docs/conf.py` (`nitpick_ignore_regex`)
- Create: `src/steam_manager/web/__init__.py` (lists `app`), `src/steam_manager/web/app.py`,
  `src/steam_manager/web/templates/{base,index,grid,error}.html`,
  `src/steam_manager/web/static/{app.js,app.css}`,
  `src/steam_manager/web/static/vendor/tabulator/{tabulator.min.js,tabulator.min.css,LICENSE,README.md}`
- Test: `tests/steam_manager/web/test_app.py`

**Interfaces:**

- Consumes: Task 2's `open_reader`, `grid_columns`, `shown_columns`, `read_page`; Task 1's
  `order_to_front`, `QueryError`; `exportable`, `reports`, `read_settings`.

- Produces:

  - `@dataclass(frozen=True, slots=True) class WebProfile`: `folder: Path`, `settings: Settings`,
    `reader: Engine`;
  - `make_web_app(profiles: Sequence[WebProfile]) -> FastAPI`.

  Routes (`{steamid}` must be one of the profiles, else 404; `{name}` must be `exportable`, else 404):

  | Route                                                    | Answer                                                                                                    |
  | -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
  | `GET /`                                                  | the profiles; with one, a redirect to its grid of `v_games`                                               |
  | `GET /p/{steamid}/grid/{name}?where=&order=`             | the grid page. Nav: the reports, then a Tables menu (`exportable` minus the reports)                      |
  | `GET /p/{steamid}/rows/{name}?where=&order=&page=&size=` | `{"last_page": n, "last_row": total, "data": [{column: value}]}`; `QueryError` → 400 `{"error": message}` |
  | `GET /p/{steamid}/order?order=&column=`                  | `{"order": order_to_front(order, column)}`                                                                |

- [ ] **Step 1: Add the extra.**

  - `uv add --optional web "fastapi~=0.168.0" "jinja2~=3.1.6" "uvicorn~=0.56.0"`, then add the same
    three to the `test` and `doc` groups. Keep `pyproject-fmt`'s order.
  - Vendor Tabulator 6.7.1's `dist/js/tabulator.min.js` and `dist/css/tabulator.min.css` from
    `https://cdn.jsdelivr.net/npm/tabulator-tables@6.7.1/`, and its `LICENSE`, byte for byte. Check
    them against the npm tarball's files, then write the README with each SHA-256.
  - Add the hook excludes and `.gitattributes`, then `git add` everything and run `just prek`: green.

- [ ] **Step 2: Write the failing tests** with `fastapi.testclient.TestClient(app, base_url="http://127.0.0.1")`
  over `make_web_app` (its default host, `testserver`, is one the Host check refuses; a request
  other than GET sends `Origin: http://127.0.0.1`). Build the
  profiles from the repository's existing profile fixture, read through `open_reader`:

  - `test_index_redirects_to_the_only_profile`, `test_index_lists_profiles`;
  - `test_grid_page_lists_reports_and_tables`. Its JSON config element holds the shown columns
    and kinds, and the `where` and `order` from the query string;
  - `test_rows_pages_filters_and_orders`;
  - `test_rows_reports_sqlite_errors`: 400, and SQLite's message in `error`;
  - `test_unknown_profile_or_name_is_404`;
  - `test_order_moves_the_column_to_the_front`;
  - `test_foreign_host_is_refused`: `Host: evil.example` → 400;
  - `test_foreign_origin_is_refused`: a POST with `Origin: https://evil.example` → 403, and one
    with no `Origin` → 403;
  - `test_pages_send_the_content_security_policy`: the exact header above;
  - `test_store_text_is_escaped`: an app named `<script>alert(1)</script>` appears in the grid
    page's JSON config only escaped (`\u003c` or `&lt;`), never as a raw `<script>`.

- [ ] **Step 3:** Run them: they fail.

- [ ] **Step 4: Implement** `app.py`, the templates and `app.js`.

  - **Jinja:** a `jinja2.Environment` with `autoescape=True` and `undefined=StrictUndefined`, loading
    from `importlib.resources.files("steam_manager.web") / "templates"` and given to
    `Jinja2Templates(env=…)`. The grid's config goes into its JSON element through `|tojson`, which
    escapes `<`, `>` and `&`. Importing jinja2 directly also keeps deptry from calling it unused.

  - **Static files** are mounted from the same package. Endpoints are plain `def`, so SQLite runs in
    Starlette's thread pool.

  - **`app.js`:**

    - Read the config element and build the Tabulator with:
      - `nestedFieldSeparator: false`;
      - `pagination: true, paginationMode: "remote"`, `paginationSize: 50`,
        `paginationSizeSelector: [25, 50, 100, 250]`;
      - an `ajaxRequestFunc` that sends the boxes' `where` and `order` with the page and size;
      - `headerSort: false`, and a `headerClick` that asks `/order`, writes the box and reloads.
    - Enter in a box, or Apply, reloads from page 1.
    - Keep the boxes in the URL with `history.replaceState`.
    - Show a 400's `error` under the boxes.

    Check each Tabulator option and event against Context7 before relying on it.

- [ ] **Step 5:** Run the tests: they pass; `just check`.

- [ ] **Step 6:** Commit: `feat(web): serve the reports and tables in a grid` (the extra and the vendored files
  may be a commit of their own before it: `build(web): add the web extra and Tabulator 6.7.1`).

### Task 4: The `web` command

**Files:**

- Create: `src/steam_manager/cli/web.py`
- Modify: `src/steam_manager/cli/__init__.py` (register it, `__all__`)
- Test: `tests/steam_manager/cli/test_web.py`

**Interfaces:**

- Consumes: `make_web_app`, `WebProfile` (Task 3); `open_reader` (Task 2); `list_profiles`,
  `open_profile`; `load_summary` (`cli/output.py`); `Context.home`.
- Produces: `register(app: App, context: Context) -> None`, adding
  `web(*, port: int = 8765, no_browser: bool = False) -> int`.

Behaviour:

1. Without the extra: `import_module("steam_manager.web.app")` raises ImportError, so it prints
   `the web interface needs the web extra: install steam-manager[web]` and returns 1. `cli/web.py`
   imports nothing from `web` at module level, so the command line still loads without the extra.
1. With no profile: `no profiles yet: create one with steam-manager profile add`, and 1.
1. It opens each readable profile with `open_profile` and prints its load summary. A broken settings
   file is reported, as `profile list` reports one, and skipped.
1. A port already taken: `port 8765 is taken: choose another with --port`, and 1. It checks by binding
   a socket on `127.0.0.1` first.
1. It prints `Serving on http://127.0.0.1:<port>/ (Ctrl-C stops it)`.
1. It runs `uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))`.
   Unless `--no-browser` is given, a thread waits for `server.started` and then calls
   `webbrowser.open(url)`. It returns 0 when the server stops.

- [ ] **Step 1: Write the failing tests** with `monkeypatch` on `uvicorn.Server.run` and `webbrowser.open`:
  - `test_web_needs_the_extra`: monkeypatch `sys.modules` so the import fails;
  - `test_web_without_profiles`;
  - `test_web_serves_on_localhost`: the config's host is `127.0.0.1`;
  - `test_web_reports_a_taken_port`;
  - `test_web_skips_a_broken_profile`.
- [ ] **Step 2:** Run them: they fail.
- [ ] **Step 3:** Implement and register the command. Its docstring is the help (cyclopts).
- [ ] **Step 4:** Run the tests: they pass; `just check`.
- [ ] **Step 5:** Commit: `feat(cli): serve the web interface on this computer`.

### Task 5: Docs, the browser check, then pull request A

**Files:**

- Create: `docs/usage/web.md`

- Modify:

  - `docs/index.md` (the Usage toctree, after `tracking`);
  - `docs/usage/install.md` and `docs/conf.py`'s `install_extras_block` (`[web,parquet,excel]`);
  - `docs/usage/reports.md` (point at the web page, and link `itad.md` from its IsThereAnyDeal section);
  - the spec;
  - `CHANGELOG.md`.

- [ ] **Step 1: The spec.**

  - Add a section, *The web interface (milestone 3)*, after *Exports*. It holds the owner's decisions
    and the builder's calls above, marked as each.
  - *Commands* gains `steam-manager web [--port PORT] [--no-browser]`.
  - *Later milestones* item 3 names Tabulator and the five parts.
  - *Sync* gains its IsThereAnyDeal bullet beside IGDB's (the deferred minor).

- [ ] **Step 2:** Write `web.md`: installing the extra; starting the server; the grid, the two boxes
  with examples (including a subquery on a table the report lacks, and quoting a dotted name); and
  what the safety layers mean for the user. Add the CHANGELOG lines under *Unreleased, Added*.

- [ ] **Step 3:** Run `just docs` and `just check`: green.

- [ ] **Step 4: The browser check,** on a copy of the real profile, with the memory recipe
  *real-profile-copy-check*:

  - Use a scratch `STEAM_MANAGER_HOME`; `db path` first. The copy predates parts 3–5, so its first
    open recreates the Steam tables and loads (about 7 min).
  - Start `uv run steam-manager web --no-browser`.
  - Drive it with the `claude-in-chrome` skill, or the `run` skill if Chrome isn't available.
  - Confirm:
    - pages of `v_games` turn in about 2 s;
    - a header click cycles the ORDER BY box;
    - `"vr_support.vrhmd" = 1` filters;
    - a typo shows SQLite's message;
    - an app whose `short_description` holds HTML shows it as text;
    - the console shows no CSP violation and no error.

  Record what was seen in the ledger.

- [ ] **Step 5:** Commit the docs: `docs(web): document browsing in the web interface`.

- [ ] **Step 6:** Check the size with `git diff main...HEAD | wc -c` (Git Bash): it should be under
  150,000, with the vendored files counted as binary. Push, and open pull request A (never a draft).

- [ ] **Step 7:** Dispatch one fresh reviewer on Opus. Fix the Critical and Important findings,
  each seen failing first, and ledger the Minor ones. Merge by rebase on green CI.

## Pull request B: header filters and the column chooser

### Task 6: Header filters as SQL

**Files:**

- Modify: `src/steam_manager/browse/sql.py`, `src/steam_manager/browse/grid.py`
- Test: their test files

**Interfaces:**

- Produces:

  - `and_condition(expression: str, addition: str) -> str` (in `sql.py`);
  - `column_filter(column: GridColumn, value: str) -> str` (in `grid.py`, raising
    `FragmentError` for a value its kind can't take);
  - `list_values(engine: Engine, name: str, column: str) -> list[str]` (in `grid.py`, under
    `guarded` with the time limit).

- [ ] **Step 1: Write the failing tests:**

```python
@pytest.mark.parametrize(
    ("expression", "addition", "expected"),
    [
        ("", '"n" >= 3', '"n" >= 3'),
        ("a = 1", '"n" >= 3', 'a = 1 AND "n" >= 3'),
        ("a = 1 OR b = 2", '"n" >= 3', '(a = 1 OR b = 2) AND "n" >= 3'),
        ("(a = 1 OR b = 2)", '"n" >= 3', '(a = 1 OR b = 2) AND "n" >= 3'),
        ("name = 'x OR y'", '"n" >= 3', "name = 'x OR y' AND \"n\" >= 3"),
        ('"OR" = 1', '"n" >= 3', '"OR" = 1 AND "n" >= 3'),
        ("a = 1 -- or b\n", '"n" >= 3', 'a = 1 -- or b\nAND "n" >= 3'),
        ("a = 1 or b = 2", '"n" >= 3', '(a = 1 or b = 2) AND "n" >= 3'),
    ],
)
def test_and_condition(expression: str, addition: str, expected: str) -> None:
    """A header filter joins by AND; an OR outside parentheses and quotes is wrapped first."""
    assert and_condition(expression, addition) == expected
```

A trailing `--` comment keeps its line end, so the addition stays outside it.

The tests for `column_filter`, one per kind:

- TEXT `name`: `"50%_off"` gives `"\"name\" LIKE '%50\\%\\_off%' ESCAPE '\\'"` (the `%` and `_` escaped, a
  quote doubled), and `">= 2020-01-01"` gives `"\"name\" >= '2020-01-01'"`;
- NUMBER `n`: `">= 1000"` gives `'"n" >= 1000'`, `"5"` gives `'"n" = 5'`, and `"abc"` raises
  `FragmentError` (the number goes through `float` or `int` and back, so nothing else gets through);
- FLAG `owned`: `"yes"` gives `'"owned" = 1'`, and `"no"` gives `'coalesce("owned", 0) = 0'`;
- LIST `custom_lists`: `"Co-op"` gives
  `"EXISTS (SELECT 1 FROM json_each(\"custom_lists\") WHERE value = 'Co-op')"`;
- LIST `genres`: `"Action"` gives
  `"', ' || \"genres\" || ', ' LIKE '%, Action, %' ESCAPE '\\'"`.
- `test_column_filter_runs`: each result, run through `read_page` on Task 2's test database,
  selects the expected rows.
- `test_list_values`: the distinct names of a JSON list column, sorted; for `genres`, split at
  `, `.
- [ ] **Step 2:** Run them: they fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.
- [ ] **Step 5:** Commit: `feat(browse): turn header filters into SQL`.

### Task 7: Header filters and the chooser in the browser; columns kept in the profile

**Files:**

- Modify:
  - `src/steam_manager/profiles.py` (`Settings.columns`, `save_settings`);
  - `src/steam_manager/web/app.py`;
  - `src/steam_manager/web/static/app.js`;
  - `src/steam_manager/web/templates/grid.html`.
- Test: `tests/steam_manager/test_profiles.py`, `tests/steam_manager/web/test_app.py`

**Interfaces:**

- Produces:

  - `Settings.columns: frozendict[str, tuple[str, ...]]` (default empty), with the docstring
    "The columns the user chose to show in each grid, in order; other grids show their defaults.";
  - `save_settings(folder: Path, settings: Settings) -> None`: written atomically (a temporary file
    in the folder, then `os.replace`), as UTF-8 bytes;
  - `GET /p/{steamid}/filter/{name}?where=&column=&value=` → `{"where": and_condition(where, column_filter(...))}`,
    or 400;
  - `GET /p/{steamid}/values/{name}/{column}` → `{"values": [...]}`;
  - `PUT /p/{steamid}/columns/{name}`, with body `{"columns": [...]}`, saves the names
    that exist in that grid, in order. An empty list forgets the grid's entry. Answers 204.

- [ ] **Step 1: Write the failing tests:**

  - `test_settings_keep_columns`: they round-trip through `save_settings` and `read_settings`, and a
    profile without them writes no `columns` key;
  - `test_save_settings_is_atomic`: a failing write leaves the old file whole;
  - `test_filter_adds_to_the_expression`;
  - `test_filter_refuses_a_bad_number`: 400;
  - `test_columns_are_kept`: after the PUT, the grid page shows that order, and an unknown name is
    dropped;
  - `test_columns_put_needs_our_origin`.

- [ ] **Step 2:** Run them: they fail.

- [ ] **Step 3:** Implement.

  - **Header filters,** in `app.js`: each column gets a Tabulator `headerFilter` by kind (`input`,
    `tickCross` with `tristate`, `list` with `valuesURL` or a lookup from `/values`), with
    `headerFilterLiveFilter: false`.
  - **Turning a header filter into SQL:** on Tabulator's filter event, for the filter just set, ask
    `/filter`, write the answer into the filter box, clear that header filter (guarding against the
    event this re-fires), and reload.
  - **Reading the choice:** the grid page reads `settings.json` from the profile's folder each time,
    so a saved choice shows on the next load; `WebProfile.settings` serves only the nav.
  - **The chooser:** a Columns button opens a list of every column with a checkbox. The list's
    order can be changed (up and down buttons). `movableColumns: true` lets the user drag headers too.
    Every change PUTs the visible columns in order.

  Confirm the event names with Context7.

- [ ] **Step 4:** Run the tests: they pass; `just check`.

- [ ] **Step 5:** Commit:

  - `feat(profile): keep the columns a grid shows`;
  - `feat(web): filter from the headers and choose the columns`.

### Task 8: Docs, the browser check, then pull request B

- [ ] **Step 1:** Update `web.md`: the header filters by kind, with the SQL each writes; the chooser.
  Update the spec's web section: the `columns` setting, and *Profiles and settings*' settings-file
  bullet. Add the CHANGELOG lines.
- [ ] **Step 2:** In the browser, on the profile copy, confirm:
  - each kind's header filter writes its SQL, wrapping an OR;
  - `genres` and `custom_lists` dropdowns list their values;
  - the chosen columns survive a server restart, and `settings.json` holds them while its `steamid` is
    intact.
- [ ] **Step 3:** `just docs`, `just check`. Commit the docs. On a new branch `feat/web-filters` from
  `main` after A merges, open pull request B. Then review, fix and merge, as in Task 5.

## Pull request C: the app page and downloads

### Task 9: The app page

**Files:**

- Create: `src/steam_manager/browse/app_page.py`, `src/steam_manager/web/templates/app.html`
- Modify: `src/steam_manager/browse/__init__.py`, `src/steam_manager/web/app.py`, `app.js` (appid cells link)
- Test: `tests/steam_manager/browse/test_app_page.py`, `tests/steam_manager/web/test_app.py`

**Interfaces:**

- Produces:

  - `@dataclass(frozen=True, slots=True) class Section`: `table: str`, `column: str`, `columns: list[str]`,
    `rows: list[tuple[object, ...]]`;
  - `app_sections(engine: Engine, appid: int) -> list[Section]`: for every table in `SteamBase.metadata`
    and `UserBase.metadata` with a column named `appid` or a foreign key to `app.appid`, the rows
    where that column is the appid. Empty sections are left out, and `app` comes first. A table
    pointing at the app through two columns gives a section for each column;
  - `GET /p/{steamid}/app/{appid}`: the page, or 404 when no section has a row.

  The page shows:

  - the name;
  - the header image and the screenshots (the image URLs the `app` and media tables hold, as
    `<img>`);
  - links to `https://store.steampowered.com/app/<appid>/` and, when there is one, `itad_best_url`;
  - then each section: one row as name and value, several as a table.

  Every cell of a column whose name ends in `appid` links to that app's page. In the grid, a click on
  an `appid` cell opens it too.

- [ ] **Step 1: Write the failing tests:**

  - `test_app_sections_gathers_every_table`: the fixture's app has rows in `app`, an offer table,
    a review table and `tracked_app`, and each shows;
  - `test_app_sections_follows_reverse_links`: a DLC's page shows the `app_dlc` row naming it;
  - `test_app_page_escapes_store_text`: a `short_description` of `<img src=x onerror=alert(1)>`
    appears as `&lt;img`;
  - `test_unknown_app_is_404`.

- [ ] **Step 2:** Run them: they fail. **Step 3:** Implement. **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(web): show everything the database holds about an app`.

### Task 10: Download what the grid shows

**Files:**

- Modify: `src/steam_manager/export.py`, `src/steam_manager/web/app.py`, `grid.html`, `app.js`
- Test: `tests/steam_manager/test_export.py`, `tests/steam_manager/web/test_app.py`

**Interfaces:**

- Produces:

  - `export_rows(connection: Connection, statement: str, fmt: Format, output: IO[bytes], *, declared: Sequence[str], excel_rows: int = EXCEL_ROWS) -> int`.
    `export(...)` keeps its signature and behaviour and calls it with `SELECT * FROM <quoted name>`;
  - `GET /p/{steamid}/download/{name}?format=&where=&order=&columns=` (`columns` repeated).
    It runs `select_text` under `guarded(…, seconds=None)`, with no time limit, since a whole
    export can outlast one. It writes to a `tempfile.SpooledTemporaryFile` and answers it with
    `Content-Disposition: attachment; filename="<name>.<format>"`.
  - Its errors:
    - a missing extra → 400 with `MissingExtraError`'s message;
    - too many rows for Excel → 400 with `TooManyRowsError`'s;
    - `QueryError` → 400.

  For Parquet, the declared types are the chosen columns', from `_DECLARED`.

- [ ] **Step 1: Write the failing tests:**

  - `test_export_rows_takes_a_statement`: the filtered rows and the chosen columns, for CSV and
    Parquet;
  - `test_export_still_exports_a_name`: the existing export tests stay green unchanged;
  - `test_download_writes_what_the_grid_shows`;
  - `test_download_refuses_excel_overflow`;
  - `test_download_refuses_writes`: a writing fragment is refused, as in Task 2.

- [ ] **Step 2:** Run them: they fail. **Step 3:** Implement. Add a Download menu of the six formats
  beside Apply, which opens the URL built from the current boxes and visible columns.
  **Step 4:** They pass; `just check`.

- [ ] **Step 5:** Commit: `feat(web): download what the grid shows` (the refactor may come first, as its own
  commit: `refactor(export): export the rows of any statement`).

### Task 11: Docs, the browser check, pull request C, and the wrap-up

- [ ] **Step 1:** `web.md`: the app page and Download. The spec's web section: the same. CHANGELOG.
- [ ] **Step 2:** In the browser, on the profile copy, confirm:
  - an owned game's page shows its playtime, achievements, notes, prices, outside figures and
    images;
  - a DLC's page links its parent;
  - Download in CSV, XLSX and Parquet gives the grid's rows and columns, and opens.
- [ ] **Step 3:** The roadmap (`docs/superpowers/plans/README.md`):
  - fill in part 1's pull requests;
  - carry every Minor finding into *Deferred minors* under *Milestone 3, part 1*;
  - note under part 5's minors that part 2 owns `Naming.error` and part 3 the sync's and `itad`'s, as
    the two-stage rule requires;
  - delete the spec and `reports.md` minor Task 5 fixed.
- [ ] **Step 4:** `just docs`, `just check`. Commit, then open pull request C on `feat/web-app-page`. Review,
  fix and merge, as in Task 5.
- [ ] **Step 5:** Report every ruling, with its cost if wrong, and every deferred minor, to the owner.
  Delete the ledger. Write a handoff for part 2 in `~/.claude/plans/`.

## Verification

- **Each pull request:** `just check` (every hook, then the tests at 90% branch coverage), and
  `just docs` with no warnings. Then the CI run of the pull request on Ubuntu, Windows and macOS.
- **The safety properties** are pinned by tests, not only by the browser check:
  - Task 2's refusals and time limit, and Task 10's;
  - Task 3's Host, Origin and CSP tests;
  - the escaping tests in Tasks 3 and 9.
- **End to end, per pull request,** on a scratch copy of the owner's profile (the
  *real-profile-copy-check* recipe): `uv run steam-manager web --no-browser`, driven in Chrome
  (`claude-in-chrome`) through the checks listed in Tasks 5, 8 and 11. The console stays free of
  CSP violations and errors, and the real profile's files keep their size and mtime.
- **Without the extra:** in a scratch environment,
  `uv run --isolated --no-dev --with <built wheel> steam-manager web` prints the extra's message and
  exits 1. `steam-manager --help` still works there.
