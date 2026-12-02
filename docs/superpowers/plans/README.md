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

| Part | Stage                                                          | Pull request |
| ---: | -------------------------------------------------------------- | ------------ |
|    1 | Sign-in (QR code, pasted token) and the signed-in account data | in progress  |
|   1b | Pay down the deferred minors and the owed items                |              |
|   1c | Keep a QR sign-in alive: take the refresh token Steam renews   |              |
|    2 | Sign-in by username, password and Steam Guard                  |              |
|    3 | Tracking status and custom lists                               |              |
|    4 | IGDB's time-to-beat                                            |              |
|    5 | IsThereAnyDeal's prices                                        |              |

The owner's decisions of 2026-12-01: this order, and Augmented Steam asks every account app,
private ones included, once the library and ignored apps join them; profiles that already opted
in get the wider set, and the docs and CHANGELOG say so.

The owner's decision of 2026-12-02, on ArchiSteamFarm's example: part 1c starts with a spike.
The renewal sends `renewal_type` `None` (0), so a QR sign-in dies after about seven months
however often it syncs. With `Allow` (1, `ETokenRenewalType` on xpaw), Steam may answer with a
new refresh token. The spike finds when it does. The stage then keeps that token in the
credential store during the sync, and `signout` ends whichever token is current.

The owner's decision of 2026-12-02: part 1b follows part 1's last pull request and triages every
deferred minor, and every owed item no later stage owns. The bugs a user can hit are fixed, the
one-liners go in one pull request, the obsolete ones are deleted, and repository settings move
to the owner's to-dos. The rule in step 2 below keeps the lists from growing back.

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

- A load ends with `PRAGMA foreign_key_check`, which scans every table: tens of seconds on a
  full catalog, after each country pass. Batched commits are the upgrade path if that hurts.
- Transport questions left open: a 200 with an error body in general, the `Date` header in
  `Retry-After`. POST and per-request headers arrive with milestone 2, part 1.
- Archive: two processes creating a new file at once can still fail one of them with "table
  already exists" (`BEGIN IMMEDIATE` before reading the version would serialize them); no
  delete API or cross-country key listing.
- A copied archive keeps its marker's id: a database that loaded one copy at N writes skips
  another copy that also reached N, such as two machines syncing copies of one file.
- A `Transport` refuses a host for the rest of its life after a streak, so one reused across
  runs (a web interface, a scheduled sync) never asks that host again; build a new one per run.
- Whoever filters `wishlist()` filters it as a subquery: `ROW_NUMBER` runs after `WHERE`.
- The live runs of 2026-11-28 reached games, demos, DLC, soundtracks, software, hardware, mods
  and a video, but no tool or playtest (SteamVR and Steam Audio come back as games): the first
  sync to reach one may meet fields nothing stores.
- `review_event`'s periods look like Steam's off-topic review activity (The Witcher 3 and
  Cyberpunk 2077 in March 2022, Paradox games from 2025-02-14): verify it before a report uses
  them, then say so in the spec.
- The full catalog's import reports `Mismatch included_offer.package_group: 8`: a short record's
  option sits in a group its page doesn't have. Find the eight and decide whether the group is
  stored.
- After an import, each `sync catalog` that changes a light entry describes its app again from
  all its answers, so its load can take about as long as the import's (some 20 minutes): the
  same as after `catalog fetch --full`, but worth a look if it hurts.

**Augmented Steam**

- No report shows `augmented_app` yet: `export augmented_app` reads the table. Add its figures
  to a report when the owner asks.
- A 200 of `{}` loads as a row with only `appid`, reports nothing, and is fresh for 14 days:
  every top-level field of `AugmentedAppAnswer` defaults to `None`. Making the five required
  would turn it into a malformed answer that keeps the previous row.
- The augmented bar shows nothing of why it stalls while it waits for the server's hour.
- `--augmented-all` sleeps whatever `Retry-After` says, so a 429 asking for a day stalls the
  paced sync without a word. A wait well over the server's hour could end the step instead.
- `ThrottledError` says "a 429", but a 5xx with a `Retry-After` over 300 s becomes one too, and
  the step waits it out like the hour.
- `test_the_step_resumes_when_the_hour_resets_during_the_sync` relies on the loads outlasting a
  few event-loop turns. An async `MockTransport` handler that holds `GetNumberOfCurrentPlayers`
  until the server has answered every app would make it deterministic.
