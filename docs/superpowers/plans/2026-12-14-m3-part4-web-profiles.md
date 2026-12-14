# The Web Interface: Sign-in, Keys and Profiles in the Browser (milestone 3, part 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** in the browser, sign a profile in (QR code, password and Steam Guard, pasted token) and out;
keep and forget its Twitch app and IsThereAnyDeal key; edit its settings; add and remove profiles;
and start `web` with no profile at all.

**Architecture:** the work the `signin`, `igdb`, `itad`, `profile` and `sync` commands do, without
their prompts and printing, moves to a new package, `steam_manager/actions/`, which the command line
and the server both call. The web package stops importing `cli` (part 3's deferred minor). A
*Profile* page per profile holds its settings, sign-in, keys and *Remove*; a *Profiles* page lists
the profiles and adds one. The server's profiles become a mutable registry. A browser sign-in is a
series of requests: the server keeps the pending challenge per profile in memory (never a token),
and each request talks to Steam once, through its own transport. Five pull requests: **A** part 3's
minors, **B** the `actions` package, **C** the Profile page (settings and keys), **D** adding and
removing profiles, **E** sign-in.

**Tech stack:** what parts 1 to 3 brought (FastAPI, Jinja2, Pydantic bodies, `forms.js`). segno, already
a dependency, draws the QR code as SVG. Nothing new.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *The web interface (milestone 3)*,
*Profiles and settings*, *The account (milestone 2)*. Roadmap: `docs/superpowers/plans/README.md`.

## Context

Part 3 is merged (#70–#73); `main` is at 3d8614c, clean, with no branch or ledger left. No sync runs
on this machine (the owner, 2026-12-14), so the work happens in the main checkout. Sourcery's budget
is spent until 2027-01-07.

**The owner's decisions (2026-12-14):**

- **Sign-in:** the browser offers all three ways, the QR code, the account name and password with
  Steam Guard, and a pasted token, and signs out.
- **Keys:** the browser keeps and forgets both the Twitch app and the IsThereAnyDeal key, each
  checked by its service first, as the commands do, and turns the `itad` setting on and off.
- **Profiles:** the browser adds a profile (served at once, no restart), edits a profile's settings
  (countries, language, the opt-ins, the maximum ages), and removes one, asking first; and
  `steam-manager web` starts with no profile, offering to add the first.

**Builder's calls** (Tasks 8, 11 and 15 write each into the spec):

- **Routes.** `GET /profiles` lists the profiles and adds one (`POST /profiles/add`); `/` shows it
  unless exactly one profile exists, which still opens its grid. `GET /p/<id>/profile` is the
  Profile page; `POST …/settings`, `…/igdb/{keep,forget}`, `…/itad/{keep,forget}`, `…/remove`;
  `POST …/signin/{qr,password,code,poll,token}`, `GET …/signin/qr.svg`, `POST …/signout`. Every
  answer that changes something carries `message` (shown after the reload) or `go` (an address to open).
  Every page's profile nav gains *Profile*, and its SteamID links to `/profiles`.
- **A browser sign-in, step by step.** The challenge waits in server memory, by profile; a new
  beginning replaces it, and an error or the end drops it. Each request opens its own transport with
  `asyncio.run` in its worker thread (the routes stay plain `def`). The page polls every
  `interval` seconds Steam gave (5). The sign-in the profile had ends at the command's moments: before
  a QR code or a pasted token, and once Steam accepts the password. A password sign-in polls only
  when the command would: after a code Steam accepted, once the user says they approved in the app
  or email, or at once when Steam offers approvals alone or nothing to confirm. The QR code is an
  SVG image, black on white with its quiet zone, served with `Cache-Control: no-store`.
- **While the profile's sync runs,** a sign-in, a sign-out or a removal answers 409
  `a sync is running for <steamid>: wait for it to end, or stop it`: a sign-out ends the token the
  sync renews. Keys and settings are not refused: the sync read them when it started.
- **Secrets.** No password, code, token, client secret or key in an answer, a log line, an error or
  the page after it was sent. FastAPI answers a body it can't read with 422 and echoes the input:
  the server answers 400 instead, with each field's location and message, never its input. Secret
  fields are `type=password` with `autocomplete="off"`, except the Steam password
  (`current-password`); signin.js empties the password field once sent.
- **Settings.** One form: home country, fallback countries (typed, separated by commas or spaces),
  language (a list of Steam's codes), Augmented Steam and IsThereAnyDeal (boxes), and a maximum age
  per kind as an ISO 8601 duration, empty for the default, which the box shows as its placeholder.
  `Settings` validates it, and a refusal names each field as `profile add` does; nothing is saved.
  A new home country first rewrites the views through the writer (`create_views`): busy, it answers
  409 with `BUSY` and saves nothing. The save shares the column chooser's lock (both rewrite
  `settings.json`), and the served profile takes the new settings.
- **Adding** runs `profile add`'s work, opens the profile as `web` opens profiles, serves it, and
  opens its Profile page. **Removing** runs `profile remove`'s work (sign out, forget both keys, move
  the folder aside, delete it). The server first stops serving the profile and releases its engines,
  which on Windows hold its files; when the removal fails, it serves the profile again and says why.
  The page asks first, with the command's question.
- **The Sync page,** when a run ends with code 1, shows a link under the summary:
  *Sign-in, keys and settings are on the Profile page.* The summary keeps the command's lines.
- **Left alone:** a profile `profile add` creates while the server runs still shows after a restart.
  The owed `Archive.close()` item stays queued: no request holds an archive.

**The queue:** all 23 of part 3's deferred minors. PR A fixes 20; PR B fixes the other three (the
progress classes, `run_sync`'s `:raise:` lines, the web importing `cli`).

## Global Constraints

- CLAUDE.md's rules: test first; secrets never leak (above); Sphinx docstrings; `__all__` in every
  new module and the package's submodules in `actions/__init__.py`'s; tests mirror `src/`; English.
- The commands' output and exit codes stay as they are: every existing CLI test passes unchanged,
  except where a task says otherwise.
- Commits follow Conventional Commits, at most 72 characters, with a body that says why.
- Every PR: `just check`, plus `just docs` when docs or docstrings changed; under 150,000 diff
  characters (`git diff main...HEAD | wc -c` in Git Bash); never a draft; one fresh reviewer on Opus;
  merged by rebase on green CI.
- Files with LF line endings (`write_bytes` in Python).
- The credential store's entries go by SteamID. Checks against real services use a scratch home and
  another SteamID (Gabe Newell's, 76561197960287930), never the owner's; the owner runs the real
  sign-in by hand (Task 14).

## Review Focus

1. **A secret in an answer:** a malformed body with a password, code, token or key, or a refusal
   from Steam, Twitch or IsThereAnyDeal, never echoes it. Tasks 6 and 13.
1. **Removing a profile whose files another program holds:** the server released its own engines
   first; the failure leaves the profile served and working. Task 10.
1. **Two tabs or a double click:** a second QR beginning replaces the first and the newest is
   polled; adding the same account twice answers `the account has a profile already: …`. Tasks 10, 13.
1. **The profile's sync runs:** a sign-in, sign-out or removal answers 409 and the run goes on.
   Tasks 10, 13.
1. **A settings save that can't apply:** an invalid country or duration names the field and saves
   nothing; a new home country while another program holds the write lock answers 409 and saves
   nothing. Task 6.

______________________________________________________________________

## PR A: part 3's minors

### Task 1: Start the stage

- [ ] `git switch -c fix/m3p4-minors main`. Copy this plan to
  `docs/superpowers/plans/2026-12-14-m3-part4-web-profiles.md`. Roadmap: the paragraph *The owner's
  decisions of 2026-12-14, for part 4* (the three decisions and the plan's file name). Start the
  ledger with the executing-plans scripts.

### Task 2: Sync and command-line minors

- **Files:** `src/steam_manager/profiles.py`, `sync.py`, `cli/output.py`, `browse/grid.py`, `browse/app_page.py`,
  their tests, `tests/steam_manager/cli/test_tracking.py`, `tests/steam_manager/test_sync.py`, CHANGELOG.
- [ ] **The `opening` part:** `open_profile` enters `opening()` only around a load or rebuild that
  runs; migrations and the views stay outside. Tests: `tracking set` on a loaded profile prints no
  `opening:` line on a pipe; `sync`, and a skip-load open whose Steam tables are empty, still do.
  Amend #69's CHANGELOG entry.
- [ ] **Genres:** a genre with a holder whose `app_genres` answer the archive holds is not asked again
  (its answer didn't name it), unless forced; a sync of chosen apps asks no genre names. Tests
  `test_a_genre_asked_before_is_not_asked_again`, `test_force_asks_genre_names_again`,
  `test_chosen_apps_ask_no_genre_names`. The CHANGELOG's and `run_sync`'s "no other app" become true.
- [ ] **Augmented Steam's wording:** `SyncReport` gains `chosen: bool` (set by `sync(apps=…)`), and the
  waiting line says `… for the next sync of these apps` then. One test per wording.
- [ ] **Windows' wait:** `_waiting(attempt, *, platform=sys.platform)` retries a `PermissionError` only on
  `win32`. Test: on `linux` it raises at once.
- [ ] **IGDB's streak:** pin with a test how a batch whose every single-app answer failed counts
  toward the failed batches in a row (today: as answered). If the code shows that is wrong, make it
  count as failed, test first, with a `Ruling:` line.
- [ ] **Docstrings:** `guarded` (a step that only compares values, such as `instr` over two large
  ones, still can outlast the limit); `Section.columns` (a brief section holds `appid`, `name`, `type`);
  `sync.py`'s "account apps" where chosen apps stand in (the `augmented` and `itad` step
  descriptions, `reviews`' `catalog` parameter, ignored with chosen apps, and the `itad()` and
  `augmented()` docstrings).
- [ ] **Tests:** parametrize `test_set_refused_writes_nothing`'s expected prefix over the whole
  standard error; `test_many_chosen_apps_stay_under_sqlites_limit` imports `LOAD_BATCH` and counts every
  statement, not only `SELECT`s.
- [ ] Commits, one per fix.

### Task 3: Web minors

- **Files:** `src/steam_manager/web/syncs.py`, `web/app.py`, `static/sync.js`, `static/forms.js`,
  `templates/app.html`, `templates/sync.html`, their tests.
- [ ] **A `BaseException` in a run:** `Runs._run` records `failed` in a `finally` when nothing else
  was recorded, then lets it propagate. Test: work raising `SystemExit` leaves the state `failed`
  and accepts the next start.
- [ ] **Another profile's run:** `RunState` gains `running: str | None`, the SteamID whose run goes
  on, as text (JavaScript rounds a SteamID64). The page says `A sync is running for <id>.` and
  disables its starts. Test: the second profile's progress names the first.
- [ ] **Starts refused first:** `/sync/apps` answers 409 before asking about a search when a run goes
  on. Add `apps` to `test_one_sync_at_a_time_whatever_the_profile`'s loop.
- [ ] **sync.js:** one poll timer (cleared before each new one); after *Stop*, the button reads
  *Stopping…* and stays disabled until the state leaves `running`; each `<progress>` gets its part's
  name as `aria-label`.
- [ ] **The app page:** `#error` and `#message` move above *Sync this app* and the Organize section,
  so a refusal shows under neither's heading. Template test.
- [ ] `_Chosen.appids`' docstring: skipped when organizing; a sync still asks the sources. `forms.js`'
  second line wrapped at 99.
- [ ] Check in Chrome (scratch copy, memory recipe): Stop's feedback; a second profile's Sync page
  during a run. Roadmap: delete the 20 items fixed. Open PR A, review, merge.

## PR B: the `actions` package

### Task 4: Move the commands' shared work out of `cli`

- **Files:** create `src/steam_manager/actions/{__init__,context,summaries,sync}.py` and
  `tests/steam_manager/actions/{__init__,test_context,test_summaries,test_sync}.py`; modify
  `cli/common.py`, `cli/sync.py`, `cli/output.py`, every `cli` module's `Context` import, `web/app.py`,
  `web/syncs.py`, their tests.
- **Produces** (moved, unchanged in behaviour):
  - `actions/context.py`: `Connect`, `PROFILE_ENV`, `ProfileChoiceError`, `Context`, `reported`.
  - `actions/summaries.py`: today's `cli/output.py` (`git mv`), with its tests.
  - `actions/sync.py`: `SyncOutcome`, `run_sync`, `run_full_catalog` and their private helpers.
    Each lists `:raise:` for the errors `reported` names that it lets through (`SettingsError`,
    a busy `OperationalError`, `DatabaseVersionError`, `ArchiveVersionError`, `ArchiveLayoutError`).
  - `cli/output.py` (new): the progress classes from `cli/sync.py` (`RichProgress`,
    `PlainProgress`, `progress_for`, the bars and lines) and
    `stderr_progress(context: Context) -> RichProgress | PlainProgress`, which `shown_opening` and
    `_Steam` share; their tests move to `tests/steam_manager/cli/test_output.py`.
- [ ] Move with `git mv` where a file moves whole. Every test passes unchanged but for imports.
  `rg -n "steam_manager.cli" src/steam_manager/web` finds nothing.
- [ ] Commit: `refactor: move the commands' shared work out of the cli package`.
- [ ] Roadmap: delete the three items. `just check`, `just docs`, open PR B, review, merge.

## PR C: the Profile page, its settings and keys

### Task 5: Keys and status lines in `actions`

- **Files:** create `src/steam_manager/actions/{keys,profiles}.py` and their tests; modify
  `cli/igdb.py`, `cli/itad.py`, `cli/profile.py`.
- **Produces:**
  - `class KeyRefusedError(Exception)`: a Twitch app or key not kept, and why; never holds it.
  - `async def keep_twitch_app(context: Context, steamid: int, client_id: str, secret: str) -> None`
    and `async def keep_itad_key(context: Context, steamid: int, key: str) -> None`: the commands' checks
    in order (a store that can't keep it, emptiness, printable ASCII, the service's check), with
    their messages; Twitch's token is revoked once the app is kept. Raise `KeyRefusedError` or
    `CredentialStoreError`.
  - `actions/profiles.py`: `invalid(error: ValidationError) -> str` (was `_invalid`);
    `sign_in_line(store, steamid, now) -> str`, `igdb_line(store, steamid) -> str`,
    `itad_line(store, settings) -> str` (were `_signed_in`, `_igdb`, `_itad`). `itad_line` carries no
    command advice: its no-key line is `NO_ITAD_KEY = "IsThereAnyDeal: on, but no key is kept"`, and
    `profile show` adds `: run steam-manager itad keep`.
- [ ] Tests: each function's refusals directly (`test_a_key_that_isnt_printable_ascii_sends_nothing`,
  `test_a_twitch_app_twitch_refuses_is_not_kept`, `test_the_checking_token_is_revoked_once_kept`,
  `test_itad_line_gives_no_command_advice`). The commands call them; their tests pass unchanged.
- [ ] Commit: `refactor: share keeping keys and the profile's lines with the server`.

### Task 6: The Profile page and its settings

- **Files:** create `src/steam_manager/web/{common,profile}.py`, `templates/{nav,profile}.html`,
  `tests/steam_manager/web/{test_common,test_profile}.py`; modify `web/app.py`, `cli/web.py`, the
  templates' navs, `sync.html`, `sync.js`.
- **Produces:**
  - `web/common.py`: `WebProfile` (moved) with `WebProfile.open(folder: Path, settings: Settings) -> WebProfile`
    (its two engines) and `close() -> None`; `served_profile(served, steamid, name=None) -> WebProfile`
    and `refused(error: Exception) -> JSONResponse` (were `_served`, `_refused`). Its
    `settings` docstring becomes "as the server last saved them".
  - `web/profile.py`: `profile_routes(app, served: dict[int, WebProfile], templates, context, runs, saving: threading.Lock) -> None`
    and `form_settings(fields: Mapping[str, str], base: Settings) -> Settings`, which raises
    `SettingsError(invalid(error))`. Fields: `home_country`, `fallback_countries`, `language`,
    `augmented_steam`, `itad` (present means on), `max_age:<kind>` (empty: the default). It validates
    with `Settings.model_validate`, never `model_copy`, which skips validation; `steamid` and
    `columns` come from `base`.
  - `make_web_app` builds `served` as a `dict` and one `saving` lock, which `_choosing` takes too,
    and answers `RequestValidationError` with the 400 above.
- [ ] **Tests** (`TestClient`, `web_context`):
  - `test_profile_page_shows_settings_and_status`: the folder, the form's values, `Signed in: no`,
    `IGDB: off`, `IsThereAnyDeal: off`.
  - `test_settings_save_normalizes_and_keeps_columns`: `" gb "`, `"us, de"`, `german`, `itad=on`,
    `max_age:store_item=PT12H` give GB, (US, DE), german, `itad` on, Augmented Steam off, 12 h,
    and the file keeps its `columns`; the answer's `message` is `Saved the settings.`
  - `test_an_empty_max_age_takes_the_default` (the kind leaves `max_ages`).
  - `test_invalid_settings_name_the_field_and_save_nothing`: `home_country=B` answers 400 starting
    `home_country:`; `max_age:store_item=soon` names `max_ages.store_item`; the file is unchanged.
  - `test_a_new_home_country_rewrites_the_views` (the views' SQL is `reports(home_country="GB")`'s,
    and the grid page's prices follow) and `test_a_new_home_country_while_locked_saves_nothing`
    (`write_locked`: 409 with `BUSY`).
  - `test_a_body_the_server_cant_read_answers_400_without_its_input`: a settings body holding a
    list, and an organize body with `appids: "secret-1"`: 400, and `secret-1` isn't in the answer.
  - Every page's nav links `/p/<id>/profile`; `sync.html` holds the hidden link to it.
  - Existing tests that expect FastAPI's 422 now expect the 400.
- [ ] **Page:** `profile.html`, sections with ids (for `forms.js`' focus): the folder and the three
  status lines, then *Settings*, a `form[data-post]`; the maximum ages in a `<details>`, a row per
  kind of `MAX_AGES`, the default (`TypeAdapter(timedelta)` in JSON mode: `P7D`) as placeholder.
  The profile nav moves into `nav.html`, included with the current page's name. `sync.js` unhides
  the link when `code` is 1.
- [ ] Commits.

### Task 7: Keeping and forgetting keys

- **Files:** `web/profile.py`, `profile.html`, `tests/steam_manager/web/test_profile.py`.
- **Interfaces:** bodies `{client_id, secret}` and `{key}`; messages: `Kept the Twitch app: each sync asks IGDB about every app in the catalog.`;
  `Forgot the Twitch app.` / `No Twitch app was kept.`; `Kept the IsThereAnyDeal key.` plus, with the
  setting off, ` Turn IsThereAnyDeal on in the settings to have each sync ask for prices.`;
  `Forgot the IsThereAnyDeal key.` plus, with it on,
  ` Turn IsThereAnyDeal off too, or each sync ends with an error asking for one.` /
  `No IsThereAnyDeal key was kept.` A `KeyRefusedError` or `CredentialStoreError` answers 400 with its message.
- [ ] Tests, with the fakes the `igdb` and `itad` command tests use: each message above; a refused key
  keeps nothing; `test_no_secret_in_any_answer_or_page` (secrets prefixed `secret-`, as CLAUDE.md
  says) over keep, refusal and the Profile page after.
- [ ] Sections *IGDB* and *IsThereAnyDeal*: the status line, the keep form, and *Forget* with
  `data-confirm` (`Forget the Twitch app? Each sync then stops asking IGDB.` and the key's like it).
- [ ] Commit.

### Task 8: Docs, then PR C

- [ ] Spec: *The owner's decisions for part 4* (all three; the PR's part) and *The builder's calls
  for part 4*: routes, secrets, settings, the Sync link. Amend "The server writes only the user's own
  tables": it also rewrites the views for a new home country, `settings.json` and the credential store.
  `docs/usage/web.md`: *A profile's page*. One line each in `igdb.md`, `itad.md` pointing there.
  CHANGELOG *Added*. The `web` command's docstring.
- [ ] Chrome (scratch home, Gabe Newell's profile): save settings, a refusal, keep the owner's
  IsThereAnyDeal key from `.env` (strip its quotes) under that SteamID, then forget it.
- [ ] `just check`, `just docs`, open PR C, review, merge.

## PR D: adding and removing profiles

### Task 9: `add_profile`, `remove_profile` and `sign_out` in `actions`

- **Files:** `actions/profiles.py`, create `actions/signin.py`, their tests; `cli/profile.py`, `cli/signin.py`.
- **Produces:**
  - `actions/signin.py`: `sign_out(context, steamid) -> bool` (moved from `cli/signin.py`).
  - `class ProfileChangeError(Exception)`: adding or removing failed; says why and what was kept.
  - `async def add_profile(context: Context, account: str, settings: Settings) -> Path`: resolves the
    account, then creates the profile with that SteamID; not found, no answer, or a profile already
    there raise `ProfileChangeError` with the command's messages.
  - `async def remove_profile(context: Context, folder: Path) -> None`: `profile remove`'s work after
    the question, with its two messages.
- [ ] Tests: `test_add_profile_twice_says_it_exists`, `test_remove_profile_signs_out_forgets_and_deletes`,
  `test_a_held_folder_keeps_the_profile` (`Path.rename` raising `PermissionError`). `profile remove`
  becomes `async`; the CLI tests pass unchanged. Commit.

### Task 10: The Profiles page, adding, removing, no profile

- **Files:** `web/profile.py`, `web/app.py`, `cli/web.py`, `static/forms.js`, rename `index.html` to
  `profiles.html`, `profile.html`, tests.
- **Interfaces:** `web/common.py` gains `running_refusal(runs: Runs, steamid: int) -> JSONResponse | None`
  (the sync 409 above), which Task 13 reuses. `POST /profiles/add` takes `account` and the settings fields, and answers
  `{"go": "/p/<id>/profile"}`; `POST /p/<id>/remove` answers `{"go": "/"}`. `forms.js` opens
  an answer's `go` before its form's `data-go`. Adds and removals hold one lock. `app.state.close()`
  replaces `stop_syncs`: it stops the run and waits, then closes every served profile; `cli/web.py`'s
  `finally` calls it and no longer disposes its own list. `web` with no profile serves.
- [ ] **Tests:**
  - `test_index_with_no_profile_offers_add`, `test_profiles_page_lists_and_offers_add`.
  - `test_add_serves_the_new_profile_at_once`: its grid answers 200 and `/` lists both; the
    account given as a profile URL.
  - `test_add_refuses_invalid_settings_before_any_request`, `test_add_refuses_an_unknown_account`,
    `test_adding_twice_says_it_exists`.
  - `test_remove_stops_serving_and_deletes` (404 after, folder gone, both keys and the sign-in forgotten);
    `test_remove_while_its_sync_runs_answers_409` (`gated_context`);
    `test_a_removal_that_fails_keeps_serving` (the grid still answers; the engines were closed first).
  - `test_close_releases_added_profiles`; in `tests/steam_manager/cli/test_web.py`, no profile serves.
- [ ] **Pages:** the Profiles page lists each profile (grid, country, Profile) and the add form
  (account, home country, fallback countries `US`, language, the two boxes, each saying what it
  sends where). The Profile page's *Remove* asks
  `Remove <folder>, its archive, its database and its tracking statuses and custom lists?`
- [ ] Commits.

### Task 11: Docs, then PR D

- [ ] Spec: adding, removing, no profile; amend "A profile created while it runs shows after a
  restart" (one the browser adds shows at once). `docs/usage/web.md` *Profiles*; `profiles.md`
  points there; `getting-started.md` mentions starting from the browser. CHANGELOG.
- [ ] Chrome: start `web` on an empty scratch home, add Gabe Newell's profile by URL, remove it.
- [ ] `just check`, `just docs`, open PR D, review, merge.

## PR E: sign-in

### Task 12: The sign-in's shared pieces

- **Files:** `actions/signin.py`, `cli/signin.py`, tests.
- **Produces** (moved: `SCAN`, `CODE`, `OR_APPROVED`, `APPROVE`, `owned` from `_owned`):
  - `SIGNED_IN = "Signed in; the sign-in is kept in the system's credential store."`
  - `def confirmations(challenge: PasswordChallenge, steamid: int) -> tuple[Guard | None, Guard | None]`:
    the code to ask for (the first of `CODE`'s) and the approval to wait for (the first of
    `APPROVE`'s); raises `SignInError` with the command's messages for another account's name, no
    confirmation offered, or only confirmations it can't give.
  - `def pasted_token(text: str, steamid: int, *, now: datetime) -> str`: the cookie unquoted, its part
    after `||`, checked by `check_token`.
- [ ] Tests: `confirmations` over each guard set; `pasted_token` with an encoded cookie, a bare token,
  another account's. `_typed` and `signin --token` use them; the CLI tests pass unchanged. Commit.

### Task 13: The sign-in routes

- **Files:** create `src/steam_manager/web/signin.py`, `tests/steam_manager/web/test_signin.py`; `web/app.py`.
- **Produces:** `signin_routes(app, served, context, runs) -> None`, holding
  `pending: dict[int, _Pending]`, where `_Pending` is the challenge and, for a password, its code guard.
  Answers:
  - `POST …/signin/qr` → `{"state": "scan", "interval"}`; `GET …/signin/qr.svg` → the code
    (`segno`, `kind="svg"`, `dark="#000"`, `light="#fff"`), or 404 when no QR sign-in waits.
  - `POST …/signin/password {account_name, password}` → `{"state": "code", "label", "approval", "interval"}`
    (`label` is `CODE[guard]`, `approval` `APPROVE[...]` or null), `{"state": "approve", "approval", "interval"}`,
    or `{"state": "waiting", "interval"}`.
  - `POST …/signin/code {code}` → 204, or 400 `Steam refused that code; try again.` (kept pending);
    an empty one, `no code was given`.
  - `POST …/signin/poll` → `{"state": "waiting"}`, `{"state": "renewed"}` (a new QR code), or
    `{"state": "signed-in", "message": SIGNED_IN}` once `owned` and `keep` pass.
  - `POST …/signin/token {token}` and `POST …/signout` → `{"message"}` (`Signed out.` / `Not signed in.`).
  - A `SignInError`, `FetchError` or `CredentialStoreError` → 400 with its message, dropping the pending
    sign-in; code or poll with none pending → 409 `no sign-in is going on for <steamid>`; the sync 409 first.
- [ ] **Tests** (`FakeSteam` with the `Auth` fake from `cli/conftest.py`, a `MemoryStore`):
  `test_qr_sign_in_keeps_the_approved_sign_in` (SVG served `no-store`; the store holds a renewable
  sign-in; the old one was revoked first), `test_a_renewed_qr_code_is_served`,
  `test_qr_approved_by_another_account_keeps_nothing`, `test_a_second_qr_beginning_replaces_the_first`,
  `test_password_with_a_code` (a wrong code, then the right one, then the poll),
  `test_a_wrong_password_keeps_the_sign_in_it_had`, `test_another_accounts_name_keeps_nothing`,
  `test_pasted_token`, `test_an_expired_token_is_refused`, `test_sign_out`,
  `test_sign_in_while_its_sync_runs_answers_409`, `test_poll_with_nothing_pending_answers_409`,
  `test_no_password_code_or_token_in_any_answer` (including a body with `password` as a number).
- [ ] Commit.

### Task 14: The Sign-in section, then the owner's live check

- **Files:** `profile.html`, create `static/signin.js`, `app.css`.
- [ ] The section: the sign-in line; *Sign in with a QR code*; the account name
  (`autocomplete=username`) and password form; *Paste a token* (a `form[data-post]`); *Sign out*
  (`form[data-post]`, asking `Sign out? Steam ends the sign-in; syncs read public data only until you sign in again.`).
- [ ] `signin.js`: QR shows `SCAN` and the image (`alt`: the same words), bumping its `src` on
  `renewed`; a password shows the code form (`label`) and, with `approval`, an *Approved instead*
  button that starts polling; one poll timer at `interval` seconds; `signed-in` stores the message
  where `forms.js` reads it and reloads; an error shows in `#error`, stops polling and re-enables
  the starts.
- [ ] Chrome (scratch home, Gabe Newell's profile): a QR code draws and renews, Steam ends it after a
  while and the page says why; a garbage token is refused; *Sign out* says `Not signed in.`
- [ ] **The owner, by hand,** on the real profile (the server on the main checkout, no sync
  running): sign in by QR from the Profile page, approve in the app; `profile show` gives about 210 days.
  Optionally the password way. Record the outcome in the ledger.
- [ ] Commit.

### Task 15: Docs, roadmap, then PR E

- [ ] Spec: the sign-in's calls. `docs/usage/web.md` *Signing in*; `signin.md` points there. CHANGELOG.
- [ ] Roadmap: part 4's row gets its PR numbers; part 4's deferred minors are carried. Delete the
  ledger. `just check`, `just docs`, open PR E, review, merge. Report every ruling and every
  deferred minor to the owner, and offer to save a lesson worth keeping.

## Verification

- Every PR: `just check` and `just docs` locally, then green CI before the merge.
- End to end, on a scratch home (`STEAM_MANAGER_HOME`; `steam-manager db path` printed first):
  `uv run steam-manager web --port 8799 --no-browser` on an empty home, awaited with a short timeout so
  it moves to the background. With Playwright (`uv run --isolated --no-project --with playwright`,
  Chrome channel; poll JSON with `page.request`, as the CSP refuses `wait_for_function`):
  - the Profiles page offers Add; add Gabe Newell's profile by URL; its Profile page opens;
  - save settings with a new home country: the grid's prices column follows; a bad country is refused;
  - keep and forget the IsThereAnyDeal key; the page never shows it;
  - begin a QR sign-in and see the code; a pasted token for another account is refused; sign out;
  - remove the profile: the folder is gone and `/` offers Add again.
- The owner's real sign-in by QR from the browser (Task 14), and `profile show` after.
- The real profile's files (size and mtime) are unchanged by every check but the owner's.
