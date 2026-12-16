# Rank the Wishlist (milestone 4, part 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** sort the Steam wishlist by any columns of its report, keep chosen ranges of ranks where they are, preview the
new ranks, send the whole order to Steam, and be able to undo it, from the command line and the browser.

**Architecture:** a ranking is a Steam write like part 1's. `apply_write` still fetches the list, works out what
changes, logs it, sends it and fetches again, but all the apps go in one request. The preview works out the new order as
a list of appids, and the run sends that list, so Steam gets what the user saw. A new module, `ranking.py`, holds the
order arithmetic. Two pull requests: **A** the command line, **B** the browser.

**Tech stack:** nothing new. **Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Steam writes
(milestone 4)*. Roadmap: `docs/superpowers/plans/README.md`.

## Context

"Continue" resumes after milestone 4, part 1 (#91 to #93, merged). Part 2 is next and had no plan. The main checkout is
on `main` at 92a3f7e, level with `origin/main`, CI green, no open pull request.

**What I found (2026-12-16):**

- **The request**, from the store's own script (SteamTracking) and two other clients that send it:
  `POST store.steampowered.com/wishlist/action`, a JSON body `{"m":"Reorder","mp":[[{"appid":620,"priority":1}, …]]}`,
  the header `x-valve-request-type: mutationAction` and the login cookie. Success is `{"data":{"result":1}}`. The page
  sends only the apps whose number changes, so a partial list is normal, and one drag can send thousands.
- **The store's order:** by `priority` (0 last), then date added, then appid. The rank it shows is the app's place in
  that order, not `priority`.
- **Your wishlist** (this machine's copy, synced 2026-12-13): 3,074 apps, 55 of them unranked, and 9 numbers missing
  between 1 and 3,028. So Steam's number and the rank on the page differ from about rank 148 down.
- `v_wishlist` sorts in about 2 s, well under the 10 s limit on the user's SQL.

**Your decisions:** (2026-12-14 and 15) any columns of the wishlist report sort it; a preview shows the new ranks; kept
ranges such as `1-20` stay; the profile keeps one ranking; commands and browser both. (2026-12-16) The browser gets a
Ranking page with every app's new and current rank. An undo exists in both places. The log keeps a row per app, with the
old and new rank. Live checks touch only the bottom ranks.

**Builder's calls** (written into the spec as they land):

- **Rank** means the app's place as the store's page counts it, unranked apps included. Kept ranges count places. A
  ranking numbers the whole list 1 to N, as the store does after a drag, so apps that keep their place can still be sent
  to close a gap. The preview counts those apart.
- `v_wishlist.original_sort_order` breaks ties as the store does (date added, then appid) instead of by the answer's
  order, so it is the rank everywhere.
- The sort is the grid's ORDER BY text, with SQLite's own rules: blanks come first when ascending. Ties keep their
  current order.
- **The run sends the previewed order.** Apps that left the wishlist since are skipped; apps that joined go last.
- **The saved ranking lives in `settings.json`**, beside the chosen columns, not in a new table as the handoff guessed.
  It is saved once you agree to send it. Whatever a command or the page leaves out comes from it.
- **Undo** sorts by the ranks the log holds from before the last ranking, then previews and sends like any ranking. It
  restores the order, not the gaps or the unranked state. It is logged as a ranking, so undoing twice redoes.

## Global Constraints

- CLAUDE.md's rules: test first, Sphinx docstrings, `__all__` in new modules, tests mirroring `src/`, the glossary's terms.
- No token, `sessionid` or cookie in a log line, an error, a test fixture or the spike's output.
- Requests go through `Transport`, 1 s apart (`ACCOUNT_INTERVAL`). Tests never reach Steam.
- Each pull request: `just check`, `just docs`, under 150,000 diff characters, never a draft, one fresh Opus reviewer,
  merged by rebase on green CI. Sourcery's budget is spent until 2027-01-07, so nothing waits for it.
- All work happens in a worktree with its own environment (CLAUDE.md's recipe). The real profile's files are only copied.

## Review Focus

1. **A column name typed wrong in quotes** (`"wilson_scor" DESC`): SQLite would read it as text and sort nothing. It must
   be refused. Task 5.
1. **Odd ranges:** `20-1`, `0`, `abc`, overlapping, or past the end of the list. Task 5.
1. **The wishlist changed on Steam since the preview**, by an app bought or added. Task 6.
1. **The request fails, or Stop comes before the answer:** the log says so, and the next sync fetches the list. Task 6.
1. **Undo with no ranking, or after one that failed:** refused, or the last one that may have reached Steam. Task 5.

______________________________________________________________________

## Pull request A: the command line (`m4-part2-cli`)

### Task 1: Start the stage

**Files:** this plan as `docs/superpowers/plans/2026-12-16-m4-part2-rank-wishlist.md`, the roadmap, the spec, `GLOSSARY.md`.

- [ ] **Step 1:** `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/m4-part2 -b m4-part2-cli main`, then
  `uv sync --locked` there.
- [ ] **Step 2:** Copy this plan. In the roadmap, add today's decisions, and under *Milestone 4, part 1* the four minors of
  #91 it lacks (the list is in `~/.claude/plans/m4-part2-rank-wishlist-handoff.md`). They stay deferred, since this stage
  doesn't touch `web/signin.py` or `web/syncs.py`.
- [ ] **Step 3:** Spec: the decisions and builder's calls above replace the *Ranking* bullet. Where it says milestone 6
  brings saved rankings (twice), say that the profile keeps one from this part on, and milestone 6 may keep several.
- [ ] **Step 4:** Glossary: **Rank** (an app's place on the wishlist, counted from 1 as the store's page counts it; avoid
  *priority*, the number Steam keeps) and **Ranking** (the sort and kept ranges a profile keeps, which give the wishlist's
  order; avoid *order* alone).
- [ ] **Step 5:** Commit `docs(plans): plan milestone 4, part 2` and `docs(spec): record the ranking's decisions`.

### Task 2: The live spike

A throwaway script in the scratchpad, using the package's `Transport` and `actions.sync.access`. It prints appids, numbers,
statuses and times only.

- [ ] **Step 1:** Save `GetWishlist`'s items to `steam-wishlist-order-2026-12-16.json`, in the owner's home folder. Stop and ask if 617670
  is already on the wishlist.
- [ ] **Step 2:** Send every ranked app with the number it already has. Record the status, the answer and the time. The list
  must read back the same.
- [ ] **Step 3:** Swap the last two ranked apps. Read the list at once, after 3 s and after 30 s. Swap them back.
- [ ] **Step 4:** Add 617670, rank it one past the last, read back, send it `priority` 0, read back, remove it. Then send a
  rank for it while it is off the list. If that adds it, remove it again.
- [ ] **Step 5:** Record what an empty list and a request without the cookie answer.
- [ ] **Step 6:** Compare the whole list with the saved file. They must be equal. If not, send the saved numbers back, and tell
  the owner.
- [ ] **Step 7:** Write the answers into the spec's *Steam endpoints* table and commit `docs(spec): record the reorder's live answers`.

| If the spike finds                                                       | Then                                                                                               |
| ------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| One request takes the whole list                                         | One request per ranking (the design below)                                                         |
| A size limit                                                             | Find it by halving; `_AT_ONCE` in `writes.py` holds it, and each batch is logged before it is sent |
| The login refused                                                        | Try the `sessionid` cookie, then `Origin` and `Referer`; if none works, stop and ask               |
| Ranks not shown within a minute, or a repeat that changes something else | Stop and ask                                                                                       |

### Task 3: Send an order

**Files:** `src/steam_manager/steam/writes.py`, `tests/steam_manager/_steam.py`, `tests/steam_manager/steam/test_writes.py`.

**Produces:** `async def reorder_wishlist(transport: Transport, login: StoreLogin, ranks: Mapping[int, int]) -> None`, raising
`WriteRefusedError`, whose `appid` becomes `int | None` (its message then says `refused the order`).

- [ ] **Step 1:** Failing tests, with Task 2's recorded answers: `test_reorder_sends_the_pages_request` (path, header, cookie and
  exact body), `test_a_refused_order_raises` (`{"data":{"result":2}}` gives `result 2`), and the module's secrets property
  extended to this request.
- [ ] **Step 2:** Implement it with `transport.post(content=…, check=is_json)`.
- [ ] **Step 3:** `FakeSteam` answers `/wishlist/action` and reads its JSON body. Its `wishlist` also takes a mapping of appid to
  priority, as `ignored` takes one, so tests can hold gaps and unranked apps.
- [ ] **Step 4:** Run the real function live on the swap of Task 2's Step 3, put it back, and compare with the saved file again.
- [ ] **Step 5:** Commit `feat(steam): send the wishlist's order`.

### Task 4: The log's rank, and the sync's rule

**Files:** `db/user_tables.py`, new `db/migrations/versions/v0003_steam_write_rank.py`, `db/reports/writes.py`, `browse/grid.py`
(the report's default columns), `sync.py` (`_WRITES`), and their tests.

- [ ] **Step 1:** Failing tests: `test_upgrade_adds_the_logs_rank` (a database at `0002` with one logged removal and a view naming
  a missing table upgrades and keeps the row, `rank` NULL); `v_steam_writes` has `rank` after `reason`;
  `test_a_sync_after_a_cut_off_run_fetches_its_list` gains a `wishlist rank` case.
- [ ] **Step 2:** `SteamWrite.rank: Mapped[int | None]`, last in the table, added by a plain `op.add_column`. Checked on SQLite
  3.53.1: unlike a rename, it works beside a broken view, so it needs no `legacy_alter_table`. `"wishlist rank"` joins
  `_WRITES[Kind.WISHLIST]`.
- [ ] **Step 3:** Commit `feat(db): log the rank a Steam write gives`.

### Task 5: Work out the order

**Files:** new `src/steam_manager/ranking.py` and its test; `browse/grid.py`; `db/reports/wishlist.py`.

`writes.py` will import `ranking.py`, and `browse/__init__` imports `writes.py` through `app_page`. So `ranking.py` must not import
`browse`: the SQL sort goes beside `filtered_appids` in `grid.py`.

**Produces:**

```python
# browse/grid.py
def sorted_appids(
    engine: Engine, name: str, *, order: str, ties: str, seconds: float = QUERY_SECONDS
) -> list[int]: ...


# ranking.py
RANK_ACTION: Final = "wishlist rank"


class Ranked(NamedTuple):
    appid: int
    name: str | None
    rank: int
    now: int
    priority: int | None


class RankPlan:  # frozen dataclass
    apps: list[Ranked]  # the whole wishlist in its new order
    moved: list[Ranked]  # property: rank != now
    sent: list[Ranked]  # property: rank != priority

    def lines(self) -> list[str]: ...


def kept_ranks(text: str) -> list[range]: ...
def keep_places(engine: Engine, wanted: Sequence[int], kept: Sequence[range]) -> list[int]: ...
def plan_ranking(engine: Engine, appids: Iterable[int]) -> RankPlan: ...
def last_ranking(engine: Engine) -> str | None: ...  # its written_at, failed ones left out
def order_before(engine: Engine) -> list[int]: ...  # UserDataError when there is none
```

The arithmetic, where `now` is the wishlist in the store's order:

```python
staying = {appid for place, appid in enumerate(now, 1) if any(place in span for span in kept)}
moving = iter([a for a in dict.fromkeys((*wanted, *now)) if a in places and a not in staying])
return [appid if appid in staying else next(moving) for appid in now]
```

`plan_ranking` orders `dict.fromkeys((*appids, *now))`, dropping what isn't on the wishlist. `order_before` takes each app's
`before` priority from the last ranking's rows (same `written_at`), else its current one, and sorts as the store does.

- [ ] **Step 1:** Failing tests for `sorted_appids`: orders by any column, blanks first ascending; ties follow `ties`;
  `test_a_quoted_name_no_column_has_is_refused` (`no such column`); `LIMIT 5`, `;` and an empty order are refused.
- [ ] **Step 2:** Implement it as `filtered_appids` is, under `guarded`, with
  `setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)` on the connection, restored afterwards. The grid keeps its reading of
  such names.
- [ ] **Step 3:** Failing tests for `ranking.py`: `"1-3, 5"` gives `[range(1, 4), range(5, 6)]` and an empty text none; `20-1`, `0` and `abc`
  each raise `UserDataError` naming the bad part; kept places hold over a gap, an unranked app, an overlap and a range past
  the end; a plan's `moved` and `sent` differ when a gap closes; an app not in `appids` goes last; undo restores the order, skips
  a failed ranking, takes an unanswered one, and undone twice redoes; with no wishlist:
  `there is no wishlist to rank yet`, advice `run steam-manager sync wishlist`.
- [ ] **Step 4:** Implement it. `lines()` says, each line only when it applies:

```text
2950 of 3074 apps change rank:
  1. 620 Portal 2, now 340
  ...and 2940 more
120 others keep their rank, but Steam's numbers skip some above them: they are renumbered.
The write log keeps the old order, which an undo puts back.
```

With nothing to send: `Nothing to change: the wishlist is in this order already.` With no move: `No app changes rank.`
comes first.

- [ ] **Step 5:** `v_wishlist` orders by priority with blanks last, then `date_added`, then `appid`. Test first, with two unranked apps
  whose answer order disagrees with their dates. The notebook parity test must still pass.
- [ ] **Step 6:** Commit `fix(reports): break the wishlist's ties as the store does`, then `feat: work out a ranking's order`.

### Task 6: Send a ranking as a Steam write

**Files:** `src/steam_manager/writes.py`, `tests/steam_manager/test_writes.py`.

**Produces:** `WriteAction.WISHLIST_RANK`. For it, the `appids` of `plan_write` and `apply_write` are the whole wanted order.
`Planned` gains `rank: int | None = None`.

- [ ] **Step 1:** Failing tests:
  - `test_a_ranking_goes_in_one_request`: gaps and an unranked app in, 1 to N out. Only apps whose number changes are sent
    and logged, each with `rank` and `before` `{"priority": …}`, and all `done`.
  - `test_a_ranking_skips_apps_gone_and_puts_new_ones_last`.
  - `test_a_refused_ranking_is_logged_as_failed`: every row `failed: …`, the report incomplete.
  - `test_a_ranking_cut_off_stays_unanswered`: the rows were committed before the request.
- [ ] **Step 2:** `plan_write` builds its plan from `plan_ranking(…).sent`. `_log`, `_send` and `_settle` take a batch: one app for
  part 1's changes, every app for a ranking. The log's rows share one `written_at` and one transaction.
- [ ] **Step 3:** Minor: `nothing changed`, `already on it` and `already off it` no longer count towards the ten refusals, as `no such app`
  doesn't. They say the app is already so, not that Steam refuses everything. The test's `followgame` case changes to 12 sent.
- [ ] **Step 4:** Commit `feat: send a ranking as one Steam write` and `fix: go on past apps already in place`.

### Task 7: `wishlist rank`

**Files:** `profiles.py`, `web/profile.py` (`form_settings`), `actions/writes.py`, `cli/writes.py`, `cli/common.py`, and their tests.

**Produces:** `class Ranking(BaseModel)` (frozen) with `by: str` and `keep: str = ""`; `Settings.ranking: Ranking | None`, left out of the file
when `None`; in `actions/writes.py`, `ranking_plan(engine, ranking) -> RankPlan` and `keep_ranking(folder, ranking) -> None`.

```text
steam-manager wishlist rank [--by ORDER] [--keep RANGES] [--undo] [--yes] [--profile ID]

Rank the wishlist by wilson_score DESC, keeping ranks 1-20.
2950 of 3074 apps change rank:
…
Go ahead? [y/N]
```

- [ ] **Step 1:** Failing tests: the preview, then yes sends and saves the ranking; no sends and saves nothing; `wishlist rank`
  alone uses the saved one; `--keep ""` drops the saved ranges; no `--by` and none saved exits 1 saying to give `--by`; `--undo` with
  `--by` or `--keep` exits 1; `--undo` previews, sends, and leaves the saved ranking; a bad order exits 1 with SQLite's reason;
  without a terminal it needs `--yes`; **saving the Profile page's form keeps the ranking** (`form_settings` lists its fields one by
  one and would drop it).
- [ ] **Step 2:** Implement it. `_write` splits after its preview, so both share the question and the run. `refusing` also catches
  `QueryError`.
- [ ] **Step 3:** Minor: a question whose input ends without an answer counts as unanswered, so `< NUL` on Windows exits 1 with
  `confirm with --yes` instead of 0. Test first, in `test_common.py`.
- [ ] **Step 4:** Commit `feat(cli): rank the wishlist` and `fix(cli): refuse a question nobody answers`.

### Task 8: Docs and pull request A

- [ ] **Step 1:** `docs/usage/steam-writes.md` gains *Ranking the wishlist* (sorting, `NULLS LAST`, kept ranges, undo and what it can't
  restore, filtering `v_steam_writes` by `action`) and the log's `rank`; the spec's commands, database and report sections;
  `CHANGELOG.md`. Delete the fixed minors from the roadmap.
- [ ] **Step 2:** On a scratch copy of the real profile, with `db path` checked first: time the preview of
  `wishlist rank --by "wilson_score DESC" --keep 1-20` and answer no. Nothing is sent.
- [ ] **Step 3:** `just check`, `just docs`, the diff's size, pull request, review, merge.

## Pull request B: the browser (`m4-part2-web`, from the merged `main`)

### Task 9: The Ranking page

**Files:** `web/app.py`, new `web/templates/ranking.html`, `web/templates/grid.html`, `tests/steam_manager/web/test_app.py`.

- **`GET /p/<steamid>/ranking?order=&keep=&undo=`**: a form with ORDER BY and *Keep ranks*, filled from the saved ranking when the
  address leaves them out. Below it come the preview's counts, a table (new rank, rank now, appid as a link, name) and
  *Send to Steam*. *Put back the order from before <date>* shows once the log holds a ranking. A refused order or range shows
  on the page, with a 400, as on the Chart page.

- **`POST /p/<steamid>/ranking`** with `appids`, `order` and `keep`: answers 409 while a run goes on, saves the ranking under the `saving`
  lock (not for an undo), then starts `run_write` as a `write`. The appids are the previewed ones, so a sync in between can't
  change what is sent.

- The `v_wishlist` grid gets a *Rank* link beside *Chart*, carrying its applied order. The page's form uses `forms.js` as it is
  (`data-post`, `data-go`, `data-arrays="appids"`).

- [ ] **Step 1:** Failing tests: the saved ranking fills the form; the table's ranks; the 400; the POST sends the previewed order
  though the database changed since; it saves the ranking, and an undo doesn't; 409 during a run; only `v_wishlist` has the link;
  no wishlist synced yet says so.

- [ ] **Step 2:** Implement it, then commit `feat(web): rank the wishlist from its own page`.

### Task 10: Minors, browser check and pull request B

- [ ] **Step 1:** Minors in `app.js` and `app.py`: a menu acting on the filter's rows says `apply the filter first` when the WHERE box holds
  text not applied; `tick the rows to change first`; `_Chosen.apply`'s docstring covers ticked rows. Commit `fix(web): …`.
- [ ] **Step 2:** In Chrome through Playwright, against the tests' fake Steam: sort the grid, *Rank*, keep a range, preview, send,
  watch the Sync page end, go back, undo. Also the unapplied filter's message, and dark mode.
- [ ] **Step 3:** `docs/usage/web.md`, the spec's web section, `CHANGELOG.md`, the roadmap's table. `just check`, `just docs`, pull request,
  review, merge.
- [ ] **Step 4:** Close the stage: report every ruling and deferred minor, delete the ledger, the worktree and the `m4-part2-handoff`
  memory. The saved order file stays until the owner has ranked once.

## What approving this covers

- Pushing both branches, opening their pull requests, and merging each by rebase once CI is green and one fresh Opus
  review's Critical and Important findings are fixed.
- **Live writes to your Steam account**, only in Tasks 2 and 3: the bottom two ranks swapped and swapped back, 617670 added,
  ranked and removed, and the whole list sent once with the numbers it already has. The order is saved to a file first
  and compared after each task.
- **Not covered:** a real ranking. Any ranking would close the 9 gaps, renumbering about 2,900 apps, so the first one is
  yours. Until then, the whole path is proven only against the fake Steam, plus the live swap through the same function.

**Needed from you:** start no sync, on either machine, and don't edit the wishlist on Steam during Tasks 2 and 3.

## Verification

- Every new or changed test is seen failing first. `just check` and `just docs` pass, and CI is green on the three systems.
- After Tasks 2 and 3, the wishlist equals the saved file, app by app.
- The command's preview on a copy of the real profile, and the whole browser path in Chrome against the fake Steam.
- **Your first ranking:** `steam-manager wishlist rank --by "…" --keep …`, then check a few ranks on the store's page. `--undo` puts the
  order back. The first open of your real profile also applies the two new migrations.
