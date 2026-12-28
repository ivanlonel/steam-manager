# CLAUDE.md

Guidance for coding agents working in this repository.

## Project

steam-manager is a command-line and local web application that gathers one Steam account's store and account data into a per-profile SQLite database, and helps its owner manage that account. It is public and must work for any Steam user: nothing about one person's account, country or files is built in.

- **Design**: `docs/superpowers/specs/2026-11-14-steam-manager-design.md`. It is normative: read it before changing behaviour, and amend it in the same change that alters behaviour.
- **Vocabulary**: `GLOSSARY.md`. Use its terms in code, docs and messages, and never the ones it lists under *Avoid*.
- **Decisions**: `docs/adr/`. Read them before "fixing" something that looks odd.
- **Plans**: `docs/superpowers/plans/`, one per stage of a milestone.

Runtime is Python 3.15+. Dependencies via **uv** (`pyproject.toml`, `uv.lock`); git hooks via **prek** (`.pre-commit-config.yaml`); common tasks via **just**, which is optional: every recipe is a plain `uv run` command.

## Layout

- `src/steam_manager/`: the package. Sources only write raw answers to the raw archive; one loader turns archived answers into database rows (ADR 0002).
- `tests/`: mirrors `src/` one to one. Every module `src/steam_manager/a/b.py` has `tests/steam_manager/a/test_b.py`.
- `docs/`: Sphinx site, ADRs, design and plans.

## Rules (MUST)

1. **Test first.** No production code without a test that was seen failing first. Use the `superpowers:test-driven-development` skill.
1. **Secrets never leak.** No token, key or cookie, and no query string of a URL this application requests, in a log line, an exception message, an export or the repository. Raise errors that name the endpoint, never the full URL. A URL Steam sends as data, such as a store link, is data: it is stored as sent.
1. **Private data stays private.** Profile data lives outside the repository. Test fixtures recorded from Steam are sanitized of account data before they are committed.
1. **Report, don't drop.** A field a source sends that no model declares is counted and reported, never silently discarded.
1. **Typing.** Annotate everything, tests and scripts included, except obviously-typed locals. Parameters take abstract types (`Iterable`, `Mapping`, `Sequence`); return types are specific. Use `@override`, `Final`, `ClassVar`, `Protocol` and `TypedDict` where they fit, and `if TYPE_CHECKING:` for checker-only imports.
1. **Docstrings** are Sphinx style: `:param:`, `:return:` (when not `None`), `:yield:`, `:raise:` (one per known exception). Never `:type:` or `:rtype:`; the types are in the signature. The first line is a summary of at most 99 characters ending in a period, imperative for library callables; a test's docstring states the behaviour it pins, declaratively. Attributes get their own docstring.
1. **Suppression comments** (`# noqa`, `# type: ignore`, `# ty: ignore`, `# pylint: disable`, `# pragma: no cover`) always name the rule and carry a reason.
1. **Paths** are `pathlib.Path`, never `os.path` or string concatenation.
1. **No global mutable state.** Pass configuration as arguments.
1. **Dependencies** are declared by the change that first imports them; deptry fails on an unused or undeclared one.
1. **English only** in identifiers, literals, docstrings, comments and file names.
1. **Verify, don't trust.** Before relying on a remembered fact about an API or a library, look it up again. The Steam endpoints are undocumented and change.
1. **Commit messages** follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/): `<type>[scope][!]: <description>`, imperative, at most 72 characters, no trailing period, with a body that says why.

## Style (SHOULD)

- Lines up to 99 characters. Prefer f-strings, except in logging calls, which use `%`-style deferred interpolation.
- Fail fast instead of guessing: an unexpected answer from a source is an error to report, not a value to paper over.
- The laziest solution that works: the standard library before a dependency, no abstraction with a single implementation, no code for a need that has not arrived.
- Python 3.15 syntax is welcome. Every tool in the gate parses `lazy import` and unpacking in comprehensions (checked 2026-11-14).

## Pull requests

