# Milestone 1, part 12b: Augmented Steam within its server's hourly limit — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The `augmented` step runs alongside the rest of the sync. When Augmented Steam's server cuts it off, it waits out the server's hour while the other steps run, and stops waiting once they end. The summary says how many apps still wait, and the sync exits 0. A `--augmented-all` mode fetches every stale app, 18 s apart.

**Architecture:**

- **Transport:** a 429 asking for a long pause becomes `ThrottledError`. A caller that opts in (`waits_out=True`) gets that error itself; the host is not stopped and the 429 doesn't count toward its failure streak.
- **The step:** it becomes a background task, started after `followed`. It keeps asking until two 429s in a row, then waits out the server's `Retry-After` or the end of the rest of the sync, whichever comes first.
- **Progress:** progress parts become handles, so two parts can be open at once.

**Tech stack:** no new dependency (asyncio, httpx, rich 15.0.0 are in place).

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, sections *Sources* (Augmented Steam), *Commands*, *Transport*, and *Sync* (Steps, Augmented, Maximum ages, Failures, Progress). Roadmap: `docs/superpowers/plans/README.md`, the 12b row and the **Augmented Steam** owed items.

## Context

PR #27's live check, on the owner's account with 3,057 account apps, found the limit. The server's `IpThrottleMiddleware` allows 200 requests per IP in a fixed hour that starts at the first request, then answers `429` with `Retry-After` until that hour ends. The Augmented Steam extension in the user's browser draws on the same budget. Today, that 429 stops the host for the rest of the run: a large account fills over several syncs, each ending with a `Stopped:` line and exit 1.

The owner's design (2026-11-30):

