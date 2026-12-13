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

| Part | Stage                                                                                  | Pull request |
| ---: | -------------------------------------------------------------------------------------- | ------------ |
|    1 | Browsing: the server and the grid, header filters and the column chooser, the app page | #63–#65      |
|    2 | Organizing apps from rows, in bulk on a selection or a search                          | #66–#67      |
|    3 | Syncs from the browser with progress, and syncing chosen apps on demand                |              |
|    4 | Sign-in, keys and profiles in the browser                                              |              |
|    5 | Charts                                                                                 |              |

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

**Milestone 2, part 5 (pull requests #56–#59)**

Milestone 3's part 3 touches the sync and `itad`, and owns this list.

- `test_common.py`'s module docstring and `Context.today`'s docstring predate the `zone` field.
- `voucher` is among `_DEAL`'s used fields though nothing stores it: a deal that needs a voucher,
  should one ever come by default, passes unreported.
- No archive-level test pins that two currencies keep the previous row, or that two appids naming
  one game each get a row; both hold by construction.
- The two-currencies error says "two" for three or more; the usage docs say "store" where the
  columns say "shop".
- A failing prices endpoint never stops the host: each lookup that succeeds resets the failure
  streak, so an outage adds about 270 s of backoff per batch, as it does in IGDB's step. A
  step-level stop after a few failed batches in a row would cover both.
- `profile show` says "IsThereAnyDeal: unknown" with the reason when the setting is off and the
  credential store fails.
- No sync-level test pins that a failed `itad` batch is reported and the next batch still
  archives.
- `check_key` posts an empty list (HTTP 400, "didn't answer") if the lookup ever names no game
  for app 620.
- A repeated item id in a prices or historical-low answer silently replaces the first.
- `igdb keep` sends the client ID in a header without refusing a non-ASCII one, as `itad keep`
  now refuses its key (pre-existing).
- IsThereAnyDeal answers HTTP 400 "Unknown Country" for `XK` and `ZZ`; AD, LI and TV answer 200
  (probed 2026-12-12). Nobody has checked whether Steam uses `XK` (Kosovo) as a country: if it
  does, every `itad` batch fails for a profile whose home country is `XK`.

**Milestone 3, part 1 (pull requests #63–#65)**

- Chrome asks for `/favicon.ico`, which answers 404: one console error on a first load.
- The time limit can be overshot by one long step: `randomblob(30000000)` ran 2.4 s under a 0.2 s
  limit. Capping `SQLITE_LIMIT_LENGTH` inside `guarded` would bound it.
- `reports()` is built twice per grid page; the escape test has no `pragma_table_info` case.
- `v_owned`'s `genres` holds bare ids (22, 30, 33, 34, 5) for some apps, which the genres
  dropdown lists beside the names: the report's genre join lacks a description for them.
- `_NUMBER`'s `\d` takes Unicode digits (٣, ５), which reach SQLite as names: "no such column"
  instead of "takes a number". `re.ASCII` fixes it.
- On Windows, a grid page reading `settings.json` while a save replaces it can fail the replace
  (access denied, 500); nothing is synced to disk before the replace.
- `list_values` hitting SQLite's error or the time limit, and a save over a broken settings file,
  have no test.
- An app's own row can show twice on its page: 48 apps on the owner's copy have
  `parent_appid = appid`, and 78 `app_related` rows name their own app. A parent's page shows each
  child's whole `app` row (333 children for the largest).
- The download's temporary file is closed only on the three refusals it expects; any other error
  (pyarrow or xlsxwriter on a user's table) leaves it to the garbage collector.
- `check_extra` runs twice per download; the header's address ends in `?t=None` when
  `assets_last_modified` is NULL.

**Milestone 3, part 2 (pull requests #66–#67)**

- Organizing shows nothing while it runs, and Apply stays enabled: a second click lands while the
  first holds the write lock and can get the busy answer, which blames another program. Writing
  the whole catalog took under a second on the owner's copy (224,725 apps, 2026-12-13), so it
  rarely shows.
- A double click on Up or Down sends two requests and moves the status two places: no form
  disables its button while its request runs.
- The commands' advice reaches the browser: removing from a list when none exists says "create one
  with steam-manager lists create", and removing a status apps have without a target (a stale
  count, or a crafted request) says "move them with --to <status>".
- A stale success message stays beside a new error on the app page: `forms.js` clears `#message`
  only on load.
- `#message` and `#error` start hidden and are unhidden with their text: some screen readers
  don't announce a live region that enters the tree already holding it.
- The Statuses and lists page's SteamID opens the `v_games` grid, where the grid's and the app
  page's open `/`.
- No test pins: the organize route re-raising an `OperationalError` other than busy; escaping on
  the app page's Organize section; `up="false"`; `statuses/remove` with an unknown `to`.
- `.sets h2` and `.sets li` repeat `.app h2` and `.app .organize div` in `app.css`, and
  `organize.html` would be easier to find as `statuses_and_lists.html`.

## The owner's to-dos

- Add the `RENOVATE_TOKEN` secret and check that the Renovate app can access the repository
  (CONTRIBUTING.md lists the maintainer setup).
- Optionally: a ruleset on `main` requiring the checks, and Dependabot security updates off.