- `augmented()` reads the fetch stamps twice, in `_stale` and for the order; and
  `SyncReport.waiting` says the next sync asks those apps first, but apps never asked go first.
- `_Load._augmented` repeats `_histograms`; share a helper if a third kind loads that way.
- `Transport._stopped` keeps each host's first `FailureStreakError`, its traceback included,
  for the transport's life; its count and reason would do.
- Offline, each host now runs its own streak of retries, about 45 minutes each, before it
  stops, so a sync with no network takes hours. A streak of connection errors with no answer
  could stop every host.

**Milestone 2**

- IGDB's time-to-beat (the user's own Twitch client ID and secret; free for non-commercial use)
  and IsThereAnyDeal's prices at other stores and historical lows (the user's own key): the
  owner's choice of 2026-11-30, since HowLongToBeat forbids automated access.
- The tracking status in `v_games` (never `on_notion`), with part 3.
- Alembic's baseline with the first table of the user's own data. A stale view blocks SQLite
  renaming the tables it reads, so a release that retires a report drops its view by name.
- `wishlist_item_category` will reference a Steam table that gets recreated; a table moving
  from Steam data to user data; a busy timeout once there are concurrent writers.

## Deferred minors

Polish the reviews found and the owner chose not to fix yet, by the stage that found them.

**Part 1, scaffold**

- No ruleset on `main` requiring the test, hooks and docs checks (a repository setting).
- `just test` re-splits quoted pytest arguments (`-k "a and b"`); needs `[positional-arguments]`
  recipes per OS.
- The justfile needs PowerShell 7 (`pwsh.exe`) on Windows, and CONTRIBUTING doesn't say so.
- `{{ justfile() }}` unquoted in the default recipe breaks on paths with spaces.
- `just clean` leaves `docs/api/generated/`.
- deptry (`always_run`) also runs on post-checkout, merge and rewrite; add
  `default_stages: [pre-commit, manual]`.
- CLAUDE.md says to build the docs "when docs changed"; a `src/` docstring change can fail the
  nitpicky build too.
- Test docstrings are declarative, against CLAUDE.md's "imperative for callables".
- pydoclint's `skip-checking-short-docstrings` defaults to true, so summary-only docstrings on
  functions with parameters pass.
- No `[tool.uv] required-environments` to make a missing wheel fail at lock time.
- Dependabot security updates run beside Renovate; their `uv.lock`-only pull requests fail the
  sync-with-uv hook (a repository setting).
- Release notes put most Renovate pull requests under Tooling, before Dependencies.
- The release workflow doesn't check that the tag's commit is on `main` or that CHANGELOG has
  the version; no release recipe or steps are documented.
- zizmor runs offline in CI (no `GH_TOKEN`), so the impostor-commit and known-vulnerable-actions
  audits are skipped.
- `update-dependencies.yml` has no concurrency group, so overlapping runs race to push.
- Part 1's committed plan still describes what its rulings reversed.
- CLAUDE.md's `git diff main...HEAD | wc -c` doesn't work in PowerShell.

**Part 2, transport**

- The transport relies on `make_client` for "no redirects"; a passed-in client that follows
  redirects bypasses pacing for the target host (fix: `send(request, follow_redirects=False)`).
- `endpoint_of` drops a non-default port and IPv6 brackets (fix: `url.netloc`).
- Commits 6c5b45b and 13ccdb5 misdescribe the notebooks' schedule and where the zone-less date
  branch landed (history only).
- The worst-case stall before a stop (about 2.75 h of timeouts, 4.2 h of `Retry-After` 300) is
  undocumented.
- `TIMEOUT_SECONDS` bounds each connect or read operation, not the attempt.
- Docstrings don't say a `Transport` is bound to one event loop, or that creating one changes
  two process-wide logger levels.
- The request is built once before the lock, so retries don't carry cookies earlier answers
  set.
- `setdefault(host, asyncio.Lock())` builds a throwaway lock on every call.
- `get`'s docstring doesn't warn that the returned `httpx.Response` still carries the full URL.

**Part 3, Steam endpoints**

- No test spells out the full data request; it compares `data_request` with
  `FULL_DATA_REQUEST` itself.
- A `Query` page past the total (the catalog shrinking mid-listing) is rejected for 270 s, then
  the listing fails.
- `models/offers.py` and `media.py` have no test module of their own.
- A vanity lookup that gets an HTML or rate-limit page reports `ProfileNotFoundError` instead
  of retrying.
