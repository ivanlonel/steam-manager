# Milestones 1 to 3: where they stand

Milestone 1 is done; v0.1.0 is its release. Milestone 2 began with its interview with the owner
on 2026-12-01, which set its parts below; it is done, and v0.2.0 is its release. Milestone 3, the
web interface, began with its interview with the owner on 2026-12-12, which set its parts below.

Read this first when resuming. The spec (`../specs/2026-11-14-steam-manager-design.md`) is
normative; each stage's plan sits next to this file.

## Milestone 1

| Part | Stage                                                                                          | Pull request |
| ---: | ---------------------------------------------------------------------------------------------- | ------------ |
|    1 | Scaffold, gates and automation                                                                 | #2–#6        |
|    2 | HTTP transport                                                                                 | #7           |
|    3 | Steam endpoints and payload models                                                             | #8           |
|    4 | Raw archive                                                                                    | #9           |
|    5 | Database schema, part 1                                                                        | #10          |
|    6 | Database schema, part 2                                                                        | #12          |
|    7 | Reports (`v_*` views)                                                                          | #13          |
|    8 | Loader (three pull requests: the new fields, store items into rows, then choosing and writing) | #17–#19      |
|    9 | Profiles and the sync, then the fields its live runs found                                     | #20–#21      |
|   10 | CLI and exports (three pull requests: the open and profiles, sync, export)                     | #22–#24      |
|   11 | Kaggle import (two pull requests: the fetch-time guard, then the import)                       | #25–#26      |
|   12 | Augmented Steam in place of HowLongToBeat, which forbids automated access                      | #27          |
|  12b | Augmented Steam within its server's hourly limit                                               | #28          |
|   13 | Usage docs, then the v0.1.0 release                                                            | #29          |

## Milestone 2

The owner's order (2026-12-01):

