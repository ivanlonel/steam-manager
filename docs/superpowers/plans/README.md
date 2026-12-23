# Milestones 1 to 4 and presets: where they stand

Milestone 1 is done; v0.1.0 is its release. Milestone 2 began with its interview with the owner
on 2026-12-01, which set its parts below; it is done, and v0.2.0 is its release. Milestone 3, the
web interface, began with its interview with the owner on 2026-12-12, which set its parts below;
it is done, and v0.3.0 is its release. Milestone 4, Steam writes, began with its interview with
the owner on 2026-12-14, which set its parts below; it is done. Presets followed, ahead of
milestone 5; they are done, and v0.4.0 is the release of both. Cloud copies of the tracking
statuses and custom lists come next, still ahead of milestone 5 (the owner, 2026-12-18); their
interview with the owner on 2026-12-18 set their parts below. The sign-in part of milestone 5 comes
before their last part (the owner, 2026-12-23). The rest of milestone 5 begins with its own interview
with the owner.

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
|    5 | Charts                                                                                 | #87–#88               |
|    6 | The owner's follow-ups: names in two reports, page sizes, a wider `v_games`            | #90                   |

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

The owner's decisions of 2026-12-15, for part 6, which follows the v0.3.0 release: `v_achievement_status`
and `v_wishlist_category_size` name their apps and categories; the pager offers 100 rows by default, and
500, 1000, 2500, 5000, 10000 and All besides; `v_games` shows every column the database holds once
per app, the short texts but not the BBCode ones, and lists each app's tags by weight, genres, store
categories, content descriptors and languages; a page carries only the columns the grid shows; and a
header filter's `<>` stays as it is, the web guide saying that it leaves out blank values. Its plan
is `2026-12-15-m3-part6-grid-and-games-columns.md`.

## Milestone 4

The owner's order (2026-12-15):

| Part | Stage                                                                                                   | Pull request |
| ---: | ------------------------------------------------------------------------------------------------------- | ------------ |
|    1 | Add to and remove from the wishlist, follow and ignore: the minors, then the commands, then the browser | #91–#93      |
|    2 | Rank the wishlist: the command line, then the browser                                                   | #94–#95      |
|    3 | Sort the wishlist into Steam's wishlist categories: the minors, then the commands, then the browser     | #97–#99      |
|    4 | The tags the user applies to apps: the minors, the reading, then the commands, then the browser         | #101–#104    |

The owner's decisions of 2026-12-14 and 2026-12-15, for the milestone: it ranks the wishlist, prunes in
bulk what a filter finds (off the wishlist, unfollowed or ignored), sorts wishlist items into Steam's
wishlist categories, edits one app without opening the store, and manages the tags the user applies to
apps on their store pages, which are new to its scope. Both the commands and the browser write, as
both organize. A write is a run, like a sync: it fetches the list it touches, sends paced requests with
progress and Stop, logs each app, then fetches the list again. The profile keeps a write log: when, what,
the app, the outcome, and what Steam held before.

For part 1: the live spike uses Zup! S (appid 617670), and part 1 pays down every deferred minor of
milestone 3, parts 5 and 6. Its plan is `2026-12-15-m4-part1-steam-writes.md`.

For part 2: the wishlist report's columns sort it, a preview shows the new ranks, and the whole order then
goes to Steam. Kept ranges, such as `1-20` and `101-150`, leave the apps at those ranks where they are,
and the rest fill the other ranks in the sort's order. The profile keeps one ranking, the sort and its
ranges, so ranking again after a sync is one action, still previewed.

The owner's decisions of 2026-12-16, for part 2: the browser gets a Ranking page of its own, with every
app's new and current rank; both the command line and that page undo the last ranking, from the write log;
the log keeps a row per app a ranking sends, with its old and new rank; and the live checks touch only the
bottom ranks, so the first real ranking is the owner's. Its plan is
`2026-12-16-m4-part2-rank-wishlist.md`.

The owner's decisions of 2026-12-16, for part 3: besides putting apps in a category and taking them out, one
action makes a category hold exactly the rows a filter keeps, the filter given each time; categories are renamed,
and their notifications turned on or off; and the live checks create no category, since Steam can't delete one.
Part 3 also pays down every deferred minor of parts 1 and 2. Its plan is
`2026-12-16-m4-part3-wishlist-categories.md`.

The owner's decisions of 2026-12-16, for part 4: it applies tags and withdraws them, in bulk from a filter and on one
app, cleans up those applied before, and reports wrong tags; a tag name Steam doesn't list is refused unless the user
says to create it; and the live checks use one tag that Zup! S already shows, so the first new name is the owner's.
Part 4 also pays down every deferred minor of part 3, since milestone 4 has no part 5. Its plan is
`2026-12-16-m4-part4-applied-tags.md`.

## Presets

The owner's order (2026-12-17):