- Never open a draft: the Sourcery reviewer skips drafts.
- Before opening one, run locally what CI runs: `just check`, and the docs build when docs or docstrings changed (the API pages are built from the docstrings, and the build fails on their warnings).
- Start the name of a feature's branch with `feat`, and a fix's with `fix`: `.github/labeler.yml` labels the pull request by it, and a release's notes are sorted by those labels.
- After a rebase over a release, read the changelog again: git leaves the branch's entries in the section that was released, with no conflict to show it (seen 2026-12-27). Move them back under *Unreleased*.
- Keep each pull request self-contained, with CI able to pass, and under 150,000 diff characters when that is possible without an arbitrary cut (Sourcery does not review larger ones). Check with `git diff main...HEAD | wc -c` in Git Bash: PowerShell has no `wc`.
- Evaluate the reviewer's findings on their merits before merging. Merges are always by rebase.

## Commands

```text
just bootstrap     # uv sync --locked, then install the git hooks
just check         # everything CI checks: every hook, then the tests
just format        # ruff check --fix, ruff format
just lint          # ruff check, pylint src tests (flake8: `just prek flake8`)
just type-check    # ty check, mypy .
just test [args]   # uv run pytest [args]; network tests need `-m live`
just prek [hook]   # every hook on every file, or one hook
just docs          # Sphinx build of docs/, warnings are errors (what CI runs)
```

prek only checks tracked files: `git add` new files before running it.

## Known constraints

