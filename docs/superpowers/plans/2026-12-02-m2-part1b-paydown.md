# Milestone 2, part 1b: pay down the deferred minors and the owed items — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline, as the roadmap's
> "How a stage runs" says). Steps use checkbox (`- [ ]`) syntax. The ledger is
> `.superpowers/sdd/2026-12-02-m2-part1b-paydown/progress.md`; every deviation goes in it as a
> `Ruling:` line.

**Goal:** The roadmap's "Deferred minors" and "Owed" lists shrink to what later stages own, and
the CLI stops crashing or misleading in the ways they record.

**Architecture:** No new module. Four pull requests: (1) the CLI, sign-in, export and import bugs;
(2) the transport, endpoint, Augmented Steam, loader and archive bugs; (3) the one-liners, the
pydoclint switch and the two model test modules; (4) the live investigations, the DLC fields and
Augmented Steam's columns in `v_games`. Each task closes its roadmap bullets in its own commit.

**Tech stack:** no new dependency. Library behaviour to check before relying on it (CLAUDE.md
rule 12; context7 or the library's docs): cyclopts' `Parameter(negative=…, negative_iterable=…, show_default=…)` and whether `App(default_parameter=…)` reaches sub-apps; SQLAlchemy's
`rowcount` for an executemany upsert on pysqlite; `rich.live.Live(redirect_stderr=True)`;
Pydantic's handling of Python 3.15's `frozendict`; pydoclint's option names; just's
`[positional-arguments]` on Windows; `[tool.uv] required-environments`' marker syntax;
httpx's `URL.netloc`.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md` (normative; amend it in the
task that changes what it describes). Roadmap: `docs/superpowers/plans/README.md`, "Owed to later
stages" and "Deferred minors". The file:line references below come from the three read-only audits
of 2026-12-02 against `main`.

## Global Constraints

- Python 3.15+; uv, prek, just; `just check` green (every hook, the full suite, 100% coverage).
- Test first: every behaviour change has a test seen failing first. A behaviour-preserving
  refactor with no new test is a `Ruling:` line naming the tests that already cover it.
- Secrets never leak: no token, cookie, key or requested query string in a message, log line or
  export; errors name the endpoint. A damaged credential entry is never quoted.
- Typing, Sphinx docstrings (`:param:`, `:return:`, `:raise:`, summary ≤ 99 chars ending in a
  period), suppression comments naming the rule and a reason, `pathlib.Path`, no global mutable
  state, English only, lines ≤ 99.
- Vocabulary from `GLOSSARY.md` in code, docs and messages.
- Commits: Conventional Commits, ≤ 72 characters, imperative, a body that says why. Each commit
  deletes or moves the roadmap bullets it resolves.
- Pull requests: never a draft; under 150,000 diff characters (`git diff main...HEAD | wc -c` in
  Git Bash); one fresh reviewer on Opus, a regrade, one fix pass; merge by rebase on green CI;
  Sourcery gets one round (its weekly budget may be spent until about 2026-12-05).
