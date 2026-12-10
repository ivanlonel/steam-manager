# IGDB's Time to Beat (milestone 2, part 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a profile that keeps a Twitch app's client ID and secret asks IGDB, in each sync, which game every
catalog app is and how long it takes to beat. The reports show IGDB's three times, the number of submissions
behind them, and the game matched, beside HowLongToBeat's. Part 2's deferred minors are paid down, as the
two-stage rule requires.

**Architecture:** a new source, `igdb`, asks two IGDB endpoints per batch of appids: `external_games` maps a
Steam appid to IGDB games, then `game_time_to_beats` gives those games' times. Each appid's share of both
answers is archived as one answer of the new kind `igdb_app`. The loader turns each into at most one row of a
new Steam table, `igdb_app`, which the reports join by appid. The client ID and secret are kept in the
system's credential store per profile by a new `igdb keep` command, and keeping them is the opt-in. A sync
mints a Twitch app token for its run and holds it in memory only. A live spike comes first. Three pull
requests: A, the storage side (the kind, the table, the loader, the reports); B, the fetch side (the
transport, the source, the credentials, the commands, the sync); C, part 2's minors and the three fields
Steam began sending.

**Tech stack:** nothing new. httpx's `content=` carries the Apicalypse query; the rest is the existing
transport, keyring, Pydantic and SQLAlchemy.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *Sources* (132–206; Augmented Steam's
bullets are the model), *Commands* (349–517), *Transport* (641–693), *Raw archive* (695–731), *Database*
(733–834), *Reports* (836–887), *Loader* (889–1014) and *Sync* (1024–1116). Glossary: **Source**,
**Catalog**, **Account apps**, **Sign-in**. ADR 0002. Roadmap: `docs/superpowers/plans/README.md`. The model
stage is part 12 (`2026-11-30-m1-part12-augmented-steam.md`): `src/steam_manager/augmented_steam.py`,
`loader/augmented.py`, `db/schema/augmented.py` and `augmented_columns` in `db/reports/store_columns.py`.

## Context

