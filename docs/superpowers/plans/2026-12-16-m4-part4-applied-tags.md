# Applied Tags (milestone 4, part 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** apply a tag to apps on Steam, withdraw it, report a tag as wrong and take the report back, from the command line
and the browser, and see every tag steam-manager knows you applied.

**Architecture:** four more `WriteAction`s of the existing write run: preview, fetch, log, send, fetch again. Steam has no
usable list of the tags an account applied, so the "list" is read app by app from each store page, by a new sync step that
takes chosen apps. Three pull requests: **A** the deferred minors, **B** reading, writing and the commands, **C** the browser.

**Tech stack:** nothing new. **Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Steam writes
(milestone 4)*. Roadmap: `docs/superpowers/plans/README.md`.

## Context

"Continue" resumes after milestone 4, part 3 (#97 to #99), all merged. Part 4 is the milestone's last and had no plan. `main`
is clean at 02a494a, level with `origin/main`; no pull request is open, and no sync or web server runs.

**What I found (2026-12-16; signed in, read-only, no tag changed):**

- **Writing:** the store's script sends `POST store.steampowered.com/tagdata/tagapp` with `appid`, `sessionid`, `tag` (the name) and
  `tagid` when known. `withdraw=1` takes back either an applied tag or a report; `reporttype=2` reports. One app and one tag a
  request. The answer is JSON with `tagid` and `name`. Not tried live.
- **Reading one app:** its signed-in store page calls `InitAppTagModal(appid, [the app's tags], [your tags], …)`. The page opened
  with our sign-in: 231 KB in 1.6 s.
- **Reading them all isn't possible.** `help.steampowered.com/en/accountdata/AppUserTagVotes` redirects to the login page with our
  sign-in, and a signed-in browser ends up on the support home page.
- `tagdata/myfrequenttags` and the store's tag page say which tags an account uses, not on which apps. Neither is known to count
  reports.
- `sync(steps=…, apps=…, force=True)` in `sync.py` already asks a step about chosen apps alone, so the run's fetches can reuse it.

**Your decisions (2026-12-16):**

- The part does all four: clean up tags you applied, tag in bulk from a filter, change one app, and report wrong tags.
- Any tag name may be applied, but one Steam doesn't list is refused unless you say so (`--create`).

**Builder's calls** (written into the spec as they land):

- **No import.** With no page to read them from, "clean up" means the tags steam-manager has read: those it
  applied, and those on any app you sync. The docs say that tags on other apps stay unknown until that app is synced.
- **A new step, `applied-tags`**, signed in only. In an ordinary sync it reads again only apps known to have a tag of yours (older
  than 7 days) or changed by a write since their page was read, so it costs nothing while you have none. A sync of chosen
  apps reads each one's page, which adds a request per app.
- **The preview needs no earlier fetch.** It says how many apps' tags were never read; the run reads every page before it sends,
  then sends only what changes. An app whose page can't be read is reported and left out; the others go on.
- **One state per app and tag:** none, applied or reported. Applying a reported tag replaces the report, and the other way
  round; the preview says so, and the log's `before` keeps which it was.
- **Reports** go only to apps the database shows with that tag, as the store's page offers them.
- **Tags are public votes:** every preview that applies or reports says so.
- **The commands take apps, the browser takes filters**, as for the other writes. One tag a run, so rows of different tags are
  withdrawn a tag at a time.
- **Minors:** all sixteen of part 3's are fixed in pull request A, as the milestone has no part 5.

## Pull request A: the minors (`m4-part4-minors`)

### Task 1: Start the stage

- [ ] **Step 1:** `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/m4-part4 -b m4-part4-minors main`, then
  `uv sync --locked` there.
- [ ] **Step 2:** Copy this plan to `docs/superpowers/plans/2026-12-16-m4-part4-applied-tags.md`. Put the decisions in the roadmap, and
  the findings, decisions and builder's calls in the spec's *Steam writes* section. Add **Applied tag** and **Reported tag** to
  `GLOSSARY.md`, beside **Tag**.
- [ ] **Step 3:** Commit `docs(plans): plan milestone 4, part 4` and `docs(spec): record the applied tags' decisions`.

### Task 2: Category minors

**Files:** `writes.py`, `actions/writes.py`, `steam/writes.py`, `transport.py`, `cli/writes.py`, `web/app.py`, `web/syncs.py`, the app and
*Statuses and lists* templates, and their tests. Each is seen failing first.

- [ ] A match's failure lines name their half; the sign-in and `--yes` errors call it `category match`.
- [ ] A failed creating request says that Steam may have created the category all the same.
- [ ] `"category": null`, or one without `categoryid`, raises `WriteRefusedError`, so its rows are settled.
- [ ] `_plan_sorting` never creates for a take-out, and `POST …/steam` refuses `out` without `match`.
- [ ] The reason for an app Steam passed over leaves out "too many categories" for a take-out.
- [ ] `Transport.post` takes `retry: bool = True`; `sort_in_category` passes `False` for a name instead of setting `transport.retries`. The
  docstring and the spec's table name that exception.
- [ ] After its closing fetch, a category write counts the apps the category doesn't show as asked, as `_misplaced` does for ranks.
- [ ] Stopping a rename or a notification change says to look at the store's page, not at `v_steam_writes`.
- [ ] A category whose name is blank or holds a control character gets no buttons.
- [ ] Tests only: `test_a_match_sends_and_logs_both_halves` checks the other half; the pages with markup and quotes in a name, two
  categories of one name, the 404 of both category routes, and a category change before any sync.
- [ ] Commits: `fix: say what became of each half of a match`, `fix(steam): settle a category answer without its id`,
  `fix(web): refuse category requests no page sends`.

### Task 3: Sign-in and key minors

**Files:** `web/signin.py`, `web/profile.py`, `web/static/signin.js`, and their tests.

- [ ] Each poll answers with the waiting QR code's current version, so every tab redraws a renewed one.
- [ ] A Cancel that finds its sign-in already kept by another tab's poll answers `signed-in`.
- [ ] `igdb/keep` and `itad/keep` look the profile up again while they hold it, as `_checked` does; a removed one answers 404 and keeps
  nothing.
- [ ] Commit `fix(web): keep every tab of a sign-in up to date`. Delete the sixteen minors from the roadmap. `just check`, `just docs`,
  pull request, review, merge.

## Pull request B: reading, writing and the commands (`m4-part4-cli`, from the merged `main`)

### Task 4: The live checks

A throwaway script in the scratchpad, on the package's `Transport` and `actions.sync.access`. It sends **one existing tag that Zup! S
(617670) already shows, by `tagid` and name**, never a new name. It prints ids, statuses, field names and times, no token.

- [ ] **Step 1:** Read the page. **Stop and ask** if your list there isn't empty.
- [ ] **Step 2:** Apply the tag; read back at once, after 3 s and after 30 s. Apply it again. See whether `myfrequenttags` now lists it.
- [ ] **Step 3:** Withdraw it, read back, withdraw it again.
- [ ] **Step 4:** Report the same tag, read back, take the report back, read back.
- [ ] **Step 5:** Apply the tag to an appid Steam doesn't have: what does a refusal look like?
- [ ] **Step 6:** Read, changing nothing, an age-gated app's page and a delisted app's page. Read 20 pages at the 1 s interval and time them.
- [ ] **Step 7:** Zup! S must end with no tag and no report of yours. Otherwise withdraw, and tell the owner if that fails.
- [ ] **Step 8:** Write the answers into the spec's endpoint table. Commit `docs(spec): record the tag writes' live answers`.

| If the checks find                                  | Then                                                              |
| --------------------------------------------------- | ----------------------------------------------------------------- |
| A repeat, or an unknown app, is refused its own way | Its reason joins `ABOUT_ONE_APP`                                  |
| The page shows a change only after some seconds     | The closing fetch waits that long; over a minute, stop and ask    |
| The age gate hides the list                         | Send the cookies the store's own age form sets, or report the app |
| Steam throttles the 20 pages                        | A longer interval for that step alone                             |
| `withdraw` doesn't take a report back               | Stop and ask: reporting would then leave the part                 |

### Task 5: Read an app's tags

**Files:** `answers.py`, `profiles.py` (`MAX_AGES`), `steam/account.py`, `steam/models/account.py`, `db/schema/account.py`, `loader/account.py`,
`loader/__init__.py`, `sync.py`, `actions/sync.py` (`_PER_APP`, `_SIGNED_IN`), `tests/steam_manager/_steam.py`, and their tests.

**Produces:**

```python
Kind.APPLIED_TAGS = "applied_tags"  # keyed by appid; body {"user_tags": [...]}
Step.APPLIED_TAGS = "applied-tags"


async def applied_tags(
    transport: Transport, steamid: int, token: str, appid: int, *, language: str
) -> Answer: ...  # RequestFailedError, not retried, when the page has no tags to read


class AppliedTag(SteamBase):  # "applied_tag", keyed by (appid, tagid)
    appid: Mapped[int]
    tagid: Mapped[int]
    name: Mapped[str | None]  # Steam's, as the tag may be in no lookup
    vote: Mapped[str]  # "applied" or "reported"
```

- [ ] **Step 1:** Failing tests for the source, on a small page written by hand: both lists read with `json.JSONDecoder().raw_decode`, a `]` or
  `"` inside a tag's name, a page signed out (a failure, retried), a page without the call, a redirect.
