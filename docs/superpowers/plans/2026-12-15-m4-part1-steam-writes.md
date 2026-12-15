# Steam Writes: the Wishlist, Follows and Ignores (milestone 4, part 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** let a signed-in profile add apps to and remove them from its Steam
wishlist, and follow, unfollow, ignore and unignore them, one app or many, from the command line and
the browser. Every change shows a preview and asks before sending anything, and a write log in the
profile records each one. Before that, pay down the deferred minors of milestone 3, parts 5 and 6.

**Architecture:** a new module, `steam/writes.py`, sends the six requests that change the account.
A new module, `writes.py`, works out a preview from the database (`plan_write`). It also runs a
confirmed write (`apply_write`): it fetches the touched list again through the existing `sync()`,
works out the changes again from that fresh list, sends one paced request per app, logs each answer in a
new user table, `steam_write`, then fetches the list once more. So the reports show Steam's state,
loaded as ADR 0002 says. `actions/writes.py` wraps it for the commands (`cli/writes.py`) and for the web
server, which runs it like a sync (`Runs`, the Sync page's progress and Stop). Three pull requests:
**A** milestone 3's minors and milestone 4's roadmap, **B** the command line, **C** the browser.

**Tech stack:** nothing new. Steam's `IWishlistService` over the Web API, and two store form posts.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *Anti-goals*, *The account (milestone 2)*,
*The web interface (milestone 3)*, *Later milestones*, *Commands*, *Steam endpoints*, *Transport*,
*Database*, *Reports*, *Sync*. Roadmap: `docs/superpowers/plans/README.md`. ADRs 0002 and 0004.

## Amended before Task 1 (2026-12-15)

This plan was approved before milestone 3, part 6 (#90) merged, and checked again against the result. The owner
approved these changes, which the tasks below already hold:

- **Task 1** starts from the merged part 6, and carries two CLAUDE.md lessons of milestone 3, part 4 that never landed.
- **Task 2:** a removal takes its profile out while it holds the settings lock: after it, a save under way would have
  put the removed profile back. Cancel is never refused: the page hides its button as it is clicked, and a poll's
  retries can hold for minutes, so the poll checks that its sign-in still waits before it keeps the approval.
- **Task 3:** the finite test is a range of ±1e300. `abs` raises "integer overflow" on −2⁶³, and two finite values near
  the limit have an infinite span (both checked on SQLite 3.53.1).
- **Task 4b** is new: part 6's six deferred minors, which its pull request never carried into the roadmap.
- **Tasks 4 and 13** check the browser with Playwright and the installed Chrome.
- **Task 11:** a write that stops or fails says so in its own words, not a sync's.

## Context

Milestone 3 was released as v0.3.0, and its part 6 followed (#90). Milestone 4, Steam writes, began with
its interview with the owner on 2026-12-14 and 2026-12-15. A `steam-manager web` runs from the main
checkout's `.venv`, so all work happens in a worktree (CLAUDE.md's recipe).

**Recon (2026-12-15, from SteamDatabase/Protobufs and SteamTracking's copy of the store's scripts):**
`IWishlistService` has `AddToWishlist` and `RemoveFromWishlist` (`appid`, answering
`wishlist_count`). It also has the category methods (`SetWishlistItemCategoryBulk` creates a category it is
given by name; rename and notifications too; there is no delete). There is no reorder method: the store's
wishlist page posts a `Reorder` action to `/wishlist/action` with (appid, priority) pairs (part 2).
Following is `POST store.steampowered.com/explore/followgame/` (`sessionid`, `appid`, `unfollow` 1).
Ignoring is `POST store.steampowered.com/recommended/ignorerecommendation/` (`sessionid`, `appid`,
`ignore_reason` 0 "not interested" or 2 "owned elsewhere", or `remove` 1). None of these are documented,
so Task 5 checks each one live before any code relies on it.

**The owner's decisions (2026-12-14 and 2026-12-15):**

- **Why:** rank the wishlist; prune in bulk (remove from the wishlist, unfollow, or ignore what a
  filter finds); sort wishlist items into Steam's wishlist categories; one-app edits instead of opening
  the store; and manage the **tags the user applies** to apps on their store pages. The tags are new
  to milestone 4's scope.
- **Where:** both the commands and the browser (rows, a filter's rows, the app page), as organizing is.
- **Order:** (1) add to and remove from the wishlist, follow, ignore: this part; (2) ranking; (3) wishlist
  categories; (4) the tags the user applies.
- **Ranking (part 2):** sort the wishlist report by any columns, preview the new ranks, then push the
  whole order to Steam. Kept ranges (such as `1-20` and `101-150`) keep the apps now at those
  ranks where they are, and the rest fill the other ranks in the sort's order. The profile keeps one
  ranking (the sort and its ranges), so re-ranking after a sync is one action, still previewed.
- **A write log:** the profile records each confirmed change: when, what, the app, its outcome, and
  what Steam held before (rank, date added, wishlist categories, ignore reason).
- **How a change reaches Steam (approach A):** a write is a run, like a sync. It fetches the touched
  list fresh, sends paced requests with progress and Stop, logs each app, then fetches the list again.
  The other two approaches were rejected: queueing changes for the next sync (confirming would do
  nothing for now, and the preview would go stale), and sending inside the confirming request (a
  300-app prune would hold the browser for about 5 minutes with no progress and no Stop).
- **The spike's app:** Zup! S, appid 617670.
- **Minors:** part 1 pays down all 13 of milestone 3, part 5's deferred minors, and part 6's six. Part 4's
  ResourceWarning item is deleted.

**Builder's calls** (Tasks 10 and 13 write each into the spec):

- **Commands:** `wishlist add|remove APP…`, `follow APP…`, `unfollow APP…`,
  `ignore APP… [--owned-elsewhere]` and `unignore APP…`, each with `--yes` and `--profile`. Apps are
  named as `tracking` names them (an appid or a store URL, `appid_from`). Bulk work from a filter is the
  browser's job. A script passes appids as arguments (`xargs`). The log is read with
  `export v_steam_writes` or in its grid, so no command shows it.
- **Preview:** worked out from the database, which holds Steam's lists as the last sync left them. It
  heads with the change and the number of apps. Ten lines follow, one per app (appid, name, and for a
  removal its rank, date added and categories), then `… and N more`. It says how many named apps are
  already in that state and how many no sync has fetched. A removal warns that Steam dates a re-added
  app on the day it is added, unranked. Over 60 apps, it says how long the run takes (one request a
  second). It then asks `Go ahead? [y/N]`. As for `tracking import`, `--yes` skips the question, and
  without a terminal `--yes` is required. When nothing would change, it says so and exits 0.
- **The run:** it renews the sign-in (the `sign-in` part) and fails without one, before sending anything:
  `<action> needs a sign-in: run steam-manager signin`. It fetches the touched list (`wishlist`,
  `followed` or `ignored`) with `force`, works out the changes again from what it fetched, and sends
  only those. One part per action shows the count, such as `wishlist remove`. A refusal of one app is
  logged and the run goes on; a stopped host ends the sending, and the apps not sent are counted. Then it
  fetches the list again. Exit code 1 when an app failed or wasn't sent, or a host stopped.
- **The log:** a user table, `steam_write` (migration 0002, so a rebuild never touches it):
  `writeid` (INTEGER PRIMARY KEY), `written_at` (UTC, `YYYY-MM-DDTHH:MM:SSZ`, when Steam answered),
  `action`, `appid`, `reason` (an ignore's reason, else NULL), `outcome` (`done` or
  `failed: <why>`), and `before` (a JSON object of what Steam held for the app on that list:
  `{"priority", "date_added", "wishlist_categories"}` for a removal, `{"reason"}` for an unignore or
  a changed reason; NULL when the list held nothing). Each row commits right after Steam's answer, so a
  Stop or Ctrl-C keeps every row of what was sent. Apps skipped as already in place aren't logged. The
  report `v_steam_writes` adds the app's name, newest first. Its `appid` column gives its grid the
  Steam menu, so ticking logged rows and adding them back undoes a removal.
- **The store's session:** one random `sessionid` per run (`secrets.token_hex(12)`), sent as the cookie
  and as the form field beside the login cookie. Like the token, it never appears in a log line or an
  error.
- **Retries:** every write sets a state (on or off the list), so sending it again does nothing more.
  The transport's rule, "every POST the application sends … does what repeating it would do again",
  still holds; the spec and `Transport.post` name the writes.
- **Browser:** a grid's **Steam** menu (beside Organize and Sync) and an app page's **Steam** section.
  Each always previews (the same lines, in the confirm dialog), even for ticked rows, as the spec says
  ("each previews and changes nothing until confirmed"). It then starts the run and shows it on the Sync
  page. One run at a time in the server, sync or write; a write is refused while the profile's sign-in
  changes (`ChangingError`).
- **Vocabulary:** **Steam write** and **write log** join the glossary. ADR 0004 gains a sentence: the
  write log records user actions, not runs.

## Global Constraints

- CLAUDE.md's rules: test first; Sphinx docstrings; `__all__` in every new module; tests mirror `src/`
  (`steam/writes.py` → `tests/steam_manager/steam/test_writes.py`, `writes.py` →
  `tests/steam_manager/test_writes.py`, `actions/writes.py`, `cli/writes.py`,
  `db/reports/writes.py` likewise); English; the glossary's terms (an **app**; *Steam write*, never "change
  event", which is a sync's).
- Secrets: no token, `sessionid` or cookie in a log line, an error or the log table. Errors name the
  endpoint (`endpoint_of`), never the URL. Property tests use secrets prefixed `secret-`.
- Every request is paced (`ACCOUNT_INTERVAL`, 1 s) and goes through `Transport`; never a redirect.
- No change reaches Steam before the user confirms a preview; a test that sends a write uses the fake
  transport, never Steam. Live requests are those of Tasks 5, 10 and 13 alone, on
  appid 617670, leaving it as found.
- A page passes data to its script as JSON (`|tojson`); the CSP stays; no Node toolchain.
- Commits: Conventional Commits, ≤ 72 characters, a body that says why. Files with LF (`write_bytes`).
- Every PR: `just check`, `just docs` when docs or docstrings change, under 150,000 diff characters
  (`git diff main...HEAD | wc -c` in Git Bash), never a draft, one fresh reviewer on Opus, merged by rebase
  on green CI. Sourcery's budget is spent until 2027-01-07: don't wait for it.
- Browser checks run on a scratch copy of the real profile (memory: *Real-profile copy check*), with a
  sign-in only where a step says so.

## Review Focus

1. **Steam refuses one app** (an appid no app has, or Steam's own rule): the run goes on, the row says
   `failed: <why>`, the summary names the app, exit 1. Task 8:
   `test_a_refused_app_is_logged_and_the_rest_go_on`.
1. **The list changed on Steam since the last sync** (an app removed in the store meanwhile): the fresh
   fetch decides. An app already in place is counted, not sent, and not logged. Task 8:
   `test_the_fresh_list_decides_what_is_sent`.
1. **A host stops mid-run** (offline, ten failures): the apps not sent are counted as not sent, never
   logged as done, exit 1. Task 8: `test_a_stopped_host_leaves_the_rest_unsent`.
1. **Stop or Ctrl-C mid-run:** every write Steam answered has its row; nothing after it was sent. Task 8:
   `test_a_cancelled_run_keeps_the_log_of_what_was_sent`.
1. **No sign-in, a refused one, or no terminal:** nothing is sent and nothing logged. The command says
   why; without a terminal it needs `--yes`. Task 9: `test_a_write_without_a_sign_in_sends_nothing`,
   `test_a_write_without_a_terminal_needs_yes`.

______________________________________________________________________

## PR A: milestone 3's minors, and milestone 4's roadmap

### Task 1: Start the stage

**Files:** `docs/superpowers/plans/2026-12-15-m4-part1-steam-writes.md` (new: this plan),
`docs/superpowers/plans/README.md`, the spec.

- [ ] **Step 1:** `git fetch origin main:main`, since the local `main` lacks part 6; then the worktree:
  `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/m4-part1 -b m4-part1-minors main`, and
  `uv sync --locked` there; no hook install. Everything below runs there through `uv run` / `just`. Cherry-pick
  b2fcf70 (`docs/m3p4-lessons`), leaving out the PyYAML note `main` dropped since.
- [ ] **Step 2:** copy this plan to the path above.
- [ ] **Step 3:** README. Retitle it "Milestones 1 to 4". The opening says v0.3.0 is milestone 3's release
  and milestone 4 began with its interview. Add a **Milestone 4** section: the owner's order table (four
  parts, part 1's pull requests filled in later) and *The owner's decisions* above, as paragraphs. Delete
  part 4's ResourceWarning item from *Deferred minors* (the owner, 2026-12-15).
- [ ] **Step 4:** spec. Add a section *Steam writes (milestone 4)* after *The web interface (milestone 3)*,
  holding the owner's decisions above (part 2's ranking ones included, so they wait in the spec). In
  *Later milestones*, item 4 gains "the tags the user applies" and points to the new section.
- [ ] **Step 5:** commit `docs(plans): plan milestone 4, part 1` and `docs(spec): record milestone 4's decisions`.

### Task 2: The sign-in routes hold each other out (minors 1–3)

**Files:** `web/syncs.py` (`Runs.hold`), `web/common.py` (`changing_profile`), `web/signin.py` (the poll),
`web/profile.py` (the removal), `web/app.py` (`keep_columns`), tests `web/test_syncs.py`, `web/test_signin.py`, `web/test_profile.py`.

**Interfaces:** `Runs.hold(steamid: int) -> Literal["held", "running", "changing"]`: it holds only when the
profile has no run and no other hold. `changing_profile` yields a 409 for `running` (today's
sentence) or `changing`: `the sign-in of <steamid> is changing: try again in a moment`.

- [ ] **Step 1: failing tests.**
  - `test_a_second_hold_is_refused` (test_syncs): `hold` → `"held"`, again → `"changing"`; after `release` → `"held"`.
  - `test_every_route_that_changes_a_sign_in_refuses_while_another_holds_it` (test_signin, parametrized over
    `signin/qr`, `signin/password`, `signin/code`, `signin/poll`, `signin/token`, `signout`
    and `/p/<id>/remove`): while the test holds the profile, each answers 409 with the `changing`
    sentence, the fake credential store records no write, and the fake transport no request. Today's
    holds are counted, so all of these pass through: the test fails.
  - Rewrite `test_every_write_of_a_waiting_sign_in_holds_the_lock` to drive `code` and `poll` too, and to
    assert each answer's status and that nothing was written while the hold was taken (minor 2).
  - `test_a_removal_lets_other_profiles_save_during_its_revoke` (test_profile): the fake revoke waits on an
    `Event`. Meanwhile `POST /p/<other>/settings` answers 200 within 2 s; then the event is set and
    the removal answers 200.
  - `test_an_approval_after_cancel_is_ended_at_steam` (test_signin): a Cancel sent while Steam answers the poll
    with the approval answers 204; the approved token is revoked, and nothing is kept.
  - Rewrite the tests that pin overlapping holds. `test_a_held_profile_starts_once_every_hold_is_released` becomes
    `test_a_second_hold_is_refused`; `test_a_running_profile_cant_be_held` expects `"running"` and `"held"`;
    `test_a_poll_that_lands_after_a_new_beginning_leaves_it` and `test_a_failed_beginning_leaves_a_newer_one`
    expect the newer beginning's 409, the first going on; `test_a_save_after_a_removal_serves_nothing` sends its
    save during the revoke, which answers 404 at once.
- [ ] **Step 2:** run them; expected FAIL as described.
- [ ] **Step 3: implement.** Make `hold` exclusive, its holds a set. The removal takes the profile out of `served` while it
  holds `saving`, so a save under way ends first and none starts after; it then signs out and deletes without
  `saving`. `keep_columns` finds its profile under `saving` too. The poll, before it keeps an approval, checks
  that its sign-in still waits; one Cancel dropped is ended at Steam.
- [ ] **Step 4:** run `just test tests/steam_manager/web`; expected PASS.
- [ ] **Step 5:** commit `fix(web): let one sign-in change at a time hold a profile` and
  `fix(web): release the settings lock during a removal's revoke`.

### Task 3: Chart minors (6–12)

**Files:** `browse/chart.py`, `web/charts.py`, `web/templates/chart.html`, `web/static/charts.js`,
`web/static/app.css`; tests `browse/test_chart.py`, `web/test_charts.py`, `web/test_static.py` (or wherever the
CSS is read today; create it if none is).

- [ ] **Step 1: failing tests.**
  - `test_every_kind_leaves_out_infinite_values`: rows with `1e999` and `-1e999` in the number column. A
    histogram answers, with those values left out and counted as text is; so are 1.7e308 beside −1.7e308,
    whose span is infinite, while −2⁶³ is placed; a scatter chart's points and a
    bar chart's `sum`/`avg` hold only finite numbers; `json.dumps(…, allow_nan=False)` of each chart's
    figures doesn't raise.
  - `test_bar_labels_keep_every_digit`: x values 0.8234561 and 0.8234562 give two bars, labelled so.
  - `test_scatter_data_table_writes_numbers_as_bars_do` (web): a point (393082.0, 1.5) shows `393082`
    and `1.5` in the Data table.
  - `test_histogram_of_one_value_has_one_bin`: rewrite it to hold five rows sharing one value (minor 9).
  - `test_read_chart_refuses_an_unknown_grid`: `read_chart` on a name `exportable` doesn't list raises
    the error `read_page` raises for one.
  - `test_error_text_has_enough_contrast`: read `app.css`. `--error` in each scheme has a WCAG contrast of at
    least 4.5:1, on white for light and on `#121212` for dark, computed by the WCAG formula in the test.
- [ ] **Step 2:** run them; expected FAIL.
- [ ] **Step 3: implement.** A number column's finite test is `x BETWEEN -1e300 AND 1e300` (SQLite stores
  `1e999` as infinity; NaN arrives as NULL). Use it wherever chart.py counts text left out, and for a
  `sum`/`avg` measure's y. `_number` writes a float with `repr` (shortest round-trip) unless it is
  integral and below 1e16.
  The scatter Data table goes through `_number`. `read_chart` checks the name as `read_page` does,
  through `grid.py`'s `_check_name`, made public.
  `app.css` gains `--error: #c00` and, in the dark scheme, `--error: #ff6b6b`; `#error` and the
  Chart page's refusal use it. `charts.js` disables the y select while the measure is `count` (minor
  12), so the address carries no `y` nothing reads; Task 4's browser check sees it.
- [ ] **Step 4:** run `just test tests/steam_manager/browse tests/steam_manager/web`, then `just prek biome`.
  Expected: PASS.
- [ ] **Step 5:** commits, one per fix kind: `fix(browse): leave infinite values out of charts`,
  `fix(browse): label bars with every digit`, `fix(web): write a scatter chart's table as bars'`,
  `fix(browse): refuse an unknown grid in read_chart`, `fix(web): make error text readable in dark mode`,
  `fix(web): leave y out of a count chart's address`, `test(browse): repeat one value in every row`.

### Task 4b: Part 6's minors (before Task 4)

**Files:** `browse/grid.py`, `web/static/app.js`, `GLOSSARY.md`; tests `browse/test_grid.py`, `web/test_app.py`.

- [ ] **Step 1: failing tests.** `test_grid_columns_reads_a_tables_list_names_as_text`: a user's table with a `tags`
  text column gets a text filter, while `v_games`' `tags` keeps its list. `test_rows_sends_only_the_columns_asked`
  gains a column whose name holds a quote (it may pass at once: it pins).
- [ ] **Step 2:** `LIST_COLUMNS` applies to reports alone (`grid_columns` knows `report`).
- [ ] **Step 3:** `app.js`: no `columns` in the rows request when every column is shown, which keeps a very wide grid's
  address under h11's 16 KiB; a message when showing a column clears ticked rows; `organizeApps`' local `fields`,
  which shadows the module's, renamed. Task 4's browser check sees these.
- [ ] **Step 4:** GLOSSARY: **Tag** moves from *The account* to *Store data*.
- [ ] **Step 5:** commits `fix(browse): read list columns as lists in reports only`,
  `fix(web): ask for no columns when a grid shows them all`, `fix(web): say when showing a column clears the ticks`,
  `docs(glossary): file tags under store data`.

### Task 4: Doc minors, the browser check, then PR A

- [ ] **Step 1:** `docs/usage/web.md`: while a sign-in waits, a sync started in another tab is refused with
  the sign-in's 409 sentence, and one already running refuses the sign-in (minor 4; now deterministic
  after Task 2).
