# steam-manager design

Date: 2026-11-14. Status: approved by the owner. Terms in **bold** are defined in
[`GLOSSARY.md`](../../../GLOSSARY.md); the decisions with lasting consequences are in
[`docs/adr/`](../../adr/).

## Intent

The owner collects Steam store and account data with six Kaggle notebooks that end in one
normalized SQLite file. They work, but every run needs manual steps (copying a token, starting
notebooks in order), the code is copied between notebooks, and everything is tied to one
account, one pair of countries and one spreadsheet.

steam-manager is a public application any Steam user can run on their own computer. It gathers
at least what those notebooks gather, keeps it in a database at least as complete as theirs, and
grows from reading the account into managing it. The notebooks and the owner's spreadsheet keep
running untouched; they only define the minimum data set.

Why it is wanted: fewer manual steps; tested, typed code instead of notebooks; acting on the
account and not just reading it; analysis the notebooks don't do.

## Goals

- One installation serves any Steam user. Nothing about the owner is built in.
- A command-line interface first, and a local web interface on top of the same core.
- A per-**profile** SQLite database holding the **catalog** and the account's data, with foreign
  keys and views, at least as complete as the notebooks' `steam.sqlite`.
- A **sync** that can be left unattended, resumed after an interruption, and that fetches only
  what is stale.
- The user's own organisation of their games: a **tracking status** and **custom lists**.
- Exports good enough to paste into a spreadsheet by hand.

## Non-goals

- No Steam Spy.
- No hosted, multi-user service, and no several accounts in one database.
- No history that depends on when the application ran, except **change events** (ADR 0004).
- No PyPI release for now: releases are GitHub Releases with the wheel attached.
- No Node toolchain for the web interface: its pages load plain ES modules, with nothing to build.
  Biome checks them from a Node environment prek makes for its hook, which the application never
  needs.
- The owner's two personal filter views (`v_add_to_most_wanted`, `v_add_to_backlog`) are not
  ported as fixed views; presets replace them, each user's own in their profile.

## Anti-goals

Any of these makes the project a failure even if everything else works:

- A token, key or cookie appearing in a log, an error message, an export or the repository.
- Private account data (above all the list of apps marked private) leaving the profile folder
  without the user asking for it.
- Hammering Steam or Augmented Steam: every request is paced, and a run of failures stops
  requests to that host for the rest of the **sync** instead of retrying forever.
- Silently dropping a field a **source** sent. Unknown fields are reported.
- An upgrade that loses the user's **tracking status** or **custom lists**.

## Constraints

- Python 3.15 or newer. Lines up to 99 characters. Complete static typing everywhere, tests and
  helper scripts included. Sphinx-style docstrings without `:type:` or `:rtype:`.
- Pydantic 2.13+ for data structures. SQLAlchemy 2.1+ for every interaction with SQLite.
- pytest 9.2+, pytest-cov 7.1+ and hypothesis 6.170+. Code is written test-first. CI fails
  under 90% branch coverage and tests Python 3.15 on Ubuntu, Windows and macOS.
- Strict QA tooling modelled on the owner's `stratified-packager` and `postgis-with-extensions`
  repositories, listed under *Tooling* below.
- A `justfile` offers the common recipes, but the application never depends on `just`.
- MIT license. Public repository `ivanlonel/steam-manager`.
- Work lands through pull requests: never drafts, each self-contained with CI able to pass,
  under 2,500 changed lines where that is possible without an arbitrary cut (so the Sourcery
  reviewer can assess it), checked locally first, merged by rebase.

## Approaches considered

How data flows from **sources** to the database:

- **A. The raw archive is the seam (chosen).** A source only stores raw answers in the **raw
  archive**; one loader turns archived answers into rows. A sync, a **rebuild** and a Kaggle
  import share that loader and cannot drift apart, and the loader is tested with no network.
- **B. Load directly, archive on the side.** Fewer steps per sync, but the Kaggle import and the
  rebuild become separate loaders.
- **C. Map answers onto ORM objects and merge them.** Least code; far too slow for a
  200,000-app catalog across more than sixty tables.

The owner chose A because a full catalog takes hours to download and the notebooks found loader
bugs only after the fact (ADR 0002).

Other choices the owner made between alternatives: an own typed Steam client rather than a
third-party library (ADR 0001); SQLite, one database per profile, rather than DuckDB,
PostgreSQL or a shared multi-account database (ADR 0003); a live database refreshed in place
plus the archive, rather than rebuilding everything on each run.

## What the owner decided

### Profiles and settings

- One **profile** per Steam account, identified by its SteamID. A profile owns a database
  (`steam.sqlite`), a **raw archive** (`archive.sqlite`) and a settings file.
- Profiles live under the platform's user-data folder, overridable with `STEAM_MANAGER_HOME`.
  Nothing private is ever written inside the repository.
- A profile has a **home country**, an ordered list of **fallback countries** (default `US`)
  and one language (default English). A fallback country is asked only for apps the home
  country doesn't sell.

The builder's calls (2026-11-28):

- **Data folder:** `STEAM_MANAGER_HOME` when set. Otherwise `%LOCALAPPDATA%\steam-manager` on
  Windows (local rather than roaming: an archive reaches gigabytes; without `LOCALAPPDATA`, as
  under some services, `~\AppData\Local\steam-manager`),
  `~/Library/Application Support/steam-manager` on macOS, and elsewhere
  `$XDG_DATA_HOME/steam-manager`, falling back to `~/.local/share/steam-manager`.
- **Profile folder:** `<data folder>/<steamid>/`, holding `settings.json`, `steam.sqlite` and
  `archive.sqlite`.
- **Settings file:** JSON holding the SteamID, the home country, the fallback countries, the
  language, the maximum ages, `augmented_steam` and `itad` (both off by default; `itad` from
  milestone 2, part 5), and `columns`, the columns chosen for each grid of the web interface,
  written only once a grid has a choice (milestone 3). Only the ages the user
  changed are written, as ISO 8601 durations, so a release's new defaults reach existing
  profiles. A SteamID other than the profile folder's name is refused when the file is read:
  a tool that reads JSON numbers as floating point rounds a SteamID64, and the profile would
  sync another account.
- **Countries** are stripped, upper-cased and refused unless they are two ASCII letters: a
  lower-case `br` would show no prices. The fallbacks drop the home country and repeats,
  keeping the first.
- **Language** is one of Steam's API language codes (the Steamworks language page, 2026-11-28),
  refused otherwise: a typo would silently give English. Malay has a code but no known
  ELanguage number for the store categories, so it isn't offered.
- **Opening a profile** recreates the Steam tables when this release's differ, loads what the
  archive holds that the tables don't (a sync stopped between archiving and loading loses
  nothing), and writes the reports as views.
- **A load with nothing new** returns before reading a stamp (the owner's decision,
  2026-11-28). The Steam tables record the marker of the archive they were loaded from
  (`loaded_archive`), and the load skips when the archive still shows it and the countries
  are the same. The owner chose this over loading only where a command needs it, and over a
  timestamp or a hash as the marker: a timestamp can repeat or go back, and a hash means
  reading the whole archive. The marker is read before the stamps, so an answer archived
  during a load is found by the next one.

### Sources

- **Steam store and community, over HTTPS.** The endpoints and their quirks are listed under
  *Steam endpoints* below.