| Part | Stage                                                                                                            | Pull request |
| ---: | ---------------------------------------------------------------------------------------------------------------- | ------------ |
|    1 | `v_games` lists every account app and holds every fact of the account's lists, then four of milestone 4's minors | #105         |
|    2 | Presets, and the commands that take one                                                                          | #106         |
|    3 | Presets in the browser: grids, charts and rankings                                                               | #107         |
|    4 | Built-in presets in place of `v_owned`, `v_ignored`, `v_followed` and `v_tracked`                                | #108         |
|    5 | The v0.4.0 release                                                                                               |              |

The owner's decisions of 2026-12-17: a grid's preset holds its filter, its sort and its columns, opens from a menu on the
grid, and changes only on *Save*; grids, charts and rankings are saved separately; `export`, `wishlist rank` and `wishlist category match` take a preset; built-in presets can't be changed, only saved under another name; and v0.4.0 waits for
presets and for the fewer reports. The owner also expects to sync the tracking statuses and custom lists with other services
later, such as IGDB lists or Notion databases, which now come next, ahead of milestone 5 (the spec's *Later milestones*). Its plan is
`2026-12-17-presets-and-fewer-views.md`.

## Cloud copies

The owner's order (2026-12-18):

| Part | Stage                                                                         | Pull request |
| ---: | ----------------------------------------------------------------------------- | ------------ |
|    1 | The live spike on Notion and Google Sheets, then the deferred minors          | #111         |
|    2 | The engine, the export record and the `cloud` commands, with Notion's adapter | #113–#115    |
|    3 | Google Sheets' adapter, with its service account                              | #117–#119    |
|    4 | Cloud copies in the browser                                                   |              |

The owner's decisions of 2026-12-18, which the spec's *Cloud copies* gives in full: a cloud copy is
a Notion database or a sheet of a Google spreadsheet, each behind an adapter so that Airtable or
Microsoft 365 could follow; IGDB's lists, the game-tracking sites and the ultimate-notion library are
out. Each copy is driven by a preset of `v_games`, and a profile can keep several. What the sources
give only goes out; only tracking statuses and custom list membership come back. Nothing is automatic
and nothing is a step of `sync`: the user exports, after a preview of what it adds, changes, removes
and overwrites, and imports, after a preview too. An import applies only what changed in the cloud
since the last export, whose record the profile keeps, or replaces steam-manager's statuses and lists
for the copy's apps when there is no record. A row added in the cloud brings its app in with its status
and lists, one with neither being skipped; a row deleted there clears nothing. Cloud copies are
databases and sheets steam-manager creates, never ones another tool made. Columns the user adds in the cloud are left alone, and a managed one
renamed or retyped stops the run. Google Sheets is reached with a service account, and its lists are
text joined by a comma and a space, so that a user can lay a dropdown with chips over them. Part 1 pays down
milestone 4, part 4's deferred minors, now two stages old, and those of presets in the code the stage
touches.

The owner's decision of 2026-12-18, after the live spike: steam-manager sets the dropdown of a sheet's
custom lists itself, with multiple selections in the chip style, as it sets the status column's. The
spike of 2026-12-18 found that the rest of the design holds, and five things the spec now says: Sheets'
API sets that dropdown (`allowMultipleSelections`); Notion takes two names that differ only in case for
one, so an export refuses them; `cryptography` is in `uv.lock` only on Linux, so part 3 declares it; an
entry of Windows' credential store holds 1,280 characters, so the key takes two; and Notion allows an
integration 180 requests a minute. Its plan is `2026-12-18-cloud-part1-spike-and-minors.md`.

The owner's answers of 2026-12-20, for part 3: `cloud add --sheets` goes by the sheet the link opens,
taking a copy's sheet or else the spreadsheet; a Sheets copy holds at most 10,000 apps, as a Notion one
does; and Sheets shows no images. Part 3 drew the `Adapter` protocol from the two adapters, made the
engine write in batches (changes, then removals from the last row up, then additions), and knows a
Sheets row by its place and a checksum of its app (ADR 0006). Its plan is
`2026-12-20-cloud-part3-sheets.md`; part 4, the browser, comes after the Steam client sign-in below.

## Steam client sign-in

The owner's order (2026-12-23), ahead of part 4 of the cloud copies:

| Part | Stage                                                                              | Pull request |
| ---: | ---------------------------------------------------------------------------------- | ------------ |
|    A | The connection to Steam's client servers, which nothing uses yet                   | #125         |
|    B | The sign-in over it, the machine ID and the kept access token, the old sign-in out | #126, #127   |
|    C | The live check, only when the owner says go, then the release                      |              |

The owner's decisions of 2026-12-23: a profile signs in as a Steam client, as ArchiSteamFarm does, no
longer as the mobile app; an old sign-in is never used again, and the commands say to run `signin`; the
live check is one sign-in on one machine, reads first, then at most one signed-in sync a day for a week,
with no other tool signing the account in, then one wishlist change and its undo; no release before it
passes; and part 4 of the cloud copies can go ahead meanwhile, as it needs nothing from Steam. Licenses,
PICS and library collections stay in milestone 5. Its plan is `2026-12-23-steam-client-signin.md`. The
same day, before the live check, the owner had each logon hold every field ArchiSteamFarm's does: #126
left out the account's name, the cell ID and three more, and named the account in the logon's header,
which ArchiSteamFarm doesn't.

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

- Nobody here has seen Steam replace a refresh token yet. In the last two months of the sign-in the
  Steam client sign-in's live check makes, see whether a sync moved the date `profile show` gives,
  and correct the spec and `docs/usage/signin.md` either way.
- The first migration that alters a user table: SQLite refuses to rename a table while any view
  names a missing one, the user's own views included, so it runs its batch operations with
  `PRAGMA legacy_alter_table = ON`, as CONTRIBUTING says; the open writes the reports' views
  again. A release that retires a report drops its view by name.
- Check `docs/usage/tracking.md`'s Excel advice (*Data, From Text/CSV*, UTF-8): nobody has tried
  it in Excel, and the machine the owner works on has none.

## Deferred minors

Polish the reviews found and the owner chose not to fix yet, by the stage that found them.

### Steam client sign-in, part B

- `Forgot an earlier version's sign-in, which Steam still accepts: …` is also said of one that expired,
  was removed at Steam or can't be read. "which Steam may still accept" would always be true.
- `Steam refused the logon (EResult 84)` gives a sync's reader no next step, where a sign-in refused with
  the same result says to try again later.
- `access_token`'s docstring says that a sign-in never renewed ends after about seven months. That was the
  mobile app's; how long a client's lasts, the live check shows.
- A removal that forgets an earlier version's sign-in and then fails, as at a locked credential store, doesn't
  say what that leaves at Steam, and the next try finds nothing to name.
- In the browser, that line is lost too when the first sign-in fails and `web` restarts before the next.
  Saying it beside the QR code, as the command does, would lose nothing and remember nothing.
- On Linux 5.4 and 5.10, a logon gives Steam's number for any 5.x kernel, where Steam has one for each and
  SteamKit sends it.

### Cloud copies, part 3

PR A (#117):

- `Notion.settle` keys names alike before replacing a comma, so `("A, B", "A; B")` settles to two
  `"A; B"` (in a request body only: a name with a comma is refused before sending).
- A copy removed while its export runs still ends with "Export again to send the rest.", though
  exporting again fails: the copy is gone.
- `exporting.py` reads any `IntegrityError` around `record_apps` as the copy's removal; checking that
  `read_record(...)` is `None` first, and raising otherwise, would make it exact.
- The import's skipped rows (through `_held_app`), and apps whose `app` row has no name, still read
  "(no name)" where the export says "(not fetched yet)".
- `test_an_import_records_the_clouds_spelling` pins the record, not its effect: an assertion on the
  next export's edits would pin that it names none.

PR B (#118):

- "Ten in a row" counting requests, and the progress totalling `plan.writes` with batches past 1, are
  pinned by no test: every refusal test runs on Notion's batch of 1, and every run is quiet.
- The import's name-only column check (`_check_columns` with `typed=False`) is untested; PR C's tests
  cover `add_copy`'s.
- The protocol doesn't say which errors fail a request's rows (`RefusedError`, `RequestFailedError`)
  and which stop the run, nor that `Held.rows` comes in the copy's order, top to bottom, which
  removals from the last row up need.
- The spec's part 2 calls state part 3's order of writes in a line wrapped at 117 characters.
- `apply_export` never checks that `plan.cloud` is the adapter it writes through: a copy removed and
  added again on the other platform, by the same name, while the first terminal waits at
  "Go ahead?", would send Notion's keys to Sheets.
- `ExportPlan.creating`, `_shape_lines` and `lines()` still say "the database" and "the block limit"
  in their docstrings, and no test pins `set(ADAPTERS) == set(Platform)`.

PR C (#119):

- A managed column deleted between the preview and the run's reshape gives a `ValueError`
  traceback (`headers.index` in `Sheets.shape`), not the "renamed or deleted" error.
- Change batches past the first, and a change sent again after a lost answer, reuse where the
  first change found the rows, so a sort during the run can write a status at an old place (each
  removal reads again).
- The check that a new sheet's title is free is case-sensitive, and Google Sheets refuses a title
  that differs from another only in case (checked 2026-12-21): the export stops with Google's words
  instead of the advice.
- A lost answer to an export's first reshape leaves the next export refusing the columns
  steam-manager added itself, as columns of the user's named like those it adds.
- The advice for a deleted `<copy> lists` sheet ("remove the cloud copy and add it again") leads
  nowhere: adding by the copy's sheet fails at `find`, and by the spreadsheet at `create`. A copy's
  sheet the user renamed can't be added on another computer either.
- Four docstrings in `cloud/sheets.py` double the backticks inside a role (`:func:`, `:meth:`,
  `:class:`), which renders as literal text.
- `sheets_link`'s advice says "tab" where the guide says "sheet".

## The owner's to-dos

- Add the `RENOVATE_TOKEN` secret and check that the Renovate app can access the repository
  (CONTRIBUTING.md lists the maintainer setup).
- Optionally: a ruleset on `main` requiring the checks, and Dependabot security updates off.