- [ ] **Step 2:** CHANGELOG's 0.3.0 sign-in entry: add "Cancel ends a sign-in that waits." (minor 5; a
  wording fix to a released entry, not a change to it).
- [ ] **Step 3: browser check (minor 13)** on a scratch copy, with Playwright driving the installed Chrome: Chart.js's
  tooltips on a bar, line and scatter chart; the y select disabled for a count, and the address without
  `y`; the error text in dark mode. The password sign-in's waiting message needs the owner's
  password: ask the owner to look during PR A's review. If the owner declines, delete the item, since
  `web/test_signin.py` pins the `waiting` answer the page shows.
- [ ] **Step 4:** README: remove the 13 minors and part 4's item (part 6's were never listed); record the PR. `just check`, `just docs`, the
  size check, then push, open PR A, review, fix, merge (the roadmap's steps 4–6).

## PR B: Steam writes from the command line

Branch `m4-part1-cli` from `main` once A merges, in the same worktree (`uv sync --locked` after switching).

### Task 5: Live spike (no product code)

A throwaway script in the scratchpad, not committed. It reuses `Transport`, `make_client` and the profile's sign-in
through `actions.sync.access` (renamed in Task 9; in the spike, call `_access`), so a replaced refresh
token is kept as a sync keeps it. It prints statuses, `x-eresult` and bodies with the token and
`sessionid` masked.

- [ ] **Step 1:** read each method's fields on <https://steamapi.xpaw.me> (`AddToWishlist`,
  `RemoveFromWishlist`: GET or POST, `input_json` or plain fields) and note them.