- [ ] **Step 2:** Failing test: the archived body holds the tags alone, and no token or account name the page also carries.
- [ ] **Step 3:** Failing tests for the loader: a vote per row, a reported one, an app whose last tag went, an undeclared field counted.
- [ ] **Step 4:** Failing tests for the step: nothing asked while no app has a tag; a stale app; an app written after its page was read;
  chosen apps all asked; left out when signed out; one unreadable page doesn't stop the rest.
- [ ] **Step 5:** Implement. `FakeSteam` keeps each app's votes, serves the page and answers `tagapp`.
- [ ] **Step 6:** Commit `feat(steam): read the tags applied to an app` and `feat: sync the tags applied to apps`.

### Task 6: The reports and the log

**Files:** `db/user_tables.py`, new `db/migrations/versions/v0005_steam_write_tag.py`, `db/reports/writes.py`, new `db/reports/applied_tags.py`,
`db/reports/games.py`, `browse/grid.py`, and their tests.

- [ ] Failing tests: an upgrade from `0004` keeps its rows; `v_steam_writes` has `tag` after `category`; `v_applied_tags` has a row per app and tag
  (`appid`, `name`, `tagid`, `tag`, `vote`); `v_games` has `applied_tags`, a JSON array of names without the reported ones.
- [ ] `SteamWrite.tag: Mapped[str | None]`, last in the table, by a plain `op.add_column`, as `v0004` does.
- [ ] Commit `feat(db): log the tag a Steam write names` and `feat: report the applied tags`.

