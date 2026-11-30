# Milestone 1, part 12: Augmented Steam, in place of HowLongToBeat — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An opt-in sync step, `augmented`. For each account app it asks Augmented Steam's public server, archives the answer, and stores these figures in one table:

- HowLongToBeat's times;
- the player peaks;
- Metacritic users' and OpenCritic's scores;
- WSGF's widescreen grades.

A run of failures on one host then stops only that host.

**Architecture:**

- **Source:** `augmented_steam`, with one answer kind, `augmented_app`, keyed by appid. It is fetched through the existing transport and archived like Steam's answers (ADR 0002).
- **Loader:** turns the latest answer into one `augmented_app` row, the way it replaces review histograms.
- **Sync:** gains a last step, `augmented`, which runs only when the profile opts in.
- **Transport:** a host that streaked is refused at once for the rest of the run, so the sync can go on with the next step.

**Tech stack:** no new dependency (httpx, Pydantic, SQLAlchemy, cyclopts are in place).

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *Anti-goals*, *Sources*, *Later milestones*, *Commands*, *Steam endpoints* (answer kinds), *Transport*, *Database*, *Sync*, *Left to the builder*. Roadmap: `docs/superpowers/plans/README.md`, part 12 and its owed **HowLongToBeat** items.

## Context

Part 12's spike stopped, as the spec requires. HowLongToBeat (Ziff Davis) forbids automated access:

- its `robots.txt` disallows `/api` for every client;
- it bans scraping without written permission, and names Claude Code;
- its search needs a token from `/api/search/site/init`.

We sent 12 GETs (the homepage and its scripts) before reading `robots.txt`, and none after.

How Augmented Steam gets HowLongToBeat's figures: its extension asks its own server, `GET https://api.augmentedsteam.com/app/{appid}/v2`. The server is MIT-licensed (IsThereAnyDeal/AugmentedSteam_Server), its OpenAPI file says `security: []`, and it serves no `robots.txt`. It gets the times from IsThereAnyDeal's internal API.

Verified live on 2026-11-30, with the app's own User-Agent:

- **Portal 2 (620):**

  ```json
  {"family_sharing":true,"players":{"recent":1496,"peak_today":1878,"peak_all":14357},
   "wsgf":{"url":"https://www.wsgf.org/node/757","wide":"A","ultrawide":"A","multi_monitor":"A","4k":"Incomplete"},
   "hltb":{"story":514,"extras":825,"complete":1379,"url":"https://howlongtobeat.com/game/7231"},
   "reviews":{"metauser":{"score":89,"verdict":"Generally favorable","url":"…"},"opencritic":null}}
  ```

- **HLTB times** are minutes: the server floors HLTB's seconds, and sends `null` for 0.

- **An unknown appid** answers 200: `family_sharing` true, players 0/0/0, everything else `null`.

- The server sends `Cache-Control: max-age=1800`.

- The server computes `family_sharing` as "not on its exclusion list", which makes it true for any app it doesn't know.

## Decisions

**The owner's (2026-11-30):**