- [ ] **Step 2:** read 617670's state: `GetWishlist`, `GetGamesFollowed` and the userdata's
  `rgIgnoredApps`. Record it; the script ends by restoring it, and asserts that it did.
- [ ] **Step 3:** in order, with 1 s pacing, recording each answer and how soon the list shows it (read at
  once, then after 30 s):
  `AddToWishlist`, the same again, `RemoveFromWishlist`, the same again; follow, follow again,
  unfollow, unfollow again; ignore with reason 0, ignore with reason 2 while ignored (does the reason
  change?), unignore, unignore again. Then refusals that change nothing: `AddToWishlist` and a follow of
  appid 999999999, and a follow without the `sessionid` cookie.
- [ ] **Step 4:** write the findings into the spec's *Steam endpoints* (a *Signed-in writes* table, as
  *Signed in* has), dated the day it ran. Name each refusal's shape, which `steam/writes.py` turns into
  `WriteRefusedError`. If a write isn't idempotent, or a list lags the write by more than a minute, stop
  and bring it to the owner before Task 6: approach A's fetch-after rests on both. Commit
  `docs(spec): record the writes' live answers`.

### Task 6: The write requests (`steam/writes.py`)

**Files:** create `src/steam_manager/steam/writes.py`, `tests/steam_manager/steam/test_writes.py`; `steam/__init__.py`'s
`__all__`; `transport.py` (the `post` docstring names the writes as state-setting).