### Task 7: Plan and send

**Files:** `steam/writes.py`, new `applied_tags.py` and its test, `writes.py`, and their tests.

**Produces:**

```python
# steam/writes.py
class TagVote(StrEnum):
    APPLIED = "applied"
    REPORTED = "reported"


async def vote_tag(
    transport: Transport,
    login: StoreLogin,
    appid: int,
    tag: str,
    *,
    tagid: int | None,
    vote: TagVote | None,
) -> int: ...  # the tagid Steam answers with; None withdraws


# applied_tags.py: reads only
class FoundTag(NamedTuple):
    tagid: int
    name: str


def find_tag(
    engine: Engine, name: str
) -> FoundTag | None: ...  # the lookups, then applied_tag; exact, else as _seen


# writes.py
WriteAction.TAG_ADD = "tag add"
WriteAction.TAG_REMOVE = "tag remove"
WriteAction.TAG_REPORT = "tag report"
WriteAction.TAG_UNREPORT = "tag unreport"
Write.tag: str = ""  # create, already there, covers a new name too
WritePlan.tagid: int | None
WritePlan.unread: int  # apps whose page was never read
WritePlan.without_tag: list[int]  # apps a report leaves out
```

- [ ] **Step 1:** Failing tests for the request: the exact fields of the four changes, with and without `tagid`; a refusal; an answer about another
  `tagid`; the module's secrets property extended to it.
- [ ] **Step 2:** Failing tests for the plan: every state against every action; a never-read app counted as changing and as unread; an unknown
  name refused, with `--create` named for `tag add` alone; another case of a known name; a report of a tag the app doesn't show.
- [ ] **Step 3:** Failing tests for the run:
  - It reads only the given apps' pages, sends what still changes, and reads only the changed apps' pages again.
  - An app whose page wasn't read in this run (its archive stamp didn't move) isn't sent; the others are; the code is 1.
  - The log has `tag`, and `before` is `{"vote": "reported"}` when applying replaces a report.
  - A run cut off before its closing fetch is read again by the next sync.
  - An app that doesn't show the vote after the closing fetch is counted, as Task 2's category check is.
- [ ] **Step 4:** Implement. `_fetch` takes `apps`, and `_held` gets a branch for the step. The "about N minutes" line counts three requests an app,
  at Task 4's measured speed.
- [ ] **Step 5:** Commit `feat: apply, withdraw and report tags as Steam writes`.

The preview:

```text
Apply the tag Puzzle to 3 apps:
  620 Portal 2
  400 Portal, which you reported it on
  617670 Zup! S
At the last sync, 1 app already had it from you.
2 of them were never read: the run reads each app's store page first, and sends only what changes.
A tag is a public vote: Steam counts it in the tags everyone sees on the app.
Go ahead? [y/N]
```

For a new name: `Steam lists no tag called Puzle: this may add it for everyone to see.`