- HowLongToBeat is reached only through Augmented Steam's server, now. IGDB's time-to-beat (the user's own Twitch client ID and secret) comes in milestone 2.
- Store HowLongToBeat's times, the player peaks, OpenCritic's score and Metacritic users' score, and WSGF's grades.
- IsThereAnyDeal (other stores' prices, historical lows, the user's own key) is owed to milestone 2.
- When pylint flags its own limitation, disable the check instead of restructuring code:
  - `ReviewTotalsAnswer` goes back to `kaggle.py`;
  - `cyclic-import` is disabled.
- Save the languages lesson as a memory.

**Builder's calls:**

- **Names:** source `augmented_steam`; kind `augmented_app`; step `augmented`; table `augmented_app`; setting `augmented_steam`. The glossary avoids "provider": say "source".
- **Opt-in:**
  - `Settings.augmented_steam: bool = False`, because every request tells that server an account app's id.
  - `profile add --augmented-steam` turns it on. An existing profile turns it on in its `settings.json`.
  - A plain `sync` skips the step while it is off. `sync augmented` exits 1 and names the setting.
- **Scope:** only the account apps (wishlist and followed), like the histograms, never the catalog.
- **Pacing and age:**
  - Pacing is 1 s (`AUGMENTED_INTERVAL`): an app the server hasn't cached costs it several upstream calls, and it publishes no limit.
  - Maximum age is 7 days.
- **What is stored:** one row per answer. `family_sharing` and `players.recent` are deliberately not stored, and named in the loader's `used` set with the reason:
  - `family_sharing` is true for unknown apps, and Steam's *Family Sharing* store category says it;
  - `players.recent` is Steam's current players, already in `app.current_players`.
- **Per-host stop:**
  - `Transport` remembers a host that streaked, and raises `FailureStreakError` for it at once, without sending.
  - `_Sync.run` catches the streak per step, records each host's message once (`SyncReport.stopped: list[str]`), loads, and goes on with the next step.
  - The CLI prints one `Stopped:` line per host and still exits 1 when any host stopped.
  - This matches the spec's *Transport* ("stop the step … nothing more goes to that host") and fixes the owed item.
- **Dropped owed item:** "a key in HLTB's URL path" is moot. Augmented Steam takes no key, IGDB sends its credentials as headers, and ITAD sends its key as a query string, which the transport strips.
- **Reports:** no report gains columns; `export augmented_app` reads the table. Owed: add the figures to a report when the owner asks.
- **Schema:** the new table changes the Steam schema's fingerprint, so the release rebuilds the database once (CHANGELOG).

## Global Constraints

- **CLAUDE.md rules all apply:**
  - test first, each test seen failing;
  - full typing, parameters abstract;
  - Sphinx docstrings, and an attribute docstring for every field and column;
  - `tests/` mirrors `src/`;
  - `__all__` in each new module, and the new schema module listed in `db/schema/__init__.py`'s `__all__`;
  - suppression comments name the rule and give a reason;
  - Conventional Commits with a body;
  - glossary terms.
- **Secrets never leak:** errors name the endpoint (`endpoint_of`), never the full URL. No account data in fixtures: the Augmented Steam fixtures are public app data.
- **Report, don't drop:** every model of the answer is a `SteamModel`, and the loader calls `findings.rest` on each part. A test for a new field also asserts `unknown_fields(model) == []`.
- **The pull request:** one, never a draft, under 150,000 diff characters, and `just check` plus `just docs` pass first.
- **Merge** by rebase on green CI, after one fresh review on the most capable model and one fix pass. Sourcery gets one round.

## Review Focus

1. **A section Augmented Steam sends as `null`** (no HLTB entry, no WSGF page, no score) stores NULLs, not a failure (Task 2: `test_an_unknown_app_keeps_only_its_zero_peaks`).
1. **A profile that hasn't opted in** never sends an appid to `api.augmentedsteam.com`, whatever steps run (Task 3: `test_the_augmented_step_waits_for_consent`).
1. **A streak on a Steam host** leaves the `augmented` step running, and that host gets no request after its streak (Task 3: `test_a_streak_stops_only_its_host`).
1. **A 200 that isn't JSON** (an nginx error page) is retried and reported, never archived (Task 2: `test_an_answer_that_isnt_json_is_refused`).
1. **A field the server adds later** is reported as `augmented_app.<path>`, never dropped (Task 2: `test_a_field_nothing_declares_is_reported`).

______________________________________________________________________

## Task 1: The owner's housekeeping (no behaviour change)

**Files:**

- `src/steam_manager/kaggle.py`

- `src/steam_manager/steam/models/reviews.py`

- `src/steam_manager/loader/__init__.py`

- `pyproject.toml`

- `tests/steam_manager/test_kaggle.py`, `tests/steam_manager/steam/models/test_reviews.py`

- Memory: `C:\Users\ivanl\.claude\projects\D--ivanl-git-steam-manager\memory\`

- [ ] **Branch:** `feat/augmented-steam` from main.

- [ ] **Memory** (outside the repo):

  - `load-rewrites-languages.md` (project): every load that runs rewrites the 30 built-in languages (`_lookups` → `languages(new)`), so `LoadReport.loaded` is never empty. A test asserting that nothing was loaded uses `set(report.loaded) <= {"language"}`.
  - `pylint-limits-disable.md` (feedback, the owner, 2026-11-30): when pylint flags its own limitation, such as R0401 counting a `lazy from` import, disable the check in `pyproject.toml` with a reason. Don't move code to placate it.
  - One line each in `MEMORY.md`.

- [ ] **Move `ReviewTotalsAnswer` back to `kaggle.py`:**

  - Add it to `kaggle.py`'s `__all__`, and remove it from `steam/models/reviews.py` and its `__all__`.
  - The loader imports it with `lazy from steam_manager.kaggle import ReviewTotalsAnswer`, because `kaggle.py` imports `load`.
  - Move `test_review_totals_model_reads_text_counts` into `tests/steam_manager/test_kaggle.py` unchanged.

- [ ] **`pyproject.toml`:** add `"cyclic-import",  # R0401 — counts a lazy import as a cycle; a real cycle fails every test at import.`, in its alphabetical place.

- [ ] **Gate:** `just check` passes (pylint included). The suite's count is unchanged.

- [ ] **Commit** `refactor(kaggle): keep the review totals model with its source`. The body cites the owner's rule.

## Task 2: Augmented Steam's answer, model, table and load

**Files:**

- Create:
  - `src/steam_manager/augmented_steam.py`
  - `src/steam_manager/db/schema/augmented.py`
  - `src/steam_manager/loader/augmented.py`
- Modify:
  - `src/steam_manager/answers.py`
  - `src/steam_manager/db/schema/__init__.py`
  - `src/steam_manager/loader/__init__.py`
- Fixtures (recorded live in this task; public data): in `tests/fixtures/augmented_steam/`, `augmented_app-620.json` (Portal 2), `augmented_app-1091500.json` (Cyberpunk 2077, which has an OpenCritic score) and `augmented_app-unknown.json` (appid 999999999).
- Tests:
  - `tests/steam_manager/test_augmented_steam.py`
  - `tests/steam_manager/db/schema/test_augmented.py`
  - `tests/steam_manager/loader/test_augmented.py`
  - `tests/steam_manager/loader/test___init__.py`

**Interfaces — produces:**

- `Kind.AUGMENTED_APP = "augmented_app"`. Its docstring: "One app's figures as Augmented Steam's server gathers them: HowLongToBeat's times, player peaks, critic and user scores, widescreen grades."

- In `augmented_steam.py`:

  - `AUGMENTED_STEAM: Final = "augmented_steam"`
  - `API: Final = "https://api.augmentedsteam.com"`
  - `AUGMENTED_INTERVAL: Final = 1.0`
  - `async def augmented_app(transport: Transport, appid: int) -> Answer`: GET `f"{API}/app/{appid}/v2"`, `check=is_json` (from `steam.webapi`). It returns `Answer(AUGMENTED_STEAM, Kind.AUGMENTED_APP, str(appid), "", response.text, datetime.now(UTC))`.
  - The models (`SteamModel`):
    - `AugmentedAppAnswer`: `family_sharing: bool | None`, `players: Players | None`, `wsgf: Wsgf | None`, `hltb: Hltb | None`, `reviews: Reviews | None`.
    - `Players`: `recent`, `peak_today`, `peak_all: int | None`.
    - `Wsgf`: `url`, `wide`, `ultrawide`, `multi_monitor: str | None`; `four_k: str | None = Field(None, alias="4k")`.
    - `Hltb`: `story`, `extras`, `complete: int | None`; `url: str | None`.
    - `Reviews`: `metauser`, `opencritic: Score | None`.
    - `Score`: `score: int | None`, `verdict: str | None`, `url: str | None`.

- `class AugmentedApp(SteamBase)`, table `augmented_app`, `STRICT`:

  - `appid`: the primary key, `ForeignKey(App.appid)`;
  - `hltb_story_minutes`, `hltb_extras_minutes`, `hltb_complete_minutes` (int) and `hltb_url`;
  - `peak_players_today` and `peak_players_all_time`;
  - `wsgf_url`, `wsgf_widescreen`, `wsgf_ultrawide`, `wsgf_multi_monitor` and `wsgf_4k`, the grades as sent;
  - `metacritic_user_score`, `metacritic_user_verdict` and `metacritic_user_url`;
  - `opencritic_score`, `opencritic_verdict` and `opencritic_url`.

  Every column except the key is nullable.

- `def augmented(appid: int, answer: AugmentedAppAnswer, rows: Rows, findings: Findings) -> None` in `loader/augmented.py`. Its `used` sets name `family_sharing` and `players.recent` as deliberately skipped, each with its reason.

- `_Load._augmented(self) -> None`, called after `_histograms()`:

  - the latest changed stamp per key of `Kind.AUGMENTED_APP`;
  - `_turn`;
  - `self._writer.clear([AugmentedApp], appids)`, then `write(new, home=True)`.

- [ ] **Step 1: record the fixtures:** three GETs with the app's User-Agent, saved as the server sent them.

- [ ] **Step 2: failing tests.**

  - `test_augmented_steam.py`:
    - `test_augmented_app_asks_the_apps_page`: a `MockTransport` sees `GET https://api.augmentedsteam.com/app/620/v2`. The answer is `(augmented_steam, augmented_app, "620", "")`, with the fixture's text as its body.
    - `test_an_answer_that_isnt_json_is_refused`: a 200 `<html>` answer, with sleep injected, raises `RequestFailedError` whose reason holds "not JSON".
    - `test_the_model_reads_every_field` (parametrized over the three fixtures): `unknown_fields` is empty at every level, and 620's `hltb.story == 514` and `wsgf.four_k == "Incomplete"`.
  - `loader/test_augmented.py`:
    - `test_an_answer_becomes_one_row`: 620 gives `hltb_story_minutes=514`, `hltb_extras_minutes=825`, `hltb_complete_minutes=1379`, `peak_players_all_time=14357`, `wsgf_4k="Incomplete"`, `metacritic_user_score=89` and `opencritic_score=None`. `findings.unknown == Counter()`.
    - `test_an_unknown_app_keeps_only_its_zero_peaks` (Review Focus 1): the peaks are 0, every other column is `None`, and nothing is unknown.
    - `test_opencritic_fills_its_columns`: 1091500's OpenCritic score, verdict and URL.
    - `test_a_field_nothing_declares_is_reported` (Review Focus 5): `hltb.x = 1` gives `findings.unknown == Counter({"augmented_app.hltb.x": 1})`.
  - `db/schema/test_augmented.py`: the table's columns and types are as listed, `STRICT`, and its key references `app`. Follow the pattern of a table the notebooks lack.
  - `loader/test___init__.py`: `test_the_latest_augmented_answer_fills_the_row`. Archive 620 at `AT`, then at `AT + 1 h` with `hltb.story` changed. After `load`, the row holds the later value. A second `load` leaves it.

- [ ] **Step 3:** run them and see each fail (import or table missing).

- [ ] **Step 4: implement** per the Interfaces.

- [ ] **Step 5:** they pass, and the whole suite with them. Commit `feat(augmented-steam): archive and load an app's figures`.

## Task 3: The `augmented` step, the opt-in, and the per-host stop

**Files:**

- `src/steam_manager/transport.py`
- `src/steam_manager/sync.py`
- `src/steam_manager/profiles.py`
- `src/steam_manager/cli/sync.py`, `cli/output.py`, `cli/profile.py`
- `tests/steam_manager/_steam.py`: `FakeSteam` also answers `api.augmentedsteam.com/app/<appid>/v2` with 620's fixture body, and records what was asked.
- Tests: `test_transport.py`, `test_sync.py`, `test_profiles.py`, and `cli/test_sync.py`, `cli/test_output.py`, `cli/test_profile.py`.

**Interfaces — consumes** Task 2's `augmented_app`, `AUGMENTED_STEAM` and `Kind.AUGMENTED_APP`. **Produces:**

- **Transport:** `self._stopped: dict[str, FailureStreakError]`. `get` raises the host's error before taking its lock when the host stopped. The spec's "nothing more goes to that host" now holds for the whole run.

- **`SyncReport.stopped`:** `list[str] = field(default_factory=list)`. Its docstring: "Why requests to a host stopped, one line per host that kept failing; the later steps went on without it."

- **`_Sync.run`:** per step, `except FailureStreakError` records `str(error)` unless already recorded, then loads. The `finally: _flush()` stays.

- **Staleness by source:**

  - `stale(..., source: str = STEAM)`;
  - `_Sync._stale(kind, keys, country="", *, source=STEAM)`.

- **The step:**

  - `Step.AUGMENTED = "augmented"`, last. Its docstring: "HowLongToBeat's times, player peaks, critic and user scores and widescreen grades for the account apps, from Augmented Steam."
  - `_Sync.augmented()`: the stale account apps (source `AUGMENTED_STEAM`) go through `_ask_each("augmented", …)`.
  - `sync()` runs it only when `profile.settings.augmented_steam` is on.

- **Settings:**

  - `MAX_AGES[Kind.AUGMENTED_APP] = timedelta(days=7)`.
  - `Settings.augmented_steam: bool = False`. Its docstring: "Whether a sync asks Augmented Steam's server about the account apps, telling it their ids."

- **CLI:**

  - `profile add --augmented-steam`.
  - `sync augmented` named on a profile that is off: `fail(f"profile {steamid} doesn't ask Augmented Steam: set \"augmented_steam\": true in its {SETTINGS_FILE}")`, exit 1.
  - `sync_summary` prints `Stopped: <line>` for each entry.

- [ ] **Step 1: failing tests.**

  - **Transport:**
    - `test_a_stopped_host_is_refused_without_a_request`: after the tenth failure, the next `get` to that host raises `FailureStreakError`, and the client saw no new request.
    - `test_other_hosts_go_on_after_a_streak`: a second host still answers.
  - **Sync:**
    - Adapt `test_a_failure_streak_stops_the_sync` into `test_a_streak_stops_only_its_host` (Review Focus 3):
      - with `augmented_steam` on, the GetItems streak in `apps` leaves `report.stopped` as one line naming `api.steampowered.com`;
      - `api.steampowered.com` gets no request after the streak;
      - `augmented` still asks every account app.
    - `test_the_augmented_step_asks_each_account_app`: the asks are the sorted account appids, archived under `augmented_steam`. A second sync asks nothing.
    - `test_the_augmented_step_waits_for_consent` (Review Focus 2): with the setting off, a sync of every step sends nothing to `api.augmentedsteam.com`.
    - `test_steps_run_in_their_own_order`: extend it with `augmented`, last.
  - **Profiles:** `test_augmented_steam_is_off_by_default` and `test_augmented_steam_round_trips`.
  - **CLI:**
    - `test_sync_augmented_without_consent_exits_1`: standard error names `augmented_steam`.
    - `test_profile_add_can_turn_on_augmented_steam`.
    - `test_sync_summary_lists_each_stopped_host`: two hosts give two `Stopped:` lines.
    - Existing `test_sync_exits_1_when_it_stopped` adapts to the list.

- [ ] **Step 2:** run them and see each fail.

- [ ] **Step 3: implement** per the Interfaces.

- [ ] **Step 4:** they pass, with the whole suite. Commit `feat(sync): add the opt-in augmented step; a streak stops only its host`. Split into two commits if the hooks allow, the stop first.

## Task 4: Docs, live check, and the pull request

- [ ] **Spec:**
  - *Anti-goals*: "Hammering Steam or Augmented Steam: every request is paced, and a run of failures stops requests to that host for the rest of the sync."
  - *Sources*: the HowLongToBeat bullet becomes **Augmented Steam**:
    - opt-in per profile, and why;
    - the endpoint, unknown apps, and the units;
    - what is stored and what isn't, with the reasons;
    - the spike's finding about HLTB (the owner, 2026-11-30);
    - IGDB's time-to-beat in milestone 2.
  - *Later milestones*: milestone 2 gains IGDB's time-to-beat and IsThereAnyDeal's prices and historical lows, each with the user's own credentials. "IGDB sync" leaves milestone 6.
  - *Commands*: `hltb` becomes `augmented`, and `profile add` gains `[--augmented-steam]`.
  - *Answer kinds*: `augmented_app`, source `augmented_steam`.
  - *Profiles and settings*: the settings file holds `augmented_steam`.
  - *Transport* and *Sync*, `Failures`: the per-host stop.
  - *Sync*:
    - the step order ends with `augmented`;
    - maximum ages gain 7 days, at 1 s per app;
    - the progress parts gain `augmented`, counting requests.
  - *Database*: "the HowLongToBeat tables" becomes "`augmented_app`".
  - *Left to the builder*: drop the HLTB columns line; it is decided.
- [ ] **README:**
  - The part 12 row becomes "Augmented Steam (HowLongToBeat forbids automated access): times, peaks, scores, widescreen grades | #…".
  - Strike the **HowLongToBeat** owed items, and note why the key item is moot.
  - Reword "The transport keeps a host's failure count…" as "refuses a host for the rest of its life after a streak; build a new one per run".
  - **Milestone 2** gains IGDB and ITAD.
  - Owed: "No report shows `augmented_app` yet."
- [ ] **CHANGELOG:** "Sync: the opt-in `augmented` step stores HowLongToBeat's times, player peaks, Metacritic users' and OpenCritic's scores and WSGF's widescreen grades for the account apps, from Augmented Steam's server. A run of failures now stops only its host. This release rebuilds the database once."
- [ ] **Commit this plan** as `docs/superpowers/plans/2026-11-30-m1-part12-augmented-steam.md`.
- [ ] **Gates:** `just check`, `just docs`, and `git diff main...HEAD | wc -c` under 150,000.
- [ ] **Live check.** This sends the owner's account appids to `api.augmentedsteam.com`, which is what the opt-in is for.
  - Use a copy of the smoke profile with `augmented_steam` set to true, or a fresh BR profile of the owner's SteamID if the copy is gone.
  - Run `sync wishlist followed augmented`.
  - Record the time, the answers, the failures and the load report. Expect no unknown fields and no malformed answers.
  - `export augmented_app`, and spot-check an app with every section.
  - Delete the copy.
- [ ] **Ship:**
  - Open the PR with the `mattpocock-skills:pr` template.
  - Run one fresh review on opus (`requesting-code-review/code-reviewer.md`, with this Review Focus).
  - Make one fix pass, each fix seen failing first.
  - Record the deferred minors in the README, and merge by rebase on green CI.

## Verification

- **Per task:** each named test is seen failing, then passing. Branch coverage stays at 100%.
- **End to end:** the live check above. A second `sync augmented` within 7 days asks nothing. The first open after the upgrade rebuilds once.
- **Gates:** `just check` and `just docs` locally; CI on Ubuntu, Windows and macOS.

## Execution

Inline, with `superpowers:executing-plans`, under the ledger in this plan's `.superpowers/sdd/` workspace. The plan authorizes:

- pushing the branch and opening the PR;
- the live check's requests;
- merging by rebase after the review's fix pass and green CI.