- A spike that passes once proves little against Steam's undocumented endpoints. `RevokeRefreshToken` once accepted a JWT's `jti` as its `token_id`, then refused it with EResult 8: the field is a fixed64. Before relying on a method, read its fields and their types on <https://steamapi.xpaw.me>, and check the spike's findings against them.
- The raw archive keeps one answer per source, kind, key and country: the latest. So an answer that tells nothing, once archived, erases what the one before it told, and no rebuild brings that back: a package answered without its contents would lose its apps, and those their license dates. Archive only what tells something, and log the rest for the next sync to ask again, as `_answers` in `src/steam_manager/steam/packages.py` does.
- Steam's client servers speak protobuf. `src/steam_manager/steam/_client_pb2.py` and its `.pyi` are written from `_client.proto` by `just protos`: never edit them, and no hook checks them. Add only the messages and fields used, with upstream's names and numbers (<https://github.com/SteamDatabase/Protobufs>), and declare an enum field `int32`: proto2 hides an enum value it doesn't know, so a result Steam adds would vanish instead of being named. Never log a message or quote it in an error: its text holds the tokens it carries. Valve documents none of this, so before filling a field, read how SteamKit does (<https://github.com/SteamRE/SteamKit>), which ArchiSteamFarm runs on. `FakeCM` in `tests/steam_manager/_cm.py` stands in for the servers.
- pylint runs with `jobs = 1`: its parallel mode pickles with dill, and dill 0.4.1 fails on Python 3.15.
- A `lazy` import suits a name needed at run time but not while the module loads: one used inside functions, or an annotation cyclopts or the docs read, as `cli/export.py`'s `Path` is. A name only type checkers read stays under `if TYPE_CHECKING:` (rule 5). A name used while the module loads, such as a decorator, needs a plain import: ruff refuses a lazy one (TID255). A module also imports from one package either lazily or plainly, not both: pylint wants a package's imports together (C0412), and ruff sorts the two kinds apart.
- A docstring's inline literal ends on a character that isn't a space: flake8-rst-docstrings refuses ``` ``[y/N] `` ``` (RST214). Say the space in words, as `confirm` in `src/steam_manager/cli/common.py` does: "ending with `[y/N]` and a space".
- Never install the `hook` dependency group into the project environment (`uv sync --group hook`, `uv run --group hook`). pydoclint needs `docstring-parser-fork` and cyclopts needs `docstring-parser`; both provide the module `docstring_parser`, and whichever is installed last breaks the other. That is also why flake8 and its plugins run as a hook with their own environment instead of through `uv run`.
- Hypothesis seeds `st.text` with the string literals of the imported source modules (not the test files). A property such as "a secret never appears in a message" therefore needs secrets that can't match source text: prefix them, as `tests/steam_manager/test_transport.py` does with `.map(lambda text: f"secret-{text}")`. Without it, a secret can be `api.steampowered.com`, which every error names.
- The commands that tests run take a fixed time (`NOW` in `tests/steam_manager/_accounts.py`, `NOON` in `tests/steam_manager/web/conftest.py`), and the write log stores it. The sources date each answer by the real clock, the fake Steam's answers included, so every fetch looks later than every write. A test of a list fetched before the last write moves the log's time itself, `UPDATE steam_write SET written_at = datetime('now')`, as `test_wishlist_rank_undo_waits_for_the_wishlist_steam_has` in `tests/steam_manager/cli/test_writes.py` does.
- A fake that picks its answer by the app a request names matches the appid as a whole number, `re.search(rf"\b{appid}\b", body)`, as `failing` in `tests/steam_manager/test_writes.py` does. The store's follow and ignore writes send a random `sessionid` beside the appid, and it holds the digits `620` about once in 200 runs: matched as plain text, they refused the app 400 too and failed CI on Windows (2026-12-16).
- `PRAGMA foreign_keys` changes only outside a transaction. Python's sqlite3 opens one implicitly at the first INSERT, UPDATE or DELETE on a connection and keeps it until the commit; inside it the PRAGMA silently does nothing. Set it before any such statement, and read it back before relying on it, as `src/steam_manager/db/steam_schema.py` does: with foreign keys still on, dropping a table deletes its rows first and runs every `ON DELETE CASCADE` pointing at it.
- SQLAlchemy correlates a scalar subquery to the outer query, but not a subquery inside its FROM clause: one that names an outer alias gets that table added to its own FROM, a cross join that silently gathers every row's list into each one. The notebooks' `(SELECT json_group_array(x) FROM (SELECT … ORDER BY …))` is that shape. Order inside the aggregate instead, `aggregate_order_by(func.json_group_array(x), y)`, as `src/steam_manager/db/reports/store_columns.py` does.
- A window function in a report's own query makes SQLite work out every column of every row, whichever ones a page asks for. Number the rows in a subquery that the report reads from, as `wishlist` in `src/steam_manager/db/reports/wishlist.py` does (checked 2026-12-28).
- SQLite declares a view column's type only when it is a table's column; one a report works out has none, and other tools read it as text. `labelled` in `src/steam_manager/db/reports/scores.py` casts each one to its storage type, read from the expression's SQLAlchemy type, and refuses a column whose type is unknown: give a new `func.*` call a `type_=`. That type can be wrong: a `case` takes its first branch's, so `score_label`'s, text built from an integer count, passed for an integer until `type_coerce` made it text. Cast as INTEGER, the label "123 user reviews" would read as 123. The parity tests catch such a change of value, as long as their samples hold the branch.
- `PRAGMA table_info` leaves out generated columns, which `SELECT *` returns, such as `offer_price.discount_pct`. To pair declared types with a query's columns, read `pragma_table_xinfo` without its `hidden = 1` rows (a virtual table's hidden columns), as `_DECLARED` in `src/steam_manager/export.py` does; with `table_info`, a Parquet export of `offer_price` crashed (checked 2026-12-07).
- A Parquet export types a column from its values whenever a row fills it; the declared types matter only when none does. A test that an export keeps the declared types needs an export that keeps no row, as `test_export_runs_a_preset_to_parquet` in `tests/steam_manager/test_export.py` does: with rows, a change that dropped the declared types passed (checked 2026-12-18).
- SQLite reads a double-quoted name that matches no column as a string, not as an error: `SELECT "nope" FROM t` returns the text `nope` in every row, and `WHERE "nope" = 1` keeps no row (checked 2026-12-15, SQLite 3.53.1). SQLAlchemy quotes a name that has capitals or odd characters or is a reserved word, so `column("Nope")` does it too. Before putting a name from outside into SQL, check it against the table's columns, as `_check_columns` in `src/steam_manager/browse/grid.py` does, or qualify it: SQLite refuses an unknown `t."nope"`.
- pylint infers that `func.coalesce(...)` returns `None` and flags its assignment (E1111, `assignment-from-no-return`). Call the `coalesce` class from `sqlalchemy.sql.functions` instead, which pylint reads correctly.
- `dict(result)` on a SQLAlchemy `Result` raises `TypeError: 'CursorResult' object is not subscriptable`: the result has `keys()`, so `dict` reads it as a mapping. ruff (C416) and pylint (R1721) both propose that rewrite of `{k: v for k, v in result}`; write `dict(result.all())` instead, as `declared_types` in `src/steam_manager/export.py` does.
- `__all__` decides what the docs' recursive autosummary documents, and the docs build fails on every reference it can't resolve:
  - In a package, a submodule `__all__` leaves out gets no page, and every cross-reference into it fails. List the submodules, as `src/steam_manager/db/schema/__init__.py` and `src/steam_manager/loader/__init__.py` do.
  - In a module without `__all__`, imported names (Pydantic's `Field`, SQLAlchemy's `select`) are documented too, and their annotations don't resolve. Give every new module an `__all__` of its own names, as `src/steam_manager/archive.py` does.
  - A public type alias holding a Pydantic `AfterValidator` renders as a link to the validator, a private function. Validate in a `field_validator` instead, as `Settings` in `src/steam_manager/profiles.py` does. One that holds a `Field(...)` prints its inner names, which don't resolve either: leave the value out with `:meta hide-value:` in the alias's docstring, as `StoredInt` in `src/steam_manager/steam/models/base.py` does.
