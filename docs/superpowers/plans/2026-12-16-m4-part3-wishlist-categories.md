# Wishlist Categories (milestone 4, part 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** put wishlist apps in Steam's wishlist categories and take them out, make a category hold exactly what a filter
keeps, rename a category, and turn its notifications on or off, from the command line and the browser.

**Architecture:** putting in and taking out are two more `WriteAction`s of the existing write run: preview, fetch, log,
send, fetch again. They go 256 apps to a request. A match is those two writes, one after the other. Renaming and
notifications change a category, not apps, so they are one request each, outside the write log. Three pull requests:
**A** the deferred minors, **B** the command line, **C** the browser.

**Tech stack:** nothing new. **Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Steam writes
(milestone 4)*. Roadmap: `docs/superpowers/plans/README.md`.

## Context

"Continue" resumes after milestone 4, part 2 (#94, #95) and the CI fix (#96), all merged. Part 3 is next on the roadmap and
had no plan. `main` is clean at 52f6e6b, level with `origin/main`; no pull request is open, and no sync or web server runs.

**What I found (2026-12-16; Steam's side comes from its published protobufs and store scripts, none of it tried live):**

- `SetWishlistItemCategoryBulk` takes `appids`, a `categoryid` or a `category_name` (which creates it), and `remove`. It answers
  with the category, `appids_updated` and `appids_failed`. The store's page sends 256 apps at a time, and names the category
  by its id from the second request on.
- `RenameWishlistCategory` takes `categoryid` and `name`. `SetWishlistCategoryNotifications` takes a list of `categoryid` and
  `notification_opt_in`.
- **Steam has no way to delete a category.** Its page hides one that holds no apps. It allows 16 categories per app.
- Your wishlist (this machine's copy, synced 2026-12-13) has categories that hold apps and some that hold none. All
  notifications are off.
- A gap in today's sync: it refetches the list of categories only when that list is old, even when it refetches the
  wishlist. After a cut-off run that created a category, the next sync would drop that category's apps.

**Your decisions (2026-12-16):**

- Besides putting in and taking out, one action makes a category hold exactly the rows a filter keeps. You give the filter
  each time; the profile keeps none.
- Categories can be renamed, and their notifications turned on or off.
- The live checks create no category. They put Zup! S in one of your empty categories, *the empty one* below, and take it out, rename that category to
  "steam-manager test" and back, and turn the notifications of one that holds apps, *the full one* below, on, off, then on again, **and leave them on**.

**Builder's calls** (written into the spec as they land):

- **Creating:** a name no category has creates one. Because it can never be deleted, the command refuses an unknown name
  without `--create`. The browser creates it, and its preview says so and that Steam can't delete it. Names match whatever
  their case, and a known category always goes to Steam by its id, never by name.
- **Apps off the wishlist** can't be in a category. The preview counts them and leaves them out; nothing is added to the
  wishlist on the way.
- **A match** previews both halves. The run gets the apps previewed, not the filter, so an app you never saw isn't changed.
  It takes a filter only, never ticked rows, which are one page at most.
- **The log** gets a `category` column and a row per app put in or taken out; a match logs both kinds. The opposite command
  undoes either. A rename or a notification change names no app, so it isn't logged; its preview shows the old value.
- **Commands:** `wishlist category add|remove|match|rename|notify`. `match` takes `--where`, SQL over `v_wishlist`, as `wishlist rank`
  takes `--by`.
- **Categories stay Steam data**, refetched after each write. So the roadmap's owed item about `wishlist_item_category` moving
  to user data is deleted.
- **Minors:** part 1's four are due now by the roadmap's rule, and part 2's eight sit in code this stage touches. All twelve
  are fixed in pull request A.

## Pull request A: the minors (`m4-part3-minors`)

### Task 1: Start the stage

- [ ] **Step 1:** `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/m4-part3 -b m4-part3-minors main`, then
  `uv sync --locked` there.
- [ ] **Step 2:** Copy this plan to `docs/superpowers/plans/2026-12-16-m4-part3-wishlist-categories.md`. In the roadmap, add today's
  decisions, and delete the `wishlist_item_category` owed item. Put the decisions and builder's calls in the spec's
  *Steam writes* section.
- [ ] **Step 3:** Commit `docs(plans): plan milestone 4, part 3` and `docs(spec): record the wishlist categories' decisions`.

### Task 2: Sign-in minors

**Files:** `web/signin.py`, `web/static/signin.js`, `tests/steam_manager/web/test_signin.py`. Each is seen failing first.

- [ ] **Cancel comes too late:** `cancel` answers `{"dropped": false}` when no sign-in waited any more, and the page then reloads, so
  it shows whether the profile is signed in.
- [ ] **Cancel while one begins:** `qr` and `password` put a marker in `_pending` before they ask Steam, and replace it through
  `_settle`. If Cancel took the marker out, nothing is left waiting and the answer is `cancelled`.
- [ ] **Profile removed meanwhile:** `_checked` looks the profile up again once it holds it, so a removed one answers 404 and keeps
  no token.
- [ ] **Two tabs:** a poll refused because another change holds the profile, while no run goes on, answers `waiting`, so the tab
  keeps its QR code and asks again.
- [ ] Commit `fix(web): settle the sign-in's races`.

### Task 3: Ranking minors

**Files:** `ranking.py`, `writes.py`, `actions/writes.py`, `browse/grid.py`, `web/app.py`, `docs/usage/steam-writes.md`, and their tests.

- [ ] `sorted_appids` cuts SQLite's "should this be a string literal in single-quotes?" hint off its error.
- [ ] `RankPlan.lines` says that the ranks are as of the last sync.
- [ ] `last_ranking` never takes one that Steam itself refused (`failed: EResult …`), whatever rank the wishlist shows.
- [ ] `keep_ranking` turns an `OSError` into a `SettingsError` saying `can't save …` and why. That ends the command's traceback and the
  page's bare 500.
- [ ] The Ranking page keeps its ranking inside the run it starts (under `saving`), so a refused start keeps nothing.
- [ ] The web app gets one exception handler for `SettingsError`, so a broken `settings.json` shows its reason on the Ranking page and
  the grids.
- [ ] A removal's preview and the log's `before` gain the app's true `rank`, from `rank_order`, beside Steam's `priority`.
  `WishlistItem.priority`'s docstring and the usage page say which is which.
- [ ] The usage page says to write `--keep=` in Windows PowerShell 5.1.
- [ ] Commits: `fix: tell a ranking's rank, age and refusals right` and `fix(web): say why the settings can't be read or saved`.
- [ ] Delete the twelve minors from the roadmap. `just check`, `just docs`, pull request, review, merge.

## Pull request B: the command line (`m4-part3-cli`, from the merged `main`)

### Task 4: The live checks

A throwaway script in the scratchpad, using the package's `Transport` and `actions.sync.access`. It sends categories **by id
only**: a name Steam didn't match would create a category for good. It prints ids, statuses and times, no token.

- [ ] **Step 1:** Save the wishlist, the categories and every membership to `steam-wishlist-categories-2026-12-16.json` in the owner's
  home folder. **Stop and ask** if 617670 is already on the wishlist, the empty one isn't empty, or either category's
  name isn't found exactly once.
- [ ] **Step 2:** Add 617670 to the wishlist. Put it in the empty one; read back at once, after 3 s and after 30 s. Put it in
  again (a repeat). Take it out, read back, take it out again.
- [ ] **Step 3:** Rename the empty one to "steam-manager test", read back, rename it back, read back.
- [ ] **Step 4:** The full one's notifications on, read back; off, read back; on, read back. Leave them on.
- [ ] **Step 5:** Take 617670 off the wishlist, then try to put it in the category: what does Steam answer for an app off the
  wishlist? If that puts it back on, remove it again.
- [ ] **Step 6:** Compare everything with the saved file. The only difference allowed is the full one's notifications. If there is
  another, put it back and tell the owner.
- [ ] **Step 7:** Write the answers into the spec's endpoint table. Commit `docs(spec): record the category writes' live answers`.

| If the checks find                                               | Then                                                               |
| ---------------------------------------------------------------- | ------------------------------------------------------------------ |
| A repeat counts as failed                                        | It joins `ABOUT_ONE_APP` as `already in it` or `already out of it` |
| Memberships not shown within a minute, or the name won't go back | Stop and ask                                                       |

### Task 5: The requests, and the sync's gap

**Files:** `steam/writes.py`, `sync.py`, `tests/steam_manager/_steam.py`, `tests/steam_manager/steam/test_writes.py`, `test_sync.py`.

**Produces:**

```python
CATEGORY_BATCH: Final = 256


class Sorted(NamedTuple):
    categoryid: int
    failed: frozenset[int]


async def sort_in_category(
    transport: Transport, token: str, appids: Sequence[int], category: int | str, *, remove: bool
) -> Sorted: ...
async def rename_category(
    transport: Transport, token: str, categoryid: int, name: str
) -> None: ...
async def notify_category(
    transport: Transport, token: str, categoryid: int, *, on: bool
) -> None: ...
```

- [ ] **Step 1:** Failing tests with Task 4's recorded answers: each request's exact fields, an id and a name, a refusal raising
  `WriteRefusedError` (whose message then names the category), and the module's secrets property extended to all three.
- [ ] **Step 2:** Implement them over `call`, as `_write_wishlist` is. `FakeSteam` keeps categories and memberships, and answers the three
  methods and both reads from them.
- [ ] **Step 3:** Failing test `test_a_sync_fetches_the_categories_with_the_wishlist`; then `wishlist` in `sync.py` asks the list of categories
  whenever it fetches the wishlist.
- [ ] **Step 4:** Commit `feat(steam): sort apps into wishlist categories` and `fix: fetch the categories with the wishlist`.

### Task 6: The log's category

**Files:** `db/user_tables.py`, new `db/migrations/versions/v0004_steam_write_category.py`, `db/reports/writes.py`, `browse/grid.py`,
`sync.py` (`_WRITES`), and their tests.

- [ ] Failing tests as part 2's Task 4 had them: an upgrade from `0003` keeps its rows; `v_steam_writes` has `category` after `rank`; a sync
  after a cut-off category write fetches the wishlist.
- [ ] `SteamWrite.category: Mapped[str | None]`, last in the table, by a plain `op.add_column`. `category add` and `category remove` join
  `_WRITES[Kind.WISHLIST]`.
- [ ] Commit `feat(db): log the category a Steam write names`.

### Task 7: Plan and send

**Files:** new `wishlist_categories.py` and its test; `writes.py`, `actions/writes.py`, and their tests.

**Produces:**

```python
# wishlist_categories.py: reads only
class Category(NamedTuple):
    categoryid: int
    name: str | None
    apps: int
    notifies: bool


def categories(engine: Engine) -> list[Category]: ...  # UserDataError when no sync fetched them
def find_category(
    engine: Engine, name: str
) -> Category | None: ...  # exact, else whatever the case
def categories_of(engine: Engine, appid: int) -> list[str]: ...


# writes.py
WriteAction.CATEGORY_ADD = "category add"
WriteAction.CATEGORY_REMOVE = "category remove"
Write.category: str = ""
WritePlan.off_wishlist: list[int]


# actions/writes.py
def match_category(
    engine: Engine, category: str, appids: Iterable[int]
) -> list[WritePlan]: ...  # in, then out; empty ones dropped
async def run_write(
    context, folder, writes: Sequence[tuple[Write, Sequence[int]]], *, progress
) -> SyncOutcome: ...
async def run_category_change(
    context, folder, change: CategoryChange, *, progress
) -> SyncOutcome: ...
```

- [ ] **Step 1:** Failing tests for the plan: apps in place already, apps off the wishlist, a new name, another case of a known name;
  a match's two halves, one half empty, and nothing to change.
- [ ] **Step 2:** Failing tests for the run:
  - 300 apps go in two requests, and the second names the id the first one answered with.
  - Apps in `appids_failed` are logged `failed: …` and the batch's others `done`. They don't count towards the ten refusals.
  - A run cut off leaves its batch `unanswered`. A category gone from Steam since the preview changes nothing.
  - A match logs both kinds, and its exit code is 0 only when both halves are complete.
  - A rename and a notification change send one request, then fetch the wishlist; a refusal exits 1.
- [ ] **Step 3:** Implement. `_send` returns the apps Steam failed, and `_change` settles the two groups apart. The batch size comes from
  the action: every app for a ranking, 256 for a category, else 1. `WriteReport` keeps the id Steam answered with. The
  "about N minutes" line shows only for writes of one app a request.
- [ ] **Step 4:** Commit `feat: sort the wishlist into categories as a Steam write` and `feat: rename a wishlist category`.

The preview of a match:

```text
Put 2 apps in Co-op:
  620 Portal 2
  400 Portal
1 app isn't on the wishlist, so no category can hold it.
Take 1 app out of Co-op:
  440 Team Fortress 2
Go ahead? [y/N]
```

For a new one: `It creates the category Co-op, which Steam can rename but not delete.`

### Task 8: The commands, docs and pull request B

**Files:** `cli/writes.py`, `tests/steam_manager/cli/test_writes.py`, `docs/usage/steam-writes.md`, the spec, `CHANGELOG.md`.

```text
steam-manager wishlist category add NAME APP... [--create] [--yes]
steam-manager wishlist category remove NAME APP... [--yes]
steam-manager wishlist category match NAME --where SQL [--create] [--yes]
steam-manager wishlist category rename NAME NEW [--yes]
steam-manager wishlist category notify NAME on|off [--yes]
```

- [ ] **Step 1:** Failing tests: each previews, then sends on yes and nothing on no; without a terminal it needs `--yes`; an unknown name exits
  1 and names `--create` where that helps; a bad `--where` exits 1 with SQLite's reason; renaming to a name another category has,
  or to a blank one, is refused before Steam is asked; a change that changes nothing says so and exits 0.
- [ ] **Step 2:** Implement with `filtered_appids` (`browse/grid.py`), `clean_name` (`organize/common.py`) and the existing `_send`.
- [ ] **Step 3:** Docs: a *Wishlist categories* section (no delete, 16 per app, a match, its undo) and the log's `category` column.
- [ ] **Step 4:** On a scratch copy of the real profile, with `db path` checked first: preview a `match` for a category that holds apps, answer no,
  and compare its counts with the apps there now. Nothing is sent.
- [ ] **Step 5:** Commit `feat(cli): sort the wishlist into categories`. `just check`, `just docs`, the diff's size, pull request, review, merge.

## Pull request C: the browser (`m4-part3-web`, from the merged `main`)

### Task 9: The grid, the app page and the categories

**Files:** `web/app.py`, `web/templates/{grid,app,statuses_and_lists}.html`, `web/static/{app,request}.js`, and `test_app.py`.

- **Grid, *Steam* menu:** three more changes: *Put in a wishlist category*, *Take out of a wishlist category* and *Match a wishlist
  category to the filter*. A *Name* box, with the known categories to choose from, is enabled only for them. Matching with
  *Ticked rows* chosen says `a match takes every row the filter keeps`.

- **`POST /p/<steamid>/steam`** takes `category`, and `match` for the third. Its preview answers `appids` and `out`; the page sends both back
  with `apply`, never the filter.

- **App page, *Steam* section:** an app on the wishlist shows its categories, each with *Take out*, and a box to put it in another.

- ***Statuses and lists* page:** a *Wishlist categories* section with each category's count, *Rename*, and *Turn notifications on* or *off*,
  through `POST …/categories/rename` and `…/categories/notify`. Each asks first, then opens the Sync page. Before any signed-in
  sync it says `not fetched yet`.

- [ ] **Step 1:** Failing tests: each change's preview and what the `apply` sends, though the database changed in between; a match with only
  one half; a match refused for ticked rows; an empty name; a new name's warning; 409 during a run; the app page on and off the
  wishlist; the section's forms and its `not fetched yet`.

- [ ] **Step 2:** Implement, then commit `feat(web): sort the wishlist into categories` and `feat(web): rename a wishlist category`.

### Task 10: Browser check, docs and pull request C

- [ ] **Step 1:** In Chrome through Playwright, against the tests' fake Steam: each menu change, a match that creates a category, the app
  page's buttons, a rename, the notifications, Back after a run, and dark mode. Also Task 2's Cancel and two-tab fixes.
- [ ] **Step 2:** `docs/usage/web.md`, the spec's web section, `CHANGELOG.md`, the roadmap's table. `just check`, `just docs`, pull request, review,
  merge.
- [ ] **Step 3:** Close the stage: report every ruling and deferred minor; delete the ledger and the worktree. Offer to delete the saved
  categories file.

## What approving this covers

- Pushing the three branches, opening their pull requests, and merging each by rebase once CI is green and one fresh Opus
  review's Critical and Important findings are fixed. (Sourcery's budget is spent until January.)
- **Live writes to your Steam account**, only in Task 4 and only those you listed: Zup! S, the rename and back, and the full one's
  notifications, left on.
- **Not covered:** creating a category, or changing which apps your categories hold. Creating is proven only against the fake
  Steam until you create one.

**Needed from you:** start no sync, on either machine, and don't edit the wishlist on Steam during Task 4.

## Verification

- Every new or changed test is seen failing first. `just check` and `just docs` pass, and CI is green on the three systems.
- After Task 4, the wishlist, categories and memberships equal the saved file, apart from the full one's notifications.
- The `match` preview on a copy of the real profile, and the whole browser path in Chrome against the fake Steam.
- **Your first match:** `steam-manager wishlist category match "Co-op" --where "…"`, then check the category on the store's
  page.