- Tests: a load's `LoadReport.loaded` always holds `language` (assert
  `set(loaded) <= {"language"}` for "nothing loaded"); write committed text files with
  `write_bytes` (Windows' `write_text` gives CRLF); a pylint limit that is wrong is disabled with
  a reason, not worked around.
- The live sessions (PR 1's checks, PR 4) use a scratch profile under `STEAM_MANAGER_HOME` in the
  session's scratchpad: public data only, no sign-in, deleted afterwards. Counts and timings go to
  the ledger and the spec; account data never does.

## Review Focus

1. **A URL pasted into `profile add` with a query string**, when the lookup fails with a
   `FetchError`: the message names the endpoint and never the query string (Task 3,
   `test_a_failed_lookup_never_shows_the_query_string`).
1. **A damaged credential entry holding a real token**: no message, `profile show` line or
   exception quotes it (Task 7, `test_a_damaged_entry_is_never_quoted`).
1. **One host down while another answers**: only the "no answer at all" streak stops every host;
   a host that answers (even 500) resets it (Task 12,
   `test_an_answer_from_any_host_resets_the_unanswered_streak`).
1. **Importing the same Kaggle files twice, or a batch holding one key twice**: the count says
   what the archive took, not what it was handed (Task 10, `test_put_counts_what_it_wrote`).
1. **Ctrl-C during a load**: the bar ends only after the load's thread does, and the database is
   left as the load committed or as it was (Task 6, `test_ctrl_c_during_a_load_waits_for_it`).

______________________________________________________________________

## Task 0: Branch and plan

- [ ] Rebase `docs/claude-md-lessons` (36ca021) onto `origin/main` (a no-op today: its parent is
  f86cbca) and create `fix/cli-paydown` from it.
- [ ] Commit this plan: `docs(plans): plan part 1b, the paydown of the minors`.
- [ ] Create the ledger; record the branch and the plan's commit.

______________________________________________________________________

# PR 1: the CLI, sign-in, export and import bugs (branch `fix/cli-paydown`)

### Task 1: Register every command on the root; no negative flags

Closes: P10A "unknown command lists only `profile`"; P10A/P10B the negative flags
(`--no-yes`, `--empty-steps`, `[default: ()]`, `--no-full`).

**Files:** `src/steam_manager/cli/__init__.py:61-72`, `cli/database.py:146-161`,
`cli/signin.py:200-211`, `cli/sync.py:299-306, 413-427`, `cli/export.py:73-80`. Tests
`tests/steam_manager/cli/test___init__.py`, `test_profile.py`, `test_sync.py`.

**Interfaces:**

- Produces: `register(app: App, context: Context) -> None` in `cli/database.py`, `cli/signin.py`,
  `cli/sync.py` and `cli/export.py`, replacing their `commands`; each adds its commands (and the
  `db` and `catalog` sub-apps) to *app*. `profile.commands(context) -> App` stays (a sub-app).

- The root `App` gets `default_parameter=Parameter(negative=(), negative_iterable=())` (check
  the spelling, and that sub-apps inherit it); `sync`'s `steps` gets `show_default=False`.

- [ ] **RED:** `test_an_unknown_command_lists_every_command`: `["nope"]` exits 1 and stderr names
  `profile`, `rebuild`, `status`, `db`, `signin`, `signout`, `sync`, `catalog` and `export`.
  `test_help_shows_no_negative_flag` (parametrized over `profile remove`, `profile add`, `sync`,
  `catalog fetch`): `--help` lacks `--no-` and `--empty-`; `sync --help` lacks `[default: ()]`.
  Run, see both fail.

- [ ] **GREEN:** implement; each module's `__all__` lists `register`. Run the CLI tests.

- [ ] Check the spec's *Commands* help excerpts. Commit
  `fix(cli): list every command and drop the negative flags`.

### Task 2: Profile choice, the home folder, and `profile remove` at end of input

Closes: P10A "unknown `STEAM_MANAGER_PROFILE`"; P9 "`default_home` raises `KeyError`"; P10A
"end of input at its question raises `EOFError`".

**Files:** `cli/common.py:62-68`, `profiles.py:199-215`, `cli/profile.py:150-160`. Tests
`cli/test_common.py`, `test_profiles.py`, `cli/test_profile.py`.

- [ ] **RED:** `test_an_unknown_profile_from_the_environment_names_the_variable`: environ
  `{PROFILE_ENV: "76561197960265729"}` with one other profile → `ProfileChoiceError` whose
  message holds `STEAM_MANAGER_PROFILE` and the profiles; `--profile` unknown keeps today's
  message. `test_windows_without_localappdata_uses_the_user_folder`:
  `default_home({}, platform="win32") == Path.home() / "AppData" / "Local" / "steam-manager"`.
  `test_remove_at_end_of_input_keeps_the_profile`: stdin a terminal, `input` raising
  `EOFError` → exit 0, `Kept <folder>.`, the folder still there.
- [ ] **GREEN:** the message `f"no profile {chosen} (from {PROFILE_ENV}); the profiles are: …"`
  when the variable chose it; no `LOCALAPPDATA` falls back to `Path.home() / "AppData" / "Local"`; `EOFError` reads as an empty answer (a line break printed first).
- [ ] Commit `fix(cli): name where a profile choice came from` (the body lists the three fixes).

### Task 3: `profile add` checks its settings first; the vanity lookup retries a page that isn't XML

Closes: P10A "`profile add`: a `FetchError` … the settings are checked only after"; P3 "a vanity
lookup that gets an HTML or rate-limit page"; P10A "`_invalid`'s docstring".

**Files:** `cli/profile.py:27-37, 90-109`, `steam/community.py:83-90`. Tests
`cli/test_profile.py`, `steam/test_community.py`.

**Interfaces:** `resolve_steamid` passes `check=_profile_xml` to `transport.get`:
`_profile_xml(response: httpx.Response) -> str | None` returns `"not a profile's XML"` unless the
text holds `<steamID64>` or `<error>`. Its docstring gains `:raise FetchError:`.

- [ ] **RED:** `test_add_refuses_bad_settings_before_asking_steam` (`--country BRA`, a vanity, a
  `connect` that fails the test if entered) → exit 1 naming `home_country`.
  `test_add_reports_a_failed_lookup` (500 every time) → exit 1, stderr
  `error: GET https://steamcommunity.com/id/<name> failed: …`, no traceback.
  `test_a_failed_lookup_never_shows_the_query_string`: the account
  `https://steamcommunity.com/id/name?token=secret-x` → `secret-x` in no output.
  `test_a_lookup_answered_with_a_page_is_retried`: HTML 200, then the XML → the SteamID.
  `test_a_lookup_never_answered_with_xml_fails` → `RequestFailedError`, not
  `ProfileNotFoundError`.
- [ ] **GREEN:** build `Settings` before connecting, with `steamid=INDIVIDUAL_BASE + 1`, then
  `settings.model_copy(update={"steamid": steamid})` (the resolved id is valid by construction);
  catch `FetchError` → `fail(str(error))`. `_invalid`'s summary becomes "Say which settings are
  wrong and why." (the validators' messages do quote what was typed).
- [ ] Commit `fix(cli): check a new profile's settings before asking Steam`.

### Task 4: `profile list` survives a broken settings file

Closes: P13 "`profile list` fails for every profile when one `settings.json` is broken".

**Files:** `profiles.py:257-265`, `cli/profile.py:111-126`, `docs/usage/profiles.md:70-72`.
Tests `test_profiles.py`, `cli/test_profile.py`.

**Interfaces:** `list_profiles(home: Path) -> tuple[list[Settings], list[SettingsError]]`: the
readable ones by SteamID, and each broken one's error.

- [ ] **RED:** `test_list_profiles_reports_a_broken_one_beside_the_others`;
  `test_list_shows_the_good_profiles_when_one_is_broken`: stdout lists the good one, stderr has
  `error: <path>: …`, exit 1.
- [ ] **GREEN**; profiles.md no longer says it fails for every profile. Commit
  `fix(cli): list the readable profiles when one is broken`.

### Task 5: `db check` on a file that isn't SQLite

Closes: P10A "`db check` on a file that isn't SQLite".

**Files:** `cli/database.py:117-143`. Test `cli/test_database.py`.

- [ ] **RED:** `test_check_on_a_file_that_isnt_sqlite_fails_cleanly`: `steam.sqlite` holding text
  → exit 1, stderr `error: <path> isn't a SQLite database: file is not a database` (the driver's
  message, from `error.orig`), no traceback.
- [ ] **GREEN:** catch `sqlalchemy.exc.DatabaseError` around the connection. Commit
  `fix(cli): fail db check cleanly on a file that isn't SQLite`.

### Task 6: Sync output: failed parts, finished bars, the load on Ctrl-C, the renewal

Closes: P10B "a part without a total prints `done`", "bars left on screen look unfinished",
"the empty-listing check runs before the summary", "`catalog fetch --full` on a profile never
listed", "Ctrl-C during a load", "`progress_for` returns `Progress` … `_empty_listings`' list";
M2-1 C "the renewal shows no progress".

**Files:** `sync.py:146-208, 348-361, 414-427, 617-636`, `kaggle.py:123-137`,
`cli/sync.py:60-227, 274-390`, `tests/steam_manager/_progress.py`. Tests `test_sync.py`,
`cli/test_sync.py`, `test_kaggle.py`.

**Interfaces:**

- `Part.fail() -> None` joins the `Part` protocol: "Mark the part failed; it still ends." `_Quiet`,
  `_Bar`, `_Line` and the test `Recorder`'s part (event `fail`) implement it.

- `_Sync._part` and `kaggle._part` call `part.fail()` when the block raises an `Exception` (not on
  Ctrl-C); `_Sync._list` calls it in its `except`.

- `_Line.end` prints exactly: `{part}: failed` (failed, no total); `{part}: {done} of {total}, failed` (failed, a total); `{part}: done` (no total, nothing counted); `{part}: {done}` (no
  total, counted); `{part}: {done} of {total}` (otherwise).

- `_Bar.end` updates the task before printing it: a `None` total becomes its completed count, so
  0/0 and load bars show finished; a failed bar's description gains ` (failed)`.

- `progress_for(console: Console) -> RichProgress | PlainProgress`. `_empty_listings` annotates
  its list and skips a listing that fails validation (the load already reports it).

- `_Steam.sync` shows the renewal as a part named `sign-in` (no total) around `_access`.

- `_Steam.fetch` refuses, before fetching, a profile with no archived listing in any of its
  countries: "the catalog isn't listed yet: run steam-manager sync catalog first", exit 1.

- `_Sync._load` lets a cancellation wait for the load's thread:
  `task = asyncio.ensure_future(asyncio.to_thread(load, …))`, `await asyncio.shield(task)`, and
  on `CancelledError` `await task` before re-raising.

- [ ] **RED**, each its own test: `test_a_listing_that_failed_says_so_on_a_pipe` (the first page
  fails: `catalog US: failed` beside a `Failed:` line); `test_a_load_on_a_pipe_says_done`;
  `test_a_part_without_a_total_shows_its_count` (`Kaggle store items: 3`);
  `test_ended_bars_are_finished` (RichProgress on `Console(file=StringIO(), force_terminal=True, width=100)`: a 0/0 part and a load end without `-:--:--`);
  `test_an_unreadable_listing_still_gets_the_summary`;
  `test_fetch_full_on_a_never_listed_profile_says_to_list_first`;
  `test_ctrl_c_during_a_load_waits_for_it` (`load` patched to block on a `threading.Event`; cancel
  the sync's task; the recorder's `end` of `loading` comes after the load returned);
  `test_the_renewal_shows_as_a_part` (stderr `sign-in: done`); the recorder records `fail` for a
  part whose block raised.

- [ ] **GREEN**; spec *Sync* (the progress lines) amended. Commit
  `fix(sync): say which parts failed and finish the bars`.

### Task 7: Sign-in: damaged entries, refused revocations, a failing store, the summary, notes keys

Closes: M2-1 A "a malformed credential entry …", "another account approves and its revocation
fails", "a credential-store write failing after approval"; M2-1 C "a failed credential store's
summary advises `signin` … the expired-sign-in line says to sign in twice", "appid 0 and no
`shortcutid`".

**Files:** `credentials.py:119-147`, `cli/profile.py:40-54`, `cli/signin.py:76-182`,
`cli/sync.py:230-260`, `steam/signin.py:169-171`, `steam/account.py:201-209`,
`sync.py:578-591`, and `loader/account.py` if `noted` calls `notes_key`. Tests
`test_credentials.py`, `cli/test_profile.py`, `cli/test_signin.py`, `cli/test_sync.py`,
`steam/test_account.py`, `test_sync.py`.

**Interfaces:**

- `DamagedSignInError(CredentialStoreError)` in `credentials.py` (in `__all__`), message
  `f"the sign-in kept for {steamid} is damaged: run steam-manager signout"`. `recall` raises it for
  an entry that isn't JSON, lacks a key, or has a non-`str` token or a non-`bool` `renewable`.

- `forget` deletes an entry whether or not it reads. `sign_out` forgets a damaged entry (there is
  nothing to revoke) and returns `True`; `signin`'s first `recall` lets `DamagedSignInError` by.

- `_signed_in(store, steamid, now: datetime) -> str`: damaged → `Signed in: unknown, <message>`;
  an expired pasted token → `Signed in: no, the pasted token expired at %Y-%m-%d %H:%M UTC`.

- `_scanned`: when revoking another account's approval fails (`SignInError` or `FetchError`), the
  error names both: `f"the account that approved is {owner}, not this profile's {steamid}, and ending its sign-in failed ({error}): remove steam-manager from that account's authorized devices on Steam"`.

- `signin`, QR path: `remember` failing → a best-effort `revoke` (`SignInError` and `FetchError`
  suppressed), then `fail(f"{error}; the new sign-in was ended at Steam")`, or
  `…; ending it at Steam failed: remove steam-manager from the account's authorized devices`.

- `renew_access`'s message stops at "… expired or was revoked"; `_finish` prints
  `Sign-in: {error}; run steam-manager signin.` for a `SignInError` and `Sign-in: {error}.` for a
  `CredentialStoreError` (exit 1 for both, as today).

- `notes_key(game) -> str | None`: `None` for an entry with no nonzero appid and no
  `shortcutid`; `_Sync._notes` skips it and logs one warning with the count (a module logger in
  `sync.py`), as `get_items` does.

- [ ] **RED:** `test_a_damaged_entry_is_a_damaged_sign_in` (parametrized: `"not json"`, `"{}"`,
  `'{"token": 1, "renewable": true}'`); `test_a_damaged_entry_is_never_quoted` (an entry holding
  `secret-…` text: not in the message); `test_forget_clears_a_damaged_entry`;
  `test_signout_clears_a_damaged_sign_in`; `test_signin_replaces_a_damaged_sign_in`;
  `test_show_with_a_damaged_sign_in`; `test_show_with_an_expired_pasted_token`;
  `test_another_account_whose_revocation_fails_is_named`;
  `test_a_store_that_fails_after_approval_ends_the_sign_in` (the fake records `RevokeToken`);
  `test_a_failed_store_doesnt_advise_signin`; `test_an_expired_sign_in_says_to_sign_in_once`;
  `test_notes_key_of_an_entry_without_an_id_is_none`; `test_notes_skip_an_entry_without_an_id`.

- [ ] **GREEN**; spec *Sign-in*, `docs/usage/signin.md` (a damaged entry) and `sync.md:58` (the
  doubled advice) amended. Commit `fix(signin): clear damaged sign-ins and say what failed once`.

### Task 8: The QR code: pure black on pure white, redrawn under stderr lines

Closes: M2-1 A "the QR code's black on white is ANSI 30;47 … retry warnings on stderr shift the
redraw".

**Files:** `cli/signin.py:39-103`. Test `cli/test_signin.py`.

**Interfaces:** `show_code(console, url, *, replacing)` becomes
`@contextmanager code_display(console: Console) -> Generator[Callable[[str], None]]`: on a
terminal (`is_terminal and file.isatty()`) a `rich.live.Live(…, console=console, auto_refresh=False, redirect_stderr=True)` whose renderable is the code, replaced by each call;
elsewhere each call prints the code, the second on after "Steam renewed the code; scan this
one:". Style `"#000000 on #FFFFFF"`. `__all__` updated.

- [ ] **RED:** `test_the_code_is_pure_black_on_pure_white` (`color_system="truecolor"`: the output
  holds `38;2;0;0;0` and `48;2;255;255;255`); `test_a_line_on_stderr_shows_above_the_new_code`
  (terminal console: show a code, write to `sys.stderr`, show a renewed code; the line appears
  once, before the renewed code's last frame); the pipe tests keep passing.
- [ ] **GREEN**; check once by eye in PowerShell (the owner scanned the old code on 2026-12-02).
  Commit `fix(signin): draw the QR code pure black on white, kept in place`.

### Task 9: Export: a folder, its own part file, extras checked first, a failed workbook, "1 row"

Closes: P10C, all five bullets.

**Files:** `cli/export.py:82-128`, `export.py` (`_parquet` ~185, `_xlsx` ~210-223). Tests
`cli/test_export.py`, `test_export.py`.

**Interfaces:**

- `check_extra(fmt: Format) -> None` in `export.py` (`__all__`): raises `MissingExtraError` when
  `importlib.util.find_spec` finds no `pyarrow` (Parquet) or `xlsxwriter` (Excel). The CLI calls
  it before choosing the profile.

- `_xlsx` turns xlsxwriter's `FileCreateError` into the `OSError` it wraps (`error.args[0]`), so
  the CLI's `can't write` catches it.

- The CLI refuses `output.is_dir() or not output.name`: `f"{output} is a folder: name the file to write"`. The part file comes from `tempfile.mkstemp(dir=output.parent, prefix=f".{output.name}.", suffix=".part")`. The last line is `1 row written to …` or
  `N rows written to …`.

- [ ] **RED:** `test_a_folder_with_a_format_is_refused` (`--output . --format csv`);
  `test_an_export_leaves_another_exports_part_file_alone` (a `.out.csv.part` already there
  survives); `test_a_missing_extra_is_refused_before_the_profile_opens` (`find_spec` patched to
  `None`, no profile at all → the extra's message); `test_a_failed_workbook_write_is_cant_write`
  (`Workbook.close` raising `FileCreateError(OSError(errno.ENOSPC, "No space left on device"))`);
  `test_one_row_is_one_row`; `test_check_extra` (parametrized).

- [ ] **GREEN**. Commit `fix(export): refuse a folder and check extras first`.

### Task 10: Kaggle import: dates, open errors, nameless apps, what was archived

Closes: P11B "a gzip header time in the future", "an error opening either file", "a table row for
an app the raw file lacks", "`Imported N answers` counts the answers handed", "the header time is
when it began writing", "no test pins a raw file that isn't gzip".

**Files:** `archive.py:290-321`, `kaggle.py:68-173, 222-260`, `cli/output.py:58-74`,
`cli/sync.py:392-410`, spec lines ~189 and ~546. Tests `test_archive.py`, `test_kaggle.py`,
`cli/test_output.py`.

**Interfaces:**

- `Archive.put(answers: Iterable[Answer]) -> int`: the rows inserted or replaced; an answer no
  newer than the one kept counts 0. Check pysqlite's executemany `rowcount`; if it is unreliable,
  count with `total_changes` before and after.

- `import_catalog(profile, folder, *, progress=QUIET, now: Callable[[], datetime] = _now)`;
  `_written(path, now)` refuses a header time after *now*: `f"{path.name} records a time in the future ({when:%Y-%m-%d %H:%M} UTC)"`. An `OSError` opening either file →
  `ImportInputError(f"can't read {path.name}: {error.strerror}")`.

- `ImportReport.imported` keeps the answers read, by kind and country; new fields `archived: int`
  (what the archive took) and `nameless: int` (review totals for apps the raw file holds no store
  item of; `_items` collects the appids it yields).

- `import_summary`: `Imported {archived} of {read} answers: {kinds}.`; then, when fewer were
  archived, `The archive held answers as new or newer for the rest.`; then, when `nameless`,
  `{n} review totals are for apps steam_games_raw.jsonl.gz lacks: they show without a name until a sync fetches them.` (`1 review total is …` for one).

- The docstrings and the spec say the header time is when the notebook began writing the file,
  before its fetches, which is why the dating errs old.

- [ ] **RED:** `test_put_counts_what_it_wrote` (new, newer, older, a tie, one key twice in a
  batch); `test_a_header_time_in_the_future_is_refused`;
  `test_a_raw_file_that_cant_be_opened_is_an_input_error` and the table's twin (`Path.open`
  patched to raise `PermissionError` for that file);
  `test_a_raw_file_that_isnt_gzip_is_an_input_error`;
  `test_totals_for_apps_the_raw_file_lacks_are_counted`; `test_importing_again_archives_nothing`
  (the second import's `archived == 0`); the summary lines in `cli/test_output.py`.

- [ ] **GREEN**; the CLI passes `now=context.now`. Commit
  `fix(kaggle): count what an import archived, refuse a future date`.

### Task 11: PR 1 close-out

- [ ] CHANGELOG *Unreleased → Fixed*: a line per user-visible fix of Tasks 1–10.
- [ ] `just check`; `just docs`; `git diff main...HEAD | wc -c` < 150,000.
- [ ] Live, on a scratch profile: an unknown command; `profile add --country BRA <vanity>` (no
  request sent); `db check` on a text file; `export --output . --format csv`; `sync` piped, reading
  its part lines. Record what each printed in the ledger.
- [ ] Open the pull request; one Opus reviewer; regrade; one fix pass; merge by rebase on green
  CI. Deferred minors go to the roadmap under "Part 1b (pull request 1)".

______________________________________________________________________

# PR 2: transport, endpoints, Augmented Steam, loader, archive (branch `fix/fetch-load-paydown`)

### Task 12: The transport stops every host when nothing answers; a stop keeps only its reason

Closes: Augmented "offline, each host now runs its own streak", "`Transport._stopped` keeps each
host's first `FailureStreakError`".

**Files:** `transport.py:28-32, 156-162, 257-280`. Test `test_transport.py`.

**Interfaces:** `OFFLINE_STREAK_LIMIT: Final = 3`: requests in a row, across every host, that got
no answer at all (`status is None`), after which every host stops. Any answer, from any host and
of any status, resets the count. The stop raises `FailureStreakError("every host", count, reason)` for each later request, before sending it. `_stopped: dict[str, tuple[int, str]]`
(count, reason).

- [ ] **RED:** `test_requests_no_host_answers_stop_every_host` (three hosts failing with
  `ConnectError`; a fourth host's request isn't sent and raises naming "every host");
  `test_an_answer_from_any_host_resets_the_unanswered_streak` (two unanswered, a 500 from another
  host, two unanswered: no stop). The tuple in `_stopped` is a refactor: Ruling, covered by the
  stopped-host tests.
- [ ] **GREEN**; spec *Transport* states the offline stop (about 13.5 minutes: three requests of
  six attempts each). Commit `fix(transport): stop every host when nothing answers`.

### Task 13: Store answers: a page past the total, items without an id

Closes: P3 "a `Query` page past the total … rejected for 270 s", "a store item without `id`, or
a non-dict item".

**Files:** `steam/store.py:139-161, 164-264`. Test `steam/test_store.py`.

**Interfaces:** `_page_check(start: int) -> Callable[[httpx.Response], str | None]` for `Query`
rejects a page without `metadata`, and one without `store_items` only while
`total_matching_records > start`; a page past the total ends the listing. `_items_check` (for
`GetItems`, and within `Query`'s) rejects `store_items` that aren't a list of objects each with
an integer `id`: `"a store item without an id"`. The docstrings of `list_apps` and `get_items`
gain `:raise RequestFailedError:` and `:raise FailureStreakError:`.

- [ ] **RED:** `test_a_page_past_a_shrunken_total_ends_the_listing` (no sleep recorded);
  `test_a_store_item_without_an_id_fails_naming_the_endpoint` and
  `test_a_store_item_that_isnt_an_object_fails_naming_the_endpoint`, for both methods: a
  `RequestFailedError` naming `IStoreBrowseService/GetItems` or `IStoreQueryService/Query`.
- [ ] **GREEN**. Commit `fix(steam): end a listing past its total, reject items without an id`.

### Task 14: Augmented Steam: required sections, a capped wait, a part while it waits

Closes: Augmented "a 200 of `{}`", "`--augmented-all` sleeps whatever `Retry-After` says", "the
augmented bar shows nothing of why it stalls".

**Files:** `augmented_steam.py:101-116`, `sync.py:802-863`. Tests `test_augmented_steam.py`,
`loader/test_augmented.py`, `test_sync.py`.

**Interfaces:**

- `AugmentedAppAnswer`'s five fields have no default (each stays nullable).

- `MAX_HOUR_WAIT: Final = 3900.0` in `augmented_steam.py`: "The longest `Retry-After` the step
  waits out: the server's hour, with five minutes to spare." `_wait_out` returns `False` for a
  longer wait, in both modes.

- While it waits, the step shows a part `augmented: waiting for the server's hour, until {until:%H:%M} UTC` (no total), *until* being `self._now() + timedelta(seconds=seconds)`.

- [ ] **RED:** `test_an_answer_missing_a_section_is_malformed` (`{}`, and one with four
  sections); `test_an_empty_answer_keeps_the_previous_row` (loader: reported malformed, the row
  unchanged); `test_a_wait_past_the_hour_ends_the_step` (paced mode, two 429s asking 86400 s: no
  such sleep, `waiting` counts the apps left); `test_the_wait_shows_as_a_part`.

- [ ] **GREEN**; spec *Augmented Steam* amended. Commit
  `fix(augmented): refuse partial answers and waits past the hour`.

### Task 15: Listings reported once; blank parents get `is_listed`

Closes: P8 "the latest listings are read on every load …", "an app row made as a blank parent, or
for a player count, gets `is_listed` only when a listing changes".

**Files:** `loader/__init__.py:447-456, 594-644`. Test `loader/test___init__.py`.

**Interfaces:** `_listings` adds a listing's findings only when that listing's stamp changed in
this load. `_relist(*, everything: bool)` runs on every load once a listing exists: every app when
a listing changed, else only the rows with `App.type IS NULL` (blank parents, player-only rows).

- [ ] **RED:** `test_a_listings_unknown_field_is_reported_once` (two loads; the second's
  `unknown` is empty); `test_a_blank_parent_gets_is_listed` and
  `test_a_player_only_row_gets_is_listed` (no listing change).
- [ ] **GREEN**. Commit `fix(loader): report a listing once and list blank parents`.

### Task 16: A rejected library prunes nothing; a load fills a short record as a rebuild does

Closes: M2-1 B "when the library's rows can't be built … `_achievements` still prunes"; P8 "an
app a short record filled keeps it … loads and rebuilds can disagree" (the ceiling at
`loader/__init__.py:720`).

**Files:** `loader/__init__.py:716-770, 1030-1048`. Test `loader/test___init__.py`.

**Interfaces:** `_achievements` takes the listed apps from `owned_game`'s rows (they change only
when a library answer was accepted), still only when the library's or the progress' answers
changed. `_gaps` also fills each app this load wrote from a failed answer that this load's short
records don't cover: its holders are the apps whose `app_related` rows name it with kind
`included_app`; their latest store-item stamps are ranked by `_place` and read with
`_short_records`. The docstring's "Ceiling:" sentence goes.

- [ ] **RED:** `test_a_rejected_library_keeps_achievement_progress`;
  `test_a_failed_answer_after_a_short_record_matches_a_rebuild` (the app's row equals a
  rebuild's).
- [ ] **GREEN**; spec *Loader* amended. Commit
  `fix(loader): fill a gap from a short record as a rebuild does`.

### Task 17: The archive marker changes with every write

Closes: Owed "a copied archive keeps its marker's id"; P10A "`LoadedArchive.writes`'s
docstring".

**Files:** `archive.py:91-98, 124-133, 290-321`, `db/schema/progress.py:~40`. Tests
`test_archive.py`, `loader/test___init__.py`.

**Interfaces:** each `put` sets `writes` to `secrets.randbits(62)` instead of adding 1; the layout
doesn't change. `Marker.writes`: "A number drawn at each write: two files share it only until
either writes." `LoadedArchive.writes` says it is read before the stamps.

- [ ] **RED:** `test_copies_that_each_write_have_different_markers`;
  `test_a_copy_written_as_often_is_still_loaded` (the load runs after the file is swapped for a
  copy that diverged).
- [ ] **GREEN**; tests that assert `writes == n` assert a change instead; spec *Raw archive*
  amended. Commit `fix(archive): draw a new marker at each write`.

### Task 18: PR 2 close-out

- [ ] CHANGELOG *Fixed*; `just check`; `just docs`; the size check; pull request, review, regrade,
  one fix pass, merge by rebase. Deferred minors go under "Part 1b (pull request 2)".

______________________________________________________________________

# PR 3: the one-liners (branch `chore/one-liners`)

A commit per group. A group whose fixes change behaviour gets its tests first; the rest
(docstrings, config, docs) are verified by the hooks and `just docs`. If the diff passes 150,000
characters (pydoclint's sweep may), split after Task 20 into pull requests 3a and 3b.

### Task 19: Scaffold, justfile, CI, CLAUDE.md

Closes: every Part 1 bullet. The two repository settings leave Part 1's list (the owner's to-dos
keep them); the plan that describes reversed rulings is history-only (deleted).

- [ ] justfile: `test` as `[positional-arguments]` recipes per OS (`"$@"` under sh, `@args` under
  pwsh: check just's docs), so `just test -k "a and b"` works; `"{{ justfile() }}"` quoted;
  `clean` removes `docs/api/generated` and `docs/reference/generated`.
- [ ] `.pre-commit-config.yaml`: deptry gets `stages: [pre-commit, manual]`.
- [ ] `pyproject.toml`: `[tool.uv] required-environments` for Windows, Linux and macOS on x86-64
  and arm64 (check the marker syntax; `uv lock` must still pass).
- [ ] `.github/release.yml`: Dependencies before Tooling. `workflows/release.yml`: fail unless the
  tag's commit is on `main` (`git merge-base --is-ancestor`) and CHANGELOG has the version's
  section. CONTRIBUTING: a "Releasing" section with the steps, and that the justfile needs
  PowerShell 7 (`pwsh.exe`) on Windows.
- [ ] `linting.yml`'s prek step: `env: GH_TOKEN: ${{ github.token }}` (read-only, for zizmor's
  online audits). `update-dependencies.yml`: a `concurrency` group like linting's.
- [ ] CLAUDE.md: build the docs when docs **or docstrings** changed; the size check runs in Git
  Bash; rule 6 gains the ruling that a test's docstring states the behaviour it pins,
  declaratively (the imperative is for library callables).
- [ ] Verify: `just --list`, `just test -k "transport and retry"`, `just prek`. Commit
  `chore: tidy the justfile, workflows and CLAUDE.md`.

### Task 20: pydoclint checks short docstrings in the library

Closes: P1 "pydoclint's `skip-checking-short-docstrings`".

- [ ] `.flake8`'s pydoclint block: `skip-checking-short-docstrings = False`,
  `check-class-attributes = False` (DOC6xx flags every attribute docstring), and DOC101/DOC103
  ignored under `tests/` (check the option names in pydoclint's docs).
- [ ] `just prek flake8`; fix each library docstring it flags, `_Quiet.resize` and `.advance`
  among them. Check that a probe (a summary-only docstring on a `src` function with a parameter)
  fails, then remove it. Commit `chore(lint): check short docstrings in the library`.

### Task 21: Transport and archive

Closes: P2 all (the misdescribing commits are history-only and the cookie item obsolete: both
deleted); Owed "a 200 with an error body" (vague: deleted), "the `Date` header in
`Retry-After`", "two processes creating a new file", "no delete API or cross-country key listing"
(no need has arrived: deleted), "a `Transport` refuses a host for the rest of its life"
(documented, then deleted); Augmented "`ThrottledError` says a 429"; P4 all but `close()`, which
moves to Owed as "`Archive.close()` can't release the connection of a live `answers()` stream, and
the archive reopens after it: for the stage that first keeps an archive open across requests".

- [ ] **RED:** `test_endpoint_of_keeps_a_port_and_ipv6_brackets` (`http://u:p@[::1]:8080/x?k=v` →
  `http://[::1]:8080/x`); `test_a_client_that_follows_redirects_doesnt_through_the_transport`;
  `test_retry_after_as_a_date_counts_from_the_answers_date`
  (`retry_after_seconds(value: str, *, sent: datetime | None = None) -> float | None`, *sent*
  from the answer's `Date`); `test_a_sqlite_file_with_other_tables_isnt_an_archive`
  (`ArchiveLayoutError(ValueError)`, caught by `main` beside `ArchiveVersionError`);
  `test_wal_is_on_and_the_journal_is_limited` (`journal_size_limit` 64 MiB; a mode other than
  `wal` logs a warning); `test_a_time_utc_cant_hold_is_refused` and
  `test_a_non_utc_time_reads_back_in_utc`; `test_a_countryless_message_has_one_space`; the
  Hypothesis property draws surrogates; the streaming test fails if `answers()` read everything
  first (`STREAM_ROWS` patched to 2, the rows fetched counted); a batch holding a row SQLite
  rejects stores none; `test_two_threads_create_one_archive` (`BEGIN IMMEDIATE` before reading the
  version).
- [ ] **GREEN**: `endpoint_of` from `url.netloc` (bytes: decode); `send(request, follow_redirects=False)`; the host's lock built only when missing (a refactor: Ruling);
  docstrings: `TIMEOUT_SECONDS` bounds each operation, not the attempt; a `Transport` belongs to
  one event loop, sets two logger levels, and refuses a stopped host for its life (build one per
  run); `get`'s answer still carries the full URL; `ThrottledError` is a 429 or a 5xx; the
  worst-case stall before a stop, recomputed after Task 12, in spec *Transport*; `STREAM_ROWS`'
  `:meth:` backticks; "must have a time zone". Commit `fix: tidy the transport and archive edges`.

### Task 22: Steam endpoints and models

Closes: P3 all but the four PR 1, 2 and 4 own; M2-1 B "`achievement_progress` doesn't warn"; P9
"a shared `reported` set"; M2-1 A "`revoke()` reads any renewal `x-eresult` … record the
trade-off".

- [ ] **RED:** `test_get_items_asks_the_full_data_request` (the 17 entries spelled out);
  `test_left_out_apps_are_named` (the warning lists up to 10 appids);
  `test_items_are_dated_when_their_answer_arrived` (`item_answer` takes `fetched_at`; one
  response's items share it); `test_unknown_paths_in_a_root_model_have_no_root_prefix`;
  `test_app_genres_asks_the_home_country` (`app_genres(…, country: str)` sends `cc`; the sync
  passes the home country); `test_achievement_progress_names_left_out_apps`;
  `test_one_reported_set_logs_a_new_field_once` (`get_items(…, reported: MutableSet[str] | None = None)`; `_Sync` keeps one for the run).
- [ ] **GREEN**; `webapi.py:132`'s `reported: MutableSet[str]` (and any other concrete parameter
  type the review finds); `STEAMID64_DIGITS: Final = 17` replaces the `noqa: PLR2004`; the
  recorder empties `GetAppReviews`' cursor and its fixture is re-sanitized; `Answer.body`'s
  docstring covers the client-built listing. "One test checks only the reason text" can't be
  identified: Ruling, deleted.
- [ ] Add `tests/steam_manager/steam/models/test_offers.py` and `test_media.py`: each model
  validates a recorded slice, maps its aliases, and has `unknown_fields(model) == []`.
- [ ] Spec *Sign-in*: `revoke()` reads any renewal refusal (EResult 84 and 20 too) as "already
  over", so `signout` may forget a sign-in Steam would still renew; the trade-off is kept. Commit
  `fix(steam): name left-out apps and date items on arrival`.

### Task 23: Schema and its tests

Closes: P5 all (the plan's table count is history-only: deleted); P6 both.

- [ ] **RED:** `test_flag_refuses_what_isnt_a_bool` (`"1"`, `2`, `1.7`);
  `test_open_database_checks_wal`; `test_two_threads_upgrading_recreate_once` (`BEGIN IMMEDIATE`
  around the check and the drop in `ensure_steam_schema`);
  `test_the_fingerprint_is_the_same_across_processes` (two subprocesses, different
  `PYTHONHASHSEED`); `app_compatibility_test`'s structure (its key, WITHOUT ROWID, its foreign
  key); `test_foreign_keys_are_on_after_recreating` inserts the app first, so only the tag is
  missing.
- [ ] **GREEN**; `_notebook.py`'s `describe` and `differences` docstrings; the spec says "a full
  entry can send the store lists". Commit `fix(db): refuse non-bool flags, serialize upgrades`.

### Task 24: Loader names, docstrings and small checks

Closes: P8 all but PR 2's two and the fixed or history-only ones (deleted: the README's PR #17
items, `provides_engine_appid`, the "three fields" commit, the shared rows on a rebuild); P9
"`LoadReport.merge` copies its five fields by hand"; M2-1 B "`_malformed` … quadratic"; P9f
"`histogram()`'s summary says periods".

- [ ] **RED:** a short record's unknown asset field is reported under its own path
  (`included_items.included_apps[].assets.…`); a DLC with no short record counts no
  `dlc_for_purchase.content_descriptorids` mismatch; `{}` parts (assets, release, a review
  summary, `dlc_for_purchase`) load as absent ones do (a `mode="before"` validator turns `{}`
  into `None`); a `best_purchase_option` repeating a listed option with other fields counts a
  `best_purchase_option` mismatch; a histogram takes the latest of all its key's answers;
  `test_merge_adds_every_field` (iterates `dataclasses.fields(LoadReport)`); the classification
  and schema-fit tests cover `EVERY_SECTION` and the short records.
- [ ] **GREEN**: `merge` loops over `fields(self)`; `_malformed` keeps a set beside the list;
  `_totals` writes per chunk (the whole `ReviewSummary` stays kept, a few numbers per app: Ruling);
  `Archive.stamps(kinds=…)` removed (unused); docstrings: "creator page", "short record" for
  "record", `_included -> tuple[StoreItem, ...]` with the missing `:raise:` lines, `_creator`'s
  comment says `success` isn't stored, `LoadReport.loaded` counts rows sent (conflicts ignored
  included), `histogram()`'s summary. `loaded_answer` recording kinds a load ignores stays: Ruling
  (a rebuild in a later release reads them). Commit
  `refactor(loader): build merge from its fields, tidy names`.

### Task 25: Sync, reports and command-line tests

Closes: P9 the rest; P7; P10B "no command-line test passes `--force` …"; M2-1 C "no CLI test
covers a refresh token Steam refuses"; P11B "`write_notebook` from a test module"; Augmented
"`augmented()` reads the fetch stamps twice …", "the hour test relies on the loads outlasting",
"`_Load._augmented` repeats `_histograms`" (no third kind: deleted); Owed "whoever filters
`wishlist()`" (documented, then deleted).

- [ ] **RED:** `test_a_failed_home_batch_isnt_asked_of_the_fallbacks`;
  `test_settings_are_hashable_and_immutable` (`max_ages` a `frozendict` if Pydantic validates and
  dumps it, else a tuple of pairs: check); `test_sync_measures_staleness_from_now`;
  `test_sync_force`, `test_sync_catalog_reviews`, `test_catalog_fetch_full_force`;
  `test_a_refused_refresh_token_says_to_sign_in` (the fake renewal answers `x-eresult` 15).
- [ ] **GREEN**; `augmented()` reads the stamps once; `SyncReport.waiting` says apps never asked
  go first, then the oldest; the hour test's handler holds `GetNumberOfCurrentPlayers` until the
  server answered every app; `sync()`'s orphaned reason comment goes; `Store.report`'s `listed`
  parameter and the `w` locals are renamed `item` (`Store.listed` keeps `n`); `wishlist()`'s
  docstring says to filter it as a subquery (`ROW_NUMBER` runs after `WHERE`); `write_notebook`
  moves to `tests/steam_manager/_kaggle.py`. Commit
  `test(sync): cover the flags and a refused sign-in`.

### Task 25b: PR 1's deferred minors

Closes: "Part 1b (pull request 1a)" and "(pull request 1b)", the bullets PR 2 left (its Task 17
pinned `Archive.put`'s same-time duplicate).

- [ ] **RED:** `test_a_failed_lookup_never_shows_the_query_string` also asserts the lookup was
  sent; `test_empty_fallback_asks_no_fallback_country` (`profile add --empty-fallback`);
  `test_an_oserror_without_strerror_names_its_file` (the import's `can't read <file>: <error>`
  falls back to `str(error)`); `test_a_broken_extra_is_the_missing_extra_line` (`check_extra`
  imports the module, and an `ImportError` becomes `MissingExtraError` naming it);
  `test_nameless_totals_leave_out_apps_the_archive_names` (an app with a store item already
  archived isn't counted).
- [ ] Triage each, fixing it or deleting it with a one-line reason, and ask the owner if either
  needs more than a few lines: "a killed export leaves its `mkstemp` part file"; "a second
  Ctrl-C during a load ends its bar early, and a load failing after Ctrl-C replaces the
  interrupt".
- [ ] **GREEN**. Commit `fix: pay down pull request 1's review minors`.

### Task 25c: PR 2's deferred minors

Closes: the "(pull request 2)" bullets but the load-vs-rebuild short record, which stays on the
roadmap. Each fix is test first; a pure test is seen failing by mutation.

- [ ] `Transport._send` checks `EVERY_HOST in self._stopped` before each retry and reuses the
  stored count, so the summary has one "every host" line.
- [ ] `Archive.put` draws a marker only when it wrote something.
- [ ] Tests: a throttle waited out resets the unanswered count; `MAX_HOUR_WAIT` ends the step
  under `--augmented-all`.
- [ ] The Augmented Steam step a long pause ended says so in the summary; the spec and
  `docs/usage/sync.md` say it too.
- [ ] `sync.py`'s module and `run` docstrings, and the `_stopping` comment, mention the stop
  of every host.
- [ ] An unreadable listing is reported only by the load that reads it new, as Task 15 did for
  unknown fields. Commit `fix: pay down pull request 2's review minors`.

### Task 26: Docs

Closes: P13 "`install.md` pins v0.1.0", "never link to the Commands reference"; M2-1 A "stale
docs"; M2-1 C "the usage docs don't warn that the first signed-in sync asks more".

- [ ] `install.md`: a MyST substitution of the release (`myst_substitutions` from `release` in
  `conf.py`, the `substitution` extension); `conf.py`'s `intersphinx_timeout` (Sphinx 9.2
  defaults it to `None`, and CI's docs build hung 20 minutes on a stalled inventory); each usage
  page links the Commands page;
  `profiles.md`: `profile show`'s sign-in line, and `remove` signing out; the spec's
  `profile show` sentence gains "Signed in: unknown, …"; `README.md` line 5; `sync.md`: the first
  signed-in sync asks players and full entries for the library's and ignored apps too (about
  6,000 more for a large library); a usage page mentions `profile add --empty-fallback`, the
  only way to ask for no fallback country. `just docs`. Commit
  `docs: follow the release and link the commands`.

### Task 27: Roadmap and PR 3 close-out

- [ ] Delete the history-only, obsolete and vague bullets Tasks 19–25 name, the pasted-token check
  (closed by PR C), and Part 1's two repository settings; move `Archive.close()` to Owed.
  `just check`, `just docs`, the size check, pull request, review, one fix pass, merge.

______________________________________________________________________

# PR 4a: the last minors (branch `fix/last-minors`)

Planned again on 2026-12-03, after pull requests 1 to 3: the fourth is split in two. 4a holds
everything the tests alone can prove, with the 15 minors the reviews of #38 and #39 deferred, the
race on a new archive and the two bullets kept on 2026-12-03. 4b is the live session, so its
timings measure 4a's loader fix. Every task ends in one commit that deletes the roadmap bullets
it closes and amends the spec. `main` is 62605b3.

The owner's decisions of 2026-12-03: download the two files of the Kaggle dataset
`steam-games` the import needs; the live account is the owner's own public one, in a scratch home
with the credential store switched off; Augmented Steam's seven columns go in `v_games` and in the
four lists; all 18 leftovers are fixed; the `.gitignore` line for `.claude/worktrees/` goes in.

### Task 36: Short records as in a rebuild

Closes: M2-1b 2 "a load and a rebuild can still pick different short records".

**Files:** `loader/__init__.py`, `_gaps`. Before Task 37, which would make the bug more common.

- [ ] **RED:** `test_a_failed_answer_takes_the_best_placed_short_record_of_every_holder`: 620-BR
  loaded; later 620-US as id 621 and a failed 104600. Today `US`, a rebuild `BR`.
- [ ] **GREEN:** for an app this load wrote, take the best short record from
  `self._held(written.keys() - filled)`, and skip those apps in the `nested` loop. Commit.

### Task 37: A light entry never describes an app again that a full entry describes

Closes: Owed "after an import, each `sync catalog` … describes its app again" (4b times it).

**Files:** `db/schema/progress.py`, `loader/__init__.py` (`_choose`, `_apps`, `run`).

Today a catalog sync after an import describes every app again: 7 to 21 minutes by extrapolation
from an in-memory probe, against about 7 s with the fix.

- `loaded_answer.describes`: this full entry was read, succeeded and described its app. Fetching
  the answer again resets it.

- `_choose` notes each full entry that described its app. `_apps` leaves out an app with such an
  entry unless one of its full entries changed. The end of `run` writes the marks.

- [ ] **RED:** count `describe` calls, as `test_a_second_load_parses_nothing` does (today 1,
  expected 0).

- [ ] Pins for what simpler versions got wrong: a full entry that failed, is malformed or is
  refused by `describe`, where the newer light entry wins; a full entry fetched again malformed,
  then a light entry; the home entry fetched again as failed while the US one stands.

- [ ] A randomized check in the scratchpad, not committed: random histories, the tables compared
  with the same loader without the skip.

- [ ] The spec records the cost: a later loader fix reaches these apps only through a `rebuild`,
  so a release with such a fix must say so. Commit.

### Task 38: Opening files

Closes: Owed "two processes creating one new archive"; M2-1b 3a "every open takes the write lock",
"`ArchiveLayoutError` offers no remedy", "a refused foreign file is switched to WAL", "the
journal-mode warnings fire once per connection", "`test_main_reports_an_archive_that_isnt_one`".

**Files:** `archive.py`, `db/engine.py`, `db/steam_schema.py`.

- A current archive or database opens without the write lock: read the version or fingerprint, and
  only when it is old take `BEGIN IMMEDIATE` and check again.

- `use_wal(connection, what)` in `db/engine.py` switches a file to WAL once per open, after the
  layout check. It retries for up to 5 s while SQLite reports busy, and warns once. The connect
  hooks keep only `foreign_keys` and `journal_size_limit`.

- `ArchiveLayoutError` ends with "Move it elsewhere: the next sync starts a new archive."

- [ ] **RED:** a current file opens while another connection holds `BEGIN IMMEDIATE` (archive,
  database, `open_profile`); a refused file keeps its journal mode; a new file held for 0.3 s
  still opens; one warning for two connections. `test_two_threads_create_one_archive` loses its
  WAL switch beforehand; `test_main_reports_an_archive_that_isnt_one` checks the table and the
  remedy.

- [ ] Probe, before and after: two processes creating, then upgrading, both files, 50 runs each.
  If any run still fails after the change, the race stays on the roadmap with the new figure.
  Commit.

### Task 39: "database is locked" is an error line

Closes: M2-1b 3a ""database is locked" ends in a traceback".

**Files:** `cli/__init__.py` (`main`), `loader/__init__.py` (`_load`).

- [ ] Catch SQLAlchemy's `OperationalError` only when SQLite's primary code is BUSY. Print
  "another program is writing this profile's files: try again once it ends", never the error's
  text, which holds SQL and its parameters.
- [ ] A load takes `BEGIN IMMEDIATE` right after turning foreign keys off, so it waits for
  another writer instead of failing at once. Commit.

### Task 40: A killed export's part file

Closes: M2-1b 1b "a killed export leaves its `mkstemp` part file behind".

**Files:** `cli/export.py`.

- [ ] Before making its own, an export deletes the part files of the same output that are over a
  day old. The name goes through `glob.escape`, with eight `?` for `mkstemp`'s characters.
  Commit.

### Task 28: The catalog's count

Closes: M2-1 C "the catalog part counts one past its total".

**Files:** `steam/store.py` (`list_apps`).

- [ ] **RED:** page totals 1001 then 1002, expecting `[1001, 1002]`.
  `test_list_apps_reports_the_total_once` is renamed and expects `[1500, 1500]`.
- [ ] **GREEN:** after the tolerance check, tell `on_total(len(seen))`, so the part ends whole
  whatever the cause. Telling each change of the total would start from a total of 1 and could
  still end unequal. Commit.

### Task 34: Augmented Steam's figures in the reports

Closes: Owed "no report shows `augmented_app`".

**Files:** `db/reports/games.py`, `store_columns.py`, `wishlist.py`, `library.py`, `followed.py`,
their tests, `docs/usage/reports.md`, the spec's *Reports*, CHANGELOG.

- Columns: `hltb_story_minutes`, `hltb_extras_minutes`, `hltb_complete_minutes`,
  `peak_players_today`, `peak_players_all_time`, `metacritic_user_score`, `opencritic_score`, built
  by one shared helper. After `steam_release_date` in `v_games`; last in `v_wishlist`, `v_owned`,
  `v_followed` and `v_ignored`.

- An outer join on `augmented_app`'s primary key, so no report gains rows. The lists share
  `Store.report`'s join.

- [ ] **RED:** the figures show, and are `NULL` for an app never asked. The five exact-column
  tests gain the columns by `expected.insert` or `extend`. `augmented_app` rows go to
  `report_view` only: the parity helper can't build a table the notebook lacks.

- [ ] **GREEN**; `export` each of the five reports from a small profile. An app Augmented Steam
  doesn't know has peaks of 0, not blank: the docs say so. Commit.

### Task 41: Names and wording

Closes: the rest of M2-1b 3a and 3b.

- [ ] `augmented()`: `key not in fetched or now - fetched[key] >= max_age`, with a test for a huge
  maximum age.
- [ ] Rename the method `_Load._latest`, which shares its name with the module's function.
- [ ] The `Transport` docstring names the two logger levels; CONTRIBUTING names the missing
  wheels; `sync.md` and the CHANGELOG say a second Ctrl-C waits too, not "however often";
  `signin.md` gains `Signed in: unknown, …`; Getting started says the followed apps are always
  asked without the sign-in; the spec and `_entries` no longer say "has no row to tell"; "apps
  that no store item names". Commit.

### Task 43: Close-out of pull request 4a

- [ ] CHANGELOG, `just check`, `just docs`, the size check, pull request, one fresh Opus reviewer,
  regrade, one fix pass, merge by rebase on green CI.

______________________________________________________________________

# PR 4b: the live session (branch `feat/live-findings`, from `main` once 4a is merged)

### Task 44: The scratch home

- [ ] Check the free disk space (the download is 0.9 GB; the archive and database take several
  more). Set `STEAM_MANAGER_HOME` to a scratch folder and
  `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring`: sign-ins are kept by SteamID in the
  system's store, not under the home, so without it a sync would use the real one, and
  `profile remove` would end it at Steam. `profile show` must say it isn't signed in before
  anything else runs.
- [ ] Read the SteamID from the real profile's folder name, and nothing else there. Stop and ask
  if there are several profiles, or if the wishlist comes back empty.
- [ ] Augmented Steam stays off. Counts and timings go to the ledger and the spec; nothing that
  names the account or its apps does.

### Task 42: The live run

Closes: Owed "`PRAGMA foreign_key_check` … tens of seconds"; P10B "the live smoke saw the account's
parts only on a pipe"; P11A "the live check … confirmed the speed, not the guard"; and confirms
Task 37's. In this order, because the import's guard only matters when older answers load after
newer ones:

- [ ] `profile add … --country BR --fallback US`, then `sync` under `conhost.exe --headless`, a
  pseudo-terminal that draws the bars. Watch the account's parts draw and finish.
- [ ] Note each shared row's `fetched_at` (offers, prices, creators, trailers).
- [ ] `catalog import`, timed. No `fetched_at` may have gone backwards.
- [ ] `sync catalog --force`, timed. If its load passes a minute, find out why before closing the
  bullet.
- [ ] Time `PRAGMA foreign_key_check` on the database on disk. Checking only some tables can't be
  made exact cheaply. Record the figure, and raise it with the owner if it passes a minute.

### Task 29: `included_offer.package_group`

Closes: Owed "`Mismatch included_offer.package_group: 8`"; P9f "`included_offer`'s comment",
"that check passes a membership flag as `same()`'s `stored`"; M2-1 C's mismatch.

- [ ] The database can't show the eight cases, because nothing stores the group: a throwaway
  script over the archive's full entries does.
- [ ] Default: keep checking rather than storing, as decided on 2026-11-28, and make the check
  accept what the cases show to be normal. Correct the comment in `loader/offers.py` either way,
  and count the mismatch directly. The spec's *Loader* section records the finding. Commit.

### Task 30: `dlc_for_purchase.dependencies` and `.packageid`

Closes: P9f "the live check of 2026-11-30 found …"; M2-1 C "two fields Steam added".

- [ ] They sit beside the DLC list, not on each DLC. Record an answer before choosing types: a
  wrong type makes the whole item malformed. Declare both on `DlcForPurchase` in any case.
- [ ] A value that follows from the DLC rows is checked and named; one that doesn't is stored.
  Amend the spec. Commit.

### Task 31: Fixtures: sold in the US but not in Brazil; a tool; a playtest

Closes: P3 "no recorded app is sold in the US but not in BR"; Owed "no tool or playtest".

- [ ] `scripts/record_steam_fixtures.py` first learns to record only the named cases, with their
  country (`<appid>-<CC>`): any run rewrites files whose values tests pin.
- [ ] Record a US-only app with a price, a tool and a playtest: small ones from the Kaggle file or
  public store pages, never from the owner's lists. The US-only app replaces 12170's double duty
  in both tests that use it. If Steam returns no app typed as a tool, say so in the spec and
  delete that half of the bullet. Commit.

### Task 32: `review_event`'s periods

Closes: Owed "`review_event`'s periods look like Steam's off-topic review activity".

- [ ] Compare the known cases (The Witcher 3 and Cyberpunk 2077 in March 2022; Paradox titles from
  2025-02-14) with Steam's off-topic review activity notices, then say in the spec and both
  docstrings what the events are. If it can't be confirmed, say that. Commit.

### Task 35: The end of part 1b

- [ ] Pull request 4b: CHANGELOG, `just check`, `just docs`, the size check (the fixtures are the
  risk), pull request, review, one fix pass, merge.
- [ ] Roadmap: part 1b's row gets its pull requests. "Deferred minors" holds only what the reviews
  of 4a and 4b defer; "Owed" only later stages' items and `Archive.close()`. Delete the scratch
  home, the Kaggle files and, after the report, the ledger.
- [ ] Report every ruling, with its cost if wrong, and every deferred minor to the owner.