Part 3 is merged (#50–#52), and its check on a copy of the owner's real profile passed on 2026-12-09. Part 4
is next in the owner's order of 2026-12-01. HowLongToBeat forbids automated access, so the owner chose
IGDB's time to beat, with the user's own credentials, on 2026-11-30.

**The owner's decisions (2026-12-09):**

- **Credentials:** the Twitch app's client ID and secret live in the system's credential store, one entry
  per profile, kept by a new command that reads the secret unseen. Keeping them is the opt-in: a sync asks
  IGDB only for a profile that keeps them, and forgetting them turns IGDB off. No new setting.
- **Figures:** IGDB's three times in minutes, the number of submissions behind them, and the matched IGDB
  game's id and name, so a wrong match shows in the report.
- **Apps:** every catalog app, not only the account apps. One request maps up to 500 appids, at four
  requests a second, so a full catalog takes minutes, and it tells IGDB nothing about the account.
- **A live spike first,** with the Twitch app notion-videogames uses: a throwaway script reads
  `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` from `C:\Users\ivan.lonel\git\notion-videogames\.env` without
  printing them.

**Verified while planning (2026-12-09), from api-docs.igdb.com and Twitch's docs:**

- **Token:** POST `https://id.twitch.tv/oauth2/token` with `client_id`, `client_secret` and
  `grant_type=client_credentials` as a form body. That follows Twitch's docs; IGDB's say query string, which
  would put the secret in a URL. It answers `access_token`, `expires_in` (seconds) and `token_type`
  `bearer`, with no refresh token. IGDB's FAQ: a token lasts 60 days, and an app holds at most 25 active
  tokens; more deactivate the oldest.
- **Requests:** POST `https://api.igdb.com/v4/<endpoint>` with an Apicalypse query as the body, and the
  headers `Client-ID`, `Authorization: Bearer <token>` and `Accept: application/json`. The default `limit`
  is 10 and the maximum is 500. A list goes in parentheses: `where id = (8,9,11);`.
- **Rate limit:** four requests a second and eight open at once, then 429.
- **`game_time_to_beats`:** `game_id`, and `hastily`, `normally` and `completely` (integers, in seconds),
  `count` (the number of submissions), plus `checksum`, `created_at` and `updated_at`. `hastily` is "to its
  credits without spending notable time on extras", `normally` "mixing in some extras", `completely` "to
  100% completion". The `games` endpoint has no time-to-beat field.
- **`external_games`:** `uid` (a string: "the other services ID for this game"), `game` (the IGDB game),
  and `external_game_source`, which replaces the deprecated `category`. The 2025 migration kept the enum's
  values, and Steam's is 1. notion-videogames' working query is
  `where uid=("620") & external_game_source=1;`.
- **Terms:** "free for non-commercial usage under the terms of the Twitch Developer Service Agreement"; the
  FAQ adds that the API is free for commercial projects too. User-facing attribution is asked of
  commercial partners only, and storing the data locally is allowed, even preferred.
- **Registering an app:** a Twitch account with two-factor authentication, then
  `https://dev.twitch.tv/console/apps/create` with OAuth Redirect URL `http://localhost` ("not used by
  IGDB") and Client Type *Confidential*, then *New Secret*.

**Builder's calls** (the spec records each one, dated 2026-12-09):

- **One answer per appid, built from two:** `{"external_games": [...], "game_time_to_beats": [...]}`, each
  row as IGDB sent it: the appid's rows of `external_games`, then the time-to-beat rows of the games those
  rows name. The archive keeps an appid IGDB doesn't know as two empty lists, so its staleness holds. A
  listing is the precedent for an answer this application assembles (`Answer.body`'s docstring).
- **Batches of 250 appids** (the spike can change it): first
  `fields uid,game.name; where external_game_source = 1 & uid = ("620","440"); limit 500;`, then
  `fields game_id,hastily,normally,completely,count; where game_id = (7346,…); limit 500;`. That leaves
  room for two games per appid under the limit. An answer of exactly 500 rows may have been cut, so its
  batch is asked again as two halves, down to one appid; one appid's 500 rows are a failure. A rejection
  by `check` would be retried five times and fail again on every sync, since the next sync's stale set is
  the same batch. A batch that names no game skips the second request.
- **A token per sync, held in memory:** a sync mints one when its `igdb` step finds a stale app, never
  before, and never stores it.
  The 25-token cap only deactivates tokens nobody holds any more. `igdb keep` mints one to check the
  credentials, then drops it.
- **Pacing:** `api.igdb.com` at 0.25 s (four a second, one in flight, as the transport sends), and
  `id.twitch.tv` at 1 s.
- **Every catalog app** means every appid in the `app` table, blank parents included. The step runs after
  `apps`, so an app tracked before any sync is asked once it is fetched. The order becomes `lookups`, …,
  `catalog`, `apps`, `igdb`, `reviews`.
- **Maximum age 30 days:** the step asks the whole catalog, so a refresh rewrites every answer at once, and
  the averages move slowly. A profile can set its own in `max_ages`.
- **The game:** an appid that names several games takes the one with the most submissions, then the
  lowest IGDB id. The report's `igdb_game_id` and `igdb_game_name` show the choice. An appid that names no
  game gets no row; a game without a time to beat gets a row with blank times.
- **Minutes:** `seconds // 60`, floored as Augmented Steam's server floors HowLongToBeat's, so the two
  compare alike.
- **Columns:** `igdb_hastily_minutes`, `igdb_normally_minutes`, `igdb_completely_minutes`,
  `igdb_time_to_beat_count`, `igdb_game_id` and `igdb_game_name`, right after HowLongToBeat's three wherever
  those show (`v_games`, the account reports, `v_tracked`). `augmented_columns()` becomes
  `outside_columns()`: the figures from sources other than Steam, in the order HowLongToBeat's, IGDB's, then
  the peaks and the scores.
- **Commands:** `igdb keep` asks for the client ID, shown, as `signin --password` asks for the account
  name, and for the secret, unseen, through `Context.read_secret`. It checks them by minting a token, then
  keeps them. Without a terminal, they are the first two lines of standard input. `igdb forget` forgets
  them. `profile show` adds `IGDB: on`, `IGDB: off` or `IGDB: unknown, <why>` just before its last line,
  `Signed in: …`, which the spec says it ends with. `profile remove` forgets them in the same `try` as its
  sign-out. No client ID is ever printed.
- **The store entry:** service `steam-manager-igdb`, user name the SteamID64, holding
  `{"client_id": …, "client_secret": …}`. A damaged entry is an error that names the profile and says to
  run `igdb keep`, and never quotes the entry.
- **Twitch refusing the credentials** ends the step and lets the other steps run. The summary then ends
  `IGDB: Twitch refused the client ID and secret (HTTP <status>); run steam-manager igdb keep.`, with code 1.
  A credential store that failed, or a damaged entry, ends it `IGDB: <why>.`, with code 1. A system with no
  store has no credentials: the step is skipped, with no line and code 0. Naming `igdb` for a profile
  without credentials exits 1 before any request, so the Twitch app is read before the sign-in's renewal.
  The summary prints the `IGDB:` line before the `Sign-in:` line, which stays last, and the code is 1 when
  any of the stopped hosts, the `IGDB:` line or the `Sign-in:` line calls for it. `_finish` no longer returns
  early.
- **Glossary:** a new term, **Twitch app**: "The application a user registers with Twitch, whose client
  ID and secret a profile keeps in the system's credential store to ask IGDB." *Avoid:* API key, IGDB
  account, sign-in (that is Steam's). **Source** gains IGDB.

## Global Constraints

- **A running sync** (CLAUDE.md, *Known constraints*): Task 0 checks. While one runs, work in a worktree
  with its own `.venv` and a scratch `STEAM_MANAGER_HOME`. The spike reads the real profile read-only and
  writes only to the scratchpad.
- **Secrets never leak** (rule 2):
  - The client secret and the app token appear in no log line, message, `repr`, archived answer,
    fixture or output.
  - The secret travels in the token request's form body, never in a URL, and the token in the
    `Authorization` header.
  - Objects that hold one hide it with `field(repr=False)`.
  - Test secrets carry the `secret-` prefix (CLAUDE.md's Hypothesis note).
  - The client ID isn't printed either.
- **Fixtures** (rule 3) are recorded in the spike for public, well-known appids only (620, 440, 570,
  1145360, and one IGDB doesn't know), never for the owner's account apps. The token becomes
  `ACCESS_TOKEN`.
- **Report, don't drop** (rule 4): each IGDB row's undeclared fields are counted (`Findings.rest`). A new
  model field's test also asserts `unknown_fields(model) == []` (CLAUDE.md).
- **CLAUDE.md's rules:**
  - Each test is seen failing first.
  - Full typing, and Sphinx docstrings with an attribute docstring for each field.
  - `__all__` in every new module, and the packages' `__all__` list the new submodules
    (`db/schema/__init__.py`, `loader/__init__.py`, `cli/__init__.py`).
  - Lines up to 99 characters.
  - Conventional Commits, each with a body.
  - A new view column's `func.*` call gets a `type_=`.
- **Glossary:** *catalog*, *source*, *answer*, *Twitch app*. Never "fetcher", "provider", "API key" or
  "login".
- **Each pull request:**
  - Never a draft. `just check` and `just docs` pass first.
  - Under 150,000 diff characters (`git diff main...HEAD | wc -c` in Git Bash).
  - One fresh reviewer on Opus. Its findings are regraded: Critical and Important ones are fixed, each
    seen failing first, and Minor ones go in the ledger.
  - Sourcery's threads are answered. Merged by rebase on green CI.
- **Commits:**
  - Give `git commit` a 10-minute timeout: its hooks take about two minutes.
  - After a pull or a merge, look for an orphaned prek `hook-impl` (`Get-CimInstance Win32_Process`
    filtered on `steam.manager`).

## Review Focus

1. **A secret in any output:** the client secret or the token in a message, a log line, a `repr`, an
   archived body, the summary or `profile show`. Task 7 `test_no_secret_reaches_a_message_a_log_or_the_archive`
   (Hypothesis, prefixed secrets); Task 10 `test_igdb_keep_never_prints_the_secret_or_the_id`.
1. **Credentials Twitch refuses** (a typo, or a secret regenerated since): `igdb keep` keeps nothing and
   names the status; a sync runs its other steps and ends with the `IGDB:` line and code 1. Task 10
   `test_refused_credentials_are_not_kept` and `test_a_sync_refused_by_twitch_runs_the_rest_and_exits_1`.
1. **IGDB's data at its edges:** an appid IGDB doesn't know gets no row; one naming several games takes
   the most submissions; a game with no time to beat gets blank times; a time with only some figures keeps
   those sent. Task 3 `test_an_appid_naming_several_games_takes_the_most_submitted` and its neighbours.
1. **An answer that isn't whole:** exactly 500 rows (perhaps cut) is asked again in halves; an error object
   instead of a list, or the second request failing after the first succeeded, archives nothing of that
   batch, which is reported by its endpoint while the step goes on. Task 7
   `test_a_full_answer_is_asked_again_in_halves` and `test_a_failed_second_request_archives_nothing_of_the_batch`.
1. **No credentials, no store, or a broken store:** a plain `sync` skips the step silently in the first two
   cases, and says why with code 1 in the third; `sync igdb` exits 1 before any request in all three. Task
   10 `test_sync_without_a_twitch_app_skips_igdb` and `test_sync_igdb_without_a_twitch_app_exits_1`.

______________________________________________________________________

### Task 0: Where to work, and this plan in the repository

**Files:** Create `docs/superpowers/plans/2026-12-09-m2-part4-igdb-time-to-beat.md` (this plan). Modify
`docs/superpowers/plans/README.md` (the decisions' paragraph).

- [ ] Check that no sync runs (`Get-CimInstance Win32_Process` for `steam-manager` or `steam_manager`),
  and that no orphaned prek `hook-impl` is left.
  - If a sync runs: `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/igdb -b feat/igdb-storage main`,
    then `uv sync --locked` there, and `uv run` for everything.
  - Otherwise: `git switch -c feat/igdb-storage` in the main checkout.
- [ ] Baseline: `just test` passes.
- [ ] Copy this plan in, and add the owner's decisions of 2026-12-09 to the README as a paragraph after part
  3's. Commit `docs(plans): plan part 4, IGDB's time to beat`.

### Task 1: Live spike (gate)

A throwaway script in the session's scratchpad, never committed. It runs with `uv run python -I <script>`
from the checkout, which supplies httpx. It uses plain httpx, not the transport, which can't send a text
body yet.

- **Credentials:** it parses `IGDB_CLIENT_ID` and `IGDB_CLIENT_SECRET` out of notion-videogames' `.env` and
  asserts both are non-empty. It never prints, logs or writes either, nor the token.

- **Apps:**

  - A fixed sample of public appids: 620 (Portal 2), 440, 570, 1145360 (Hades), 292030 (The Witcher 3),
    and two IGDB is unlikely to know, such as a soundtrack.
  - 245 catalog appids, drawn with a fixed seed from the real profile's `app` table, read-only
    (`sqlite3.connect("file:…?mode=ro", uri=True)`).
  - Its output names no appid outside the public sample.

- **Pacing:** 0.5 s between requests. It stops at a 429 and records `Retry-After`.

- **Output:** `findings.json` in the scratchpad: statuses, field names, counts and timings only.

- [ ] **K1** Mint a token with a form body, and record the status, the fields, `expires_in` in days and
  `token_type`. Then mint with the secret `secret-wrong`, and record the status and the body's field names
  (not its values).

- [ ] **K2** `external_games` for the 252 appids, with the builder's call's query. Record:

  - the status, the rows and the distinct uids;
  - every uid with more than one row, and how many distinct games it names (public ones by appid, catalog
    ones as a count);
  - rows without `game`, and whether `game` comes as `{id, name}`;
  - whether every `uid` is a plain decimal;
  - any other fields sent, and the time taken.

- [ ] **K3** `game_time_to_beats` for the games K2 found. Record:

  - the rows, and any game with more than one row;
  - whether a missing figure is left out, or sent as `null` or 0;
  - the share of games with each figure, and `count`'s minimum, median and maximum;
  - any other fields sent, and the time taken.

- [ ] **K4** The same K2 query with the token `secret-bad`, then without `Client-ID`. Record each status and
  the body's field names.

- [ ] **K5** Sanitized fixtures under `tests/fixtures/igdb/`, from a separate K2 and K3 run on the public
  sample alone:

  - `token.json`: `access_token` becomes `ACCESS_TOKEN`, and `expires_in` is kept.
  - `external_games.json` and `game_time_to_beats.json`.
  - `refused_token.json`: K1's refusal body, with its message only if it quotes nothing sent.
  - Read every file before `git add`.

- [x] Record the findings here, dated, and choose each branch:

| What the spike finds                                       | What the code does                                                  |
| ---------------------------------------------------------- | ------------------------------------------------------------------- |
| No appid names more than one game                          | As planned; the several-games rule is tested on a made-up answer    |
| An appid names several games                               | As planned; a public example becomes `igdb_app-several.json`        |
| Over 2 rows per appid on average, or a batch near 500 rows | `IGDB_BATCH` drops to 100                                           |
| A game has more than one time-to-beat row                  | Stop, and ask the owner which one counts                            |
| A missing figure comes as `null` or 0, not left out        | The models accept `null`; a 0 is kept as sent, and the spec says so |
| A refused secret's status (400, 403, …)                    | `app_token` allows that status and raises `TwitchRefusedError`      |
| A bad token gets 401, or another status                    | Nothing special: the batch fails as any request does                |
| The token request refuses a form body                      | Stop, and ask the owner before the secret goes in a query string    |

**Findings (2026-12-09).** The credentials came from this repository's git-ignored `.env`, where the
owner put them, not from notion-videogames'. The sample: 620, 440, 570, 1145360 and 292030, the
Steam Client (7) and 999999999, then 245 of the profile's 272,949 catalog appids. Paced at 0.5 s,
nothing got a 429.

- **K1:** a form body gets 200 with `access_token`, `expires_in` (65 days for a fresh token) and
  `token_type` `bearer`; nothing went in the URL. A wrong secret gets 403,
  `{"status": 403, "message": "invalid client secret"}`, and an unknown client ID 400,
  `"invalid client"`. Neither quotes what was sent.
- **K2:** the 252 appids took two requests (250 and 2): 145 rows in under a second each. Each uid
  had one row naming one game, and every row was `id`, `uid` (a plain decimal) and
  `game` as `{id, name}`: 0.58 rows per appid asked. The Steam Client and 999999999 got none.
- **K3:** the 145 games got 8 rows, one per game, in about a second. A figure IGDB lacks is left
  out, never `null` or 0: one row held only `completely` and `count`. `count` ran 1, 10.5
  (median), 43. Only 3.2% of the appids asked have a time, the five public games among them.
- **K4:** a bad token, and a request without `Client-ID`, both get 401 with an object of
  `message` and tips. A malformed query gets 400 with a list of `{title, status, cause}`.

**Branches taken:** no appid names several games, so the rule is tested on made-up answers;
`IGDB_BATCH` stays 250; no game has two times; a missing figure is left out, as planned, and the
models accept `null` too; `app_token` allows 400 and 403 and raises `TwitchRefusedError` for
both; a bad token's 401 needs nothing special; the form body is accepted.

## Pull request A: the storage side

Branch `feat/igdb-storage`. No profile can fill the table yet, so its columns show blanks.

### Task 2: The kind and the answer's models

**Files:** Create `src/steam_manager/igdb.py`. Modify `src/steam_manager/answers.py` (`Kind`) and
`src/steam_manager/profiles.py` (`MAX_AGES`). Test `tests/steam_manager/test_igdb.py`,
`tests/steam_manager/test_profiles.py` and `tests/steam_manager/test_answers.py` (its pinned list of every
`Kind`, lines 13–36, gains `igdb_app`). Fixtures: `tests/fixtures/igdb/igdb_app-620.json` and
`igdb_app-unknown.json` (two empty lists), built from K5's rows.

**Interfaces, produces:**

```text
igdb.py     IGDB: Final = "igdb"   # the source
            class IgdbGame(SteamModel):      id: int; name: str | None = None
            class ExternalGame(SteamModel):  id: int; uid: str; game: IgdbGame | None = None
            class TimeToBeat(SteamModel):    id: int; game_id: int; hastily, normally, completely: int | None = None
                                             count: int | None = None
            class IgdbAppAnswer(SteamModel): external_games: list[ExternalGame]; game_time_to_beats: list[TimeToBeat]
answers.py  Kind.IGDB_APP = "igdb_app"   # one app: the IGDB games its appid names, with their times to beat
profiles.py MAX_AGES[Kind.IGDB_APP] = timedelta(days=30)
```

Both lists of `IgdbAppAnswer` are required: an answer missing one is malformed.

- [ ] Tests:
  - `test_an_igdb_answer_reads_every_field`: the 620 fixture's game id and name, its three times and its
    count, and `unknown_fields(...) == []` on each model.
  - `test_an_answer_missing_a_list_is_malformed`: `{"external_games": []}` raises `ValidationError`.
  - In `test_profiles.py`, `test_igdb_answers_age_30_days`.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(igdb): describe IGDB's answer about an app`.

### Task 3: The table and the load

**Files:** Create `src/steam_manager/db/schema/igdb.py` and `src/steam_manager/loader/igdb.py`. Modify
`src/steam_manager/db/schema/__init__.py` and `src/steam_manager/loader/__init__.py` (the submodule lists,
and `_igdb()` after `_augmented()` in `run`). Test `tests/steam_manager/db/schema/test_igdb.py`,
`tests/steam_manager/db/schema/test_base.py` (`STEAM_TABLES`, lines 39–66, gains `igdb_app`),
`tests/steam_manager/loader/test_igdb.py` and `tests/steam_manager/loader/test___init__.py`.

**Interfaces:**

- Consumes: Task 2's models, `IGDB` and `Kind.IGDB_APP`.
- Produces:
  - `class IgdbApp(SteamBase)`, `__tablename__ = "igdb_app"`, STRICT: `appid` (primary key, foreign key to
    `App.appid`), `igdb_game_id: int` (NOT NULL), `igdb_game_name: str | None`,
    `igdb_hastily_minutes`, `igdb_normally_minutes`, `igdb_completely_minutes` and
    `igdb_time_to_beat_count`, each `int | None`.
  - In `loader/igdb.py`: `times(appid: int, answer: IgdbAppAnswer, rows: Rows, findings: Findings) -> None`.

`_igdb()` copies `_augmented()` (`loader/__init__.py:1062`): `_latest_changed(Kind.IGDB_APP)`, `_turn` with
`IgdbAppAnswer` and `partial(igdb.times, int(key))`, then `clear([IgdbApp], appids)` and
`write(new, home=True)`. `times`:

- calls `findings.rest` on the answer and on each row, under the paths `igdb_app`,
  `igdb_app.external_games[]`, `igdb_app.external_games[].game` and `igdb_app.game_time_to_beats[]` (a
  list item's path ends `[]`, as in `steam/models/base.py:30`);

- picks the game by the builder's call;

- adds no row when no row names a game.

- [ ] Schema test: the table's DDL (columns, types, NOT NULL, the foreign key, STRICT), as
  `test_augmented.py` pins `augmented_app`'s.

- [ ] Loader tests in `loader/test_igdb.py`, calling `times` on `Rows` and `Findings` directly, as
  `tests/steam_manager/loader/test_augmented.py` calls `figures`:

  - `test_an_igdb_answer_becomes_the_apps_row`: 620's row, with its times floored to minutes (made-up
    seconds, such as 30,059, give 500).
  - `test_an_appid_igdb_doesnt_know_gets_no_row`.
  - `test_an_appid_naming_several_games_takes_the_most_submitted`: games 10 (count 3) and 11 (count 40)
    give 11; equal counts give the lower id; a game without a time loses to one with any.
  - `test_a_game_without_a_time_to_beat_has_blank_times` and `test_a_time_with_some_figures_keeps_them`.
  - `test_igdb_fields_nothing_stores_are_reported`: an extra field on a row is counted under its path,
    such as `igdb_app.external_games[].extra`.

- [ ] Through an archive, in `loader/test___init__.py` beside Augmented Steam's (lines 1078–1130):
  `test_a_newer_igdb_answer_replaces_the_row` and `test_a_malformed_igdb_answer_keeps_the_row`.

- [ ] See them fail; implement; see them pass. Then `just test`.

- [ ] Commit `feat(loader): keep IGDB's time to beat in igdb_app`.

### Task 4: The reports

**Files:** Modify `src/steam_manager/db/reports/store_columns.py` (`augmented_columns` becomes
`outside_columns`, and `Store.report` joins `IgdbApp`) and `src/steam_manager/db/reports/games.py` (the
same). Test `tests/steam_manager/db/reports/_samples.py`, `test_games.py`, `test_store_columns.py`,
`test_tracked.py`, and the four parity tests that pin their columns with `*AUGMENTED_COLUMNS`:
`test_followed.py:24`, `test_ignored.py:30`, `test_library.py:52` and `test_wishlist.py:52`.

**Interfaces:**

- Produces: `outside_columns() -> dict[str, SQLColumnExpression[Any]]`, in this order:

  - HowLongToBeat's `hltb_story_minutes`, `hltb_extras_minutes` and `hltb_complete_minutes`;
  - the six IGDB columns, in the builder's call's order;
  - `peak_players_today`, `peak_players_all_time`, `metacritic_user_score` and `opencritic_score`.

  Every report that joins `AugmentedApp` by appid joins `IgdbApp` the same way, so no report gains a row.

- Samples: `IGDB_COLUMNS` (the six), `OUTSIDE_COLUMNS` (the order above), and `IGDB: Final[Sample]`, one
  row for 620.

- [ ] Tests:

  - `test_games_shows_igdbs_figures`.
  - `test_the_lists_show_igdbs_figures`, for every account report and `v_tracked`: 620 shows the figures,
    and any other app blanks.
  - The parity tests' expected columns take `OUTSIDE_COLUMNS` where they pinned the order with
    `AUGMENTED_COLUMNS` (`test_games.py:147` and the four files above). The value checks keep
    `AUGMENTED_COLUMNS` (`test_games.py:171`, `test_store_columns.py:82`, `_samples.py:334`).
  - Every new view column declares its type (the existing check).

- [ ] See them fail; implement; see them pass.

- [ ] Commit `feat(reports): show IGDB's time to beat beside HowLongToBeat's`.

### Task 5: Docs, then pull request A

- [ ] Spec, dated 2026-12-09, with the owner's and the builder's calls marked:
  - *Database*: the table, and that the first open of this release rebuilds the Steam tables once.
  - *Reports*: the six columns after HowLongToBeat's three, and `outside_columns`.
  - *Loader*: the game chosen, minutes floored, and no row for an unknown appid.
- [ ] `docs/usage/reports.md`: the six columns, and what a blank means.
- [ ] Roadmap (`README.md`):
  - Under *Owed*: check `docs/usage/tracking.md`'s Excel advice (*Data, From Text/CSV*, UTF-8). Nobody has
    tried it in Excel, and this machine has none.
  - Under part 3's minors, beside the was/were item: `report_unknown` (`cli/common.py:195`) says "the next
    sync fetches them: 5803660" for one app.
- [ ] CHANGELOG *Added*: the table, the report columns, and the one rebuild.
- [ ] `just check`, `just docs`, then the diff's size. Open pull request A, then follow *Global
  Constraints*' review, regrade and merge steps.

## Pull request B: the fetch side

Branch `feat/igdb-sync`, from the merged `main`.

### Task 6: A POST with a text body

**Files:** Modify `src/steam_manager/transport.py` (`Transport.post`). Test
`tests/steam_manager/test_transport.py`.

**Interfaces, produces:**
`Transport.post(..., data: Mapping[str, str] | None = None, content: str | None = None, ...)`; both at once
raise `ValueError`. The docstring lists the POSTs whose retry is safe; it gains IGDB's queries, which only
read, and the token request, whose retry only mints another token.

- [ ] Tests:
  - `test_a_post_sends_a_text_body`: the body arrives as sent, in UTF-8, with no form content type.
  - `test_a_post_with_a_form_and_a_text_body_is_refused`.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(transport): send a POST's body as text`.

### Task 7: Ask IGDB

**Files:** Modify `src/steam_manager/igdb.py`. Test `tests/steam_manager/test_igdb.py`. Fixtures from K5.

**Interfaces, produces** (each in `__all__`):

```text
API: Final = "https://api.igdb.com/v4";  TOKEN_URL: Final = "https://id.twitch.tv/oauth2/token"
STEAM_SOURCE: Final = 1;  IGDB_BATCH: Final = 250;  IGDB_INTERVAL: Final = 0.25;  TWITCH_INTERVAL: Final = 1.0
@dataclass(frozen=True, slots=True)
class TwitchApp: client_id: str; client_secret: str = field(repr=False)
class TwitchRefusedError(Exception)   # "Twitch refused the client ID and secret (HTTP <status>)"
async def app_token(transport: Transport, app: TwitchApp) -> str
async def igdb_apps(transport: Transport, app: TwitchApp, token: str, appids: Sequence[int]) -> list[Answer]
```

- `app_token` posts the form. It allows the refusal statuses K1 found, and raises `TwitchRefusedError` for
  them, never quoting the body. It returns `access_token`; an answer without one is a failure (`check`).

- `igdb_apps` sends the builder's call's two queries with the three headers. It returns one
  `Answer(IGDB, Kind.IGDB_APP, str(appid), "", body, fetched_at)` per appid asked, in the order asked;
  `fetched_at` is when the second answer arrived.

  - A `check` (which must not raise: `is_json` first, as `augmented_steam.py:135`) rejects an answer that
    isn't a JSON list. A list of 500 rows splits its batch in two halves, asked in turn, down to one
    appid, whose 500 rows raise `RequestFailedError`.
  - Rows are matched by `uid == str(appid)` and by `game_id`, and written back as IGDB sent them.

- [ ] Tests, through `transport_for` and `recorder` (`tests/_fakes.py`):

  - `test_the_token_request_sends_the_secret_in_the_body`: never in the URL.
  - `test_a_refused_secret_raises_twitch_refused`, with the status K1 found.
  - `test_igdb_apps_sends_the_queries_and_headers`: the exact bodies for 620 and 440, `Client-ID`, and
    `Authorization: Bearer ACCESS_TOKEN`.
  - `test_each_appid_gets_its_share_of_both_answers`, on K5's fixtures: 620's answer equals
    `igdb_app-620.json`, and the unknown appid gets two empty lists.
  - `test_a_batch_with_no_game_asks_once`.
  - `test_a_full_answer_is_asked_again_in_halves` (a 500-row answer for four appids gives two requests of
    two, and every appid its answer), `test_a_batch_at_the_limit_is_refused` (one appid's 500 rows give
    `RequestFailedError`) and `test_an_error_object_is_refused`.
  - `test_a_failed_second_request_archives_nothing_of_the_batch`: it raises, and no answer is returned.
  - `test_no_secret_reaches_a_message_a_log_or_the_archive`: Hypothesis, with a `secret-`-prefixed secret
    and token, across a refusal, a 500 and a 401. Neither is in any `str(error)`, log record (`caplog`),
    answer body or `repr(app)`.

- [ ] See them fail; implement; see them pass.

- [ ] Commit `feat(igdb): ask IGDB which games an app is, and their times`.

### Task 8: Keep the Twitch app in the credential store

**Files:** Modify `src/steam_manager/credentials.py`. Test `tests/steam_manager/test_credentials.py`.

**Interfaces, produces:**

- `IGDB_SERVICE: Final = "steam-manager-igdb"`.

- `remember_twitch_app(store, steamid, app) -> None`, `recall_twitch_app(store, steamid) -> TwitchApp | None`
  and `forget_twitch_app(store, steamid) -> bool`. Every call goes through `_using`, whose
  `NoCredentialStoreError` message gains what can't be kept ("so it can't keep a sign-in" today), so a
  Twitch app's says so.

- `class DamagedTwitchAppError(CredentialStoreError)`, with the message
  `the Twitch app kept for <steamid> is damaged: run steam-manager igdb keep`.

- [ ] Tests on `MemoryStore`:

  - a round trip, and `None` when nothing is kept;
  - forgetting says whether there was an entry;
  - a damaged entry (not JSON, a key missing, a value that isn't text) raises the error without quoting it;
  - the sign-in's entry and the Twitch app's never touch each other.

- [ ] See them fail; implement; see them pass.

- [ ] Commit `feat(credentials): keep a profile's Twitch app for IGDB`.

### Task 9: The sync's `igdb` step

**Files:** Modify `src/steam_manager/sync.py`. Test `tests/steam_manager/test_sync.py`, with
`tests/steam_manager/_steam.py`: `FakeSteam` routes by path and reads every POST as a form (lines 160–161,
211–259), so it gains routes for `/oauth2/token`, `/v4/external_games` and `/v4/game_time_to_beats` (their
bodies read as text, from K5's fixtures) and an `igdb_asked` helper.

**Interfaces:**

- Consumes: `app_token`, `igdb_apps`, `TwitchRefusedError` and `IGDB_BATCH` (Task 7).
- Produces:
  - `Step.IGDB = "igdb"`, between `APPS` and `REVIEWS` in the enum and in `sync()`'s `actions` dict, whose
    order is the run's (`sync.py:1044–1057`).
  - `sync(..., igdb: TwitchApp | None = None)`, which drops the step when given `None`, as it drops
    `augmented` without consent.
  - `SyncReport.igdb_refused: str = ""`: Twitch's refusal, when it ended the step.

`_Sync.igdb(app)`:

1. Reads the stale apps:
   `_stale(Kind.IGDB_APP, map(str, sorted(self._appids(select(App.appid)))), source=IGDB)`, and returns
   when there are none, asking nothing.
1. Mints a token. A `TwitchRefusedError` sets `igdb_refused` and returns; a `RequestFailedError` goes to
   `_failed` and returns.
1. Asks them in batches under the part `igdb`, which counts apps. Each batch's answers go to `_add`. A
   failed batch goes to `_failed` and the step goes on; a `FailureStreakError` ends it, as in the other
   steps.

- [ ] Tests:
  - `test_igdb_asks_every_stale_catalog_app_in_batches`: an app asked within 30 days isn't asked again,
    unless `--force`.
  - `test_igdb_runs_after_apps_and_before_reviews` and `test_without_a_twitch_app_there_is_no_igdb_step`.
  - `test_nothing_stale_mints_no_token`.
  - `test_twitch_refusing_ends_the_step_and_the_rest_runs`.
  - `test_a_failed_batch_is_reported_and_the_next_is_asked`.
  - `test_igdb_answers_load_into_igdb_app`.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(sync): ask IGDB about every catalog app`.

### Task 10: The commands

**Files:**

- Create `src/steam_manager/cli/igdb.py`.
- Modify `src/steam_manager/cli/__init__.py` (register it), `cli/sync.py` (the store, and `_finish`) and
  `cli/profile.py` (`show` and `remove`).
- Modify `src/steam_manager/cli/__init__.py`'s `__all__` (lines 32–46) too, so `cli/igdb.py` gets its docs page.
- Modify `cli/signin.py` and `cli/common.py`: the reading in `_asked` (`cli/signin.py:181`) moves to
  `common` as `typed(prompt: str) -> str`, which returns the stripped answer, or `""` on an empty answer or
  end of input. `asked`, the yes/no question, already has that name. `_asked` keeps its `SignInError`s on
  top of `typed`, and `igdb keep` turns `""` into its own error lines.
- Test `tests/steam_manager/cli/test_igdb.py`, `test_sync.py` and `test_profile.py`.

**Interfaces:** `steam-manager igdb keep [--profile]` and `igdb forget [--profile]`, each returning the
exit code. `igdb keep` reads the store before it asks anything, as `signin` does: a missing or failed store
ends it with the store's line, and a damaged entry is passed over, since keeping replaces it. Their
messages:

- **keep:**

  - Kept: `Kept the Twitch app for <steamid>: each sync asks IGDB about every app in the catalog.`
  - An empty answer: `no client ID was given`, or `no client secret was given`.
  - Refused: `Twitch refused the client ID and secret (HTTP <status>): nothing was kept`.
  - No answer: `Twitch didn't answer (<error>): nothing was kept`.

- **forget:** `Forgot the Twitch app kept for <steamid>.` or `No Twitch app was kept for <steamid>.`

- **sync:** `igdb` named for a profile without one gets
  `the profile has no Twitch app for IGDB: run steam-manager igdb keep`, followed by `, and <why>` when the
  store failed, and exits 1 before any request.

- [ ] Tests, on the CLI's `conftest` context, `MemoryStore` and a fake transport:

  - `test_igdb_keep_checks_then_keeps` and `test_refused_credentials_are_not_kept`.
  - `test_igdb_keep_reads_two_lines_without_a_terminal`.
  - `test_igdb_keep_never_prints_the_secret_or_the_id`.
  - `test_igdb_forget`.
  - `test_profile_show_says_whether_igdb_is_on`: on, off and unknown, and `Signed in:` is still the last
    line (`test_profile.py:296`, `:310` and `:325` keep passing).
  - `test_profile_remove_forgets_the_twitch_app`, and `test_profile_remove_without_a_store_still_removes`.
  - `test_igdb_keep_without_a_store_says_so` and `test_igdb_keep_replaces_a_damaged_entry`.
  - `test_igdb_named_is_checked_before_the_sign_in_renews`: no request at all.
  - `test_the_igdb_line_comes_before_the_sign_in_line`, with both failing, and code 1.
  - `test_sync_without_a_twitch_app_skips_igdb`, on a system without a store too.
  - `test_sync_igdb_without_a_twitch_app_exits_1`.
  - `test_a_sync_refused_by_twitch_runs_the_rest_and_exits_1`.
  - `test_a_failed_store_ends_the_summary_with_igdb_why`.

- [ ] See them fail; implement; see them pass.

- [ ] Commit `feat(cli): keep and forget a Twitch app, and sync IGDB`.

### Task 11: Docs, then pull request B

- [ ] Spec:
  - *Sources*: an IGDB bullet, as Augmented Steam's: the endpoints, the verified facts with their dates,
    the spike's findings, the owner's decisions of 2026-12-09, and the answer built from two.
  - *Commands*: `igdb keep | forget`, `profile show`'s line, and `profile remove`.
  - *Transport*: a text body.
  - *Sync*: the step's place, the step itself, 30 days, the part `igdb` (in *Progress*' list of parts), and
    the summary's `IGDB:` lines and codes, before the `Sign-in:` line, which still ends the summary.
- [ ] `GLOSSARY.md`: **Twitch app**, and IGDB in **Source**.
- [ ] `docs/usage/igdb.md`, new, in `docs/index.md`'s toctree after `signin`. It covers:
  - registering a Twitch app, by IGDB's steps;
  - `igdb keep` and `igdb forget`;
  - what a sync asks (every catalog app's appid) and how long that takes;
  - the columns;
  - the terms: free under the Twitch Developer Services Agreement, with data from IGDB.com.
- [ ] `docs/usage/sync.md`: the step.
- [ ] `docs/usage/profiles.md`: the `IGDB:` line and `profile remove`. Rewrap its 140-character line too
  (part 3's minor, in a file this change touches).
- [ ] CHANGELOG:
  - *Added*: `igdb keep` and `igdb forget`, the step, and `profile show`'s line.
  - *Changed*: `profile remove` forgets the Twitch app.
- [ ] `just check`, `just docs`, then the diff's size. Open pull request B; review, regrade, merge.

## Pull request C: part 2's minors, and three new Steam fields

Branch `fix/part2-minors`, from the merged `main`. Each fix is seen failing first, except the docstrings.

### Task 12: The password sign-in's minors

**Files:** `src/steam_manager/steam/signin.py`, `src/steam_manager/cli/signin.py`,
`tests/steam_manager/steam/test_signin.py`, `tests/steam_manager/cli/test_signin.py`,
`tests/steam_manager/cli/conftest.py` and `tests/steam_manager/_tokens.py`.

- [ ] An empty `allowed_confirmations` (`cli/signin.py:232`) says
  `Steam offered no way to confirm the sign-in`, not `(EAuthSessionGuardType )`. Test first.
- [ ] EResult 84 on a code (`submit_code`, `steam/signin.py:309`) gets the rate limit's text, from the
  table at line 57. Test first.
- [ ] `_encrypted` (`steam/signin.py:225`) refuses a password longer than the key holds (k − 11 bytes: 245
  for 2048 bits), with a `SignInError` that names the limit, before any request. Test first.
- [ ] `_typed`'s docstring gains `:raise FetchError:` and `:raise CredentialStoreError:`.
- [ ] A test pins that the earlier sign-in is revoked before the first code is asked.
- [ ] The test modulus (`P`, `Q` and `MODULUS` at `test_signin.py:57`, and `KEY` in the CLI's `conftest.py`)
  moves to `tests/steam_manager/_tokens.py`, and both import it from there.
- [ ] Commit `fix(signin): pay down part 2's deferred minors`.

### Task 13: The retried POST, and `_arrow_type`

- [ ] A retried `BeginAuthSessionViaCredentials`: the spec's *Transport* bullet and `Transport.post`'s
  docstring name it as the second exception. A retry after a lost answer begins a second sign-in, which is
  never approved and lapses, and sends the password again to the same endpoint. This is recorded, not
  changed: stopping that retry would need a per-request option, for one rare loss.
- [ ] `_arrow_type`'s docstring (`export.py:197`) says what it does: `INT` in the type gives `int64`, `REAL`,
  `FLOAT` or `DOUBLE` give `float64`, and anything else gives text, unlike SQLite's affinity for NUMERIC and
  BLOB.
- [ ] Commit `docs: record the retried password sign-in and what _arrow_type reads`.

### Task 14: Three fields Steam began sending

`sync apps` reported three fields as unknown on 2026-12-09, for app 5803660:
`basic_info.featured_creator_home_apps`, `basic_info.featured_creator_home_first_app_reason` and
`extra_details.public_branch_time_updated`.

- [ ] Read that answer from the real archive, read-only (`python -I`, `mode=ro`, decompressed with
  `compression.zstd`). Record the shapes of the three values, not the owner's data.
- [ ] Decide each one, as part 1's "fields its live runs found" did:
  - **A fact about the app** (likely `public_branch_time_updated`, an epoch): a column holding an ISO 8601
    date, as the notebooks store dates, and a mapping test asserting `unknown_fields(model) == []`.
  - **A hint for Steam's own page** (likely the two `featured_creator_home_*`): named in the loader as not
    stored, with the reason, so the sync stops reporting it.
- [ ] Fixture: a sanitized excerpt of the store item, with the three fields. Update the spec's *New
  fields*, and the CHANGELOG.
- [ ] Commit `feat(steam): read the three fields Steam began sending`.

### Task 15: Pull request C, and the wrap-up

- [ ] Roadmap: delete part 2's minors (all fixed or recorded), fill in row 4's pull requests, and carry
  the deferred minors of A, B and C under part 4.
- [ ] `just check`, `just docs`, then the diff's size. Open pull request C; review, regrade, merge.
- [ ] Report every ruling, with its cost if wrong, and every deferred minor. Delete the ledger, and
  rewrite the handoff for part 5 (IsThereAnyDeal's prices).

## Verification

- **Per task:** each test is seen failing, then passing. `just check` and `just docs` pass before each
  pull request.
- **The spike** (Task 1) settles what the docs leave open, before any code depends on it.
- **Live, after pull request B merges,** on a copy of the real profile in a scratch home (memory:
  *real-profile-copy-check*):
  1. The owner runs `! uv run steam-manager igdb keep` for the real profile. The copy shares the
     SteamID's entry, so `profile show` on the copy says `IGDB: on`.
  1. `sync igdb` on the copy alone. The first open rebuilds the Steam tables once, and the step asks every
     catalog app. Record its time, the apps matched, and the share with times.
  1. `export v_games`: Portal 2 (620) and a few owned games show IGDB's game and times, plausible beside
     HowLongToBeat's. `db check` passes.
  1. A second `sync igdb` asks nothing, since every answer is fresh. The real profile's files are
     unchanged in size and time.
- **Done when** the three pull requests are merged, the live check is reported, and the roadmap lists no
  part 2 minor.