**Interfaces (produces):**

- `class IgnoreReason(IntEnum)`: `NOT_INTERESTED = 0`, `OWNED_ELSEWHERE = 2`; `label` property →
  `"not interested"` / `"owned elsewhere"` (the loader's words for `ignored_app.reason`; reuse its mapping).

- `@dataclass(frozen=True, slots=True) class StoreLogin`: `steamid: int`, `token: str`, `sessionid: str`;
  `headers() -> dict[str, str]` gives the `Cookie` `steamLoginSecure=<steamid>%7C%7C<token>; sessionid=<sessionid>`;
  `__repr__` masks token and session. `StoreLogin.new(steamid, token) -> StoreLogin` draws the session.

- `class WriteRefusedError(Exception)`: `str()` is `<endpoint> refused app <appid>: <reason>` (EResult
  number or the store's word, per Task 5), never a URL or secret.

- `async def add_to_wishlist(transport, token: str, appid: int) -> None`, `remove_from_wishlist` (same).

- `async def follow(transport, login: StoreLogin, appid: int, *, on: bool) -> None`.

- `async def ignore(transport, login: StoreLogin, appid: int, reason: IgnoreReason | None) -> None`
  (`None` unignores).
  Each raises `WriteRefusedError` for Steam's refusal of that app; the transport's errors otherwise.

- [ ] **Step 1: failing tests** with the fake transport the account tests use:
  `test_add_to_wishlist_posts_the_appid_with_the_token` (method, interface, interval 1.0, fields as Task 5
  found); `test_remove_from_wishlist_…` likewise; `test_follow_sends_the_session_as_cookie_and_field`;
  `test_unfollow_sends_unfollow_1`; `test_ignore_sends_the_reason` (0 and 2); `test_unignore_sends_remove_1`;
  `test_a_refusal_raises_write_refused`, one per refusal shape Task 5 recorded;
  `test_no_write_error_names_the_token_or_session` (hypothesis, `secret-`-prefixed token and session, every
  function, every refusal: neither appears in `str(error)` or the captured log).

- [ ] **Step 2:** run; expected FAIL (module missing).

- [ ] **Step 3:** implement with `webapi.call(..., post=…)` for the Web API and `transport.post(f"{STORE}/…", data=…, headers=login.headers(), interval=ACCOUNT_INTERVAL, check=…)`
  for the store. The `check` rejects only a non-answer (such as a login page), so the transport retries
  it as a failure. A refusal is an answer, read after the call.

- [ ] **Step 4:** run; expected PASS. **Step 5:** commit `feat(steam): send the wishlist, follow and ignore writes`.

### Task 7: The write log (table, migration, report)

**Files:** `db/user_tables.py` (`class SteamWrite(UserBase)`), create
`db/migrations/versions/v0002_steam_write.py`, create `db/reports/writes.py` (`steam_writes() -> Report`),
`db/reports/__init__.py` (`"v_steam_writes"`; add `writes` to `__all__`), `browse/grid.py`'s defaults
(`v_steam_writes`: `written_at, action, appid, name, reason, outcome, before`); tests mirror each.

**Interfaces:** the table as in *Builder's calls*: STRICT with rowid, `writeid` INTEGER PRIMARY KEY, no
foreign key (an app can be one no sync knows; user tables never point at Steam tables). Migration
`revision = "0002"`, `down_revision = "0001"`, creating the table only, so the owed item about altering a
user table doesn't arise yet.

- [ ] **Step 1: failing tests.** `test_upgrade_creates_steam_write` (a 0001 database upgrades to 0002 and keeps
  its tracked apps); `test_steam_write_matches_its_model` (the migration's table equals
  `SteamWrite.__table__`, as the baseline's test compares); `test_steam_writes_report_names_apps_newest_first`
  (two rows, one for an app no sync knows: newest first, the unknown one's `name` NULL, each view
  column's declared type its storage type, the rule `labelled` enforces);
  `test_a_rebuild_keeps_the_write_log`.
- [ ] **Step 2:** run; FAIL. **Step 3:** implement. **Step 4:** PASS. **Step 5:** commit
  `feat(db): keep a log of Steam writes`.

### Task 8: Preview and run (`writes.py`)

**Files:** create `src/steam_manager/writes.py`, `tests/steam_manager/test_writes.py`.

**Interfaces (produces):**

- `class WriteAction(StrEnum)`: `WISHLIST_ADD = "wishlist add"`, `WISHLIST_REMOVE = "wishlist remove"`,
  `FOLLOW = "follow"`, `UNFOLLOW = "unfollow"`, `IGNORE = "ignore"`, `UNIGNORE = "unignore"`.
- `@dataclass(frozen=True, slots=True) class Write`: `action: WriteAction`,
  `reason: IgnoreReason = IgnoreReason.NOT_INTERESTED` (read by `IGNORE` alone); `step -> Step`
  (`WISHLIST`, `FOLLOWED` or `IGNORED`).
- `@dataclass(frozen=True, slots=True) class Planned`: `appid: int`, `name: str | None`,
  `before: dict[str, object] | None`.
- `@dataclass(frozen=True, slots=True) class WritePlan`: `write`, `changing: list[Planned]`,
  `unchanged: list[int]`, `unknown: list[int]` (no catalog row; they stay in `changing` for adds);
  `lines() -> list[str]`: the preview of *Builder's calls*, without the question.
- `def plan_write(engine: Engine, write: Write, appids: Iterable[int]) -> WritePlan` reads
  `wishlist_item` (with category names), `followed_app` or `ignored_app`. IGNORE changes an app that isn't
  ignored, or is ignored for the other reason (`before` its old reason).
- `@dataclass class WriteReport`: `done: list[int]`, `unchanged: list[int]`, `failed: dict[int, str]`,
  `unsent: int`, `fetches: SyncReport` (the before and after fetches merged, as `report.load.merge` does).
- `async def apply_write(profile: OpenProfile, transport: Transport, token: str, write: Write, appids: Sequence[int], *, now: Callable[[], datetime], progress: Progress) -> WriteReport`.
- `def write_summary(report: WriteReport, write: Write) -> list[str]`: such as
  `Removed 3 apps from the wishlist.`, `2 were already off it.`, `Steam refused 1: 1234 Foo (EResult 2).`,
  `5 apps weren't sent: …`; then `sync_summary`'s lines for the fetches.

`apply_write`'s order: `sync(profile, transport, steps={write.step}, force=True, access_token=token, now=now, progress=progress)`;
`plan_write` again; one part named `str(write.action)`, sending each changing app. After each answer
it inserts the row through `organize.common.writing` (one transaction each, `written_at` from `now()`). A
`WriteRefusedError` is logged `failed: <str(error)>`, and the run goes on. A `FailureStreakError` ends the
sending, and the apps left are `unsent`. Then the same `sync` again. Nothing `await`s between an
answer and its row's insert, so a cancel can't separate them.

- [ ] **Step 1: failing tests** (fake transport, a profile from the loader fixtures):
  - `test_plan_splits_what_changes_from_what_is_in_place`, one per action, with the `before` objects.
  - `test_preview_names_ten_apps_and_the_time`: 300 apps → ten lines, `… and 290 more`, `about 5 minutes`.
  - `test_preview_warns_that_a_removal_loses_the_date_added`.
  - `test_apply_fetches_before_and_after_and_logs_each_app` (request order: list, writes, list).
  - Review Focus 1–4: `test_a_refused_app_is_logged_and_the_rest_go_on`,
    `test_the_fresh_list_decides_what_is_sent`, `test_a_stopped_host_leaves_the_rest_unsent`,
    `test_a_cancelled_run_keeps_the_log_of_what_was_sent` (cancel the task once the fake has answered two).
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS; `just type-check`. **Step 5:** commit
  `feat: preview and send Steam writes, logging each app`.

### Task 9: The run and the commands

**Files:** `actions/sync.py` (rename `_access` → `access`, in `__all__`), create `actions/writes.py`,
create `cli/writes.py`, `cli/__init__.py` (register it); tests mirror.

**Interfaces:**

- `async def run_write(context: Context, folder: Path, write: Write, appids: Sequence[int], *, progress: Progress) -> SyncOutcome`.
  It renews the sign-in through `access`. Without a token it returns `_failed`'s outcome,
  `<action> needs a sign-in: run steam-manager signin`, or the sign-in's own error, as `run_sync` words it.
  Otherwise it opens the profile (the `opening` part) and runs `apply_write`. Code 1 when anything failed,
  wasn't sent, or a host stopped.

- `register(app: App, context: Context) -> None` in `cli/writes.py`: a `wishlist` group (`add`,
  `remove`), and `follow`, `unfollow`, `ignore` (`--owned-elsewhere`), `unignore`. Each: `appid_from` per
  argument (a bad one refused as `tracking` refuses it), `organizing(context, profile)` to read the plan,
  print `lines()`, `asked("Go ahead?", yes=yes)`, then `asyncio.run(run_write(…, progress=progress_for(console)))`,
  printing the outcome as `sync` prints it. `@refusing` like the other commands.

- [ ] **Step 1: failing tests.** `test_run_write_refuses_without_a_sign_in` and
  `test_a_write_without_a_sign_in_sends_nothing` (no request reaches the fake transport, no row);
  `test_a_write_without_a_terminal_needs_yes`; `test_answering_no_sends_nothing`;
  `test_wishlist_remove_prints_the_preview_then_the_summary`; `test_nothing_to_change_exits_0_without_asking`;
  `test_ignore_owned_elsewhere_sends_reason_2`; `test_a_bad_app_is_refused_before_anything_opens`.

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS. **Step 5:** commits
  `refactor(actions): share the sign-in renewal` and `feat(cli): change the wishlist, follows and ignores`.

### Task 10: Docs, then PR B

- [ ] **Step 1:** `docs/usage/steam-writes.md` (new, in the index's toctree): the commands, the preview, the
  sign-in, what the log keeps and how to undo a removal (and what can't be undone: the date added, the
  rank). Spec: part 1's builder's calls into *Steam writes (milestone 4)*; *Commands*; *Database*
  (`steam_write`); *Reports* (`v_steam_writes`); *Transport*'s POST sentence. GLOSSARY: **Steam write**
  (_Avoid_: change event, edit, action) and **Write log** (_Avoid_: history, audit trail). ADR 0004: "The
  write log records what the user did on Steam through steam-manager: a user action, not a run."
  CHANGELOG `[Unreleased]` *Added*: the commands and the log.
- [ ] **Step 2: live check** on a scratch copy of the real profile (the copy uses the real sign-in, since
  the credential store goes by SteamID): `wishlist add 617670` (see the preview, answer yes),
  `export v_steam_writes`, then `wishlist remove 617670`; `follow`/`unfollow`; `ignore`/`unignore`.
  617670 ends as Task 5 found it. Only with no sync running on this machine (CLAUDE.md).
- [ ] **Step 3:** `just check`, `just docs`, the size check; push, open PR B, review, fix, merge.

## PR C: Steam writes in the browser

Branch `m4-part1-web` from `main` once B merges.

### Task 11: The route and the run

**Files:** `web/app.py` (a `_Writing(_Chosen)` body: `action: WriteAction`, `reason: IgnoreReason`; route
`POST /p/{steamid}/steam`), `web/syncs.py` (`What` gains `"write"`), `web/static/sync.js`
(`WHAT.write = "The Steam write"`); `docs/usage/web.md` and the spec, which quote the messages; tests `web/test_app.py`, `web/test_syncs.py`.

Route order, as `sync_apps`: `served_profile` → `_running_refusal` → `_chosen_appids` →
`plan_write(profile.reader, …)`. Nothing changing → `{"apps": 0, "message": …}`. Without `apply` →
`{"apps": n, "question": "\n".join(lines) + "\n\nGo ahead?"}`, for ticked rows too. With `apply` →
`_started(runs, steamid, "write", lambda progress: run_write(context, profile.folder, write, appids, progress=progress))`.

The messages stop saying "sync" where a write runs too. A stopped write says `Stopped. v_steam_writes lists each change Steam answered; the next sync brings the lists up to date.`, and a failed one `The Steam write failed: …`.
The "already running" 409 and `sync.js`'s line for another profile say "a run".

- [ ] **Step 1: failing tests.** `test_a_stopped_write_names_the_write_log`, `test_a_failed_write_says_so`;
  `test_steam_route_always_asks_first` (ticked and filter);
  `test_steam_route_starts_a_write_run` (202, `what == "write"`, the run's summary);
  `test_steam_route_refuses_while_a_run_goes_on`; `test_steam_route_refuses_while_the_sign_in_changes`;
  `test_steam_route_refuses_another_sites_request` (the existing cross-site guard covers it: pin it);
  `test_nothing_to_change_starts_nothing`.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS. **Step 5:** commit
  `feat(web): run Steam writes from the server`.

### Task 12: The grid's Steam menu and the app page

**Files:** `web/templates/grid.html`, `web/static/app.js`, `web/templates/app.html`, `web/static/forms.js`,
`browse/app_page.py` (the app's wishlist, follow and ignore state); tests `web/test_app.py`,
`browse/test_app_page.py`.

- The grid: a `<details id="steam">` menu after Sync, shown with `config.organize`. It has the same scope radios
  (ticked count `<output id="ticked-steam">`) and an action select: Add to the wishlist, Remove from the
  wishlist, Follow, Unfollow, Ignore: not interested, Ignore: owned elsewhere, Unignore. A *Preview*
  button goes through `sendChosen(config.steam, …)`; when started, the page opens `config.sync` as
  `syncApps` does.

- The app page: a **Steam** section stating "On the wishlist: yes/no · Followed: yes/no · Ignored: no / not
  interested / owned elsewhere", with a button for each change it allows. Each is a form posting to
  `/p/<id>/steam` with `data-go` the Sync page. `forms.js` learns the `question` answer: it confirms, then
  sends again with `apply: true` (the logic `sendChosen` has, moved to `forms.js` and imported by `app.js`).

- [ ] **Step 1: failing tests.** `test_grid_with_apps_has_a_steam_menu` (and none without an `appid` column);
  `test_app_page_shows_its_steam_state_and_changes` (wishlisted and followed → *Remove from the
  wishlist* and *Unfollow*; not ignored → both *Ignore* buttons); `test_app_page_state_of_an_app_no_sync_knows`.

- [ ] **Step 2:** FAIL. **Step 3:** implement; `just prek biome` and `just prek djlint`. **Step 4:** PASS.
  **Step 5:** commit `feat(web): change the wishlist, follows and ignores from the grid and app page`.

### Task 13: Docs, the browser check, PR C, and the stage's close

- [ ] **Step 1:** `docs/usage/web.md`: the Steam menu and section; spec: *The web interface* gains the route and
  *Steam writes* the browser's calls; CHANGELOG *Added*.
- [ ] **Step 2: browser check** with Playwright on the scratch copy, signed in: from `v_games` filtered
  to `appid = 617670`, run the Steam menu's add, then remove; on its app page, follow then unfollow. Check
  that the preview dialog's text, the Sync page's parts and summary, and `v_steam_writes`'s rows show. Ticking
  the log's row and adding it back works. 617670 ends as Task 5 found it.
- [ ] **Step 3:** README: part 1's pull requests in the table, any deferred minors, and the stage marked done.
  `just check`, `just docs`, the size check; push, open PR C, review, fix, merge. Report every ruling and
  deferred minor to the owner; delete the ledger and, once merged, the worktree.

## Verification

- Each PR: `just check` green (every hook and the suite at ≥ 90% branch coverage), `just docs` with no
  warnings, CI green on Ubuntu, Windows and macOS.
- End to end (Tasks 10 and 13): on a scratch copy, each of the six actions on 617670 shows its preview,
  changes Steam only after yes, shows in `v_steam_writes` with its `before`, and the next `export v_wishlist`
  / `v_followed` / `v_ignored` matches Steam. 617670's state at the end equals Task 5's start.