- **Augmented Steam.** HowLongToBeat forbids automated access: its `robots.txt` disallows its
  API to every client, and its terms ban scraping without Ziff Davis's written permission, so
  the spike of 2026-11-30 stopped there. The owner chose to take HowLongToBeat's times from the server the
  Augmented Steam extension asks, and IGDB's time-to-beat in milestone 2 (2026-11-30).
  - `GET https://api.augmentedsteam.com/app/<appid>/v2`, one request per account app, with no
    key. The server is IsThereAnyDeal's open-source AugmentedSteam_Server. It answers 200 even
    for an app it doesn't know: `family_sharing` true, the three player counts 0, both
    scores `null` inside `reviews`, and `wsgf` and `hltb` `null`. So each of the five
    sections is required: an answer missing one, such as `{}`, is retried like a failed
    request and never archived, and one archived before that is malformed, so the app keeps its
    previous row (milestone 2, part 1b).
  - The server allows 200 requests per IP in a fixed hour from the first (its
    `IpThrottleMiddleware`), a budget the Augmented Steam extension in the user's browser
    shares, then answers 429 with `Retry-After` until the hour ends (the live check of
    2026-11-30: 200 of 3,057). The owner's design (2026-11-30): the step keeps asking until two
    429s in a row; a lone 429's app is asked again after the next app. Two in a row make the
    step wait out the server's hour while the other steps run, then ask again, and stop waiting
    once they have ended. An hour that brings no answer ends the step. The apps not asked wait
    for the next sync, the summary says how many, and the sync exits 0.
    `sync --augmented-all` asks every stale app 18 s apart (3,600 s / 200) and waits for all of
    them, hour after hour; it still waits out a 429, since the browser shares the budget. The
    flag runs the step whatever other steps are named (builder's call, 2026-12-01).
  - Opt-in per profile, since each request tells that server an account app's id: the setting
    `augmented_steam`, or `profile add --augmented-steam`. A plain `sync` skips the step while
    it is off; `sync augmented` exits 1 and names the setting.
  - The account apps include the library and the ignored apps once signed in, private ones too
    (the owner, 2026-12-01): a profile that opted in before signing in asks about them from its
    first signed-in sync. Which apps are private never leaves the profile's folder unasked.
    From milestone 2's part 3 they also include the apps the user gave a tracking status or put
    in a custom list, as the glossary always counted them (builder's call, 2026-12-08).
  - Stored, one row per app in `augmented_app` (the owner, 2026-11-30): HowLongToBeat's times,
    in whole minutes as the server floors HLTB's seconds, and its page; the day's and the
    all-time peak of players; Metacritic users' and OpenCritic's score, verdict and page; the
    Widescreen Gaming Forum's grades and page. A section the server sends as `null` leaves its
    columns blank.
  - Not stored, each named in the loader (builder's calls): `family_sharing`, which the server
    sets for every app it doesn't know, while Steam's *Family Sharing* store category says it;
    and `players.recent`, since Steam's own count is `app.current_players`.
- **IGDB** (milestone 2, part 4), for its users' time to beat, asked with the user's own **Twitch
  app** (the owner's choice of 2026-11-30, since HowLongToBeat forbids automated access).
  - Verified on 2026-12-09 from api-docs.igdb.com and Twitch's docs: `POST https://id.twitch.tv/oauth2/token` with `client_id`, `client_secret` and `grant_type client_credentials` as a form body (IGDB's docs say query string, which would put the
    secret in a URL) answers `access_token`, `expires_in` and `token_type` `bearer`, and no
    refresh token. A token lasts about 60 days, and a Twitch app holds at most 25; more
    deactivate the oldest. IGDB takes `POST https://api.igdb.com/v4/<endpoint>` with an
    Apicalypse query as a text body and the headers `Client-ID`, `Authorization: Bearer <token>` and `Accept: application/json`; it answers at most 500 rows (`limit` defaults to
    10), four requests a second and eight open at once, then 429. `external_games` maps another
    service's id (`uid`, text) to an IGDB `game`, Steam's `external_game_source` being 1;
    `game_time_to_beats` gives a game's `hastily`, `normally` and `completely` in seconds
    and `count`, the submissions behind them. IGDB is free under the Twitch Developer Services
    Agreement; storing its data locally is allowed.
  - The live spike of 2026-12-09 (the plan's Task 1): a form body gets a token lasting 65 days;
    a wrong secret gets 403 and an unknown client ID 400, quoting neither. Of 252 appids, 145
    named one game each, as `{id, name}`, and none named two; their 145 games had 8 times, one
    per game, and a figure IGDB lacks is left out, never `null` or 0. A bad token, or no
    `Client-ID`, gets 401; a malformed query 400 with a list of `{title, status, cause}`.
  - The owner's decisions (2026-12-09): the client ID and secret live in the system's credential
    store, one entry per profile, kept by `igdb keep`, which reads the secret unseen; keeping
    them is the opt-in, and forgetting them turns IGDB off, with no setting. Every catalog app
    is asked, not only the account apps: one request maps 250 appids and tells IGDB nothing
    about the account. The reports show the three times, the submissions and the game matched.
  - A sync asks `external_games` for a batch of appids
    (`fields uid,game.name; where external_game_source = 1 & uid = ("620","440"); limit 500;`),
    then `game_time_to_beats` for the games they name
    (`fields game_id,hastily,normally,completely,count; where game_id = (72,891); limit 500;`),
    skipping it when they name none. Each appid's share of both is one answer, `igdb_app`,
    keyed by appid (builder's call). An answer of 500 rows may have been cut short, so its batch
    is asked again as two halves, down to one appid, whose 500 rows are a failure of that appid
    alone, naming it: the rest of its batch is archived (part 5, 2026-12-11). An answer that
    isn't a JSON list of rows is retried like a failed request, as is one holding a row for an
    appid or game not asked, or whose id is neither text nor a number (part 5, 2026-12-11); a
    batch whose second request fails archives nothing (builder's calls, 2026-12-09).
- **IsThereAnyDeal** (milestone 2, part 5), for the account apps' prices at the stores it follows
  and their lows, asked with the user's own **IsThereAnyDeal key** (the owner's choice of
  2026-11-30).
  - Verified on 2026-12-11 from the OpenAPI document behind docs.isthereanydeal.com (API 2.11.0):
    the server is `https://api.isthereanydeal.com`, and an endpoint that needs a key takes it as
    the query parameter `key` or the header `ITAD-API-Key`; steam-manager sends the header only,
    so the key never sits in a URL. `POST /lookup/id/shop/<shop>/v1` takes a JSON array of the
    shop's ids, such as `["app/220"]`, and answers an object mapping each to a game id (a UUID)
    or `null`. `POST /games/prices/v3` and `POST /games/historylow/v1` take a JSON array of 1 to
    200 game ids and `country`: the first answers each game's `historyLow` (`all`, `y1`, `m3`)
    and its `deals`, the second each game's `low`, with its store, price, regular price, cut and
    timestamp. A price is `{amount, amountInt, currency}`. An account with a verified email may
    send 1,000 requests in five minutes, then gets 429 with `Retry-After`. The terms allow
    personal use and storing part of the data; an app should name IsThereAnyDeal or its API, and
    must not imply affiliation, change the data (the links' affiliate tags included) or compete
    with it.
  - The live spike of 2026-12-12 (the plan's Task 1): Steam is shop 61. The lookup took 200, 500
    and 1,000 ids, and answered exactly the ids asked; `prices/v3` refuses 201 with 400. A wrong
    key, or none, gets 403 from `prices/v3`, with `{status_code, reason_phrase}`, while the
    lookup answers 200 to either. `prices/v3` leaves out a game with no deal (about one in ten),
    and `historylow/v1` a game with no low. No answer mixed currencies, and none held a voucher by
    default. `amountInt` is `amount` × 100 for most currencies, but equal to it in yen, won and
    rupiah. The deal links are `itad.link` redirects tagged with the key's app. No answer had
    rate-limit headers.
  - The owner's decisions (2026-12-11): the key lives in the system's credential store, one
    entry per profile, kept by `itad keep`, which reads it unseen. The setting `itad`, off by
    default, turns the step on, and a sync asks only with both, since each request tells
    IsThereAnyDeal, under the user's key, which apps the account cares about. The account apps
    are asked, not the catalog. The figures: the best deal now (store, price, regular price, cut
    and link), the historical low (price, regular price, cut, store and date), and the 1-year and
    3-month lows.
  - A sync asks a batch of 200 appids, the prices' maximum, in three requests (builder's calls,
    2026-12-11): the lookup of `["app/620", …]` at shop 61, then `prices/v3` and
    `historylow/v1` with `country` the home country, for the distinct games found, skipped when
    it found none. Each appid's share of the three is one answer, `itad_app`, keyed by appid in
    the home country. A lookup answer that isn't an object with exactly the ids asked, each
    mapped to a text or `null`, and a prices or historical-low answer that isn't a list of
    objects whose `id` was asked, are retried like a failed request and never archived; a game
    missing from an answer is allowed. The requests come 0.5 s apart, 600 in five minutes, which
    leaves room under the limit for other tools sharing the key. A 403 from either of the last
    two ends the step, the key refused; the batches already archived stay.
- **Kaggle files.** `catalog import <folder>` reads a local folder holding the output of the
  owner's public `steam-games` notebook, as downloaded, and archives its answers under the
  source `kaggle`:
  - `steam_games_raw.jsonl.gz`, required: one line per app, an object with `appid`,
    `store_item`, `is_listed` and `store_country`. Each line's `store_item` becomes a
    `store_item` answer,
    keyed by the appid in its `store_country`. `is_listed` isn't stored: `app.is_listed`
    follows the profile's own listings (the owner, 2026-11-29). A line that isn't such an object
    (not JSON, no `store_item`, an `appid` that isn't its item's `id`, a `store_country` that
    isn't two capital letters) is named and skipped. A line's other fields are reported as
    unknown, as `steam_games_raw.<name>`.
  - `steam_games.csv`, optional: each row whose `counts_exact` is `True` and `review_count`
    above 100 becomes a `review_totals` answer, keyed by appid, holding the row's `positive`
    and `negative` as written. Up to 100 reviews the store item gives the counts exactly, and an
    estimated row adds nothing. A row whose `counts_exact` is neither `True` nor `False` is named
    and skipped. The table is read whole before anything is archived, so one that can't be read, or
    lacks one of those columns, refuses the import.
  - `steam_lookups.json` isn't read: a sync's `lookups` step names the tags and categories in
    two requests, and its `genres` step the genres the imported apps reference (the owner,
    2026-11-29).
  - **Dating:** the lines carry no fetch time, so every imported answer is dated by the time
    the raw file's gzip header records. The notebook writes that header when it begins the
    file, before its fetches, so the dating errs old and a fetch made since always outranks the
    import. A download sets the files' own times to the download, which would date answers
    weeks old after a fresh sync. A raw file whose header holds no time, or a time in the
    future, which would outrank every fetch to come, is refused; one cut short ends the import,
    and the batches already archived stay (builder's calls; part 1b, 2026-12-02).
  - Answers are archived 1,000 at a time, then loaded. Importing the same files again replaces
    no answer.
- **Steam client protocol**, implemented in-house: the sign-in first, ahead of milestone 5 (the owner,
  2026-12-23), then licenses, what their packages hold, and app info in milestone 5.
- Steam Spy is never contacted. Delisted appids are known from: appids already seen (never
  forgotten), the account's lists, an imported Kaggle catalog, and later the account's licenses.

### Catalog depth

- By default the **catalog** is light: every app the home and fallback stores list gets a
  **light entry**, and the **account apps** plus the apps they reference get a **full entry**.
- The full catalog is an explicit, resumable command, or a Kaggle import.
- Exact positive and negative review counts are fetched for apps above 100 reviews (below that
  they follow exactly from Steam's truncated percentage): for account apps by default, for the
  whole catalog on request, largest first.

### The account (milestone 2)

- Sign-in by QR code, by pasted web token, by username + password + Steam Guard, or not at all
  (a SteamID or profile URL gives public data only).
- The refresh token is kept in the operating system's credential store and nowhere else.
- A **tracking status** is one-or-none per app, from a customizable set whose defaults are
  backlog, playing, played, dropped and on-hold. It keeps the date the user last changed it:
  the local date, as `YYYY-MM-DD`, and setting the status an app already has keeps it
  (builder's call, 2026-12-08).
- A **custom list** is a named set of apps; an app can be in many. A list exists on its own,
  and stays while empty until it is deleted (the owner, 2026-12-08).
- An app can have a tracking status, or be in a custom list, before any sync has fetched it. It
  is an account app, so the next sync fetches it (the owner, 2026-12-08).

A profile signs in as a Steam client, as ArchiSteamFarm does (the owner, 2026-12-23; ADR 0007): the
calls below go to one of [Steam's client servers](#transport), in protobuf. Until then it signed in
as the mobile app, with the same methods over HTTPS, so what milestones 2 and 4 checked live they
checked that way. The client's sign-in was checked live from 2026-12-23 to 2026-12-27: one sign-in by
QR code, every read below but a game's notes, which the account checked has none of, a signed-in sync
a day for three days, and an app put on the wishlist and taken off again. Its password sign-in, its
sign-out and the other Steam writes weren't tried as a client: the answers given for them are the
mobile app's.

- **QR sign-in** (checked on 2026-12-01, and as a client on 2026-12-23):
  `Authentication.BeginAuthSessionViaQR` takes `website_id` `Client` and `device_details`:
  `device_friendly_name` `steam-manager`, `platform_type` 1, the Steam client, and `os_type`, the
  system's number at Steam (`EOSType`). It answers `client_id`, `challenge_url`, `request_id` and
  `interval` (5 s). `PollAuthSessionStatus` (`client_id` and `request_id`) is asked every interval.
  While nobody has approved, it answers only `had_remote_interaction`. About every 20 s it adds a
  `new_challenge_url` and a `new_client_id`, which later polls send. Once approved, it answers
  `refresh_token`, `account_name` and `access_token`, of which the last isn't used.
- **Password sign-in** (milestone 2, part 2; checked on 2026-12-06): `GetPasswordRSAPublicKey`
  (`account_name`) answers `publickey_mod`, `publickey_exp` (hexadecimal) and `timestamp`. The
  password goes encrypted by that key, padded by PKCS #1 v1.5, in base64.
  `BeginAuthSessionViaCredentials` takes `account_name`, `encrypted_password`,
  `encryption_timestamp`, `persistence` 1, and the QR sign-in's `website_id` and `device_details`;
  a mistyped password gets EResult 5. It answers `client_id`, `request_id`, `interval` (5 s),
  `steamid` and `allowed_confirmations[]`, each a `confirmation_type` (`EAuthSessionGuardType`: 1
  none, 2 an emailed code, 3 the mobile app's code, 4 an approval in the app, 5 an emailed link).
  `UpdateAuthSessionWithSteamGuardCode` (`client_id`, `steamid`, `code`, `code_type`) answered a
  wrong code 88 (an email's gets 65, by node-steam-session) and the right one 29
  (DuplicateRequest), the mobile app having seen the sign-in; the QR sign-in's poll then gave the
  tokens.
- **Logon:** a sign-in is renewed and ended over a connection its account is logged on to. The
  logon holds the fields ArchiSteamFarm's does, no more and no fewer (the owner, 2026-12-23; read
  that day in its 7.0.0.12 and in SteamKit, which writes them). As in ArchiSteamFarm's, its header
  names no account (SteamID 76561197960265728): the body says whose it is. It holds the refresh token,
  as its `access_token`; the `account_name` the approval gave, without which nothing logs on; and
  the `cell_id` Steam last gave (*Keeping it* below), 0 before any. An approval that gives no name is
  refused, since not even its end could be asked for:
  `Steam approved the sign-in without naming its account, so it can't be used: remove steam-manager from the account's authorized devices on Steam`. The other fields are
  ArchiSteamFarm's defaults, such as `ui_mode` 0 and `gaming_device_type` 1, but for
  `client_language`, always `english`, and for what tells this program apart. That is
  `steam-manager` as its `machine_name`, and a `machine_id` of three hashes of the profile's
  **machine ID** (*Keeping it* below), in the form node-steam-user gives one made up. Its logon ID
  is the machine ID's CRC-32: Steam ends an account's session when another logs on with the same
  logon ID, and neither the Steam client nor ArchiSteamFarm has this one. The sign-in is over when
  Steam refuses the logon, or the renewal, with 5 (InvalidPassword), 15 (AccessDenied), 26
  (Revoked), 27 (Expired) or 121 (InvalidSignature). Any other refusal is an error that keeps it:
  `Steam refused the logon (EResult <n>)`, or, for 84 (RateLimitExceeded) and 87
  (AccountLoginDeniedThrottle), `Steam refused the logon after too many attempts (EResult <n>)`.
  One with 73 (AccountLockedDown) tells of *a locked account*, below.
- **Tokens** are JWTs. A client's refresh token has the audience `client`, `derive`, `renew` and
  `web` and, by its own dates, lasts about 210 days, as the mobile app's did. Its access token has the
  audience `client` and `web` and lasts a day (both read on 2026-12-23). `GenerateAccessTokenForApp`
  (`refresh_token`, `steamid`, `renewal_type`) answers a new one, and since 2025-04-30 a client gets
  it only over a connection it is logged on to (DoctorMcKay/node-steam-session).
- **Replacing the refresh token** (milestone 2, part 1c): with `renewal_type` 1 (`Allow`; 0 is
  `None`) the answer can also hold a new `refresh_token`. Checked on 2026-12-04: Steam accepts 1
  for a sign-in just made and gives it no new token, at once or a minute later; nor did a client's
  get one from three renewals in its first three days (2026-12-26). When it gives one
  is up to Steam: "nearly expired", says node-steam-user's documentation, and node-steam-session's
  adds that the old one then stops working. Neither was seen here yet.
- **Sign-out:** `RevokeToken` (`token` the refresh token itself, `revoke_action` 1) answers EResult
  1, and renewing then gets 15 (checked on 2026-12-02). `signout` logs on with the sign-in, then
  asks it. A logon refused because the sign-in is over leaves nothing to end, so the sign-in is
  forgotten; any other refusal, of the logon or of the revocation, keeps it. `RevokeRefreshToken`
  wants a numeric `token_id` (fixed64), which a token's `jti` (`9999_9999AA9A_99999`) isn't: sent
  the `jti`, it answers 8 and the sign-in goes on. It worked once in the spike, and not again.
  `EnumerateTokens` lists the account's sign-ins with numeric ids, the caller's as
  `requesting_token`.
- **A locked account** renews nothing until the lock is lifted, and its sign-in is kept
  ([*Licenses and app info*](#licenses-and-app-info-milestone-5) says how a run tells one).
  `signout` asks for the revocation all the same.
- **Reading:** the access token reads every method in *Signed in* below as the `access_token`
  parameter, and the store's userdata as the cookie
  `steamLoginSecure=<steamid>%7C%7C<access token>`. A client's access token reads each of them
  (checked on 2026-12-23), as the mobile app's did, but for a game's notes, which neither was tried on.
  A refused token gets a 401 from the Web API, but a 200 with empty lists from the userdata (seen in
  milestone 2).
- **Keeping it** (builder's calls, 2026-12-01 and 2026-12-23): up to four entries per profile in
  the credential store, whose user name is the SteamID64. Nothing else is written anywhere, and no
  token, machine ID or account name is printed. A credential store's own error message is never
  shown, only its kind, since it could quote what it was given.
  - Service `steam-manager`, the sign-in:
    `{"token": …, "renewable": true|false, "account_name": …}`, the refresh token of a QR or
    password sign-in and the name its approval gave, for its logons; or a pasted token, with an
    empty name, which serves until it expires. An entry without a name reads as one with an empty
    name: earlier versions kept none.
  - Service `steam-manager-access`, the access token the last renewal gave, so that a day's runs
    log on once. It serves while it lasts six more hours, longer than any signed-in part of a sync,
    and while Steam takes it: one small request asks first (`GetPrivateAppList`), so a sign-in
    ended at Steam is noticed at once. A 401 or a 403 there leads to a renewal; any other failure
    is the run's, with no logon. Keeping a sign-in and forgetting it both drop this token first.
    One the store fails to keep serves its run alone, with a warning.
  - Service `steam-manager-machine`, the machine ID: 32 random characters, made once, before the
    first sign-in begins, by which Steam tells this computer from the account's others. It stays
    after a sign-out, as the computer does, and goes with `profile remove`.
  - Service `steam-manager-cell`, the **cell ID**: Steam's number for the area this computer
    connects from, as the last renewal's logon was answered. The next logon names it, and so does
    the request for the servers it can go to. It stays and goes as the machine ID does. An entry
    that can't be a cell ID counts as 0. One the store fails to keep costs a warning, and neither
    the access token nor the run.
- **Renewing it:** a run that needs the sign-in takes the kept access token, or logs on and renews
  one from the refresh token; the rest of this document calls both renewing the sign-in. A renewal
  lets Steam replace the refresh token, and the run keeps the new one before it goes on (part 1c),
  so `signout` ends whichever is current. The same token given back is no new one. A new token the
  store fails to keep is revoked at Steam, as best it can. So is one whose old token the store no
  longer holds: a `signout`, a `signin` or another sync of the profile ran during the renewal, and
  the sync goes on with what the store holds now. No lock guards the instant between that check and the write, since a replacement is so
  rare: a command that writes in it is undone. Two syncs renewing at once can also leave a token
  that Steam has replaced since, and the next sync then says to sign in again.
- **An earlier version's sign-in** (the owner, 2026-12-23) is one whose refresh token isn't a
  client's, or can't be read, or is kept without its account's name. It is never used again, and
  nothing is sent to Steam with it, not even to end it. A run that needs a sign-in says
  `the sign-in kept is an earlier version's, which steam-manager no longer uses` and to run
  `signin`. `signin`, `signout` and `profile remove` forget it, and say
  `Forgot an earlier version's sign-in, which Steam may still accept: remove that steam-manager from the account's authorized devices on Steam.`
  A pasted token an earlier version kept still serves.
- **Pasted token** (checked on 2026-12-02): `store.steampowered.com/pointssummary/ajaxgetasyncconfig`,
  whose `webapi_token` the account-data notebook used from 2026-11-05, now serves the points
  history page. The store's `steamLoginSecure` cookie, `<steamid>%7C%7C<token>`, holds a token of
  audience `web:store` that lasts about 24 hours from when the browser got it, and
  `GetOwnedGames` reads with it.

### Exports

CSV, JSON, TSV and JSON Lines in the core; Parquet and Excel behind optional install extras:
`steam-manager[parquet]` (pyarrow) and `steam-manager[excel]` (XlsxWriter). Any table or
report can be exported. The web interface adds a button that copies TSV.

The builder's calls (2026-11-29):

- Only a name the database holds as a table or a view is exported, so no other text reaches a
  query; any other is refused with the names there are.
- `export` writes CSV to standard output, unless `--format` names another format. A file's
  extension picks its format, and `--format` wins; a file whose extension names no format, such
  as `.xls`, needs `--format`. Parquet and Excel need a file. What opening the profile loaded
  goes to standard error, so a piped export stays clean. A reader that stops early, as `| head`
  does, ends the export with code 1 and no error.
- A file is written beside its target, in a part file of its own export's, and moved over it once
  whole: a refused or failed export, or Excel holding the file open, leaves an earlier export in
  place, and two exports to one file never share a part file. A killed export leaves its part
  file: the next export to the same file deletes those over a day old. A folder as the output is
  refused, and so is a format whose extra isn't installed, or is installed but can't be imported,
  before the profile opens (part 1b, 2026-12-02).
- Excel: an export past a sheet's 1,048,575 rows below its header is refused before anything
  is written, never cut short. Text past a cell's 32,767 characters is cut, and a warning counts
  the cells cut; text stays text, never a formula or a link.
- Parquet is built from the rows in memory: a full catalog's fit. A column no row fills takes
  its declared type (`INT` an integer, `REAL` a float, the rest text), so the file's schema
  doesn't change once a row does (2026-12-06).
- JSON and JSON Lines escape text outside ASCII: a raw U+2028, which some store names hold,
  breaks a line for some JSON Lines readers.

### The web interface (milestone 3)

`steam-manager web` serves every profile's reports and tables in the browser, on this computer
alone. It needs the `web` extra, `steam-manager[web]` (FastAPI, Jinja2 and uvicorn).

The owner's decisions (the interview of 2026-12-12):

- What the browser is for: browsing and filtering the reports; organizing apps (tracking statuses,
  custom lists); running syncs, sign-in, keys and profiles; charts. Also syncing chosen apps on
  demand: one app, a list's apps, or a search's results.
- Reach: this computer only, on `127.0.0.1`, with no password.
- Five parts, in this order: browsing; organizing from rows, in bulk on a selection or a search;
  syncs from the browser with progress, and syncing chosen apps on demand; sign-in, keys and
  profiles; charts.
- Each report or table opens in a grid, Tabulator's, vendored: the owner chose it over pages the
  server draws. A Tables menu reaches every table of the database.
- Filtering as DBeaver has it: the filter is a SQL condition the user can type, and a filter
  under each header, shaped by the column's type, adds its SQL to that condition, joined by AND.
  The condition goes in parentheses first when it holds an OR outside parentheses, strings and
  quoted names. Text columns filter by "contains"; numbers and dates by a range; flags by yes or
  no; lists (genres, store categories, custom lists) by "contains" too.
- An ORDER BY box beside the filter. A header click moves its column to the front of the box,
  ascending, then descending, then out of it; the other keys keep their order.
- Each grid opens on default columns, and a chooser shows or hides any column; the choice is kept
  in the profile.
- Clicking an app opens a page of everything the database holds about it; the browser loads its
  images from Steam's servers.
- Download writes what the grid shows (the rows its filter keeps, in its order, with its
  columns) in any of the export formats.

The builder's calls (2026-12-12):

- The command opens every profile first, as other commands do, which loads what each archive
  holds that's new and writes the views, then serves them through read-only engines. The server
  writes only the user's own tables, through a second engine per profile (part 2), and, from the
  Profile page (part 4), the views for a new home country, `settings.json` and the credential
  store, and, from the Profiles page and a profile's *Remove* (part 4), the profiles it adds and
  removes, and, from the *Cloud copies* page, the copies and what their exports and imports change
  here (cloud copies, part 4). It holds no archive: a sync it runs (part 3) opens the profile, archive included, in the run's own thread,
  and closes it when the run ends. A profile `profile add` creates while it runs shows after a
  restart; one the browser adds shows at once (part 4).
- It binds `127.0.0.1` itself, on port 8765 by default (`--port`, from 0 to 65535; 0 lets the
  system choose), and hands the socket to uvicorn: a taken port is refused, `port <port> is taken: choose another with --port`, and one the system keeps from the program, `port <port> is refused to this program: choose another with --port`, before any profile opens. The browser opens once the server answers, unless
  `--no-browser`. Without the extra, the command exits 1 with `the web interface needs the web extra: install steam-manager[web]`.
- The grid shows values as stored: `price` in whole units and the `*_in_cents` columns in cents,
  IsThereAnyDeal's amounts as sent, dates as text, so what the user sees is what their SQL
  compares. Pages hold 25, 50, 100 (the first), 250, 500, 1000, 2500, 5000 or 10000 rows, or every
  row the filter keeps (All, size 0 in the address and the request), the server counting the rows
  for each (owner's decision, 2026-12-15). All runs under the same time limit as a page, and is
  refused, with what to do, when its rows times its columns pass 5 million values: the query's
  limit ends before the answer is built, and every column of `v_games` was 1.6 GB of JSON, more
  than a browser reads (builder's calls).
- The user's SQL runs in layers of safety: a filter or an order holding a `;` outside strings and
  comments, unbalanced parentheses, or an unterminated string, quoted name or comment is refused
  with the reason; each runs on a line of its own inside parentheses; the connection is read-only
  (`mode=ro` and `PRAGMA query_only`); while it runs, SQLite's authorizer allows nothing but
  reading, and a query still running after 10 s is stopped with `the query took longer than 10 s`. One value is capped at 16 MiB (`SQLITE_LIMIT_LENGTH`), refused with SQLite's `string or blob too big`, so a step that builds one, such as `randomblob`, can't run long past the limit; a step that only compares values, such as `instr` over two large ones, still can. The largest value on the owner's copy was 32 KB (2026-12-13). SQLite's own message reaches the user for any other error. A filter may still read any
  table of the same database: the user's own data, in their own browser.
- A table or report name in an address reaches SQL only once the database is found to hold it,
  and every name is quoted.
- Requests from elsewhere: one naming another host than `127.0.0.1` or `localhost` is refused,
  which stops DNS rebinding. One another site's page has the browser send (`Sec-Fetch-Site`
  `cross-site` or `same-site`) is refused unless it opens a page, as following a link does: a
  GET runs the user's SQL, and a page that could fetch it could time it. A download is refused
  even then: its query may run for minutes. One that could change
  something (any method but GET and HEAD) is refused unless its `Origin` is the server's own.
  Every answer is for this origin alone (`Cross-Origin-Resource-Policy: same-origin`) and sends
  `Content-Security-Policy: default-src 'self'; img-src 'self' https:; object-src 'none'; frame-ancestors 'none'`,
  and a page passes its data to its script as JSON, never as inline script, so text from a store
  or a filter can't run as script.
- The default columns: about a dozen for each report (`DEFAULT_COLUMNS` in
  `browse/grid.py`); a grid with no defaults shows every column. The `package` table's are all but its
  contents, a long JSON object (milestone 5, part 2). A column's kind, which shapes
  its header filter, comes from the report's or the table's type: a flag, a number, a list
  (`genres`, `store_categories`, `custom_lists`, `wishlist_categories`, `library_collections`,
  `tags`, `applied_tags`, `interface_languages`, `full_audio_languages`, `subtitle_languages`) or
  text.
- Header filters: each writes its SQL into the filter box, joined by AND, and applies the box, so
  the box stays the grid's one filter. Text finds the value with `LIKE … ESCAPE '\'`, its `%`, `_`
  and `\` escaped, or compares it as text when it starts with `=`, `<>`, `!=`, `<`, `<=`, `>` or
  `>=`, which gives ISO dates a range. A number takes one of those operators, or `=` when none,
  and a number as SQLite reads one; anything else is refused. A flag offers yes, `= 1`, and no,
  `coalesce(column, 0) = 0`. A list takes one of its names, which `json_each` finds in its JSON
  array. A list's names are the column's distinct values, read under the same guard and time
  limit as a page.
- The column chooser: a Columns list shows, hides and orders the columns, as dragging a header
  does. A page carries only the shown columns, and the appid when the grid organizes apps, each
  in a `columns` parameter of its own; a name the table lacks is refused, since SQLite would
  read it as a string. Showing a column reads the page again (owner's decision, 2026-12-15).
  Each change is kept in `settings.json`'s `columns`, by grid and only for grids the user
  changed: which columns show and their order, not their widths. An empty choice forgets the
  grid's entry. The file is replaced through a temporary one in the same folder, synced to disk
  first, so a save that fails leaves the old one whole. On Windows a file being read can't be
  replaced, and one being replaced can't be read, so a read or a save tries again for up to a
  second (`REPLACE_SECONDS`); elsewhere a refusal, as a read-only file's, is final at once.
- The app page: every table of the Steam and user schemas that names an app, by an `appid`
  column or a foreign key to `app.appid`, gives a section of its rows naming the app, in key
  order, the app's own row first; a table naming apps in two columns gives one for each, so a
  DLC's page shows the app listing it. A row of the app's own, by its `appid`, shows only in
  that column's section, though it names the app in another column too (48 apps on the owner's
  copy are their own `parent_appid`). Another app's `app` row, such as a DLC naming its game in
  `parent_appid`, shows only `appid`, `name` and `type`: its page has the rest, and a game's
  page listed 333 children whole. A table keyed by an offer (`offer_price`,
  `offer_discount`, `offer_category`, `offer_content_descriptor`) gives a section of the rows of
  the offers the app's store page sells, which `app_offer` lists, so the page shows the app's
  prices. A table with a `packageid` and no appid (`license`, `package`) gives one of the packages
  that hold the app, which `package_app` lists (milestone 5, part 2). An app no table names answers 404.
  One row shows as names and values, several as a table, and every column whose name ends in
  `appid` links to that app's page, in the grid too. The images are addressed on Steam's image server,
  `https://shared.akamai.steamstatic.com/store_item_assets/` (checked 2026-12-12), followed by the
  path the tables hold: `app_asset`'s `header` file in the app's asset folder, and each
  `app_screenshot`'s filename, the mature ones included, after the others. IsThereAnyDeal's best
  price is linked only when its address is `https://`.
- Download: the rows the grid's filter keeps, in its order, with the columns it shows in their
  order, in any export format, as `<grid>.<format>`. The user's SQL runs under the page's guard
  with a limit of 300 s instead of 10 (`DOWNLOAD_SECONDS`), since a whole export outlasts a page
  (the 224,725 rows of `v_games` took about 4 s, 2026-12-12), into a temporary file the answer
  then streams. Another site's page can't start one, even by navigating to it: a download with
  `Sec-Fetch-Site` `cross-site` or `same-site` answers 403. A refused filter, a missing extra or more rows than an Excel sheet holds answers
  400 with the reason, which shows under the boxes.
- Tabulator 6.7.1's release files live under `web/static/vendor/tabulator/`, byte for byte, with
  their license and checksums; the hooks skip them, and updating them is a pull request of its
  own, by hand.

The owner's decisions for part 2, organizing apps (2026-12-13):

- A grid's rows are ticked in a column of their own, with Shift+click ranges; turning the page
  clears the ticks, as showing a column does, which says so: `Showing <column> read the page again: the ticks are cleared.` A separate choice acts on every row the grid's filter keeps.
- A tracking status or custom list named for the first time is created on the way, in the
  browser only: the commands still refuse it.
- A change to every row the filter keeps says how many apps it changes and asks first; ticked rows
  change at once.

The builder's calls for part 2 (2026-12-13):

- The server writes the user's own tables, and nothing else, through the functions the
  `tracking` and `lists` commands call, each change one transaction that takes the write lock
  first, dated by the local date. Reads stay on the read-only engine. A change that waits more than
  SQLite's 5 s for a sync's load answers 409 with the commands' sentence,
  `another program is writing this profile's files: try again once it ends`, and changes nothing.
- `POST /p/<steamid>/organize` takes JSON: an action (`set-status`, `clear-status`, `add-to-list`,
  `remove-from-list`), the status or list, and either the ticked appids or the grid's name and its
  applied filter. Names travel in the body, never in an address, and lose the spaces around them; a
  control character is refused, as the commands refuse it.
- Every row the filter keeps means the distinct positive integer `appid` values the applied filter
  keeps, what the grid shows, never text typed but not applied, found under the page's guard and
  10 s limit. The filter runs once to ask and again to change, since a sync's load can change the
  rows in between, and the answer to the second says what it changed. A grid without an `appid`
  column offers no Organize menu, and a request naming one is refused.
- Every write names at most 500 apps per statement, under SQLite's limit on bound values.
- A tick adds its row to the others, and Shift+tick ticks or unticks the rows from the last box
  clicked: neither of Tabulator's selection modes does both, so the grid routes clicks on rows
  itself, and a click on a cell ticks nothing. After a change, the grid reloads its page and clears
  the ticks.
- Every address naming a grid is percent-encoded, so a table named with `?` or `%` loads, and the
  page size survives Apply, in the address.
- An app's page organizes its one app, at once, through the same route as ticked rows: its status
  set or cleared, and its lists, each a form.
- The Statuses and lists page (`GET /p/<steamid>/statuses-and-lists`) changes the sets through
  `POST` routes of their own, `/p/<steamid>/statuses/{add,rename,move,remove}` and
  `/p/<steamid>/lists/{create,rename,delete}`, each a JSON body naming the status or list, which answer 204, or
  400 with the reason, or 409 when busy. Removing a status apps have needs the status they move to;
  deleting a list that holds apps asks first, with the command's question. Moving a status up or
  down (`statuses.move`) is the browser's alone, until someone asks for a command: it swaps the
  status with the one beside it, in order, past any gap a removed status left.
- The pages' forms post JSON through `forms.js` and then reload, the focus going back to the button
  used, to another in its row when that one is now disabled, or to the first control of its
  section when the change took its row away or renamed it. Each row's buttons name the status or
  list they act on, for a screen reader.

The owner's decisions for part 3, syncs from the browser (2026-12-13):

- The browser starts `sync`, with its steps and options (`--force`, `--catalog-reviews`,
  `--augmented-all`), and `catalog fetch --full`, but not `catalog import`.
- Syncing chosen apps on demand asks every source the profile uses about them, IGDB too, which
  then learns which apps were chosen.
- Chosen apps are always fetched again, whatever their answers' age.
- Only the chosen apps are fetched, not the apps they reference (DLC, parent, demos).

The builder's calls for part 3 (2026-12-13):

- One run at a time in the whole server, whatever the profile: each run opens its own transport,
  and two would double the requests to Steam's hosts. A start while one runs answers 409,
  `a sync or a Steam write is already running for <steamid>: wait for it to end, or stop it`. A sync
  from the command line isn't prevented, as before. Exports and imports of cloud copies ask other
  hosts, so they are runs of a second kind, one at a time too, beside these (cloud copies, part 4).
- A run lives in the server, not in the page. It runs in a thread of its own with its own event
  loop, so the server keeps answering through a load of minutes, and it runs `run_sync` or
  `run_full_catalog`, as the commands do, with the command's context: it renews the sign-in and
  reads the keys as `sync` does. Closing or
  reloading the page leaves the run going, and the Sync page shows it again. The server keeps
  each profile's last run until the next one or a restart.
- Stop (`POST /p/<steamid>/sync/stop`, which answers 204, or 409
  `nothing is running for <steamid>`) cancels the run's task as Ctrl-C does: a load under way
  ends first, and what came is archived. The run then says
  `Stopped. What it fetched is archived; the next sync, or the next start of steam-manager web, loads it.`
  The server's shutdown stops a running sync the same way and waits for its thread, and so does
  the `web` command once the server ends without its shutdown, as a second Ctrl-C ends it.
  Either first logs the warning `Stopping what runs for <steamid>: a load under way ends first`,
  which the console shows. A run's thread
  is never a daemon, though the server's workers that start it are, so the process waits for it.
- An error any command can meet, or one of the user's own data, ends a run as it ends the command:
  code 1 and its `error:` line, advice included, such as
  `another program is writing this profile's files: try again once it ends` while a
  sync from the command line loads, never the database's own text, which holds the SQL. Another
  error, a bug, ends the run `failed`: the page says `The sync failed: <type>: <message>`, and the
  traceback goes to the server's log. The page never waits forever.
- Routes: `GET /p/<steamid>/sync` serves the page. `POST …/sync/run` takes `steps` (none for
  every one), `force`, `catalog_reviews` and `augmented_all`; `POST …/sync/catalog` takes
  `force`, and the page asks first, `Fetch a full entry for every app the catalog lists? It takes hours.`
  Each start answers 202 with the run's state. `GET …/sync/progress` answers
  `{"state": "idle"|"running"|"ended"|"stopped"|"failed", "what", "parts", "code", "summary", "notes", "running"}`,
  each part with its `name`, `done`, `total`, `failed` and `ended`. `code` is the command's exit
  code once the run ended by itself, `summary` the lines the command prints to standard output,
  and `notes` its `error:` and `warning:` lines, advice included. `running` is the SteamID64 of
  the profile whose run goes on, whichever profile asked, as text (a JavaScript number rounds
  it), or `null`. The page asks once a second while a run goes on, with one timer; while another
  profile's run goes on, it says `A sync or a Steam write is running for <steamid>.` and its starts
  wait. After
  *Stop*, the button reads *Stopping…* until the run ends (milestone 3, part 4).
- The page shows each part as a `<progress>` named by the part (`aria-label`), without a value
  while its total is unknown, and its count as the command's plain lines say it. A part without a
  total that has counted nothing shows no count while it runs.
- Chosen apps (`POST …/sync/apps`) are named as organizing names them: `appids` for ticked rows,
  or `grid` and `where` for every row a filter keeps. While a run goes on, the start answers 409
  before the filter is read. No app answers
  `{"apps": 0, "message": …}`; a search asks first,
  `Sync <n apps>, every one the filter keeps? It asks every source the profile uses about each again.`,
  and starts once sent again with `apply`. The run, `what` `apps`, is `run_sync` with the
  per-app steps, forced; since milestone 4, part 4, it renews the sign-in, for `applied-tags`. The grid offers
  a Sync menu wherever it offers Organize, and an app's page a *Sync this app* button; each opens
  the Sync page once the run starts. Chosen apps from the command line wait until someone asks.

The owner's decisions for part 4, sign-in, keys and profiles in the browser (2026-12-14):

- Sign-in: the browser offers the three ways `signin` has, the QR code, the account name and
  password with Steam Guard, and a pasted token, and signs out.
- Keys: the browser keeps and forgets both the Twitch app and the IsThereAnyDeal key, each
  checked by its service first, as the commands do, and turns the `itad` setting on and off.
- Profiles: the browser adds a profile, served at once, edits a profile's settings (countries,
  language, the opt-ins, the maximum ages) and removes one, asking first; and `steam-manager web`
  starts with no profile, offering to add the first.

The builder's calls for part 4 (2026-12-14):

- A Profile page, `GET /p/<steamid>/profile`, which every page's profile nav links, shows the
  profile's folder and the lines `profile show` prints for the sign-in, IGDB, IsThereAnyDeal and,
  since part 4 of the cloud copies, Notion and Google Sheets, without the command a line advises: the
  page holds what it would run. Its forms post JSON and
  each answers `{"message": …}`, which the page shows once it reloads, or `{"error": …}`.
- Settings (`POST …/settings`): one form, of the home country, the fallback countries (typed,
  separated by commas or spaces), the language (a list of Steam's codes), Augmented Steam and
  IsThereAnyDeal (boxes, ticked meaning on), and a maximum age per kind as an ISO 8601 duration,
  empty for the default, which the box shows as its placeholder. `Settings` validates it, and a
  refusal (400) names each field as `profile add` does, such as
  `home_country: Value error, a country is two letters, such as BR, not 'B'`; nothing is saved.
  The save first writes the views for the home country it saves, through the profile's writer,
  all at once: while another program holds the database, it answers 409 with organizing's
  message and saves nothing. A settings file that can't be replaced answers 500,
  `can't save <file>: <reason>`, and the views go back to the country the file names. Any page or
  request that can't read or save the settings answers 400 with such a reason (milestone 4, part 3). Saves and the column chooser share one lock, since both rewrite `settings.json`, as do the presets, a
  ranking sent and the cloud copies, an export's own thread included (cloud copies, part 4); and
  the server serves the new settings at once. It answers `Saved the settings.`
- Keys: `POST …/igdb/keep` takes `client_id` and `secret`, `POST …/itad/keep` takes `key`, and
  each checks them as its command does, with its refusals, such as
  `IsThereAnyDeal refused the API key (HTTP 403): nothing was kept` (400). They answer
  `Kept the Twitch app: each sync asks IGDB about every app in the catalog.` and
  `Kept the IsThereAnyDeal key.`, followed, while the profile doesn't ask IsThereAnyDeal, by
  ` Turn IsThereAnyDeal on in the settings to have each sync ask for prices.` `POST …/igdb/forget`
  and `…/itad/forget` answer `Forgot the Twitch app.` or `No Twitch app was kept.`, and
  `Forgot the IsThereAnyDeal key.` or `No IsThereAnyDeal key was kept.`, the first followed, while
  the profile asks IsThereAnyDeal, by
  ` Turn IsThereAnyDeal off too, or each sync ends with an error asking for one.` Each *Forget*
  asks first. Keeping one holds the profile while its service checks the key, as a sign-in does, and finds the profile
  once held: a removal is refused until it ends, and a profile removed meanwhile answers 404 and gets no key. Its
  requests are retried once, as a sign-in's are, so a service that is down holds the profile for moments. Only a sync of
  the profile doesn't keep a key out, as nothing removes a profile while its sync runs (milestone 4, part 4).
  Without a credential store, each answers the command's error. Keys and settings
  are not refused while the profile's sync runs: the sync read them when it started.
- Secrets: no password, code, token, client secret or key in an answer, a log line, an error or
  the page after it was sent. FastAPI answers a body it can't read with 422 and its input; the
  server answers 400 instead, its `error` naming each field's place and problem, never its
  input. Secret fields are `type=password` with `autocomplete="off"`, except the Steam password
  (`autocomplete="current-password"`), which the page empties once it is sent, and the service
  account's key, a file the user chooses (cloud copies, part 4). Its box has `autocomplete="off"` too:
  Firefox would otherwise choose the file again after a reload, and a stray *Keep* after *Forget*
  would keep the key again.
- Sign-in (`POST …/signin/qr`, `…/signin/password`, `…/signin/code`, `…/signin/poll`,
  `…/signin/token`, `…/signin/cancel`, `GET …/signin/qr.svg`, `POST …/signout`): the command's ways as a series of
  requests, a poll asking once. What a profile's sign-in asks of Steam goes through one connection, which
  the first request opens; a minute without another, a failure or the server's end closes it, and a later
  request opens the next (the Steam client sign-in; builder's call, 2026-12-23). It leaves Steam's interval
  between two polls, whichever tab sends them. The
  challenge that waits for the account's owner stays in the server's memory, by profile, never a
  token: a new beginning replaces it, an error, the end or a cancel drops it, and a pasted token
  that is refused leaves it. The
  sign-in the profile had ends at the command's moments: before a QR code, once Steam accepts the
  password and offers a confirmation steam-manager can give, and once a pasted token checks out.
  A QR beginning answers `{"state": "scan", "interval", "qr"}`, `qr` being a number no other code had, and its code is an SVG image, black on
  white with its quiet zone, served with `Cache-Control: no-store`. A password answers
  `{"state": "code", "label", "approval", "interval"}`, `label` being the command's prompt for
  the code Steam wants and `approval` what to approve instead, or `null`;
  `{"state": "approve", "approval", "interval"}` when Steam takes approvals alone; or
  `{"state": "waiting", "interval"}` when there is nothing to confirm. A code answers 204, or 400
  `Steam refused that code; try again.`, and the sign-in still waits. The page polls
  (`POST …/signin/poll`) every `interval` seconds Steam gave (5), only when the command would:
  after a QR beginning, after a code Steam accepted, once the user says they approved in the app
  or the email, or at once when Steam takes approvals alone or nothing. A poll answers
  `{"state": "waiting"}`, with the `qr` of the code that waits now (Steam renewed one about
  every 21 seconds, and hadn't ended it after 8 minutes, 2026-12-14): each tab draws it again when the number
  isn't the one it shows, whichever tab's poll renewed it (milestone 4, part 4); the numbers start
  at the server's start in milliseconds, so a server started later never gives one an earlier
  server gave, and a tab left open across a restart never keeps a dead code (cloud copies, part 1);
  `{"state": "waiting", "password": true}` while a password sign-in waits, which another tab may
  have begun: a tab still showing a QR code hides it, says so and polls on (cloud copies, part 1),
  `{"state": "signed-in", "message"}` once the account that approved proves the profile's and
  the sign-in is kept, the first one's message adding what forgetting an earlier version's sign-in says, or `{"state": "cancelled"}` when a cancel dropped it meanwhile, as a
  beginning does when the cancel came before Steam answered it: a password's then ends no sign-in
  (milestone 4, part 3). Removing the profile forgets its sign-in, waiting or kept, so a tab left
  open on it hears of none (cloud copies, part 1). Each of these
  requests to Steam is retried once, a call on another client server, since somebody waits and the profile is held
  until it ends. A poll Steam doesn't answer then, or answers with a 5xx, is `waiting`, as the page
  asks again, and a code that didn't reach Steam can be sent again (the review of #91). A token answers `{"message"}`, and a sign-out `Signed out.`,
  `Not signed in.` or an earlier version's line, after asking
  `Sign out? Steam ends the sign-in; syncs read public data only until you sign in again.` Steam's
  refusals, no answer and the credential store's failures answer 400 with the command's messages,
  such as `the account that approved is <steamid>, not this profile's <steamid>: nothing was kept`;
  a code or a poll with no sign-in waiting answers 409 `no sign-in is going on for <steamid>`, and
  a code for one that asks for none `this sign-in asks for no code`. While the profile's sync runs,
  a sign-in or a sign-out answers 409, as a removal does: a sign-out ends the token the sync renews.
  The other way round, each of those requests, and a removal, holds the profile while it runs, and
  a sync or Steam write started meanwhile answers 409
  `<steamid>'s sign-in or profile is changing: try again once that ends`: else the sync could
  renew the sign-in a sign-out had just ended, and keep the new token working at Steam. One of
  them holds a profile at a time, and any other sent meanwhile, from another tab say, answers 409
  `the sign-in of <steamid> is changing: try again in a moment`: else a poll's approval could be
  kept after a sign-out or a removal (milestone 4, part 1). A poll is told `waiting` instead, since
  its page asks again, so two tabs never hide each other's QR code; and each request finds the
  profile once it holds it, so one removed meanwhile answers 404 (part 3). A cancel (`POST …/signin/cancel`, the
  page's *Cancel*) drops the sign-in that waits and answers 204; Steam's side of it expires
  (milestone 3, part 5). It takes no hold and is never refused, as the page hides *Cancel* once
  clicked, so a poll under way checks that its sign-in still waits before it keeps an approval, and
  ends at Steam one that doesn't. A cancel that comes while the approval is being kept is too late:
  the page then shows the profile signed in (part 3). So does any other tab's cancel, poll or code, which
  answers `{"state": "signed-in", "message"}` once the approval is kept (part 4). When Steam doesn't end it, the poll answers 400, which the page shows:
  `the sign-in of <steamid> was cancelled once approved, and ending its sign-in failed (…): remove steam-manager from that account's authorized devices on Steam`.
- The Sync page, once a run ends with code 1, shows a link under the summary,
  *Sign-in, keys and settings are on the Profile page.*; the summary keeps the command's lines. So
  does the *Cloud copies* page (cloud copies, part 4).
- Profiles: `GET /profiles` lists each profile (its grid, home country and Profile page) and
  adds one; `/` shows it unless exactly one profile exists, which still opens that profile's
  grid, and each page's SteamID links it. With no profile, `web` serves it instead of exiting.
- Adding (`POST /profiles/add`) takes `account`, as `profile add` reads it, and the settings
  form's fields, ticked boxes off. The settings are checked first, refused as the settings form's
  are, before Steam is asked who the account is; then `profile add`'s work runs, with its
  refusals (400), such as `no Steam profile matches '<text>'` and
  `the account has a profile already: <folder>`. The profile is opened as `web` opens profiles
  and served at once, and the answer, `{"go": "/p/<steamid>/profile"}`, opens its Profile page.
  An open that fails deletes the new folder, so the addition can be tried again, and answers 500
  `can't open the new profile: <reason>` (milestone 3, part 5).
- Removing (`POST /p/<steamid>/remove`) runs `profile remove`'s work after the page asks
  `Remove <folder>, its archive, its database and its tracking statuses, custom lists and write log?`:
  it signs out, forgets all the credential store keeps for the profile and deletes the folder,
  forgets the profile's last runs and the preview that waits, then answers
  `{"go": "/profiles", "message": "Removed <folder>."}`, the command's line. The server
  first stops serving the profile, under the settings' lock, so a save under way ends first and one
  sent later finds no profile (404); Steam's answer to the sign-out keeps no other profile's save
  waiting (milestone 4, part 1). It then closes its connections, which on Windows would hold its
  files; when the removal fails, as `profile remove` does, it serves the profile again and
  answers 400 with the command's message. The folder is moved aside before the sign-out, so files
  another program holds change nothing, the sign-in and keys included; a sign-out or credential
  store that fails puts it back. While the profile's sync runs, it answers 409,
  `a sync or a Steam write is running for <steamid>: wait for it to end, or stop it`, and so it does
  while an export, an import or a preview of its cloud copies runs. Additions and removals run one at
  a time.
- Closing: the server's shutdown, and the command after a second Ctrl-C, stop a running export or
  import, then a running sync, for whose load the export can be waiting; they wait for each, then
  close every profile it serves, those it added included.

The owner's decisions for part 5, charts (2026-12-14):

- Chart any grid: every report and table has a Chart page that draws the rows its WHERE box
  keeps, as the user picks the kind, the column to chart and what to measure. No fixed dashboard.
- Kinds: a bar chart, a histogram, a line over dates and a scatter chart.
- Keeping: a chart lives in its address and nowhere else; saved charts waited for saved filters and
  rankings, which [Presets](#presets) brought.
- Part 5 pays down part 4's deferred minors, as milestone 2's part 5 did for its parts 3 and 4.

The builder's calls for part 5 (2026-12-14):

- Chart.js 4.6.3 draws the charts, its `dist/chart.umd.min.js` and licence byte for byte from the npm
  tarball under `web/static/vendor/chartjs/`, as Tabulator's are. It injects no CSS, so the
  Content-Security-Policy stays as it is.
- `GET /p/<steamid>/chart/<name>` takes `where` and `order`, the grid's applied boxes, and `kind`
  (`bar`, `histogram`, `line`, `scatter`), `x`, `y`, `measure` (`count`, `sum`, `avg`; `count` by
  default), `bins` (10, 20 or 50; 20 by default) and `by` (`year`, `month`; `year` by default),
  each read as text: a value the page doesn't offer is refused on the page, not with a 422.
  Without `kind`, the page shows its form alone. Each grid's menus have a *Chart* link carrying its
  filter and order, and the Chart page's *Grid* link carries them back. The page's form is a GET,
  so its address is the chart.
- Bar: the rows grouped by x's value. A list column counts each of its names, read from its JSON array
  through `json_each`; an empty list and a blank value count under `(blank)`. A
  flag shows `yes` and `no`, blank counting as no, as its header filter reads it. The measure is
  the count of rows, or the sum or average of a number column y, whose rows holding no number,
  or one past ±1e300, such as the infinity SQLite stores for `1e999`, are left out of it and counted. The 50 largest bars show,
  largest first, ties by label; a number x keeps its own order, ascending, blank last, and shows
  its first 50 values.
- Histogram: a number x in about `bins` bins of a round width, 1, 2 or 5 times a power of 10, at
  least 1 when every value is an integer, which are then binned exactly however large, from the
  minimum rounded down to that width. A bin holds
  its lower bound but not its upper one; empty bins show 0; a blank, text in the column or a number
  past ±1e300, whose span could be infinite, is left out and counted.
- Line: x's dates by year or month. Text that begins as a date (`YYYY-MM-DD`) is read by SQLite's
  `date()`, an integer as Unix time; anything else, such as digits alone, which `date()` would
  read as a Julian day, or a date before the year 1, is no date, left out and counted, as is a row
  with no number to measure. Every period from the first to the last shows, an
  empty one as 0 for a count or a sum and blank for an average, at most 1,200 of them: a longer
  span is refused, such as
  `the dates span 12,265 months, from 1000-01 to 2022-01; a line chart shows at most 1,200: chart them by year, or filter them`.
  A list or flag x is refused.
- Scatter: one point per row whose x and y are both numbers, the first 5,000 in the grid's order,
  so the ORDER BY box chooses which show. A point's tooltip names its row, and a click opens its
  app's page when the grid has an `appid` column.
- A chart's queries run together under the grid's guard and its 10 seconds. Its columns are checked
  against the grid's and quoted. A refusal shows under the form, with status 400, and nothing is
  drawn: a bad fragment, a column the grid lacks, a kind that needs a number column, the time limit
  or SQLite's own message. The page keeps no live region: nothing on it changes without a reload.
- The form sends only the fields the kind uses, and no y while the measure is the count.
- Look: one series, so one hue and no legend: `--series`, `#257de0`, or `#338ced` in dark mode.
  A refusal is `--error`, as every page's errors are: `#cc0000`, or `#ff6b6b` in dark mode.
  Axis text takes the page's colour and grid lines its borders'. Bars have 4 px rounded data ends,
  histogram bins a 2 px gap, lines are 2 px and scatter markers 4 px in radius, with no animation.
  The canvas has `role="img"` and a label the server writes, such as
  `Bar chart: count of rows by genres`; the caption says the rows, those left out and the bars or
  points not shown; and a *Data* table under it holds the same figures.
- Left out until asked: clicking a bar to see its rows, downloading a chart, and a second series
  (it would need a second axis, or a second chart).

### Steam writes (milestone 4)

The owner's decisions of 2026-12-14 and 2026-12-15. What each part adds to the commands, the database and
the web interface joins their sections as it lands.

- What for: ranking the wishlist; pruning in bulk, by taking what a filter finds off the wishlist,
  unfollowing it or ignoring it; sorting wishlist items into Steam's **wishlist categories**; changing
  one app without opening the store; and managing the tags the user applies to apps on their store
  pages.
- Where: the commands and the browser both, as organizing is.
- Order: the wishlist's additions and removals, following and ignoring; then ranking; then wishlist
  categories; then the tags the user applies.
- A write is a run, like a **sync**. It fetches the list it touches, sends one paced request per app with
  progress and Stop, logs each app, then fetches the list again, so the reports show Steam's state.
  Rejected: queueing changes for the next sync, which would do nothing when confirmed and let the
  preview go stale; and sending inside the confirming request, which would hold the browser for
  minutes with no progress and no Stop.
- Each write previews what it changes, and nothing reaches Steam until the user confirms.
- The profile records each confirmed change: when, what, the app, its outcome, and what Steam held
  before (the rank, the date added, the wishlist categories, the reason an app is ignored).
- Part 1 (builder's calls, 2026-12-15): adding to and removing from the wishlist, following and
  unfollowing, ignoring (for either of Steam's reasons) and no longer ignoring.
  - The preview comes from the database, which holds each list as the last sync left it, and says so. It
    heads with the change and how many apps; names the first ten, a removal's with the rank, date and
    categories it loses, an ignored app's with its reason; and counts the rest, the apps in place
    already and those without a name there. A removal's says that Steam keeps none of what it loses, and
    over 60 apps it says how many minutes the run takes.
  - The run renews the sign-in, fetches the list whatever its age, and works out the changes again from
    it: only those are sent, and what each loses is logged as the list really had it. Without that
    fetch, or with an answer of it the loader can't read, nothing is sent and every app counts as not
    sent. An app Steam refuses, or whose request fails, is logged and the run goes on. Ten in a row
    end the sending, as a rate limit (`EResult 84`) or a lost login fails them all, unless Steam has no
    such apps or they are so already (2026-12-16): that says nothing of the next. So does a host that
    stops, or another program holding the database. The apps left are counted as not sent.
  - Each app's row in the log commits before the app is sent, as `unanswered`, and gets its outcome once
    Steam answers (the review of #92). A row written only after the answer would be lost with the answer
    to a Ctrl-C, a Stop or a lock, and with it a removal's rank, date and categories, which Steam no
    longer has. An app in place already is neither sent nor logged.
  - A list no sync has fetched can't be previewed, nor told from an empty one: the write is refused,
    with `no sync has fetched <the list> yet` and, on the command line, the sync to run.
  - A retried write whose first answer was lost finds its change made. Steam refuses a follow, an
    unfollow or a wishlist change that changes nothing, so such an app is logged as failed, with
    `nothing changed`, `already on it` or `already off it`, though it changed; the list fetched at the end
    shows it did.
  - In the browser, a write is a run like a sync: one at a time in the whole server, in a thread of its
    own, with its parts, summary and *Stop* on the Sync page, as `what` `write`.
    `POST /p/<steamid>/steam` takes `action`, as the log names it, `reason` (0 or 2, for an ignore) and
    the apps, as `…/sync/apps` does. While a run goes on, it answers 409 before anything is read. Without
    `apply` it answers `{"apps": <changing>, "question": <the preview, then "Go ahead?">, "appids": <those changing>}`,
    for ticked rows too, or `{"apps": 0, "message": …}` when nothing would change. The page asks, then
    sends those appids back with `apply`, not the filter: a sync that ended in between could make it
    keep apps the user never saw. Nor the apps in place already, which the preview only counts: one that
    joined the wishlist since the last sync would go too, its rank and date unseen (the review of #93).
    That answers 202 with the run's state, as a sync's start does.
  - A grid whose rows name apps has a *Steam* menu, beside *Sync*: the ticked rows or every row the
    filter keeps, and the seven changes, *Ignore* once for each reason. While the WHERE box holds a filter
    not applied, the menu says `apply the filter first`, as *Organize* and *Sync* do (part 2). An app's page has a *Steam*
    section: whether the app is on the wishlist, followed or ignored, and why, with a button for each
    change that would do something, or `not fetched yet` for a list no sync has fetched. Both open the
    Sync page once the run starts. An app page whose change has nothing left to do says so and shows the
    lists as they are. Back from the Sync page reads the app's page again, so it shows what the run did.
  - A run cut off after its first fetch leaves the list fresh by its age, but not as Steam has it. So a
    sync also fetches a list older than the last row the write log has for it (the review of #93).
  - A stopped write says
    `Stopped. v_steam_writes lists each app sent, and what became of it; the next sync brings the lists up to date.`
    and one a bug ends, `The Steam write failed: <type>: <message>`. A stopped change of a wishlist category, which
    the log doesn't hold, says that Steam may have changed it all the same, and to look at the store's page
    (part 4's first pull request).
- **Ranking** (part 2) sorts the wishlist report by any of its columns, previews the new ranks, then sends
  the whole order to Steam. Kept ranges of ranks, such as `1-20` and `101-150`, leave the apps now at those
  ranks where they are, and the rest fill the other ranks in the sort's order. The profile keeps one
  ranking, the sort and its ranges, so ranking again after a sync is one action, still previewed.
  - The owner's decisions of 2026-12-16: the browser ranks from a page of its own, which shows every app's
    new and current rank; both the commands and that page undo the last ranking, from the write log; and
    the log keeps a row per app a ranking sends, with its old and new rank.
  - Builder's calls (2026-12-16): a **rank** is the app's place as the store's wishlist page counts it: by
    `priority`, the unranked (0) last, then by the date added, then by appid. Kept ranges count those
    places, and `v_wishlist`'s `original_sort_order` is the same place. Steam's own numbers may skip some, so
    a ranking numbers the whole list from 1, as the store's page does after a drag, and sends the apps whose
    number changes. An app that keeps its place can be among them; the preview counts those apart.
  - The sort is an ORDER BY over the report, as the grid's, read with SQLite's own rules: blanks come first
    when ascending, unless `NULLS LAST` says otherwise. Ties keep their current order. A quoted name that no
    column has is an error here, where SQLite would read it as text and sort nothing.
  - The run sends the order previewed, as part 1's sends the apps previewed. After its fetch, the apps no
    longer on the wishlist are skipped, and those that joined it go last, in their current order. One
    request holds every app whose number changes, so a ranking is done or fails whole. `…/steam` refuses
    it: chosen apps aren't the whole order.
  - The ranking is kept in the profile's settings once the user agrees to send it, beside the columns chosen
    for each grid; from the browser, as the run starts, so a start refused keeps nothing. Whatever a command or the page leaves out comes from it.
  - An undo sorts by the numbers the log holds from before the last ranking, then previews and sends like any
    ranking, and is logged as one, so undoing twice redoes. It puts back the order, not the numbers Steam
    skipped nor an app's being unranked. The last ranking is the last one logged as `done`, or whose answer was
    lost but whose rank the wishlist shows: Steam was sent only numbers it didn't have. One that Steam
    refused (`failed: EResult …`) is none, whatever rank the wishlist shows since (part 3).
  - The browser's Ranking page, `GET /p/<steamid>/ranking?order=&keep=&undo=`, is the preview: a form filled
    from the address, else from the profile's ranking, the preview's counts, and a table with every app's
    new and current rank. A sort or a range refused shows there, with a 400. *Send to Steam* posts the
    appids in the order shown, with the sort and the ranks for the profile to keep, or neither for an undo.
    It asks nothing more, but refuses while a box holds something not previewed, starts a run like any
    other write, and gets a 409 while one goes on. Only the
    grid of `v_wishlist` links to it, with the order applied there. No filter narrows it.
  - A ranking and an undo refuse a wishlist fetched before the last write the log has for it, and name the
    sync to run (the review of #94): a run cut off before its closing fetch leaves the old order, off which
    kept ranks and the ranking to undo would be read wrong. One fetched in the same second is the new one
    when it shows a rank that write gave.
  - Steam answers for an order at once, and nothing proves that it took every pair. So the run compares the
    list its closing fetch brings with the ranks sent, counts the apps that show another, and isn't
    complete (the review of #94).
- **Wishlist categories** (part 3) puts wishlisted apps in Steam's categories and takes them out, makes a
  category hold exactly the rows a filter keeps, renames a category, and turns its notifications on or off.
  - The owner's decisions of 2026-12-16: the user gives a match's filter each time, and the profile keeps none;
    renaming and the notifications join the part; and the live checks create no category.
  - Steam has no way to delete a category: its page only hides one that holds no apps (its scripts, read on
    2026-12-16). So a name no category has creates one only when that was said: the commands refuse it without
    `--create`, and the browser's preview says that Steam can rename it but not delete it. Names match whatever
    their case, their spaces and how their accents are composed, and a category the database knows goes to
    Steam by its id, since a name Steam didn't match would create another for good. For the same reason a
    signed-in read of the wishlist or its categories with an `x-eresult` other than 1 is a failed one, not an
    empty list: every good one carries 1 (checked live 2026-12-16; the review of #98).
  - Builder's calls (2026-12-16): putting in and taking out are writes like part 1's, up to 256 apps to a request,
    as the store's page sends them. Steam answers for each app, so one it fails is logged as failed and the
    request's others as done. An app off the wishlist can't be in a category: the preview counts it and leaves
    it out, and nothing joins the wishlist on the way.
  - A match is two writes, the apps to put in and then those to take out, previewed together. The run gets the
    apps previewed, not the filter, as part 1's does. It takes every row a filter keeps, never ticked rows: they
    are one page at most, and the rest of the category would go. A filter that keeps no app of the wishlist
    empties the category, which is what a match of it means, but the preview says so in words: a mistake in a
    filter often keeps nothing (the review of #98).
  - The log names the category of each app put in or taken out, and the opposite command undoes either. A
    rename or a change of notifications names no app, so the log, a row per app, doesn't keep it: its preview
    shows what it replaces.
  - The categories stay Steam's data, fetched again after each write; the database keeps none of its own.
  - The request that creates a category is sent once, not retried as others are, and a failed one ends the run: its
    answer may be all that was lost, and by name again Steam could create a second one. From then on the run
    names the category by the id Steam answered with. The summary says that Steam may have created it all the same;
    trying again is safe, as the run's first fetch finds it. A category gone from Steam since the preview isn't created
    again: nothing is sent, and the code is 1.
  - Steam saying yes isn't proof, as with a ranking: the wishlist fetched at the end is compared with what was asked,
    and the apps it shows otherwise are counted, with the code 1. An app that left the wishlist since, and a category
    that went, count for nothing (part 4's first pull request).
  - A match tells both halves, and its code is 0 only when both are complete; one that fails doesn't stop the
    other. The lines of what failed or wasn't sent name the half (`1 app to go in Co-op failed: …`), and a missing
    sign-in or `--yes` calls it `category match`, whichever half it has (part 4's first pull request).
    A database that another program holds as a write begins is told in the summary, with the apps counted
    as not sent, rather than as an error, which would hide what the first half sent.
  - A rename or a change of notifications is one request, then a fetch of the wishlist even when it failed, as the
    answer may be what was lost. A new name that another category has, whatever the case, is refused.
  - In the browser (builder's calls, 2026-12-16), the grid's *Steam* menu has three more changes: *Put in a wishlist
    category*, *Take out of a wishlist category* and *Match a wishlist category to the filter*. They alone enable its
    *Name* box, which offers the known categories. `POST /p/<steamid>/steam` then takes `category`, and `match` beside
    the action `category add`. Every preview's answer also has `out`, the apps a match takes out, and `create`, whether
    it creates the category. The page sends them back with `apply`, so nothing is created that the preview didn't
    say. A match is refused for ticked rows, with `a match takes every row the filter keeps`, and for a filter sent
    with `apply`, whose apps nobody saw.
  - An app's page shows the categories of an app on the wishlist, each with *Take out*, and a box to put it in
    another; `not fetched yet` before a signed-in sync. The *Statuses and lists* page has a *Wishlist categories*
    section: each one's count of apps, *Rename*, and *Turn notifications on* or *off*, through
    `POST /p/<steamid>/categories/rename` (`name`, `new`) and `…/categories/notify` (`name`, `on`). Without `apply` they
    answer the question, as the writes do, or why nothing would change; with it, the run's state. A category Steam sent
    without a name, or whose name is blank or holds a control character, is listed with no button and not
    offered, as no request could name it. `out` without `match` is refused: no page sends it.
- **Applied tags** (part 4) applies a tag to apps and withdraws it, and reports a tag as wrong for an app and takes the
  report back.
  - The owner's decisions of 2026-12-16: the part covers cleaning up applied tags, tagging in bulk from a filter,
    changing one app and reporting; and a tag name Steam doesn't list is refused unless the user says to create it.
  - Steam has no usable list of the tags an account applied (checked 2026-12-16). `accountdata/AppUserTagVotes`, on its
    help site, redirects to the login page with this application's sign-in, and a signed-in browser ends up on the
    support home page. `tagdata/myfrequenttags` names tags, not the apps they are on. So the votes are read app by app,
    from the list the signed-in store page gives its tagging script (`InitAppTagModal`). Of that page, which holds
    tokens, only that list is archived.
  - Builder's calls (2026-12-16): a new step, `applied-tags`, reads them, signed in only. An ordinary sync reads again the
    apps known to have a vote of the user's once 7 days old, and those a write changed since their page was read. A sync
    of chosen apps reads each one's page. The tags on any other app stay unknown, and the reports say nothing of them.
  - A tag is applied to an app, reported on it, or neither. Applying a reported one replaces the report, and the other
    way round: the preview says so, and the log's `before` keeps which it was.
  - The preview counts the apps whose page was never read, instead of refusing them as for a list no sync has fetched.
    The run goes a hundred apps at a time: it reads their pages, sends only what changes, and reads them again before the
    next hundred, so that a refusal shows within minutes, not after hours. An app whose page can't be read is reported
    and not sent; the others are.
  - A tag is a public vote, so the preview of one applied or reported says so. A report goes only to the apps the
    database shows with that tag, as the store's page offers it on those alone, and to those whose tags it doesn't have,
    as most of the catalog's: the user may be looking at the tag on the page, so the preview counts those (the review of
    part 4).
  - A run changes one tag. The commands take apps and the browser's grid a filter too, as for the other writes.
  - Builder's calls (2026-12-17): a tag is found by its name as a category is, whatever the case, the spaces and how its
    accents are composed, among the tags Steam lists and then those read as the user's: a tag the user made up is on no
    list of Steam's. Without the `lookups` every name would look new, so the write is refused before their first sync.
    In ten of Steam's thirty languages two of its tags share a name, as two called *Combat* do in French (checked
    2026-12-17), so such a name is refused with both tags' numbers, and a number no tag is called by names its tag. The
    run then goes by the number the plan found, not by the name again.
    Only `tag add` takes a name neither has, and only when told to: `--create`, as Steam may then show it to everyone.
    The other three have nothing of that name to change.
  - A withdrawal takes back only its own vote: `tag remove` leaves a report as it is, and `tag unreport` an applied tag.
    Its `before` is NULL, as the action says what it took back; a vote that replaces the other has it in `before`, as
    `{"vote": "applied"}` or `{"vote": "reported"}`.
  - Each hundred apps are planned from their pages as read just before: one that came and could be read. An app whose
    page didn't is counted as not sent, with its request among the failures. When the store stops answering before a
    hundred's first vote, nothing more is sent. After a hundred's votes the run reads the pages of the apps it sent, and
    counts those that don't show the change; it says nothing of one whose page couldn't be read again, and exits 1. Ten
    refusals in a row end the run, counted across the hundreds.
  - Ten apps are named, so the preview also counts the votes a change replaces, says that one found on an app never read is
    replaced too, and the summary counts those replaced (the review of part 4).
  - A page that comes signed out ends the run before any more votes, as a store that stops does: the token would be
    refused again.
  - The preview tells the time of a run whose pages take over a minute, at 1.5 seconds a page or a vote.
  - In the browser (builder's calls, 2026-12-17), the grid's *Steam* menu has four more changes: *Apply a tag*, *Withdraw a
    tag*, *Report a tag as wrong* and *Take back the report of a tag*. Their *Name* box offers the tags Steam lists and the
    user's own, and empties when the menu goes from a category's change to a tag's or back: a category's name left there
    would be a new tag. `POST /p/<steamid>/steam` then takes `tag`. The preview answers with `create` for a name nobody
    has, and says what that means; the page sends it back with `apply`, so no tag is made that the preview didn't name.
    The preview also answers with the tag it means, `tag` and `tagid`, which come back the same way: a namesake of the
    user's own, found while the run reads the pages, would otherwise get the vote (the review of part 4). The app page's
    *Withdraw* and *Take back* send `tagid` at once, as two tags can share a name.
  - An app's page shows *Tags you applied*, each with *Withdraw*, and *Tags you reported*, each with *Take back*; a box to
    apply a tag; and a box to report one, which offers those the app shows and the user hasn't reported. Both lists say
    `not read yet` before the app's store page was read for them, with the boxes there all the same. A tag Steam sent
    without a name is left out, as no request could name it; the page's `applied_tag` section shows it.

### Presets

They come after milestone 4 and before milestone 5, and v0.4.0 waits for them and for the fewer reports (the owner,
2026-12-17).

The owner's decisions (the interview of 2026-12-17):

- A **preset** of a grid holds its filter, its sort and its columns. A preset of a chart holds the whole chart, and one of
  a **ranking** its sort and kept ranks. Each is saved whole, so a change to one never changes another.
- Changing a preset that is open saves nothing until *Save*, or *Save as* for a new name.
- Presets also work in `export`, `wishlist rank` and `wishlist category match`. Saving, renaming and deleting stay in the
  browser.
- A grid's presets open from a menu on the grid.
- The ranking a profile keeps, the last one sent, stays what the Ranking page opens with. Named ones come beside it.
- steam-manager brings four presets of `v_games`, *Owned*, *Ignored*, *Followed* and *Tracked*. They can't be changed, only
  saved under another name, so that a later release can improve them.
- They replace the reports `v_owned`, `v_ignored`, `v_followed` and `v_tracked`. `v_games` therefore lists every **account
  app**, those the store no longer describes too, and holds every fact the four had.

The builder's calls (2026-12-17):

- Presets live in `settings.json`, by report or table and then by name, as the column choices do; a table of the user's would
  need a migration and give nothing more. An older steam-manager refuses a file that holds one, as it does one with
  a ranking.
- A grid, a chart or a ranking has one preset of a name, whatever its case and spaces, and none takes a built-in one's
  name. A settings file edited by hand to break this is refused, naming both presets. A release that brings a new built-in
  preset therefore renames a user's of that name when it reads their settings, so that the profile still opens.
- `v_wishlist` stays: ranking and the category match read its columns. Its presets are its own.
- `v_games` keeps its own way of showing a value where the four differed: the release date as a date, a share of
  positive reviews only where there are reviews, and a flag the store never sent as blank. One thing changes: an owned app
  never played shows 0 minutes, so that `playtime_forever = 0` finds it, and an app the account doesn't own shows blanks.
- An app without a name in the store takes the one the account's library gives it.
- `--preset` is refused beside an option that says the same thing: `--by`, `--keep`, `--undo` or `--where`.
- Opening a database an older release wrote drops the four reports' views by name. A view of the user's that reads one
  stops working until it reads `v_games`, which the CHANGELOG says.
- `export --preset` runs the preset as the grid does, allowed only to read, but without the grid's time limit, as an export
  of every row has none. A column the preset names is matched in any case and exported once, as the report spells it. One
  the report no longer has is left out, with a warning on standard error; SQLite would otherwise write the column's name in
  every row. A preset none of whose columns remain is refused, naming them, rather than exporting every column.
- In the browser, a preset opens from a link, `?preset=<name>`, and a field the address gives wins over the preset's, which
  the menu then marks `(changed)`. With a preset open, a change of the grid's columns goes in the address, not in the
  profile. Without one, it goes in the profile, and the address drops the columns it asked for. A ranking preset is kept for
  `v_wishlist` alone.
- *Save* keeps the open preset's name; *Save as* asks before it replaces one of that name; *Rename* refuses a name another
  preset has; a built-in preset refuses each. The Chart and Ranking pages offer *Save as* once a chart is drawn or a ranking
  previewed. *Delete* asks first, and the question names the cloud copies that export the preset (cloud copies, part 4).
- A preset gone answers 404 with the names there are, and a page whose address names it opens from the rest of the address with
  no preset open. *Rename* keeps the page's address, and its changes, under the new name. A column the preset shows that the grid lacks is left out and named, as
  is a double-quoted name its SQL uses that no column has.
- Back to a page with a preset menu fetches the page again, whether the browser kept it in memory or in its cache, so that the
  menu is never older than the presets. So does Back to the *Cloud copies* page. A report left without presets leaves the file.

### Cloud copies

They come after presets and before milestone 5 (the owner, 2026-12-18). They keep the user's
tracking statuses and custom lists in the cloud: a backup off the computer, a way to see and edit
them from a phone or another computer, and a way to share them with friends.

The owner's decisions (the interview of 2026-12-18):

- A **cloud copy** is a Notion database or a sheet of a Google spreadsheet. Notion and Google Sheets
  come first; each sits behind an adapter, so that another platform, such as Airtable or
  Microsoft 365, is one more adapter.
- IGDB's lists are out: its API answers about games only, and signs in a Twitch app, not a person.
  Backloggd, GG, steamlist.org and Keep Track of My Games are out too: none has an API, and reaching
  them would mean scraping, which Backloggd's and Keep Track of My Games' terms forbid. The
  ultimate-notion library is not used.
- Each cloud copy is driven by a preset of `v_games`: its filter picks the apps, and its columns
  the data shown beside the statuses and lists. A profile can keep several, such as a whole one for
  its owner and one of the wishlist for friends.
- What the sources give (Steam, Augmented Steam, IGDB, IsThereAnyDeal) only goes out, and reaches
  the database only from the sources. Only tracking statuses and custom list membership come back,
  and only from platforms that let the user edit them, as Notion and Google Sheets both do.
- Nothing is automatic: a cloud copy changes only when the user exports to it, and steam-manager
  only when the user imports from it. Neither is a step of `sync`. The edits on the two sides can't
  be dated against each other (steam-manager keeps only the day a status changed and no time for a
  list, and Sheets keeps no time per row), so nothing syncs both ways.
- An export reads the cloud copy first and shows a preview: the rows it adds, changes and removes;
  each status or list in the cloud it would overwrite, an edit there that no import brought in; and
  each row it would remove that names no app steam-manager knows, such as one added in the cloud and
  not imported yet. It then asks, and `--yes` skips the question. It keeps an **export record** of
  what it sent.
- An import with an export record applies only what changed in the cloud since that export. Without
  one, as on another computer or before the first export, the cloud's statuses and lists replace
  steam-manager's for the apps it holds. Either way it shows a preview first and asks. An app the
  copy doesn't hold keeps its status and lists, so a row deleted in the cloud clears nothing, and
  the next export puts it back.
- A row added in the cloud brings its app in with its status and lists, as `tracking set` accepts an
  app no sync has fetched, and the next sync fetches it. A row added with neither has nothing to
  bring in: the import's preview names it and skips it, and the user gives it a status or a list.
- A cloud copy is a database or a sheet steam-manager creates. It never takes over one another tool
  made, such as notion-videogames' databases.
- Columns the user adds in the cloud are never read and never overwritten. A managed column renamed
  or retyped stops the run, which names the differences: steam-manager wouldn't know where to write.
  A column added to the preset appears in the cloud at the next export, and one removed from it is
  removed there too (Notion keeps it in *Deleted properties*).
- Google Sheets is reached with a **service account**: the user creates it in a Google Cloud project
  of their own, gives steam-manager its key file, which the system's credential store keeps, and
  shares each spreadsheet with its email address.
- In Sheets, an app's custom lists are text, their names joined by a comma and a space, the form a
  dropdown with multiple selections writes. steam-manager sets that column's validation, as it sets the
  status column's: a dropdown with multiple selections, in the chip style, whose choices are the list
  names on `<copy> lists`, warning rather than refusing a new name (the owner, 2026-12-18, once the
  spike found that Sheets' API sets one).

The builder's calls (2026-12-18):

- The commands: `cloud add`, `cloud list`, `cloud remove`, `cloud export` and `cloud import`, a copy
  named by its name. `notion keep` and `notion forget` keep and forget the **Notion token**, read
  unseen, and `google keep <key file>` and `google forget` the service account's key, as `itad keep`
  keeps its key; each is checked by its service first, and `google keep` prints the account's email
  address for the sharing. Cloud copies live in `settings.json`, by name, as presets do: the
  platform, the target and the preset.
- The target: in Notion, a page shared with the connection, under which the first export creates
  the database, titled with the copy's name; in Sheets, a spreadsheet shared with the service
  account, in which the first export adds a sheet named after the copy. The id of what it created
  goes in the settings, and later exports reuse it. On another computer, `cloud add` takes the
  database or sheet a copy already has, which steam-manager created, and checks its managed
  columns.
- Every copy holds `appid`, `name`, `tracking_status`, `tracking_status_changed`, `custom_lists`
  and a link to the store page, beside the preset's columns. Columns keep the report's names, so
  that a name means one thing in the grid, an export and the cloud. `appid` is the key. A row added
  in the cloud names its app by its appid or its store page's URL, in either column, as `tracking`
  names one; a row naming none, or two that disagree, is named in the preview and skipped.
- Every status, in order, unused ones included, and every custom list, empty ones included, go to
  the cloud too, so that an import into a new profile restores them: in Notion as the options of the
  status and list columns, in Sheets on a second sheet, `<copy> lists`, which the status and list
  columns' dropdowns take their choices from (`ONE_OF_RANGE`, warning rather than refusing a new
  name). Notion refuses an option holding a comma, and in Sheets a comma would split a list, so an
  export refuses a status or list whose name holds one, naming it. It also refuses two names that
  differ only in case, naming them: Notion takes them for one option, and maps a name written in
  other capitals onto the one it has; and an import, which folds case, couldn't tell them apart on
  either platform.
- An import creates a status or list the cloud names that steam-manager lacks, a status going last,
  as `tracking import` creates one, and the preview says so. It never renames, reorders or deletes
  one: a name renamed in the cloud comes in as a new one the apps move to, the old one staying,
  empty. A status or list deleted in steam-manager since the export, which the export record names,
  isn't brought back; an app the cloud put in it is named in the preview and skipped. An app whose
  status changed on both sides since the export keeps steam-manager's, and the preview names it. A
  change an import makes is dated the day of the import.
- Notion's column types follow the report column's type: numbers, dates, check boxes, links; a JSON
  array of names, such as `custom_lists`, the tags or the languages, is a multi-select, cut to
  Notion's 100 values in a row, the cut counted in the summary; the status is a select. A row's cover
  is the app's header image. A copy of more than 10,000 apps is refused in Notion, which a query
  can't read past, as Notion's documentation says: no check has gone that far (the owner,
  2026-12-19). Sheets is written with typed values: numbers as numbers, flags as flags, and the rest
  as text (`stringValue`), which Sheets never reads as a formula, so that a name starting with `=`
  stays text; JSON arrays of names are joined by a comma and a space, text is cut to a cell's 50,000
  characters, and the column names are in row 1, frozen.
- The export record is user tables: by copy, when its last export began, which `cloud list` shows,
  and every status and list it sent; and by copy and appid, the status and the lists sent. Renaming a
  copy keeps it, and removing one drops it. A new copy drops one left under its name, as by a copy
  taken out of `settings.json` by hand.
- Windows keeps at most 2,560 bytes in an entry of its credential store, 1,280 characters as keyring
  writes them (UTF-16), and keyring doesn't split a longer secret, so the service account's key file,
  about 2,400 characters, is kept in two entries of the profile.
- One engine works out the rows, reads the cloud copy through its adapter, compares, previews and
  applies; an adapter only prepares the columns and the statuses and lists, reads rows and writes
  batches of them. Both adapters send through the transport, so its pacing, `Retry-After` and
  endpoint-only errors cover them; the service account's token request is signed with
  `cryptography`, which part 3 declares: `uv.lock` holds it only as keyring's dependency on Linux.
  Neither platform is a source: what the cloud answers is never archived, and what no model reads is
  ignored, as the user's own columns are. An ADR records why.
- Exports and imports are runs, as Steam writes are: progress, Stop in the browser, Ctrl-C. The
  browser exports and imports with the same previews.
- A live spike came first, with a Notion integration and a Google service account the owner created,
  and a page and a spreadsheet for the tests. It checked creating a database and its options by name,
  the order of select options, what removing an option does to the rows holding it, and a cover
  from a URL; then the service account's token, writing a sheet in batches, `ONE_OF_RANGE` dropdowns,
  writing a value a strict dropdown would refuse, keeping the key in Windows' credential store, and
  that text joined by a comma and a space shows as chips in a dropdown that allows multiple
  selections. It found all of these hold (2026-12-18), and that removing an option clears it from
  every row holding it.
- What the spike found to build on. Notion's API version is `2026-03-11`, in which a database holds a
  data source: the rows and the columns go by the data source's id, which the settings keep. An
  integration may send 180 requests a minute (600 on the Business and Enterprise plans), and about 3
  queries a second; past that Notion answers 429, or 529 when it is overloaded, with a `Retry-After`
  of at most 60 seconds, which the transport honours. In Sheets, a write through the API ignores even
  a strict dropdown, so a rule the user sets never fails an export, and a read leaves out a row's
  trailing empty cells.

The owner's answers to part 2's plan (2026-12-19):

- Both kinds of Notion token serve: a personal access token, and an internal connection's, which
  Notion used to call an integration's. Notion holds a Free workspace to a lifetime limit of
  blocks, 1,000 with two or more members and 5,000 for a one-person workspace created since
  2026-11-23. Each row is a block, and deleting one gives none back. The limit holds a connection's
  writes and not a personal access token's (Notion's documentation, read 2026-12-19). Each preview
  that adds rows says so, and an export that reaches the limit stops at once and says so.
- The 10,000-result cap of a query rests on Notion's documentation, not on a live check.

The builder's calls for part 2 (2026-12-19):

- A row Notion refuses doesn't stop an export; ten in a row do, as in Steam writes. The block limit,
  a refused token, and a copy Notion no longer finds stop it at once. A first export finds its page
  before asking, so that a page no longer shared shows in the preview. A copy removed while its
  export runs, as in another terminal, stops the run, and its record goes with it.
- An export changes rows, then removes them, then adds them, as part 3 says, so that a run cut off
  never holds more rows than the copy will. The statuses and lists it no longer offers, and the
  columns the preset dropped, go last, and only once every row was written: dropping an option clears
  it from the rows holding it, which the next import would read as the user's edit. The columns it
  adds are in the settings once Notion answers the schema request, or, when that answer is lost, once
  a look at the copy finds them there, so that the next export knows them for its own even after a
  refused row.
- The preview's plan is what runs: the copy isn't read again after the user answers, and only the
  cells that change are sent. An edit made meanwhile to another cell survives, for the next import
  to find; one to a cell the export changes is written over, so the guide says not to edit while an
  export runs.
- Previews name the first ten rows of each kind and count the rest, as Steam writes do.
- An import updates the export record too, or a list removed here after an import would come back
  at the next one. The record keeps each name as the cloud spells it, so that the next export, which
  compares names by case alone, finds no edit in a name the import matched despite its spacing or
  Unicode form. A row added in the cloud only adds: it never clears a status or takes an app out
  of a list.
- An import plans again once it holds the write lock, so that a status set after its preview counts
  as a change made here, and writes the statuses, the lists and the record in one transaction. One
  with nothing to bring in asks nothing, and still records what the copy holds. An export or import
  that changed the record since the preview, as one in another terminal while the prompt waits,
  stops it, saying to import again: the copy as the preview read it would undo what that one did.
- A status or list deleted here since the export is named only for an app the cloud put in it since
  then, and only that status or membership is skipped: the app's other changes come in.
- Without a record, a row with neither a status nor a list clears what its app has here, and is
  named and skipped only when no sync has fetched the app and the profile holds nothing of it:
  naming every empty row of a copy of the whole library would bury the rest. The preview's first
  line says that the copy replaces. That import starts the record, dated by it, so `cloud list`
  shows it as the copy's last export.
- A copy whose first export hasn't run has no database, and its import is refused before Notion is
  asked.
- The store link's column is `store_page`, which no `v_games` column is called. A preset that names
  no columns sends the grid's default ones, not every column of the report. The others go as the
  report has them: `publishers` stays JSON text, as in an export file. A comma in a source's name,
  such as a tag's, becomes a semicolon, since Notion refuses it. Of these, only the names of the
  **library collections** are the user's own words, and so the likeliest to hold one.
- `cloud add` with a database refuses one that lacks a column every copy has, or holds it with
  another type: it isn't a copy steam-manager made. Its managed columns are those, and the preset's
  columns it holds under their names and types; the rest are the user's.
- A managed column the preset no longer shows doesn't stop an export when it is missing or retyped:
  only the columns still written need their names and types. It is dropped at the end if it is
  there.
- Rows the user archived in Notion are read too; left out, each export would add them again.
- A row's cover is set again whenever it isn't the app's header image; one the user uploaded reads
  as none.
- A live check of part 2 (2026-12-19), on a copy of a real profile, exported 60 apps chosen to hold
  the most tags, store categories and interface languages: 13 columns, 61 requests in 31 seconds.
  Notion took 394 tags, 66 store categories and 30 languages as options the rows brought, a schema
  of 56 KB, without refusing any. A second export in a row changed nothing, dates, Wilson scores of
  13 decimals and a `website` that isn't a link (`www.konami.com`) included. `find` tells a
  database from a page by its id, read from a link holding `?v=`, and a second copy of that
  database is refused. A list name of 101 characters is kept whole, as an option and in a row, and
  a list deleted here leaves the options at the next export.

The owner's answers to part 3's plan (2026-12-20):

- `cloud add --sheets` goes by the sheet the link opens, which a Sheets link always names (`gid`). A
  sheet whose row 1 holds `appid` is a copy's, checked as a Notion database is; any other link makes
  the spreadsheet the target, and the first export adds the copy's sheets to it.
- A Sheets copy holds at most 10,000 apps, as a Notion one does.
- Sheets shows no images: a row has no cover, and `store_page` stays the link.

The builder's calls for part 3 (2026-12-20):

- Each platform is an `Adapter` (`cloud/model.py`), the protocol drawn from Notion's adapter and
  Sheets': its name, what holds a copy's rows there, its preview lines, its limits (a `None` limit
  is none), whether rows show covers, whether it takes names that differ only in case for one, and
  its reads and writes. The engine takes every limit and every word about a platform from it, so
  its own messages say "the cloud copy", never "Notion", and it tells names apart as the platform
  does: a status renamed here only in case is a new option in Sheets, and the same one in Notion.
- An export writes rows in batches of as many as the platform takes in a request: Notion one, a row
  being a page. It changes rows first, then removes them from the copy's last row up, then adds
  them: a platform that knows a row by its place finds each where the preview did, and a run cut
  off never holds more rows than the copy will. A request refused fails each of its rows, and ten
  refused in a row stop the run. The progress counts requests.
- A copy on a platform whose columns have no types is checked by its columns' names alone.
- Google's limits (its documentation, read 2026-12-20): 60 reads and 60 writes a minute for each
  user, a request of at most 2 MB recommended, and every `batchUpdate` applied whole or not at all.
  An export sends Sheets 1,000 rows a request, about 1 MB.
- A Sheets row is known by its place: its key is its row number and a CRC32 of its `appid` and
  `store_page` cells, or of all its cells when neither names an app, as ADR 0006 says. A run reads
  the sheet again before each request that changes or removes rows, and stops at a key it doesn't
  find there, writing nothing more: rows were added, deleted, moved or sorted since the preview, and
  the user exports again. It reads the sheet again before each request that adds rows too, to write
  them under the columns as they now are. The rows' order is the user's, and new rows go at the
  bottom (`appendCells`).
- A sheet's row whose managed cells are all empty isn't one of the copy's: a note or a total typed
  under the data, in the user's own columns, is never read, removed or imported. A managed column's
  name that two columns share stops the run, naming it.
- The settings keep a Sheets copy's target as the spreadsheet's id, and its table as
  `<spreadsheet>/<sheet>/<lists sheet>`, by sheet ids, which renaming a sheet doesn't change. The
  first export creates both sheets, row 1 frozen, with the names and both dropdowns, in one request
  and with sheet ids steam-manager draws, so that a refused one leaves nothing behind. A title the
  spreadsheet already has, in any capitals, stops it before sending, naming it. A copy one of whose
  sheets was deleted starts again: it is removed, what is left of it is deleted, and the
  spreadsheet's link adds it. One whose sheet the user renamed is added elsewhere by its link once
  the sheet of its names is renamed after it.
- The columns the preset adds go at a sheet's right end, their names in row 1; the columns it drops
  are deleted with their cells, as Sheets keeps no deleted ones. Each reshape writes `<copy> lists`
  whole and sets both dropdowns again where their columns now are.
- A Sheets write that creates, adds or removes is sent again only after Google's 429, which did
  nothing: after a lost answer, sending it again could add the rows twice. A failed creation says to
  look for the two sheets and delete them first. A change of cells, the same write twice, is sent
  again as any request is. Each removal first adds a spare row at the bottom, since Sheets refuses
  to delete every row but the frozen ones.
- Sheets is read as unformatted values, so that a number never comes back in the user's locale.
- The service account's key is kept as three fields, `client_email`, `private_key` and
  `private_key_id`, in entries of 1,280 characters, two for a real key. Its token is asked of
  `https://oauth2.googleapis.com/token` whatever the key file says, so that a crafted file can't send
  a signed assertion elsewhere; a run keeps it, and asks again 5 minutes before it expires.
  `google keep` refuses a file that isn't a service account's JSON key, saying what to download, and
  keeps nothing. `profile show` names the service account whose key is kept, and `profile remove`
  forgets the key, as it forgets the Notion token.
- A live check of part 3 (2026-12-21), on a copy of a real profile and the owner's test
  spreadsheet, exported the 60 apps of part 2's check, 13 columns: 2 requests in 9 seconds. Steam
  sends some tag names with a space after them (`Dystopian `, `Parody `), which a cell gives back
  without it: each export rewrote those rows until names were settled as a cell reads them. A list
  named `=1+1` came back as that name; a status and a list edited in the sheet came in with an
  import; a copy removed and added again by its sheet's link changed nothing at its next export. A
  reshape (a column added and one dropped, 5 apps removed, then added back) took 4 requests and
  kept a note typed under the data in a column of the user's own, and the rows added under it had
  both dropdowns. A probe of the adapter found that the rows `appendCells` adds carry the
  dropdowns, that a blank row in the data keeps the rows' numbers, and that Google Sheets refuses a
  sheet's title that differs from another's only in case.

The owner's answers to part 4's plan (2026-12-23):

- Cloud copies have a page of their own, beside *Statuses and lists* and *Sync*: it holds the copies,
  the form that adds one, and the run with its preview. The Profile page keeps and forgets the token
  and the key.
- A copy can change its name and its preset, on the page and by command.

The builder's calls for part 4 (2026-12-23):

- An export or an import runs only while its copy is what its preview read. One whose copy was
  changed, exported or imported since is refused, and says to export or import again; a preview reads
  the export record before it reads the copy, so that one that ends meanwhile is noticed. An export
  is refused 15 minutes after its preview too, since it would write over each edit made in the copy
  since then, and a page can wait all night. An import has no such limit: an edit it missed comes in
  with the next one.
- While a preview reads the copy, the page and the commands alike show a part named
  `reading the copy` (the commands since 2026-12-28).
- An export compares its copy and the record with its preview's as it begins its own record, in one
  transaction and before it sends anything: of two that agree to one change, only the first goes on.
  From then on it knows its copy by that record and not by its name. The record of a first export
  that ends before it creates or reshapes anything goes again: nothing was exported to that copy.
- `cloud rename` changes steam-manager's own name for a copy: it sends nothing, keeps the export
  record, and says that the database or the sheet keeps its title. `cloud preset` gives a copy another
  preset, which counts from the next export, whose preview shows the apps and columns that come and
  go. Either refuses what `cloud add` would. While an export runs, a command in another terminal can
  still rename its copy, and the export goes on under the new name; or remove it, and the export then
  stops, saying so.
- What changes a copy in the settings reads them again as it does so, under a lock that a server's
  pages share: it is taken before the database's, and never held while a platform is asked.
- A sync's load holds the database for as long as it lasts, which can be minutes, and an export that
  gave up then would leave out of the record what its platform took. So each time an export records
  what it sent, it waits up to 10 minutes for another program's write, shows that it waits, and hears
  a stop meanwhile; one that gives up still says what it sent. An import and the changes of the
  copies give up after 5 seconds, as organizing does: nothing was sent yet, so nothing is lost.
- The *Cloud copies* page, `GET /p/<steamid>/cloud`, reads the settings file each time and is never
  kept by the browser (`Cache-Control: no-store`), so that what a command changed shows. Each copy
  shows its platform, when its last export began, and the preset it takes. One whose preset is gone
  says so, and its menu sends nothing until another is chosen.
- `POST …/cloud/add`, `rename`, `preset` and `remove` take the names in the body and answer
  `{"message": …}`, what the command prints, or 400 with what it says of an error, advice included.
  One change of a profile's copies goes on at a time, and none while its export, import or preview
  runs. Any other answers 409, `the list of cloud copies of <steamid> is changing: try again in a moment`
  or `an export or an import is running for <steamid>: wait for it to end, or stop it`, and so does
  adding, renaming or removing a copy while another program writes the profile. Adding one waits for
  its platform, and sends a failed request once more.
- An export, an import and the preview of each are runs, as a sync is. `POST …/cloud/export` and
  `import` take the copy's name and start its preview, whose summary is `Export to <copy>:` or
  `Import from <copy>:` and the command's lines. `GET …/cloud/progress` and `POST …/cloud/stop`
  answer as the Sync page's do; a stopped preview says `Stopped. Nothing was sent or changed.`, an
  export `Stopped. What was sent stays in the copy; export again to send the rest.` and an import
  `Stopped. Nothing was changed.`
- The plan a preview worked out waits in the server for the user's answer, one for each profile, and
  once the preview has ended `progress` gives its number, `asks`. `POST …/cloud/go` with that number
  runs the plan, and `cancel` drops it, answering `Nothing was sent or changed.` Any other number
  answers 409, `that preview is gone: export or import again`, so that a tab never goes ahead with
  what another tab asked for. A plan is used once. It also goes when another preview starts, when the
  page changes a copy, with the profile, and with the server, whose numbers count from the moment it
  starts, so that a restart gives none twice. A preview that changes nothing asks nothing and is
  recorded at once, as the command does.
- The page shows a run as the Sync page does, above the copies, and nothing of one before the first.
  While a preview waits, the page shows *Go ahead* and *Cancel*, after a reload and in another tab
  too, and says `The preview is ready: nothing is sent or changed until you go ahead.` The button
  that starts a run gives it the focus, so that a keyboard or a screen reader comes to it, and the
  focus stays there when the run ends or is stopped; *Cancel*, which hides it, gives the focus to the
  copies. A run's end doesn't load the page again, which would lose what the user is typing or
  choosing: it only brings up to date when each copy was last exported and what *Remove* asks.
- When the server refuses what a form asks, the page asks how the run goes, so that it shows the run
  or the preview the refusal speaks of, such as another tab's. When a preview has just taken the
  place of the one the page showed, *Go ahead* waits a second: the second of two quick clicks would
  answer what the user hasn't read.
- The Profile page keeps and forgets the token and the key, each checked by its service first, as the
  commands do, and the profile is held meanwhile as for the other keys. `POST …/notion/keep` takes `token`
  and answers `Kept the Notion token, which reaches the workspace <name>.`; `POST …/google/keep` takes
  `key`, the text of the file the user chose, and answers
  `Kept the service account's key. Share each spreadsheet with <email>, as an editor.`
  `POST …/notion/forget` and `…/google/forget` ask first, and say that the platform goes on accepting
  what was forgotten until the user revokes it there. The page sends only the first 64 KB of the file,
  more than a key takes, so that a wrong choice, however big, is refused as no key. The file's text is
  kept in the credential store alone, and a refusal quotes none of it.
- Deleting a preset answers `{"question": …}` until the request says `apply`, and the question names
  the copies that export it:
  `Delete the preset Couch? The cloud copies Games and Phone export it: give them another preset before their next export.`
- A live check of part 4 (2026-12-24), on a copy of a real profile and the owner's test page and
  spreadsheet, went through the pages alone. The token and the key were kept; a copy of 6 apps and 8
  columns was added on each platform and exported, in 3.5 seconds to Notion and 6.6 to Google Sheets,
  and a second export in a row changed nothing. A status edited on each platform came in with an
  import. One copy was renamed. Both got another preset, whose export added a column and a row,
  dropped a column and 2 rows and changed 4 rows, in 6.1 and 18.6 seconds. Then both were removed,
  and the token and the key forgotten. The server asked no other host than Notion's and Google's.

Left to the builder: how the engine batches and paces writes, how the summaries word each count,
and the type of each report column not named above.

### Licenses and app info (milestone 5)

They come after the v0.5.0 release. Steam tells its own client two things it doesn't tell on the
store's pages: which **licenses** the account holds, and how an app installs and runs, its **app
info**. The interview with the owner was on 2026-12-26. Nothing in particular waits for this data:
it is gathered so that it is there when a use for it comes, and the licenses are the most useful of
it now.

The owner's decisions:

- **Licenses** say when and how the account got each app. `v_games` gains the date, the payment
  method, the country and the number of licenses, which the grid hides until the user shows them. An
  app under several licenses shows the earliest. The database keeps every license, with its package
  and what Steam says of it, an expired or refunded one too.
- `owned` keeps its meaning, an app Steam lists in the library, so presets and cloud copies don't
  change. DLC the account owns is DLC with a license date.
- The account sends Steam nothing new. Steam sends the licenses at each logon without being asked,
  and what a package holds is asked without signing in.
- When Steam has locked the account, a sync says so and asks nothing that needs the sign-in.
- **App info** is kept whole, in one table that SQL can query, so that a later use needs a new
  column, not a new download. `v_games` gains the installed size and the download size, no more.
- **Library collections** move to milestone 6. Reading them from Steam would be a signed-in request
  that ArchiSteamFarm never makes, while the Steam client keeps them in a file on the computer, among
  the local data that milestone reads.
- Steam's change feed is dropped. It reaches back about 5,000 changes, says node-steam-user's
  documentation, which is a few hours' worth: a daily sync would miss most. ADR 0004's change feed is
  another one, of this application's own **change events** ([Later milestones](#later-milestones)).

The ways to ask what a package holds and what app info says (ADR 0008):

- **A. A connection that isn't signed in (chosen).** It serves every user, signed in or not, and the
  account's connection sends what it sent before. It costs a second short connection, and an app
  that tells everything only to its owners stays incomplete.
- **B. The account's connection, as ArchiSteamFarm asks for packages.** One connection, and nothing
  held back; but every request is then the account's, for data that isn't.
- **C. The Steam client's files on the computer.** No request; but only beside a Steam client signed
  in to the same account, and in formats that nobody documents and that change: app info was one
  file and is now 256, in a new layout.

A is the builder's pick, which the owner's third decision calls for.

The builder's calls (2026-12-26). Where a connection to Steam has shown one of these to hold, a date
says when:

- **At a logon:** Steam's answer holds the account's flags (`account_flags`). Right after it, Steam
  sends `ClientIsLimitedAccount` (message 5430) and `ClientLicenseList` (780) unasked, the list being
  what ArchiSteamFarm reads. This logon, whose fields are the same, gets both (checked on 2026-12-27,
  with an account). The connection waits for them before it renews anything, for as long as a server
  may take to answer (10 s, for both together). One that doesn't come fails nothing: the licenses
  archived before stay, and a warning says `Steam didn't send the account's licenses`. So it does of a
  list that Steam refuses, that can't be read, or that names none, which ArchiSteamFarm takes for an
  error too.
- **How often:** no logon is made for the licenses, so they are as recent as the last renewal, about a
  day. The run that renews archives them, a sync or a Steam write alike, and they load with its next
  load, or when the profile is next opened. A pasted token logs nothing on, so it brings none.
- **A locked account** is one whose flags hold `Lockdown` (0x800000), as ArchiSteamFarm tells one;
  or whose `ClientIsLimitedAccount` says `bis_locked_account`; or whose logon is refused with 73
  (AccountLockedDown). Nothing is renewed then, and the run goes on as one whose sign-in can't serve,
  with code 1: a sync's other steps run, and a Steam write sends nothing. It says
  `Steam has locked this account, as the Steam client explains`. The sign-in is kept, and the next
  run that needs it logs on again, which is how the lock's end is noticed. A run that the kept access
  token still serves doesn't log on, so a lock can go unnoticed for up to a day, unless Steam refuses
  the token first, which leads to a logon. A limited account and a community ban change nothing here,
  so nothing is said of them.
- **The anonymous session** logs on as Steam's anonymous user, with the protocol's version, the system,
  the language and a cell ID: 0 at first, since the one kept came with the account's sign-in, then the
  one Steam answers with. It holds no machine ID and no logon ID, as node-steam-user's doesn't,
  so nothing in it names the profile or the account. A run opens it only once the account's
  connection is closed, and it waits its turn among the run's logons, 10 s apart. A server that fails
  is left for another, as for any call; one that refuses a request isn't, and the request has failed.
- **What it asks:** `ClientPICSProductInfoRequest` (8903), 255 packages or apps at a time, as many as
  ArchiSteamFarm asks for, 1 s apart, each package with the access token its license brought. An
  answer (8904) can come in several messages (`response_pending`), each with as long to come as a
  whole answer has. Checked on 2026-12-26, with no account: Steam gave 255 of 255 packages whole for
  their tokens, and 60 of them incomplete (`missing_token`) without, so the choice of A stands. Of some
  15,000 apps, 7% came incomplete, and for 4 of those Steam gave an access token
  (`ClientPICSAccessTokenRequest`, 8905). So none is asked for, and an incomplete app stays so (the
  owner, 2026-12-26).
- **The step `licenses`**, after `applied-tags`, asks what each package of the archived licenses holds.
  An answer's maximum age is 7 days, for as long as ArchiSteamFarm keeps one, and 7,000 packages take
  about 30 requests and half a minute. It is one of the steps that need the sign-in, as `library` is:
  it doesn't run without one that serves, and named without one it is refused. A run logs on for it
  only when the access token is due, as for those steps. A refused anonymous logon ends it, as one of its `Failed:`
  lines, and three failed requests in a row do, with `stopping Steam's batches: 3 failed in a row`;
  the steps after it run. When Steam hasn't sent any licenses yet, since the kept
  access token still serves, the summary says
  `Licenses: Steam sends them when the sign-in is next renewed, within a day.`, or, for a pasted token,
  `Licenses: a pasted token brings none.`, and the code stays 0. Archived licenses that can't be read
  count as none here, and the load reports them.
- **The step `app-info`** follows it, for every profile. It asks for the account apps, and for the apps
  of every license, which is the builder's addition: the store names only half of those the library
  leaves out, and app info names the rest. 15,000 apps take about 60 requests and a minute
  and a half. Its maximum age is 7 days. It is one of the steps a sync of chosen apps runs, for those
  apps. It logs on for itself, and a refused logon or three failed requests in a row end it as they end
  `licenses`.
- **In the raw archive** there are three new kinds of answers: `licenses`, one for the account;
  `package_info`, one per package; and `app_info`, one per app. The archive holds JSON, so each is
  protobuf's own JSON form of the message, by its fields' names, and a field `_client.proto` doesn't
  declare goes in under its number, as a list of its values, for a load to report. What the message carries inside, in Steam's
  KeyValues format, goes in unread: an app's as the text it is, and a package's, which is binary, in
  base64. The text goes in without the zero byte that ends it, and a byte in it that isn't UTF-8, as two
  apps in 15,000 have, as its number (`\xe9`). A load reads it, so a mistake in reading is mended by a
  rebuild (ADR 0002). A package or an app is archived only when its contents came. An answer without
  them, as of one that Steam doesn't know or holds back, would replace one that has them, and the apps
  would lose their license dates or their sizes: a warning names it instead, and the next sync asks
  again. An incomplete app does come with contents, so it is archived as it came, and what it told
  before goes.
- **A package's access token** comes with its license. Everyone who holds the package gets the same
  one, says node-steam-user's documentation, so it is no secret of the account's, but it is a token all
  the same: the archive keeps it, since a later run may have to ask again, and the database, an
  export, a message or a log never holds it.
- **In the database:** `license`, a row per license, since Steam can list a package twice; `package`, a
  row per package, with the whole of its contents as JSON; `package_app`, a row per app of a package;
  and `app_info`, a row per app, with its name, its type, its two sizes, whether Steam held something
  back, and the whole of it as JSON text. `v_games` shows the sizes alone, an exception to its showing
  every column of a table with a row per app (*Reports*).
- **An app that only a license names** gets a blank row in `app`, as any app nothing describes does, so
  `v_games` lists it, with blank license columns when that license has ended. Its name and its type
  come from its app info when neither the store nor the library has them, the type as the store's
  number for it, so that a filter for DLC also finds the DLC the store no longer describes. Its page
  takes its title from there too. It isn't an account app, so its store page isn't fetched for that;
  `igdb` asks about it as about every app the database has.
- **A license in force** is the account's own (not `Borrowed`, 0x4000) and neither `Pending` (0x4),
  `Expired` (0x8), cancelled (0x10, 0x20, 0x400 and 0x40000) nor `NotActivated` (0x800). `license` has a
  column that says so, and `v_games` counts only these. Checked on 2026-12-27, with an account: the
  store's userdata, which a sync archives already, lists as owned (`rgOwnedPackages`) every package
  with a license in force, and none that has only borrowed or expired ones. The other flags didn't
  come up, so they go by SteamKit's names. It lists a few packages more, which Steam sent no license
  of. Every app it lists as owned (`rgOwnedApps`) is in a package with a license in force, and so is
  every app the library lists, but for those the family shares.
- **License columns of `v_games`:** `license_date`, a day, in UTC; `license_payment`, in words;
  `license_country`, the code Steam gives; and `license_count`. The first three are the earliest
  license's. The words are `key` (1), `card` (2), `PayPal` (4), `gift` (8), `automatic` (64), `wallet` (128),
  `promotion` (131), `subscription` (134) and `free` (1024); another method has Steam's own name for it,
  and one this release doesn't know shows its number. A publisher can add an app to a package later,
  so a date can be older than the app itself, which the docs say.
- **Size columns of `v_games`:** `install_mb` and `download_mb`, in millions of bytes: the size of what
  Steam would install on Windows, in English, and of what it would download for that. They add up the
  public branch's **depots**, the sets of files an app is made of, that are for Windows or name no
  system, for 64 bits or name no width, and in English or name no language, whatever the profile's
  own: the JSON has the others. A DLC's depots don't count, nor do a low-violence version's, the Steam
  Deck's, Steam China's, high-quality audio, and those that Steam installs once for all apps, such as
  redistributables (`sharedinstall`, with a number); one that is another app's too (`depotfromapp`)
  does. An app that isn't for Windows, or has nothing for it, gets its Linux size, or else its macOS
  one. A DLC's row stays blank, as its files are listed under its game, but for the 4% that list files
  of their own. Checked on 2026-12-26, with no account, against what the Steam client says of some
  40 installed games: all but two sizes were the same to the byte. Two things Steam doesn't tell here:
  - The download of older files is 0, or anything up to terabytes. Where one of an app's can't be
    true, the app's download is blank, as it was for one in five apps with files.
  - Which of its files an app installs can depend on the package it came with, as Black Desert's do,
    by region. Such an app gets the size of them all.
- **The parts of the progress** are `packages` and `app info`, counting each.
- **In the browser** the grids, the presets and the Sync page show the new columns, tables and steps by
  themselves. The app page gains the licenses and the packages that hold the app, which its tables
  alone wouldn't bring, and shows the JSON folded. The grids of `package` and `app_info` hide it until
  the user shows it.

It came in three parts, each with its docs: the locked account, which protects the checks after it;
the licenses; and app info. The second began with the check that needs no account. What needed the
account waited for one of the owner's own syncs, on their word, and the v0.6.0 release for that
check.

Left to the builder: the tables' other columns and their keys; whether `v_games` works out the
license columns and the sizes itself or a load does, measured on a copy of a real database; and how
the JSON of a KeyValues block shows a key that repeats.

The builder's calls for the licenses (2026-12-26): `v_games` works out the license columns itself, by
the keys of `package_app` and `license`. Two licenses of one moment go by their place in Steam's list,
one without a date comes last, and `license_count` is blank, not 0, where no license in force holds
the app.

The builder's calls for app info (2026-12-26): a load works out the sizes, which `app_info` holds in
bytes, as `install_bytes` and `download_bytes`. Its other columns are `change_number`, `name`, `type`,
`missing_token` and `contents`. That JSON has each value as the text Steam sent, a number too; a key
that repeats in a block, as in 16 of 15,000 apps, has a list of its values. Contents that end early,
go on after their end, nest more than 100 blocks deep or are another app's are malformed. So is, in
any source's answer, a whole number that SQLite can't hold or a time that no calendar reaches: what
the answer before it told stays.
`v_games` shows the sizes to one decimal, and takes a name from the store, else from the library, else
from app info, which the app's page does too. In a database of 280,000 apps, 15,000 of them with app
info, every filter and order tried gave the grid's first page in under 0.7 s.

### Bundle advisor (milestone 6)

Milestone 6 is several projects, and this one comes first, after the v0.6.0 release. In a sale the
same apps are in many **bundles**, and what a bundle costs depends on what the account already has,
so whether it beats buying separately the apps one wants from it differs from one account to
another. The store tells that of one bundle at a time. A page of the web interface tells it of all
of them, from what a sync already brings: it asks no source for anything. The interview with the
owner was on 2026-12-27.

The owner's decisions:

- A bundle is shown when it costs less than the apps the user cares about in it would cost bought
  separately, at Steam or at the shops they choose. What else it holds is shown too, and costs
  money, but never counts in its favour.
- Whether its price is worth paying is the user's to judge, so there is no score and no verdict.
  Beside each bundle stand the facts that help: what each of those apps cost before, and what their
  **missing DLC** would still cost.
- Missing DLC is playable content alone: a soundtrack, an artbook or a wallpaper doesn't count.

The ways to build it:

- **A. A page of its own (chosen).** Each bundle shows its apps side by side, with their prices now
  and before, and menus change the apps and the shops. It has no presets, exports or cloud copies,
  which only grids have.
- **B. A report, `v_bundles`, in the grid.** Those come for free; but an app's own price and past
  prices don't fit in a cell, and the shops would be a setting of the profile.
- **C. Columns of `v_wishlist` with each app's cheapest bundle.** They join the filters the user
  has; but they can't show a bundle that pays off only for several apps together.

What the user sees, with invented prices (on the page, the apps have a column of their own):

```text
Apps you care about [Wishlist category: Play next (12) v]    Separately at [Steam, Fanatical v]
You pay up to [50]  Missing DLC up to [50]  Name [        ]  [ ] Also those another beats  [Show]

2 bundles. Steam's prices are of 2026-12-27, IsThereAnyDeal's of 2026-12-26 and 2026-12-27.
Left out: 3 with a new app that has no price at home; 1 sold only whole, or holding a package, of
which you have a part.

Bundle         You pay  Separately  Saved       Missing DLC  Other new apps  You have  Sale ends
Portal Pack       6.00        7.50   1.50  20%            0               0         1  2027-01-04
  Portal 2: 6.00, or 7.50 at Fanatical; 5.10 in the last year
Half-Life Set    14.25       15.00   0.75   5%         4.00               1         0  2027-01-04
  Half-Life 2: 7.50, or 10.00 at Steam; below its historical low, 8.00
  Episode One: 3.75, or 5.00 at Steam; historical low 3.30, in 2024-07
```

The builder's calls (2026-12-27):

- **The page** is `GET /p/<steamid>/bundles`, *Bundles* in the profile's nav. Its form is a GET, as
  the Chart page's is, so its address holds every choice, and a bookmark keeps them. It needs no
  script: a heading is a link that sorts by its column, the one that sorts has `aria-sort`, and
  what is long opens from a `<details>`. It is sent with `Cache-Control: no-store`, as a sync
  changes what it shows; `forms.js` loads it again when the browser brings it from memory, and the
  form has `autocomplete="off"`, as Back would show what was chosen last over an older table.
- **Its address** takes `apps` (`wishlist`, the first; `category:<categoryid>`; or `list:<name>`);
  `shop`, a shop's name, once for each one ticked, or `any`; `pay` and `dlc`, the two amounts, in
  the currency's units; `name`; `beaten`; and `sort`, a column, with `-` before it for the largest
  first (`-saved` at first). A value the page doesn't offer, such as a wishlist category that is
  gone, is refused under the form with status 400, as on the Chart page. Only a shop passes,
  unused, while the page does without IsThereAnyDeal's prices.
- **What the account has** is every app in its **library** that the family doesn't share, and every
  app of a package it has a **license** in force for, but for a license that is to end: one paid by
  a subscription, flagged as not permanent, or good for some minutes alone, as a trial's is. An app
  that only such a license brings doesn't count, even when the library lists it: what Steam charges
  for it isn't known, and the page would rather name a price too high than too low. An app the
  account lacks is *new*. When no sync has fetched the library, or read what the licenses' packages
  hold, the page says which, and what only they would tell counts as new.
- **The apps the user cares about** are the whole wishlist's, one **wishlist category**'s or one
  **custom list**'s, without what the account has. The menu says how many each leaves. Before any
  sync has fetched the wishlist, the page says so, as the Ranking page does. It also says how many
  of those apps the home store was never asked about in full, as in a new profile or after a change
  of home country: their bundles can be missing until a sync asks.
- **The bundles it looks at** hold one of those apps at home, are sold there, and are on the store
  page of one of them. A bundle Steam has ended can live on in an older answer about another app,
  but not on that page, which a sync fetches again once it is a day old.
- **You pay** adds up the bundle's packages that bring something new, each at its price at home
  less the bundle's discount (`bundle_discount_pct`, blank for none). Steam doesn't say which
  packages a bundle is made of, so the page works them out. An app's is its cheapest that holds
  nothing else, as far as the database knows, of those its store page lists, or else of those that
  **short records** name. One on that page that holds other apps alone, as a soundtrack's does, is
  no way to buy it. Apps sold only together take the cheapest that holds them and no app from
  outside the bundle, counted once. A free app with neither costs nothing. A package that renews,
  as a monthly membership does, is never one.
- **Steam's own price is the check.** The same sum over all of the bundle's packages must give it
  exactly; otherwise the bundle isn't judged. Steam rounds each package's discount half up, to a
  step that depends on the currency: a cent, a yen, ten won, 500 dong. The page takes the step by
  which the most bundles come out exactly, and shows no decimals where it is a whole unit or more.
  Checked on 2026-12-27: 98% of a catalog's bundles come out exactly in Brazil, and in each of 22
  currencies all but one or two of about 40 bundles taken at random do.
- **Separately** adds up the apps cared about, each at the cheapest of Steam and the shops ticked.
  At Steam that is its cheapest package at home, whatever else it brings; one that brings more is
  named, and a free app costs nothing. A package that brings several of the apps is bought once,
  even for one that has a cheaper package of its own: counted again, it would have 0.1% of a
  catalog's bundles shown though that package alone costs no more (2026-12-28). It is compared with
  a copy at the shops ticked of each app it is the cheapest for, and with what it saves on the
  others. A package that costs more than each of them but less than all of them together isn't
  looked for: it would change 0.2% of the bundles shown.
- **The shops** offered are those where IsThereAnyDeal finds copies that activate on Steam, as a
  bundle's do, and *any shop* stands for them all. Only a copy whose `itad_shop_price.drm` names
  Steam counts, so one whose activation IsThereAnyDeal doesn't tell is left aside. Another shop's
  price names the shop, and links to it through IsThereAnyDeal when that link is `https://`.
- **IsThereAnyDeal's amounts** are whole units in some currencies, where Steam's are hundredths
  (*Database*). IsThereAnyDeal gives Steam's regular price of an app too, so the page reads what
  its amounts are worth in Steam's from the ratio of the two that most apps have: 1, or 100 for a
  currency such as yen. On 2026-12-27 99% of the apps had the same one. Any other ratio means that
  the two don't speak of the same prices: the page says so and does without IsThereAnyDeal's, as
  when there are none, with Steam alone, no choice of shops and no past prices. A column of
  `itad_app` could give the unit, but not that warning, and it would have every profile's Steam
  tables rebuilt.
- **Past prices** stand beside each app cared about, in words: `below its historical low, 8.00`,
  when its price in the bundle is; else `5.10 in the last year`, when the lowest of that year is at
  least 2% below it; else the **historical low** and its month. They are of single copies at any
  shop, whichever are ticked, and an app that comes only together with others has none beside it.
- **Missing DLC** is the DLC that the store lists for a game (`app_dlc`, of type 4, Steam's number
  for DLC), that the account lacks and that is sold at home by itself, at that price, each once.
  One whose name says that it is an extra doesn't count: `soundtrack`, `sound track`,
  `original score`, `artbook`, `art book`, `digital art`, `concept art`, `wallpaper`, `wall paper`,
  `digital extras`, `digital goodies`, `digital goods` or `bonus content`, in any case, `the art of`
  unless it says `campaign` or `expansion` too, or `OST`, a word in capitals. On the page it is
  that of the games cared about, without what the bundle brings, and the amount opens into the list,
  the dearest first. It reads *at least* when the home
  store hasn't described one of those games in full. DLC that costs nothing isn't missing, and a DLC's
  price comes from the packages on its own store page: **short records** would price 0.05% more of it
  (2026-12-28). The docs say what the figure can't tell:
  - It is mostly a ceiling: the store doesn't tell a costume from an expansion, and a season pass
    counts beside what it delivers.
  - Steam lists 200 DLC of a game at most, and 1% of those with a price are sold only with
    something else.
  - The words are English, so an extra with a translated name counts, but for music, whose type is
    another one. DLC to play whose name has one of them doesn't, as some `bonus content`.
- **The columns** are the bundle, linked to its store page by its id; *You pay*; *Separately*;
  *Saved*, and its share of *Separately*; the apps cared about, each linked to its page here, with
  its price in the bundle, its price separately and its past prices; *Missing DLC*; *Other new
  apps*, how many, which open into the list with what each costs in the bundle; *You have*, how
  many of its apps; and *Sale ends*, the day in UTC when the first discount ends of the bundle and
  of the packages the user would pay for. A heading sorts from the smallest, but *Saved* from the
  largest, and the other way round the second time, with blanks last either way. At most 500
  bundles show, and the page says how many there are, and of which days the prices are, Steam's and
  IsThereAnyDeal's, the oldest and the newest.
- **The limits** are what *You pay* and the missing DLC may come to, each blank for none, and a
  name, looked for in any case in the bundle's and in those of its apps cared about.
- **A bundle that another one beats** shows only when the user asks. The other holds the same apps
  cared about, or those and more, for less, or it holds those and more for the same price; and it
  leaves no dearer missing DLC. Of two alike, the one with the lower id stays. Only bundles within
  the limits beat one another, so a limit never hides both.
- **Left out,** with how many for the first of these that applies, is a bundle that has a new app
  without a price at home; that is sold only whole (`must_purchase_as_set`) while the account has a
  part of it, or holds a package of which it has a part; whose packages don't add up to Steam's
  price; or that has a discount, or a package with one, that has ended since its price was fetched.
  For the last, as every price of a sale that is over would mislead, the page links to the Sync page
  and says what to tick there: the steps `catalog` and `apps`, and *Fetch fresh answers too*. A plain
  sync leaves what isn't stale yet, up to a day for the **full entries** and a week for the **light
  entries**, which price the other apps of more than half of those bundles. An ended price isn't
  noticed at another shop, as the loader leaves out when a deal ends, but the page says of which
  days those prices are. Nor is it in missing DLC, whose days the page doesn't give: a sync brings
  them with the games', but for a sync of chosen apps.
- **In the reports,** `v_games` and `v_wishlist` gain `missing_dlc_count` and
  `missing_dlc_price_in_cents`, since what a game's DLC costs matters however the game is bought.
  Both are 0 for a game that lacks none. They are blank for an app that isn't a game, for one that
  has no **full entry** from the home store, whether a sync or the imported catalog brought it,
  and, until a sync has read what the licenses' packages hold, for one the account has. The page and
  these two columns share one definition of a DLC's price and of what the account has. The older
  columns keep theirs: a price there is that of Steam's best offer, which can be a bundle, and
  `owned` counts what the family shares. The wishlist's grid shows the amount by default.

It comes in two parts, each with its docs: the columns of the reports, then the page.

Left to the builder: what SQLite works out and what Python does, measured on a copy of a real
database; the names of the columns in the address; and the words of the notices. In a prototype, on
a database of 280,000 apps, the whole page took 1.5 s, and the missing DLC of every app 0.4 s.

Not built until asked: a command; presets of the page; past prices at the ticked shops alone, which
`itad_shop_price` holds without their dates; when another shop's deal ends; other shops' own
bundles, which IsThereAnyDeal's `/bundles/v1` lists; and a history of prices, its
`/games/history/v2`.

### Library collections (milestone 6)

The second of milestone 6's projects, after the v0.7.0 release. In its library the Steam client groups
games into **library collections**. Asking Steam for them would be a signed-in request that
ArchiSteamFarm never makes ([*Licenses and app info*](#licenses-and-app-info-milestone-5)), but the
client keeps them in a file on the computer, and a sync can read that. ADR 0008 turned the client's files
down for app info, which Steam tells anyone; for the collections there is no such other way. The interview
with the owner was on 2026-12-28.

The owner's decisions:

- Collections are for filtering apps by, and nothing else. So they are a column of `v_games`, and no
  **tracking status** or **custom list** comes of them. steam-manager reads them and never changes them
  (2026-12-26).
- Which games are installed, which the client's files tell too, stays out.

The ways to build it:

- **A. A step of each sync reads the file (chosen).** The collections are archived, loaded and rebuilt as
  every answer is. A change made in Steam shows after the next sync.
- **B. Every page with a grid looks whether the file changed.** It is always current; but opening a page
  would then write to the database, sometimes while a sync does.

Two more were dropped before the owner chose: copies in custom lists go out of date, and mix Steam's
groups with the user's own; and asking Steam is ruled out above.

What the user sees, with invented figures: the header of `library_collections` offers the collections'
names, as that of `custom_lists` does, and choosing `Co-op` keeps the apps in that one:

```text
name           playtime_forever  last_playtime         library_collections
                                                       [Co-op           v]
Portal 2                    740  2026-11-02 21:10:00   ["Co-op","Favorites"]
Left 4 Dead 2               310  2024-05-19 18:32:00   ["Co-op"]
```

The builder's calls (2026-12-28):

- **The file** is `userdata/<account id>/config/cloudstorage/cloud-storage-namespace-1.json` in Steam's
  folder; the account id is the SteamID64 less 76561197960265728. Nobody documents it, so this comes from
  the code of the client's own interface and from a real file, both read on 2026-12-28. Two collections,
  invented, the second of them deleted:

  ```json
  [
    ["user-collections.uc-AAAAAAAAAAAA", {
      "key": "user-collections.uc-AAAAAAAAAAAA",
      "timestamp": 1790000000,
      "value": "{\"id\":\"uc-AAAAAAAAAAAA\",\"name\":\"Co-op\",\"added\":[550,620],\"removed\":[]}",
      "version": "2101",
      "conflictResolutionMethod": "custom",
      "strMethodId": "union-collections"
    }],
    ["user-collections.from-tag-RPG", {
      "key": "user-collections.from-tag-RPG",
      "timestamp": 1790000100,
      "is_deleted": true,
      "version": "2102"
    }]
  ]
  ```

  - It is a list of pairs, a key and its entry, for all that the client's interface keeps. A collection's key is
    `user-collections.` and its id: `uc-` and random letters, or `from-tag-` and a name for one that Steam made
    of an older category.
  - An entry has `value`, a JSON text, or `is_deleted`. What doesn't apply is left out, never null. The last two
    fields, how Steam merges the changes of two computers, can be missing.
  - The client writes the file as soon as a collection changes, on this computer or, while it runs here, on
    another. So the file can be read with Steam open or closed, and is as old as Steam's last run here.
  - `cloud-storage-namespace-1.modified.json`, beside it, lists only the keys that Steam's servers don't have
    yet. Other tools take it for newer entries. It isn't read.
  - A collection whose `value` has a `filterSpec` too, an object, is **dynamic**: the client works its apps out
    from that filter, and the file has only those the user put in or took out by hand. Of any other one,
    `added` lists every app, and the client ignores `removed`.
  - One has neither `filterSpec` nor `added`: the collection that Steam makes for EA Play, once the user
    accepts its offer. The client writes only its `id`, `partner-ea-access`, and its `name`, `ea`, and works its
    apps out itself, so it counts as a dynamic one.
  - *Favorites* and *Hidden* are collections too, which Steam makes for every account and nobody can delete.
    Their ids are `favorite` and `hidden`, and their names are in the language that the client had when each last
    changed.

- **Steam's folder.** On Windows the registry gives it, as `SteamPath` in
  `HKEY_CURRENT_USER\Software\Valve\Steam`. On macOS it is `~/Library/Application Support/Steam`. On Linux
  it is where `~/.steam/steam` leads, a link that Steam's launcher keeps, or else inside its Flatpak
  (`~/.var/app/com.valvesoftware.Steam/.local/share/Steam`) or its Snap
  (`~/snap/steam/common/.local/share/Steam`). Of several with a file for the account, the one written last is
  read. No setting names another place until someone needs it.

- **The step `collections`** comes between `licenses` and `app-info`, with a part of that name in the progress.
  A sync runs it for every profile, signed in or not, but not for chosen apps; it can be run alone, as any
  step, by command or on the Sync page. It asks no server anything, and reads the file every time. So its
  answer has no maximum age, nor can the settings give it one, and `status` shows `-` for it, as for the
  licenses.

- **In the raw archive** it is a new kind of answer, `library_collections`, of the source `steam`, keyed by
  SteamID, in no country, dated when the file was read: `{"entries": [...]}`, the entries of the collections
  as the file has them, deleted ones too. The rest of the file is the client's own business, such as which
  news the user has seen, and stays there.

- **With nothing to read,** nothing is archived, and what an earlier sync read stays: on a computer without
  Steam, or where the account never signed in to it, or whose file has no collection yet, not even
  *Favorites*. The summary says
  `Library collections: found none of this account's in a Steam client on this computer.`

- **A file that can't be read** changes nothing either, nor does one in which a single collection isn't of that
  shape. The step reads the entries with the loader's own model before it archives them, so the archive never
  holds an answer that a rebuild would refuse. The summary has a `Failed:` line with the file's name, not its
  folder, and what is wrong, not what the file says. A field that no model declares isn't wrong: the load
  reports it, as in any answer.

- The code stays 0 either way, the step named or not, as for a request that failed.

- **In the database** there is one new table, `library_collection_app`, STRICT, with a row per app of a
  collection: `appid`, `collectionid` and `collection`, its name, keyed by the first two. It is filled from
  the archived answer, so the first open of that release rebuilds the Steam tables once.

  - A dynamic collection has no row, since the apps put in by hand would pass for all of it.
  - A non-Steam game has none either. Steam keeps those of a collection elsewhere, but can leave the id of
    one, from 2^31 up, in the file.
  - An app that the database doesn't know gets a blank row in `app`, as anywhere, and so shows in `v_games`
    without a name until a sync finds one.
  - Read and not stored: an entry's key, its date, its version and how Steam merges it; and, of a collection,
    `removed` and `filterSpec`, which only a dynamic one uses.
  - Being in a collection doesn't make an app an **account app**: a collection can keep a game that the account
    no longer has. Once signed in, a sync knows those it has from the library.

- **In `v_games`**, `library_collections` follows `wishlist_categories`: a JSON array of the names, in name
  order, blank for an app in none. The preset *Owned* shows it; elsewhere it is hidden until the user shows it.
  A profile that isn't signed in knows no library, so its *Owned* is empty, and the column is shown by hand.
  `v_wishlist` goes without: of its apps, the library holds only what the family shares.

- **A cloud copy** has its preset's columns, so one that uses *Owned* gains this one at its next export, with
  *Hidden* among the names. The export's preview names the column before anything is sent, and the docs and
  the CHANGELOG say so. A comma in a name goes as a semicolon, as in every list but the user's own.

Left to the builder: where the code that finds Steam's folder lives, and how the tests stand in for it. None
of them may read the tester's own Steam.

Not built until asked: working out the apps of a dynamic collection; a list of the collections, with those
that are empty or dynamic; and the installed games.

### Later milestones

Each starts with its own interview with the owner before any of its code.

1. Foundation (this document's detailed part).
1. Sign-in and account data; tracking status and custom lists. The database reaches the
   notebooks' completeness here. IGDB's time-to-beat and IsThereAnyDeal's prices at other stores
   and historical lows join too, each with the user's own credentials (the owner, 2026-11-30).
1. Web interface: FastAPI and Jinja2 pages, a vendored Tabulator grid with server-side paging,
   and one chart library, in five parts, the owner's order of 2026-12-12
   ([The web interface](#the-web-interface-milestone-3)).
1. Steam writes: reorder the wishlist, add and remove wishlist items, edit **wishlist
   categories**, follow and ignore, and the tags the user applies. Each previews and changes nothing
   until confirmed ([Steam writes](#steam-writes-milestone-4)). [Presets](#presets) follow, before the next milestone.
   [Cloud copies](#cloud-copies) of the tracking statuses and custom lists come after them, still
   before milestone 5 (the owner, 2026-12-17 and 2026-12-18). The sign-in as a Steam client, over the
   client protocol, comes before their last part (the owner, 2026-12-23).
1. Client protocol: licenses, what their packages hold, and app info
   ([Licenses and app info](#licenses-and-app-info-milestone-5)).
1. Extras, each a project with an interview of its own, in the owner's order of 2026-12-27: the
   [bundle advisor](#bundle-advisor-milestone-6) and the
   [library collections](#library-collections-milestone-6) that the Steam client keeps on the computer.
   The milestone ends there (the owner, 2026-12-29). The family-sharing library, third in that order, is
   dropped, as they would have no use for it. The change feed, an MCP server, and scheduled sync and
   notifications stay ideas: none is planned until a use for it comes.

## Milestone 1 in detail

Milestone 1 uses no credentials at all. A profile is created from a SteamID or profile URL and
holds public data.

### Commands

```text
steam-manager profile add <steamid | profile url> --country BR [--fallback US] [--language english]
                          [--augmented-steam] [--itad]
steam-manager profile list | show | remove
steam-manager signin [--token | --password] # keep a sign-in: by QR code, password or token
steam-manager signout                       # end the sign-in at Steam and forget it
steam-manager igdb keep | forget            # the Twitch app a profile asks IGDB with
steam-manager itad keep | forget            # the key a profile asks IsThereAnyDeal with
steam-manager notion keep | forget          # the token a profile reaches its cloud copies in Notion with
steam-manager google keep <key file> | forget   # the service account's key, for those in Google Sheets
steam-manager sync [lookups | wishlist | followed | ignored | library | applied-tags | licenses
                   | collections | app-info | augmented | catalog | apps | itad | igdb | reviews]
                   [--force] [--augmented-all]
steam-manager catalog fetch --full          # every listed app as a full entry; resumable
steam-manager catalog import <folder>       # Kaggle steam-games files
steam-manager rebuild                       # replay the archive through the loader
steam-manager status                        # what is archived, how old, what is stale
steam-manager export <table or report> [--format csv|tsv|json|jsonl|parquet|xlsx] [--output FILE]
                     [--preset NAME]          # only what a preset of its grid keeps
steam-manager db path | check               # where the database is; integrity and foreign keys
steam-manager web [--port PORT] [--no-browser]   # the profiles in the browser, on this computer
steam-manager tracking set <status> <app>... | clear <app>... | show [<status>]
                       | import <file> [--yes]   # apps' tracking statuses; a CSV file replaces them
steam-manager tracking statuses | add-status <name> | rename-status <name> <new>
                       | remove-status <name> [--to <status>]
steam-manager lists create <name> | delete <name> [--yes] | rename <name> <new>
                    | add <list> <app>... | remove <list> <app>... | show [<list>]
                    | import <file> [--yes]      # custom lists; a CSV file replaces their apps
steam-manager wishlist add <app>... | remove <app>... [--yes]   # the account's wishlist on Steam
steam-manager wishlist rank [--by <order>] [--keep <ranges>] [--preset <name>] [--undo] [--yes]
steam-manager wishlist category add | remove <name> <app>... | match <name> (--where <filter> | --preset <name>)
                                | rename <name> <new> | notify <name> on|off   # the wishlist's categories
steam-manager follow <app>... | unfollow <app>... | unignore <app>... [--yes]
steam-manager ignore <app>... [--owned-elsewhere] [--yes]
steam-manager tag add <name> <app>... [--create] [--yes]
steam-manager tag remove | report | unreport <name> <app>... [--yes]
steam-manager cloud add <name> (--notion <link> | --sheets <link>) --preset <name>   # a cloud copy
steam-manager cloud list | rename <name> <new> | preset <name> <preset> | remove <name>
steam-manager cloud export <name> [--yes] | import <name> [--yes]   # each after a preview
```

A profile is chosen with `--profile` or `STEAM_MANAGER_PROFILE`; with a single profile it is
implied. `python -m steam_manager` is the same program.

Decided with the owner (2026-11-28):

- **Library:** cyclopts. Each command's help comes from its Sphinx docstring.
- **Exit codes:** 0 when a command finishes, a sync whose requests partly failed included (it
  lists them); 1 when it stopped early or its input was wrong, a command line that can't be
  parsed included (cyclopts' own code would be 2).
- **`profile remove`** asks first, since the archive it deletes takes hours to fetch again, and
  the database holds the tracking statuses, custom lists and write log, which nothing can fetch
  (2026-12-08);
  `--yes` skips the question.

Builder's calls (2026-11-29):

- **`catalog import`** prints how many answers the archive took of those it read, by kind and
  country (`Imported <archived> of <read> answers: …`), a line when the archive held answers as
  new or newer for the rest, a line counting the review totals for apps that no store item names
  once loaded, which show without a name until a sync fetches them, the first ten lines it skipped and how
  many more, a line when `steam_games.csv` was missing, then the load's summary. It exits 1
  when either file can't be opened, the raw file is missing, undated, dated in the future, not
  gzip, damaged or cut short, or the table can't be read. `status` counts an import's answers with the sync's, by kind and country.

The builder's calls:

- **`signin`** (milestone 2, part 1, 2026-12-01) reads the credential store before asking Steam
  anything, so a system without one never leaves an authorized device behind. It shows the QR
  code pure black (#000000) on pure white (#FFFFFF), whatever the terminal's theme, and draws a
  renewed code over the old one on a terminal, with any warning written meanwhile above it; after
  it elsewhere. An approval by another account is revoked at Steam, and
  nothing is kept; when that revocation fails, the error names both accounts and says to remove
  steam-manager from the other account's authorized devices. An approved sign-in the credential
  store then fails to keep is revoked at Steam, as best it can, and the error says whether it
  was. A sign-in the profile had is ended first, as `signout` ends it (before the
  code shows, or once a pasted token is checked), so signing in again leaves none working out of
  reach, but for an earlier version's, which the command then names (*The account*). `--token` reads the token without echo at a terminal, or as the first line of
  standard input, never as an argument. It takes the `steamLoginSecure` cookie's value whole
  (`<steamid>%7C%7C<token>`, or decoded) or the token alone, checks the token's account and
  expiry, and asks Steam nothing. Ctrl-C while the code waits exits 130, as cyclopts ends any command, and keeps nothing.
  `--password` (part 2, 2026-12-06) asks for the account name, shown as typed, then the password,
  unseen through `--token`'s reader, then a Steam Guard code, shown: an email's when Steam offers
  one, else the mobile app's, in capitals, and asked again after a wrong one. Offered an approval
  beside the code, the code's prompt adds `, or Enter once approved in the app` (or `by the email's link`), and Enter polls: the mobile app asks for that approval at once (the owner's first run, 2026-12-07).
  Offered only an approval, it says where to approve and polls; without Steam Guard it polls at
  once; offered anything else alone, it names the numbers and stops, and offered nothing at all,
  it says `Steam offered no way to confirm the sign-in` (part 4, 2026-12-10). A code Steam
  throttles (EResult 84) gets the throttled password's text; any other refusal of a code ends it
  with `Steam refused the code (EResult <n>)`. Any other empty answer, or
  input that ended, ends it. The account Steam names must be the profile's before any code is asked, so another one is
  refused with no sign-in to end. The profile's earlier sign-in ends once Steam accepts the
  password and asks for a confirmation steam-manager can give, so a mistyped password, or a
  confirmation it can't give, keeps it (review of #46). The encryption is the standard library's
  arithmetic, with no RSA dependency; a password longer than Steam's key can carry with its
  padding (k − 11 bytes in UTF-8, 245 for a 2048-bit key) is refused, naming the limit, once the
  key is read and before the sign-in is begun (part 4). The machine token Steam gives a client on an account whose Steam Guard is the email's, which
  would spare the next password sign-in its code, isn't kept (builder's call, 2026-12-23). `--token` and `--password` together are an error.
- **`signout`** revokes a QR or password sign-in at Steam, then forgets it; a sign-in that is over
  is only forgotten, and so are a pasted token, which can't be revoked from here, and an earlier version's
  sign-in, which it names (*The account*). A
  sign-in stays kept when Steam doesn't revoke it, refuses for now or can't be reached, and the
  command exits 1, saying so and pointing at the account's
  authorized devices: a working sign-in never ends up out of reach, but for the rare losses of a
  replaced token that *Keeping it* and *Transport* name. `profile remove` signs out first,
  forgets all the credential store keeps for the profile in the same step, and keeps the profile
  when either fails, except on a system with no credential store. `profile show`
  ends with `Signed in: until <UTC time>`, `Signed in: no`, `Signed in: no, the pasted token expired at <UTC time>`, `Signed in: no, an earlier version's sign-in is no longer used: sign in again`, or `Signed in: unknown, <why>` when the store failed. Just before that line, it says
  `IGDB: on`, `IGDB: off` or `IGDB: unknown, <why>` (milestone 2, part 4), then
  `IsThereAnyDeal: on`, `IsThereAnyDeal: off`, `IsThereAnyDeal: off, a key is kept`,
  `IsThereAnyDeal: on, but no key is kept: run steam-manager itad keep` or
  `IsThereAnyDeal: unknown, <why>` (part 5).
- **`igdb keep`** (milestone 2, part 4; builder's calls, 2026-12-09) reads the credential store
  before it asks anything, as `signin` does: a store missing or failed ends it with the store's
  line, and a damaged entry is passed over, since keeping replaces it. It asks for the client
  ID, shown, as `signin --password` asks for the account name, then for the secret, unseen;
  without a terminal they are the first two lines of standard input. It mints a token to check
  them, keeps them, then ends the token with `POST https://id.twitch.tv/oauth2/revoke`,
  `client_id` and `token` as a form body, as Twitch's docs say; a failed end is a warning
  naming the endpoint (part 5, 2026-12-11). Then: `Kept the Twitch app for <steamid>: each sync asks IGDB about every app in the catalog.` An empty answer ends it `no client ID was given` or `no client secret was given`; Twitch refusing, `Twitch refused the client ID and secret (HTTP <status>): nothing was kept`; no answer, `Twitch didn't answer (<error>): nothing was kept`. The entry,
  service `steam-manager-igdb`, user name the SteamID64, holds
  `{"client_id": …, "client_secret": …}`; a damaged one, a blank client ID or secret included (part 5), names the profile, never the entry:
  `the Twitch app kept for <steamid> is damaged: run steam-manager igdb keep`. **`igdb forget`**
  says `Forgot the Twitch app kept for <steamid>.` or `No Twitch app was kept for <steamid>.`
  Neither command prints the client ID or the secret.
- **`itad keep`** (milestone 2, part 5; builder's calls, 2026-12-11) reads the credential store
  before it asks anything, as `igdb keep` does, and passes over a damaged entry. It asks for the
  key, unseen; without a terminal it is the first line of standard input. It checks the key with
  a lookup of `["app/620"]` and that game's prices, which tell IsThereAnyDeal nothing about the
  account, then keeps it: `Kept the IsThereAnyDeal key for <steamid>.`, followed while the
  setting is off by `Set "itad": true in the profile's settings.json to have each sync ask for prices.`
  A blank answer ends it `no key was given`; one holding a character that isn't printable ASCII,
  which httpx2 can't send in a header, ends it before any request with
  `the key holds a character that isn't printable ASCII, as a file saved as UTF-16 or with a byte order mark does: nothing was kept`
  (the final review, 2026-12-12); a refusal,
  `IsThereAnyDeal refused the API key (HTTP <status>): nothing was kept`; no answer,
  `IsThereAnyDeal didn't answer (<error>): nothing was kept`. The entry, service
  `steam-manager-itad`, user name the SteamID64, holds the bare key; a blank one is damaged, and
  the error names the profile, never the entry:
  `the IsThereAnyDeal key kept for <steamid> is damaged: run steam-manager itad keep`.
  **`itad forget`** says `Forgot the IsThereAnyDeal key kept for <steamid>.`, followed while the
  setting is on by `Set "itad": false too, or each sync exits 1 asking for one.`, or
  `No IsThereAnyDeal key was kept for <steamid>.` Neither command prints the key. `profile add --itad`
  sets the setting.
- **A damaged sign-in** (part 1b, 2026-12-02): an entry in the store that isn't a sign-in as
  steam-manager keeps one (not JSON, a key missing, a value of the wrong type) is an error that
  names the profile, never the entry: `the sign-in kept for <steamid> is damaged: run steam-manager signout`. `signout` forgets it, having nothing to revoke, and `signin` replaces
  it.
- **Choosing a profile:** `--profile` takes the SteamID, the profile folder's name. It wins
  over `STEAM_MANAGER_PROFILE`. The choices are the folders holding a settings file, by name;
  none is read to choose, so a file broken by hand stops only its own profile's commands, with
  a line naming the file and each problem, and code 1. One that isn't UTF-8 text, or can't be
  read at all, is named the same way. `profile list` lists the readable profiles, then names
  each broken file, and exits 1. No profile, several and no choice, or an
  unknown one ends the command with a line naming the profiles there are, and code 1.
- **`profile add`** reads a SteamID64 or a profile URL; `--fallback` repeats for more
  countries, in order. A settings error names the setting.
- **`profile remove`** refuses without `--yes` when standard input isn't a terminal: a script
  can't answer the question, and a guess would delete. Answering no keeps the profile and
  exits 0. The folder is moved aside before it is deleted: on Windows, a file another program
  holds open fails the move, and the profile stays whole.
- **`tracking` and `lists`** (milestone 2, part 3). The owner's decisions of 2026-12-08:
  commands, and a CSV import, which replaces after saying what changes and asking, `--yes`
  skipping the question and needed without a terminal; a status apps have is removed only by
  moving them with `--to`, dated today; a custom list exists on its own. The builder's calls:
  - An app is named by its appid or its store page's URL (`store.steampowered.com/app/<id>`,
    `agecheck` included); anything else is refused, named without a query string, a fragment, or a URL's user name
    and password (part 5).
    An app no sync has fetched is accepted, and the command names those the next sync fetches.
  - Names lose their surrounding spaces and match exactly, case included. A name holding a
    control character, a bidirectional one included, is refused, typed or imported (part 5). `tracking set` and
    `lists add` refuse an unknown status or list, naming those there are; only an import
    creates what it names, and says so before it asks.
  - Each change is one transaction that takes the write lock before it reads. The commands
    open the profile without loading what a sync archived, unless no load has filled the Steam
    tables yet; while a load holds the lock, they wait SQLite's 5 s, then end with the
    "another program is writing" line.
  - An import reads a CSV file by its header: `appid` and `tracking_status`, or `appid` and
    `custom_list`, or `custom_lists` as `v_games` writes it; other columns are ignored, so
    one export of `v_games` by its *Tracked* preset imports both. UTF-8, with a byte order mark or without; commas,
    semicolons or tabs, as its first line has them. Every bad row is named by its line, ten and
    then how many more, and nothing changes. It dates what it adds or changes today and reads
    no date. A list the file leaves out is kept, empty.
  - `lists delete` asks only when the list holds apps.
- **`wishlist`, `follow`, `unfollow`, `ignore` and `unignore`** (milestone 4, part 1; builder's calls,
  2026-12-15) change the account's lists on Steam ([Steam writes](#steam-writes-milestone-4)). Apps are
  named as `tracking` names them. Each prints its preview, then asks `Go ahead? [y/N]`. `--yes` skips
  the question; without a terminal it is required, and the command exits 1 with the preview shown. On
  a no it says `Nothing was sent.` and exits 0, as it does, without asking, when nothing would change.
  A profile without a sign-in that can serve exits 1 before any change is sent:
  `<action> needs a sign-in: run steam-manager signin`, or `: <why>` in place of the advice, which
  follows it only when Steam ended the sign-in. The summary says how many apps changed, were in place
  already, failed (naming ten, each with why) and weren't sent, then what fetching the list did, as
  `sync` says it. The code is 1 when an app failed or wasn't sent, when the list couldn't be fetched,
  read or loaded, before or after, or when no sync has fetched it yet. Bulk work from a filter is the
  browser's; a script passes appids as arguments. No command shows the write log:
  `export v_steam_writes` does, and its grid.
  - `wishlist rank` (part 2; builder's calls, 2026-12-16) heads its preview with the ranking, then counts
    the apps whose rank changes as of the last sync, names the first ten with both ranks, and counts those
    only renumbered.
    Without `--by` and `--keep` the profile's ranking says; one given replaces its own part alone, so
    `--keep ""` keeps no rank. With no `--by` and none kept, with a sort SQLite refuses, with a range that
    isn't one, or with `--undo` beside either, it exits 1 before any preview. `--undo` names when the
    ranking it takes back was sent.
  - `wishlist category add|remove NAME APP…`, `match NAME --where SQL`, `rename NAME NEW` and `notify NAME on|off` (part 3; builder's
    calls, 2026-12-16). `add` and `match` take `--create`, without which a name no category has exits 1. An app off the
    wishlist is counted and is no failure. A match's filter runs over `v_wishlist`, where a quoted name that no column
    has is an error, as in a ranking's sort: the grid's reading of it, as text, would keep no row and empty the
    category. An empty filter keeps the whole wishlist.
  - `tag add`, `remove`, `report` and `unreport` (part 4; builder's calls, 2026-12-17) take the tag's name, then the
    apps. `tag add --create` applies a name Steam doesn't list. Their preview says that a vote is public, how many
    apps were never read for the user's tags, which don't show a tag to report, and how long a long run takes.
- **A question whose input ends** without an answer, as at Ctrl-D, counts as one asked without a terminal:
  the command exits 1, saying to confirm with `--yes` (2026-12-16). On Windows the null device passes for a
  terminal, so `< NUL` reached the question and exited 0.
- **Commands that never read the tables** (`profile`, `status`, `db path`, `db check`) don't
  open the profile, and don't load. `db check` opens the database file as it is.
- **`status`** reads the archive, never the database (opening it upgrades an older layout in
  place, as every command does): for each kind and country, the answers archived, the newest
  one's time in UTC, and how many are stale, older than their kind's maximum age (`-` for a
  kind without one: fetched only with another, such as light entries, or read by every sync, as the
  library collections are). A sync fetches again only the stale
  answers it still needs, so this counts more, such as a catalog's apps the account doesn't
  reference, or an answer in a language no longer chosen.
- **`rebuild`** opens the profile rebuilding, so the archive is loaded once, and a load that
  would fail on open doesn't stop it. It prints what the load found: the rows written, then
  each unknown field, each mismatch that happened and each skipped answer, or
  `Nothing unknown, no mismatches.`
- **`db check`** runs SQLite's `integrity_check` and `foreign_key_check` on the database as it
  is, prints both results and exits 1 when either fails. A profile without a database has
  nothing to check, and none is created.
- **An archive from a newer release**, or a file that isn't one, ends any command with the error's
  line and code 1. So do files another program writes for longer than SQLite's 5 s of waiting, such
  as a sync's long load: `another program is writing this profile's files: try again once it ends`,
  never the database's own message, which holds the statement and its values (milestone 2, part
  1b). An archive or database that isn't SQLite at all, or is damaged, ends any command with
  `this profile's archive or database can't be read as SQLite (<SQLite's reason>)`; any other
  error SQLite reports is a bug, and its traceback is shown (part 2, 2026-12-06).
- **`sync`** runs the steps named, or all of them, in their own order. Its progress goes to
  standard error: on a terminal (a tty, whatever `FORCE_COLOR` says) a bar per part, with its count and time left, left on screen
  when the part ends; otherwise one plain ASCII line per part as it ends, with no escape code: `<part>: <done> of <total>`, `<part>: <done>` for a part without a total, or `<part>: done` for one that counted nothing, as a load. A part that failed adds `, failed` to its count, reads `<part>: failed` when it has no total, and its bar says `(failed)`; a bar ends finished, one without a total taking its count as its total, and such a one shows no count while it has counted nothing. A catalog part's total ends as the apps it listed, since a store can gain or lose one between two pages. Renewing the sign-in is a part of its own, `sign-in`, and opening the profile another, `opening`, as it is for `catalog fetch --full`, `catalog import`, `rebuild`, `export`, `web` (a part per profile) and the `tracking` and `lists` commands (milestone 3, part 3): it loads what the archive holds that the database doesn't, the whole archive after a release changes the Steam tables, which takes minutes. An open that skips the load, as a `tracking` or `lists` command's on a loaded profile, shows no part (milestone 3, part 4): its bar would stay on the screen after every quick command. A sync's open of an up-to-date archive still shows `opening: done`. A sync's open runs on its event loop's thread, so a first Ctrl-C waits for it to end and a second stops it, its load rolled back; the bar says `opening (Ctrl-C may wait for it to end; a second one stops it)`. A part Ctrl-C interrupts ends failed: a command's, or the open a sync's second Ctrl-C stops. A sync's first Ctrl-C cancels the sync instead, and the part of the step it stops ends with its count as it stood. The summary goes to standard output: the
  answers fetched by kind, each failed request by its endpoint, or the Steam client's file by its
  name, why each host stopped, then what its loads found, as `rebuild` prints it, the load on
  opening the profile included: it loads what an interrupted sync archived. A load's bar says that
  Ctrl-C waits for it to finish: the load runs in a thread, and its transaction ends before the
  program does. A second Ctrl-C waits too, and a load that fails meanwhile leaves the interrupt to
  end the run.
- **`sync` and the sign-in** (builder's calls, 2026-12-02): a sync that runs `wishlist`,
  `ignored` or `library` first gets an access token from the profile's sign-in, renewing it
  when it must; other steps leave the sign-in alone. A sign-in that can't serve leaves the
  public steps to run. When it is over (expired, revoked), or an earlier version's, the summary ends
  `Sign-in: <why>; run steam-manager signin.` with code 1. A credential store that failed, a
  damaged sign-in, a locked account, or Steam failing to answer the renewal or refusing it for now ends it `Sign-in: <why>.`, also with
  code 1, since signing in again wouldn't help yet. When the store failed to keep a refresh token
  Steam had just given in place of the old one, `<why>` also says whether the sign-in was ended at
  Steam; signing in again is then what helps, once the store works. A system with no credential
  store can't have kept one: the summary ends `Sign-in: <why>.`
  and the code stays 0. Naming `ignored` or `library` on a profile that isn't signed in, or on
  a system with no credential store, exits 1 before any request (the final review, 2026-12-02).
- **`sync` and IGDB** (milestone 2, part 4; builder's calls, 2026-12-09): a sync that runs
  `igdb`, as a plain `sync` does, reads the profile's Twitch app first, before the sign-in
  renews. Twitch refusing it ends the step and lets the others run; the summary then says
  `IGDB: Twitch refused the client ID and secret (HTTP <status>); run steam-manager igdb keep.`,
  with code 1. A credential store that failed, or a damaged entry, skips the step and says
  `IGDB: <why>.`, with code 1. A system with no store keeps no Twitch app: the step is skipped,
  with no line, and the code stays 0. Naming `igdb` for a profile that keeps none exits 1
  before any request: `the profile has no Twitch app for IGDB: run steam-manager igdb keep`, or
  `, and <why>` in place of the advice when the store failed; a damaged entry gives its own
  line alone (part 5). The `IGDB:` line comes before
  the `Sign-in:` line, which ends the summary, and the code is 1 when a host stopped or either
  line calls for it.
- **`sync` and IsThereAnyDeal** (milestone 2, part 5; builder's calls, 2026-12-11): the `itad`
  step runs after `apps`, so every account app has the row the table's foreign key needs, and
  asks the stale account apps in the home country: an answer fetched in another country is
  stale. A sync reads the key only when the setting is on and the step would run; with the
  setting off, the step is left out and the store isn't read. IsThereAnyDeal refusing the key
  ends the step and lets the others run; the summary then says
  `IsThereAnyDeal: the key was refused (HTTP <status>); run steam-manager itad keep.`, with
  code 1. With the setting on and no key the store can give, the step is skipped and the
  summary says `IsThereAnyDeal: <why>.`, with code 1, even on a system with no store, since the
  user asked for prices: `the profile has no IsThereAnyDeal key: run steam-manager itad keep`,
  or `, and <why>` in place of the advice when the store failed or is missing; a damaged entry
  gives its own line alone. Naming `itad` exits 1 before any request with that reason, or, with
  the setting off, `the profile doesn't ask IsThereAnyDeal: set "itad": true in <settings file>`.
  The `IsThereAnyDeal:` line comes after the `IGDB:` line and before the `Sign-in:` line.
- **An empty listing:** after a sync, each country whose latest archived listing holds no app
  is named in a warning on standard error, with a hint that the United Kingdom's code is `GB`,
  not `UK`: a country Steam doesn't know lists nothing, rather than failing.
- **`catalog fetch`** without `--full` asks nothing and exits 1, pointing at `sync catalog`:
  the full catalog takes hours. With `--full`, on a profile none of whose countries has a
  listing archived, it also asks nothing and exits 1: `the catalog isn't listed yet: run steam-manager sync catalog first`.

### Steam endpoints

All on `api.steampowered.com` unless a host is given. None needs a credential.

| Purpose             | Endpoint                                                             | Notes                                                                                                                                                                                                                                                                                                            |
| ------------------- | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| List apps           | `IStoreQueryService/Query`                                           | `sort: 2` (ascending appid; the default sort repeats and skips). 1,000 per page at most. Type filters: games, mods, software. A listing may differ from its reported total by 0.1% at most. A page past a total that shrank mid-listing has no items, and ends it. A page without its total is a failure: retry. |
| Store data by appid | `IStoreBrowseService/GetItems`                                       | Batches of 100 (300 fails). Use `id`, never `appid` (0 on delisted apps). `success: 15` mostly means "not sold in this country". A 200 answer without `store_items` is a failure: retry. So is one with an item that has no integer `id`.                                                                        |
| Lookups             | `IStoreBrowseService/GetStoreCategories`, `IStoreService/GetTagList` | Names of store categories and tags.                                                                                                                                                                                                                                                                              |
| Genre names         | `store.steampowered.com/api/appdetails?filters=genres`               | No endpoint lists genres, so one app is asked per unseen genre, in the store that described it. 1.5 s apart.                                                                                                                                                                                                     |
| Exact review counts | `IUserReviewsService/GetAppReviews`                                  | `languages: ["all"]`, `num_per_page: 1`. `purchase_type` 0 (Steam purchases) for paid apps, 1 (all) for free ones; if the total is more than 2% off `review_count`, try the other. 0.2 s apart.                                                                                                                  |
| Review histogram    | `store.steampowered.com/appreviewhistogram/<appid>`                  | Account apps only. 1 s apart. Its totals are a different figure from `review_count`.                                                                                                                                                                                                                             |
| Current players     | `ISteamUserStats/GetNumberOfCurrentPlayers`                          | Account apps only. A 404 means no figure. 0.2 s apart.                                                                                                                                                                                                                                                           |
| Wishlist            | `IWishlistService/GetWishlist`                                       | By SteamID. Priority 0 means unranked.                                                                                                                                                                                                                                                                           |
| Followed apps       | `IStoreService/GetGamesFollowed`                                     | By SteamID.                                                                                                                                                                                                                                                                                                      |
| Vanity URL          | `steamcommunity.com/id/<name>?xml=1`                                 | Resolves a profile URL to a SteamID without a key.                                                                                                                                                                                                                                                               |

**Signed in** (milestone 2; verified 2026-12-01). Each needs the access token of *The account*:

| Purpose              | Endpoint                                                     | Notes                                                                                                                                                                                                                                                                                                                         |
| -------------------- | ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Library              | `IPlayerService/GetOwnedGames`                               | The notebook's input, plus every free game, played or not (`include_all_free_games`, the owner's decision of 2026-12-02): app info, extended info, free licences and family licences, unvetted apps too. Family-shared apps, listed only once played, carry `family_shared`; `game_count` leaves them out.                    |
| Play times           | `IPlayerService/ClientGetLastPlayedTimes`                    | `min_last_played` 0. First and last play per platform; it also lists played apps the library doesn't hold.                                                                                                                                                                                                                    |
| Private apps         | `IAccountPrivateAppsService/GetPrivateAppList`               |                                                                                                                                                                                                                                                                                                                               |
| Wishlist categories  | `IWishlistService/GetWishlistCategories`                     | `categoryid` comes as text.                                                                                                                                                                                                                                                                                                   |
| Category memberships | `IWishlistService/GetWishlistSortedFiltered`                 | Each item's `category_ids`, as text, beside a partial store item. `GetWishlist` doesn't carry them, signed in or not. One answer held all 3,061 items of the wishlist checked, whatever `page_size` asked.                                                                                                                    |
| Achievement progress | `IPlayerService/GetAchievementsProgress`                     | POST only; up to 100 appids.                                                                                                                                                                                                                                                                                                  |
| Game notes           | `IUserGameNotesService/GetGamesWithNotes`, `GetNotesForGame` | POST only. The account checked had none, so their fixtures follow the notebook's columns.                                                                                                                                                                                                                                     |
| Ignored apps         | `store.steampowered.com/dynamicstore/userdata/`              | The login cookie. `rgIgnoredApps` maps an appid to a reason: 0 is "not interested", 2 "owned elsewhere" (Augmented Steam's docs).                                                                                                                                                                                             |
| Applied tags         | `store.steampowered.com/app/<appid>/`                        | The login cookie. The second list the page gives `InitAppTagModal`: each tag of the user's with `tagid`, `name`, `browseable`, `is_reported`, `report_type` and `weight`. A signed-out page gives an empty one, so the page must also name the account (`g_AccountID`, 0 when signed out). An app without a page answers 302. |

**Signed-in writes** (milestone 4; part 1's verified live 2026-12-15, part 2's ranking and part 3's
categories 2026-12-16, each change undone). All POST, and each sets a state, so one sent again changes nothing more:

| Purpose                                  | Endpoint                                                   | Sent                                                                                                                                                                           | Done                                                                                                                                                                      | Refused, with nothing changed                                                                                                                                   |
| ---------------------------------------- | ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Add to, remove from, the wishlist        | `IWishlistService/AddToWishlist`, `RemoveFromWishlist`     | `access_token` in the query string, `appid` in `input_json`                                                                                                                    | `x-eresult: 1` and `{"response": {"wishlist_count"}}`                                                                                                                     | 200 with another `x-eresult` and an empty `response`: 2 for an app already on the wishlist, 42 for one already off it, 8 for no such app. A refused token: 401. |
| Follow, unfollow                         | `store.steampowered.com/explore/followgame/`               | The login cookie and a `sessionid` cookie; the form's `sessionid`, the same, `appid`, and `unfollow=1` to unfollow                                                             | 200 `true`                                                                                                                                                                | 500 `false` for an app already in that state, 404 `null` for no such app. No login or `sessionid` cookie: 401 `null`.                                           |
| Ignore, unignore                         | `store.steampowered.com/recommended/ignorerecommendation/` | The same cookies; `sessionid`, `appid`, `remove` (0 or 1) and `ignore_reason` (0 or 2, as `rgIgnoredApps` gives them)                                                          | 200 `{"success": true}`, sent again too; another reason replaces the one it had                                                                                           | No login cookie: 400 `{"success": false}`.                                                                                                                      |
| Rank the wishlist                        | `store.steampowered.com/wishlist/action`                   | The login cookie, the header `x-valve-request-type: mutationAction` and the JSON `{"m": "Reorder", "mp": [[{"appid", "priority"}, …]]}`, as the store's wishlist page sends it | 200 `{"data": {"result": 1}}`                                                                                                                                             | 200 with another `result`: 15 without the login.                                                                                                                |
| Put in, take out of, a wishlist category | `IWishlistService/SetWishlistItemCategoryBulk`             | As the wishlist's, with `appids` (the store's page sends up to 256), `categoryid` as text, or `category_name` to create one (sent once, never retried), and `remove`           | `x-eresult: 1` and `{"response": {"category": {…}, "appids_updated": […], "appids_failed": […]}}`, `category` as `GetWishlistCategories` gives it, an empty list left out | An app off the wishlist is in `appids_failed`, whether put in or taken out, and stays off it.                                                                   |
| Rename a wishlist category               | `IWishlistService/RenameWishlistCategory`                  | `categoryid`, `name`                                                                                                                                                           | `x-eresult: 1` and an empty `response`                                                                                                                                    |                                                                                                                                                                 |
| A category's notifications               | `IWishlistService/SetWishlistCategoryNotifications`        | `categories`, each with `categoryid` and `notification_opt_in`                                                                                                                 | `x-eresult: 1` and an empty `response`                                                                                                                                    |                                                                                                                                                                 |

The `sessionid` is any text, as long as the cookie and the form agree. Every list showed each change
at its next read, within 3 seconds, and still did 30 seconds later. An app put back on the wishlist is
unranked (`priority` 0) and dated the day it returns: Steam keeps neither its rank nor its date.

A ranking changes only the apps it names, so the store's page sends only those whose number changes. One
request took all 3,019 ranked apps of the wishlist checked, 113 KB, in 0.6 seconds, each with the number it
had. Two apps swapped showed so at the next read, at once, and nothing else moved. A `priority` of 0 unranks
an app again. An app off the wishlist is passed over, and stays off it, with the answer still `result` 1;
so is an empty list.

An app put in a category showed there at the next read, at once, and so did one taken out, a new name and the
notifications. An app already in the category, or already out of it, is in neither list of the answer.
Creating a category by its name is the one part not tried live, as Steam has no way to delete one: it comes
from the store's page, which names a new category in the first request and uses the id it answers with from
the second on (read 2026-12-16).

**Applied tags** (part 4, 2026-12-16 and 17):

- Reading works. The signed-in page `store.steampowered.com/app/<appid>/?l=english` (150 to 340 KB, 1 to 2 seconds) calls
  `InitAppTagModal( <appid>, [<the app's tags>], [<the user's>], …)`, each tag with `tagid`, `name` and whether one can browse by it, the app's
  with `count`. The user's have `is_reported` (1, or `null` for a tag applied), `report_type` (2, or `null`) and `weight`
  (-1 for a report, 1 for a tag applied), so the last two say no more than the first. Twenty pages a second apart took 31 seconds
  and none was throttled. Two age-gated apps gave their list without the age form's cookies. An app that doesn't
  exist and a delisted one redirect (302) to the store's home page, so one sent anywhere else isn't called missing: a
  login refuses the token, which ends the step, and any other address is reported without its name.
- Writing works, checked on a tag the app shows. The store's script sends `POST store.steampowered.com/tagdata/tagapp`
  with `appid`, `sessionid`, `tag` (the name) and `tagid` when known; `withdraw=1` takes back a tag or a report, and
  `reporttype=2` reports. The cookies a follow needs are enough. The answer is 200 and an object: `tagid`, `name`,
  `withdraw`, `is_reported`, `browseable` and `weight`.
  - The page's list shows each change at its next read, at once, and a tag applied still showed 30 seconds later.
  - The same vote sent again answers the same and changes nothing more. Applying a tag replaces the report of it.
  - An app that doesn't exist gets the same 200, so only its page tells that nothing was tagged.
  - A refusal, seen on 2026-12-16 for every one of these, is a 500 with the body `"15"` (EResult 15, access denied), and the
    page's list shows no change.
- What the application takes for an answer (builder's calls, 2026-12-17): 200 with a JSON object that holds `tagid` is
  done, as the page's script reads it, unless it is 0 or isn't the tag sent by its id; a 500 whose body is Steam's number,
  text or not, is a refusal with that EResult; any other 500 is an outage, retried.

The builder's calls (2026-12-02): a userdata answer with no owned app is a refused token, and
fails as an error answer does, retried; an account that owns no app at all therefore can't load
its ignored apps. Memberships are asked again from the number of items received until a page
adds none, as the notebook did, and each item is archived as its own answer. Signed in, the
`wishlist` step sends the token to `GetWishlist` too, so a private profile's wishlist reads.

The full `data_request` for store data sets every `include_*` flag the notebooks set
(`include_all_purchase_options`, `include_assets`, `include_assets_without_overrides`,
`include_basic_info`, `include_extra_details`, `include_full_description`,
`include_included_items`, `include_links`, `include_optin_registration_tags`,
`include_platforms`, `include_ratings`, `include_release`, `include_reviews`,
`include_screenshots`, `include_supported_languages`, `include_trailers`) and
`include_tag_count: 100`.

The builder's calls, where the owner set no value:

- **Pacing:** `Query` 0.5 s between pages, `GetItems` 1 s between batches, and lookups,
  wishlist, followed apps, vanity URLs and every signed-in request 1 s; Augmented Steam's server
  1 s between apps. The table's values hold for the rest.
- **Light and full entries:** the light catalog comes from `Query` only, with
  `data_request={"include_reviews": true}`. Full entries come from `GetItems` only, 100 at a
  time, so a full catalog resumes batch by batch.
- **Answer kinds:** the archive keeps each answer under its kind:
  - `store_item` (a full entry) and `store_item_light`;
  - `listing` (the appids a country lists, with Steam's total);
  - `store_categories`, `tags` and `app_genres`;
  - `app_reviews` (one per purchase type), `review_histogram` and `current_players`;
  - `wishlist` and `followed_apps`;
  - `review_totals`, an app's exact totals as a Kaggle import carries them;
  - `augmented_app`, source `augmented_steam`: what Augmented Steam's server says about an app;
  - `igdb_app`, source `igdb` (milestone 2, part 4; builder's call, 2026-12-09): one app's share
    of IGDB's two answers, `{"external_games": [...], "game_time_to_beats": [...]}`, each row as
    IGDB sent it: the rows of `external_games` naming the appid, then the times of the games
    they name. An appid IGDB doesn't know is kept as two empty lists, so it ages like any other;
    an answer missing a list is malformed;
  - `itad_app`, source `itad` (milestone 2, part 5; builder's call, 2026-12-11): one app's share
    of IsThereAnyDeal's three answers, `{"game": ..., "prices": ..., "history_low": ...}`, in the
    home country asked: the game id the lookup gave the appid, then the game's items of
    `prices/v3` and `historylow/v1`, each as IsThereAnyDeal sent it, or `null` where it sent
    none. An appid IsThereAnyDeal doesn't know is kept with three `null`s, so it ages like any
    other; an answer missing a key is malformed;
  - signed in (milestone 2): `owned_games`, `last_played_times`, `private_apps`,
    `store_userdata`, `wishlist_categories` and `games_with_notes`, keyed by SteamID;
    `wishlist_item_categories` (one wishlisted app's share of `GetWishlistSortedFiltered`) and
    `achievement_progress` (one app's share of a request for up to 100), keyed by appid, in no
    country; `game_notes`, keyed by appid, or `shortcut-<id>` for a non-Steam game; and
    `applied_tags` (milestone 4, part 4), `{"user_tags": [...]}`, keyed by appid: the one list taken
    from the app's store page, never the page itself;
  - over the client protocol (milestone 5, part 2): `licenses`, keyed by SteamID, and
    `package_info`, keyed by packageid, each the JSON form of Steam's message
    ([*Licenses and app info*](#licenses-and-app-info-milestone-5));
  - from the Steam client's file on the computer (milestone 6): `library_collections`, keyed by
    SteamID ([*Library collections*](#library-collections-milestone-6)).
- **Profiles:** a person's SteamID64 is 76561197960265728 plus a 32-bit account id. A vanity
  URL, or its bare name (letters, digits, `_` and `-`, not digits alone), resolves through
  `steamcommunity.com/id/<name>?xml=1`; a missing one answers 200 with an `<error>` element.
- **New fields:** fields the notebooks' loader never had, and where the loader puts them:
  - seen on 2026-11-15:
    - `extra_details.hardware_compatibility` goes to the table `app_compatibility_test`;
    - `extra_details.dlc_for_purchase` goes to the table `app_dlc`. Its total price goes to
      `app.dlc_formatted_total_price`, and its count to `app.dlc_count`, since Steam lists 200
      DLC at most. Each DLC's content descriptors are checked against its short record, when
      the answer holds one. A DLC listed twice keeps its first row, and a repeat that differs
      from it is a mismatch, `dlc_for_purchase.dlc[] repeats` (2026-12-06). A repeat without
      the first's `highlight_reason` is a highlighted DLC listed again among the others, and
      doesn't differ (2026-12-18);
    - `reviews.counts_all_purchases` goes to `app.counts_all_purchases`;
    - the store categories' `show_in_search` goes to `store_category.show_in_search`;
  - seen on 2026-11-28:
    - `related_items.provides_engine_appid` goes to `app_related`, of kind `engine`;
    - `basic_info.featured_creator_home_clan_account_ids` goes to the table
      `app_featured_creator`. It can't be derived: Steam leaves it out of some apps whose
      credits have creator pages;
    - `basic_info.first_franchise_clan_account_id` goes to `app.first_franchise_creator_id`, a
      reference to the creator page. It can't be derived: a DLC sends its parent's without the
      franchises, and a franchise credit can lack a creator page;
    - `extra_details.music_album`, on soundtracks: its credits, free text, go to the `app_text`
      columns `music_album_artist`, `music_album_composer`, `music_album_label` and
      `music_album_other_credits`, and its tracks to the table `app_track`, in Steam's order;
    - `extra_details.season_pass.milestones[].backfilled_release` goes to
      `season_pass_milestone.backfilled_release`;
    - `extra_details.hardware_compatibility.steam_deck_blog_url` goes to
      `app.steam_deck_blog_url`, as Steam sends it;
    - `extra_details.running_time_minutes`, on videos, goes to `app.running_time_minutes`;
    - the review histogram's `past_events` go to the table `review_event`, in Steam's order, and
      are replaced with the histogram. They are periods the store marks on the review graph,
      most likely of off-topic review activity, which Steam leaves out of the review score
      (builder's check, 2026-12-03): those seen on 2026-11-28 match two review bombs, CD
      Projekt's games in March 2022, after it stopped selling in Russia, which Valve excluded as
      off-topic, and Paradox's games from 2025-02-14, after a Hearts of Iron IV dev diary. Steam
      names them nowhere, their `type` was 0 on every one, and on 2026-12-03 none of those
      apps' histograms sent `past_events` at all, whatever the language or score preference
      asked. Unconfirmed, then: no report reads them.
  - seen on 2026-11-30, on a DLC's own page, where `extra_details.dlc_for_purchase` is that DLC
    with the others it requires, and its total price what they cost together. Neither field
    follows from the DLC rows, which such a page leaves empty. The four answers recorded on
    2026-12-03, two DLC pages from each store, were all there was to read: the Kaggle catalog
    predates both fields.
    - `dlc_for_purchase.dependencies` goes to the table `app_dlc_dependency`: each DLC it
      requires, the package that one is sold in, and its `required` flag, which was true on
      every one seen. A repeated one is handled as a repeated DLC is, under
      `dlc_for_purchase.dependencies[] repeats`;
    - `dlc_for_purchase.packageid`, the DLC's own package, goes to `app.dlc_packageid`.
  - seen on 2026-12-06, on a free-to-keep promotion: a package that gives another away for a
    while, sold at 100% off.
    - a purchase option's `is_free_to_keep` and `free_to_keep_ends` go to `offer_price`, since
      a promotion can differ by country and ends: a later price without them blanks them;
    - its `free_to_keep_base_package`, the package given away, goes to
      `offer.free_to_keep_base_package`, a plain id as `app.dlc_packageid` is;
    - an app's `is_free_temporarily`, sent with `is_free` while the promotion runs, goes to
      `app.is_free_temporarily`.
  - seen on 2026-12-09, by a sync of an app's DLC, and found again on 2026-12-10 on public
    items such as 620 and 223750 (milestone 2, part 4):
    - `extra_details.public_branch_time_updated`, when the build players get last changed, in
      epoch seconds, goes to `app.public_branch_time_updated` as a date, as the notebooks
      store dates;
    - `basic_info.featured_creator_home_apps` (a list of `{appid}`) and
      `basic_info.featured_creator_home_first_app_reason` (Steam's code) are hints for Steam's
      own page, which apps the featured creators' home pages show beside this one and why the
      first: declared and not stored, named in the loader so a sync stops reporting them; a
      field Steam adds inside a featured app is still reported.
  - seen on 2026-12-18, more hints of the same kind, declared and not stored as those are:
    - `basic_info.featured_creator_home_sort`, Steam's code for how the featured apps are
      ordered (1 or 2 on every one seen);
    - each featured app's `creator_clan_account_id`, the creator page that features it.

### Transport

- One httpx2 `AsyncClient` wrapper. Per-host pacing with the intervals above; retries on 429 and
  5xx that honour `Retry-After`; ten failures in a row on a host stop the step that was running,
  and nothing more goes to that host for the rest of the run. Three requests in a row that got
  no answer at all stop their host, or every host when they went to more than one.
- No error message or log line ever contains a query string, token, key or cookie. Tests
  enforce this with arbitrary secrets.

The builder's calls, where the owner set no value:

- Pacing keeps one request in flight per host, and each request waits its own interval after
  the previous answer from that host arrived, as the notebooks paused after each call. Every
  request states its interval; there is no default.
- Up to five retries, as many as the notebooks allowed (`Retry(total=5)`): on 429, 5xx,
  timeouts, refused and dropped connections. The wait is `Retry-After` when the server sends
  one, else 10 s doubling up to 120 s. A `Retry-After` date counts from the answer's `Date`, so
  a clock here that runs fast or slow doesn't change the wait. A `Retry-After` over five minutes
  stops the step at once: nothing more goes to that host, and the sync doesn't stall. An
  attempt times out when one connect, write or read takes over 120 s, so an answer that keeps
  arriving slowly can take longer. The Profile page's sign-in requests are retried once (milestone
  4, part 1).
- A caller that waits the server out (`waits_out`) gets that long 429 or 5xx as a
  `ThrottledError` instead, and the host is neither stopped nor nearer its failures in a row. Only Augmented
  Steam's requests do, since its limit is an hour that ends (builder's call, 2026-11-30).
- Redirects are never followed: a retired Steam endpoint redirects to the store front, and that
  page is not an answer. Each request is sent so, even through a client that follows them.
- The client keeps no cookie a server sets (builder's call, 2026-12-02): the store's answers set
  some, a renewed login cookie could be one, and a kept one would go with every later request to
  that host. The userdata's login cookie is the request's own header.
- POST sends a form body, or a text body such as an IGDB query (milestone 2, part 4), never
  both, and is retried like GET: every POST the application sends reads, sets a state, as a Steam
  write does (milestone 4, part 1), or does what repeating it would do again, such as an IGDB query; a retried Twitch token request only mints another token. One alone is sent once, as
  the caller asks (`retry=False`): the request that creates a wishlist category, which asked again could create
  another that nothing deletes (milestone 4, part 4). A caller can also name the statuses alone that a POST is
  sent again for: Notion can save a write and still answer an error, so the requests that create a database or add
  a row are sent again only on 429 and 529, which say that nothing was done (cloud copies, part 2). PATCH sends a
  text body and is retried like GET: each one the application sends, such as a change to a Notion row, sets a
  state. Headers can be
  given per request, such as the store's login cookie, and never outlive it (milestone 2, part 1).
- Failures in a row are counted per host, so an outage of one source doesn't stop another; a
  success resets the count. A host that stopped is refused at once, without a request, for the
  rest of the run (builder's call, 2026-11-30), so a `Transport` is built per run; it belongs to
  the event loop it first runs in.
- Requests that got no answer at all are also counted across hosts (milestone 2, part 1b). Three
  in a row from one host stop that host: it is down, and the hosts that answer go on. Three in a
  row that went to more than one host stop every host for the rest of the run: several hosts not
  answering means no network, and a sync would otherwise ask each host in turn for about 45
  minutes. An answer from any host, whatever its status, starts that count over. Offline, the
  first host stops about 13.5 minutes in when connections are refused at once (three requests,
  each with 270 s of backoff over its five retries), and every host with the next request to
  another, about 4.5 minutes later; when every attempt times out, about 50 and 16.5 minutes.
- A host that answers but keeps failing stalls its step until ten requests in a row have failed:
  with a plain 5xx, about 45 minutes of backoff (270 s a request); with a 5xx asking
  `Retry-After` 300, about 4.2 hours (1,500 s a request) (milestone 2, part 1b).
- What httpx2, httpcore2 and websockets log below `WARNING` never reaches the log: they record full
  URLs, response headers and whole messages. The transport logs its own lines, naming the endpoint only.
- **WebSockets** (the Steam client sign-in, part A; builder's calls, 2026-12-23): the transport opens them
  too, for Steam's client servers. One that can't be opened fails as a request that got no answer does,
  naming the endpoint and the kind of error, never the error's own text. It takes the proxy and the
  certificates HTTPS requests take, and never follows a redirect either.
- **Steam's client servers** (the same): `ISteamDirectory/GetCMListForConnect` lists the least loaded
  without a key, for the cell ID the logon names, or for 0 when a call needs no account. One is taken
  at random, over `wss://<endpoint>/cmsocket/`, and asked one call at a time, each after its interval. A
  server that can't be reached, closes the connection, stays silent for 10 s, sends what can't be read,
  or answers EResult 48 (TryAnotherCM) or 20 (ServiceUnavailable) is left for another and the call is
  made again: at most three servers a call, two for the browser's sign-in requests, which are retried
  once. A connection is opened when first needed and serves until it is closed
  or lost. Closing it is final: the calls under way fail, so none begins a session nobody would end.
  Logged on, it sends the heartbeat Steam asks for, and logs off before it closes. Two logons are at
  least 10 s apart, as ArchiSteamFarm's are. It sends nothing else: no online status and no game.
- **A lost answer** from a client server is asked for again too, though two calls may not be safe
  to repeat. The first (milestone 2, part 1c) is a renewal whose lost answer held a new refresh
  token. The retry logs on with the old one, which Steam can refuse, and the summary then says to
  sign in again; giving up instead would lose the sign-in too. The new token, which nobody then
  holds, can stay among the account's authorized devices until it expires or is removed there. The
  other is `BeginAuthSessionViaCredentials` (the review of #46, recorded in part 4): a retry after
  a lost answer sends the encrypted password again and begins a second sign-in, the one the command
  goes on with; the first, whose answer was lost, is never approved and lapses. Offered an approval
  in the app, the user may see both, and approving the lost one leaves the command waiting until
  its own sign-in lapses. It is kept: without the retry, one lost answer would make the user begin
  again.

### Raw archive

- A separate SQLite file per profile, so the database stays lean and the archive can be deleted.
- One row per (source, kind, key, country) holding the latest answer, compressed with the
  standard library's `compression.zstd`, and the time it was fetched.
- A batched answer is archived per item (one row per app), so the loader always works on one
  app at a time.

The builder's calls:

- **Layout:** a `STRICT`, `WITHOUT ROWID` table, `answer`, keyed by source, kind, key and
  country. The time is in microseconds since the Unix epoch, UTC; a time without a zone, or one
  outside `datetime`'s range once in UTC, is refused. The body is UTF-8 JSON compressed with zstd.
  Lone surrogates, from half an emoji escaped in Steam's JSON, are kept. A SQLite file holding
  other tables is refused rather than made an archive (milestone 2, part 1b).
- **Latest:** an answer replaces another only if it was fetched later, so a Kaggle import dated
  when the notebook wrote its file never undoes a fresh fetch. A batch is written in one
  transaction, whole or not at all.
- **WAL mode:** the web interface reads while a sync writes. The WAL is cut back to 64 MiB once
  a long read has let it grow (`journal_size_limit`). Each open switches the file to WAL once,
  after checking it is an archive, so a refused file is left as it was. SQLite fails the switch at
  once while another process holds the file, so it is tried again for up to 5 s. A file that
  keeps another journal mode, as on some network shares, is used with one warning per open.
- **Version:** `PRAGMA user_version` holds the layout's version. A file from a newer release is
  refused; it can be deleted, and the next sync fetches it again. An older one is upgraded in
  place when opened. A current one is only read, so opening it never waits for a sync. A new or
  older one is checked again under the write lock (`BEGIN IMMEDIATE`), so two processes opening
  it at once take turns. Of 250 runs of two processes creating, then upgrading, both the archive
  and the database at once, none failed (2026-12-03); before, about one in four did.
- **Marker (layout version 2):** a one-row table, `archive_marker`, holds the file's random id,
  drawn when it was created, and a number drawn at random by each batch put that writes an answer, in the batch's
  own transaction, 0 before the first. A database compares it to the marker it loaded (see
  *Opening a profile*). The number is drawn rather than counted, so a copy of the file and
  its original, which share the id, tell apart once either writes, even as often as the other
  (milestone 2, part 1b). A version-1 file gains the table, with a number of 0, when opened.
- **Damage:** a row that won't decompress is reported with its key, never as a bare zstd
  error.

### Database

- The schema keeps the notebooks' table and column names wherever the concept is unchanged
  (`steam-database.ipynb`, cell 2), so completeness can be checked mechanically against a
  notebook-built file. It is declared with SQLAlchemy Declarative classes using `STRICT`,
  `WITHOUT ROWID`, generated columns and partial indexes.

- Changes from the notebooks' schema: no check restricting countries to BR and US; Steam's
  `formatted_*` price strings are stored instead of derived (the derivation only worked for two
  currencies), as four columns appended to `offer_price` after the notebook's own (builder's
  call); the generated `offer_price.discount_pct` divides before it scales by 100, as Steam
  does, where the notebook scaled first (builder's call, 2026-12-03); `list_entry` is replaced
  by tracking status and custom lists in milestone 2.
  Fields Steam added since the notebooks get columns and tables, listed under *New fields*
  (builder's calls):

  - the columns `store_category.show_in_search`, `app.counts_all_purchases`,
    `app.dlc_formatted_total_price`, `app.dlc_count`, `app.steam_deck_blog_url`,
    `app.first_franchise_creator_id`, `app.running_time_minutes`, `app.dlc_packageid`,
    `app.public_branch_time_updated`, the four
    `app_text.music_album_*`, `season_pass_milestone.backfilled_release` and
    `app_review_histogram.count_all_reviews`;
  - the kind `engine` of `app_related`;
  - the tables `app_compatibility_test` (Steam's compatibility review per device, in Steam's
    order), `app_dlc`, `app_dlc_dependency`, `app_featured_creator`, `app_track` (a
    soundtrack's tracks, in Steam's order) and `review_event` (the periods a review histogram
    marks).

  Event ids (`event_gid`) are uint64 that Steam sends as text, and stay text: they can exceed
  SQLite's INTEGER. `app.is_listed` is 1 when the latest listing of one of the profile's stores
  holds the app; 0 when none does and the app is a game, mod or software, the types a listing
  covers; blank otherwise, and before any listing.

- The notebook's DDL is a test fixture, and every shared table is compared with it column by
  column: name, order, type, NOT NULL, default, generated or not, primary key, foreign keys,
  unique indexes and their conditions, CHECK and generated expressions, `STRICT` and
  `WITHOUT ROWID`. Flags are INTEGER 1 or 0 and dates ISO 8601 text, as the notebooks store
  them (builder's calls).

- Milestone 1 creates the lookup, app, classification, credit, relation, offer, media,
  requirement and review tables, `wishlist_item`, `followed_app`, `augmented_app` and
  the reports `v_app_scores`, `v_games`, `v_wishlist` and `v_followed`. It also creates the store
  page's other lists (links, licence agreements, press quotes, sections, sale pages, Steam
  Awards, purchase notes and sign-up options), which a full entry can send (builder's call).
  `wishlist_item` and `followed_app` come from archived answers, so they are Steam tables. Tables
  for data that needs sign-in arrive in milestone 2.

- Milestone 2's first part adds the signed-in account's tables, as the notebook has them:
  `owned_game` (the library, family-shared apps flagged), `playtime`, `achievement_progress`,
  `game_note`, `private_app`, `ignored_app` (its reason "not interested" for 0, "owned
  elsewhere" for 2, else Steam's number), `wishlist_category` and `wishlist_item_category`.
  Left out, and named so the loader doesn't report them (builder's calls): the library's
  `content_descriptorids` (the full entry's are stored); `GetAchievementsProgress`'
  `percentage` and `all_unlocked`, derived and checked; a membership's partial `store_item`
  (the full entry), `priority` and `date_added` (the wishlist holds them); the notes list's
  `last_modified` and `note_count`; and every userdata field but `rgIgnoredApps`, owed to the
  owner: its wishlist, owned and followed apps, packages, cart, recommended tags and apps,
  curators and their curations, creators followed and ignored, excluded tags and content
  descriptors, hardware used, preferred platforms, languages and display preferences.

- Milestone 2's part 4 adds `igdb_app` (2026-12-09), STRICT, one row per app IGDB knows: the
  IGDB game the appid names, `igdb_game_id` (NOT NULL) and `igdb_game_name`, so a wrong match
  shows; IGDB's three times in whole minutes, `igdb_hastily_minutes`,
  `igdb_normally_minutes` and `igdb_completely_minutes`; and `igdb_time_to_beat_count`, the
  number of submissions they average (the owner's decision). It is a Steam table filled from
  archived answers, so the first open of that release rebuilds the Steam tables once (builder's
  call).

- Milestone 2's part 5 adds `itad_app` (2026-12-11), STRICT, one row per app IsThereAnyDeal
  knows: `country`, the home country asked; `itad_game_id` (NOT NULL); `itad_currency`; the
  best deal now, `itad_best_price_amount_int`, `itad_best_regular_amount_int`, `itad_best_cut`,
  `itad_best_shop` and `itad_best_url`; the historical low, `itad_low_price_amount_int`,
  `itad_low_regular_amount_int`, `itad_low_cut`, `itad_low_shop` and `itad_low_at`; and the
  lows of the last year and three months, `itad_low_1y_amount_int` and `itad_low_3m_amount_int`
  (the owner's decision on the figures). Amounts are IsThereAnyDeal's `amountInt` as sent:
  cents for most currencies, but whole yen, won and rupiah (the spike of 2026-12-12), so they
  are named `*_amount_int`, not `*_in_cents` as Steam's, which count hundredths in every
  currency (builder's call). It is a Steam table filled from archived answers, so the first
  open of that release rebuilds the Steam tables once (builder's call).

- `itad_shop_price` (the owner's request of 2026-12-27, the builder's calls on its shape), STRICT,
  one row per deal of an `itad_app` answer: what a shop asks for the app now. Its key is `appid`
  and `position`, the deal's place in the answer, since a shop can ask two prices for an app: keys
  of two platforms, say, or two editions. Then `shop`, its name; `drm`, a JSON array of the names of
  the deal's DRMs, blank when it has none, as at Steam; `price_amount_int`, `regular_amount_int`
  and `cut`; `low_amount_int`, the answer's `storeLow`, the lowest price recorded at that shop,
  blank when it is `null`; and `url`. The app's `itad_app` row gives the currency and the country,
  yet `appid` refers to `app`: an older release still running deletes such a row without knowing
  this table, and a reference to it would then stop every later load. The table is filled from
  archived answers: a sync asks nothing more, and the first open of that release rebuilds the Steam
  tables once.

- Milestone 5's part 2 adds three tables (builder's calls, 2026-12-26), STRICT and filled from
  archived answers, so the first open of that release rebuilds the Steam tables once:

  - `license`, a row per license of Steam's latest list, ended ones included, keyed by
    `position`, its place there, from 0: `packageid`; `time_created` and `time_next_process`, as dates;
    `payment_method`, in words; `in_force`; `purchase_country_code`; and, as Steam's numbers,
    `minute_limit`, `minutes_used`, `flags`, `license_type`, `territory_code`, `change_number`,
    `owner_id`, `initial_period`, `initial_time_unit`, `renewal_period`, `renewal_time_unit` and
    `master_package_id`. A package, a payment method or flags that Steam leaves out are 0, as the
    protocol has it;
  - `package`, a row per package, keyed by `packageid`: `change_number`; `billing_type`,
    `license_type` and `status`, as Steam's numbers; and `contents`, all that they say, as a JSON
    object. Their `size`, their `sha` and `missing_token`, which would say that Steam held them back,
    are checked against them, not stored;
  - `package_app`, a row per app of a package, keyed by `packageid` and `appid`.

  A license Steam no longer lists loses its row. Its package keeps its own, and its apps, as the
  archive keeps the answer. A package not asked about yet has a blank row. One whose contents
  can't be read is a malformed answer, and what was stored of it stays: contents that end early or
  go on after their end, that hold a kind of value nobody has described or give two the same name,
  that don't start with the number 1, that go under another package's number, or that have no
  `appids` or a text for a number. A text that isn't UTF-8 is kept, with its odd bytes as numbers
  (`\xe9`).

- Milestone 6's second project adds `library_collection_app`
  ([*Library collections*](#library-collections-milestone-6)).

- Steam tables are never migrated: when their schema changes they are dropped and rebuilt from
  the archive. Tables holding the user's own data are migrated with Alembic, whose baseline
  arrives with the first such table in milestone 2 (builder's call: milestone 1 has none).

- Milestone 2's part 3 brings that baseline (builder's calls, 2026-12-08). Its tables, STRICT
  and WITHOUT ROWID, sit on a declarative base of their own, so the Steam tables' drop and
  fingerprint never see them:

  - `tracking_status`: the statuses, each with its position; the baseline adds the five
    defaults, and a status added goes last;
  - `tracked_app`: an app's status and `tracking_status_changed`, the date it last changed; a
    status renamed is renamed on its apps, and one an app holds can't be deleted;
  - `custom_list`, and `custom_list_app`, keyed by appid first; a list renamed or deleted takes
    its apps along.

  No user table references a Steam table: an app can be organized before any sync knows it, and
  a rebuild never touches them. The migrations, in `steam_manager/db/migrations`, are written by
  hand, and a test checks them against the declared tables. Every open runs them first, before
  the Steam tables are checked: a file at this release's revision is only read; otherwise the
  check, made again, and the migrations are one transaction under the write lock. A revision this
  release doesn't know, a newer release's, ends the command with
  `the database was migrated by a newer release (revision <id>); upgrade steam-manager to open it`,
  and nothing changes.

- Milestone 4's part 1 adds the **write log**, `steam_write` (2026-12-15), a STRICT user table, by the
  second migration: `writeid` (its INTEGER PRIMARY KEY), `written_at` (when it was sent, in UTC, as the
  Steam tables have dates), `action` (such as `wishlist remove`), `appid`, `reason` (an ignore's, else
  NULL), `outcome` (`unanswered` until Steam answers, then `done` or
  `failed: <why>`) and `before`, a JSON object of what the change loses: a
  wishlist item's `rank` (its place, from 1, as the store's page counts it; since milestone 4, part 3),
  `priority` (Steam's own number for it, which can skip some, or NULL for an unranked app),
  `date_added` and `wishlist_categories`, or an ignored app's `reason`, NULL when it loses nothing. Like the other user tables, it references no Steam table and outlives a
  rebuild (builder's calls). Part 2 adds `rank` (2026-12-16), the rank a ranking gives the app and NULL for
  any other change, by the third migration: one `ALTER TABLE … ADD COLUMN`, which a user's broken view
  doesn't stop. A ranking's `before` holds `priority` alone, and its rows share one `written_at`. Part 3
  adds `category` (2026-12-16) the same way, by the fourth: the name of the wishlist category an app was put in or
  taken out of. Either loses nothing the row doesn't say, so its `before` is NULL, and the rows of one request
  share one `written_at`.

- A file records each Steam table it holds, with a SHA-256 fingerprint of the DDL that built
  them. Opening it with a release whose fingerprint differs drops the recorded and the declared
  Steam tables, and only those, creates them again and has the caller replay the archive. A
  table holding the user's own data is never dropped (builder's call). Current tables are only
  read, so opening the database never waits for a sync's load. Otherwise the check, made again,
  the drop and the create are one transaction under the write lock (`BEGIN IMMEDIATE`), so two
  processes opening right after an upgrade take turns and only the first rebuilds (milestone 2,
  part 1b).

- A rebuild that stops before it finishes (an interrupted sync, a crash) is redone on the next
  load, never left half-done in silence. The loader keeps its progress inside the Steam tables,
  in `loaded_answer`, so it is dropped with them, and a load is one transaction: one that stops
  writes nothing.

- The database runs in WAL mode so it can be read while a sync writes, switched as the archive
  is, with the same retry and the same warning (milestone 2, part 1b).

- It needs SQLite 3.44 or newer, since the reports order rows inside aggregates. Opening it with
  an older SQLite fails with a message naming both versions (builder's call).

### Reports

The owner's decisions (2026-11-16):

- A **report** is a SQLAlchemy query the application runs with the profile's home country.
  Each one is also written into the database as a `v_*` view of the same name, with the home
  country filled in, so other SQLite tools see it.
- The reports keep the notebooks' view columns, except that the store categories are one list
  column, `store_categories`, instead of one column per store category.
- An app the home store didn't describe shows the describing store's data, named in
  `store_country`, and every price blank, in every report.
- `v_wishlist` has no `recommended_sort_order`: it ranked by the owner's own wishlist
  category, and the profile's ranking (milestone 4, part 2) replaces it.
- `v_games` gains `owned`, `ignored` and the tracking status with their data in milestone 2,
  and never `on_notion`, which names the owner's personal Notion database. `owned` and
  `ignored` came with the signed-in sync (milestone 2, part 1), the tracking status with part 3.

The builder's calls, in the order they were made. *Presets* replaced `v_owned`, `v_ignored`, `v_followed` and `v_tracked`,
which the older ones speak of as they were:

- Milestone 2, part 1 (2026-12-02) adds the notebook's `v_owned`, `v_ignored`,
  `v_achievement_status` and `v_wishlist_category_size`. `v_owned` takes `v_wishlist`'s changes:
  `store_country` after `visible`, the store categories as one list. `v_wishlist` lists each
  item's wishlist categories as one column, `wishlist_categories`, a JSON array of names in
  category order, after `name`, where the notebook made a column per category of the owner's.
- Augmented Steam's figures (the owner's decision, 2026-12-03): `v_games`, after its release
  date, and `v_wishlist`, `v_owned`, `v_followed` and `v_ignored`, last, show seven columns of
  `augmented_app`: HowLongToBeat's three times, the two peaks of players, and Metacritic users'
  and OpenCritic's scores. The table joins by appid, so no report gains a row, and an app never
  asked about shows blanks. An app its server doesn't know has peaks of 0, as it sends them.
- IGDB's time to beat (milestone 2, part 4; the owner's decision of 2026-12-09 on the figures,
  the builder's call on their place): six columns of `igdb_app` follow HowLongToBeat's three
  times wherever those show, in `v_games`, the account reports and `v_tracked`:
  `igdb_hastily_minutes`, `igdb_normally_minutes`, `igdb_completely_minutes`,
  `igdb_time_to_beat_count`, `igdb_game_id` and `igdb_game_name`. The figures from sources
  other than Steam are one set, `outside_columns`: HowLongToBeat's, IGDB's, then the peaks and
  the scores. The table joins by appid, so no report gains a row, and an app IGDB doesn't know,
  or that was never asked about, shows blanks.
- IsThereAnyDeal's prices (milestone 2, part 5; the owner's decision of 2026-12-11 on the
  figures and their place beside Steam's price, the builder's call on their order): thirteen
  columns of `itad_app` follow Steam's price columns, after `combined_discount_pct` in the
  account reports and `v_tracked`, and after `price` in `v_games`: `itad_currency`; the best
  deal's `itad_best_price_amount_int`, `itad_best_regular_amount_int`, `itad_best_cut`,
  `itad_best_shop` and `itad_best_url`; the historical low's `itad_low_price_amount_int`,
  `itad_low_regular_amount_int`, `itad_low_cut`, `itad_low_shop` and `itad_low_at`; then
  `itad_low_1y_amount_int` and `itad_low_3m_amount_int`. The table joins by appid and the
  home country, so no report gains a row, an app IsThereAnyDeal doesn't know shows blanks, and
  prices asked for a former home country stay hidden until a sync asks the new one.
  `itad_game_id` stays out of the account reports: a UUID tells a reader little. `v_games` shows it
  among every column held once per app (2026-12-15). No report shows `itad_shop_price`
  (2026-12-27): a report has a row per app, and which shops count is the user's to say, so a filter
  asks the table, as the one the docs give does.
- The user's own organization (milestone 2, part 3, the owner's decision of 2026-12-08):
  `v_games`, `v_wishlist`, `v_owned`, `v_followed` and `v_ignored` show
  `tracking_status`, `tracking_status_changed` and `custom_lists`, a JSON array of the lists'
  names in name order, blank when there are none. In `v_games` they follow `followed`, where
  the notebook had `status`: the glossary's term replaces the notebook's name (builder's call).
  The other reports show them last. `v_tracked` lists every app with a tracking status or in a
  custom list, by appid, those no sync has fetched included, with blank store columns: the appid
  and the name, the three columns, then `v_followed`'s. Each is looked up by appid, so no report
  gains a row, and the account reports join the app they list by an outer join.
- The write log (milestone 4, part 1; builder's call, 2026-12-15): `v_steam_writes` is `steam_write`,
  newest first, with each app's `name` after `appid`, blank until a sync fetches the app, and `rank`,
  `category` and `tag` after `reason` (parts 2, 3 and 4).
- The applied tags (milestone 4, part 4; builder's calls, 2026-12-17): `v_applied_tags` has a row per app and
  tag, `appid`, `name`, `tagid`, `tag` and `vote` (`applied` or `reported`), by the tag's name and then the
  app's, so that a tag's apps stand together.
- **Missing DLC** (milestone 6; builder's calls, 2026-12-27): `v_games`, after the sizes, and `v_wishlist`
  show `missing_dlc_count`, how many DLC a game lacks, and `missing_dlc_price_in_cents`, what they cost
  together at home now ([Bundle advisor](#bundle-advisor-milestone-6)).
- `v_wishlist` numbers the wishlist in a subquery of its own (2026-12-28). With the numbering in the
  report's own query, SQLite worked out every column of every row, whichever a page asked for: a filter
  took over 20 times as long, and a sort almost three times.
- Each open compares every view with its report and rewrites only those that differ, after an
  upgrade or a change of home country. A current view is only read, so opening the database
  while a sync writes never waits for the sync's lock. Views of other names are left alone.
- Every view column declares INTEGER, REAL or TEXT (2026-12-06). SQLite declares only a table's
  column, so a column a report works out is cast to its storage type: a flag or a count to
  INTEGER, a score or a price to REAL, a label, a date or a JSON list to TEXT. Without it, other
  tools read the column as text. A column whose type can't be told is an error.
- Each report is checked against the notebook's own view SQL (cell 7, run with no categories)
  on the same rows: the same columns in order after the owner's changes, and the same values
  where the home store described the app, but one: `genres` leaves out a genre without a name,
  which the notebook showed by its id. Steam's `appdetails` never names some genres (see *Sync*),
  and their ids meant nothing beside the names (builder's call, milestone 3, part 3). `genres` is
  also a JSON array of the names, as every other list is, where the notebook joined them with
  `, ` (owner's call, 2026-12-21): the grid, the charts and the cloud copies read one shape.
- A price shows only for an app the home store described, and only the home country's: the
  price joins on both, as the notebook's `v_games` showed Brazilian prices only. A bundle's
  price at home can belong to an offer that doesn't hold the app there, so an app another store
  described never borrows it.

The owner's decisions of 2026-12-15 (milestone 3, part 6):

- `v_achievement_status` shows each app's `name` after `appid`, and `v_wishlist_category_size` each
  category's `name` after `categoryid`: the notebook's views showed only the ids.
- `v_games` shows, after the notebook's columns, every column of each table holding one row per
  app, read from the tables' models so that a column a later schema adds shows up by itself, its
  keys and BBCode texts left out: `app` (but the four the notebook's columns show), `app_text`'s
  short texts (its BBCode ones the app page shows; an offer's purchase description in BBCode stays
  out too), the filtered review summary's `review_score` and its
  label, the language and unfiltered summaries as the account reports name them (`language_*`,
  `unfiltered_*`, each with its label), `app_review_histogram` as `histogram_*`, the best offer and
  its `app_offer` row as `offer_*` (its kind and id included), the home price under the account
  reports' names but `fetched_at`, which is `price_fetched_at`, the rest of `augmented_app`,
  `igdb_app` and `itad_app` (`itad_game_id`; not `country`), `owned_game`, `playtime`, whether the
  app is private (`is_private`), `achievement_progress` as `achievements_*`, `wishlist_item` as
  `wishlist_*` and `ignored_app` as `ignored_*`, then the license columns and the sizes, all that it
  shows of `app_info` ([milestone 5](#licenses-and-app-info-milestone-5), parts 2 and 3). Values show as stored, blank where the
  table has no row. Two sets of columns naming the same column fail the build, never one replacing
  the other (builder's calls: the order, the prefixes).
- `v_games` ends with the lists the owner chose, each blank when the app has none: `tags`, a JSON
  array of the tags' names, the heaviest first (then by `tagid`); `applied_tags`, the same of the tags the user
  applied, by name and without the reported ones (milestone 4, part 4); `genres`, `store_categories` and
  `content_descriptorids` as the other reports show them; and `interface_languages`,
  `full_audio_languages` and `subtitle_languages`, JSON arrays of the names of the languages the app
  supports that way, in Steam's order of languages. A tag or language without a name is left out.

The owner's decisions of 2026-12-17 ([Presets](#presets)), by which `v_games` can stand in for the account's lists:

- It lists every **account app**, with review totals or without, such as one the store no longer describes or no sync has
  fetched. Since 2026-12-21 it lists every app the store described too, those without review totals and on no list
  included, and so replaces `v_app_scores`, whose figures it holds; `create_views` drops that view (owner's call). One without a name in the store takes the one its library gives, or else app info's (milestone 5, part 3). `review_count` is blank,
  not 0, where there are no totals.
- After the languages come the facts only the lists had, each with its values: `wishlist_categories`, with
  `library_collections` after it since milestone 6, `hist_positive`,
  `hist_negative`, `active_discounts`, `publishers`, `developers`, `franchises`, `manufacturers`, `demos`,
  `standalone_demos`, `playtests`, `dlc_parent_appids`, `related_f2p_appid`, `related_f2p_header_text`,
  `related_f2p_description_text`, `season_pass_appid`, `interactive_elements`, `rating_type`, `steam_awards`,
  `available_documents`, `genreids`, `anticheat_name_loc` and `rating_descriptors`. The lists' other columns are there under
  the names of the tables' columns, such as `followed` for `is_followed`, or follow from them, such as `packageid` from
  `offer_kind` and `offer_id`. The parity test names each.
- An owned app never played shows 0 in each count of minutes, `playtime_2weeks` included. Its dates stay blank, and so do the
  minutes of an app neither owned nor played.
- The grid counts its rows through a `LIMIT`, as the Chart page does, so that SQLite leaves out the columns and joins the
  filter doesn't read: it won't merge a query that ends in an `ORDER BY` into a count. On the owner's catalog of 224,943
  apps the count of `v_games` fell from 348 to 67 ms; a plain table's grew, from 52 to 116 ms on 4 million rows; and an
  export of every column grew from 9 to 17 seconds (builder's call).

### Loader

- Input: archived answers. Output: rows. It never touches the network.
- An app is replaced in place: its rows are removed and written again in one transaction, so a
  tag or screenshot Steam removed disappears.
- When several answers describe the same app, the most complete one wins: a full entry from the
  home country, then from a fallback country in list order, then from any other country (an
  imported Kaggle record, for a profile outside Brazil and the US), then a light entry, then the
  short record nested inside another app, each of these two in the same country order. Within one
  rank and country the most recently fetched answer wins, whichever source it came from
  (builder's calls: the country order for light entries and short records makes an app the home
  store describes count as described by it, so the reports show its home price). An answer whose
  `success` isn't 1, such as a store's "not sold here", ranks after every answer that succeeded
  (the owner's decision, 2026-11-28). A short record only fills a gap: an app with no row, no
  name, or a failed answer's row, so an app only short records describe keeps the first that
  filled it until a rebuild. An app's failed answer that arrives after a short record filled it
  still yields to that short record, as in a rebuild: the load takes the best of those in the
  full entries of every app that includes it, whether or not it read them, and two fetched at
  once, as an import's are, tie by the including app's key (milestone 2, part 1b).
- A price is always stored under the country it was quoted in. The reports show the home
  country's prices only, so a price in another currency is never mistaken for a local one: a
  profile outside Brazil that imports the Kaggle catalog gets names, tags, reviews and
  descriptions for every app, and prices only for what it has fetched itself (builder's call,
  following the notebooks' rule for dollar prices).
- Answers are validated with Pydantic at this boundary. A field no model declares is counted
  and reported ("fields Steam sent that nothing stores"); a value the schema leaves out as
  derivable is checked against its derivation and mismatches are reported. Both reports must be
  empty on a healthy run. A malformed answer is reported and skipped, never fatal. An app's
  images or a review summary sent as `{}` load as missing, as the notebook's guards had them,
  and a best option that repeats a listed one is checked against it, field by field it sends
  (milestone 2, part 1b). A short record's purchase option isn't stored with its group: it
  sits in `subscriptions` when it renews and in `default` otherwise, in all 1,150,591 of the
  Kaggle catalog of 2026-12-02, so the check derives it from the renewal the offer keeps,
  whatever groups the including page lists. The nine mismatches that catalog's import reported
  under the older check were subscriptions on pages whose own groups leave `subscriptions` out
  (milestone 2, part 1b). That import's other finding, `offer_price.discount_pct: 20`, was
  one bundle, sent by ten pages twice each, exactly 28.5% off: Steam says 28, the notebook's
  formula 29. Steam divides before it scales by 100, so 28.5 comes out a hair under the half;
  in that order, rounded half away from zero, the discount matched all 351,999 options of the
  Kaggle catalog of 2026-12-02 that have an original price, and the generated column and its
  check now work it out so. An answer can send one offer's price twice, on the page and in a
  short record, and the short record can leave fields out: a free-to-keep promotion's record
  sent `discount_pct: 100` without the original price (2026-12-06). A price is written whole,
  so the answer's rows for one offer and country merge into one first: the page's values stand,
  and the record fills only their blanks. The discount is checked only against an option that
  sends an original price.
- Foreign keys are off while loading and `PRAGMA foreign_key_check` runs before the commit, on
  the Steam tables, the only ones a load writes: a user row another tool broke never stops a
  sync, and `db check` still checks every table (2026-12-08). A reference to an app nothing
  else describes gets a blank parent row. The check took 7.9 s
  after loading 26 million rows, a full catalog's import over an account's sync (checked
  2026-12-03). A load takes the write lock (`BEGIN IMMEDIATE`) before its first write, so it
  waits up to 5 s for another process's write instead of failing at once. It reads
  `loaded_country` and `loaded_archive` and turns foreign keys off before that, since the
  pragma does nothing inside a transaction.

The builder's calls (2026-11-28):

- **What changed:** a load compares every archived answer's fetch time with `loaded_answer`, the
  Steam table that records what the tables reflect, and loads again only what changed: an app
  whose own answers changed, and the figures, lists and lookups whose answers changed. A light
  entry alone changes nothing about an app a full entry describes, which ranks before it:
  `loaded_answer.describes` marks the full entry, with a name, that described its app when a
  load read it, until it is fetched again, and an app with one is left as it is. A load that
  describes an app unmarks its other full entries, so an older copy of the archive put back in
  place describes the app from what it holds; a nameless full entry, whose app's name comes
  from a short record, is never marked. Without it, each
  catalog sync after an import would describe every app again from its full entry; with it, the
  load of a catalog sync after an import of 206,738 full entries took about half a minute, by
  its progress spinner's frames
  (checked 2026-12-03). Its cost: a
  later version that reads store items better reaches those apps only through a `rebuild`, so a
  release with such a fix says so, unless it changes the Steam tables, which rebuilds them anyway
  (milestone 2, part 1b). One transaction holds the whole load, and `rebuild` empties the Steam
  tables first in it. A load that finds other countries than the tables were ranked for
  (`loaded_country`) rebuilds them. A load whose archive still shows the marker the tables record
  (`loaded_archive`), for the same countries, has nothing to compare and returns at once.
- **Shared rows:** an app's own rows are replaced. A row apps share (an offer, its price in a
  country, a creator page, a trailer) keeps the newest answer's values, whatever order answers
  load in, as an import's answers, older than a sync's, load after them (the owner's decision,
  2026-11-29). Each keeps `fetched_at`, the time of the newest answer that wrote it, as the
  load's stamps give it; a blank row has none and counts as oldest. An answer at least as new
  replaces the row; an older one only fills the blanks of an offer, a creator page or a trailer,
  and leaves a price as it is, since an answer sends a price whole and a blank original price
  means no discount (builder's call). An offer takes the newer answer's value for each column it
  sends, but `success`, `unavailable_for_country_restriction` and the best offer, which depend
  on the country, follow the newest answer from the home country (`offer.home_fetched_at`), and
  a fallback country only fills what the home country left blank. An offer's groups (its
  discounts and apps in a country, its categories and descriptors) are replaced only by an
  answer at least as new as the one that last wrote their guard: the discounts' price, else the
  offer. An answer that only names an offer as a way to buy writes the offer too, so an older
  answer still gives an offer the groups nothing stored. Builder's calls: a group a newer answer
  emptied comes back from an older answer that holds it, and a group can stay one answer behind
  when an answer that doesn't describe it wrote the offer since.
  A lookup value that contradicts the one already known is reported.
- **Review totals:** every app with a review summary gets them (the owner's decision,
  2026-11-28), exact when Steam's counts are archived: the app's purchase type when within 2%
  of the store's count, else the closer total. An import's `review_totals` stand instead when
  they are newer than every `app_reviews` answer Steam gave the app.
- **The rest:** lookups come from the latest list of each kind, whatever its language; language
  names are Steam's fixed list; `is_listed` follows the latest listing of each of the profile's
  countries, for every app when a listing changed and, at every load, for the rows no answer
  describes (blank parents, rows with only a player count), which any load can add; a
  listing's unknown fields, and a listing that can't be read, are reported by the load that reads
  it new; the wishlist and the
  followed apps are replaced whole. A review histogram, an app's Augmented Steam figures and
  its IGDB time to beat and IsThereAnyDeal prices come from the latest of all their app's
  answers, so an older answer
  imported later never replaces a newer one (milestone 2, part 1b).
- **IGDB's time to beat** (milestone 2, part 4; builder's calls, 2026-12-09): an answer becomes
  at most one row of `igdb_app`. An appid that names no game gets no row. One that names
  several takes the game with the most submissions, then the lowest IGDB id, and a game with a
  time beats one without; the spike of 2026-12-09 found no appid naming two. A game without a
  time gets a row with blank times. Two times for one game, which the spike never saw, make the
  answer malformed: which one counts isn't known, so the app keeps its row and the load says so. Each time is floored to whole minutes, `seconds // 60`, as
  Augmented Steam's server floors HowLongToBeat's, so the two compare alike. A figure IGDB
  leaves out, as it does when nobody submitted one, or sends as `null`, stays blank. The rows'
  own ids and the `uid` are read and not stored, and a `uid` that isn't the app's makes the
  answer malformed (part 5); any other field is reported.
- **IsThereAnyDeal's prices** (milestone 2, part 5; builder's calls, 2026-12-11): an answer
  becomes at most one row of `itad_app`, with the answer's country, and one of `itad_shop_price`
  per deal (2026-12-27). An appid that names no game gets no row. The best deal is the lowest
  `price.amountInt`, then the lowest shop id: a quarter of the spike's games tied. A game
  IsThereAnyDeal has no deal for, which it leaves out of its prices, has blank best and period
  columns; one with no historical low, blank low columns. Amounts in two currencies make the answer malformed, so the app keeps its rows and the
  load says so. Read and not stored: the `id` of the prices and of the historical low, the game
  the answer names; each shop's `id`, which breaks ties, as its name is stored; each amount's
  `amount`, which `amountInt` repeats; each deal's `voucher` (none comes by default, and the
  owner's figures name none), `flag`, `platforms`, `timestamp` and `expiry`; and the prices'
  `all` low, which the historical low repeats with its shop and date. Any other field is
  reported.
- **Signed-in answers** (2026-12-02): each table is replaced whole when one of its latest answers
  changed: the private and the ignored apps from theirs; `owned_game` and `playtime` from the
  library and the play dates; the wishlist categories and memberships from theirs, or when the
  wishlist changed. Play dates win over the library's playtime, which fills only the played apps
  they lack; where both list an app, the library's figures are checked against theirs, a figure one leaves
  out counting as 0. A game's
  own answer (its achievement progress, its notes) counts only while the latest library, or list
  of games with notes, names it, so an app leaving the library loses its row. The achievement
  progress follows the library's rows, not its answer: an answer whose rows can't be built
  leaves both as they were. Only an app the
  wishlist holds keeps a membership, and only in a category the latest list holds. The archive
  keeps the last answer of an app that left the wishlist, so its membership is left out
  uncounted; one in a category the list lacks is counted, and each category's `item_count` is
  checked against its memberships. A malformed
  answer keeps its rows, a list's table or a game's, but memberships always follow the wishlist
  and the categories, so no reference dangles.
- **Malformed answers:** an answer lacking a value its rows need is skipped and reported, named
  without a word of what it holds; any other error is a loader bug and stops the load.

### Derived figures

- Up to 100 reviews, the positive count is `ceil(percent * count / 100)`, exact because Steam
  truncates the percentage. Above 100 it is a midpoint estimate until the exact count is
  fetched, and a flag says which.
- The Bayes average and the Wilson lower bound (99% confidence) are computed in the reports from
  the totals, with the prior taken from every rated app in the database.

### Sync

- Each kind of answer has a maximum age (a setting). A sync fetches what is older, `--force`
  fetches regardless, and an interrupted sync continues from what the archive already holds.
- The network side is asyncio. The database has a single synchronous writer called through
  `asyncio.to_thread`.
- The owner decided on 2026-11-28 that the apps the account apps point at get a full entry
  too, one level deep: their related apps of every kind but `included_app` (parent game,
  demos, playtests, season pass, free-to-play version, engine) and the DLC their store page
  lists. An included app already comes with a short record, and bundles are out. The owner
  added on 2026-12-06 the DLC a DLC's page says it requires (`app_dlc_dependency`).

The builder's calls (2026-11-28):

- **Steps** run in this order, whatever order they are given in, with a load after each:
  `lookups`, `wishlist`, `followed`, `ignored`, `library`, `applied-tags` (milestone 4, part 4),
  `licenses` (milestone 5, part 2: [*Licenses and app info*](#licenses-and-app-info-milestone-5)),
  `collections` (milestone 6: [*Library collections*](#library-collections-milestone-6)),
  `app-info` (milestone 5, part 3), `augmented`, `catalog`, `apps`, `itad` (milestone 2, part 5), `igdb`, `reviews`. The loader
  checks store categories while it reads apps, the apps step reads the account lists from the
  database, and the reviews step reads review summaries from it. A load runs only when the step
  archived something. `augmented` starts once the account lists are loaded and runs alongside
  the later steps (2026-11-30): its answers load with the next load, and once more at the end.
- **Signed in** (builder's calls, 2026-12-02): `ignored` and `library` run only with an access
  token. `wishlist` sends it to `GetWishlist` too, and asks the categories, and each wishlisted
  app's categories with the wishlist or when one of them is stale. `ignored` asks the userdata.
  `library` asks the library, play times, private apps and the list of games with notes, and the
  first of them that fails ends the step: a refused token fails each alike, and a run of failures
  would stop the host for the later steps. Then it asks the achievement progress of every owned
  app, 100 apps a request, and the notes of each game the latest list names. `applied-tags`
  (2026-12-17) reads a store page per app. A page that isn't the account's is asked again as any
  failed request, and ends the step when it stays so, since every page after it would be refused
  alike; an app without a store page of its own (delisted, or never there) is reported, and the
  others go on. The account apps
  are the wishlist's, the followed, the library's and the ignored ones, and from part 3 those
  the user gave a tracking status or put in a custom list (2026-12-08).
- **Country passes:** full entries are asked a country at a time. The home country is asked
  for every stale app; fallback country *n* for the stale apps no earlier country sells. An
  earlier country's answer in the same run decides; for an app no earlier pass asked, the
  loaded row does: an `app` row with `success` 1 and a `store_country` among the earlier
  countries means sold. The run's own answers come first because a row can say sold while
  that country's full entry says it isn't: the loader ranks an older light entry, or a short
  record nested in another app, above an answer that failed. An app whose request failed is
  asked of no later country in that run, whatever its row says: the next sync asks again. A
  load follows each pass.
- **Catalog:** each country whose `listing` is stale is listed again. A fallback's light entries
  are archived only for apps no earlier country's latest listing holds; the listing itself is
  archived whole, so `is_listed` is right for every country.
- **Apps:** full entries for the account apps, then for the apps they point at; then current
  players for the account apps, and one `appdetails` request per genre without a name,
  skipping genres an app asked before also has. `appdetails` leaves out some genres the store
  item lists, as the store page does (5, 6, 22, 30, 33 and 34 on the owner's copy, 2026-12-13),
  so those stay unnamed, and a report's `genres` leaves a genre without a name out (milestone 3,
  part 3). An app whose `app_genres` answer is fresh covers its genres too, unless forced, so such
  a genre's holder is asked once a month (`app_genres`' maximum age), not on every sync, and a
  genre an app gained since its answer is named within that month; a sync of chosen apps asks only
  the chosen apps about their own unnamed genres (milestone 3, parts 4 and 5).
- **Reviews:** exact totals for the account apps above 100 reviews, or for every such app on
  request, the most reviewed first. Their staleness is read from the key of the purchase type
  the app's count matches: 1 if it is free, else 0. Then histograms for the account apps.
- **Augmented:** for a profile that opted in, one request per stale account app to Augmented
  Steam's server, its staleness read from that source's answers alone. Apps never asked go
  first, by appid, then the oldest answers. Throttled twice in a row, the step waits out the
  `Retry-After` of the second 429, or until the rest of the sync ends, whichever comes first;
  when the rest has already ended it doesn't wait, and when the rest ends while it asks, it goes
  on until done or throttled twice. With `--augmented-all` it waits out every hour, and the sync
  waits for it. A `Retry-After` over 65 minutes (`MAX_HOUR_WAIT`, the hour with five minutes
  to spare) isn't the server's hour: in either mode the step ends without waiting (milestone 2,
  part 1b). The summary's `Augmented Steam: N stale apps wait for the next sync.` counts the
  stale apps not asked, whatever ended the step, and shows only when N is above 0; for a sync of
  chosen apps it says `the next sync of these apps`, since a whole sync asks the account apps alone
  (milestone 3, part 4). When such a
  pause ended the step, the line ends `; its server asked for a pause of M min, longer than its hour.` instead of its period.
- **IGDB** (milestone 2, part 4; builder's calls, 2026-12-09): for a profile that keeps a Twitch
  app, every appid in `app`, blank parents included, whose `igdb_app` answer is stale, its
  staleness read from that source's answers alone. Until a listing of one of the profile's
  stores is archived it asks nothing, since IGDB would get the account's apps alone, tied to the
  user's Twitch app; the summary says
  `IGDB: the catalog isn't listed yet; run steam-manager sync catalog.`, and the code stays 0
  (the final review of pull request B, 2026-12-10). It runs after `apps`, so an app tracked
  before any sync is asked once it is fetched. With nothing stale it mints no token: a Twitch
  app holds at most 25. Otherwise it mints one, held in memory for the run alone and never
  stored, and ended once the step is done with it, a stopped host or another error included,
  though not on Ctrl-C, which ends the run at once (part 5, 2026-12-11); then asks 250 appids a batch, `api.igdb.com` paced at 0.25 s and `id.twitch.tv` at
  1 s. A batch that fails is reported by its endpoint and the next is asked; a run of failures
  on the host ends the step, as in the other steps, and so do three failed batches in a row
  (`FAILED_BATCHES`, milestone 3, part 3), with `stopping IGDB's batches: 3 failed in a row`
  among the hosts that stopped.
- **IsThereAnyDeal** (milestone 2, part 5; builder's calls, 2026-12-11): for a profile that turned
  `itad` on and keeps a key, every account app whose `itad_app` answer for the home country is
  stale. It runs after `apps` and before `igdb`, and asks 200 appids a batch,
  `api.isthereanydeal.com` paced at 0.5 s: which game each appid is, then the games' prices and
  their historical lows, three requests a batch. A refused key ends the step, the other steps
  run, and the summary's `IsThereAnyDeal: the key was refused (HTTP <status>); run steam-manager itad keep.` gives code 1; with the setting on and no key the credential store
  can give, the step is skipped with `IsThereAnyDeal: the profile has no IsThereAnyDeal key: run steam-manager itad keep.`, also code 1. A batch that fails is reported by its endpoint and the
  next is asked; a run of failures on the host ends the step, as in the other steps, and so do
  three failed batches in a row, with `stopping IsThereAnyDeal's batches: 3 failed in a row`
  among the hosts that stopped: a home country IsThereAnyDeal doesn't know, such as `XK`
  (HTTP 400, probed 2026-12-12), fails every batch.
- **Maximum ages**, by default: store categories and tags 7 days; the wishlist and the
  followed apps 1 hour (one request each, so a sync run again within the hour, after an
  interruption, skips them); listings 7 days; full entries 1 day; current players 1 day; exact
  review totals 7 days; histograms 7 days (1 s per app); Augmented Steam's answers 14 days
  (1 s per app, or 18 s with `--augmented-all`; the owner, 2026-11-30); IGDB's answers 30 days,
  since a sync asks the whole catalog at once and the averages move slowly (builder's call,
  2026-12-09); IsThereAnyDeal's 1 day, as full entries', since prices change with each sale
  (builder's call, 2026-12-11); an app's genre names 30 days, after which its genres count as
  unasked again (builder's call, 2026-12-14); signed in, the library,
  play times, private apps, userdata, wishlist categories and their memberships, and the list of
  games with notes 1 hour, achievement progress and each game's notes 1 day. Light entries go
  stale with their listing, and genre names are asked only for a genre without one. The tags applied
  to an app known to have one 7 days, as only the user's votes change them (milestone 4, part 4). What
  a package holds 7 days, and the licenses have no age, as they come with a logon (milestone 5, part 2),
  nor have the library collections, which every sync reads again (milestone 6).
  An app's app info 7 days (part 3).
- **Failures:** a request that fails after its retries skips its unit (one batch of 100, one
  app, one listing, one lookup), is reported by its endpoint alone, and the step goes on. A
  listing that strays from Steam's total is reported and its `listing` answer isn't archived.
  A run of failures on a host ends the step that was running, and the host is refused for
  the rest of the run while the later steps go on (builder's call, 2026-11-30). What was
  archived is loaded, the report names each host that stopped, the command exits 1, and no
  exception escapes. A loader error is a bug and propagates. Augmented Steam's hourly limit is
  not a failure: it adds no `Stopped:` line, and the apps it leaves wait for the next sync.
- **Archive writes:** answers asked one app at a time are archived 100 at a time, a batch's
  answers together and light entries a page (1,000) at a time, so a stop loses little and no
  answer costs a transaction of its own. A stop still archives what is waiting.
- **Full catalog:** `catalog fetch --full` runs the country passes over every app with
  `is_listed` 1, and resumes through staleness.
- **Chosen apps** (milestone 3, part 3; the owner's decisions of 2026-12-13): a sync given
  chosen apps runs its per-app steps (`applied-tags` when signed in, `app-info`, `apps`, `augmented`,
  `itad`, `igdb`, `reviews`) on them
  instead of the account apps. `apps` asks no app they point at; `igdb` asks them though no
  catalog is listed, since the owner chose to tell IGDB which apps were chosen; `reviews` gets
  exact totals for those of them above `EXACT_UP_TO` reviews. The caller names the steps and
  forces them. The chosen apps never reach SQL as bound values: the steps intersect them with
  what the database holds in Python, so thousands stay under SQLite's limit.
- **Progress:** a sync tells a `Progress` what it does, a part at a time; parts may overlap,
  since `augmented` runs alongside the later steps. The command line draws it, leaving each
  finished bar above the open ones, and the library's default shows nothing. The parts, each
  beginning even when nothing in it is stale: `lookups`, `wishlist` (its category requests included), `followed`,
  `ignored`, `library`, `notes`, `applied tags`, `players`, `genres`, `histograms` and `augmented`, counting
  requests; `achievements` and `igdb`, counting apps, `igdb` failed when Twitch refuses or
  gives no token; `catalog <CC>`, counting the light
  entries Steam sends against the total its first page reports; `full entries <CC>` and `referenced apps <CC>`,
  counting the apps of that country's pass, a failed batch's included; `review totals`,
  counting apps, since one app's totals can take several pages; and `loading`, with no total.
  While `augmented` waits out the server's hour, a part with no total says until when:
  `augmented: waiting for the server's hour, until <HH:MM> UTC`.
  An import tells its parts the same way: `Kaggle store items`, counting lines, with no total;
  `Kaggle review totals`, counting the table's exact rows; then `loading`. The command line
  shows `opening` before an import's parts, as it does before a sync's steps.

## Tooling

- `pyproject.toml`: `uv_build` backend, `src/` layout, static version. Dependency groups `dev`,
  `test`, `type`, `doc`, `hook`. ruff with `ALL` selected (ignoring COM812, CPY001, D203, D212),
  pylint with the rules that ruff or the type checkers already govern disabled, mypy strict with
  the extra error codes of `stratified-packager`, ty, deptry, pytest strict, branch coverage.
- flake8 with cognitive-complexity, rst-docstrings and pydoclint (Sphinx style, no types).
- prek hooks: meta checks, file hygiene, check-ast, debug-statements, name-tests-test,
  editorconfig-checker, typos, gitleaks, pygrep hooks, uv-lock, uv-sync, sync-with-uv,
  pyproject-fmt, taplo, ruff, flake8, pylint, ty, mypy, deptry, `just --fmt --check`, mdformat,
  renovate-config-validator, actionlint, zizmor.
- Workflows: linting, testing, documentation (Sphinx with warnings as errors, GitHub Pages),
  post-Renovate hooks, pull-request labeler, release (a tag builds the wheel and creates a
  GitHub Release). Renovate keeps dependencies and hook pins current.
- Documentation: Sphinx with MyST, autodoc and sphinx-autodoc-typehints. The command reference
  is generated at build time from the command line's own help, by cyclopts (builder's call,
  2026-12-01).
- Python 3.15-only syntax is used only where every tool in the gate can parse it.

## Reference material

The notebooks are not part of this repository. They live in the owner's `steam-collection`
repository, checked out next to this one (`../steam-collection`). The plans for the schema and
loader pull requests copy what they need from these files, which are authoritative for the
names they define:

- `steam-database/steam-database.ipynb`: cell 2 is the schema (every table and column name);
  cells 3 to 6 are the loader, including which values are left out as derivable and how each is
  derived; cell 7 is the views and the score formulas in SQL; cells 8 and 9 are the checks.
- `steam-database/compare_db.py`: the field-by-field comparison the acceptance check is based
  on.
- `steam-games/steam-games.ipynb`: request shapes, paging, the positive-count estimate, the
  Bayes prior and the Wilson bound.
- `steam-wishlist`, `steam-owned-games`, `steam-account-data`: the per-account requests.
- `CLAUDE.md`: findings about the Steam API, each of which becomes a test.

## Left to the builder

- Module boundaries inside each package, names of private helpers, index choices.
- Default maximum ages per kind of answer, and the exact pacing where the table above gives
  none.
- Which recorded Steam answers become test fixtures (they must be sanitized of account data).
  Builder's call (2026-12-03): one store item per case, named `<appid>-<country>`, an app
  sold in the US but not in Brazil and a playtest among them. No fixture holds a tool: the
  Brazilian store has no item for one, and answered `success` 15, with no type, for each of
  the 14 tools and dedicated servers asked, so a sync in that store never describes one.
- The table and chart libraries of the web interface (milestone 3). Builder's calls: Tabulator
  6.7.1 (part 1) and Chart.js 4.6.3 (part 5), each vendored under `web/static/vendor/`.
