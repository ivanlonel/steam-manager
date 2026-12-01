# Milestone 2, part 1: sign-in and account data — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline, as the roadmap's
> "How a stage runs" says). Steps use checkbox (`- [ ]`) syntax. On approval, copy this plan to
> `docs/superpowers/plans/2026-12-01-m2-part1-signin-account-data.md` and commit it with Task 0.

**Goal:** A user signs a profile in once, by scanning a QR code with the Steam Mobile App (or by
pasting a token), and from then on every sync also gathers the account data only a signed-in
user can read: the library with its playtime, achievement progress, ignored apps, private apps,
wishlist categories and game notes. The library and ignored apps become account apps, and the
database reaches the notebooks' completeness except for the user's own data (part 3).

**Architecture:** Sign-in speaks Steam's `IAuthenticationService` over HTTPS with our own client
(ADR 0001) and keeps the renewable token in the OS credential store through `keyring`. Each sync
mints a short-lived access token from it. The new answers are archived and loaded like every other
(ADR 0002): new kinds, payload models, Steam tables matching the notebook's DDL, and loader
functions. Two new sync steps, `ignored` and `library`, run only when signed in.

**Tech stack:** new runtime dependencies `keyring~=25.7.0` (MIT; the OS credential store) and
`segno~=1.6.6` (BSD, pure Python; the QR code in the terminal). Each is declared by the task that
first imports it.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *Anti-goals*, *The account
(milestone 2)*, *Later milestones*, *Commands*, *Steam endpoints*, *Transport*, *Raw archive*,
*Database*, *Reports*, *Sync*. Roadmap: `docs/superpowers/plans/README.md` ("Owed to later
stages": the transport's POST and headers, the Augmented Steam pin, **Milestone 2**). Gap analysis:
the notebooks' `steam-account-data` (cell 4), `steam-owned-games` (cell 3) and
`steam-database` (DDL in cell 2, loader in cells 5–6, views in cell 7).

## Context

Milestone 1 shipped as v0.1.0. The account-data notebook needs a token copied by hand before every
run; that manual step is what this part removes. Steam's own constraint, from
DoctorMcKay/node-steam-session's README: since 2025-04-30, renewing an access token from a refresh
token (`GenerateAccessTokenForApp`) works over HTTPS only for the **MobileApp** platform type
(WebBrowser gets `AccessDenied`; SteamClient needs a CM connection, milestone 5). Token lifetimes
and the wire format aren't documented, so Task 1 verifies them live before any code depends on
them.

Gap found on 2026-12-01: the notebooks' `steam.sqlite` has 9 tables steam-manager lacks:
`owned_game`, `playtime`, `achievement_progress`, `game_note`, `private_app`, `ignored_app`,
`wishlist_category`, `wishlist_item_category` (this part) and `list_entry` (replaced by
tracking status, part 3), plus the views `v_owned`, `v_ignored`, `v_achievement_status`,
`v_wishlist_category_size` and `v_games`' `owned`/`ignored` columns. Every one needs a sign-in;
`GetOwnedGames` with the token even listed 22 games the Web API key missed, so no key setting is
needed.

## Decisions

**The owner's (2026-12-01):**

- Milestone 2's order: (1) sign-in and account data, this part; (2) username + password + Steam
  Guard sign-in; (3) tracking status and custom lists; (4) IGDB's time-to-beat; (5)
  IsThereAnyDeal's prices.
- **Augmented Steam asks every account app, private ones included.** The library and ignored apps
  join the step through the account apps; profiles that already opted in get the wider set, and
  the setting's help, the usage docs and CHANGELOG say so. This settles the owed "pin" item. The
  list of which apps are private still never leaves the profile folder unasked.

**Builder's calls** (the spec records each, marked so):

- **Sign-in:** a QR session of platform type MobileApp (3), `device_friendly_name` "steam-manager",
  so the sign-in renews itself; Task 1 gates this. `signin --token` takes a pasted
  `webapi_token` instead (from `store.steampowered.com/pointssummary/ajaxgetasyncconfig`), read
  hidden from the terminal or from standard input, never as an argument (shell history, process
  lists). A pasted token is kept until it expires and isn't renewable.
- **The account must match:** a token whose `sub` isn't the profile's SteamID is refused before
  anything is kept. Tokens and the account name Steam returns are never printed.
- **Storage:** one credential-store entry per profile, service `steam-manager`, user the SteamID64,
  holding JSON `{"token": …, "renewable": true|false}`. Nothing else is written anywhere. A machine
  with no credential store can't keep a sign-in, and says so.
- **Sign-out** forgets the entry and revokes the sign-in at Steam if Task 1 finds a method that
  does (S10); otherwise the docs point at Steam's authorized-devices page. `profile remove` signs
  out too.
- **POST:** every POST the application sends reads or is idempotent (polls, renewals with
  `renewal_type` 0, achievement progress, notes), so it is retried like a GET. Settles the owed
  transport items "POST and non-idempotent retries" and "per-request headers".
- **Steps:** `ignored` (the store's userdata) and `library` (owned games, play times, private
  apps, the notes list, then achievement progress and each game's notes), after `followed` and
  before `augmented`. Signed in, the `wishlist` step sends the token (a private profile's
  wishlist works) and also fetches the wishlist categories. Without a sign-in a plain `sync`
  leaves them out silently; naming one (`sync library`) exits 1 and says to sign in.
- **Account apps** = wishlist ∪ followed ∪ library ∪ ignored, as GLOSSARY already says. The library
  includes family-shared apps, flagged in `owned_game.family_shared`, as the notebook did.
- **Loading:** each new table is replaced whole from its latest answers whenever one of them
  changed. A per-item answer (one app's achievements, one game's notes) counts only while the
  latest list answer names it, so an app leaving the library loses its row. Play dates win over
  the library's playtime, which only fills apps play dates lack (notebook cell 6).
- **Not stored, named in the loader with the reason:** the library's `content_descriptorids` (the
  full entry's are stored), `GetAchievementsProgress`' `percentage` and `all_unlocked`
  (derived, and checked), and every userdata field but `rgIgnoredApps` (owed to the owner, listed
  in the spec).
- **Maximum ages:** the one-request lists (owned games, play times, private apps, userdata,
  wishlist categories, the notes list) 1 hour, like the wishlist; achievement progress and each
  game's notes 1 day. **Pacing:** 1 s on every new request.
- **Pull requests:** three, each under 150,000 diff characters: A sign-in (Tasks 0–6), B account
  answers (Tasks 7–11), C sync and reports (Tasks 12–15). No release in this part: the owner picks
  when milestone 2 ships.

## Global Constraints

- CLAUDE.md's rules all apply: test first, each test seen failing; full typing with abstract
  parameters; Sphinx docstrings with an attribute docstring for every field and column;
  `tests/` mirrors `src/`; `__all__` in every new module and new submodules listed in their
  package's `__all__`; suppressions name the rule and the reason; glossary terms; Conventional
  Commits with a body.
- **Secrets never leak:** no token, cookie or query string in a log line, an exception message,
  an export, the archive or the repository. Errors name the endpoint (`endpoint_of`). Objects
  holding a token hide it from `repr` (`field(repr=False)`). Secret properties use
  `.map(lambda text: f"secret-{text}")` (CLAUDE.md's Hypothesis note).
- **Private data stays private:** fixtures recorded in Task 1 are sanitized before they are
  committed (Task 1, step 4); the raw recordings are deleted.
- **Report, don't drop:** every model is a `SteamModel`; a test for a new field asserts
  `unknown_fields(model) == []`.
- **Tests never touch the real credential store:** the store is a `Context` field; only
  `cli.main` passes `keyring.get_keyring()`.
- Each pull request: never a draft; `just check` and `just docs` pass first; one fresh review on
  the most capable model; regrade, fix Critical/Important seen failing first, ledger Minor; merge by
  rebase on green CI; Sourcery one round.

## Review Focus

1. **A refused token answered with 200 and empty data** (userdata's empty lists; the
   `{"response":{}}` of `ClientGetLastPlayedTimes`) is a failure, never an empty library or
   ignored list: Task 7 `test_an_answer_to_a_refused_token_is_a_failure`, Task 12
   `test_a_refused_token_never_empties_a_table`.
1. **A sign-in that expired or was revoked between syncs:** the public steps run, the library stays
   as last loaded, the summary says to sign in again, exit 1: Task 13
   `test_an_expired_sign_in_still_syncs_the_public_steps`.
1. **No credential store** (a headless Linux box): `signin` and `sync` say so in one line, no
   traceback: Task 5 `test_signin_without_a_credential_store_fails_cleanly`, Task 13
   `test_sync_without_a_credential_store_runs_the_public_steps`.
1. **A QR code left unscanned, declined, or Ctrl-C:** nothing kept, no traceback, exit 1: Task 5
   `test_an_abandoned_signin_keeps_nothing`.
1. **A token in a traceback or the archive:** Task 3 `test_repr_never_shows_a_token`, Task 12
   `test_the_archive_never_holds_a_token`.

______________________________________________________________________

## Pull request A: sign-in (`feat/signin`)

### Task 0: The roadmap and this plan

**Files:** Create `docs/superpowers/plans/2026-12-01-m2-part1-signin-account-data.md` (this plan).
Modify `docs/superpowers/plans/README.md`.

- [ ] README: title "Milestones 1 and 2: where they stand"; a **Milestone 2** stage table (parts 1–5
  in the owner's order, part 1 "Sign-in and account data"); move the resolved owed items (transport
  POST and headers, the Augmented Steam pin) into this part's row; record the owner's two decisions.
- [ ] `just prek mdformat` passes. Commit `docs: plan milestone 2, part 1, sign-in and account data`.

### Task 1: Live spike with the owner (gate)

A throwaway script in the scratchpad, never committed:
`uv run --isolated --no-project --with httpx --with segno python -I spike.py`. It never prints a
token: only statuses, `x-eresult` headers, field names, counts and JWT claims other than the
token itself. Recorded bodies go to the scratchpad. Ask the owner before starting; they scan the
code.

- [ ] **S1 wire format:** POST `IAuthenticationService/BeginAuthSessionViaQR/v1/` with form field
  `input_json={"device_friendly_name":"steam-manager","platform_type":3}`. If Steam refuses JSON,
  try `input_protobuf_encoded` (a hand-encoded message, no dependency); record which works.
- [ ] **S2 QR:** render `challenge_url` with segno's `terminal()`, compact and not, in the owner's
  PowerShell; note which scans. **S3 poll:** `PollAuthSessionStatus` with `client_id`, `request_id`
  every `interval` s; record how pending, a refreshed code (`new_challenge_url`), a decline and an
  expired session look.
- [ ] **S4 claims** of the refresh and access tokens: `sub`, `aud`, `exp` (lifetimes).
  **S5 renewal:** `GenerateAccessTokenForApp` (POST, `refresh_token`, `steamid`, `renewal_type` 0).
- [ ] **S6 Web API with the token** (`access_token` parameter): `IPlayerService/GetOwnedGames` (the
  notebook's input), `IPlayerService/ClientGetLastPlayedTimes` (`min_last_played` 0),
  `IAccountPrivateAppsService/GetPrivateAppList`, `IWishlistService/GetWishlistCategories`, and
  `IWishlistService/GetWishlist`: does it carry `category_ids` when asked with the token?
- [ ] **S7 POST methods:** `IPlayerService/GetAchievementsProgress` (10 owned appids),
  `IUserGameNotesService/GetGamesWithNotes` and one `GetNotesForGame` if any.
- [ ] **S8 cookie:** `store.steampowered.com/dynamicstore/userdata/` with
  `steamLoginSecure=<steamid>%7C%7C<access token>`: `rgOwnedApps` non-empty; list every top-level field.
- [ ] **S9 refusals:** S5, S6, S7 and S8 with `secret-not-a-token`: status, `x-eresult`, body shape.
  **S11 paste:** the owner's `webapi_token` works for S6 and S8; its lifetime.
- [ ] **S10 sign-out:** try `IAuthenticationService/RevokeRefreshToken` then `RevokeToken` on the spike's
  refresh token; S5 must then fail. Revoke it in any case, or have the owner remove "steam-manager"
  from the account's authorized devices.
- [ ] **Gate:** S1 (without a protobuf dependency), S5, S6 and S8 pass, or stop and bring the
  findings to the owner (as part 12 did). S6's `category_ids` answer picks Task 7's branch.
- [ ] **Step 4, fixtures:** sanitize one answer of each endpoint into `tests/fixtures/steam/account/`
  and `tests/fixtures/steam/signin/`: every key Steam sent kept; SteamID → `76561197960287930`;
  appids → apps of the existing fixtures (620, 570, 108600, 1172470), consistently; names, category
  names, note titles and content → placeholders; times → fixed plausible values; tokens → fake JWTs
  built by `tests/steam_manager/_tokens.py`; at most 5 items per list. Delete the raw recordings.
- [ ] Record the findings in the spec's *Steam endpoints* (a "Signed in" table with the credential
  each needs) and *The account*; commit fixtures and spec: `docs: record Steam's sign-in and account endpoints`.

### Task 2: POST and per-request headers in the transport

**Files:** Modify `src/steam_manager/transport.py`, `tests/steam_manager/test_transport.py`.

**Produces:** `Transport.get(url, *, interval, params=None, headers: Mapping[str, str] | None = None, allow=(), check=None, waits_out=False)` and
`Transport.post(url, *, interval, params=None, data: Mapping[str, str] | None = None, headers=None, allow=(), check=None) -> httpx.Response`,
both through one private `_request(method, …)` holding today's `get` body.

- [ ] Tests: `test_post_sends_its_data_as_a_form` (method POST, body parses to the data);
  `test_a_post_is_retried_like_a_get` (503 then 200: two requests);
  `test_a_request_carries_only_its_own_headers` (a Cookie on one request, absent on the next);
  property `test_no_secret_in_a_failed_post_or_its_logs` (prefixed secrets in params, data and a
  Cookie header; six 500s; neither `str(error)` nor caplog holds one). Run, see them fail.
- [ ] Implement; run `just test tests/steam_manager/test_transport.py`: pass. Spec *Transport*: the POST
  ruling. Commit `feat(transport): send POST requests and per-request headers`.

### Task 3: Steam's sign-in protocol

**Files:** Create `src/steam_manager/steam/signin.py`, `tests/steam_manager/steam/test_signin.py`,
`tests/steam_manager/_tokens.py`. Modify `src/steam_manager/steam/webapi.py` (`call` gains
`post: bool = False`, `access_token: str | None = None`, `headers`; POST sends `input_json` in
the form body and `access_token` in the query, as the notebook did), its test.

**Produces:**

```text
DEVICE_NAME: Final = "steam-manager"
MOBILE_APP: Final = 3  # EAuthTokenPlatformType
class SignInError(Exception): ...  # message never holds a token
@dataclass(frozen=True, slots=True)
class QrChallenge: client_id: str; request_id: str; url: str; interval: float
@dataclass(frozen=True, slots=True)
class Approval: refresh_token: str | None = field(default=None, repr=False); new_url: str | None = None
@dataclass(frozen=True, slots=True)
class Claims: steamid: int; expires: datetime
async def begin_qr(transport: Transport) -> QrChallenge
async def poll_qr(transport: Transport, challenge: QrChallenge) -> Approval  # SignInError when over
async def renew_access(transport: Transport, *, refresh_token: str, steamid: int) -> str
def token_claims(token: str) -> Claims  # SignInError for anything not a JWT with sub and exp
```

`tests/steam_manager/_tokens.py`: `fake_token(steamid: int, expires: datetime, *, audience: Sequence[str] = ("web",)) -> str` (an unsigned JWT whose signature part starts `secret-`).

- [ ] Tests (fixtures from Task 1): `test_begin_qr_asks_for_a_mobile_app_session` (posted input has
  `platform_type` 3 and `device_friendly_name` "steam-manager");
  `test_poll_returns_nothing_until_approved`, `test_poll_returns_the_new_url_when_the_code_changes`,
  `test_poll_returns_the_refresh_token_once_approved`, `test_poll_raises_when_the_session_is_over`
  (S3's shapes); `test_renew_access_returns_a_new_access_token`,
  `test_a_refused_refresh_token_raises_sign_in_error` (S9); `test_token_claims_reads_the_account_and_expiry`,
  `test_text_that_isnt_a_token_raises_without_echoing_it`; `test_repr_never_shows_a_token`. Fail, implement,
  pass. Commit `feat(signin): speak Steam's QR sign-in and token renewal`.

### Task 4: The credential store

**Files:** Create `src/steam_manager/credentials.py`, `tests/steam_manager/test_credentials.py`.
Modify `pyproject.toml`, `uv.lock` (keyring).

**Produces:**

```text
SERVICE: Final = "steam-manager"
class Credentials(Protocol):  # keyring's backends satisfy it
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...
class CredentialStoreError(Exception): ...  # wraps keyring.errors.KeyringError, no secret
@dataclass(frozen=True, slots=True)
class SignIn: token: str = field(repr=False); renewable: bool
def remember(store: Credentials, steamid: int, sign_in: SignIn) -> None
def recall(store: Credentials, steamid: int) -> SignIn | None
def forget(store: Credentials, steamid: int) -> bool  # whether there was one
async def access_token(transport: Transport, store: Credentials, steamid: int, *, now: datetime) -> str | None
```

`access_token`: `None` when not signed in; a renewable sign-in → `renew_access`; a pasted one →
itself while `token_claims(...).expires > now`, else `SignInError` ("the pasted token expired at
… UTC"). Tests use an in-memory `Credentials` (a dict) and one that raises
`keyring.errors.NoKeyringError`.

- [ ] Tests: `test_a_sign_in_is_kept_per_profile`, `test_forget_says_whether_there_was_one`,
  `test_a_store_that_fails_raises_credential_store_error_without_the_token`,
  `test_no_sign_in_gives_no_access_token`, `test_a_renewable_sign_in_mints_an_access_token`,
  `test_a_pasted_token_is_used_until_it_expires`, `test_an_expired_pasted_token_raises`. Fail,
  implement, pass. Commit `feat(credentials): keep a profile's sign-in in the OS credential store`.

### Task 5: `signin` and `signout`

**Files:** Create `src/steam_manager/cli/signin.py`, `tests/steam_manager/cli/test_signin.py`. Modify
`src/steam_manager/cli/common.py` (`Context` gains `credentials: Credentials` and
`read_secret: Callable[[str], str]`), `cli/__init__.py` (registers at the root with `name="*"`;
`main` passes `keyring.get_keyring()` and a reader using `getpass.getpass` on a terminal, else one
line of standard input), `cli/profile.py` (`show` prints `Signed in: until <UTC time>` or
`Signed in: no`; `remove` forgets), `tests/steam_manager/cli/conftest.py`, `pyproject.toml` (segno).

Copy: `Scan this code with the Steam Mobile App (Steam Guard, then the QR icon) and approve.` then
`Signed in; the sign-in is kept in the system's credential store.` Errors (code 1): `the account that approved is <id>, not this profile's <id>: nothing was kept`; `the token belongs to account <id>, not this profile's <id>`; `the token expired at <time> UTC: copy a new one`; `this system has no credential store steam-manager can use, so it can't keep a sign-in`; `the sign-in wasn't approved in time`. `signout`: `Signed out.` or `Not signed in.`, both 0. The QR code
waits until Steam ends the session (S3) and redraws on a new code; `--token` checks the token with
`token_claims` and asks Steam nothing.

- [ ] Tests (FakeSteam's auth handlers from Task 1's fixtures): `test_signin_shows_a_qr_code_and_keeps_the_refresh_token`,
  `test_signin_redraws_a_new_code`, `test_signin_refuses_another_account`,
  `test_signin_token_keeps_a_pasted_token`, `test_signin_token_refuses_an_expired_or_foreign_token`,
  `test_signin_without_a_credential_store_fails_cleanly`, `test_an_abandoned_signin_keeps_nothing` (an
  expired session and a `KeyboardInterrupt` while polling), `test_no_output_ever_holds_a_token` (capsys
  over every test's output), `test_signout_forgets_and_revokes` (revocation per S10),
  `test_profile_show_says_whether_signed_in`, `test_profile_remove_signs_out`. Fail, implement, pass.
- [ ] Commit `feat(cli): sign a profile in with a QR code or a pasted token`.

### Task 6: Docs, then pull request A

- [ ] `docs/usage/signin.md` (in the usage toctree): what a sign-in gives, the QR steps, the paste
  steps (PowerShell and POSIX), that it appears in Steam's authorized devices as "steam-manager", sign
  out, no credential store. Spec: *Commands* gains `signin [--token]`, `signout`; *The account*
  gains this part's sign-in calls. GLOSSARY: **Sign-in** (the permission a profile keeps to read what
  only the signed-in account sees; *Avoid*: login, session, token). CHANGELOG *Unreleased*.
- [ ] `just check`, `just docs`; `git diff main...HEAD | wc -c` under 150,000. Open PR A, review, fix,
  merge by rebase (the roadmap's steps 3–5).

## Pull request B: account answers (`feat/account-data`)

### Task 7: Answer kinds and endpoints

**Files:** Create `src/steam_manager/steam/account.py`, `tests/steam_manager/steam/test_account.py`.
Modify `answers.py` (kinds), `profiles.py` (`MAX_AGES`), `steam/community.py` (`wishlist`
gains `token: str | None = None`, sent as `access_token`).

**Produces** kinds `OWNED_GAMES`, `LAST_PLAYED_TIMES`, `PRIVATE_APPS`, `STORE_USERDATA`,
`WISHLIST_CATEGORIES`, `GAMES_WITH_NOTES` (keyed by SteamID, 1 hour), `ACHIEVEMENT_PROGRESS` (by
appid, 1 day), `GAME_NOTES` (by appid, or `shortcut-<id>` for a non-Steam game, 1 day), and in
`steam/account.py` (`ACCOUNT_INTERVAL: Final = 1.0`):

```text
async def owned_games(transport: Transport, steamid: int, token: str, *, language: str) -> Answer
async def last_played_times(transport: Transport, steamid: int, token: str) -> Answer
async def private_apps(transport: Transport, steamid: int, token: str) -> Answer
async def store_userdata(transport: Transport, steamid: int, token: str) -> Answer  # the cookie
async def wishlist_categories(transport: Transport, steamid: int, token: str) -> Answer
async def games_with_notes(transport: Transport, steamid: int, token: str) -> Answer  # POST
async def game_notes(transport: Transport, steamid: int, token: str, game: Mapping[str, object]) -> Answer  # POST
async def achievement_progress(transport: Transport, steamid: int, token: str, appids: Sequence[int], *, language: str) -> list[Answer]  # POST, ≤ 100, one answer per app
```

`owned_games` sends the notebook's input (`include_appinfo`, `include_extended_appinfo`,
`include_played_free_games`, `include_free_sub`, `include_family_licenses` true; `skip_unvetted_apps`
false). **Memberships, per S6:** if `GetWishlist` carries `category_ids` with the token, the wishlist
answer holds them and no kind is added; otherwise kind `WISHLIST_ITEM_CATEGORIES` (by appid) from
`GetWishlistSortedFiltered` pages archived per item, plus `GetItemCategories` for each wishlisted
app the pages leave out (delisted ones).

- [ ] Tests: `test_each_endpoint_sends_the_token_as_access_token` (parametrized; never in the path),
  `test_post_methods_are_posted`, `test_owned_games_asks_as_the_notebook_did`,
  `test_achievement_progress_is_archived_one_answer_per_app`,
  `test_more_than_100_apps_in_one_achievement_request_is_refused` (ValueError),
  `test_userdata_sends_the_login_cookie`, `test_an_answer_to_a_refused_token_is_a_failure` (S9's shapes
  and empty userdata are rejected by `check`; ponytail note: an account with no apps at all can't
  load its ignored apps), property `test_no_token_in_a_failure`. Fail, implement, pass. Commit
  `feat(steam): fetch the signed-in account's lists`.

### Task 8: Payload models

**Files:** Modify `src/steam_manager/steam/models/account.py`, its test.

- [ ] One `…Answer` model per kind, every field Task 1 saw declared (userdata's included, so they are
  named rather than unknown). Test: `test_each_recorded_answer_validates_with_no_unknown_fields`
  (parametrized over the fixtures). Fail, implement, pass. Commit
  `feat(steam): model the signed-in account's answers`.

### Task 9: Tables

**Files:** Create `src/steam_manager/db/schema/library.py` (`OwnedGame`, `Playtime`,
`AchievementProgress`, `GameNote`, `PrivateApp`), its test. Modify `db/schema/account.py`
(`IgnoredApp`, `WishlistCategory`, `WishlistItemCategory`), `db/schema/__init__.py` (`__all__`),
their tests, `tests/steam_manager/db/schema/test_base.py` (only `list_entry` is left undeclared).

- [ ] Tests: `test_a_library_table_matches_the_notebook` and the account one, parametrized,
  `differences(table) == []` (the notebook DDL in Context above). Fail, implement, pass. CHANGELOG:
  the new tables rebuild the database once. Commit `feat(db): add the library and account tables`.

### Task 10: Loader

**Files:** Create `src/steam_manager/loader/library.py`, its test. Modify `loader/account.py`,
`loader/__init__.py` (`_Load.run` after the followed list: `_library()`, private apps and
ignored apps through `_replace_list`, `_categories()`, `_achievements()`, `_notes()`), tests.

**Produces:**

```text
# loader/library.py
def library(owned: OwnedGamesAnswer | None, played: LastPlayedTimesAnswer | None, rows: Rows, findings: Findings) -> None
def private(answer: PrivateAppsAnswer, rows: Rows, findings: Findings) -> None
def achievements(answer: AchievementProgressAnswer, rows: Rows, findings: Findings) -> None
def notes(answer: GameNotesAnswer, rows: Rows, findings: Findings) -> None
# loader/account.py
IGNORED_REASONS: Final = {0: "not interested", 2: "owned elsewhere"}  # others stored as their number
def ignored(answer: StoreUserdataAnswer, rows: Rows, findings: Findings) -> None
def categories(answer: WishlistCategoriesAnswer, memberships: Mapping[int, Sequence[int]], rows: Rows, findings: Findings) -> None
```

- [ ] Tests: `test_library_writes_owned_games_and_their_playtime`,
  `test_play_dates_win_over_the_library_playtime` (a differing `playtime_forever` and
  `last_playtime` are reported as mismatches), `test_a_played_app_outside_the_library_keeps_its_playtime`,
  `test_ignored_reasons_read_as_the_notebook_wrote_them` (0, 2 and 7 → "7"),
  `test_an_app_leaving_the_library_loses_its_achievements`, `test_a_game_whose_notes_were_deleted_loses_them`,
  `test_a_category_count_that_disagrees_is_reported`, `test_memberships_off_the_wishlist_are_counted_and_left_out`,
  `test_what_isnt_stored_is_named_not_unknown`, `test_a_rebuild_gives_the_same_rows`. Fail, implement,
  pass. Commit `feat(loader): load the signed-in account's lists`.

### Task 11: Spec, then pull request B

- [ ] Spec: *Steam endpoints* answer kinds and ages; *Database* lists the new tables and what isn't
  stored; *Loader* the replacement rule. `just check`, `just docs`, size check; PR B, review,
  merge.

## Pull request C: sync and reports (`feat/account-sync`)

### Task 12: The signed-in steps

**Files:** Modify `src/steam_manager/sync.py`, `tests/steam_manager/_steam.py` (FakeSteam answers the
account endpoints, refuses a wrong token as S9 showed), `tests/steam_manager/test_sync.py`.

**Produces:** `Step.IGNORED = "ignored"`, `Step.LIBRARY = "library"` between `FOLLOWED` and
`AUGMENTED`; `sync(..., access_token: str | None = None)` (signed-in steps dropped when `None`);
`_ACCOUNT` = union of wishlist, followed, `OwnedGame` and `IgnoredApp` appids. Progress parts
`ignored`, `library`, `achievements`, `notes`; the `wishlist` part counts its category requests.

- [ ] Tests: `test_without_a_sign_in_no_signed_in_endpoint_is_asked`,
  `test_a_signed_in_sync_fills_the_library_and_ignored_apps`,
  `test_library_and_ignored_apps_get_full_entries_and_histograms`,
  `test_achievements_are_asked_for_owned_apps_100_at_a_time`,
  `test_augmented_asks_every_account_app_private_ones_included`,
  `test_a_refused_token_never_empties_a_table`, `test_the_archive_never_holds_a_token` (every
  archived body scanned), `test_a_sync_run_again_within_the_hour_asks_no_list_again`. Fail,
  implement, pass. Commit `feat(sync): fetch the library and ignored apps when signed in`.

### Task 13: `sync` signs in on its own

**Files:** Modify `src/steam_manager/cli/sync.py`, `tests/steam_manager/cli/test_sync.py`.

- [ ] Before the run, `access_token(transport, context.credentials, steamid, now=context.now())`.
  `SignInError` or `CredentialStoreError`: the public steps run, the summary ends "Sign-in: <why>; run steam-manager signin.", exit 1. Naming `library` or `ignored` without a sign-in exits 1
  before any request: "library needs a sign-in: run steam-manager signin".
- [ ] Tests: `test_a_signed_in_profile_syncs_its_library`, `test_an_expired_sign_in_still_syncs_the_public_steps`,
  `test_sync_without_a_credential_store_runs_the_public_steps`, `test_naming_a_signed_in_step_needs_a_sign_in`.
  Fail, implement, pass. Commit `feat(cli): sync the signed-in steps with the profile's sign-in`.

### Task 14: Reports

**Files:** Create `src/steam_manager/db/reports/library.py` (`owned(home_country) -> Report` →
`v_owned`; `achievement_status() -> Report`), `db/reports/ignored.py` (`ignored(home_country)`,
reusing `followed.catalog_columns`), tests. Modify `reports/__init__.py` (registry, `__all__`),
`games.py` (`owned`, `ignored` as EXISTS, at the notebook's positions; its docstring),
`wishlist.py` (`wishlist_categories`: JSON array of names by `categoryid`, ordered inside the
aggregate with `aggregate_order_by` as CLAUDE.md says; `wishlist_category_size()`).

- [ ] Tests: each new report against the notebook's view SQL on the same rows (the existing
  harness and `tests/fixtures/notebook/steam_database_views.sql`); `test_v_owned_marks_private_apps`,
  `test_v_owned_shows_zero_playtime_for_an_unplayed_game`, `test_v_wishlist_lists_each_items_categories`,
  `test_v_games_says_owned_and_ignored`. Fail, implement, pass. Commit
  `feat(reports): add v_owned and v_ignored, owned and ignored in v_games`.

### Task 15: Docs, live check, then pull request C

- [ ] Usage docs: sync steps and what a sign-in adds; reports; Augmented Steam's wider set (the
  owner's decision). Spec: *Sync* steps, ages and parts; *Reports*; *Sources* (Augmented Steam's
  scope). CHANGELOG. Roadmap: part 1 done, owed and deferred items carried.
- [ ] Live check with the owner (they scan): a scratch profile under `STEAM_MANAGER_HOME` in the
  scratchpad; `signin`, `sync wishlist followed ignored library`, then a full `sync` in the
  background; expect `Unknown fields: none`, the owned count Steam's library shows, and every
  mismatch explained. Report counts only. `signout`, delete the scratch profile.
- [ ] `just check`, `just docs`, size check; PR C, review, merge; tell the owner every ruling and
  deferred minor.

## Verification

- Per task: the named tests, seen failing then passing; `just check` before each pull request.
- End to end (Task 15): a real sign-in by QR code, a signed-in sync of the owner's account into a
  scratch profile, `export v_owned` and `export v_ignored` read back, sign-out leaving no
  credential-store entry (`keyring get steam-manager <steamid>` prints nothing).