- Keep asking until two 429s in a row.
- During the sync, once the hour has reset, ask again, and so on.
- Don't keep waiting for a reset once the rest of the sync has finished.
- Missing apps first, then the oldest.
- The summary says how many still wait, and the sync exits 0.
- Add a mode that fetches every stale app, spacing requests 18 s apart.
- The maximum age is 14 days (already merged in #27).

## Decisions (builder's calls; the owner approves them with the plan)

- **When a 429 counts as the limit:** only a 429 whose `Retry-After` is over `MAX_RETRY_AFTER_SECONDS` (300 s). The transport already waits out and retries a shorter one.
- **"Two 429s in a row":**
  - The first throttled app is held, and the next app is asked.
  - If the next app answers, or fails for another reason, the held app is asked right after it.
  - A second 429 in a row puts both apps back at the front, and the step waits.
- **What it waits:** the `Retry-After` of the second 429, which is the end of the server's hour.
  - If the rest of the sync ends first, the wait ends and the step stops.
  - If the rest has already ended, the step doesn't wait at all.
  - If the rest ends while the step is asking, it goes on until it is done or throttled twice.
- **No loop forever:** an hour that brings no answer (two 429s before any answer after a wait) ends the step, in both modes. Otherwise a server that keeps throttling would hold `--augmented-all` forever.
- **Where it starts:** right after `followed`, since it needs the account lists loaded. `Step` is reordered: lookups, wishlist, followed, augmented, catalog, apps, reviews. The command line lists the steps in that order.
- **The paced mode:**
  - The CLI flag is `sync --augmented-all`; the library takes `sync(..., augmented_all=True)`.
  - Requests go 18 s apart (3,600 s / 200).
  - The sync waits until every stale app is asked. It still waits out any throttle, since the browser shares the budget.
  - On a profile that hasn't opted in, the flag exits 1 and names the setting, as `sync augmented` does.
- **The summary line:** `Augmented Steam: N stale apps wait for the next sync.` (`1 stale app waits`). It is shown only when N > 0, after the `Stopped:` lines.
  - N counts every stale app not asked, whatever ended the step.
  - A real failure streak on the host still adds a `Stopped:` line, and still exits 1.
- **Progress:**
  - `Progress.begin` returns a `Part` handle that has `resize`, `advance` and `end`.
  - `RichProgress`, while another part is open, prints a finished part's bar above the live display (`Bars.console.print(Bars.make_tasks_table([task]))`, verified in rich 15.0.0) and removes it. The last part to end stops the display, as today. This keeps the live area to the open parts, so a full sync's twenty-odd bars don't overflow the terminal.
  - `PlainProgress` prints each part's line when that part ends.
  - `Recorder` keeps its event strings, so existing assertions stand.
- **Waits are injectable:** `sync(..., sleep=asyncio.sleep)`. Tests pass `FakeClock.sleep`, or a sleep that never returns.
- **Concurrent archiving needs no guard:** the loader reads the archive's marker before its stamps (`loader/__init__.py:258-260`), so an answer archived mid-load just makes the next load run. The background shares `_pending`, and every archive write runs on the event loop's thread.
- **Owed, not built:** the augmented bar shows nothing of why it stalls during a wait.

## Global Constraints

- **CLAUDE.md MUST rules:**
  - Test first, each test seen failing.
  - Secrets never leak: errors name the endpoint.
  - Report, don't drop.
  - Full typing, with abstract parameters.
  - Sphinx docstrings, with attribute docstrings.
  - Suppression comments name the rule and carry a reason.
  - pathlib only; English only.
  - `__all__` in each module: add `Part` to `sync.__all__`, and `ThrottledError` to `transport`'s if it has one.
  - Conventional Commits with a body.
  - GLOSSARY terms: say "source", "rebuild"; never "provider", "record" or "reload".
- **Never install the `hook` dependency group.** Run `git add -A` before `just check`.
- **Concurrency must not leak:** no task is left pending after `sync()` returns or raises, and the background task is cancelled and awaited in `finally`.
- **The pull request:** one, never a draft, under 150,000 diff characters. `just check` and `just docs` pass first. Merge by rebase on green CI, after one fresh opus review and one fix pass. Sourcery's budget is spent until about 2026-12-04, so CI is the gate.

## Review Focus

1. **Ctrl-C, or a bug in another step, while the step waits or asks:** the background is cancelled, what it got is archived, no task is left pending, and the next sync resumes. Pinned by Task 3's `test_a_cancelled_sync_keeps_what_the_augmented_step_got`.
1. **An hour already spent before the sync** (the browser extension shares it): the first two requests are 429s. With nothing else running, nothing more is sent, every stale app waits, and nothing goes in `stopped`. Pinned by Task 3's `test_a_spent_hour_leaves_every_app_waiting`.
1. **A lone 429 doesn't pause**, and its app is asked again. Pinned by Task 3's `test_a_lone_429_is_asked_again`.
1. **A server still throttling after its reset** ends the step instead of waiting forever, in `augmented_all` too. Pinned by Task 3's `test_an_hour_that_brings_no_answer_ends_the_step`.
1. **A long 429 from a Steam host still stops that host;** only Augmented Steam's requests wait it out. Pinned by Task 2, which extends `test_a_retry_after_over_five_minutes_stops_the_host_at_once`.

______________________________________________________________________

## Task 1: Progress parts may overlap (no behaviour change)

**Files:**

- `src/steam_manager/sync.py`: `Progress`, new `Part`, `_Quiet`, `_part`, `_ask_each`, `catalog`/`_list`, `_entries`/`_pass`, `reviews`.
- `src/steam_manager/kaggle.py`: `_part`, `_put`.
- `src/steam_manager/cli/sync.py`: `RichProgress`, `PlainProgress`.
- `tests/steam_manager/_progress.py`: `Recorder`.
- Tests: `tests/steam_manager/cli/test_sync.py`.
- Also commit this plan as `docs/superpowers/plans/2026-11-30-m1-part12b-augmented-steam-limit.md`.

**Interfaces — produces:**

- `class Part(Protocol)` in `sync.py`, docstring "One part of a run's progress, open until it ends; parts may overlap." Its methods are `resize(total: int) -> None`, `advance(done: int) -> None` and `end() -> None`.

- `Progress.begin(part: str, total: int | None) -> Part`. `Progress` keeps only `begin`; its docstring drops "never overlap".

- `_Sync._part(name, total)` yields the `Part`. `_pass(..., part: Part)`; `list_apps(..., on_total=part.resize)`. The same in `kaggle._part`/`_put`.

- [ ] **Step 1: failing tests** in `cli/test_sync.py`:

  - `test_overlapping_bars_keep_their_own_counts`: on a `RichProgress` over a forced terminal, begin `a` (2) and `b` (3); advance `a` 2 and end it; advance `b` 3 and end it. The screen holds `2/2` and `3/3`.
  - `test_overlapping_parts_print_their_own_lines`: the same sequence on a `PlainProgress` prints `a: 2 of 2`, then `b: 3 of 3`.
  - Rewrite `test_the_loading_part_says_ctrl_c_waits` and `test_a_bar_shows_its_count` to use the handle: `part = progress.begin(...)`, `part.resize(2)`, `part.end()`.

- [ ] **Step 2:** run them; they fail (`begin` returns `None`).

- [ ] **Step 3:** implement per the Interfaces and the Progress decision.

- [ ] **Step 4:** the whole suite passes, with the `Recorder` assertions in `test_sync.py` and `test_kaggle.py` unchanged. Commit `refactor(sync): let progress parts overlap`.

## Task 2: A caller can wait out a long 429

**Files:**

- `src/steam_manager/transport.py`
- `src/steam_manager/augmented_steam.py`
- Tests: `tests/steam_manager/test_transport.py`, `tests/steam_manager/test_augmented_steam.py`

**Interfaces — produces:**

- `class ThrottledError(RequestFailedError)`, docstring "A 429 asking for a longer pause than :data:`MAX_RETRY_AFTER_SECONDS`: the server's limit, for a while." `refused_wait` holds the seconds. `_send` raises it in place of the plain error for a 429 with a refused wait; other statuses are unchanged.

- `Transport.get(..., waits_out: bool = False)`: when true, a `ThrottledError` reaches the caller as it is. The host is not stopped, and its count of failures in a row stays as it was. Add the matching `:param:` and `:raise ThrottledError:`.

- `AUGMENTED_ALL_INTERVAL: Final = 18.0` in `augmented_steam.py`, docstring "Seconds between requests that stay within the server's 200 an hour: 3,600 / 200."

- `augmented_app(transport, appid, *, interval: float = AUGMENTED_INTERVAL) -> Answer`, which sends with `waits_out=True`. Its docstring gains `:raise ThrottledError:`.

- [ ] **Step 1: failing tests:**

  - **Review Focus 5:** extend `test_a_retry_after_over_five_minutes_stops_the_host_at_once` with `assert isinstance(caught.value.__cause__, ThrottledError)`.
  - `test_a_caller_that_waits_out_a_429_keeps_its_host`:
    - Eleven `get(URL, interval=0, waits_out=True)` calls against `throttled("3000")` each raise `ThrottledError` with `refused_wait == 3000`.
    - The recorder saw 11 requests, and no `FailureStreakError` was raised.
    - A twelfth call against a 200 handler on the same transport answers.
  - `test_augmented_app_waits_out_the_servers_limit`: a 429 with `Retry-After: 3338` raises `ThrottledError` with `refused_wait == 3338`.
  - `test_augmented_app_paces_as_asked`: two calls with `interval=AUGMENTED_ALL_INTERVAL` give `clock.sleeps == [18.0]`.

- [ ] **Step 2:** run them; they fail (no `ThrottledError`, no `waits_out`).

- [ ] **Step 3:** implement per the Interfaces.

- [ ] **Step 4:** the whole suite passes. Commit `feat(transport): let a caller wait out a server's long 429`.

## Task 3: The step runs alongside the sync and waits out the hour

**Files:**

- `src/steam_manager/sync.py`
- `tests/steam_manager/_steam.py`: `FakeSteam.fail` may return an `httpx.Response`, returned as is, so a test can send a 429 with `Retry-After`.
- Tests: `tests/steam_manager/test_sync.py`

**Interfaces:**

- **Consumes** Task 1's `Part` and Task 2's `ThrottledError`, `augmented_app(..., interval=)` and `AUGMENTED_ALL_INTERVAL`.
- **`Step` order:** `LOOKUPS, WISHLIST, FOLLOWED, AUGMENTED, CATALOG, APPS, REVIEWS`. `AUGMENTED`'s docstring adds: "it starts once the account lists are loaded and runs alongside the later steps".
- **`SyncReport.waiting: int = 0`**, docstring "Stale account apps the augmented step didn't ask about; the next sync asks them first."
- **`sync(..., augmented_all: bool = False, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep)`.** `_Sync.__init__` takes both, with the same defaults, and holds `_rest_done: asyncio.Event` and `_background: asyncio.Task[None] | None`.
- **`_Sync.augmented()`** orders its keys and starts `_augment(keys)` as the background task, then returns. Keys never fetched come first, by appid; then the rest, oldest `fetched_at` first. The fetch times come from `archive.fetched_at(AUGMENTED_STEAM, Kind.AUGMENTED_APP, country="")`.
- **`_Sync.run`:**
  - Runs the steps in order. Each step's `FailureStreakError` is recorded as today, and a load follows each step.
  - Then it sets `_rest_done`, awaits the background (recording its `FailureStreakError` the same way), and loads.
  - In `finally`, it cancels a background task still running, awaits it while suppressing `CancelledError`, then runs `_flush()`.
- **`async def _wait_out(self, seconds: float) -> bool`:** true when the wait ran its course.
  - Without `augmented_all`: false at once when `_rest_done` is already set. Otherwise it races `self._sleep(seconds)` against `_rest_done.wait()` (`asyncio.wait`, `FIRST_COMPLETED`), cancels the loser, and is true when the sleep won.
  - With `augmented_all`: it awaits the sleep, and is true.
- **`async def _augment(self, keys: deque[str]) -> None`**, the one algorithm the tests don't fix:

```text
with part "augmented" (total = len(keys)):
    held = []; answered_since_wait = True
    while keys:
        key = keys.popleft()
        try: answer = augmented_app(transport, int(key),
                                    interval=AUGMENTED_ALL_INTERVAL if augmented_all else AUGMENTED_INTERVAL)
        except ThrottledError as throttle:
            held.append(key)
            if len(held) == 1: continue                       # a lone 429: ask the next app
            keys.extendleft(reversed(held)); held = []
            if not answered_since_wait or not await _wait_out(throttle.refused_wait): break
            answered_since_wait = False; continue
        except RequestFailedError as error: _failed(error)
        else: _add([answer])
        answered_since_wait = True; part.advance(1)
        keys.extendleft(reversed(held)); held = []            # the lone 429's app goes next
    report.waiting = len(keys) + len(held)
```

- [ ] **Step 1: failing tests** in `test_sync.py`.
  - **The throttling server** is a `FakeSteam(fail=...)` closure over a `FakeClock`. It answers `/app/` paths normally until a per-hour count is reached, then returns 429 with `Retry-After` set to the hour's end. Those tests use `asyncio.run(sync(profile, transport_for(steam, clock), sleep=clock.sleep, ...))`.
  - **Every throttling test** runs WISHLIST and FOLLOWED before the step, so there are account apps.
  - **Timing:** the fakes never suspend; only a load's `asyncio.to_thread` does. With `augmented` as the last step, the rest of the sync has therefore ended before the background runs. A test that needs the step to wait while the sync is still running adds APPS after it, since its loads give the background its turn, or uses `augmented_all`.
  - `test_the_augmented_step_starts_after_followed`, replacing `test_the_augmented_step_runs_last`: steps `[AUGMENTED, FOLLOWED]` give `steam.methods() == ["GetGamesFollowed", "app", "app", "app"]`.
  - `test_the_augmented_step_runs_alongside_the_later_steps`: steps WISHLIST, FOLLOWED, AUGMENTED and APPS, in BR and US. The first `app` request comes before the last `GetItems`.
  - `test_missing_apps_go_first_then_the_oldest`: the account apps are 70, 400 and 620. 620 was archived 20 days ago, 400 15 days ago, and 70 never. `steam.augmented_asked() == [70, 620, 400]`.
  - `test_the_step_resumes_when_the_hour_resets_during_the_sync`:
    - Default mode; one answer per hour; `sleep=clock.sleep`; APPS runs after the step.
    - All 3 apps are archived, `report.waiting == 0`, and `report.stopped == []`.
    - `clock.sleeps` includes the 429's `Retry-After`.
  - `test_the_step_stops_waiting_when_the_rest_ends`:
    - Default mode; one answer per hour; `sleep` never returns (`await asyncio.Event().wait()`); steps WISHLIST, FOLLOWED, AUGMENTED and APPS. APPS keeps the sync running while the step waits.
    - The sync returns with 1 answer archived, `report.waiting == 2` and `report.stopped == []`.
  - `test_augmented_all_asks_every_app_across_hours`:
    - `augmented_all=True`; one answer per hour.
    - All 3 are archived and `report.waiting == 0`.
    - The pacing sleeps are 18 s.
  - **Review Focus 1,** `test_a_cancelled_sync_keeps_what_the_augmented_step_got`:
    - `augmented_all=True`, which waits whatever else runs; one answer, then 429s.
    - The sync runs as a task. The injected `sleep` sets an event, then waits forever. When the event is set, the test cancels the task.
    - The answer asked before the wait is in the archive, and `asyncio.all_tasks()` holds only the test's own task.
  - **Review Focus 2,** `test_a_spent_hour_leaves_every_app_waiting`:
    - Every `/app/` request gets a 429; steps WISHLIST, FOLLOWED, AUGMENTED, so the rest has ended before the step asks.
    - Exactly 2 `/app/` requests are sent, `report.waiting == 3`, and `report.stopped == []`.
  - **Review Focus 3,** `test_a_lone_429_is_asked_again`: only the first `/app/` request gets a 429. All 3 are archived, with 4 `/app/` requests, and the first app is asked twice.
  - **Review Focus 4,** `test_an_hour_that_brings_no_answer_ends_the_step`:
    - `augmented_all=True`; one answer, then 429s forever.
    - It ends with 1 archived and `report.waiting == 2`, after exactly one wait.
  - **Kept as they are:** `test_a_streak_stops_only_its_host`, `test_the_augmented_step_waits_for_consent` and `test_the_augmented_step_asks_each_account_app`.
- [ ] **Step 2:** run them; they fail (`waiting`, `sleep` and `augmented_all` are unknown, and the order is wrong).
- [ ] **Step 3:** implement per the Interfaces.
- [ ] **Step 4:** the whole suite passes, with no "Task was destroyed but it is pending" warning. Commit `feat(sync): run the augmented step alongside, waiting out the hour`.

## Task 4: The command line

**Files:**

- `src/steam_manager/cli/sync.py`
- `src/steam_manager/cli/output.py`
- Tests: `tests/steam_manager/cli/test_sync.py`, `tests/steam_manager/cli/test_output.py`

**Interfaces:**

- `_Steam.sync(..., augmented_all: bool = False)`, the flag `--augmented-all`. Its docstring says "Ask Augmented Steam about every stale account app, 18 s apart so its hourly limit holds; the sync waits for it."

- The consent check becomes `(Step.AUGMENTED in steps or augmented_all) and not read_settings(folder).augmented_steam`.

- The flag is passed to `sync_profile`. `_finish` is unchanged: exit 1 only for `report.stopped`.

- `sync_summary` adds the waiting line after the `Stopped:` lines.

- [ ] **Step 1: failing tests:**

  - `test_sync_augmented_all_without_consent_exits_1`: standard error names `augmented_steam`, and nothing is asked.
  - `test_sync_augmented_all_asks_every_stale_app`: on an opted-in profile, `run("sync", "augmented", "--augmented-all", steam=...)` returns 0, and `steam.augmented_asked()` holds the account apps.
  - In `cli/test_output.py`, `test_sync_summary_says_how_many_apps_wait`:
    - `SyncReport(waiting=2857)` gives the line `Augmented Steam: 2857 stale apps wait for the next sync.`
    - `waiting=1` gives `Augmented Steam: 1 stale app waits for the next sync.`
    - `waiting=0` gives no such line.

- [ ] **Step 2:** run them; they fail.

- [ ] **Step 3:** implement.

- [ ] **Step 4:** the whole suite passes. Commit `feat(cli): add sync --augmented-all and say how many apps wait`.

## Task 5: Docs, live check, and the pull request

- [ ] **Spec:**
  - *Sources* / Augmented Steam: replace "That answer stops the host … each exiting 1" with the design above:
    - the two 429s;
    - the wait for the hour, or the rest of the sync;
    - an hour with no answer ends the step;
    - the waiting count and exit 0;
    - `--augmented-all`, with its 18 s spacing and the shared browser budget.
  - *Commands:* `sync [lookups | wishlist | followed | augmented | catalog | apps | reviews] [--force] [--augmented-all]`.
  - *Transport:* add `ThrottledError` and `waits_out` beside the per-host stop.
  - *Sync / Steps:* the new order. `augmented` starts after `followed` and runs alongside the later steps; its answers load with the next load, and once more at the end.
  - *Sync / Augmented:* the order (missing apps, then the oldest), the waits, and the summary line.
  - *Maximum ages:* "1 s per app, or 18 s with `--augmented-all`". Re-wrap the over-long line (line 657) under 99 characters.
  - *Failures:* the server's limit is not a failure; it adds no `Stopped:` line.
  - *Progress:* "parts may overlap: `augmented` runs alongside the later steps".
- [ ] **README:**
  - The 12b row gets its pull request number.
  - Drop the "Part 12b, the owner's design" owed item.
  - In the `{}` deferred item, change "fresh for 7 days" to "14 days".
  - Add an owed item: "The augmented bar shows nothing of why it stalls while it waits for the server's hour."
- [ ] **CHANGELOG:** "Sync: the `augmented` step runs alongside the later steps and waits out Augmented Steam's hourly limit of 200 requests; the summary says how many apps wait, and the sync exits 0. `sync --augmented-all` asks every stale app, 18 s apart."
- [ ] **Gates:** `just check`, `just docs`, and `git diff main...HEAD | wc -c` under 150,000.
- [ ] **Live check**, on the kept scratch profile `live12` (the owner's account; 200 answers archived, 2,857 stale). It is authorized by this plan.
  1. Run `sync augmented`. Expect at most 200 asked, then two 429s, exit 0, and `Augmented Steam: N stale apps wait for the next sync.` with N ≥ 2,657. No `Stopped:` line.
  1. Run `sync augmented` again at once. The hour is spent, so expect exactly 2 requests, nothing archived, exit 0, and the same N. This pins Review Focus 2 live.
  1. Record the times, the counts and the summary. Then delete `live12`.
- [ ] **Ship:**
  - Open the PR with the `mattpocock-skills:pr` template.
  - Run one fresh opus review with this Review Focus, then one fix pass, each fix seen failing first.
  - Record the deferred minors in the README.
  - Merge by rebase on green CI.
  - Report the rulings and deferred minors, then delete the ledger.

## Verification

- **Per task:** each named test is seen failing, then passing. Branch coverage stays at 100%, and no asyncio "pending task" warning appears in the suite's output.
- **End to end:** the live check above. A `sync` on an opted-in profile with more than 200 stale apps exits 0 and prints the waiting line.
- **Gates:** `just check` and `just docs` locally; CI on Ubuntu, Windows and macOS. Rerun a macOS job cancelled with no steps run, which means no runner was free.

## Execution

Inline, with `superpowers:executing-plans`, under a ledger in this plan's `.superpowers/sdd/` workspace, as in part 12.

The plan authorizes:

- pushing the branch and opening the PR;
- the live check's requests;
- merging by rebase after the review's fix pass and green CI.