- The missing-items warning gives a count, not the appids.
- `fetched_at` is taken when the consumer pulls an item, not when the answer arrived.
- A store item without `id`, or a non-dict item, raises `KeyError` or `ValidationError` naming
  no endpoint; the endpoint docstrings list no `:raise:` for transport errors.
- No recorded app is sold in the US but not in BR; 12170 stands for both the delisted and the
  success-15 cases.
- `unknown_fields` paths in a `RootModel` start with `root.`; the recorder keeps
  `GetAppReviews`' cursor; one test checks only the reason text; `Answer.body`'s docstring
  doesn't fit the client-built listing; `app_genres` sends no `cc`; three parameters are typed
  as concrete types; a `noqa: PLR2004` could be a `STEAMID64_DIGITS` constant.

**Part 4, raw archive**

- The Hypothesis property's `st.text()` never draws surrogates, so only the example test covers
  `surrogatepass`.
- The streaming test would pass if `answers()` read everything first; the batch test covers
  only pre-validation, not a row SQLite itself rejects.
- Opening trusts any SQLite file at `user_version` 0, and an older layout would be restamped
  when version 2 arrives.
- `close()` can't release a connection held by a live `answers()` stream kept past the `with`
  block; the archive reopens silently after `close()`.
- The WAL pragma's result isn't checked, and `journal_size_limit` is unset, so a long-lived
  reader lets the WAL grow.
- `datetime.min` or `max` at a non-UTC offset is stored but can't be read back; the error says
  "must be in UTC" though any zone is accepted; a double space in `CorruptAnswerError`'s message
  when the country is `""`.
- `:meth:Archive.answers` lacks backticks in `STREAM_ROWS`' docstring.

**Part 5, schema 1**

- The fingerprint's stability is tested within one process only; a CHECK built from a
  frozenset would vary with `PYTHONHASHSEED` (needs a two-subprocess test).
- `app_compatibility_test`'s key, WITHOUT ROWID and foreign key aren't pinned structurally.
- `test_foreign_keys_are_on_after_recreating` misses both app and tag, so its failure could
  come from either reference.
- `Flag` accepts any int-convertible value (`"1"`, `2`, `1.7`) instead of failing on non-bool.
- `open_database` doesn't check that WAL took effect (network shares keep the old journal
  mode).
- Two processes opening right after an upgrade can both drop and recreate (no `BEGIN IMMEDIATE` around the check and the drop).
- Part 5's plan counts tables off by one.

**Part 6, schema 2**

- `_notebook.py`'s docstrings are stale: `describe`'s summary omits checks and generated
  expressions, and `differences`' example uses the old line format.
- The spec says the store lists come with "every full entry"; a full entry can send them, not
  every one sends every list.

**Part 7, reports**

- `Store.listed` is the app alias `n`, while `Store.report`'s `listed` parameter and the locals
  in `wishlist.py` and `followed.py` are the list alias `w`; rename one.

**Part 8, loader**

- The README listed as owed items PR #17 settled, until this stage's last pull request.
- No test in PR #17 exercised `provides_engine_appid`; PR #18's hand-built entry does.
- `app_featured_creator`'s docstring says "creator home" where the code and spec say "creator
  page".