| Part | Stage                                                                                               | Pull request |
| ---: | --------------------------------------------------------------------------------------------------- | ------------ |
|    1 | Sign-in (QR code, pasted token) and the signed-in account data                                      | #31–#34      |
|   1b | Pay down the deferred minors and the owed items                                                     | #35–#41      |
|   1c | Keep a QR sign-in alive: take the refresh token Steam renews                                        | #42          |
|    2 | Sign-in by username, password and Steam Guard (the sign-in, the minors, then the first run's fix)   | #46–#47, #49 |
|    3 | Tracking status and custom lists (the tables, reports and sync, then the commands and import)       | #50–#51      |
|    4 | IGDB's time-to-beat (the storage, the fetch, then part 2's minors and Steam's new fields)           | #53–#55      |
|    5 | IsThereAnyDeal's prices (parts 3 and 4's minors, the storage, the fetch, then the live check's fix) | #56–#59      |

The owner's decisions of 2026-12-01: this order, and Augmented Steam asks every account app,
private ones included, once the library and ignored apps join them; profiles that already opted
in get the wider set, and the docs and CHANGELOG say so.

The owner's decision of 2026-12-02, on ArchiSteamFarm's example: part 1c starts with a spike.
The renewal sent `renewal_type` `None` (0), so a QR sign-in died after about seven months
however often it synced. With `Allow` (1, `ETokenRenewalType` on xpaw), Steam may answer with a
new refresh token. The spike of 2026-12-04 found that a sign-in just made gets none, so every sync
asks and Steam decides when. The stage then keeps that token in the
credential store during the sync, and `signout` ends whichever token is current. Its plan is
`2026-12-04-m2-part1c-signin-renewal.md`.

The owner's decision of 2026-12-02: part 1b follows part 1's last pull request and triages every
deferred minor, and every owed item no later stage owns. The bugs a user can hit are fixed, the
one-liners go in one pull request, the obsolete ones are deleted, and repository settings move
to the owner's to-dos. The rule in step 2 below keeps the lists from growing back.

The owner's decisions of 2026-12-06, for part 2: a live spike comes first, as in part 1c, and the
option is `signin --password`. Of part 1b's deferred minors, `app.dlc_packageid` stays, and
`app_dlc_dependency` joins the sync's references. Its plan is
`2026-12-06-m2-part2-password-signin.md`. The spike of 2026-12-06 found that plain form fields
begin a password sign-in, that the right Steam Guard code gets EResult 29, and that the refresh
token renews as a QR sign-in's does.

The owner's decisions of 2026-12-08, for part 3: commands, plus a CSV import that replaces
after saying what changes and asking; no importer for the notebook's `list_entry`; the tracking
status, its date and the custom lists in `v_games`, the account reports and a new `v_tracked`;
apps named by appid or store URL, one no sync knows accepted and fetched by the next; a status
apps have removed only by moving them with `--to`; custom lists that exist on their own. Its
plan is `2026-12-08-m2-part3-tracking-and-lists.md`.

The owner's decisions of 2026-12-09, for part 4: the Twitch app's client ID and secret live in
the system's credential store, one entry per profile, kept by a new command that reads the
secret unseen; keeping them is the opt-in, and forgetting them turns IGDB off. The reports show
IGDB's three times in minutes, the number of submissions behind them, and the matched IGDB
game's id and name. A sync asks about every catalog app, not only the account apps. A live
spike comes first, with a Twitch app the owner already had. Its plan is
`2026-12-09-m2-part4-igdb-time-to-beat.md`.

The owner's decisions of 2026-12-11, for part 5: the IsThereAnyDeal key lives in the system's
credential store, one entry per profile, and a new setting, `itad`, turns the step on; a sync
asks only with both. A sync asks about the account apps. Beside Steam's own price, the reports
show the best price now at any store (its store, price, regular price, cut and link), the
historical low with its store and date, and the 1-year and 3-month lows, in the home country's
currency. A live spike comes first, with a key the owner registers. Part 5 also pays down every
deferred minor of parts 3 and 4, since milestone 2 has no part 6. Its plan is
`2026-12-11-m2-part5-itad-prices.md`.

## Milestone 3

The owner's order (2026-12-12):

| Part | Stage                                                                                  | Pull request          |
| ---: | -------------------------------------------------------------------------------------- | --------------------- |
|    1 | Browsing: the server and the grid, header filters and the column chooser, the app page | #63–#65               |
|    2 | Organizing apps from rows, in bulk on a selection or a search                          | #66–#67               |
|    3 | Syncs from the browser with progress, and syncing chosen apps on demand                | #70–#73               |
|    4 | Sign-in, keys and profiles in the browser                                              | #74–#75, #81–#82, #85 |
|    5 | Charts                                                                                 |                       |

The owner's decisions of 2026-12-12: the browser is for browsing and filtering the reports,
organizing apps, running syncs, sign-in, keys and profiles, charts, and syncing chosen apps on
demand (one app, a list's apps, or a search's results). It answers this computer only
(`127.0.0.1`, no password). For part 1: the grid is Tabulator, vendored; its filter is a SQL
condition, as DBeaver's, which a filter under each header adds to with AND, and an ORDER BY box
which a header click moves its column to the front of; each grid opens with default columns, and a
chooser's choice is kept in the profile; the grid browses the tables too; an app's page shows
everything the database holds about it, images from Steam's servers included; Download exports what
the grid shows; the web interface is an extra, `web`. Its plan is
`2026-12-12-m3-part1-web-browse.md`.

The owner's decisions of 2026-12-13, for part 2: rows are ticked in a column of their own, a range
by shift-click, and changing the page clears the ticks; a separate choice acts on every row the
filter keeps. A status or list the browser names that doesn't exist yet is created on the way, while
the commands still refuse it. An app's page organizes its app, and a page of its own adds, renames,
reorders and removes the statuses and lists. Acting on the rows the filter keeps says how many apps
it changes and asks first; ticked rows change at once. Its plan is
`2026-12-13-m3-part2-web-organize.md`.

The owner's decisions of 2026-12-13, for part 3: syncing chosen apps (one app, ticked rows, or every
row a filter keeps) asks every source the profile uses about them, IGDB included, which then learns
which apps were chosen; it fetches them again whatever their age, a search still saying how many
apps first and asking; it fetches only the chosen apps, not the apps they point at. The browser
starts a sync, with its steps and options, and the full catalog fetch, not an import. Its plan is
`2026-12-13-m3-part3-web-sync.md`.

