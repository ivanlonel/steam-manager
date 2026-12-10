# Milestones 1 and 2: where they stand

Milestone 1 is done; v0.1.0 is its release. Milestone 2 began with its interview with the owner
on 2026-12-01, which set its parts below.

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

| Part | Stage                                                                                             | Pull request |
| ---: | ------------------------------------------------------------------------------------------------- | ------------ |
|    1 | Sign-in (QR code, pasted token) and the signed-in account data                                    | #31–#34      |
|   1b | Pay down the deferred minors and the owed items                                                   | #35–#41      |
|   1c | Keep a QR sign-in alive: take the refresh token Steam renews                                      | #42          |
|    2 | Sign-in by username, password and Steam Guard (the sign-in, the minors, then the first run's fix) | #46–#47, #49 |
|    3 | Tracking status and custom lists (the tables, reports and sync, then the commands and import)     | #50–#51      |
|    4 | IGDB's time-to-beat (the storage, the fetch, then part 2's minors and Steam's new fields)         | #53–#55      |
|    5 | IsThereAnyDeal's prices                                                                           |              |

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
spike comes first, with the Twitch app notion-videogames uses. Its plan is
`2026-12-09-m2-part4-igdb-time-to-beat.md`.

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
- IsThereAnyDeal's prices at other stores and historical lows (the user's own key): the owner's
  choice of 2026-11-30.
- Part 4's live check on a copy of the real profile (its plan's *Verification*): the owner keeps
  the Twitch app with `igdb keep`, then `sync igdb` on the copy asks the catalog, `export v_games` shows plausible figures beside HowLongToBeat's, and a second `sync igdb` asks nothing.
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

**Milestone 2, part 3 (pull request #51)**

- `lists add` says "2 apps was in it already"; more than one needs "were". `report_unknown`
  (`cli/common.py`) says "the next sync fetches them: 5803660" for one app.
- `lists import`'s question counts memberships as apps: one app joining two lists reads as 2.
- `cli/tracking.py`'s `_NONE` is unused, `"(not fetched yet)"` is written in both command
  modules, and neither constant is `Final`.
- `appid_from`: an argument over 4,300 digits gets Python's integer-limit message, `\d` takes
  non-ASCII digits in a URL, and a URL's `user:password@` stays in the error.
- `refusing` catches every `ValueError`: a loader bug met while a command loads recreated Steam
  tables prints as an error line, not a traceback.
- Imported status and list names aren't checked for control characters, and an export writes a
  name, or any app's name, that begins with `=`, `+`, `-` or `@` as it is, which a spreadsheet
  reads as a formula.
- No test pins `Context.today()` as the local date rather than UTC's: the tests' clock is noon
  UTC.

**Milestone 2, part 4 (pull requests #53–#55)**

- The loader takes `external_games`' rows as the answer's builder matched them, without checking
  each `uid` against the appid.
- The committed plan, and this file's paragraph of 2026-12-09, name a local path and a sibling
  project; the spike read the credentials from this repository's `.env` instead.
- No archive-level test pins that a newer `igdb_app` answer naming no game deletes the app's
  row, and `test_igdb.py`'s unknown-appid docstring claims more than it checks.
- App tokens are never revoked (`POST https://id.twitch.tv/oauth2/revoke` would): each sync with
  a stale app, and each `igdb keep`, mints one, and a Twitch app shared with another tool can
  deactivate that tool's token past 25.
- Rows of `external_games` or `game_time_to_beats` that match no appid asked are dropped
  without a report: were IGDB to send `uid` as a number, every app would archive as unknown
  for 30 days.
- One appid with 500 rows fails its whole batch of 250, on every sync.
- No test pins `profile remove` keeping the profile when forgetting the Twitch app fails after
  the sign-out.
- Part 2's fixes are pinned loosely: the password-length test refuses twice the limit, so a limit
  one byte off passes; no test pins that EResult 5 on a code keeps "Steam refused the code"; and
  the no-confirmation test checks that nothing was revoked with no earlier sign-in kept.
- `sync igdb` with a damaged entry says "the profile has no Twitch app for IGDB, and the Twitch
  app kept for … is damaged", which contradicts itself; a hand-edited entry with empty strings
  reads as a Twitch app.

## The owner's to-dos

- Add the `RENOVATE_TOKEN` secret and check that the Renovate app can access the repository
  (CONTRIBUTING.md lists the maintainer setup).
- Optionally: a ruleset on `main` requiring the checks, and Dependabot security updates off.