- Commit "declare and store three fields" stores two of them; the third is checked (a reword
  needed a force-push, which wasn't allowed).
- The media helpers report at fixed paths (`assets`, `screenshots`, `trailers`), ignoring a
  short record's path.
- A DLC without a short record reads as one without content descriptors.
- An empty `{}` part (assets, release, a review summary, `dlc_for_purchase`) isn't treated as
  missing, unlike the notebook's `if x:` guards.
- The table-classification and schema-fit tests don't cover `EVERY_SECTION`'s tables or the
  short records.
- When `best_purchase_option` repeats a listed option, its own fields are never compared.
- "record" alone in a few docstrings and locals of `offers.py` and `store_item.py`.
- `_included` returns `Sequence[StoreItem]`; `extra_details`, `positioned`, `screenshots` and
  `trailers` lack a `:raise:` for `Rows.add`.
- `_creator`'s comment doesn't say a creator's `success` isn't stored.
- A histogram takes the latest of the changed answers only, not of all its sources' answers.
- On a rebuild, a row several apps share takes the answer loaded last (by appid), not the
  newest; an incremental load gets the newest.
- An app a short record filled keeps it when its own failed answer arrives in a later load,
  where a rebuild keeps the short record's data too: loads and rebuilds can disagree.
- The load keeps each written app's whole `ReviewSummary`, and writes every total in one go.
- `LoadReport` counts are approximate: blank parents a batch then describes, rows ON CONFLICT
  ignored.
- An app row made as a blank parent, or for a player count, gets `is_listed` only when a
  listing changes.
- `Archive.stamps(kinds=…)` is unused; `loaded_answer` records stamps the load ignores (other
  sources' review counts, kinds from newer releases), which a later release would only read
  after a rebuild.
- The latest listings are read on every load, so their unknown fields are reported every time.

**Part 9, sync**

- `LoadReport.merge` copies its five fields by hand, beside them: a field added later must be
  added there too, or `SyncReport.load` leaves it out.
- With one `get_items` call per batch, a new field around `GetItems`' items logs one warning per
  batch (about 2,000 on a full catalog); a shared `reported` set would log it once.
- Apps of a home batch that failed have no row yet, so each fallback asks them in the same run.
- `Settings` is frozen but `max_ages` is a `dict`: `hash()` raises and it can be mutated.
- `default_home` raises a bare `KeyError` when `LOCALAPPDATA` is unset on Windows.
- No test passes `sync`'s `now`; its wiring is tested only through `stale()`.
- `sync()` and `FakeSteam.__init__` keep a reason comment whose `noqa` ruff removed as unused.

**Part 9, the fields the sync found**

- The live check of 2026-11-30 found `extra_details.dlc_for_purchase.dependencies` and
  `.packageid` (4 apps each), which no model declares.
- `included_offer`'s comment says the app's own offer rows hold a short record's group; for 2 of
  the 37 seen the page doesn't list the package, so the group is checked, then dropped.
- That check passes a membership flag as `same()`'s `stored`, documented as "what Steam sent".
- `histogram()`'s summary says "periods" for both the history and the events.

**Part 10, CLI (pull request A)**

- An unknown command lists only `profile` as the choices, with no suggestion: `make_app`
  flattens `rebuild`, `status`, `db`, `sync` and `export` in with `name="*"`. Register them on
  the root instead.
- `profile add`: a `FetchError` while resolving a vanity URL ends in a traceback, and the
  settings are checked only after that request, so `--country BRA` still asks Steam.
- `db check` on a file that isn't SQLite ends in a SQLAlchemy traceback, not a failed check.
- `_invalid`'s docstring says it never echoes what was typed; the validators' messages do.
- `LoadedArchive.writes`'s docstring says the count was taken when the load read its stamps;
  it is read before them, which is the point.
- An unknown `STEAM_MANAGER_PROFILE` isn't named as where the choice came from, and no test
  drives the variable with an unknown SteamID.
- `profile remove`'s help shows `--yes --no-yes`, and end of input at its question raises
  `EOFError` instead of keeping the profile.

**Part 10, CLI (pull request B)**

- A part without a total prints `done` on a pipe: a listing whose first page failed says
  `catalog US: done`, beside a `Failed:` line that names only the endpoint.
- Bars left on screen look unfinished: a 0/0 part keeps a frozen spinner and `-:--:--`, and
  each load leaves its `0/?` bar; `update` before `stop` marks 0/0 finished.
- No command-line test passes `--force`, `--catalog-reviews` or `catalog fetch --full --force`.
- `sync --help` shows `--empty-steps`, which runs every step, and `[default: ()]`;
  `catalog fetch` shows `--no-full`.
- The empty-listing check runs before the summary prints: a listing that can't be read would
  end the command after its work, with no summary.
- `catalog fetch --full` on a profile never listed fetches nothing and says only `0 of 0`.
- Ctrl-C during a load stops its bar at once, while the load's thread finishes.
- `progress_for` returns `Progress`, not `RichProgress | PlainProgress`; `_empty_listings`'
  list isn't annotated.
- The live smoke saw the account's parts (full entries, referenced apps, players, genres,
  histograms) only on a pipe: the account used has an empty wishlist.

**Part 10, CLI (pull request C)**

- `export --output .` (a path with no name) ends in a traceback; a named folder is refused
  cleanly.
- Two exports to the same file at once share its `.part` file; `tempfile.mkstemp` beside the
  target would give each its own.
- A missing extra is reported only after opening the profile loads, and for Excel after the
  count; `importlib.util.find_spec` would refuse first.
- xlsxwriter wraps a failed write at `close()`, such as a full disk, in `FileCreateError`,
  which isn't an `OSError`: a traceback instead of `can't write`.
- `1 rows written`.

**Part 11, Kaggle import (pull request A)**

- The live check ran on a profile of light entries only, so it confirmed the speed and the
  one-off rebuild, not the guard: the import's live run, with full entries from two countries,
  exercises it.

**Part 11, Kaggle import (pull request B)**

- A raw file whose gzip header holds a time in the future imports, and its answers outrank every
  fetch until then.
- An error opening either file, such as a permission error, ends in a traceback, not `error:`.
- A table row for an app the raw file lacks makes a nameless app with exact totals, and the
  summary doesn't say so.
- `Imported N answers` counts the answers handed to the archive, so importing the same files
  again prints the same count.
- The spec and docstrings say the header time is when the notebook wrote the file; it is when it
  began writing, before the fetches, which is why the dating errs old.
- No test pins a raw file that isn't gzip (a cut-short one takes the same branch).
- `tests/steam_manager/cli/test_sync.py` imports `write_notebook` from a test module, not an
  `_*.py` helper.

**Part 13, usage docs**

- `install.md` pins the wheel's URL to v0.1.0: a MyST substitution built from `release` in
  `docs/conf.py` would follow each release.
- The usage pages never link to the generated Commands reference.
- `profile list` fails for every profile when one `settings.json` is broken (`list_profiles`
  reads them all); the profiles page documents it.

**Milestone 2, part 1, sign-in (pull request A)**

- A malformed credential entry raises `JSONDecodeError` or `KeyError` in `recall`, so
  `signout` can't clear it; `profile show` lets `token_claims`' `SignInError` escape, and
  says "until <past time>" for an expired pasted token.
- When another account approves and its revocation fails, only the revocation's error shows,
  not that another account approved.
- A credential-store write failing after approval leaves the new sign-in live at Steam; a
  best-effort revoke would end it.
- `revoke()` reads any renewal `x-eresult` but 1 (rate limit 84 and unavailable 20 too) as
  "already over", so `signout` may forget a working sign-in; record the trade-off in the spec.
- Stale docs: `profiles.md` doesn't mention the sign-in line or `remove` signing out; the
  spec's `profile show` sentence omits "Signed in: unknown, …"; `README.md` line 5 says
  signing in comes in later milestones.
- The QR code's "black on white" is ANSI 30;47, which themes remap (Campbell's white is
  #CCCCCC); #000000 on #FFFFFF is closer. It scanned in the owner's PowerShell on 2026-12-02.
  Retry warnings on stderr shift the cursor-up redraw a line each.

**Milestone 2, part 1, account data (pull request B)**

- `_malformed` checks for a repeat by scanning the list of problems, which turns quadratic if a
  model change makes a whole catalog malformed; keep a set beside the list.
- `achievement_progress` doesn't warn when Steam leaves out apps it was asked for, as
  `get_items` does.
- When the library's rows can't be built (`MalformedAnswerError`), `owned_game` keeps its
  rows, but `_achievements` still prunes against the rejected answer. The next good answer
  heals it.
- A pasted sign-in (audience `web:store`) was checked live only against `GetOwnedGames`:
  carry into Task 15's review focus a check of all eight signed-in methods with a pasted token,
  and whether `GetOwnedGames` always sends `game_count`.

**Milestone 2, part 1, the signed-in sync (pull request C)**

- The live sync of 2026-12-02 reported two fields Steam added to store items,
  `extra_details.dlc_for_purchase.dependencies` (115) and `.packageid` (114), and one
  `included_offer.package_group` mismatch: store them, or name them unused, and explain the
  mismatch.
- No CLI test covers a refresh token Steam refuses (`x-eresult` 15); the expired-sign-in test uses
  a pasted token.
- A failed credential store's summary advises `run steam-manager signin`, which fails on the same
  store; the expired-sign-in line says to sign in twice.
- A games-with-notes entry with appid 0 and no `shortcutid` raises `KeyError` in `notes_key` and
  ends the sync.
- The renewal shows no progress while it retries.
- The usage docs don't warn that the first signed-in sync asks players and full entries for the
  library's and ignored apps too (about 6,000 more for a large library).
- The catalog part counts one past its total (`catalog BR: 205838 of 205837`).

## The owner's to-dos

- Add the `RENOVATE_TOKEN` secret and check that the Renovate app can access the repository
  (CONTRIBUTING.md lists the maintainer setup).
- Optionally: a ruleset on `main` requiring the checks, and Dependabot security updates off.