The owner's decisions of 2026-12-14, for part 4: the browser signs a profile in by all three ways
(the QR code, the account name and password with Steam Guard, a pasted token) and out; it keeps and
forgets both the Twitch app and the IsThereAnyDeal key, each checked by its service first, and turns
the `itad` setting on and off; it adds a profile, served at once, edits a profile's settings
(countries, language, the opt-ins, the maximum ages), and removes one, asking first; and `web`
starts with no profile, offering to add the first. Its plan is
`2026-12-14-m3-part4-web-profiles.md`.

The owner's decisions of 2026-12-14, for part 5: every report and table can be charted, from a page
that draws the rows its filter keeps, with no fixed dashboard; the kinds are a bar chart, a
histogram, a line over dates and a scatter chart; a chart lives in its address alone, saved charts
waiting for milestone 6's saved filters and rankings; and part 5 pays down all of part 4's deferred
minors, since milestone 3 has no part 6. Its plan is `2026-12-14-m3-part5-web-charts.md`.

## How a stage runs

1. Plan it with `superpowers:writing-plans`, in plan mode. Questions only the owner can answer
   go to the owner before the plan; the owner approves the plan.
1. From part 1b on, the plan fixes or deletes every deferred minor and owed item in the code the
   stage touches. A deferred minor still listed two stages after the stage that deferred it is
   promoted to a fix in the next plan or deleted: the lists below are a queue, not an archive.