- `just docs` builds into the same `docs/_build`, and a build there reads again only the pages that changed: a warning in any other page isn't repeated, and the build passes. A page that failed and wasn't edited since passes the next build with its warning still in it (checked 2026-12-20, Sphinx 9.2.0). After a failed build, or to prove a fix, build fresh, as CI does: `just clean` first, or add `-E -a` to the `sphinx-build` command.
- The ruff hook's autofix removes a `# noqa` it finds unused (RUF100) and leaves the reason after it in place. Delete that reason too.
- `SteamModel` keeps undeclared fields (`extra="allow"`) and exposes them as attributes, so `Model.model_validate({"x": 1}).x == 1` passes before `x` is declared. A test for a new model field also asserts `unknown_fields(model) == []`, as `tests/steam_manager/steam/models/test_details.py` does.
- rich's `Console.is_terminal` is `True` on a pipe when `FORCE_COLOR` is set, as CI often sets it. Before drawing live output, also check `console.file.isatty()`, as `progress_for` in `src/steam_manager/cli/output.py` does.
- Write text to a stream the code doesn't own, such as `sys.stdout.buffer`, through `codecs.getwriter("utf-8")(stream)`, as `src/steam_manager/export.py` does, never an `io.TextIOWrapper`: when a flush fails (a pipe its reader closed), `detach()` raises and leaves the wrapper attached, and collecting it later closes the stream.
- Steam's answers disagree about zeros. One method leaves out a zero that another sends: `GetOwnedGames` omits a zero `playtime_2weeks`, which `ClientGetLastPlayedTimes` sends. An id can come as 0 or not at all, such as a non-Steam game's `appid`. When comparing figures from two answers, read a missing one as 0, as `library` in `src/steam_manager/loader/library.py` does. Test an id by its value, never by whether its key is present, as `game_notes` in `src/steam_manager/steam/account.py` does.
- Steam sends some tag names with a space after them (`Dystopian`, `Parody`, checked 2026-12-21). A platform that trims the names it reads, as a Sheets cell does, gives them back without it, so an export that compares what it sent with what it reads settles names the way the platform reads them, as `Sheets.settle` in `src/steam_manager/cloud/sheets.py` does: without it, every export rewrote those rows.
- `GetOwnedGames` holds two traps for anyone checking its count against the community games page. Its `game_count` leaves out family-shared games, which `games` lists, so compare it with the games not `family_shared`, as `library` in `src/steam_manager/loader/library.py` does. Free games never played come only with `include_all_free_games`, a flag the notebook never sent; `owned_games` in `src/steam_manager/steam/account.py` sends it. The page's figure still runs a few apps lower (5,884 against 5,892, checked 2026-12-02).
- A push made while GitHub Actions is down never starts its workflows, even once Actions recovers, and the pull request stays blocked on its required checks. Close and reopen the pull request (`gh pr close`, then `gh pr reopen`) to send a fresh event: no empty commit, no force-push.
- A sync runs for hours from the main checkout's `.venv`, which installs `src/` editable, and imports modules lazily: an edit there, `just bootstrap`, or the `uv-sync` hook's `uv sync --locked` after a checkout, merge or rebase changes what it loads mid-run. While one runs, leave the main checkout and its `.venv` as they are, and work in a worktree with its own environment: `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/<name> -b <branch> main`, then `uv sync --locked` there. Run everything there through `uv run`: uv ignores a `VIRTUAL_ENV` that names the main `.venv`, with a warning, but a bare `python` or `pytest` would come from it. The git hooks are shared: install them from the main checkout once no sync runs, never from a worktree. A scratch `STEAM_MANAGER_HOME` keeps a test run's files apart from the sync's, and nothing else. The credential store's entry goes by SteamID, so `signin`, `signout` and a signed-in sync of the same account use the real sign-in, and can replace or end it. The Steam writes (`wishlist`, `follow`, `unfollow`, `ignore`, `unignore`, and the browser's) change the real account whatever the home. The live tests (`-m live`) share the sync's address and its hosts' limits: run them once it ends.
- On Windows, stopping the shell or background task that ran `uv run steam-manager web` ends `uv.exe` and leaves its child `steam-manager.exe` serving the port. It also holds `.venv/Scripts/steam-manager.exe` open, so the next `uv sync`, or the `uv-sync` hook after a checkout or merge, fails with `os error 32`. Stop a server started that way by the process that listens on its port: `netstat -ano | grep ":8799 "` in Git Bash, then `taskkill //PID <pid> //T //F` (checked 2026-12-14).
- A QR sign-in doesn't end on its own within any time a check can wait: Steam renewed the code about every 21 seconds, 23 times in 8 minutes, and never ended the sign-in (checked 2026-12-14). Don't plan a check that waits for Steam to end one. An open Profile page polls every 5 seconds for as long as Steam renews the code.
- Back and reload bring a page back in a state its script never set, and no test runs the scripts. Check a change to a page's script in Chrome and in Firefox, Back and reload included (what follows was checked 2026-12-16):
  - The browser restores menus and boxes after the module script has run. Whatever follows from their state is worked out again on `pageshow`, as `followAction` and `followChange` in `src/steam_manager/web/static/app.js` are.
  - Firefox restores a menu's choice by the option's value, and takes the last option of those that share one: "Put in a wishlist category" came back as "Match a wishlist category to the filter". Give each option a value of its own, or none, so that its label is its value, and keep the action in `data-` attributes, as the *Steam* menu in `src/steam_manager/web/templates/grid.html` does.
  - What a run changes is fetched again. Chrome can show the whole page from memory, where `event.persisted` is true on `pageshow`, and Firefox can take fetched JSON from its cache. A page with a preset menu reloads on that event (`src/steam_manager/web/static/presets.js`), so that its rows and its presets are the server's, and the grid's rows are sent with `Cache-Control: no-store`, as are the pages that show what a run changes.
  - Firefox doesn't bring back a box with `autocomplete="off"`, such as the preset menu's Name, though it does the others (checked 2026-12-18): an empty one there after Back isn't a bug. It chooses a file box's file again too, so the box of the service account's key has it (checked 2026-12-24).
  - Playwright turns Chrome's page memory off. Launch with `ignore_default_args=["--disable-back-forward-cache"]` to test what a user gets. `page.go_back()` can then time out although the page is back, and `page.wait_for_load_state()` waits for a load event that a page from memory never fires: give each a short timeout and catch the error.