### Task 8: The commands, docs and pull request B

**Files:** `cli/writes.py`, `tests/steam_manager/cli/test_writes.py`, `docs/usage/steam-writes.md`, the spec, `CHANGELOG.md`.

```text
steam-manager tag add NAME APP... [--create] [--yes]
steam-manager tag remove NAME APP... [--yes]
steam-manager tag report NAME APP... [--yes]
steam-manager tag unreport NAME APP... [--yes]
```

- [ ] **Step 1:** Failing tests: each previews, sends on yes and nothing on no; needs `--yes` without a terminal; an unknown name exits 1; a
  change that changes nothing exits 0.
- [ ] **Step 2:** Implement over the existing `_write`.
- [ ] **Step 3:** Docs: a *Tags* section (public votes, what is known and what isn't, reports, undoing), the new step, `v_applied_tags`.
- [ ] **Step 4:** On a scratch copy of the real profile, with `db path` checked first: preview `tag add` for three apps and answer no.
- [ ] **Step 5:** Commit `feat(cli): apply, withdraw and report tags`. `just check`, `just docs`, the diff's size, pull request, review, merge.

## Pull request C: the browser (`m4-part4-web`, from the merged `main`)

### Task 9: The grid and the app page

**Files:** `web/app.py`, `web/templates/{grid,app}.html`, `web/static/app.js`, `browse/app_page.py`, and their tests.

- **Grid, *Steam* menu:** four more changes: *Apply a tag*, *Withdraw a tag*, *Report a tag*, *Take back a report*. They use the *Name* box, which then
  offers the known tags instead of the categories. On `v_applied_tags`, filtering one tag and withdrawing it cleans it up.

- **`POST /p/<steamid>/steam`** takes `tag`; the preview's `create` goes back with `apply`, as a category's does.

- **App page, *Steam* section:** *Tags you applied*, each with *Withdraw*; *Tags you reported*, each with *Take back*; a box to apply one; and a box to
  report one of the app's tags. `not read yet` before its page was ever read, with both boxes still there.

- [ ] **Step 1:** Failing tests: each change's preview and what `apply` sends though the database changed in between; ticked rows and a filter; an
  empty name; a new name's warning; 409 during a run; the app page unread, with tags, with a report, and with markup in a tag's name.

- [ ] **Step 2:** Implement, then commit `feat(web): apply, withdraw and report tags`.

### Task 10: Browser check, docs and the end of the stage

- [ ] **Step 1:** Through Playwright, in Chrome with its page memory on and in Firefox, against the tests' fake Steam: each menu change, the *Name* box's
  offers after Back and reload, the app page's buttons, a clean-up from `v_applied_tags`, dark mode.
- [ ] **Step 2:** `docs/usage/web.md`, the spec's web section, `CHANGELOG.md`, the roadmap's table. `just check`, `just docs`, pull request, review,
  merge.
- [ ] **Step 3:** Close the stage and the milestone: report every ruling and deferred minor; delete the ledger and the worktree; ask
  whether to release v0.4.0.

## Review focus

| Input or failure                       | What a user expects                                 | Pinned in     |
| -------------------------------------- | --------------------------------------------------- | ------------- |
| One delisted app among many            | The others are tagged, and that one is named        | Tasks 5 and 7 |
| A typo in a tag's name                 | Refused, never a new public tag                     | Tasks 7 to 9  |
| Applying a tag they had reported       | The preview says that the report goes               | Task 7        |
| A run stopped halfway                  | The log lists what was sent; the next sync reads it | Task 7        |
| A profile whose language isn't English | The tag found by its name there, and sent by its id | Task 7        |

## What approving this covers

- Pushing the three branches, opening their pull requests, and merging each by rebase once CI is green and one fresh Opus
  review's Critical and Important findings are fixed. (Sourcery's budget is spent until January.)
- **Live writes to your Steam account**, only in Task 4 and only on Zup! S: one tag it already shows, applied and withdrawn, then
  reported and the report taken back. Each is a public vote for the seconds it lasts.
- **Not covered:** applying a new tag name, or tagging any other app. A new name is proven only against the fake Steam until you
  use one.

**Needed from you:** start no sync or write, on either machine, during Task 4.

## Verification

- Every new or changed test is seen failing first. `just check` and `just docs` pass, and CI is green on the three systems.
- After Task 4, Zup! S shows no tag and no report of yours.
- The `tag add` preview on a copy of the real profile, and the whole browser path in both browsers against the fake Steam.
- **Your first tag:** `steam-manager tag add "Puzzle" 620`, then check the app's store page and `v_applied_tags`.