1. Execute it inline with `superpowers:executing-plans` and test-driven development. The
   skill's scripts run in Git Bash and keep the ledger (`.superpowers/sdd/<plan>/progress.md`,
   git-ignored); every deviation goes in it as a `Ruling:` line. `task-done` records a task from
   its test run alone, so confirm the commit landed first: the hooks often reject a first
   commit (ruff format, pylint's limits).
1. Open one pull request (never a draft), then dispatch one fresh reviewer on the most capable
   model.
1. Regrade the findings by what a user would get. Fix the Critical and Important ones in one
   pass, each seen failing first; ledger the Minor ones as deferred.
1. Merge by rebase on green CI. Report every ruling, with its cost if wrong, and every deferred
   minor to the owner; carry the deferred ones and the items owed to later stages into the
   lists below. Delete the ledger.

## Owed to later stages

Decisions and checks a review or a ruling left to the stage that owns them. The spec already
records the loader's decisions, where every new field went, and how a Kaggle import is dated.

**Open, for whoever next touches the transport, the archive or the loads**

- `Archive.close()` can't release the connection of a live `answers()` stream, and the archive
  reopens after it: for the stage that first keeps an archive open across requests.

**Milestone 2**

- Nobody here has seen Steam replace a refresh token yet. In the last two months of the owner's
  sign-in (if it dates from part 1, it ends about 2027-07-01), see whether a sync moved the date
  `profile show` gives, and correct the spec and `docs/usage/signin.md` either way.
- The first migration that alters a user table: SQLite refuses to rename a table while any view
  names a missing one, the user's own views included, so it runs its batch operations with
  `PRAGMA legacy_alter_table = ON`, as CONTRIBUTING says; the open writes the reports' views
  again. A release that retires a report drops its view by name.
- `wishlist_item_category` will reference a Steam table that gets recreated; a table moving
  from Steam data to user data.
- Check `docs/usage/tracking.md`'s Excel advice (*Data, From Text/CSV*, UTF-8): nobody has tried
  it in Excel, and the machine the owner works on has none.

## Deferred minors

Polish the reviews found and the owner chose not to fix yet, by the stage that found them.
Milestone 3, part 3 fixed or dropped those of milestone 2, part 5 and milestone 3, parts 1 and 2;
part 4's first two pull requests fixed part 3's.

**Milestone 3, part 4**

The syncs and the command line:

- `Runs._run` starts its state at `ended`, so an `except` handler that raises (a broken
  `__str__`) leaves the run ended with no summary; its `BaseException` branch logs nothing.
- `_waiting`'s `:raise PermissionError:` line still says "after `REPLACE_SECONDS`"; off Windows it
  raises at once.
- The spec's progress paragraph says an open that loads nothing shows no part; it means one that
  skips the load (a sync's open of an up-to-date archive still shows `opening: done`).
- A sync of chosen apps skips `_genres`, so a chosen app's own unnamed genre waits for the next
  whole sync; limiting the holders to the chosen apps would name it and still ask no other app.
- CLAUDE.md's lazy-import example says `organizing` in `cli/common.py` returns `open_profile(...)`
  because of a lazy `contextlib` import; that import moved to `actions/context.py`.
- `cli/common.py`'s lazy import of `steam_manager.sync.showing` is moot: its plain import of
  `cli.output` loads `steam_manager.sync` already.
- No test fails if `stderr_progress` drops `_environ=context.environ`.
- `Context`'s docstring still says the commands alone, and `actions/__init__`'s calls summaries an
  action. `add_profile`'s `:param settings:` reads as a precondition that the SteamID is the
  account's; its callers pass a stand-in it replaces.

The web interface:

- A settings save racing a removal can put the removed profile back in `served` (the save reads
  outside `saving` and writes `served` unconditionally): the removal could hold `saving` too.
- An open that fails after `add_profile` made the folder leaves a profile neither served nor
  listed, a bare 500, and a retry says it exists: delete the new folder on failure.
- `Runs._last` is never cleared, so a removed and re-added account's Sync page shows the old run.
- A removal answers only `{"go": "/"}`: with one profile left, `/` opens its grid and says
  nothing, where the command prints `Removed <folder>.`
- `WebProfile.open` lists no `:raise:` for `open_database`'s `DatabaseError` and
  `RuntimeError`, which an addition can now meet.
- A refused key, or a refused pasted token, stays in its password box: `forms.js` reloads only on
  success.
- `request.js`'s `Array.isArray(body.detail)` branch read FastAPI's 422 and is dead.
- The sign-in's `_settle` reads, then writes, under its lock, but beginnings, tokens and
  sign-outs write without it: a beginning in that microsecond window is undone.
- A sync started while a sign-out runs can renew and keep a token the sign-out then forgets,
  leaving it working at Steam; a sync started while a removal runs meets the same race.
- `signin.js`: a QR beginning after a refused code leaves the code form beside the QR code; the
  password paths show nothing while they poll; nothing cancels a sign-in but a reload, and an open
  tab polls every 5 seconds as long as Steam renews the code.
- The page doesn't say that beginning a QR sign-in ended the sign-in the profile had.

The tests:

- The actions and web tests import `GABEN`, `Auth`, `fake_context` and others from
  `tests.steam_manager.cli.conftest`: move them to a shared helper module.
- No test sends a malformed `igdb/keep` or `itad/keep` body to pin the 400 without its input; no
  route test has a code offered with an approval, or an empty password.
- `tests/steam_manager/actions/test_signin.py`'s docstring still says "ending a profile's sign-in".
- `just check` shows two `ResourceWarning`s for unclosed SQLite connections. A run that collects
  garbage after each test finds none, so their source is unknown; an earlier trace named
  `test_web_dates_changes_by_the_local_date`, which sends requests after the command closed its
  engines.

## The owner's to-dos

- Add the `RENOVATE_TOKEN` secret and check that the Renovate app can access the repository
  (CONTRIBUTING.md lists the maintainer setup).
- Optionally: a ruleset on `main` requiring the checks, and Dependabot security updates off.
